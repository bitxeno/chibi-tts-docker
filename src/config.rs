//! Environment-driven configuration.

use std::collections::BTreeMap;
use std::env;
use std::fmt;
use std::path::PathBuf;
use std::time::Duration;

use crate::voices::VOICE_NAMES;

pub const DEFAULT_HOST: &str = "0.0.0.0";
pub const DEFAULT_PORT: u16 = 10300;
pub const DEFAULT_MODEL_DIR: &str = "/opt/model";
pub const DEFAULT_MAX_TEXT_CHARS: usize = 2000;
pub const DEFAULT_CONCURRENCY: usize = 1;
pub const DEFAULT_MAX_QUEUE: usize = 8;
pub const DEFAULT_TIMEOUT_SECONDS: f64 = 60.0;
pub const DEFAULT_SPEED: f64 = 1.0;
pub const DEFAULT_SEED: u32 = 42;
pub const DEFAULT_ZEROCONF_NAME: &str = "chibi-tts-docker";

/// Log verbosity accepted by `LOG_LEVEL`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LogLevel {
    Debug,
    Info,
    Warning,
    Error,
    Critical,
}

impl LogLevel {
    fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_uppercase().as_str() {
            "DEBUG" => Some(Self::Debug),
            "INFO" => Some(Self::Info),
            "WARNING" => Some(Self::Warning),
            "ERROR" => Some(Self::Error),
            "CRITICAL" => Some(Self::Critical),
            _ => None,
        }
    }
}

/// An environment variable has an invalid value.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigError {
    message: String,
}

impl ConfigError {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for ConfigError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl std::error::Error for ConfigError {}

/// Validated settings consumed by the service.
#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    pub host: String,
    pub port: u16,
    pub model_dir: PathBuf,
    pub voices: Vec<String>,
    pub default_voice: String,
    pub speed: f32,
    pub seed: u32,
    pub max_text_chars: usize,
    pub max_concurrency: usize,
    pub max_queue: usize,
    pub synthesis_timeout: Duration,
    pub zeroconf: bool,
    pub zeroconf_name: String,
    pub zeroconf_host: Option<String>,
    pub log_level: LogLevel,
}

impl Settings {
    /// Parses the process environment.
    pub fn from_env() -> Result<Self, ConfigError> {
        Self::from_pairs(env::vars())
    }

    /// Parses an explicit `NAME=value` collection; used by tests.
    pub fn from_pairs<I, K, V>(pairs: I) -> Result<Self, ConfigError>
    where
        I: IntoIterator<Item = (K, V)>,
        K: Into<String>,
        V: Into<String>,
    {
        let env: BTreeMap<String, String> = pairs
            .into_iter()
            .map(|(key, value)| (key.into(), value.into()))
            .collect();
        let env = Env(env);

        let host = env.get("WYOMING_HOST", DEFAULT_HOST).trim().to_string();
        if host.is_empty() || host.chars().any(char::is_whitespace) {
            return Err(ConfigError::new(
                "WYOMING_HOST must be a non-empty hostname or IP address",
            ));
        }

        let port = env.integer("WYOMING_PORT", DEFAULT_PORT as i64, 1, 65_535)? as u16;
        let seed = env.integer("TTS_SEED", DEFAULT_SEED as i64, 0, 2_147_483_647)? as u32;
        let max_text_chars = env.integer(
            "TTS_MAX_TEXT_CHARS",
            DEFAULT_MAX_TEXT_CHARS as i64,
            1,
            100_000,
        )? as usize;
        let max_concurrency =
            env.integer("MAX_CONCURRENCY", DEFAULT_CONCURRENCY as i64, 1, 16)? as usize;
        let max_queue = env.integer("MAX_QUEUE", DEFAULT_MAX_QUEUE as i64, 0, 100)? as usize;
        let timeout = env.number(
            "SYNTHESIS_TIMEOUT_SECONDS",
            DEFAULT_TIMEOUT_SECONDS,
            0.1,
            600.0,
        )?;
        let speed = env.number("TTS_SPEED", DEFAULT_SPEED, 0.5, 2.0)? as f32;

        let voices = parse_voices(&env)?;
        let default_voice = parse_default_voice(&env, &voices)?;

        let zeroconf = env.boolean("WYOMING_ZEROCONF", false)?;
        let zeroconf_name = env
            .get("WYOMING_ZEROCONF_NAME", DEFAULT_ZEROCONF_NAME)
            .trim()
            .to_string();
        if !valid_dns_label(&zeroconf_name) {
            return Err(ConfigError::new(
                "WYOMING_ZEROCONF_NAME must be a single DNS label of 1-63 letters, \
                 digits or hyphens (no dots)",
            ));
        }
        let zeroconf_host = Some(env.get("WYOMING_ZEROCONF_HOST", "").trim().to_string())
            .filter(|host| !host.is_empty());

        let raw_level = env.get("LOG_LEVEL", "INFO");
        let log_level = LogLevel::parse(&raw_level).ok_or_else(|| {
            ConfigError::new("LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR or CRITICAL")
        })?;

        let model_dir = PathBuf::from(env.get("MILI_MODEL_DIR", DEFAULT_MODEL_DIR));

        Ok(Self {
            host,
            port,
            model_dir,
            voices,
            default_voice,
            speed,
            seed,
            max_text_chars,
            max_concurrency,
            max_queue,
            synthesis_timeout: Duration::from_secs_f64(timeout),
            zeroconf,
            zeroconf_name,
            zeroconf_host,
            log_level,
        })
    }
}

struct Env(BTreeMap<String, String>);

impl Env {
    fn get(&self, name: &str, default: &str) -> String {
        match self.0.get(name) {
            Some(value) if !value.is_empty() => value.clone(),
            _ => default.to_string(),
        }
    }

    fn integer(&self, name: &str, default: i64, low: i64, high: i64) -> Result<i64, ConfigError> {
        let raw = self.get(name, &default.to_string());
        let value = raw
            .parse::<i64>()
            .map_err(|_| ConfigError::new(format!("{name} must be an integer, got {raw:?}")))?;
        if value < low || value > high {
            return Err(ConfigError::new(format!(
                "{name} must be between {low} and {high}, got {value}"
            )));
        }
        Ok(value)
    }

    fn number(&self, name: &str, default: f64, low: f64, high: f64) -> Result<f64, ConfigError> {
        let raw = self.get(name, &default.to_string());
        let value = raw
            .parse::<f64>()
            .map_err(|_| ConfigError::new(format!("{name} must be a number, got {raw:?}")))?;
        // NaN compares false against both bounds.
        if !(low..=high).contains(&value) {
            return Err(ConfigError::new(format!(
                "{name} must be between {low} and {high}, got {raw:?}"
            )));
        }
        Ok(value)
    }

    fn boolean(&self, name: &str, default: bool) -> Result<bool, ConfigError> {
        let raw = self
            .get(name, if default { "true" } else { "false" })
            .trim()
            .to_lowercase();
        match raw.as_str() {
            "1" | "true" | "yes" | "on" => Ok(true),
            "0" | "false" | "no" | "off" => Ok(false),
            _ => Err(ConfigError::new(format!(
                "{name} must be true or false, got {raw:?}"
            ))),
        }
    }
}

fn parse_voices(env: &Env) -> Result<Vec<String>, ConfigError> {
    // An explicitly empty value is an error rather than "use the default".
    let raw = env
        .0
        .get("MILI_VOICES")
        .cloned()
        .unwrap_or_else(|| VOICE_NAMES.join(","));
    let mut voices: Vec<String> = Vec::new();
    for part in raw.split(',') {
        let candidate = part.trim().to_lowercase();
        let known = VOICE_NAMES
            .iter()
            .copied()
            .find(|voice| *voice == candidate)
            .ok_or_else(|| {
                ConfigError::new(format!(
                    "MILI_VOICES must be a comma-separated subset of {}, got {raw:?}",
                    VOICE_NAMES.join(",")
                ))
            })?;
        if !voices.iter().any(|voice| voice == known) {
            voices.push(known.to_string());
        }
    }
    if voices.is_empty() {
        return Err(ConfigError::new(
            "MILI_VOICES must contain at least one voice",
        ));
    }
    Ok(voices)
}

fn parse_default_voice(env: &Env, voices: &[String]) -> Result<String, ConfigError> {
    let raw = env.get("DEFAULT_VOICE", "");
    let raw = raw.trim();
    if raw.is_empty() {
        // No explicit default: the first configured voice is the default, so an
        // ordered MILI_VOICES list doubles as the default-voice switch.
        return Ok(voices[0].clone());
    }
    let selected = raw.to_lowercase();
    if !VOICE_NAMES.contains(&selected.as_str()) {
        return Err(ConfigError::new(format!(
            "DEFAULT_VOICE must be one of {}, got {raw:?}",
            VOICE_NAMES.join(", ")
        )));
    }
    if !voices.iter().any(|voice| voice == &selected) {
        return Err(ConfigError::new(format!(
            "DEFAULT_VOICE {raw:?} is not present in MILI_VOICES={}",
            voices.join(",")
        )));
    }
    Ok(selected)
}

fn valid_dns_label(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.is_empty() || bytes.len() > 63 {
        return false;
    }
    let alnum = |byte: u8| byte.is_ascii_alphanumeric();
    if !alnum(bytes[0]) || !alnum(bytes[bytes.len() - 1]) {
        return false;
    }
    bytes.iter().all(|byte| alnum(*byte) || *byte == b'-')
}
