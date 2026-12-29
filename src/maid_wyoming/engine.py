"""Thin wrapper around the pinned upstream ONNX Runtime implementation."""

from __future__ import annotations

import importlib.util
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np

LOGGER = logging.getLogger(__name__)
SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2
CHANNELS = 1
PRECISION = "int4"
_WARM_UP_TEXT = {"zh": "你好。", "en": "Hello."}


class EngineLoadError(RuntimeError):
    """A model asset or ONNX Runtime session could not be loaded."""


class InvalidTextError(ValueError):
    """The upstream front end found no valid speech in the input text."""


class EngineFailureError(RuntimeError):
    """Inference failed for a reason other than the input text."""


@dataclass(frozen=True)
class AudioResult:
    """Raw PCM ready to be placed in Wyoming audio-chunk payloads."""

    pcm: bytes
    sample_rate: int = SAMPLE_RATE
    duration_seconds: float = 0.0


def _load_upstream(model_dir: Path) -> ModuleType:
    path = model_dir / "examples" / "speak.py"
    if not path.is_file():
        raise EngineLoadError(f"upstream inference module is missing: {path}")
    # A stable, private module name avoids colliding with an installed package
    # named "examples"; the file itself remains byte-identical to upstream.
    module_name = "maid_k2_upstream_speak"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise EngineLoadError(f"cannot import upstream inference module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise EngineLoadError(f"failed to initialize upstream module: {exc}") from exc
    if not hasattr(module, "Speaker"):
        raise EngineLoadError("upstream inference module does not define Speaker")
    return module


class SpeechEngine:
    """Synchronous, thread-pool-friendly CPU inference for installed languages."""

    def __init__(
        self,
        model_dir: Path,
        languages: Iterable[str],
        *,
        threads: int = 2,
        speed: float = 1.0,
        seed: int = 42,
    ) -> None:
        self.model_dir = model_dir.expanduser().resolve()
        self.languages = tuple(dict.fromkeys(languages))
        self.speed = float(speed)
        self.seed = int(seed)
        if not self.model_dir.is_dir():
            raise EngineLoadError(
                f"model directory does not exist: {self.model_dir}. "
                "Run scripts/fetch_model.py or set MAID_MODEL_DIR."
            )
        self._upstream = _load_upstream(self.model_dir)
        self._speakers: dict[str, Any] = {}
        for language in self.languages:
            weight = self.model_dir / language / "onnx" / f"{PRECISION}.onnx"
            if not weight.is_file():
                raise EngineLoadError(
                    f"{language} model weight is missing: {weight}. "
                    f"Was MAID_LANGUAGES={','.join(self.languages)} fetched?"
                )
            try:
                self._speakers[language] = self._upstream.Speaker(
                    language, PRECISION, threads=threads
                )
            except Exception as exc:
                raise EngineLoadError(
                    f"failed to load {language} {PRECISION} model: {exc}"
                ) from exc
            LOGGER.info("Loaded %s %s ONNX model", language, PRECISION)

    def warm_up(self) -> None:
        """Run one short synthesis per model to surface failures before ready."""

        for language in self.languages:
            result = self.synthesize(language, _WARM_UP_TEXT[language])
            LOGGER.info(
                "Warm-up %s completed: %.2f seconds of audio",
                language,
                result.duration_seconds,
            )

    def synthesize(self, language: str, text: str) -> AudioResult:
        """Synthesize text and return normalized little-endian signed PCM-16."""

        speaker = self._speakers.get(language)
        if speaker is None:
            raise EngineFailureError(f"language {language!r} is not loaded")
        try:
            samples = speaker.synthesize(text, speed=self.speed, seed=self.seed)
        except ValueError as exc:
            raise InvalidTextError("text could not be synthesized") from exc
        except Exception as exc:
            raise EngineFailureError("speech inference failed") from exc

        try:
            array = np.asarray(samples)
            if array.ndim != 1 or array.size == 0:
                raise ValueError("model returned an empty or non-mono waveform")
            if not np.isfinite(array).all():
                raise ValueError("model returned a non-finite waveform")
            # Identical conversion to the upstream save() helper, without its
            # WAV/RIFF header. Wyoming transports raw PCM in audio-chunk.
            pcm = np.clip(np.rint(array * 32768), -32768, 32767).astype("<i2").tobytes()
        except Exception as exc:
            raise EngineFailureError("audio conversion failed") from exc
        if not pcm:
            raise EngineFailureError("audio conversion produced no samples")
        return AudioResult(
            pcm=pcm,
            sample_rate=SAMPLE_RATE,
            duration_seconds=len(pcm) / (SAMPLE_WIDTH * CHANNELS * SAMPLE_RATE),
        )
