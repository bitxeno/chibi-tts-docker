//! Voice catalogue and Wyoming voice request routing.

use chibi_tts_docker::voices::{
    description, normalize_language, normalize_voice_name, resolve_voice, VoiceRequest,
    VOICE_LANGUAGES, VOICE_NAMES,
};

fn installed() -> Vec<String> {
    VOICE_NAMES.iter().map(|voice| voice.to_string()).collect()
}

fn request(name: Option<&str>, language: Option<&str>, speaker: Option<&str>) -> VoiceRequest {
    VoiceRequest {
        name: name.map(str::to_string),
        language: language.map(str::to_string),
        speaker: speaker.map(str::to_string),
    }
}

#[test]
fn language_aliases_are_normalized() {
    for tag in ["zh-CN", "zh-cn", "zh_CN", "zh-Hans", "zh-Hans-CN", "cmn"] {
        assert_eq!(normalize_language(tag), Some("zh"), "{tag}");
    }
    for tag in ["en", "en-us", "EN_US"] {
        assert_eq!(normalize_language(tag), Some("en"), "{tag}");
    }
    for tag in ["ja", "zh-TW", "en-GB"] {
        assert_eq!(normalize_language(tag), None, "{tag}");
    }
}

#[test]
fn voice_names_are_normalized() {
    assert_eq!(VOICE_NAMES, ["suqing", "linxi", "luchuan"]);
    assert_eq!(normalize_voice_name("SUQING"), Some("suqing"));
    assert_eq!(normalize_voice_name(" linxi "), Some("linxi"));
    assert_eq!(normalize_voice_name("unknown"), None);
    assert_eq!(VOICE_LANGUAGES, ["zh-CN", "en-US"]);
    for voice in VOICE_NAMES {
        assert!(!description(voice).is_empty());
    }
}

#[test]
fn explicit_name_wins_over_language() {
    let voice = request(Some("linxi"), Some("zh-CN"), None);
    assert_eq!(
        resolve_voice(Some(&voice), &installed(), "suqing"),
        Ok("linxi".to_string())
    );
}

#[test]
fn voice_name_is_case_insensitive() {
    let voice = request(Some("LUCHUAN"), None, None);
    assert_eq!(
        resolve_voice(Some(&voice), &installed(), "suqing"),
        Ok("luchuan".to_string())
    );
}

#[test]
fn language_field_routes_to_the_default_voice() {
    let voice = request(None, Some("en-US"), None);
    assert_eq!(
        resolve_voice(Some(&voice), &installed(), "suqing"),
        Ok("suqing".to_string())
    );
    assert_eq!(
        resolve_voice(Some(&voice), &installed(), "linxi"),
        Ok("linxi".to_string())
    );
}

#[test]
fn no_voice_uses_the_configured_default() {
    assert_eq!(
        resolve_voice(None, &installed(), "suqing"),
        Ok("suqing".to_string())
    );
    let empty = request(Some(""), Some(""), Some(""));
    assert_eq!(
        resolve_voice(Some(&empty), &installed(), "linxi"),
        Ok("linxi".to_string())
    );
}

#[test]
fn invalid_or_unavailable_requests_are_rejected() {
    let cases: &[(VoiceRequest, &[&str], &str)] = &[
        (request(Some("bogus"), None, None), &[], "invalid_voice"),
        (
            request(Some("linxi"), None, None),
            &["suqing"],
            "invalid_voice",
        ),
        (request(None, Some("ja-JP"), None), &[], "invalid_voice"),
        (
            request(None, None, Some("alice")),
            &[],
            "unsupported_speaker",
        ),
        (
            request(Some("suqing"), None, Some("alice")),
            &[],
            "unsupported_speaker",
        ),
    ];
    for (voice, available, code) in cases {
        let voices: Vec<String> = if available.is_empty() {
            installed()
        } else {
            available.iter().map(|voice| voice.to_string()).collect()
        };
        let error = resolve_voice(Some(voice), &voices, "suqing")
            .err()
            .unwrap_or_else(|| panic!("{voice:?} was accepted"));
        assert_eq!(error.code, *code, "{voice:?}");
    }
}

#[test]
fn unknown_voice_lists_only_installed_voices() {
    let voice = request(Some("bogus"), None, None);
    let voices = vec!["suqing".to_string(), "linxi".to_string()];
    let error = resolve_voice(Some(&voice), &voices, "suqing").expect_err("unknown voice");
    assert!(error.message.contains("suqing"), "{}", error.message);
    assert!(error.message.contains("linxi"), "{}", error.message);
    assert!(!error.message.contains("luchuan"), "{}", error.message);
}
