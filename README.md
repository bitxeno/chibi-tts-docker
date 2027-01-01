# tiny-tts-docker

Offline text-to-speech service for [Home Assistant](https://www.home-assistant.io/) using the
[Wyoming protocol](https://github.com/rhasspy/wyoming), running
[`kevinzhow/mili-tts`](https://huggingface.co/kevinzhow/mili-tts) `v0.3.3` on CPU.

The whole service is one statically linked Rust binary: the Wyoming protocol server, the
`zh-en-l1-1` frontends, `mili-yomi-zh` polyphone model and the acoustic model all run in-process.
There is no Python, no ONNX Runtime, no PyTorch, no libc at runtime, and no shell in the image.

- **Voices**: `suqing` (苏晴, female), `linxi` (林溪, female) and `luchuan` (陆川, male) — all
  bilingual (`zh-CN`, `en-US`) from one frozen `zh-en-l1-1` trunk plus a 126 KiB FiLM voice
  adapter (`.film.gguf`) per voice
- **Audio**: 24 kHz, 16-bit signed PCM, mono, sent as Wyoming `audio-chunk` events
- **Runtime**: static musl binary (5.6 MB) on a `scratch` base; no Python, no ONNX Runtime, no
  PyTorch, no FFmpeg, no shell
- **Image size**: **12.6 MB** for the bilingual build with all three voices
- **Offline**: model files are SHA-256 verified at build time and baked into the image; the
  container makes no outbound network calls at runtime

> **Renamed from `chibi-tts-docker` (v0.3.0).** The image, container, binary, Wyoming program name
> and default mDNS label are now `tiny-tts`; pull `ghcr.io/bitxeno/tiny-tts-docker`. The
> configuration variables are unchanged, so an existing deployment only needs the new image name.

## Quick start

```sh
docker compose pull
docker compose up -d
docker compose ps          # wait for "healthy"
docker logs -f tiny-tts-docker
```

Or run the published image directly without Compose:

```sh
docker run -d --name tiny-tts-docker --restart unless-stopped \
  -p 10300:10300 \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  ghcr.io/bitxeno/tiny-tts-docker:latest
```

The service listens on TCP `10300`. The container runs as UID/GID `10001` and needs no writable
volume (a read-only root filesystem is enough).

## Voice switching

Every voice is a 126 KiB FiLM adapter loaded over the same frozen trunk. Pick a voice per request
with the Wyoming `voice.name` field, or change the default for all requests:

```yaml
action: tts.speak
target:
  entity_id: tts.tiny_tts
data:
  media_player_entity_id: media_player.living_room
  message: "主人，早上好！今天天气不错。"
  cache: true
  options:
    voice: linxi        # suqing (default) | linxi | luchuan
```

| Setting | Where | Default | Purpose |
|---|---|---|---|
| `MILI_VOICES` | environment / build arg | `suqing,linxi,luchuan` | Voices baked into the image and offered in `describe`; order sets the default when `DEFAULT_VOICE` is unset |
| `DEFAULT_VOICE` | environment | first of `MILI_VOICES` (`suqing`) | Voice used when a request carries no voice or language |
| `voice.name` | Wyoming request | — | Per-request voice switch (`suqing`, `linxi`, `luchuan`; case-insensitive) |

All three voices are bilingual, so a language-only request (`voice.language: zh-CN` or `en-US`)
selects the default voice. Explicitly requesting an unavailable voice name is an error, never a
silent fallback. Switch only some voices at build time, for example:

```sh
docker build --build-arg MILI_VOICES=suqing,linxi -t tiny-tts-docker:two-voices .
```

## Published GHCR image

Pushes to `main` or version tags (`v*`) run the GitHub Actions workflow in
[`.github/workflows/publish.yml`](.github/workflows/publish.yml): it verifies the pinned model
assets, runs `cargo fmt`, `cargo clippy` and the full test suite, then builds and pushes a
multi-architecture image (`linux/amd64`, `linux/arm64`) to the GitHub Container Registry.

```sh
docker pull ghcr.io/bitxeno/tiny-tts-docker:latest
docker compose up -d
```

| Trigger | What happens | Image tags |
|---|---|---|
| Push to `main` | Tests, then multi-arch build and push | `latest`, `main`, `sha-<short>` |
| Push tag `v0.3.0` | Tests, then multi-arch build and push | `0.3.0`, `0.3`, `latest`, `sha-<short>` |
| Pull request to `main` | Tests and a `linux/amd64` build check; nothing is pushed | — |
| Manual `workflow_dispatch` | Tests, then build and push from the selected branch | `latest`/`main`/`sha-<short>` when run on `main` |

The workflow authenticates with the built-in `GITHUB_TOKEN` (`packages: write`) and also attaches
SLSA provenance and SBOM attestations to published images. All third-party actions are pinned to
full commit SHAs. Published packages inherit the repository's visibility; for a private package,
run `docker login ghcr.io` with a token that has `read:packages` before pulling. Visibility can be
changed later under the package settings on GitHub.

## Home Assistant

1. **Settings → Devices & services → Add integration → Wyoming Protocol**
2. Enter the Docker host's IP address and port `10300`.
3. Home Assistant discovers a TTS entity named **tiny-tts** with three voices: `suqing`,
   `linxi`, and `luchuan`.

Use it in an Assist pipeline, or call it from an automation (see [Voice switching](#voice-switching)
for per-request `options.voice` selection).

### Optional mDNS auto-discovery

mDNS (`_wyoming._tcp.local.`) only works when the container is reachable on the LAN address it
advertises. With Docker bridge networking, discovery will not work; add the integration manually
as above. On Linux hosts you can use host networking instead:

```sh
docker run -d --name tiny-tts-docker --network host --restart unless-stopped \
  -e WYOMING_ZEROCONF=true \
  -e WYOMING_ZEROCONF_HOST=192.168.1.10 \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  ghcr.io/bitxeno/tiny-tts-docker:latest
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MILI_VOICES` | `suqing,linxi,luchuan` | Voices baked into the image. Must match the `MILI_VOICES` **build arg**. Order defines the implicit default voice. |
| `DEFAULT_VOICE` | first of `MILI_VOICES` (`suqing`) | Voice used when a request carries no voice/language. Must be one of `MILI_VOICES`. |
| `MILI_MODEL_DIR` | `/opt/model` | Directory holding the pinned model assets. |
| `WYOMING_HOST` / `WYOMING_PORT` | `0.0.0.0` / `10300` | Listen address inside the container. |
| `TTS_SPEED` | `1.0` | Speaking-rate multiplier over mili-tts's calibrated per-language pace (`zh` 0.98, `en` 0.92, `cs` 0.95), 0.5–2.0. |
| `TTS_SEED` | `42` | Noise seed for reproducible audio. |
| `TTS_MAX_TEXT_CHARS` | `2000` | Requests above this length are rejected with `text_too_long`. |
| `MAX_CONCURRENCY` | `1` | Number of inference worker threads. |
| `MAX_QUEUE` | `8` | Additional requests allowed to wait; beyond `MAX_CONCURRENCY + MAX_QUEUE` the service returns a `busy` error. |
| `SYNTHESIS_TIMEOUT_SECONDS` | `60` | Per-request time limit (`timeout` error; a running inference call cannot be interrupted mid-kernel). |
| `WYOMING_ZEROCONF` | `false` | Register `_wyoming._tcp.local.` for auto-discovery. |
| `WYOMING_ZEROCONF_NAME` | `tiny-tts-docker` | mDNS instance label (letters, digits, hyphens). |
| `WYOMING_ZEROCONF_HOST` | auto-detected | IPv4 address to advertise. |
| `LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`. Request text is never logged. |

For a faster/alternative model download, pass `--build-arg MODEL_ENDPOINT=https://hf-mirror.com`
(or set `MODEL_ENDPOINT`). Files are always verified against the pinned SHA-256 list.

## Protocol behaviour

- `describe` → `info` with one installed `tts` program, the installed voices (one per
  `MILI_VOICES` entry, in order; each advertising `zh-CN` and `en-US`), and
  `supports_synthesize_streaming: false`.
- `synthesize` → `audio-start`, one or more `audio-chunk` events (≤ 4096 PCM bytes each), `audio-stop`.
  Plain text only; SSML is rejected with `unsupported_text_format`.
- Voice routing: `voice.name` → `voice.language` → `DEFAULT_VOICE`. Explicitly requesting an
  unavailable voice/language is an error, never a silent fallback.
- Errors are returned as Wyoming `error` events: `invalid_voice`, `unsupported_speaker`,
  `unsupported_text_format`, `invalid_request`, `invalid_text`, `text_too_long`, `busy`, `timeout`,
  `internal_error`. Internal exception details are not exposed to clients.
- Unsupported event types are ignored for forward compatibility.
- `tiny-tts --healthcheck` performs the same `describe` handshake, which is what the container
  `HEALTHCHECK` runs.

Home Assistant wraps the received PCM into a WAV file itself, so no audio container or transcoder
is included in the image.

## Limitations

- **No Japanese** and no other languages: this repository targets the mili-tts v0.3.3 ZH-EN
  bilingual model.
- **No input streaming** (`supports_synthesize_streaming` is `false`); audio is generated first and
  then sent in chunks.
- **CPU only.** No GPU execution providers.
- **No SSML**, no per-request speed/seed options (set them via environment). Each voice is a FiLM
  adapter, so voice selection is a sub-millisecond adapter switch.
- Not tested inside a full Home Assistant instance in this workspace. Compatibility was validated
  against the official `wyoming` 1.12.0 client/server wire format and the PCM→WAV behaviour of
  Home Assistant's current `components/wyoming/tts.py`.

## Development

Rust 1.100 or newer; no Python is required.

```sh
sh scripts/fetch-model.sh .cache/model   # ~8.1 MB, SHA-256 verified
cargo build --release                    # -> target/release/tiny-tts
cargo test                               # 47 tests, including real-model integration tests
cargo fmt --all --check
cargo clippy --all-targets -- -D warnings
```

Run locally without Docker:

```sh
MILI_MODEL_DIR=.cache/model WYOMING_HOST=127.0.0.1 ./target/release/tiny-tts
```

Tests cover configuration validation, voice routing (including per-request voice switching), the
Wyoming wire codec, `describe`/`synthesize` event sequences, error codes, bounded queue/busy/timeout
behaviour, the health probe, the pinned asset list, and real bilingual inference for all three
voices. The real-model tests skip themselves when the assets or the cache are absent.

## Image design

- Stage 1 (`build`): `rust:1.100.1-alpine3.22` compiles the service with the host musl target into a
  fully static binary, then asserts with `readelf` that the result has no interpreter (a dynamic
  binary would not run in the final stage).
- Stage 2 (`model-assets`): `scripts/fetch-model.sh` downloads the exact pinned HF revision
  `c9bf052c2b6ae813397002a578d862d88e15d766` and verifies every file against
  `model-files.sha256`; only the requested voices are downloaded.
- Stage 3 (`runtime`): `FROM scratch` plus the 5.6 MB binary and the 8.1 MB of model assets. No
  shell, package manager, compiler, libc, Python or caches are present.

Model weights, frontends and bundled dictionaries are Apache-2.0 from `kevinzhow/mili-tts` v0.3.3;
its `LICENSE`, `NOTICE`, `README.md` and `checksums.sha256` are shipped in `/opt/model`.

## Verification summary (local arm64, Apple Silicon host)

| Check | Result |
|---|---|
| `cargo test` | 47 passed (incl. 4 real-model integration tests) |
| `cargo fmt --check` / `cargo clippy -D warnings` | clean |
| Static binary | 5,837,272 bytes, no dynamic section (`readelf -d`) |
| Docker image (all voices, linux/arm64) | 12.6 MB, healthy as UID 10001 with a read-only root |
| `describe` | 1 program, voices `suqing` / `linxi` / `luchuan`, streaming false |
| Real synthesis in the container | zh 3.02 s / 3.31 s / 2.91 s of audio for the three voices; en works through the default voice |
| Voice switching | per-request `voice.name` selects a distinct PCM output for each of the three voices |
| Error handling | unknown voice → `invalid_voice`; SSML → `unsupported_text_format`; empty/too long text → protocol errors |

## Decision notes

- **One Rust process, not Python plus a runner.** The previous revision ran a Python Wyoming server
  that shelled out to a Rust `mili-tts` runner. The protocol layer is small enough to live in the
  same process, which removes the Python runtime, the child-process pipe, and about 42 MB of image.
- **`mili-web` from mili-tts v0.3.3** is the upstream Rust runtime used for inference: it owns the
  zh/en frontends, `mili-yomi-zh`, the frozen trunk and the FiLM adapter hot-swap. Its `Mili` type
  is `Send + Sync`, so it is shared behind an `Arc` by the worker threads.
- **`scratch` plus a static binary.** The service never reads a configuration file, never writes
  to disk and needs no shell, so an empty base image is the smallest correct runtime.
