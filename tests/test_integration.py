from __future__ import annotations

import asyncio
import io
import math
import wave
from pathlib import Path

import numpy as np
import pytest
from wyoming.audio import AudioChunk, AudioStart
from wyoming.error import Error
from wyoming.info import Info

from chibi_wyoming.engine import (
    SAMPLE_RATE,
    TRUNK_RELATIVE,
    YOMI_RELATIVE,
    EngineLoadError,
    SpeechEngine,
    voice_adapter_relative,
)
from chibi_wyoming.server import ChibiServer

from .conftest import (
    MODEL_DIR,
    RUNNER_BIN,
    audio_from_events,
    describe,
    make_settings,
    request_events,
)

pytestmark = pytest.mark.integration

VOICES = ("suqing", "linxi", "luchuan")


def _assets_ready() -> bool:
    if not RUNNER_BIN.is_file():
        return False
    required = [MODEL_DIR / TRUNK_RELATIVE, MODEL_DIR / YOMI_RELATIVE]
    required += [MODEL_DIR / voice_adapter_relative(voice) for voice in VOICES]
    return all(path.is_file() for path in required)


@pytest.fixture(scope="module")
def real_engine() -> SpeechEngine:
    if not _assets_ready():
        pytest.skip(
            "run scripts/fetch_model.py and build native/mili-tts-runner to enable "
            "real-model tests"
        )
    engine = SpeechEngine(MODEL_DIR, VOICES, runner_bin=RUNNER_BIN, speed=1.0, seed=42)
    engine.warm_up()
    yield engine
    engine.close()


def _pcm_array(pcm: bytes) -> np.ndarray:
    assert len(pcm) > 0 and len(pcm) % 2 == 0
    return np.frombuffer(pcm, dtype="<i2")


def _rms(pcm: bytes) -> float:
    samples = _pcm_array(pcm).astype(np.float64)
    return math.sqrt(float(np.mean(samples * samples)))


def _to_wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("voice", "text"),
    [
        ("suqing", "主人，早上好！今天天气不错。"),
        ("linxi", "主人，早上好！今天天气不错。"),
        ("luchuan", "主人，早上好！今天天气不错。"),
        ("suqing", "Good morning, Master. Have a wonderful day."),
    ],
)
def test_real_model_generates_valid_deterministic_pcm(
    real_engine: SpeechEngine, voice: str, text: str
) -> None:
    first = real_engine.synthesize(voice, text)
    second = real_engine.synthesize(voice, text)
    assert first.sample_rate == 24000
    assert 0.3 < first.duration_seconds < 15
    assert len(first.pcm) % 2 == 0
    assert len(first.pcm) == round(first.duration_seconds * 24000) * 2
    assert first.pcm == second.pcm
    samples = _pcm_array(first.pcm)
    assert samples.min() >= -32768 and samples.max() <= 32767
    assert np.count_nonzero(samples) > samples.size // 2
    assert _rms(first.pcm) > 100


def test_real_voices_are_distinct(real_engine: SpeechEngine) -> None:
    text = "主人，早上好！今天天气不错。"
    outputs = {voice: real_engine.synthesize(voice, text).pcm for voice in VOICES}
    assert len(set(outputs.values())) == 3
    assert all(_rms(pcm) > 100 for pcm in outputs.values())


def test_missing_model_directory_is_a_clear_startup_error(tmp_path) -> None:
    with pytest.raises(EngineLoadError, match="model directory does not exist"):
        SpeechEngine(tmp_path / "missing", ("suqing",), runner_bin=RUNNER_BIN)


def test_real_wyoming_end_to_end_and_ha_wav_wrapping(
    real_engine: SpeechEngine, tmp_path: Path
) -> None:
    async def scenario() -> None:
        server = ChibiServer(make_settings(), real_engine)
        await server.start()
        try:
            info = Info.from_event(await describe("127.0.0.1", server.bound_port))
            assert {voice.name for voice in info.tts[0].voices} == set(VOICES)
            requests = [
                ("suqing", "主人，你好！今天想听什么？"),
                ("linxi", "主人，你好！今天想听什么？"),
                ("luchuan", "主人，你好！今天想听什么？"),
                ("suqing", "Hello, Master! How can I help you today?"),
            ]
            for voice_name, text in requests:
                events = await request_events(
                    "127.0.0.1",
                    server.bound_port,
                    text,
                    voice={"name": voice_name},
                )
                assert not any(Error.is_type(event.type) for event in events)
                start_event, chunks, pcm = audio_from_events(events)
                start = AudioStart.from_event(start_event)
                assert (start.rate, start.width, start.channels) == (24000, 2, 1)
                assert all(AudioChunk.is_type(chunk.type) for chunk in chunks)
                assert _rms(pcm) > 100

                # This is the same PCM-to-WAV wrapping Home Assistant's
                # Wyoming TTS integration performs after AudioStop.
                wav_path = tmp_path / f"{voice_name}.wav"
                wav_path.write_bytes(_to_wav(pcm))
                with wave.open(str(wav_path), "rb") as wav:
                    assert wav.getnchannels() == 1
                    assert wav.getsampwidth() == 2
                    assert wav.getframerate() == 24000
                    assert wav.getnframes() == len(pcm) // 2
                    assert wav.readframes(wav.getnframes()) == pcm

            # Home Assistant sends no language/voice when its default is used.
            default_events = await request_events(
                "127.0.0.1", server.bound_port, "默认语音测试。"
            )
            _, _, default_pcm = audio_from_events(default_events)
            assert _rms(default_pcm) > 100
        finally:
            await server.stop()

    asyncio.run(scenario())
