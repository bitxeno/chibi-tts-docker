"""Bridge to the native mili-tts v0.3.1 runner (GGUF + FiLM voice adapters).

The heavy lifting (zh/en frontends, mili-yomi-zh, frozen trunk and the
hot-swappable 126 KiB FiLM voice adapters) lives in the Rust binary
``native/mili-tts-runner``. This module starts that binary once as a
long-lived child process, sends one JSON request line per synthesis and
reads back a JSON header plus raw signed 16-bit mono PCM.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

LOGGER = logging.getLogger(__name__)
SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2
CHANNELS = 1

TRUNK_RELATIVE = Path("mili-tts-zh-en/mili-tts-zh-en-v0.3.0-trunk-pn1p0-q8_0.gguf")
YOMI_RELATIVE = Path("mili-yomi-zh/mili-yomi-zh-q8_0.gguf")


def voice_adapter_relative(voice: str) -> Path:
    """Relative path of one voice's FiLM adapter inside the model directory."""

    return Path("mili-tts-zh-en") / (
        f"mili-tts-zh-en-v0.3.0-{voice}-pn1p0-q8_0.film.gguf"
    )


class EngineLoadError(RuntimeError):
    """A model asset or the native mili-tts runner could not be loaded."""


class InvalidTextError(ValueError):
    """The mili-tts front end found no valid speech in the input text."""


class EngineFailureError(RuntimeError):
    """Inference failed for a reason other than the input text."""


@dataclass(frozen=True)
class AudioResult:
    """Raw PCM ready to be placed in Wyoming audio-chunk payloads."""

    pcm: bytes
    sample_rate: int = SAMPLE_RATE
    duration_seconds: float = 0.0


def _resolve_runner(runner_bin: Path | str | None) -> Path:
    raw = runner_bin if runner_bin is not None else os.environ.get("MILI_RUNNER_BIN")
    candidate = Path(raw) if raw else Path("mili-tts-runner")
    if candidate.exists():
        return candidate.expanduser().resolve()
    found = shutil.which(str(candidate))
    if found:
        return Path(found).resolve()
    raise EngineLoadError(
        f"mili-tts runner executable not found: {candidate}. "
        "Build native/mili-tts-runner or set MILI_RUNNER_BIN."
    )


def _read_exact(stream: IO[bytes], size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    return bytes(chunks)


class SpeechEngine:
    """Synchronous, thread-pool-friendly CPU inference for installed voices."""

    def __init__(
        self,
        model_dir: Path,
        voices: Iterable[str],
        *,
        runner_bin: Path | str | None = None,
        speed: float = 1.0,
        seed: int = 42,
    ) -> None:
        self.model_dir = Path(model_dir).expanduser().resolve()
        self.voices = tuple(dict.fromkeys(voices))
        self.speed = float(speed)
        self.seed = int(seed)
        self.runner_bin = _resolve_runner(runner_bin)
        if not self.model_dir.is_dir():
            raise EngineLoadError(
                f"model directory does not exist: {self.model_dir}. "
                "Run scripts/fetch_model.py or set MILI_MODEL_DIR."
            )
        for relative in (TRUNK_RELATIVE, YOMI_RELATIVE):
            path = self.model_dir / relative
            if not path.is_file():
                raise EngineLoadError(f"model file is missing: {path}")
        for voice in self.voices:
            path = self.model_dir / voice_adapter_relative(voice)
            if not path.is_file():
                raise EngineLoadError(f"voice adapter is missing: {path}")

        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._request_id = 0
        self._start()

    def _start(self) -> None:
        command = [
            str(self.runner_bin),
            "--model-dir",
            str(self.model_dir),
            "--voices",
            ",".join(self.voices),
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise EngineLoadError(
                f"cannot start mili-tts runner {self.runner_bin}: {exc}"
            ) from exc
        assert process.stdout is not None
        line = process.stdout.readline()
        if not line:
            detail = ""
            if process.stderr is not None:
                detail = process.stderr.read().decode("utf-8", "replace").strip()
            process.wait(timeout=5)
            raise EngineLoadError(
                f"mili-tts runner exited during startup: {detail or 'no output'}"
            )
        try:
            hello = json.loads(line)
        except json.JSONDecodeError as exc:
            process.kill()
            raise EngineLoadError(
                f"mili-tts runner returned an invalid handshake: {line!r}"
            ) from exc
        if not hello.get("ok") or hello.get("voices") != list(self.voices):
            process.kill()
            raise EngineLoadError(f"mili-tts runner handshake mismatch: {hello!r}")
        sample_rate = int(hello.get("sample_rate", 0))
        if sample_rate != SAMPLE_RATE:
            process.kill()
            raise EngineLoadError(
                f"mili-tts runner sample rate {sample_rate} != {SAMPLE_RATE}"
            )
        self._process = process
        LOGGER.info(
            "mili-tts runner ready (voices=%s, sample_rate=%d)",
            ",".join(self.voices),
            sample_rate,
        )

    def _ensure_started(self) -> None:
        if self._process is None or self._process.poll() is not None:
            self._process = None
            self._start()

    def warm_up(self) -> None:
        """Run one short synthesis per voice to surface failures before ready."""

        for voice in self.voices:
            result = self.synthesize(voice, "你好。")
            LOGGER.info(
                "Warm-up %s completed: %.2f seconds of audio",
                voice,
                result.duration_seconds,
            )

    def synthesize(self, voice: str, text: str) -> AudioResult:
        """Synthesize text with `voice` and return little-endian signed PCM-16."""

        if voice not in self.voices:
            raise EngineFailureError(f"voice {voice!r} is not loaded")

        with self._lock:
            self._ensure_started()
            process = self._process
            assert process is not None and process.stdin is not None
            assert process.stdout is not None
            self._request_id += 1
            request = {
                "text": text,
                "voice": voice,
                "speed": self.speed,
                "seed": self.seed,
            }
            try:
                process.stdin.write(
                    json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n"
                )
                process.stdin.flush()
                line = process.stdout.readline()
            except (BrokenPipeError, OSError) as exc:
                raise EngineFailureError("mili-tts runner pipe failed") from exc
            if not line:
                raise EngineFailureError("mili-tts runner exited unexpectedly")
            try:
                response: Any = json.loads(line)
            except json.JSONDecodeError as exc:
                raise EngineFailureError(
                    "mili-tts runner returned invalid JSON"
                ) from exc
            if not response.get("ok"):
                code = response.get("code")
                if code == "invalid_text":
                    raise InvalidTextError("text could not be synthesized")
                raise EngineFailureError(
                    f"mili-tts runner error: {response.get('message', code)}"
                )
            pcm_bytes = int(response.get("pcm_bytes", -1))
            if pcm_bytes < 0:
                raise EngineFailureError("mili-tts runner returned no pcm length")
            pcm = _read_exact(process.stdout, pcm_bytes)
            if len(pcm) != pcm_bytes:
                raise EngineFailureError("mili-tts runner returned a short pcm frame")
            if not pcm:
                raise EngineFailureError("mili-tts runner returned no samples")
            return AudioResult(
                pcm=pcm,
                sample_rate=int(response.get("sample_rate", SAMPLE_RATE)),
                duration_seconds=float(
                    response.get(
                        "duration_seconds",
                        len(pcm) / (SAMPLE_WIDTH * CHANNELS * SAMPLE_RATE),
                    )
                ),
            )

    def close(self) -> None:
        """Stop the runner process; a later synthesize transparently restarts it."""

        with self._lock:
            process = self._process
            self._process = None
            if process is None:
                return
            try:
                if process.stdin is not None:
                    process.stdin.close()
                process.wait(timeout=3)
            except Exception:  # noqa: BLE001 - best effort shutdown
                try:
                    process.terminate()
                    process.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    process.kill()
                    process.wait(timeout=3)

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.close()
