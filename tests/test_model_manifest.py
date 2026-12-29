from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from .conftest import MODEL_DIR, PROJECT_ROOT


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
    assert manifest["repository"] == "uezo/maid-k2-3481-tiny-voca"
    assert manifest["revision"] == "87afe045b02750fa9777017bde74c116b662bf03"
    assert manifest["license"] == "Apache-2.0"
    assert manifest["precision"] == "int4"
    assert manifest["sample_rate"] == 24000
    files = manifest["files"]
    assert len(files) == 133
    paths = [entry["path"] for entry in files]
    assert len(paths) == len(set(paths))
    assert {
        "LICENSE",
        "NOTICE",
        "examples/speak.py",
        "en/onnx/int4.onnx",
        "zh/onnx/int4.onnx",
    } <= set(paths)
    assert "en/onnx/fp32.onnx" not in paths
    assert "zh/zh.pt" not in paths
    assert {p for p in paths if p.endswith(".onnx")} == {
        "en/onnx/int4.onnx",
        "zh/onnx/int4.onnx",
    }
    for entry in files:
        assert len(entry["sha256"]) == 64 and all(
            c in "0123456789abcdef" for c in entry["sha256"]
        )
        # pypinyin includes empty marker modules (__init__.py, py.typed).
        assert entry["size"] >= 0
        assert set(entry["groups"]) <= {"common", "en", "zh"}


def test_fetch_selection_matches_languages(manifest: dict) -> None:
    fetch = _load_fetch_module()
    both = fetch.select_files(manifest["files"], ("zh", "en"))
    zh = fetch.select_files(manifest["files"], ("zh",))
    en = fetch.select_files(manifest["files"], ("en",))
    assert len(both) == len(manifest["files"]) == 133
    assert len(zh) == 99
    assert len(en) == 45
    assert all(not p.startswith("en/") for p in (entry["path"] for entry in zh))
    assert all(not p.startswith("zh/") for p in (entry["path"] for entry in en))
    assert 18_000_000 < sum(entry["size"] for entry in both) < 20_000_000


def test_fetch_destination_rejects_escape(tmp_path: Path) -> None:
    fetch = _load_fetch_module()
    assert (
        fetch._safe_destination(tmp_path, "en/onnx/int4.onnx")
        == (tmp_path / "en" / "onnx" / "int4.onnx").resolve()
    )
    for bad in ("../outside", "/etc/passwd", ""):
        with pytest.raises(fetch.FetchError):
            fetch._safe_destination(tmp_path, bad)


@pytest.mark.integration
def test_local_cache_matches_manifest(manifest: dict) -> None:
    if not MODEL_DIR.is_dir():
        pytest.skip("run scripts/fetch_model.py first")
    fetch = _load_fetch_module()
    for entry in fetch.select_files(manifest["files"], ("zh", "en")):
        path = MODEL_DIR / entry["path"]
        assert path.is_file(), path
        assert path.stat().st_size == entry["size"], path
        assert fetch.sha256_file(path) == entry["sha256"], path
