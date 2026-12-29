# chibi-tts-docker

Offline text-to-speech service for [Home Assistant](https://www.home-assistant.io/) using the
[Wyoming protocol](https://github.com/rhasspy/wyoming), running
[`uezo/maid-k2-3481-tiny-voca`](https://huggingface.co/uezo/maid-k2-3481-tiny-voca)
on CPU with ONNX Runtime.

- **Voices**: `maid-k2-3481-zh` (普通话, `zh-CN`) and `maid-k2-3481-en` (US English, `en-US`)
- **Audio**: 24 kHz, 16-bit signed PCM, mono, sent as Wyoming `audio-chunk` events
- **Runtime**: Python 3.11 + ONNX Runtime 1.30 CPU, INT4 weights, no PyTorch, no GPU, no FFmpeg
- **Offline**: model files are SHA-256 verified at build time and baked into the image; the
  container makes no outbound network calls at runtime
- **Image size**: **88.7 MB** (bilingual `zh,en`, linux/arm64 measured); English-only build 83.9 MB

## Quick start

```sh
docker compose up -d --build
docker compose ps          # wait for "healthy"
docker logs -f chibi-tts-docker
```

Or without Compose:

```sh
docker build -t chibi-tts-docker:0.1.0 .
docker run -d --name chibi-tts-docker --restart unless-stopped \
  -p 10300:10300 \
  --read-only --tmpfs /tmp:rw,size=64m \
  --cap-drop ALL --security-opt no-new-privileges:true \
  chibi-tts-docker:0.1.0
```

The service listens on TCP `10300`. The container runs as UID/GID `10001` and needs no writable
volume.

## Published GHCR image

Pushes to `main` or version tags (`v*`) run the GitHub Actions workflow in
[`.github/workflows/publish.yml`](.github/workflows/publish.yml): it lints and tests the project
with the real models, then builds and pushes a multi-architecture image (`linux/amd64`,
`linux/arm64`) to the GitHub Container Registry.

```sh
docker pull ghcr.io/bitxeno/chibi-tts-docker:latest

# Run the published image with Compose without rebuilding locally
MAID_IMAGE=ghcr.io/bitxeno/chibi-tts-docker:latest docker compose up -d --no-build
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
3. Home Assistant discovers a TTS entity named **Maid K2-3481 Tiny Voca** with two voices.

Use it in an Assist pipeline, or call it from an automation:

```yaml
action: tts.speak
target:
  entity_id: tts.maid_k2_3481_tiny_voca   # check the actual entity id after adding
data:
  media_player_entity_id: media_player.living_room
  message: "主人，早上好！今天天气不错。"
  cache: true
  options:
    voice: maid-k2-3481-zh
```

> **Always set `options.voice`** (or select a voice in the Assist pipeline). The current Home
> Assistant Wyoming TTS client sends only `Synthesize(text, voice.name)`; it does **not** forward
> the `language` argument. When no voice is chosen, this service falls back to `DEFAULT_VOICE`
> (default `maid-k2-3481-zh`), so English text without an explicit English voice would be read
> with the Mandarin model.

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
  chibi-tts-docker:0.1.0
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MAID_LANGUAGES` | `zh,en` | Languages baked into the image. Must match the `LANGUAGES` **build arg**. |
| `DEFAULT_VOICE` | `maid-k2-3481-zh` | Voice used when a request carries no voice/language. Falls back to the first installed language if unset. |
| `WYOMING_HOST` / `WYOMING_PORT` | `0.0.0.0` / `10300` | Listen address inside the container. |
| `ORT_THREADS` | `2` | ONNX Runtime intra-op CPU threads. |
| `TTS_SPEED` | `1.0` | Speaking rate, `0.5`–`2.0`. |
| `TTS_SEED` | `42` | Noise seed for reproducible audio. |
| `TTS_MAX_TEXT_CHARS` | `2000` | Requests above this length are rejected with `text_too_long`. |
| `MAX_CONCURRENCY` | `1` | Number of inference worker threads. |
| `MAX_QUEUE` | `8` | Additional requests allowed to wait; beyond `MAX_CONCURRENCY + MAX_QUEUE` the service returns a `busy` error. |
| `SYNTHESIS_TIMEOUT_SECONDS` | `60` | Per-request time limit (`timeout` error; a running ONNX call cannot be interrupted mid-kernel). |
| `WYOMING_ZEROCONF` | `false` | Register `_wyoming._tcp.local.` for auto-discovery. |
| `WYOMING_ZEROCONF_NAME` | `chibi-tts-docker` | mDNS instance label (letters, digits, hyphens). |
| `WYOMING_ZEROCONF_HOST` | auto-detected | IPv4 address to advertise. |
| `LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`. Request text is never logged. |

### Smaller single-language images

Models are baked at build time, so choose languages with a build argument:

```sh
docker build --build-arg LANGUAGES=zh -t chibi-tts-docker:0.1.0-zh .
docker build --build-arg LANGUAGES=en -t chibi-tts-docker:0.1.0-en .
```

Measured on linux/arm64: bilingual 88.7 MB, English-only 83.9 MB. When using Compose, set
`MAID_LANGUAGES=en` in the environment so the runtime setting matches the build.

For a faster/alternative model download, pass `--build-arg MODEL_ENDPOINT=https://hf-mirror.com`
(or set `MODEL_ENDPOINT`). Files are always verified against the pinned SHA-256 manifest.

## Protocol behaviour

- `describe` → `info` with one installed `tts` program, two installed voices, and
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

- **No Japanese** and no other languages: this repository targets only the English and Mandarin
  Tiny Voca models. The Japanese K2-3481 release is a different runtime/model.
- **No input streaming** (`supports_synthesize_streaming` is `false`); audio is generated first and
  then sent in chunks. On the measured arm64 host synthesis is far faster than real time, so this
  was not needed.
- **CPU INT4 only.** No GPU execution providers. INT4 is the smallest published export; INT8/FP32
  could be added by extending the manifest and loader.
- **No SSML**, no per-request speed/seed options (set them via environment), no speaker selection
  (each language has a single voice), no server-side cache (Home Assistant caches TTS output).
- The Mandarin model reads embedded Latin words through a bundled dictionary; long English
  sentences should use the English voice.
- Not tested inside a full Home Assistant instance in this workspace. Compatibility was validated
  against the official `wyoming` 1.12.0 client/server types and the PCM→WAV behaviour of Home
  Assistant's current `components/wyoming/tts.py`.

## Development

```sh
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/fetch_model.py --languages zh,en   # -> .cache/model (18.9 MB, SHA-256 verified)
pytest                                            # 76 tests, including real-model integration tests
ruff check src tests scripts
```

Run locally without Docker:

```sh
MAID_MODEL_DIR=.cache/model PYTHONPATH=src python -m maid_wyoming
```

Tests cover config validation, voice routing, `describe`/`synthesize` event sequences, error codes,
bounded queue/busy/timeout behaviour, health probe, manifest integrity, and real bilingual
inference. `tests/test_integration.py` is skipped automatically when model assets are absent.

## Image design

- Stage 1 (`python-runtime`): installs the fully pinned binary-only dependency closure into
  `python:3.11-slim-bookworm` (multi-arch digest pinned), then removes pip, setuptools, wheel,
  headers, test suites, static libraries and bytecode caches.
- Stage 2 (`model-assets`): runs `scripts/fetch_model.py` to download the exact pinned commit
  `87afe045b02750fa9777017bde74c116b662bf03`, verifying every file's size and SHA-256.
- Stage 3 (`runtime`): copies the merged Python filesystem into `scratch` (so deleted bytes are not
  left behind as layers), plus `/opt/model` (11 MB compressed) and the ~10 KB application package.
  Result: one 77.8 MB runtime layer + model layer + app layer, no package manager, no compiler, no
  PyTorch, no FFmpeg, no shell tooling needed by the service.

Model weights and bundled dictionaries are Apache-2.0 from `uezo/maid-k2-3481-tiny-voca`; the
upstream `LICENSE`, `NOTICE` and third-party licence files are shipped in `/opt/model`.

## Verification summary (linux/arm64, Apple Silicon host)

| Check | Result |
|---|---|
| `pytest` | 76 passed (incl. 5 real-model integration tests) |
| `ruff check` / `ruff format` | clean |
| Image size (bilingual) | 88,737,018 bytes (88.7 MB) |
| Container, read-only root + tmpfs + cap-drop ALL | healthy, UID/GID 10001 |
| `docker compose up -d --build` | healthy, protocol smoke test passed |
| Offline run (`--network none`) | describe + synthesize succeeded |
| `describe` | 1 program, voices `maid-k2-3481-zh` / `maid-k2-3481-en`, streaming false |
| Real synthesis in container | zh 3.97 s audio in 78 ms (RTF 0.02), en 3.21 s in 34 ms (RTF 0.01) |
| Error handling | unknown voice → `invalid_voice`; SSML → `unsupported_text_format`; empty/too long text → protocol errors |
| English-only build arg | built, 83.9 MB |
| amd64 build | supported by the pinned multi-arch base and wheels; not built on this arm64-only host |

## Development plan / decision notes

See the Timeline tree for the implementation plan. Key decisions:

- **Python + ONNX Runtime** was chosen over Rust [`pykeio/ort`](https://github.com/pykeio/ort):
  `ort` can run this model (verified numerically against Python ORT), and a native binary would cut
  the image to roughly 60–70 MB, but it would require porting the English `dizione` G2P model and
  the Mandarin pinyin/sandhi front ends to Rust. That is not worth it when the Python image already
  fits in < 90 MB.
- **chibi-runtime** cannot run this model: it only executes chibi-tts Japanese GGUF models.
