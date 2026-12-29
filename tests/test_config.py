from __future__ import annotations

import pytest

from maid_wyoming.config import ConfigError, Settings, load_settings


def test_defaults_are_bilingual_with_mandarin_default() -> None:
    settings = load_settings({})
    assert isinstance(settings, Settings)
    assert settings.host == "0.0.0.0"
    assert settings.port == 10300
    assert settings.languages == ("zh", "en")
    assert settings.default_language == "zh"
    assert settings.default_voice == "maid-k2-3481-zh"
    assert settings.zeroconf is False
    assert settings.max_concurrency == 1
    assert settings.max_queue == 8
    assert settings.synthesis_timeout == 60.0


def test_english_only_image_defaults_to_english() -> None:
    settings = load_settings({"MAID_LANGUAGES": "en"})
    assert settings.languages == ("en",)
    assert settings.default_language == "en"
    assert settings.default_voice == "maid-k2-3481-en"


def test_language_order_is_kept_and_duplicates_removed() -> None:
    settings = load_settings({"MAID_LANGUAGES": "EN, en ,zh"})
    assert settings.languages == ("en", "zh")
    assert settings.default_language == "zh"


def test_explicit_voice_selects_default_language() -> None:
    settings = load_settings({"DEFAULT_VOICE": "maid-k2-3481-en"})
    assert settings.default_language == "en"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WYOMING_HOST", "bad host"),
        ("WYOMING_PORT", "0"),
        ("WYOMING_PORT", "65536"),
        ("WYOMING_PORT", "nope"),
        ("ORT_THREADS", "0"),
        ("ORT_THREADS", "65"),
        ("TTS_SEED", "-1"),
        ("TTS_SEED", "2147483648"),
        ("TTS_SPEED", "0.49"),
        ("TTS_SPEED", "2.01"),
        ("TTS_SPEED", "nan"),
        ("TTS_MAX_TEXT_CHARS", "0"),
        ("TTS_MAX_TEXT_CHARS", "100001"),
        ("MAX_CONCURRENCY", "0"),
        ("MAX_CONCURRENCY", "17"),
        ("MAX_QUEUE", "-1"),
        ("MAX_QUEUE", "101"),
        ("SYNTHESIS_TIMEOUT_SECONDS", "0"),
        ("SYNTHESIS_TIMEOUT_SECONDS", "601"),
        ("MAID_LANGUAGES", ""),
        ("MAID_LANGUAGES", "zh,ja"),
        ("MAID_LANGUAGES", "en,"),
        ("DEFAULT_VOICE", "not-a-voice"),
        ("WYOMING_ZEROCONF", "sometimes"),
        ("WYOMING_ZEROCONF_NAME", "bad.name"),
        ("WYOMING_ZEROCONF_NAME", "-bad"),
        ("LOG_LEVEL", "verbose"),
    ],
)
def test_invalid_values_are_rejected(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        load_settings({name: value})


def test_default_voice_must_be_in_installed_languages() -> None:
    with pytest.raises(ConfigError, match="DEFAULT_VOICE"):
        load_settings({"MAID_LANGUAGES": "en", "DEFAULT_VOICE": "maid-k2-3481-zh"})


def test_valid_overrides() -> None:
    settings = load_settings(
        {
            "WYOMING_HOST": "127.0.0.1",
            "WYOMING_PORT": "10301",
            "MAID_MODEL_DIR": "/models",
            "MAID_LANGUAGES": "zh",
            "DEFAULT_VOICE": "maid-k2-3481-zh",
            "ORT_THREADS": "1",
            "TTS_SPEED": "0.9",
            "TTS_SEED": "7",
            "TTS_MAX_TEXT_CHARS": "400",
            "MAX_CONCURRENCY": "2",
            "MAX_QUEUE": "0",
            "SYNTHESIS_TIMEOUT_SECONDS": "12.5",
            "WYOMING_ZEROCONF": "yes",
            "WYOMING_ZEROCONF_NAME": "kitchen-tts",
            "WYOMING_ZEROCONF_HOST": "192.168.1.20",
            "LOG_LEVEL": "debug",
        }
    )
    assert settings.host == "127.0.0.1"
    assert settings.port == 10301
    assert str(settings.model_dir) == "/models"
    assert settings.languages == ("zh",)
    assert settings.default_language == "zh"
    assert settings.ort_threads == 1
    assert settings.speed == 0.9
    assert settings.seed == 7
    assert settings.max_text_chars == 400
    assert settings.max_concurrency == 2
    assert settings.max_queue == 0
    assert settings.synthesis_timeout == 12.5
    assert settings.zeroconf is True
    assert settings.zeroconf_name == "kitchen-tts"
    assert settings.zeroconf_host == "192.168.1.20"
    assert settings.log_level == "DEBUG"
