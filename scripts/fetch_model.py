#!/usr/bin/env python3
"""Fetch and verify the pinned model files needed by the service.

Only the Python standard library is used so this script can run in the Docker
build stage and on the development host before runtime packages are installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ALL_LANGUAGES = ("zh", "en")
CHUNK_SIZE = 1024 * 1024
DEFAULT_ENDPOINT = "https://huggingface.co"


class FetchError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_destination(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise FetchError(f"unsafe path in manifest: {relative!r}")
    destination = (root / path).resolve()
    root_resolved = root.resolve()
    if destination != root_resolved and root_resolved not in destination.parents:
        raise FetchError(f"path escapes output directory: {relative!r}")
    return destination


def _matches(path: Path, entry: dict[str, Any]) -> bool:
    return (
        path.is_file()
        and path.stat().st_size == entry["size"]
        and sha256_file(path) == entry["sha256"]
    )


def _download(url: str, destination: Path, expected_size: int) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "chibi-tts-docker-model-fetch/1"},
            )
            with urllib.request.urlopen(request, timeout=90) as response:
                length = response.headers.get("Content-Length")
                if length is not None and int(length) != expected_size:
                    raise FetchError(
                        f"unexpected Content-Length for {url}: "
                        f"got {length}, expected {expected_size}"
                    )
                with temporary.open("wb") as output:
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
            if temporary.stat().st_size != expected_size:
                raise FetchError(
                    f"short download for {url}: "
                    f"got {temporary.stat().st_size}, expected {expected_size}"
                )
            temporary.replace(destination)
            return
        except (OSError, urllib.error.URLError, FetchError) as exc:
            last_error = exc
            temporary.unlink(missing_ok=True)
            if attempt < 2:
                time.sleep(0.5 * (2**attempt))
    raise FetchError(f"failed to download {url}: {last_error}")


def select_files(
    files: Iterable[dict[str, Any]], languages: Iterable[str]
) -> list[dict[str, Any]]:
    wanted = set(languages) | {"common"}
    selected = [entry for entry in files if wanted.intersection(entry["groups"])]
    for entry in selected:
        if (
            not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("sha256"), str)
            or len(entry["sha256"]) != 64
            or not isinstance(entry.get("size"), int)
            or entry["size"] < 0
            or not entry.get("groups")
        ):
            raise FetchError(f"invalid manifest entry: {entry!r}")
    return selected


def fetch(
    manifest_path: Path,
    output: Path,
    languages: tuple[str, ...],
    *,
    endpoint: str = DEFAULT_ENDPOINT,
    verbose: bool = False,
) -> dict[str, int]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != 1:
        raise FetchError(f"unsupported manifest format: {manifest.get('format')!r}")
    repository = manifest["repository"]
    revision = manifest["revision"]
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise FetchError(f"manifest revision must be a full commit hash: {revision!r}")

    selected = select_files(manifest["files"], languages)
    output.mkdir(parents=True, exist_ok=True)
    verified = downloaded = 0
    total_bytes = 0
    for entry in selected:
        relative = entry["path"]
        destination = _safe_destination(output, relative)
        if _matches(destination, entry):
            verified += 1
            if verbose:
                print(f"cached    {relative}")
            continue
        destination.unlink(missing_ok=True)
        quoted_path = urllib.parse.quote(relative, safe="/")
        url = f"{endpoint.rstrip('/')}/{repository}/resolve/{revision}/{quoted_path}"
        _download(url, destination, entry["size"])
        actual = sha256_file(destination)
        if actual != entry["sha256"]:
            destination.unlink(missing_ok=True)
            raise FetchError(
                f"SHA-256 mismatch for {relative}: got {actual}, "
                f"expected {entry['sha256']}"
            )
        downloaded += 1
        total_bytes += entry["size"]
        if verbose:
            print(f"downloaded {relative} ({entry['size']} bytes)")

    # Every selected file is verified again after the loop, including cache
    # hits, so this line is also the final integrity assertion.
    for entry in selected:
        destination = _safe_destination(output, entry["path"])
        if not _matches(destination, entry):
            raise FetchError(f"verification failed after fetch: {entry['path']}")
    return {
        "files": len(selected),
        "verified_cached": verified,
        "downloaded": downloaded,
        "downloaded_bytes": total_bytes,
    }


def _parse_languages(raw: str) -> tuple[str, ...]:
    languages = tuple(dict.fromkeys(part.strip().lower() for part in raw.split(",")))
    if not languages or any(language not in ALL_LANGUAGES for language in languages):
        raise argparse.ArgumentTypeError(
            f"expected a comma-separated subset of {','.join(ALL_LANGUAGES)}, got {raw!r}"
        )
    return languages


def main(argv: list[str] | None = None) -> int:
    repository_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=repository_root / "model-manifest.json",
        help="pinned model manifest (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repository_root / ".cache" / "model",
        help="asset directory (default: %(default)s)",
    )
    parser.add_argument(
        "--languages",
        type=_parse_languages,
        default=("zh", "en"),
        help="comma-separated language models to fetch (default: zh,en)",
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_ENDPOINT,
        help="Hugging Face endpoint or compatible mirror (default: %(default)s)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    try:
        stats = fetch(
            args.manifest,
            args.output,
            args.languages,
            endpoint=args.endpoint,
            verbose=args.verbose,
        )
    except (FetchError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"model assets ready in {args.output}: {stats['files']} files verified "
        f"({stats['verified_cached']} cached); "
        f"downloaded {stats['downloaded']} files, "
        f"{stats['downloaded_bytes'] / 1_000_000:.2f} MB"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
