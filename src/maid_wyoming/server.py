"""Wyoming TCP server, synthesis admission control, and optional mDNS."""

from __future__ import annotations

import asyncio
import logging
import signal
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncTcpServer
from wyoming.tts import Synthesize, SynthesizeTextFormat

from . import __version__
from .config import Settings
from .engine import (
    CHANNELS,
    SAMPLE_WIDTH,
    EngineFailureError,
    InvalidTextError,
    SpeechEngine,
)
from .voices import (
    LANGUAGE_TAGS,
    VOICE_DESCRIPTIONS,
    VOICE_IDS,
    VoiceResolutionError,
    resolve_language,
)

LOGGER = logging.getLogger(__name__)
PROGRAM_NAME = "Maid K2-3481 Tiny Voca"
MODEL_URL = "https://huggingface.co/uezo/maid-k2-3481-tiny-voca"
AUDIO_CHUNK_BYTES = 4096


class SynthesisError(Exception):
    """An error that is safe to return to a Wyoming client."""

    def __init__(self, code: str, public_message: str) -> None:
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message


def build_info(settings: Settings) -> Info:
    """Build the Wyoming Info response for the languages baked in the image."""

    attribution = Attribution(name="uezo", url=MODEL_URL)
    voices = [
        TtsVoice(
            name=VOICE_IDS[language],
            attribution=attribution,
            installed=True,
            description=VOICE_DESCRIPTIONS[language],
            version=__version__,
            languages=[LANGUAGE_TAGS[language]],
            speakers=None,
        )
        for language in settings.languages
    ]
    program = TtsProgram(
        name=PROGRAM_NAME,
        attribution=attribution,
        installed=True,
        description=(
            "Offline neural speech synthesis for Home Assistant "
            "(ONNX Runtime CPU, INT4)"
        ),
        version=__version__,
        voices=voices,
        supports_synthesize_streaming=False,
    )
    return Info(tts=[program])


class SynthesisService:
    """Validate, admit, and execute synthesis requests on bounded CPU workers."""

    def __init__(self, settings: Settings, engine: Any) -> None:
        self.settings = settings
        self.engine = engine
        self.info = build_info(settings)
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_concurrency,
            thread_name_prefix="maid-tts",
        )
        self._pending = 0
        self._capacity = settings.max_concurrency + settings.max_queue
        self._closing = False

    def _request_finished(self, future: asyncio.Future[Any]) -> None:
        self._pending -= 1
        # A timed-out or disconnected caller may never await a late failure.
        # Reading it here prevents asyncio's "exception was never retrieved".
        if not future.cancelled():
            future.exception()

    async def synthesize(self, language: str, text: str) -> Any:
        if self._closing:
            raise SynthesisError(
                "service_unavailable", "The speech service is shutting down."
            )
        if not isinstance(text, str) or not text.strip():
            raise SynthesisError("invalid_text", "The text must not be empty.")
        if len(text) > self.settings.max_text_chars:
            raise SynthesisError(
                "text_too_long",
                f"The text exceeds the {self.settings.max_text_chars}-character limit.",
            )
        if "\x00" in text:
            raise SynthesisError(
                "invalid_text", "The text must not contain NUL characters."
            )
        if self._pending >= self._capacity:
            raise SynthesisError(
                "busy", "The speech service is busy; retry the request later."
            )

        loop = asyncio.get_running_loop()
        self._pending += 1
        try:
            future = loop.run_in_executor(
                self._executor, self.engine.synthesize, language, text
            )
        except Exception:
            self._pending -= 1
            raise
        future.add_done_callback(self._request_finished)

        started = time.monotonic()
        try:
            result = await asyncio.wait_for(
                asyncio.shield(future), timeout=self.settings.synthesis_timeout
            )
        except TimeoutError as exc:
            future.cancel()
            LOGGER.warning(
                "Synthesis timed out after %.1fs (voice=%s, chars=%d)",
                self.settings.synthesis_timeout,
                VOICE_IDS[language],
                len(text),
            )
            raise SynthesisError(
                "timeout", "Speech synthesis exceeded the time limit."
            ) from exc
        except InvalidTextError as exc:
            LOGGER.info("Text rejected by %s front end (chars=%d)", language, len(text))
            raise SynthesisError(
                "invalid_text",
                "The text contains nothing pronounceable by the selected voice.",
            ) from exc
        except EngineFailureError as exc:
            LOGGER.exception(
                "Speech engine failed (voice=%s, chars=%d)",
                VOICE_IDS[language],
                len(text),
            )
            raise SynthesisError(
                "internal_error", "Speech synthesis failed inside the service."
            ) from exc
        except asyncio.CancelledError:
            future.cancel()
            raise
        except Exception as exc:
            LOGGER.exception(
                "Unexpected speech engine error (voice=%s, chars=%d)",
                VOICE_IDS[language],
                len(text),
            )
            raise SynthesisError(
                "internal_error", "Speech synthesis failed inside the service."
            ) from exc

        elapsed_ms = (time.monotonic() - started) * 1000
        LOGGER.info(
            "Synthesized voice=%s chars=%d audio=%.2fs in %.0f ms",
            VOICE_IDS[language],
            len(text),
            result.duration_seconds,
            elapsed_ms,
        )
        return result

    def close(self) -> None:
        self._closing = True
        self._executor.shutdown(wait=True, cancel_futures=True)


class MaidEventHandler(AsyncEventHandler):
    """Handle describe and synthesize events for one TCP connection."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        service: SynthesisService,
    ) -> None:
        super().__init__(reader, writer)
        self._service = service

    async def _send_error(self, code: str, message: str) -> None:
        await self.write_event(Error(text=message, code=code).event())
        await self.writer.drain()

    async def _handle_synthesize(self, event: Event) -> None:
        settings = self._service.settings
        text: str | None = None
        try:
            try:
                request = Synthesize.from_event(event)
            except (KeyError, TypeError, ValueError) as exc:
                raise SynthesisError(
                    "invalid_request", "Malformed synthesize request."
                ) from exc
            text = request.text
            if request.text_format not in (
                None,
                SynthesizeTextFormat.TEXT,
                "text",
            ):
                raise SynthesisError(
                    "unsupported_text_format",
                    "Only plain text synthesis is supported; SSML is not supported.",
                )
            try:
                language = resolve_language(
                    request.voice,
                    installed=settings.languages,
                    default_language=settings.default_language,
                )
            except VoiceResolutionError as exc:
                raise SynthesisError(exc.code, str(exc)) from exc
            result = await self._service.synthesize(language, request.text)
        except SynthesisError as exc:
            if exc.code not in {"invalid_text", "invalid_request", "timeout"}:
                LOGGER.info(
                    "Rejected synthesis request: code=%s chars=%d",
                    exc.code,
                    len(text) if isinstance(text, str) else 0,
                )
            await self._send_error(exc.code, exc.public_message)
            return

        await self.write_event(
            AudioStart(
                rate=result.sample_rate,
                width=SAMPLE_WIDTH,
                channels=CHANNELS,
            ).event()
        )
        await self.writer.drain()
        pcm = result.pcm
        for offset in range(0, len(pcm), AUDIO_CHUNK_BYTES):
            await self.write_event(
                AudioChunk(
                    audio=pcm[offset : offset + AUDIO_CHUNK_BYTES],
                    rate=result.sample_rate,
                    width=SAMPLE_WIDTH,
                    channels=CHANNELS,
                ).event()
            )
            await self.writer.drain()
        await self.write_event(AudioStop().event())
        await self.writer.drain()

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self._service.info.event())
            await self.writer.drain()
            return True
        if Synthesize.is_type(event.type):
            await self._handle_synthesize(event)
            return True
        # Forward compatibility: clients may pipeline newer event types.
        LOGGER.debug("Ignoring unsupported Wyoming event type %r", event.type)
        return True


def _detect_local_ipv4() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # A UDP connect sends no packets; it only asks the kernel which
        # local interface would route toward the multicast group.
        sock.connect(("224.0.0.251", 1))
        return sock.getsockname()[0]
    finally:
        sock.close()


class MdnsAdvertiser:
    """Advertise _wyoming._tcp.local. for Home Assistant auto-discovery."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._zeroconf: Any = None
        self._info: Any = None

    async def start(self) -> None:
        # Imported lazily so disabling discovery does not require importing
        # zeroconf's platform-specific modules.
        from zeroconf.asyncio import AsyncServiceInfo, AsyncZeroconf

        host = self._settings.zeroconf_host or _detect_local_ipv4()
        self._info = AsyncServiceInfo(
            "_wyoming._tcp.local.",
            f"{self._settings.zeroconf_name}._wyoming._tcp.local.",
            addresses=[socket.inet_aton(host)],
            port=self._settings.port,
        )
        self._zeroconf = AsyncZeroconf()
        try:
            await self._zeroconf.async_register_service(self._info)
        except Exception:
            await self._zeroconf.async_close()
            self._zeroconf = None
            self._info = None
            raise
        LOGGER.info(
            "mDNS discovery registered %s._wyoming._tcp.local. at %s:%d",
            self._settings.zeroconf_name,
            host,
            self._settings.port,
        )

    async def stop(self) -> None:
        if self._zeroconf is None:
            return
        try:
            if self._info is not None:
                await self._zeroconf.async_unregister_service(self._info)
        finally:
            await self._zeroconf.async_close()
            self._zeroconf = None
            self._info = None


class MaidServer:
    """Lifecycle wrapper used by the CLI and integration tests."""

    def __init__(self, settings: Settings, engine: Any) -> None:
        self.settings = settings
        self.service = SynthesisService(settings, engine)
        self._server = AsyncTcpServer(settings.host, settings.port)
        self._mdns: MdnsAdvertiser | None = None
        self._started = False

    @property
    def bound_port(self) -> int:
        tcp_server = getattr(self._server, "_server", None)
        if tcp_server is None or not tcp_server.sockets:
            return self.settings.port
        return int(tcp_server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        if self._started:
            raise RuntimeError("server already started")

        def factory(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> MaidEventHandler:
            return MaidEventHandler(reader, writer, self.service)

        await self._server.start(factory)
        self._started = True
        if self.settings.zeroconf:
            self._mdns = MdnsAdvertiser(self.settings)
            try:
                await self._mdns.start()
            except Exception:
                await self.stop()
                raise
        LOGGER.info(
            "Listening on %s:%d with voices: %s",
            self.settings.host,
            self.bound_port,
            ", ".join(voice.name for voice in self.service.info.tts[0].voices),
        )

    async def stop(self) -> None:
        if not self._started:
            return
        LOGGER.info("Stopping Wyoming server")
        self._started = False
        try:
            await self._server.stop()
        finally:
            if self._mdns is not None:
                await self._mdns.stop()
                self._mdns = None
            self.service.close()


async def serve(settings: Settings, engine: SpeechEngine) -> None:
    """Run until SIGTERM/SIGINT, then shut down gracefully."""

    server = MaidServer(settings, engine)
    stop_requested = asyncio.Event()
    loop = asyncio.get_running_loop()
    signal_numbers = (signal.SIGINT, signal.SIGTERM)
    for signal_number in signal_numbers:
        try:
            loop.add_signal_handler(signal_number, stop_requested.set)
        except (NotImplementedError, RuntimeError):
            pass
    await server.start()
    try:
        await stop_requested.wait()
    finally:
        for signal_number in signal_numbers:
            try:
                loop.remove_signal_handler(signal_number)
            except (NotImplementedError, RuntimeError):
                pass
        await server.stop()
