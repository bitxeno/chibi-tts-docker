# syntax=docker/dockerfile:1.7

# The Rust toolchain image is multi-architecture, so buildx compiles natively
# for each target platform; no cross toolchain is needed. Alpine gives the
# static musl host target, which is what the `scratch` runtime stage requires.
ARG RUST_IMAGE=rust:1.100.1-alpine3.22

# ---------------------------------------------------------------------------
# Stage 1: build the service as a static musl binary.
# mili-tts v0.3.1 is linked in-process: zh/en frontends, mili-yomi-zh, the
# frozen GGUF trunk and the FiLM voice adapters.
# ---------------------------------------------------------------------------
FROM ${RUST_IMAGE} AS build

# musl-dev supplies the crt objects and libc archive for the static link;
# binutils provides readelf, used below to assert the binary really is static.
RUN apk add --no-cache musl-dev binutils

WORKDIR /build

# One build. A "stub source first" trick is deliberately not used: COPY keeps the
# host mtimes, so cargo could judge the real sources older than the stub
# artifacts and quietly ship the empty stub binary.
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN cargo build --release --locked --bin chibi-tts \
 && install -D -m 0755 target/release/chibi-tts /out/chibi-tts \
 && if readelf -l /out/chibi-tts | grep -q INTERP; then \
        echo 'the binary is dynamically linked, not static' >&2; exit 1; \
    fi

# ---------------------------------------------------------------------------
# Stage 2: fetch only the pinned Q8_0 assets for the requested voices.
# Every download is SHA-256 verified; this stage is discarded afterwards.
# ---------------------------------------------------------------------------
FROM ${RUST_IMAGE} AS model-assets

ARG MILI_VOICES=suqing,linxi,luchuan
ARG MODEL_ENDPOINT=https://huggingface.co

RUN apk add --no-cache curl

COPY model-files.sha256 /fetch/model-files.sha256
COPY scripts/fetch-model.sh /fetch/scripts/fetch-model.sh

ENV MILI_VOICES=${MILI_VOICES} \
    MODEL_ENDPOINT=${MODEL_ENDPOINT}

RUN sh /fetch/scripts/fetch-model.sh /opt/model

# ---------------------------------------------------------------------------
# Stage 3: flat, non-root runtime. No shell, package manager, compiler, libc,
# Python, PyTorch or caches are present; only the static binary and the model.
# ---------------------------------------------------------------------------
FROM scratch AS runtime

ARG MILI_VOICES=suqing,linxi,luchuan

LABEL org.opencontainers.image.title="chibi-tts-docker" \
      org.opencontainers.image.description="chibi-tts: offline mili-tts service for the Wyoming protocol" \
      org.opencontainers.image.version="0.2.0" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV MILI_MODEL_DIR=/opt/model \
    MILI_VOICES=${MILI_VOICES} \
    WYOMING_HOST=0.0.0.0 \
    WYOMING_PORT=10300 \
    LOG_LEVEL=INFO

COPY --from=build /out/chibi-tts /usr/local/bin/chibi-tts
COPY --from=model-assets /opt/model /opt/model

# No /etc/passwd exists in a scratch image, so the numeric IDs are used.
USER 10001:10001
EXPOSE 10300
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["chibi-tts", "--healthcheck"]

ENTRYPOINT ["chibi-tts"]
