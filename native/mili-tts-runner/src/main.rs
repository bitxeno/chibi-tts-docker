//! Native runner for the mili-tts v0.3.1 bilingual (zh-en-l1-1) model.
//!
//! The process loads the frozen trunk, mili-yomi-zh, and one 126 KiB FiLM
//! voice adapter per voice once, then serves request/response frames over
//! stdin/stdout so the Python Wyoming service does not pay the model load
//! for every synthesis.
//!
//! Wire format (all integers little-endian):
//!
//!   startup:  one JSON line
//!             {"ok":true,"sample_rate":24000,"hop":256,"voices":["suqing",...]}
//!   request:  one JSON line
//!             {"text":"...","voice":"suqing","speed":1.0,"seed":42}
//!   success:  one JSON line
//!             {"ok":true,"sample_rate":24000,"pcm_bytes":N,"duration_seconds":...}
//!             followed by exactly N bytes of signed 16-bit mono PCM
//!   failure:  one JSON line
//!             {"ok":false,"code":"invalid_text","message":"..."}
//!
//! `speed` is a multiplier over mili-tts's calibrated per-language speed
//! (zh 0.98, en 0.92, cs 0.95); the product is clamped to 0.25..=4.0, the
//! same range the upstream browser demo uses.

use std::collections::HashMap;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};

use mili_web::Mili;
use serde::Deserialize;

const SAMPLE_RATE: u32 = 24_000;
const DEFAULT_SPEED: f32 = 1.0;
const DEFAULT_SEED: u32 = 42;
const TRUNK_FILE: &str = "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-trunk-pn1p0-q8_0.gguf";
const YOMI_FILE: &str = "mili-yomi-zh/mili-yomi-zh-q8_0.gguf";

#[derive(Deserialize)]
struct Request {
    text: String,
    voice: String,
    #[serde(default = "default_speed")]
    speed: f32,
    #[serde(default = "default_seed")]
    seed: u32,
}

fn default_speed() -> f32 {
    DEFAULT_SPEED
}

fn default_seed() -> u32 {
    DEFAULT_SEED
}

fn adapter_file(voice: &str) -> String {
    format!("mili-tts-zh-en/mili-tts-zh-en-v0.3.0-{voice}-pn1p0-q8_0.film.gguf")
}

struct Args {
    model_dir: PathBuf,
    voices: Vec<String>,
}

fn parse_args() -> Result<Args, String> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut model_dir: Option<PathBuf> = None;
    let mut voices: Vec<String> = vec!["suqing".into(), "linxi".into(), "luchuan".into()];

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--model-dir" => {
                i += 1;
                model_dir = Some(PathBuf::from(
                    args.get(i).ok_or("missing value for --model-dir")?,
                ));
            }
            "--voices" => {
                i += 1;
                let raw = args.get(i).ok_or("missing value for --voices")?;
                voices = raw
                    .split(',')
                    .map(str::trim)
                    .filter(|v| !v.is_empty())
                    .map(str::to_owned)
                    .collect();
                if voices.is_empty() {
                    return Err("--voices must name at least one voice".into());
                }
            }
            other => return Err(format!("unknown argument: {other}")),
        }
        i += 1;
    }

    Ok(Args {
        model_dir: model_dir.ok_or("--model-dir is required")?,
        voices,
    })
}

/// Reads a model file and hands out a `'static` slice for the lifetime of
/// the process (the model keeps pointing at this buffer).
fn leak_file(path: &Path) -> Result<&'static [u8], String> {
    let bytes = fs::read(path).map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    Ok(Box::leak(bytes.into_boxed_slice()))
}

fn send_json(out: &mut impl Write, value: &serde_json::Value) -> io::Result<()> {
    writeln!(out, "{value}")?;
    out.flush()
}

fn send_error(out: &mut impl Write, code: &str, message: &str) {
    let value = serde_json::json!({"ok": false, "code": code, "message": message});
    let _ = send_json(out, &value);
}

fn pcm16_le(audio: &[f32]) -> Vec<u8> {
    let mut pcm = Vec::with_capacity(audio.len() * 2);
    for &sample in audio {
        let sample = sample.clamp(-1.0, 1.0);
        let value = (sample * 32767.0).round() as i16;
        pcm.extend_from_slice(&value.to_le_bytes());
    }
    pcm
}

fn run() -> Result<(), String> {
    let args = parse_args()?;

    let yomi_path = args.model_dir.join(YOMI_FILE);
    let trunk_path = args.model_dir.join(TRUNK_FILE);
    for path in [&trunk_path, &yomi_path] {
        if !path.is_file() {
            return Err(format!("model file is missing: {}", path.display()));
        }
    }

    let mut mili = Mili::new();
    mili.load_yomi_bytes(&fs::read(&yomi_path).map_err(|e| e.to_string())?)
        .map_err(|e| format!("failed to load mili-yomi-zh: {e}"))?;
    mili.load_trunk_static(leak_file(&trunk_path)?)
        .map_err(|e| format!("failed to load mili-tts trunk: {e}"))?;

    let mut adapter_index: HashMap<String, usize> = HashMap::new();
    for voice in &args.voices {
        let path = args.model_dir.join(adapter_file(voice));
        if !path.is_file() {
            return Err(format!("voice adapter is missing: {}", path.display()));
        }
        let index = mili
            .load_adapter_static(leak_file(&path)?)
            .map_err(|e| format!("failed to load {voice} voice adapter: {e}"))?;
        adapter_index.insert(voice.clone(), index);
    }

    let stdout = io::stdout();
    let mut out = stdout.lock();
    let ready = serde_json::json!({
        "ok": true,
        "sample_rate": mili.sample_rate(),
        "hop": mili.hop(),
        "voices": args.voices,
    });
    send_json(&mut out, &ready).map_err(|e| e.to_string())?;

    let stdin = io::stdin();
    for line in stdin.lock().lines() {
        let line = line.map_err(|e| e.to_string())?;
        if line.trim().is_empty() {
            continue;
        }
        let request: Request = match serde_json::from_str(&line) {
            Ok(request) => request,
            Err(error) => {
                send_error(&mut out, "invalid_request", &error.to_string());
                continue;
            }
        };
        let Some(&index) = adapter_index.get(&request.voice) else {
            send_error(
                &mut out,
                "invalid_voice",
                &format!("unknown voice: {}", request.voice),
            );
            continue;
        };

        let sentences = mili.read_bilingual(&request.text);
        if sentences.is_empty() {
            send_error(
                &mut out,
                "invalid_text",
                "The text contains nothing pronounceable by the selected voice.",
            );
            continue;
        }

        let mut audio: Vec<f32> = Vec::new();
        let mut failed: Option<String> = None;
        for sentence in &sentences {
            let speed = (request.speed * sentence.default_speed).clamp(0.25, 4.0);
            match mili.synthesize_with_adapter(
                &sentence.symbols,
                &sentence.tones,
                index,
                speed,
                0.0,
                request.seed,
            ) {
                Ok(speech) => audio.extend_from_slice(&speech.audio()),
                Err(error) => {
                    failed = Some(error);
                    break;
                }
            }
        }
        if let Some(message) = failed {
            send_error(&mut out, "internal_error", &message);
            continue;
        }
        if audio.is_empty() {
            send_error(
                &mut out,
                "invalid_text",
                "The text contains nothing pronounceable by the selected voice.",
            );
            continue;
        }

        let pcm = pcm16_le(&audio);
        let header = serde_json::json!({
            "ok": true,
            "sample_rate": SAMPLE_RATE,
            "pcm_bytes": pcm.len(),
            "duration_seconds": pcm.len() as f64 / (2.0 * SAMPLE_RATE as f64),
        });
        if let Err(error) = send_json(&mut out, &header) {
            return Err(error.to_string());
        }
        out.write_all(&pcm).map_err(|e| e.to_string())?;
        out.flush().map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("mili-tts-runner: {error}");
        std::process::exit(1);
    }
}
