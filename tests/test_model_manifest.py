from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from .conftest import MODEL_DIR, PROJECT_ROOT

VOICES = ("suqing", "linxi", "luchuan")
GGUF_PATHS = {
    "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-trunk-pn1p0-q8_0.gguf",
    "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-suqing-pn1p0-q8_0.film.gguf",
    "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-linxi-pn1p0-q8_0.film.gguf",
    "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-luchuan-pn1p0-q8_0.film.gguf",
    "mili-yomi-zh/mili-yomi-zh-q8_0.gguf",
}


def _load_fetch_module():
    path = PROJECT_ROOT / "scripts" / "fetch_model.py"
    spec = importlib.util.spec_from_file_location("fetch_model_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads((PROJECT_ROOT / "model-manifest.json").read_text("utf-8"))


def test_manifest_is_pinned_and_complete(manifest: dict) -> None:
    assert manifest["repository"] == "kevinzhow/mili-tts"
    assert manifest["revision"] == "0ec52ade9702862e980d4bb3e08169532c56e899"
    assert manifest["license"] == "Apache-2.0"
    assert manifest["precision"] == "q8_0"
    assert manifest["sample_rate"] == 24000
    assert manifest["voices"] == list(VOICES)
    files = manifest["files"]
    assert len(files) == 9
    paths = [entry["path"] for entry in files]
    assert len(paths) == len(set(paths))
    assert {
        "LICENSE",
        "NOTICE",
        "README.md",
        "checksums.sha256",
    } <= set(paths)
    assert {p for p in paths if p.endswith(".gguf")} == GGUF_PATHS
    assert not any("f16" in p or "q4" in p for p in paths)
    for entry in files:
        assert len(entry["sha256"]) == 64 and all(
            c in "0123456789abcdef" for c in entry["sha256"]
        )
        assert entry["size"] > 0
        assert set(entry["groups"]) <= {"common", "suqing", "linxi", "luchuan"}


def test_fetch_selection_matches_voices(manifest: dict) -> None:
    fetch = _load_fetch_module()
    both = fetch.select_files(manifest["files"], VOICES)
    suqing = fetch.select_files(manifest["files"], ("suqing",))
    linxi = fetch.select_files(manifest["files"], ("linxi",))
    assert len(both) == len(manifest["files"]) == 9
    assert len(suqing) == 7
    assert len(linxi) == 7
    suqing_paths = {entry["path"] for entry in suqing}
    assert not any("linxi" in p or "luchuan" in p for p in suqing_paths)
    assert (
        "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-suqing-pn1p0-q8_0.film.gguf"
        in suqing_paths
    )
    assert 8_000_000 < sum(entry["size"] for entry in both) < 9_000_000


def test_fetch_destination_rejects_escape(tmp_path: Path) -> None:
    fetch = _load_fetch_module()
    assert (
        fetch._safe_destination(tmp_path, "mili-tts-zh-en/trunk.gguf")
        == (tmp_path / "mili-tts-zh-en" / "trunk.gguf").resolve()
    )
    for bad in ("../outside", "/etc/passwd", ""):
        with pytest.raises(fetch.FetchError):
            fetch._safe_destination(tmp_path, bad)


@pytest.mark.integration
def test_local_cache_matches_manifest(manifest: dict) -> None:
    if not MODEL_DIR.is_dir():
        pytest.skip("run scripts/fetch_model.py first")
    fetch = _load_fetch_module()
    for entry in fetch.select_files(manifest["files"], VOICES):
        path = MODEL_DIR / entry["path"]
        assert path.is_file(), path
        assert path.stat().st_size == entry["size"], path
        assert fetch.sha256_file(path) == entry["sha256"], path
