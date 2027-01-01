//! Wyoming wire codec and event payloads.

use std::io::{BufReader, Cursor};

use serde_json::Value;

use chibi_tts_docker::config::Settings;
use chibi_tts_docker::wyoming::{
    self, audio_chunk_event, audio_start_event, audio_stop_event, describe_event, error_event,
    info_event, parse_synthesize, read_event, write_event, Event,
};

fn encode(event: &Event) -> Vec<u8> {
    let mut buffer = Vec::new();
    write_event(&mut buffer, event).expect("write event");
    buffer
}

fn decode(bytes: &[u8]) -> Vec<Event> {
    let mut reader = BufReader::new(Cursor::new(bytes.to_vec()));
    let mut events = Vec::new();
    while let Some(event) = read_event(&mut reader) {
        events.push(event);
    }
    events
}

fn header(bytes: &[u8]) -> Value {
    let line = bytes.split(|byte| *byte == b'\n').next().expect("header");
    serde_json::from_slice(line).expect("header is JSON")
}

#[test]
fn events_round_trip_with_data_and_payload() {
    let event = Event::with_payload(
        wyoming::AUDIO_CHUNK,
        serde_json::json!({"rate": 24000, "width": 2, "channels": 1, "timestamp": null}),
        vec![1, 2, 3, 4],
    );
    let decoded = decode(&encode(&event));
    assert_eq!(decoded, vec![event]);
}

#[test]
fn events_without_data_omit_data_length() {
    let bytes = encode(&describe_event());
    let header = header(&bytes);
    assert_eq!(header["type"], "describe");
    assert!(header.get("data_length").is_none());
    assert!(header.get("payload_length").is_none());
    assert_eq!(header["version"], wyoming::PROTOCOL_VERSION);
    assert_eq!(decode(&bytes), vec![describe_event()]);
}

#[test]
fn payload_length_is_reported_in_the_header() {
    let chunk = audio_chunk_event(24_000, &[7; 32]);
    let bytes = encode(&chunk);
    assert_eq!(header(&bytes)["payload_length"], 32);
    assert!(header(&bytes)["data_length"].as_u64().unwrap() > 0);
}

#[test]
fn header_and_trailing_data_are_merged() {
    // A client may put part of the data in the header and the rest after it.
    // 22 is the byte length of the trailing JSON object below.
    let header =
        br#"{"type":"synthesize","version":"1.12.0","data":{"text":"hi"},"data_length":22}"#;
    let tail = br#"{"text_format":"ssml"}"#;
    let mut bytes = header.to_vec();
    bytes.push(b'\n');
    bytes.extend_from_slice(tail);

    let events = decode(&bytes);
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].data["text"], "hi");
    assert_eq!(events[0].data["text_format"], "ssml");
}

#[test]
fn malformed_frames_end_the_stream() {
    assert!(decode(b"not json\n").is_empty());
    assert!(decode(b"{\"type\":1}\n").is_empty());
    assert!(decode(b"\n").is_empty());
    // An oversized data_length is refused instead of allocating.
    assert!(decode(b"{\"type\":\"synthesize\",\"data_length\":1099511627776}\n").is_empty());
}

#[test]
fn info_event_advertises_three_bilingual_voices() {
    let settings = Settings::from_pairs(Vec::<(&str, &str)>::new()).expect("defaults");
    let info = info_event(&settings);
    assert_eq!(info.kind, wyoming::INFO);

    let programs = info.data["tts"].as_array().expect("tts array");
    assert_eq!(programs.len(), 1);
    let program = &programs[0];
    assert_eq!(program["name"], "chibi-tts");
    assert_eq!(program["installed"], true);
    assert_eq!(program["supports_synthesize_streaming"], false);
    assert!(program["description"]
        .as_str()
        .unwrap()
        .contains("mili-tts"));
    assert!(program["attribution"]["url"]
        .as_str()
        .unwrap()
        .ends_with("/kevinzhow/mili-tts"));

    let voices = program["voices"].as_array().expect("voices array");
    let names: Vec<&str> = voices
        .iter()
        .map(|voice| voice["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, ["suqing", "linxi", "luchuan"]);
    for voice in voices {
        assert_eq!(voice["installed"], true);
        assert_eq!(voice["languages"], serde_json::json!(["zh-CN", "en-US"]));
        assert!(voice.get("speakers").is_some());
    }

    for domain in ["asr", "handle", "intent", "wake", "mic", "snd"] {
        assert_eq!(info.data[domain], serde_json::json!([]), "{domain}");
    }
    assert!(wyoming::info_has_installed_voice(&info));
}

#[test]
fn info_event_only_lists_installed_voices() {
    let settings = Settings::from_pairs([("MILI_VOICES", "linxi")]).expect("subset");
    let info = info_event(&settings);
    let voices = info.data["tts"][0]["voices"].as_array().expect("voices");
    assert_eq!(voices.len(), 1);
    assert_eq!(voices[0]["name"], "linxi");
    assert!(wyoming::info_has_installed_voice(&info));
}

#[test]
fn audio_events_carry_the_pcm_format() {
    let start = audio_start_event(24_000);
    assert_eq!(start.kind, wyoming::AUDIO_START);
    assert_eq!(start.data["rate"], 24_000);
    assert_eq!(start.data["width"], 2);
    assert_eq!(start.data["channels"], 1);

    let stop = audio_stop_event();
    assert_eq!(stop.kind, wyoming::AUDIO_STOP);
    assert_eq!(stop.payload, None);
}

#[test]
fn synthesize_request_is_parsed() {
    let event = Event::with_data(
        wyoming::SYNTHESIZE,
        serde_json::json!({"text": "你好", "voice": {"name": "linxi", "language": "zh-CN"}}),
    );
    let request = parse_synthesize(&event).expect("request");
    assert_eq!(request.text, "你好");
    assert_eq!(request.text_format, None);
    let voice = request.voice.expect("voice");
    assert_eq!(voice.name.as_deref(), Some("linxi"));
    assert_eq!(voice.language.as_deref(), Some("zh-CN"));
    assert_eq!(voice.speaker, None);
}

#[test]
fn synthesize_without_a_voice_or_text() {
    let plain = Event::with_data(wyoming::SYNTHESIZE, serde_json::json!({"text": "hi"}));
    let request = parse_synthesize(&plain).expect("request");
    assert!(request.voice.is_none());

    let mut empty_voice = Event::with_data(
        wyoming::SYNTHESIZE,
        serde_json::json!({"text": "hi", "voice": {}}),
    );
    assert!(parse_synthesize(&empty_voice)
        .expect("request")
        .voice
        .is_none());

    empty_voice.data = serde_json::json!({});
    assert!(parse_synthesize(&empty_voice).is_err());
    empty_voice.data = serde_json::json!({"text": 7});
    assert!(parse_synthesize(&empty_voice).is_err());
}

#[test]
fn error_events_carry_a_code() {
    let event = error_event("invalid_voice", "Unknown voice");
    assert_eq!(event.kind, wyoming::ERROR);
    assert_eq!(event.data["code"], "invalid_voice");
    assert_eq!(event.data["text"], "Unknown voice");
}
