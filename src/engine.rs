//! In-process mili-tts v0.3.1 inference.

use std::collections::HashMap;
use std::fmt;
use std::fs;
use std::path::Path;

use mili_web::Mili;

/// Output sample rate of every mili-tts voice.
pub const SAMPLE_RATE: u32 = 24_000;
/// Bytes per PCM sample.
pub const SAMPLE_WIDTH: u16 = 2;
/// Mono output.
pub const CHANNELS: u8 = 1;

/// Shared frozen bilingual trunk inside the model directory.
pub const TRUNK_RELATIVE: &str = "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-trunk-pn1p0-q8_0.gguf";
/// Neural polyphone and prosody front end.
pub const YOMI_RELATIVE: &str = "mili-yomi-zh/mili-yomi-zh-q8_0.gguf";

/// Relative path of one voice's 126 KiB FiLM adapter.
pub fn adapter_relative(voice: &str) -> String {
    format!("mili-tts-zh-en/mili-tts-zh-en-v0.3.0-{voice}-pn1p0-q8_0.film.gguf")
}

/// Raw PCM ready to be placed in Wyoming `audio-chunk` payloads.
#[derive(Debug, Clone, PartialEq)]
pub struct AudioResult {
    pub pcm: Vec<u8>,
    pub sample_rate: u32,
    pub duration_seconds: f64,
}

/// Why synthesis failed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SynthError {
    /// The front end found no pronounceable speech in the text.
    InvalidText,
    /// Inference failed for any other reason.
    Failure(String),
}

/// What the Wyoming layer needs from a speech engine.
pub trait Synthesizer: Send + Sync {
    fn synthesize(&self, voice: &str, text: &str) -> Result<AudioResult, SynthError>;
}

/// A model asset or the model itself could not be loaded.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EngineError(pub String);

impl fmt::Display for EngineError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for EngineError {}

/// mili-tts trunk plus one loaded FiLM adapter per configured voice.
pub struct MiliSynthesizer {
    mili: Mili,
    adapters: HashMap<String, usize>,
    speed: f32,
    seed: u32,
}

impl MiliSynthesizer {
    /// Loads the pinned assets from `model_dir` and warms nothing up yet.
    pub fn load(
        model_dir: &Path,
        voices: &[String],
        speed: f32,
        seed: u32,
    ) -> Result<Self, EngineError> {
        if !model_dir.is_dir() {
            return Err(EngineError(format!(
                "model directory does not exist: {}. Run scripts/fetch-model.sh or set MILI_MODEL_DIR.",
                model_dir.display()
            )));
        }

        let trunk = model_dir.join(TRUNK_RELATIVE);
        let yomi = model_dir.join(YOMI_RELATIVE);
        for path in [&trunk, &yomi] {
            if !path.is_file() {
                return Err(EngineError(format!(
                    "model file is missing: {}",
                    path.display()
                )));
            }
        }
        for voice in voices {
            let path = model_dir.join(adapter_relative(voice));
            if !path.is_file() {
                return Err(EngineError(format!(
                    "voice adapter is missing: {}",
                    path.display()
                )));
            }
        }

        let mut mili = Mili::new();
        let yomi_bytes = fs::read(&yomi)
            .map_err(|error| EngineError(format!("cannot read {}: {error}", yomi.display())))?;
        mili.load_yomi_bytes(&yomi_bytes)
            .map_err(|error| EngineError(format!("failed to load mili-yomi-zh: {error}")))?;
        mili.load_trunk_static(leak(&trunk)?)
            .map_err(|error| EngineError(format!("failed to load mili-tts trunk: {error}")))?;

        let mut adapters = HashMap::new();
        for voice in voices {
            let path = model_dir.join(adapter_relative(voice));
            let index = mili.load_adapter_static(leak(&path)?).map_err(|error| {
                EngineError(format!("failed to load the {voice} voice adapter: {error}"))
            })?;
            adapters.insert(voice.clone(), index);
            log::debug!("Loaded {voice} FiLM voice adapter (handle {index})");
        }

        let sample_rate = mili.sample_rate();
        if sample_rate != SAMPLE_RATE {
            return Err(EngineError(format!(
                "the model reports a {sample_rate} Hz sample rate; this service expects {SAMPLE_RATE} Hz"
            )));
        }

        Ok(Self {
            mili,
            adapters,
            speed,
            seed,
        })
    }
}

impl Synthesizer for MiliSynthesizer {
    fn synthesize(&self, voice: &str, text: &str) -> Result<AudioResult, SynthError> {
        let Some(&adapter) = self.adapters.get(voice) else {
            return Err(SynthError::Failure(format!(
                "voice {voice:?} is not loaded"
            )));
        };

        let sentences = self.mili.read_bilingual(text);
        if sentences.is_empty() {
            return Err(SynthError::InvalidText);
        }

        let mut audio: Vec<f32> = Vec::new();
        for sentence in &sentences {
            // TTS_SPEED multiplies the model's calibrated per-language pace,
            // clamped to the range the upstream runtime documents.
            let speed = (self.speed * sentence.default_speed).clamp(0.25, 4.0);
            let speech = self
                .mili
                .synthesize_with_adapter(
                    &sentence.symbols,
                    &sentence.tones,
                    adapter,
                    speed,
                    0.0,
                    self.seed,
                )
                .map_err(SynthError::Failure)?;
            audio.extend_from_slice(&speech.audio());
        }

        if audio.is_empty() {
            return Err(SynthError::InvalidText);
        }

        let mut pcm = Vec::with_capacity(audio.len() * 2);
        for sample in audio {
            let value = (sample.clamp(-1.0, 1.0) * 32767.0).round() as i16;
            pcm.extend_from_slice(&value.to_le_bytes());
        }
        let duration_seconds = pcm.len() as f64 / (SAMPLE_WIDTH as f64 * SAMPLE_RATE as f64);
        Ok(AudioResult {
            pcm,
            sample_rate: SAMPLE_RATE,
            duration_seconds,
        })
    }
}

/// Reads a model file into a buffer the model can borrow for its lifetime.
fn leak(path: &Path) -> Result<&'static [u8], EngineError> {
    let bytes = fs::read(path)
        .map_err(|error| EngineError(format!("cannot read {}: {error}", path.display())))?;
    Ok(Box::leak(bytes.into_boxed_slice()))
}
