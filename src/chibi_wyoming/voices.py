"""mili-tts voice catalogue and Wyoming voice request routing.

The mili-tts v0.3.1 bilingual model is one frozen ``zh-en-l1-1`` trunk with a
126 KiB FiLM voice adapter (``.film.gguf``) per voice. Every voice speaks both
Mandarin (``zh-CN``) and US English (``en-US``); switching voice means choosing
one of the installed adapters.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

VOICE_NAMES = ("suqing", "linxi", "luchuan")
VOICE_DESCRIPTIONS = {
    "suqing": "苏晴 · warm female Mandarin/English voice · mili-tts Q8_0",
    "linxi": "林溪 · expressive female Mandarin/English voice · mili-tts Q8_0",
    "luchuan": "陆川 · clear male Mandarin/English voice · mili-tts Q8_0",
}
VOICE_LANGUAGES = {voice: ("zh-CN", "en-US") for voice in VOICE_NAMES}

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


def normalize_voice_name(name: str) -> str | None:
    candidate = name.strip().lower()
    return candidate if candidate in VOICE_NAMES else None


def normalize_language(language: str) -> str | None:
    return _LANGUAGE_ALIASES.get(language.strip().lower().replace("_", "-"))


def resolve_voice(
    voice: VoiceRequest | Any | None,
    *,
    installed: Iterable[str],
    default_voice: str,
) -> str:
    """Resolve a request to an installed voice adapter name.

    Voice name has priority, then language, then the configured default. An
    explicitly requested but unavailable value never silently falls back.
    Because every installed mili-tts voice is bilingual, a language-only
    request selects the configured default voice.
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
        selected = normalize_voice_name(str(name))
        if selected is None:
            offered = ", ".join(v for v in VOICE_NAMES if v in available)
            raise VoiceResolutionError(
                f"Unknown voice {name!r}. Available voices: {offered}."
            )
        if selected not in available:
            raise VoiceResolutionError(
                f"Voice {str(name)!r} is not installed in this image."
            )
        return selected

    if language not in (None, ""):
        selected_language = normalize_language(str(language))
        if selected_language is None:
            raise VoiceResolutionError(
                f"Unsupported language {language!r}. Supported languages: zh-CN, en-US."
            )
        if default_voice not in available:
            raise VoiceResolutionError(
                f"Default voice {default_voice!r} is not installed."
            )
        return default_voice

    if default_voice not in available:
        # load_settings validates this; keep the guard for direct callers.
        raise VoiceResolutionError(f"Default voice {default_voice!r} is not installed.")
    return default_voice
