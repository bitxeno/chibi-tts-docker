# mili-tts-runner

Native Rust bridge for the [`kevinzhow/mili-tts`](https://huggingface.co/kevinzhow/mili-tts)
v0.3.1 bilingual model. It loads the frozen `zh-en-l1-1` trunk, `mili-yomi-zh`
and all requested 126 KiB FiLM voice adapters once, then serves JSON-line
requests on stdin/stdout with raw 24 kHz signed 16-bit mono PCM.

The Python service starts this binary as a long-lived child process
(`src/chibi_wyoming/engine.py`).

## Build

```sh
cargo build --release --locked --manifest-path native/mili-tts-runner/Cargo.toml
# -> native/mili-tts-runner/target/release/mili-tts-runner
```

The build pins mili-tts v0.3.1 (`72c36fb7873e4e01b6928cb77bc3e277a4cde4f3`,
Apache-2.0) and its `chibi_tts_flutter` Rust dependencies in `Cargo.lock`.

## Protocol

Start: `mili-tts-runner --model-dir /opt/model --voices suqing,linxi,luchuan`

```
-> {"ok":true,"sample_rate":24000,"hop":256,"voices":["suqing","linxi","luchuan"]}
-> {"text":"你好","voice":"suqing","speed":1.0,"seed":42}
<- {"ok":true,"sample_rate":24000,"pcm_bytes":N,"duration_seconds":0.7}
<- <N bytes of little-endian int16 PCM>
-> {"ok":false,"code":"invalid_text","message":"..."}
```
