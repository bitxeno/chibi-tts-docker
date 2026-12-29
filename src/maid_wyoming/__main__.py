"""Command-line entry point: python -m maid_wyoming."""

from __future__ import annotations

import asyncio
import logging
import sys

from . import __version__
from .config import ConfigError, load_settings
from .engine import SpeechEngine
from .server import serve

LOGGER = logging.getLogger("maid_wyoming")


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    LOGGER.info(
        "Starting chibi-tts-docker %s (languages=%s, default=%s, threads=%d, "
        "concurrency=%d, queue=%d)",
        __version__,
        ",".join(settings.languages),
        settings.default_voice,
        settings.ort_threads,
        settings.max_concurrency,
        settings.max_queue,
    )
    try:
        engine = SpeechEngine(
            settings.model_dir,
            settings.languages,
            threads=settings.ort_threads,
            speed=settings.speed,
            seed=settings.seed,
        )
        engine.warm_up()
    except Exception:
        LOGGER.exception("Model startup failed")
        return 1

    try:
        asyncio.run(serve(settings, engine))
    except KeyboardInterrupt:
        pass
    except Exception:
        LOGGER.exception("Wyoming server failed")
        return 1
    LOGGER.info("Shutdown complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
