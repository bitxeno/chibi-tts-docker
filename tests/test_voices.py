from __future__ import annotations

from types import SimpleNamespace

import pytest

from maid_wyoming.voices import (
    VOICE_IDS,
    VoiceResolutionError,
    language_for_voice_id,
    normalize_language,
    resolve_language,
    voice_id_for_language,
)


@pytest.mark.parametrize(
    ("tag", "language"),
    [
        ("zh-CN", "zh"),
        ("zh-cn", "zh"),
        ("zh_CN", "zh"),
        ("zh-Hans", "zh"),
        ("zh-Hans-CN", "zh"),
        ("cmn", "zh"),
        ("en", "en"),
        ("en-us", "en"),
        ("EN_US", "en"),
    ],
)
def test_language_aliases(tag: str, language: str) -> None:
    assert normalize_language(tag) == language


def test_unknown_language_aliases() -> None:
    assert normalize_language("ja") is None
    assert normalize_language("zh-TW") is None
    assert normalize_language("en-GB") is None


def test_voice_id_mapping() -> None:
    assert voice_id_for_language("zh") == "maid-k2-3481-zh"
    assert language_for_voice_id("MAID-K2-3481-EN") == "en"
    assert language_for_voice_id("unknown") is None


def test_explicit_name_wins_over_language() -> None:
    voice = SimpleNamespace(name="maid-k2-3481-en", language="zh-CN", speaker=None)
    assert (
        resolve_language(voice, installed=("zh", "en"), default_language="zh") == "en"
    )


def test_language_field_routes_when_name_absent() -> None:
    voice = SimpleNamespace(name=None, language="en-US", speaker=None)
    assert (
        resolve_language(voice, installed=("zh", "en"), default_language="zh") == "en"
    )


def test_default_routes_without_voice() -> None:
    assert resolve_language(None, installed=("zh", "en"), default_language="zh") == "zh"
    empty = SimpleNamespace(name="", language="", speaker="")
    assert (
        resolve_language(empty, installed=("zh", "en"), default_language="zh") == "zh"
    )


@pytest.mark.parametrize(
    ("voice", "installed", "code"),
    [
        (
            SimpleNamespace(name="bogus", language=None, speaker=None),
            ("zh", "en"),
            "invalid_voice",
        ),
        (
            SimpleNamespace(name="maid-k2-3481-en", language=None, speaker=None),
            ("zh",),
            "invalid_voice",
        ),
        (
            SimpleNamespace(name=None, language="ja-JP", speaker=None),
            ("zh", "en"),
            "invalid_voice",
        ),
        (
            SimpleNamespace(name=None, language="en-US", speaker=None),
            ("zh",),
            "invalid_voice",
        ),
        (
            SimpleNamespace(name=None, language=None, speaker="alice"),
            ("zh", "en"),
            "unsupported_speaker",
        ),
        (
            SimpleNamespace(name="maid-k2-3481-zh", language=None, speaker="alice"),
            ("zh", "en"),
            "unsupported_speaker",
        ),
    ],
)
def test_invalid_or_unavailable_voice_is_rejected(
    voice: object, installed: tuple[str, ...], code: str
) -> None:
    with pytest.raises(VoiceResolutionError) as error:
        resolve_language(voice, installed=installed, default_language="zh")
    assert error.value.code == code


def test_offered_voice_ids_are_stable() -> None:
    assert VOICE_IDS == {"zh": "maid-k2-3481-zh", "en": "maid-k2-3481-en"}
