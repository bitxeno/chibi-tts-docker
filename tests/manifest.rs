//! The pinned asset list and (when present) the local model cache.

use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};

const VOICES: [&str; 3] = ["suqing", "linxi", "luchuan"];

struct Entry {
    sha256: String,
    path: String,
    group: String,
}

fn project_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).to_path_buf()
}

fn cache_dir() -> PathBuf {
    project_root().join(".cache").join("model")
}

fn entries() -> Vec<Entry> {
    let text = fs::read_to_string(project_root().join("model-files.sha256"))
        .expect("model-files.sha256 is readable");
    let mut entries = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let fields: Vec<&str> = line.split_whitespace().collect();
        assert_eq!(fields.len(), 3, "malformed line: {line:?}");
        entries.push(Entry {
            sha256: fields[0].to_string(),
            path: fields[1].to_string(),
            group: fields[2].to_string(),
        });
    }
    entries
}

fn sha256_of(path: &Path) -> String {
    let bytes = fs::read(path).expect("read model file");
    let mut digest = Sha256::new();
    digest.update(&bytes);
    format!("{:x}", digest.finalize())
}

#[test]
fn manifest_lists_the_pinned_assets() {
    let entries = entries();
    assert_eq!(entries.len(), 9);

    let paths: BTreeSet<&str> = entries.iter().map(|entry| entry.path.as_str()).collect();
    assert_eq!(paths.len(), entries.len(), "duplicate paths");
    for required in [
        "LICENSE",
        "NOTICE",
        "mili-tts-zh-en/mili-tts-zh-en-v0.3.0-trunk-pn1p0-q8_0.gguf",
        "mili-yomi-zh/mili-yomi-zh-q8_0.gguf",
    ] {
        assert!(paths.contains(required), "{required}");
    }

    for entry in &entries {
        assert_eq!(entry.sha256.len(), 64, "{}", entry.path);
        assert!(
            entry
                .sha256
                .bytes()
                .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase()),
            "{}",
            entry.path
        );
        assert!(
            entry.group == "common" || VOICES.contains(&entry.group.as_str()),
            "{}",
            entry.group
        );
    }

    let groups: BTreeSet<&str> = entries.iter().map(|entry| entry.group.as_str()).collect();
    assert_eq!(
        groups,
        BTreeSet::from(["common", "suqing", "linxi", "luchuan"])
    );

    // Only Q8_0 GGUF files: no F16 or Q4_1 variants are pinned.
    for path in &paths {
        assert!(!path.contains("f16") && !path.contains("q4_1"), "{path}");
    }
    let gguf: BTreeSet<&str> = paths
        .iter()
        .copied()
        .filter(|path| path.ends_with(".gguf"))
        .collect();
    assert_eq!(gguf.len(), 5);
    for voice in VOICES {
        assert!(
            gguf.iter()
                .any(|path| path.contains(voice) && path.ends_with(".film.gguf")),
            "missing adapter for {voice}"
        );
    }
}

#[test]
fn cached_assets_match_the_manifest() {
    let cache = cache_dir();
    if !cache.is_dir() {
        eprintln!("skipping: run scripts/fetch-model.sh to populate {cache:?}");
        return;
    }
    for entry in entries() {
        let path = cache.join(&entry.path);
        if !path.is_file() {
            eprintln!("skipping {}: not cached", entry.path);
            continue;
        }
        assert_eq!(sha256_of(&path), entry.sha256, "{}", entry.path);
        if entry.path.ends_with(".gguf") {
            let magic = fs::read(&path).expect("read gguf");
            assert_eq!(&magic[..4], b"GGUF", "{}", entry.path);
        }
    }
}
