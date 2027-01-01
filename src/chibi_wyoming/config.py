"""Environment-driven configuration for the Wyoming service."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .voices import VOICE_NAMES

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 10300
DEFAULT_MODEL_DIR = Path("/opt/model")
DEFAULT_RUNNER_BIN = Path("/opt/app/bin/mili-tts-runner")
DEFAULT_MAX_TEXT_CHARS = 2000
DEFAULT_CONCURRENCY = 1
DEFAULT_MAX_QUEUE = 8
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_SPEED = 1.0
DEFAULT_SEED = 42
DEFAULT_ZEROCONF_NAME = "chibi-tts-docker"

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
    runner_bin: Path
    voices: tuple[str, ...]
    default_voice: str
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


def _parse_voices(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = env.get("MILI_VOICES", ",".join(VOICE_NAMES))
    parts = [part.strip().lower() for part in raw.split(",")]
    if not parts or any(part not in VOICE_NAMES for part in parts):
        raise ConfigError(
            f"MILI_VOICES must be a comma-separated subset of "
            f"{','.join(VOICE_NAMES)}, got {raw!r}"
        )
    # Preserve order while removing duplicates.
    voices = tuple(dict.fromkeys(parts))
    if not voices:
        raise ConfigError("MILI_VOICES must contain at least one voice")
    return voices


def _parse_default_voice(env: Mapping[str, str], voices: tuple[str, ...]) -> str:
    raw = env.get("DEFAULT_VOICE", "").strip()
    if raw:
        selected = raw.lower()
        if selected not in VOICE_NAMES:
            raise ConfigError(
                f"DEFAULT_VOICE must be one of {', '.join(VOICE_NAMES)}, got {raw!r}"
            )
        if selected not in voices:
            raise ConfigError(
                f"DEFAULT_VOICE {raw!r} is not present in "
                f"MILI_VOICES={','.join(voices)}"
            )
        return selected
    # No explicit default: the first voice in MILI_VOICES is the default,
    # so an ordered list doubles as the default-voice switch.
    return voices[0]


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Parse and validate settings from the process environment."""

    source = os.environ if env is None else env

    host = _get(source, "WYOMING_HOST", DEFAULT_HOST).strip()
    if not host or any(char.isspace() for char in host):
        raise ConfigError("WYOMING_HOST must be a non-empty hostname or IP address")

    port = _parse_int(source, "WYOMING_PORT", DEFAULT_PORT, 1, 65535)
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

    voices = _parse_voices(source)
    default_voice = _parse_default_voice(source, voices)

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
        _get(source, "MILI_MODEL_DIR", str(DEFAULT_MODEL_DIR))
    ).expanduser()
    runner_bin = Path(
        _get(source, "MILI_RUNNER_BIN", str(DEFAULT_RUNNER_BIN))
    ).expanduser()

    return Settings(
        host=host,
        port=port,
        model_dir=model_dir,
        runner_bin=runner_bin,
        voices=voices,
        default_voice=default_voice,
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
