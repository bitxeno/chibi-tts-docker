//! Real-model synthesis. Skipped when the pinned assets are not cached.

use std::path::Path;

use chibi_tts_docker::engine::{
    adapter_relative, MiliSynthesizer, Synthesizer, TRUNK_RELATIVE, YOMI_RELATIVE,
};

const VOICES: [&str; 3] = ["suqing", "linxi", "luchuan"];

fn assets() -> Option<std::path::PathBuf> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(".cache")
        .join("model");
    let required = [root.join(TRUNK_RELATIVE), root.join(YOMI_RELATIVE)];
    if !required.iter().all(|path| path.is_file())
        || !VOICES
            .iter()
            .all(|voice| root.join(adapter_relative(voice)).is_file())
    {
        eprintln!("skipping: run scripts/fetch-model.sh to enable real-model tests");
        return None;
    }
    Some(root)
}

fn rms(pcm: &[u8]) -> f64 {
    assert!(!pcm.is_empty() && pcm.len().is_multiple_of(2));
    let samples: Vec<f64> = pcm
        .as_chunks::<2>()
        .0
        .iter()
        .map(|pair| i16::from_le_bytes(*pair) as f64)
        .collect();
    (samples.iter().map(|value| value * value).sum::<f64>() / samples.len() as f64).sqrt()
}

#[test]
fn real_model_generates_valid_deterministic_pcm() {
    let Some(root) = assets() else { return };
    let voices: Vec<String> = VOICES.iter().map(|voice| voice.to_string()).collect();
    let engine = MiliSynthesizer::load(&root, &voices, 1.0, 42).expect("load the model");

    let cases = [
        ("suqing", "主人，早上好！今天天气不错。"),
        ("suqing", "Good morning, Master. Have a wonderful day."),
        ("linxi", "主人，早上好！今天天气不错。"),
        ("luchuan", "主人，早上好！今天天气不错。"),
    ];
    for (voice, text) in cases {
        let first = engine.synthesize(voice, text).expect("synthesis");
        let second = engine.synthesize(voice, text).expect("synthesis");
        assert_eq!(first.sample_rate, 24_000);
        assert!(
            first.duration_seconds > 0.3 && first.duration_seconds < 15.0,
            "{voice}: {}",
            first.duration_seconds
        );
        assert_eq!(first.pcm.len() % 2, 0);
        assert_eq!(first.pcm, second.pcm, "{voice} is not deterministic");
        assert!(rms(&first.pcm) > 100.0, "{voice} is silent");
        assert!(first.pcm.iter().any(|byte| *byte != 0));
    }
}

#[test]
fn real_voices_are_distinct() {
    let Some(root) = assets() else { return };
    let voices: Vec<String> = VOICES.iter().map(|voice| voice.to_string()).collect();
    let engine = MiliSynthesizer::load(&root, &voices, 1.0, 42).expect("load the model");

    let text = "主人，早上好！今天天气不错。";
    let outputs: Vec<Vec<u8>> = VOICES
        .iter()
        .map(|voice| engine.synthesize(voice, text).expect("synthesis").pcm)
        .collect();
    assert!(outputs.iter().all(|pcm| rms(pcm) > 100.0));
    for (index, first) in outputs.iter().enumerate() {
        for second in outputs.iter().skip(index + 1) {
            assert_ne!(first, second, "two voices produced identical audio");
        }
    }
}

#[test]
fn real_engine_rejects_unpronounceable_text() {
    let Some(root) = assets() else { return };
    let engine = MiliSynthesizer::load(&root, &["suqing".to_string()], 1.0, 42).expect("load");
    assert!(engine.synthesize("suqing", "!!!").is_err());
    assert!(
        engine.synthesize("linxi", "你好").is_err(),
        "unloaded voice"
    );
}

#[test]
fn missing_model_directory_is_a_clear_startup_error() {
    let error = MiliSynthesizer::load(
        Path::new("does-not-exist"),
        &["suqing".to_string()],
        1.0,
        42,
    )
    .err()
    .expect("a missing model directory is an error");
    assert!(
        error.0.contains("model directory does not exist"),
        "{error}"
    );
}
