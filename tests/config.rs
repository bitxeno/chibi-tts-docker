//! Environment parsing and validation.

use chibi_tts_docker::config::{LogLevel, Settings};

fn load(pairs: &[(&str, &str)]) -> Result<Settings, String> {
    Settings::from_pairs(pairs.iter().copied()).map_err(|error| error.to_string())
}

fn voices(settings: &Settings) -> Vec<&str> {
    settings.voices.iter().map(String::as_str).collect()
}

#[test]
fn defaults_are_all_voices_with_suqing_default() {
    let settings = load(&[]).expect("defaults are valid");
    assert_eq!(settings.host, "0.0.0.0");
    assert_eq!(settings.port, 10300);
    assert_eq!(voices(&settings), ["suqing", "linxi", "luchuan"]);
    assert_eq!(settings.default_voice, "suqing");
    assert_eq!(settings.model_dir.to_str(), Some("/opt/model"));
    assert!(!settings.zeroconf);
    assert_eq!(settings.zeroconf_name, "chibi-tts-docker");
    assert_eq!(settings.max_concurrency, 1);
    assert_eq!(settings.max_queue, 8);
    assert_eq!(settings.max_text_chars, 2000);
    assert_eq!(settings.synthesis_timeout.as_secs_f64(), 60.0);
    assert_eq!(settings.speed, 1.0);
    assert_eq!(settings.seed, 42);
    assert_eq!(settings.log_level, LogLevel::Info);
}

#[test]
fn voice_subset_defaults_to_its_first_voice() {
    let settings = load(&[("MILI_VOICES", "linxi")]).expect("subset");
    assert_eq!(voices(&settings), ["linxi"]);
    assert_eq!(settings.default_voice, "linxi");
}

#[test]
fn voice_order_is_kept_and_duplicates_removed() {
    let settings = load(&[("MILI_VOICES", "LINXI, luchuan ,suqing, linxi")]).expect("order");
    assert_eq!(voices(&settings), ["linxi", "luchuan", "suqing"]);
    assert_eq!(settings.default_voice, "linxi");
}

#[test]
fn explicit_default_voice_overrides_the_first_one() {
    let settings = load(&[("DEFAULT_VOICE", "luchuan")]).expect("default");
    assert_eq!(settings.default_voice, "luchuan");
}

#[test]
fn explicit_default_voice_is_case_insensitive() {
    let settings = load(&[("DEFAULT_VOICE", "LINXI")]).expect("case");
    assert_eq!(settings.default_voice, "linxi");
}

#[test]
fn invalid_values_are_rejected() {
    let cases: &[(&str, &str)] = &[
        ("WYOMING_HOST", "bad host"),
        ("WYOMING_PORT", "0"),
        ("WYOMING_PORT", "65536"),
        ("WYOMING_PORT", "nope"),
        ("TTS_SEED", "-1"),
        ("TTS_SEED", "2147483648"),
        ("TTS_SPEED", "0.49"),
        ("TTS_SPEED", "2.01"),
        ("TTS_SPEED", "nan"),
        ("TTS_MAX_TEXT_CHARS", "0"),
        ("TTS_MAX_TEXT_CHARS", "100001"),
        ("MAX_CONCURRENCY", "0"),
        ("MAX_CONCURRENCY", "17"),
        ("MAX_QUEUE", "-1"),
        ("MAX_QUEUE", "101"),
        ("SYNTHESIS_TIMEOUT_SECONDS", "0"),
        ("SYNTHESIS_TIMEOUT_SECONDS", "601"),
        ("MILI_VOICES", ""),
        ("MILI_VOICES", "suqing,unknown"),
        ("MILI_VOICES", "suqing,"),
        ("DEFAULT_VOICE", "not-a-voice"),
        ("WYOMING_ZEROCONF", "sometimes"),
        ("WYOMING_ZEROCONF_NAME", "bad.name"),
        ("WYOMING_ZEROCONF_NAME", "-bad"),
        ("LOG_LEVEL", "verbose"),
    ];
    for (name, value) in cases {
        let error = load(&[(name, value)])
            .err()
            .unwrap_or_else(|| panic!("{name}={value:?} was accepted"));
        assert!(error.contains(name), "{name}={value:?} -> {error}");
    }
}

#[test]
fn default_voice_must_be_installed() {
    let error = load(&[("MILI_VOICES", "suqing"), ("DEFAULT_VOICE", "linxi")])
        .expect_err("default outside MILI_VOICES is rejected");
    assert!(error.contains("DEFAULT_VOICE"), "{error}");
}

#[test]
fn valid_overrides_are_parsed() {
    let settings = load(&[
        ("WYOMING_HOST", "127.0.0.1"),
        ("WYOMING_PORT", "10301"),
        ("MILI_MODEL_DIR", "/models"),
        ("MILI_VOICES", "linxi,suqing"),
        ("DEFAULT_VOICE", "linxi"),
        ("TTS_SPEED", "0.9"),
        ("TTS_SEED", "7"),
        ("TTS_MAX_TEXT_CHARS", "400"),
        ("MAX_CONCURRENCY", "2"),
        ("MAX_QUEUE", "0"),
        ("SYNTHESIS_TIMEOUT_SECONDS", "12.5"),
        ("WYOMING_ZEROCONF", "yes"),
        ("WYOMING_ZEROCONF_NAME", "kitchen-tts"),
        ("WYOMING_ZEROCONF_HOST", "192.168.1.20"),
        ("LOG_LEVEL", "debug"),
    ])
    .expect("valid overrides");

    assert_eq!(settings.host, "127.0.0.1");
    assert_eq!(settings.port, 10301);
    assert_eq!(settings.model_dir.to_str(), Some("/models"));
    assert_eq!(voices(&settings), ["linxi", "suqing"]);
    assert_eq!(settings.default_voice, "linxi");
    assert_eq!(settings.speed, 0.9);
    assert_eq!(settings.seed, 7);
    assert_eq!(settings.max_text_chars, 400);
    assert_eq!(settings.max_concurrency, 2);
    assert_eq!(settings.max_queue, 0);
    assert_eq!(settings.synthesis_timeout.as_secs_f64(), 12.5);
    assert!(settings.zeroconf);
    assert_eq!(settings.zeroconf_name, "kitchen-tts");
    assert_eq!(settings.zeroconf_host.as_deref(), Some("192.168.1.20"));
    assert_eq!(settings.log_level, LogLevel::Debug);
}
