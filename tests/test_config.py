from __future__ import annotations

import pytest

from chibi_wyoming.config import ConfigError, Settings, load_settings


def test_defaults_are_all_voices_with_suqing_default() -> None:
    settings = load_settings({})
    assert isinstance(settings, Settings)
    assert settings.host == "0.0.0.0"
    assert settings.port == 10300
    assert settings.voices == ("suqing", "linxi", "luchuan")
    assert settings.default_voice == "suqing"
    assert settings.zeroconf is False
    assert settings.max_concurrency == 1
    assert settings.max_queue == 8
    assert settings.synthesis_timeout == 60.0


def test_voice_subset_defaults_to_its_first_voice() -> None:
    settings = load_settings({"MILI_VOICES": "linxi"})
    assert settings.voices == ("linxi",)
    assert settings.default_voice == "linxi"


def test_voice_order_is_kept_and_duplicates_removed() -> None:
    settings = load_settings({"MILI_VOICES": "LINXI, luchuan ,suqing, linxi"})
    assert settings.voices == ("linxi", "luchuan", "suqing")
    assert settings.default_voice == "linxi"


def test_explicit_default_voice_overrides_first_voice() -> None:
    settings = load_settings({"DEFAULT_VOICE": "luchuan"})
    assert settings.default_voice == "luchuan"


def test_explicit_default_voice_is_case_insensitive() -> None:
    settings = load_settings({"DEFAULT_VOICE": "LINXI"})
    assert settings.default_voice == "linxi"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WYOMING_HOST", "bad host"),
        ("WYOMING_PORT", "0"),
        ("WYOMING_PORT", "65536"),
        ("WYOMING_PORT", "nope"),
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
        ("MILI_VOICES", ""),
        ("MILI_VOICES", "suqing,unknown"),
        ("MILI_VOICES", "suqing,"),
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


def test_default_voice_must_be_in_installed_voices() -> None:
    with pytest.raises(ConfigError, match="DEFAULT_VOICE"):
        load_settings({"MILI_VOICES": "suqing", "DEFAULT_VOICE": "linxi"})


def test_valid_overrides() -> None:
    settings = load_settings(
        {
            "WYOMING_HOST": "127.0.0.1",
            "WYOMING_PORT": "10301",
            "MILI_MODEL_DIR": "/models",
            "MILI_RUNNER_BIN": "/usr/local/bin/mili-tts-runner",
            "MILI_VOICES": "linxi,suqing",
            "DEFAULT_VOICE": "linxi",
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
    assert str(settings.runner_bin) == "/usr/local/bin/mili-tts-runner"
    assert settings.voices == ("linxi", "suqing")
    assert settings.default_voice == "linxi"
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
