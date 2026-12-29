"""Container health probe using the real Wyoming describe handshake."""

from __future__ import annotations

import asyncio
import sys

from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.info import Describe, Info

from .config import load_settings


async def check(timeout: float = 3.0) -> None:
    settings = load_settings()
    if settings.host in {"0.0.0.0", "*"}:
        host = "127.0.0.1"
    elif settings.host in {"::", "[::]"}:
        host = "::1"
    else:
        host = settings.host
    client = AsyncTcpClient(
        host,
        settings.port,
        connect_timeout=timeout,
        read_timeout=timeout,
    )
    async with client:
        await client.write_event(Describe().event())
        event = await client.read_event()
        if event is None:
            raise RuntimeError("server closed the connection before replying")
        if Error.is_type(event.type):
            error = Error.from_event(event)
            raise RuntimeError(f"server returned an error: {error.text}")
        if not Info.is_type(event.type):
            raise RuntimeError(f"unexpected reply event type: {event.type}")
        info = Info.from_event(event)
        usable = [
            program
            for program in info.tts
            if program.installed and any(voice.installed for voice in program.voices)
        ]
        if not usable:
            raise RuntimeError("server advertised no installed TTS voices")


def main() -> int:
    try:
        asyncio.run(check())
    except Exception as exc:  # noqa: BLE001 - a health probe maps every failure to exit 1
        # Keep the probe output short; Docker records only the exit status.
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1
    print("healthy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
