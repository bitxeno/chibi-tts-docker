//! Offline text-to-speech service speaking the Wyoming protocol.
//!
//! The speech model is [`mili-tts`](https://huggingface.co/kevinzhow/mili-tts)
//! v0.3.1: one frozen bilingual `zh-en-l1-1` trunk plus a 126 KiB FiLM voice
//! adapter per voice, run in-process by the upstream Rust runtime.

pub mod config;
pub mod engine;
pub mod healthcheck;
pub mod logging;
pub mod mdns;
pub mod server;
pub mod service;
pub mod voices;
pub mod wyoming;

/// Service version reported to Wyoming clients and in log lines.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// Program name advertised in the Wyoming `info` event.
pub const PROGRAM_NAME: &str = "chibi-tts";

/// Where the weights come from; used for the `info` attribution.
pub const MODEL_URL: &str = "https://huggingface.co/kevinzhow/mili-tts";
