from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from wyoming.audio import AudioChunk, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Describe
from wyoming.tts import Synthesize

from chibi_wyoming.config import Settings, load_settings
from chibi_wyoming.engine import AudioResult

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = PROJECT_ROOT / ".cache" / "model"
RUNNER_BIN = (
    PROJECT_ROOT
    / "native"
    / "mili-tts-runner"
    / "target"
    / "release"
    / "mili-tts-runner"
)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_settings(**overrides: Any) -> Settings:
    env = {
        "WYOMING_HOST": "127.0.0.1",
        "WYOMING_PORT": str(free_port()),
        "MILI_MODEL_DIR": str(MODEL_DIR),
        "MILI_RUNNER_BIN": str(RUNNER_BIN),
        "LOG_LEVEL": "DEBUG",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return load_settings(env)


class FakeEngine:
    """Deterministic synchronous engine used by protocol tests."""

    def __init__(
        self,
        *,
        pcm: bytes | None = None,
        error: Exception | None = None,
        delays: Iterable[float] = (),
        started: threading.Event | None = None,
        release: threading.Event | None = None,
    ) -> None:
        self.pcm = bytes(range(256)) * 40 if pcm is None else pcm
        self.error = error
        self.delays = list(delays)
        self.started = started
        self.release = release
        self.calls: list[tuple[str, str]] = []

    def synthesize(self, voice: str, text: str) -> AudioResult:
        self.calls.append((voice, text))
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            self.release.wait(timeout=5)
        if self.delays:
            time.sleep(self.delays.pop(0))
        if self.error is not None:
            raise self.error
        return AudioResult(
            pcm=self.pcm,
            sample_rate=24000,
            duration_seconds=len(self.pcm) / (2 * 24000),
        )


async def describe(host: str, port: int) -> Event:
    async with AsyncTcpClient(host, port, connect_timeout=2, read_timeout=2) as client:
        await client.write_event(Describe().event())
        event = await client.read_event()
        assert event is not None
        return event


async def request_events(
    host: str,
    port: int,
    text: str,
    *,
    voice: dict[str, str] | None = None,
    text_format: str | None = None,
) -> list[Event]:
    synthesize = Synthesize(text=text, text_format=text_format)
    if voice is not None:
        from wyoming.tts import SynthesizeVoice

        synthesize.voice = SynthesizeVoice(**voice)
    events: list[Event] = []
    async with AsyncTcpClient(host, port, connect_timeout=2, read_timeout=5) as client:
        await client.write_event(synthesize.event())
        while True:
            event = await client.read_event()
            if event is None:
                break
            events.append(event)
            if AudioStop.is_type(event.type) or Error.is_type(event.type):
                break
    return events


def synthesize(
    host: str,
    port: int,
    text: str,
    *,
    voice: dict[str, str] | None = None,
    text_format: str | None = None,
) -> list[Event]:
    return asyncio.run(
        request_events(host, port, text, voice=voice, text_format=text_format)
    )


def audio_from_events(events: list[Event]) -> tuple[Event, list[Event], bytes]:
    from wyoming.audio import AudioStart

    assert events and AudioStart.is_type(events[0].type), events
    assert AudioStop.is_type(events[-1].type), events
    chunks = [event for event in events[1:-1] if AudioChunk.is_type(event.type)]
    assert len(chunks) == len(events) - 2
    return (
        events[0],
        chunks,
        b"".join(AudioChunk.from_event(chunk).audio for chunk in chunks),
    )
