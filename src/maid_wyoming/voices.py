"""Voice identifiers, language tags, and request routing."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

VOICE_IDS = {"zh": "maid-k2-3481-zh", "en": "maid-k2-3481-en"}
LANGUAGE_TAGS = {"zh": "zh-CN", "en": "en-US"}
VOICE_DESCRIPTIONS = {
    "zh": "普通话 · Maid K2-3481 · INT4",
    "en": "US English · Maid K2-3481 · INT4",
}

_NAMES = {value: language for language, value in VOICE_IDS.items()}
_LANGUAGE_ALIASES = {
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "zh-hans-cn": "zh",
    "cmn": "zh",
    "en": "en",
    "en-us": "en",
}


@dataclass(frozen=True)
class VoiceRequest:
    """The fields of a Wyoming SynthesizeVoice that this service inspects."""

    name: str | None = None
    language: str | None = None
    speaker: str | None = None


class VoiceResolutionError(ValueError):
    """The client asked for a voice or language this image cannot provide."""

    def __init__(self, message: str, code: str = "invalid_voice") -> None:
        super().__init__(message)
        self.code = code


def voice_id_for_language(language: str) -> str:
    return VOICE_IDS[language]


def language_for_voice_id(voice_id: str) -> str | None:
    return _NAMES.get(voice_id.strip().lower())


def normalize_language(language: str) -> str | None:
    return _LANGUAGE_ALIASES.get(language.strip().lower().replace("_", "-"))


def resolve_language(
    voice: VoiceRequest | Any | None,
    *,
    installed: Iterable[str],
    default_language: str,
) -> str:
    """Resolve a request to an installed model.

    Voice name has priority, then language, then the configured default. An
    explicitly requested but unavailable value never silently falls back.
    """

    available = set(installed)
    name = getattr(voice, "name", None) if voice is not None else None
    language = getattr(voice, "language", None) if voice is not None else None
    speaker = getattr(voice, "speaker", None) if voice is not None else None

    if speaker not in (None, ""):
        raise VoiceResolutionError(
            "This voice does not have selectable speakers; omit 'speaker'.",
            code="unsupported_speaker",
        )

    if name not in (None, ""):
        selected = language_for_voice_id(str(name))
        if selected is None:
            offered = ", ".join(
                VOICE_IDS[lang] for lang in VOICE_IDS if lang in available
            )
            raise VoiceResolutionError(
                f"Unknown voice {name!r}. Available voices: {offered}."
            )
        if selected not in available:
            raise VoiceResolutionError(
                f"Voice {str(name)!r} is not installed in this image."
            )
        return selected

    if language not in (None, ""):
        selected = normalize_language(str(language))
        if selected is None:
            raise VoiceResolutionError(
                f"Unsupported language {language!r}. Supported languages: zh-CN, en-US."
            )
        if selected not in available:
            raise VoiceResolutionError(
                f"Language {language!r} is not installed in this image."
            )
        return selected

    if default_language not in available:
        # load_settings validates this; keep the guard for direct callers.
        raise VoiceResolutionError(
            f"Default language {default_language!r} is not installed."
        )
    return default_language
