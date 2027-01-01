from __future__ import annotations

from types import SimpleNamespace

import pytest

from chibi_wyoming.voices import (
    VOICE_DESCRIPTIONS,
    VOICE_LANGUAGES,
    VOICE_NAMES,
    VoiceResolutionError,
    normalize_language,
    normalize_voice_name,
    resolve_voice,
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


def test_voice_name_normalization() -> None:
    assert VOICE_NAMES == ("suqing", "linxi", "luchuan")
    assert normalize_voice_name("SUQING") == "suqing"
    assert normalize_voice_name(" linxi ") == "linxi"
    assert normalize_voice_name("unknown") is None


def test_every_voice_has_a_description_and_both_languages() -> None:
    for voice in VOICE_NAMES:
        assert VOICE_DESCRIPTIONS[voice]
        assert VOICE_LANGUAGES[voice] == ("zh-CN", "en-US")


def test_explicit_name_wins_over_language() -> None:
    voice = SimpleNamespace(name="linxi", language="zh-CN", speaker=None)
    assert (
        resolve_voice(voice, installed=VOICE_NAMES, default_voice="suqing") == "linxi"
    )


def test_voice_name_is_case_insensitive() -> None:
    voice = SimpleNamespace(name="LUCHUAN", language=None, speaker=None)
    assert (
        resolve_voice(voice, installed=VOICE_NAMES, default_voice="suqing") == "luchuan"
    )


def test_language_field_routes_to_default_voice() -> None:
    voice = SimpleNamespace(name=None, language="en-US", speaker=None)
    assert (
        resolve_voice(voice, installed=VOICE_NAMES, default_voice="suqing") == "suqing"
    )
    assert resolve_voice(voice, installed=VOICE_NAMES, default_voice="linxi") == "linxi"


def test_default_routes_without_voice() -> None:
    assert (
        resolve_voice(None, installed=VOICE_NAMES, default_voice="suqing") == "suqing"
    )
    empty = SimpleNamespace(name="", language="", speaker="")
    assert resolve_voice(empty, installed=VOICE_NAMES, default_voice="linxi") == "linxi"


@pytest.mark.parametrize(
    ("voice", "installed", "code"),
    [
        (
            SimpleNamespace(name="bogus", language=None, speaker=None),
            VOICE_NAMES,
            "invalid_voice",
        ),
        (
            SimpleNamespace(name="linxi", language=None, speaker=None),
            ("suqing",),
            "invalid_voice",
        ),
        (
            SimpleNamespace(name=None, language="ja-JP", speaker=None),
            VOICE_NAMES,
            "invalid_voice",
        ),
        (
            SimpleNamespace(name=None, language=None, speaker="alice"),
            VOICE_NAMES,
            "unsupported_speaker",
        ),
        (
            SimpleNamespace(name="suqing", language=None, speaker="alice"),
            VOICE_NAMES,
            "unsupported_speaker",
        ),
    ],
)
def test_invalid_or_unavailable_voice_is_rejected(
    voice: object, installed: tuple[str, ...], code: str
) -> None:
    with pytest.raises(VoiceResolutionError) as error:
        resolve_voice(voice, installed=installed, default_voice="suqing")
    assert error.value.code == code


def test_unknown_voice_lists_installed_voices_only() -> None:
    voice = SimpleNamespace(name="bogus", language=None, speaker=None)
    with pytest.raises(VoiceResolutionError) as error:
        resolve_voice(voice, installed=("suqing", "linxi"), default_voice="suqing")
    assert "suqing" in str(error.value) and "linxi" in str(error.value)
    assert "luchuan" not in str(error.value)
