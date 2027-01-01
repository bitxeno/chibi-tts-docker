# syntax=docker/dockerfile:1.7

# Multi-architecture manifest digests; override only deliberately.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254
ARG RUST_IMAGE=rust:1.97.1-bookworm

# ---------------------------------------------------------------------------
# Stage 1: build the native mili-tts runner (Rust, GGUF CPU inference).
# The runner links the pinned mili-tts v0.3.1 crates: zh/en frontends,
# mili-yomi-zh and the FiLM voice adapter runtime.
# ---------------------------------------------------------------------------
FROM ${RUST_IMAGE} AS runner-build

WORKDIR /build
COPY native/mili-tts-runner/Cargo.toml native/mili-tts-runner/Cargo.lock ./
COPY native/mili-tts-runner/src ./src
RUN cargo build --release --locked --bin mili-tts-runner \
 && chmod 755 target/release/mili-tts-runner

# ---------------------------------------------------------------------------
# Stage 2: Python runtime with binary-only dependencies and no build tools.
# The final stage copies the merged filesystem, so pruning here also removes
# those bytes from the published image rather than leaving whiteout layers.
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS python-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-compile --only-binary=:all: \
        -r /tmp/requirements.txt \
 && find /usr/local -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.a' \) -delete \
 && find /usr/local/lib/python3.11/site-packages -type d -name __pycache__ -prune -exec rm -rf {} + \
 && rm -rf /root/.cache /tmp/requirements.txt \
        /usr/local/lib/python3.11/site-packages/pip* \
        /usr/local/lib/python3.11/site-packages/setuptools* \
        /usr/local/lib/python3.11/site-packages/wheel* \
        /usr/local/lib/python3.11/ensurepip \
        /usr/local/lib/python3.11/idlelib \
        /usr/local/lib/python3.11/tkinter \
        /usr/local/lib/python3.11/lib2to3 \
        /usr/local/lib/python3.11/test \
        /usr/local/lib/python3.11/unittest/test \
        /usr/local/lib/python3.11/config-3.11-* \
        /usr/local/lib/python3.11/_sysconfigdata* \
        /usr/local/include \
        /usr/local/bin/pip* \
        /usr/local/bin/idle* \
        /usr/local/share/man \
 && find /usr/local/lib/python3.11/site-packages -mindepth 2 -maxdepth 3 \
        -type d \( -name tests -o -name test \) -prune -exec rm -rf {} +

# ---------------------------------------------------------------------------
# Stage 3: fetch only the pinned Q8_0 assets for the requested voices.
# All downloads are SHA-256 verified by the script; this stage is discarded.
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS model-assets

ARG MILI_VOICES=suqing,linxi,luchuan
ARG MODEL_ENDPOINT=https://huggingface.co
ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /fetch
COPY model-manifest.json scripts/fetch_model.py ./
RUN python fetch_model.py \
        --manifest model-manifest.json \
        --output /opt/model \
        --voices "${MILI_VOICES}" \
        --endpoint "${MODEL_ENDPOINT}"

# ---------------------------------------------------------------------------
# Stage 4: flat, non-root runtime. No shell utilities, pip, package manager,
# compiler, PyTorch, development headers, or caches are present.
# ---------------------------------------------------------------------------
FROM scratch AS runtime

ARG MILI_VOICES=suqing,linxi,luchuan

LABEL org.opencontainers.image.title="chibi-tts-docker" \
      org.opencontainers.image.description="chibi-tts: offline mili-tts service for the Wyoming protocol" \
      org.opencontainers.image.version="0.2.0" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/app \
    HOME=/tmp \
    MILI_MODEL_DIR=/opt/model \
    MILI_VOICES=${MILI_VOICES} \
    MILI_RUNNER_BIN=/opt/app/bin/mili-tts-runner \
    WYOMING_HOST=0.0.0.0 \
    WYOMING_PORT=10300

COPY --from=python-runtime / /
COPY --from=runner-build /build/target/release/mili-tts-runner /opt/app/bin/mili-tts-runner
COPY --from=model-assets /opt/model /opt/model
COPY --chown=10001:10001 src/chibi_wyoming /opt/app/chibi_wyoming

WORKDIR /opt/app
USER 10001:10001
EXPOSE 10300
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-m", "chibi_wyoming.healthcheck"]

ENTRYPOINT ["python", "-m", "chibi_wyoming"]
