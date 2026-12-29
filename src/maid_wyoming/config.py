"""Environment-driven configuration for the Wyoming service."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .voices import VOICE_IDS, language_for_voice_id, voice_id_for_language

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 10300
DEFAULT_MODEL_DIR = Path("/opt/maid-k2/model")
DEFAULT_MAX_TEXT_CHARS = 2000
DEFAULT_CONCURRENCY = 1
DEFAULT_MAX_QUEUE = 8
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_ORT_THREADS = 2
DEFAULT_SPEED = 1.0
DEFAULT_SEED = 42
DEFAULT_ZEROCONF_NAME = "chibi-tts-docker"

_SUPPORTED_LANGUAGES = ("zh", "en")
_ZEROCONF_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_TRUE = frozenset(("1", "true", "yes", "on"))
_FALSE = frozenset(("0", "false", "no", "off"))


class ConfigError(ValueError):
    """An environment variable has an invalid value."""


@dataclass(frozen=True)
class Settings:
    """Validated settings consumed by the service."""

    host: str
    port: int
    model_dir: Path
    languages: tuple[str, ...]
    default_language: str
    ort_threads: int
    speed: float
    seed: int
    max_text_chars: int
    max_concurrency: int
    max_queue: int
    synthesis_timeout: float
    zeroconf: bool
    zeroconf_name: str
    zeroconf_host: str | None
    log_level: str

    @property
    def default_voice(self) -> str:
        return voice_id_for_language(self.default_language)


def _get(env: Mapping[str, str], name: str, default: str) -> str:
    value = env.get(name)
    return default if value is None or value == "" else value


def _parse_int(
    env: Mapping[str, str], name: str, default: int, low: int, high: int
) -> int:
    raw = _get(env, name, str(default))
    try:
        value = int(raw, 10)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}, got {value}")
    return value


def _parse_float(
    env: Mapping[str, str], name: str, default: float, low: float, high: float
) -> float:
    raw = _get(env, name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    # NaN compares false against both bounds.
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}, got {raw!r}")
    return value


def _parse_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _get(env, name, "true" if default else "false").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _parse_languages(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = env.get("MAID_LANGUAGES", "zh,en")
    parts = [part.strip().lower() for part in raw.split(",")]
    if not parts or any(part not in _SUPPORTED_LANGUAGES for part in parts):
        raise ConfigError(
            f"MAID_LANGUAGES must be a comma-separated subset of "
            f"{','.join(_SUPPORTED_LANGUAGES)}, got {raw!r}"
        )
    # Preserve order while removing duplicates.
    languages = tuple(dict.fromkeys(parts))
    if not languages:
        raise ConfigError("MAID_LANGUAGES must contain at least one language")
    return languages


def _parse_default_language(env: Mapping[str, str], languages: tuple[str, ...]) -> str:
    raw = env.get("DEFAULT_VOICE", "").strip()
    if raw:
        language = language_for_voice_id(raw)
        if language is None:
            raise ConfigError(
                f"DEFAULT_VOICE must be one of {', '.join(VOICE_IDS.values())}, got {raw!r}"
            )
        if language not in languages:
            raise ConfigError(
                f"DEFAULT_VOICE {raw!r} selects a language not present in "
                f"MAID_LANGUAGES={','.join(languages)}"
            )
        return language
    # No explicit default: prefer Mandarin, matching the documented image
    # default, but allow an English-only build to work without extra settings.
    return "zh" if "zh" in languages else languages[0]


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Parse and validate settings from the process environment."""

    source = os.environ if env is None else env

    host = _get(source, "WYOMING_HOST", DEFAULT_HOST).strip()
    if not host or any(char.isspace() for char in host):
        raise ConfigError("WYOMING_HOST must be a non-empty hostname or IP address")

    port = _parse_int(source, "WYOMING_PORT", DEFAULT_PORT, 1, 65535)
    threads = _parse_int(source, "ORT_THREADS", DEFAULT_ORT_THREADS, 1, 64)
    seed = _parse_int(source, "TTS_SEED", DEFAULT_SEED, 0, 2**31 - 1)
    max_chars = _parse_int(
        source, "TTS_MAX_TEXT_CHARS", DEFAULT_MAX_TEXT_CHARS, 1, 100_000
    )
    concurrency = _parse_int(source, "MAX_CONCURRENCY", DEFAULT_CONCURRENCY, 1, 16)
    max_queue = _parse_int(source, "MAX_QUEUE", DEFAULT_MAX_QUEUE, 0, 100)
    timeout = _parse_float(
        source, "SYNTHESIS_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS, 0.1, 600.0
    )
    speed = _parse_float(source, "TTS_SPEED", DEFAULT_SPEED, 0.5, 2.0)

    languages = _parse_languages(source)
    default_language = _parse_default_language(source, languages)

    zeroconf = _parse_bool(source, "WYOMING_ZEROCONF", False)
    zeroconf_name = _get(source, "WYOMING_ZEROCONF_NAME", DEFAULT_ZEROCONF_NAME).strip()
    if not _ZEROCONF_NAME.fullmatch(zeroconf_name):
        raise ConfigError(
            "WYOMING_ZEROCONF_NAME must be a single DNS label of 1-63 letters, "
            "digits or hyphens (no dots)"
        )
    zeroconf_host_raw = source.get("WYOMING_ZEROCONF_HOST", "").strip()
    zeroconf_host = zeroconf_host_raw or None

    log_level = _get(source, "LOG_LEVEL", "INFO").strip().upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ConfigError(
            "LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR or CRITICAL"
        )

    model_dir = Path(
        _get(source, "MAID_MODEL_DIR", str(DEFAULT_MODEL_DIR))
    ).expanduser()

    return Settings(
        host=host,
        port=port,
        model_dir=model_dir,
        languages=languages,
        default_language=default_language,
        ort_threads=threads,
        speed=speed,
        seed=seed,
        max_text_chars=max_chars,
        max_concurrency=concurrency,
        max_queue=max_queue,
        synthesis_timeout=timeout,
        zeroconf=zeroconf,
        zeroconf_name=zeroconf_name,
        zeroconf_host=zeroconf_host,
        log_level=log_level,
    )
