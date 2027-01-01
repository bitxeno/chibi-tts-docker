from __future__ import annotations

import asyncio
import threading

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Describe, Info

from chibi_wyoming.engine import InvalidTextError
from chibi_wyoming.server import AUDIO_CHUNK_BYTES, ChibiServer

from .conftest import (
    FakeEngine,
    audio_from_events,
    describe,
    make_settings,
    request_events,
)


def test_describe_advertises_bilingual_tts() -> None:
    async def scenario() -> None:
        server = ChibiServer(make_settings(), FakeEngine())
        await server.start()
        try:
            event = await describe("127.0.0.1", server.bound_port)
            assert Info.is_type(event.type)
            info = Info.from_event(event)
            assert len(info.tts) == 1
            program = info.tts[0]
            assert program.name == "chibi-tts"
            assert program.installed is True
            assert program.supports_synthesize_streaming is False
            assert program.attribution.url.endswith("/kevinzhow/mili-tts")
            assert [voice.name for voice in program.voices] == [
                "suqing",
                "linxi",
                "luchuan",
            ]
            assert [voice.languages for voice in program.voices] == [
                ["zh-CN", "en-US"],
                ["zh-CN", "en-US"],
                ["zh-CN", "en-US"],
            ]
            assert all(voice.installed for voice in program.voices)
            assert program.description and "mili-tts" in program.description
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_describe_only_advertises_installed_voice() -> None:
    async def scenario() -> None:
        server = ChibiServer(make_settings(MILI_VOICES="linxi"), FakeEngine())
        await server.start()
        try:
            info = Info.from_event(await describe("127.0.0.1", server.bound_port))
            assert [voice.name for voice in info.tts[0].voices] == ["linxi"]
            assert [voice.languages for voice in info.tts[0].voices] == [
                ["zh-CN", "en-US"]
            ]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_synthesize_returns_start_chunks_stop_and_pcm() -> None:
    async def scenario() -> None:
        pcm = bytes(range(256)) * 40
        engine = FakeEngine(pcm=pcm)
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            text = "主人，你好！"
            events = await request_events(
                "127.0.0.1",
                server.bound_port,
                text,
                voice={"name": "suqing"},
            )
            start_event, chunks, received = audio_from_events(events)
            start = AudioStart.from_event(start_event)
            assert (start.rate, start.width, start.channels) == (24000, 2, 1)
            converted = [AudioChunk.from_event(chunk) for chunk in chunks]
            assert all(chunk.rate == 24000 for chunk in converted)
            assert all(chunk.width == 2 and chunk.channels == 1 for chunk in converted)
            assert [len(chunk.audio) for chunk in converted] == [4096, 4096, 2048]
            assert max(len(chunk.audio) for chunk in converted) <= AUDIO_CHUNK_BYTES
            assert received == pcm
            assert engine.calls == [("suqing", text)]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_voice_language_field_routes_without_name() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            events = await request_events(
                "127.0.0.1",
                server.bound_port,
                "Hello!",
                voice={"language": "en-US"},
            )
            assert AudioStop.is_type(events[-1].type)
            assert engine.calls == [("suqing", "Hello!")]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_no_voice_uses_configured_default() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        server = ChibiServer(make_settings(DEFAULT_VOICE="linxi"), engine)
        await server.start()
        try:
            events = await request_events("127.0.0.1", server.bound_port, "Hello!")
            assert AudioStop.is_type(events[-1].type)
            assert engine.calls == [("linxi", "Hello!")]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_voice_name_switches_between_installed_voices() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            for name in ("suqing", "linxi", "luchuan"):
                events = await request_events(
                    "127.0.0.1",
                    server.bound_port,
                    "你好！",
                    voice={"name": name},
                )
                assert AudioStop.is_type(events[-1].type)
            assert engine.calls == [
                ("suqing", "你好！"),
                ("linxi", "你好！"),
                ("luchuan", "你好！"),
            ]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_invalid_voice_returns_protocol_error_without_call() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            events = await request_events(
                "127.0.0.1",
                server.bound_port,
                "Hello!",
                voice={"name": "does-not-exist"},
            )
            assert len(events) == 1
            assert Error.is_type(events[0].type)
            error = Error.from_event(events[0])
            assert error.code == "invalid_voice"
            assert "suqing" in error.text
            assert engine.calls == []
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_input_validation_and_error_codes() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        settings = make_settings(TTS_MAX_TEXT_CHARS="8", MILI_VOICES="suqing")
        server = ChibiServer(settings, engine)
        await server.start()
        try:
            port = server.bound_port
            cases = [
                ("   ", None, "invalid_text"),
                ("a\x00b", None, "invalid_text"),
                ("123456789", None, "text_too_long"),
                ("你好", {"language": "ja-JP"}, "invalid_voice"),
                ("Hello", {"name": "linxi"}, "invalid_voice"),
                ("你好", {"speaker": "someone"}, "unsupported_speaker"),
            ]
            for text, voice, code in cases:
                events = await request_events("127.0.0.1", port, text, voice=voice)
                assert Error.is_type(events[0].type), (text, voice, events)
                assert Error.from_event(events[0]).code == code, (text, voice, events)
            assert engine.calls == []
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_ssml_is_rejected() -> None:
    async def scenario() -> None:
        engine = FakeEngine()
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            events = await request_events(
                "127.0.0.1",
                server.bound_port,
                "<speak>Hello</speak>",
                text_format="ssml",
            )
            assert Error.is_type(events[0].type)
            assert Error.from_event(events[0]).code == "unsupported_text_format"
            assert engine.calls == []
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_engine_input_error_is_reported_as_invalid_text() -> None:
    async def scenario() -> None:
        engine = FakeEngine(error=InvalidTextError("internal details"))
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            events = await request_events("127.0.0.1", server.bound_port, "!!??")
            assert Error.is_type(events[0].type)
            error = Error.from_event(events[0])
            assert error.code == "invalid_text"
            assert "internal details" not in error.text
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_engine_failure_does_not_leak_internals() -> None:
    async def scenario() -> None:
        engine = FakeEngine(error=RuntimeError("secret stack detail"))
        server = ChibiServer(make_settings(), engine)
        await server.start()
        try:
            events = await request_events("127.0.0.1", server.bound_port, "Hello")
            assert Error.is_type(events[0].type)
            error = Error.from_event(events[0])
            assert error.code == "internal_error"
            assert "secret" not in error.text
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_unsupported_events_are_dropped_and_connection_stays_usable() -> None:
    async def scenario() -> None:
        server = ChibiServer(make_settings(), FakeEngine())
        await server.start()
        try:
            port = server.bound_port
            async with AsyncTcpClient(
                "127.0.0.1", port, connect_timeout=2, read_timeout=2
            ) as client:
                await client.write_event(Event(type="future-event", data={}))
                await client.write_event(Describe().event())
                event = await client.read_event()
                assert event is not None and Info.is_type(event.type)

                await client.write_event(Event(type="synthesize", data={}))
                event = await client.read_event()
                assert event is not None and Error.is_type(event.type)
                assert Error.from_event(event).code == "invalid_request"

                await client.write_event(Describe().event())
                event = await client.read_event()
                assert event is not None and Info.is_type(event.type)
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_busy_request_is_rejected_without_unbounded_queueing() -> None:
    async def scenario() -> None:
        started = threading.Event()
        release = threading.Event()
        engine = FakeEngine(started=started, release=release)
        settings = make_settings(
            MAX_CONCURRENCY="1", MAX_QUEUE="0", SYNTHESIS_TIMEOUT_SECONDS="5"
        )
        server = ChibiServer(settings, engine)
        await server.start()
        first = asyncio.create_task(
            request_events("127.0.0.1", server.bound_port, "first")
        )
        try:
            assert await asyncio.to_thread(started.wait, 2.0)
            second = await request_events("127.0.0.1", server.bound_port, "second")
            assert Error.is_type(second[0].type)
            assert Error.from_event(second[0]).code == "busy"
            release.set()
            first_events = await asyncio.wait_for(first, timeout=3)
            assert AudioStop.is_type(first_events[-1].type)
            assert engine.calls == [("suqing", "first")]
        finally:
            release.set()
            if not first.done():
                first.cancel()
            await server.stop()

    asyncio.run(scenario())


def test_timed_out_job_is_bounded_and_service_recovers() -> None:
    async def scenario() -> None:
        engine = FakeEngine(delays=[0.3, 0.0])
        settings = make_settings(
            MAX_CONCURRENCY="1",
            MAX_QUEUE="0",
            SYNTHESIS_TIMEOUT_SECONDS="0.1",
        )
        server = ChibiServer(settings, engine)
        await server.start()
        try:
            first = await request_events("127.0.0.1", server.bound_port, "first")
            assert Error.is_type(first[0].type)
            assert Error.from_event(first[0]).code == "timeout"
            # The native call cannot be interrupted; wait until its slot is
            # actually released before checking recovery.
            await asyncio.sleep(0.35)
            second = await request_events("127.0.0.1", server.bound_port, "second")
            assert AudioStop.is_type(second[-1].type)
            assert [call[1] for call in engine.calls] == ["first", "second"]
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_healthcheck_handshake_and_failure(monkeypatch) -> None:
    from chibi_wyoming.healthcheck import check, main

    async def healthy() -> None:
        server = ChibiServer(make_settings(), FakeEngine())
        await server.start()
        try:
            monkeypatch.setenv("WYOMING_HOST", "127.0.0.1")
            monkeypatch.setenv("WYOMING_PORT", str(server.bound_port))
            await check(timeout=1)
        finally:
            await server.stop()

    asyncio.run(healthy())
    monkeypatch.setenv("WYOMING_PORT", "1")
    assert main() == 1
