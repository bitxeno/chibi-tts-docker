//! Voice catalogue and Wyoming voice request routing.
//!
//! Every mili-tts v0.3.1 voice is a 126 KiB FiLM adapter over the same frozen
//! bilingual trunk, so each voice speaks both `zh-CN` and `en-US`.

use std::fmt;

/// Voices baked into the published image, in catalogue order.
pub const VOICE_NAMES: [&str; 3] = ["suqing", "linxi", "luchuan"];

/// Every mili-tts voice is bilingual.
pub const VOICE_LANGUAGES: [&str; 2] = ["zh-CN", "en-US"];

/// Human-readable description shown in the Wyoming `info` event.
pub fn description(voice: &str) -> &'static str {
    match voice {
        "suqing" => "苏晴 · warm female Mandarin/English voice · mili-tts Q8_0",
        "linxi" => "林溪 · expressive female Mandarin/English voice · mili-tts Q8_0",
        "luchuan" => "陆川 · clear male Mandarin/English voice · mili-tts Q8_0",
        _ => "mili-tts voice · Q8_0",
    }
}

/// Normalises a requested voice name, returning the catalogue spelling.
pub fn normalize_voice_name(name: &str) -> Option<&'static str> {
    let candidate = name.trim().to_lowercase();
    VOICE_NAMES
        .iter()
        .copied()
        .find(|known| *known == candidate)
}

/// Normalises a language tag to the `zh`/`en` shorthand this model understands.
pub fn normalize_language(tag: &str) -> Option<&'static str> {
    match tag.trim().to_lowercase().replace('_', "-").as_str() {
        "zh" | "zh-cn" | "zh-hans" | "zh-hans-cn" | "cmn" => Some("zh"),
        "en" | "en-us" => Some("en"),
        _ => None,
    }
}

/// The fields of a Wyoming `SynthesizeVoice` this service inspects.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct VoiceRequest {
    pub name: Option<String>,
    pub language: Option<String>,
    pub speaker: Option<String>,
}

/// The client asked for a voice or language this image cannot provide.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VoiceResolutionError {
    pub code: &'static str,
    pub message: String,
}

impl VoiceResolutionError {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

impl fmt::Display for VoiceResolutionError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl std::error::Error for VoiceResolutionError {}

fn blank(value: &Option<String>) -> bool {
    value.as_deref().map(str::is_empty).unwrap_or(true)
}

/// Resolves a request to an installed voice.
///
/// Voice name has priority, then language, then the configured default. An
/// explicitly requested but unavailable value never silently falls back.
pub fn resolve_voice(
    voice: Option<&VoiceRequest>,
    installed: &[String],
    default_voice: &str,
) -> Result<String, VoiceResolutionError> {
    let request = voice.cloned().unwrap_or_default();

    if !blank(&request.speaker) {
        return Err(VoiceResolutionError::new(
            "unsupported_speaker",
            "This voice does not have selectable speakers; omit 'speaker'.",
        ));
    }

    if !blank(&request.name) {
        let requested = request.name.as_deref().unwrap_or_default();
        let selected = normalize_voice_name(requested).ok_or_else(|| {
            let offered = installed.join(", ");
            VoiceResolutionError::new(
                "invalid_voice",
                format!("Unknown voice {requested:?}. Available voices: {offered}."),
            )
        })?;
        if !installed.iter().any(|voice| voice == selected) {
            return Err(VoiceResolutionError::new(
                "invalid_voice",
                format!("Voice {requested:?} is not installed in this image."),
            ));
        }
        return Ok(selected.to_string());
    }

    if !blank(&request.language) {
        let requested = request.language.as_deref().unwrap_or_default();
        if normalize_language(requested).is_none() {
            return Err(VoiceResolutionError::new(
                "invalid_voice",
                format!("Unsupported language {requested:?}. Supported languages: zh-CN, en-US."),
            ));
        }
        if !installed.iter().any(|voice| voice == default_voice) {
            return Err(VoiceResolutionError::new(
                "invalid_voice",
                format!("Default voice {default_voice:?} is not installed."),
            ));
        }
        return Ok(default_voice.to_string());
    }

    if !installed.iter().any(|voice| voice == default_voice) {
        return Err(VoiceResolutionError::new(
            "invalid_voice",
            format!("Default voice {default_voice:?} is not installed."),
        ));
    }
    Ok(default_voice.to_string())
}
