//! Wyoming protocol event codec and the events this service speaks.
//!
//! Wire format per event: one JSON header line, then `data_length` bytes of
//! JSON when the header carries `data_length`, then `payload_length` bytes of
//! binary payload when it carries `payload_length`.

use std::io::{self, BufRead, Write};

use serde_json::{json, Map, Value};

use crate::config::Settings;
use crate::voices::{self, VoiceRequest};

/// Wyoming protocol version written into every header.
pub const PROTOCOL_VERSION: &str = "1.12.0";

/// Largest accepted `data_length`; protects against malformed headers.
const MAX_DATA_BYTES: u64 = 1 << 20;

/// Largest accepted `payload_length` (audio chunks are far smaller).
const MAX_PAYLOAD_BYTES: u64 = 16 << 20;

/// PCM bytes per `audio-chunk`, matching the previous service.
pub const AUDIO_CHUNK_BYTES: usize = 4096;

pub const AUDIO_START: &str = "audio-start";
pub const AUDIO_CHUNK: &str = "audio-chunk";
pub const AUDIO_STOP: &str = "audio-stop";
pub const DESCRIBE: &str = "describe";
pub const INFO: &str = "info";
pub const SYNTHESIZE: &str = "synthesize";
pub const ERROR: &str = "error";

/// One Wyoming event.
#[derive(Debug, Clone, PartialEq)]
pub struct Event {
    pub kind: String,
    pub data: Value,
    pub payload: Option<Vec<u8>>,
}

impl Event {
    pub fn new(kind: &str) -> Self {
        Self {
            kind: kind.to_string(),
            data: Value::Object(Map::new()),
            payload: None,
        }
    }

    pub fn with_data(kind: &str, data: Value) -> Self {
        Self {
            kind: kind.to_string(),
            data,
            payload: None,
        }
    }

    pub fn with_payload(kind: &str, data: Value, payload: Vec<u8>) -> Self {
        Self {
            kind: kind.to_string(),
            data,
            payload: Some(payload),
        }
    }
}

/// Reads one event; `None` means end of stream or a malformed frame.
pub fn read_event<R: BufRead>(reader: &mut R) -> Option<Event> {
    let mut line = Vec::new();
    // Bounded retries so a socket left in non-blocking mode cannot hang a
    // caller forever: 5 ms x 2000 is ten seconds of silence.
    let mut retries = 0;
    loop {
        match reader.read_until(b'\n', &mut line) {
            Ok(0) => return None,
            Ok(_) => break,
            // A socket that is still non-blocking should not end the session.
            Err(error)
                if error.kind() == io::ErrorKind::WouldBlock
                    || error.kind() == io::ErrorKind::TimedOut
                    || error.kind() == io::ErrorKind::Interrupted =>
            {
                retries += 1;
                if retries > 2_000 {
                    return None;
                }
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Err(_) => return None,
        }
    }
    let text = std::str::from_utf8(&line).ok()?;
    let text = text.trim_end_matches(['\n', '\r']);
    if text.trim().is_empty() {
        return None;
    }

    let mut header: Value = serde_json::from_str(text).ok()?;
    let object = header.as_object_mut()?;
    let kind = object.get("type")?.as_str()?.to_string();
    let data_length = object
        .get("data_length")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    let payload_length = object
        .get("payload_length")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    if data_length > MAX_DATA_BYTES || payload_length > MAX_PAYLOAD_BYTES {
        return None;
    }

    let mut data = object.remove("data").unwrap_or(Value::Null);
    if data_length > 0 {
        let mut buffer = vec![0u8; data_length as usize];
        reader.read_exact(&mut buffer).ok()?;
        let extra: Value = serde_json::from_slice(&buffer).ok()?;
        match (&mut data, extra) {
            (Value::Object(base), Value::Object(extra)) => base.extend(extra),
            (slot, extra) => *slot = extra,
        }
    }

    let payload = if payload_length > 0 {
        let mut buffer = vec![0u8; payload_length as usize];
        reader.read_exact(&mut buffer).ok()?;
        Some(buffer)
    } else {
        None
    };

    if data.is_null() {
        data = Value::Object(Map::new());
    }
    Some(Event {
        kind,
        data,
        payload,
    })
}

/// Writes one event and flushes it to the socket.
pub fn write_event<W: Write>(writer: &mut W, event: &Event) -> io::Result<()> {
    let mut header = Map::new();
    header.insert("type".to_string(), Value::String(event.kind.clone()));
    header.insert(
        "version".to_string(),
        Value::String(PROTOCOL_VERSION.to_string()),
    );

    let data_bytes = match &event.data {
        Value::Object(map) if !map.is_empty() => Some(serde_json::to_vec(&event.data)?),
        _ => None,
    };
    if let Some(bytes) = &data_bytes {
        header.insert("data_length".to_string(), json!(bytes.len()));
    }
    if let Some(payload) = &event.payload {
        header.insert("payload_length".to_string(), json!(payload.len()));
    }

    let mut frame = serde_json::to_vec(&Value::Object(header))?;
    frame.push(b'\n');
    if let Some(bytes) = data_bytes {
        frame.extend_from_slice(&bytes);
    }
    if let Some(payload) = &event.payload {
        frame.extend_from_slice(payload);
    }
    writer.write_all(&frame)?;
    writer.flush()
}

/// The `info` reply for `describe`.
pub fn info_event(settings: &Settings) -> Event {
    let attribution = json!({"name": "kevinzhow", "url": crate::MODEL_URL});
    let voices: Vec<Value> = settings
        .voices
        .iter()
        .map(|voice| {
            json!({
                "name": voice,
                "attribution": attribution.clone(),
                "installed": true,
                "description": voices::description(voice),
                "version": crate::VERSION,
                "languages": voices::VOICE_LANGUAGES,
                "speakers": Value::Null,
            })
        })
        .collect();

    let program = json!({
        "name": crate::PROGRAM_NAME,
        "attribution": attribution,
        "installed": true,
        "description": "Offline neural speech synthesis for Home Assistant (mili-tts, Rust + GGUF, CPU)",
        "version": crate::VERSION,
        "voices": voices,
        "supports_synthesize_streaming": false,
    });

    Event::with_data(
        INFO,
        json!({
            "asr": [],
            "tts": [program],
            "handle": [],
            "intent": [],
            "wake": [],
            "mic": [],
            "snd": [],
        }),
    )
}

pub fn error_event(code: &str, text: &str) -> Event {
    Event::with_data(ERROR, json!({"text": text, "code": code}))
}

pub fn audio_start_event(rate: u32) -> Event {
    Event::with_data(
        AUDIO_START,
        json!({"rate": rate, "width": 2, "channels": 1, "timestamp": Value::Null}),
    )
}

pub fn audio_chunk_event(rate: u32, audio: &[u8]) -> Event {
    Event::with_payload(
        AUDIO_CHUNK,
        json!({"rate": rate, "width": 2, "channels": 1, "timestamp": Value::Null}),
        audio.to_vec(),
    )
}

pub fn audio_stop_event() -> Event {
    Event::new(AUDIO_STOP)
}

pub fn describe_event() -> Event {
    Event::new(DESCRIBE)
}

/// A parsed Wyoming `synthesize` request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SynthesizeRequest {
    pub text: String,
    pub voice: Option<VoiceRequest>,
    pub text_format: Option<String>,
}

pub fn parse_synthesize(event: &Event) -> Result<SynthesizeRequest, String> {
    let data = event
        .data
        .as_object()
        .ok_or_else(|| "synthesize data is not an object".to_string())?;
    let text = data
        .get("text")
        .and_then(Value::as_str)
        .ok_or_else(|| "synthesize has no text".to_string())?
        .to_string();
    let text_format = data
        .get("text_format")
        .and_then(Value::as_str)
        .map(str::to_string);
    let voice = data.get("voice").and_then(parse_voice);
    Ok(SynthesizeRequest {
        text,
        voice,
        text_format,
    })
}

fn parse_voice(value: &Value) -> Option<VoiceRequest> {
    let object = value.as_object()?;
    if !object.contains_key("name")
        && !object.contains_key("language")
        && !object.contains_key("speaker")
    {
        return None;
    }
    Some(VoiceRequest {
        name: object
            .get("name")
            .and_then(Value::as_str)
            .map(str::to_string),
        language: object
            .get("language")
            .and_then(Value::as_str)
            .map(str::to_string),
        speaker: object
            .get("speaker")
            .and_then(Value::as_str)
            .map(str::to_string),
    })
}

/// True when an `info` event advertises at least one installed voice.
pub fn info_has_installed_voice(event: &Event) -> bool {
    let Some(programs) = event.data.get("tts").and_then(Value::as_array) else {
        return false;
    };
    programs.iter().any(|program| {
        program.get("installed").and_then(Value::as_bool) == Some(true)
            && program
                .get("voices")
                .and_then(Value::as_array)
                .map(|voices| {
                    voices
                        .iter()
                        .any(|voice| voice.get("installed").and_then(Value::as_bool) == Some(true))
                })
                .unwrap_or(false)
    })
}
