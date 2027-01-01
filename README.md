# chibi-tts-docker

Offline text-to-speech service for [Home Assistant](https://www.home-assistant.io/) using the
[Wyoming protocol](https://github.com/rhasspy/wyoming), running
[`kevinzhow/mili-tts`](https://huggingface.co/kevinzhow/mili-tts) `v0.3.1` on CPU with its native
Rust/GGUF runtime.

- **Voices**: `suqing` (苏晴, female), `linxi` (林溪, female) and `luchuan` (陆川, male) — all
  bilingual (`zh-CN`, `en-US`) from one frozen `zh-en-l1-1` trunk plus a 126 KiB FiLM voice
  adapter (`.film.gguf`) per voice
- **Audio**: 24 kHz, 16-bit signed PCM, mono, sent as Wyoming `audio-chunk` events
- **Runtime**: native Rust `mili-tts` runtime (zh/en frontends, `mili-yomi-zh`, GGUF Q8_0), Python
  3.11 only for the Wyoming protocol layer; no PyTorch, no ONNX Runtime, no GPU, no FFmpeg
- **Offline**: model files are SHA-256 verified at build time and baked into the image; the
  container makes no outbound network calls at runtime

## Quick start

```sh
docker compose pull
docker compose up -d
docker compose ps          # wait for "healthy"
docker logs -f chibi-tts-docker
```

Or run the published image directly without Compose:

```sh
docker run -d --name chibi-tts-docker --restart unless-stopped \
  -p 10300:10300 \
  --read-only --tmpfs /tmp:rw,size=64m \
  --cap-drop ALL --security-opt no-new-privileges:true \
  ghcr.io/bitxeno/chibi-tts-docker:latest
```

The service listens on TCP `10300`. The container runs as UID/GID `10001` and needs no writable
volume.

## Voice switching

Every voice is a 126 KiB FiLM adapter loaded over the same frozen trunk. Pick a voice per request
with the Wyoming `voice.name` field, or change the default for all requests:

```yaml
action: tts.speak
target:
  entity_id: tts.chibi_tts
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
docker build --build-arg MILI_VOICES=suqing,linxi -t chibi-tts-docker:two-voices .
```

## Published GHCR image

Pushes to `main` or version tags (`v*`) run the GitHub Actions workflow in
[`.github/workflows/publish.yml`](.github/workflows/publish.yml): it lints and tests the project
with the real models, then builds and pushes a multi-architecture image (`linux/amd64`,
`linux/arm64`) to the GitHub Container Registry.

```sh
docker pull ghcr.io/bitxeno/chibi-tts-docker:latest
docker compose up -d
```

| Trigger | What happens | Image tags |
|---|---|---|
| Push to `main` | Tests, then multi-arch build and push | `latest`, `main`, `sha-<short>` |
| Push tag `v0.2.0` | Tests, then multi-arch build and push | `0.2.0`, `0.2`, `latest`, `sha-<short>` |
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
3. Home Assistant discovers a TTS entity named **chibi-tts** with three voices: `suqing`,
   `linxi`, and `luchuan`.

Use it in an Assist pipeline, or call it from an automation (see [Voice switching](#voice-switching)
for per-request `options.voice` selection).

### Optional mDNS auto-discovery

mDNS (`_wyoming._tcp.local.`) only works when the container is reachable on the LAN address it
advertises. With Docker bridge networking, discovery will not work; add the integration manually
as above. On Linux hosts you can use host networking instead:

```sh
docker run -d --name chibi-tts-docker --network host --restart unless-stopped \
  -e WYOMING_ZEROCONF=true \
  -e WYOMING_ZEROCONF_HOST=192.168.1.10 \
  --read-only --tmpfs /tmp:rw,size=64m \
  --cap-drop ALL --security-opt no-new-privileges:true \
  ghcr.io/bitxeno/chibi-tts-docker:latest
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MILI_VOICES` | `suqing,linxi,luchuan` | Voices baked into the image. Must match the `MILI_VOICES` **build arg**. Order defines the implicit default voice. |
| `DEFAULT_VOICE` | first of `MILI_VOICES` (`suqing`) | Voice used when a request carries no voice/language. Must be one of `MILI_VOICES`. |
| `MILI_MODEL_DIR` | `/opt/model` | Directory holding the pinned model assets. |
| `MILI_RUNNER_BIN` | `/opt/app/bin/mili-tts-runner` | Path to the native mili-tts runner built from `native/mili-tts-runner`. |
| `WYOMING_HOST` / `WYOMING_PORT` | `0.0.0.0` / `10300` | Listen address inside the container. |
| `TTS_SPEED` | `1.0` | Speaking-rate multiplier over mili-tts's calibrated per-language pace (`zh` 0.98, `en` 0.92, `cs` 0.95), 0.5–2.0. |
| `TTS_SEED` | `42` | Noise seed for reproducible audio. |
| `TTS_MAX_TEXT_CHARS` | `2000` | Requests above this length are rejected with `text_too_long`. |
| `MAX_CONCURRENCY` | `1` | Number of inference worker threads. |
| `MAX_QUEUE` | `8` | Additional requests allowed to wait; beyond `MAX_CONCURRENCY + MAX_QUEUE` the service returns a `busy` error. |
| `SYNTHESIS_TIMEOUT_SECONDS` | `60` | Per-request time limit (`timeout` error; a running native call cannot be interrupted mid-kernel). |
| `WYOMING_ZEROCONF` | `false` | Register `_wyoming._tcp.local.` for auto-discovery. |
| `WYOMING_ZEROCONF_NAME` | `chibi-tts-docker` | mDNS instance label (letters, digits, hyphens). |
| `WYOMING_ZEROCONF_HOST` | auto-detected | IPv4 address to advertise. |
| `LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`. Request text is never logged. |

For a faster/alternative model download, pass `--build-arg MODEL_ENDPOINT=https://hf-mirror.com`
(or set `MODEL_ENDPOINT`). Files are always verified against the pinned SHA-256 manifest.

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

Home Assistant wraps the received PCM into a WAV file itself, so no audio container or transcoder
is included in the image.

## Limitations

- **No Japanese** and no other languages: this repository targets the mili-tts v0.3.1 ZH-EN
  bilingual model.
- **No input streaming** (`supports_synthesize_streaming` is `false`); audio is generated first and
  then sent in chunks.
- **CPU only.** No GPU execution providers.
- **No SSML**, no per-request speed/seed options (set them via environment). Each voice is a FiLM
  adapter, so voice selection is a sub-millisecond adapter switch.
- Not tested inside a full Home Assistant instance in this workspace. Compatibility was validated
  against the official `wyoming` 1.12.0 client/server types and the PCM→WAV behaviour of Home
  Assistant's current `components/wyoming/tts.py`.

## Development

```sh
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/fetch_model.py --voices suqing,linxi,luchuan   # -> .cache/model (~8.5 MB, SHA-256 verified)
cargo build --release --locked --manifest-path native/mili-tts-runner/Cargo.toml
pytest                                                         # 80 tests, including real-model integration tests
ruff check src tests scripts
```

Run locally without Docker:

```sh
MILI_MODEL_DIR=.cache/model \
MILI_RUNNER_BIN=native/mili-tts-runner/target/release/mili-tts-runner \
PYTHONPATH=src python -m chibi_wyoming
```

Tests cover config validation, voice routing (including per-request voice switching), `describe`/
`synthesize` event sequences, error codes, bounded queue/busy/timeout behaviour, health probe,
manifest integrity, and real bilingual inference for all three voices.
`tests/test_integration.py` is skipped automatically when model assets or the native runner are
absent.

## Image design

- Stage 1 (`runner-build`): compiles `native/mili-tts-runner` (Rust, release, LTO) from the pinned
  mili-tts v0.3.1 crates. The binary embeds the zh/en frontends and `mili-yomi-zh` loader, reads the
  GGUF trunk and FiLM voice adapters, and serves JSON-line requests over stdin/stdout.
- Stage 2 (`python-runtime`): installs the fully pinned binary-only dependency closure into
  `python:3.11-slim-bookworm` (multi-arch digest pinned), then removes pip, setuptools, wheel,
  headers, test suites, static libraries and bytecode caches.
- Stage 3 (`model-assets`): runs `scripts/fetch_model.py` to download the exact pinned HF
  revision `0ec52ade9702862e980d4bb3e08169532c56e899`, verifying every file's size and SHA-256.
- Stage 4 (`runtime`): copies the merged Python filesystem into `scratch` (so deleted bytes are not
  left behind as layers), the native runner, `/opt/model` (trunk + voice adapters + yomi) and the
  ~30 KB application package. No package manager, no compiler, no PyTorch, no ONNX Runtime, no
  FFmpeg.

Model weights, frontends and bundled dictionaries are Apache-2.0 from
`kevinzhow/mili-tts` v0.3.1; its `LICENSE`, `NOTICE`, `README.md` and `checksums.sha256` are
shipped in `/opt/model`.

## Verification summary (local arm64, Apple Silicon host)

| Check | Result |
|---|---|
| `pytest` | 80 passed (incl. 8 real-model integration tests) |
| `ruff check` / `ruff format` | clean |
| Docker image (all voices, linux/arm64, local build) | built, healthy as UID 10001 with read-only root |
| Image size (all voices) | 54.6 MB |
| `describe` | 1 program, voices `suqing` / `linxi` / `luchuan`, streaming false |
| Real synthesis | zh + en text through all three voices, 24 kHz mono, deterministic for fixed seed |
| Voice switching | per-request `voice.name` selects a distinct PCM output for each of the three voices |
| Error handling | unknown voice → `invalid_voice`; SSML → `unsupported_text_format`; empty/too long text → protocol errors |

## Development plan / decision notes

- **mili-tts v0.3.1 is GGUF, not ONNX.** The published weights are the frozen `zh-en-l1-1` trunk
  plus 126 KiB `.film.gguf` FiLM voice adapters, with a pure-Rust zh/en frontend and optional
  `mili-yomi-zh` polyphone model. They are consumed through the upstream Rust runtime
  (`mili-web` from the mili-tts v0.3.1 repository) wrapped in a small native runner binary
  (`native/mili-tts-runner`) driven by the Python Wyoming service.
- **Voice switching is a FiLM adapter switch.** All three adapters load at startup and
  `voice.name` selects one per request; no trunk reload. `MILI_VOICES` limits which adapters are
  baked in, `DEFAULT_VOICE` sets the default.
- The Python implementation in the mili-tts repository (PyTorch, `mili_tts.mili_tts_zh`) is for
  training and checkpoints, not for the published GGUF weights, so it is not used at runtime.
