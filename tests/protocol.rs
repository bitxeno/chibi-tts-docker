//! End-to-end Wyoming conversation against the real TCP server.

use std::io::BufReader;
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use chibi_tts_docker::config::Settings;
use chibi_tts_docker::engine::{AudioResult, SynthError, Synthesizer};
use chibi_tts_docker::healthcheck;
use chibi_tts_docker::server::Server;
use chibi_tts_docker::wyoming::{self, Event};

fn settings(overrides: &[(&str, &str)]) -> Settings {
    // The configuration rejects port 0, so reserve a free port and hand it over.
    let port = std::net::TcpListener::bind(("127.0.0.1", 0))
        .expect("bind a free port")
        .local_addr()
        .expect("read the bound port")
        .port()
        .to_string();
    let mut pairs: Vec<(String, String)> = vec![
        ("WYOMING_HOST".to_string(), "127.0.0.1".to_string()),
        ("WYOMING_PORT".to_string(), port),
    ];
    for (name, value) in overrides {
        pairs.push((name.to_string(), value.to_string()));
    }
    Settings::from_pairs(pairs).expect("test settings are valid")
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Failure {
    None,
    InvalidText,
    Other,
}

struct FakeSynth {
    pcm: Vec<u8>,
    delay: Duration,
    /// Per-call delays consumed before `delay` applies to every other call.
    delays: Mutex<Vec<Duration>>,
    failure: Failure,
    started: Option<Arc<AtomicBool>>,
    release: Option<Arc<Mutex<mpsc::Receiver<()>>>>,
    calls: Mutex<Vec<(String, String)>>,
}

impl FakeSynth {
    fn with(pcm: Vec<u8>) -> Self {
        Self {
            pcm,
            delay: Duration::ZERO,
            delays: Mutex::new(Vec::new()),
            failure: Failure::None,
            started: None,
            release: None,
            calls: Mutex::new(Vec::new()),
        }
    }

    fn new(pcm: Vec<u8>) -> Arc<Self> {
        Arc::new(Self::with(pcm))
    }

    fn calls(&self) -> Vec<(String, String)> {
        self.calls.lock().expect("calls lock").clone()
    }
}

impl Synthesizer for FakeSynth {
    fn synthesize(&self, voice: &str, text: &str) -> Result<AudioResult, SynthError> {
        self.calls
            .lock()
            .expect("calls lock")
            .push((voice.to_string(), text.to_string()));
        if let Some(started) = &self.started {
            started.store(true, Ordering::SeqCst);
        }
        if let Some(release) = &self.release {
            let guard = release.lock().expect("release lock");
            let _ = guard.recv_timeout(Duration::from_secs(5));
        }
        let delay = {
            let mut queue = self.delays.lock().expect("delays lock");
            if queue.is_empty() {
                self.delay
            } else {
                queue.remove(0)
            }
        };
        if !delay.is_zero() {
            thread::sleep(delay);
        }
        match self.failure {
            Failure::None => Ok(AudioResult {
                pcm: self.pcm.clone(),
                sample_rate: 24_000,
                duration_seconds: self.pcm.len() as f64 / 48_000.0,
            }),
            Failure::InvalidText => Err(SynthError::InvalidText),
            Failure::Other => Err(SynthError::Failure("secret stack detail".to_string())),
        }
    }
}

struct Harness {
    port: u16,
    shutdown: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
    server: Arc<Server>,
}

impl Harness {
    fn start(overrides: &[(&str, &str)], synth: Arc<dyn Synthesizer>) -> Self {
        let server = Arc::new(Server::bind(&settings(overrides), synth).expect("bind"));
        let port = server.bound_port();
        let shutdown = Arc::new(AtomicBool::new(false));
        let flag = Arc::clone(&shutdown);
        let runner = Arc::clone(&server);
        let handle = thread::spawn(move || {
            let _ = runner.run(&flag);
        });
        Self {
            port,
            shutdown,
            handle: Some(handle),
            server,
        }
    }

    fn client(&self) -> Client {
        Client::connect(self.port)
    }
}

impl Drop for Harness {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::SeqCst);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
        self.server.shutdown();
    }
}

struct Client {
    writer: TcpStream,
    reader: BufReader<TcpStream>,
}

impl Client {
    fn connect(port: u16) -> Self {
        let writer = TcpStream::connect(("127.0.0.1", port)).expect("connect");
        writer
            .set_read_timeout(Some(Duration::from_secs(15)))
            .expect("read timeout");
        let reader = BufReader::new(writer.try_clone().expect("clone socket"));
        Self { writer, reader }
    }

    fn send(&mut self, event: &Event) {
        wyoming::write_event(&mut self.writer, event).expect("send event");
    }

    fn recv(&mut self) -> Event {
        wyoming::read_event(&mut self.reader).expect("an event before the connection closed")
    }

    fn synthesize(&mut self, text: &str, voice: Option<(&str, Option<&str>)>) {
        let mut data = serde_json::json!({"text": text});
        if let Some((name, language)) = voice {
            let mut voice = serde_json::json!({"name": name});
            if let Some(language) = language {
                voice["language"] = serde_json::json!(language);
            }
            data["voice"] = voice;
        }
        self.send(&Event::with_data(wyoming::SYNTHESIZE, data));
    }

    /// Reads one full audio response: start, chunks, stop.
    fn read_audio(&mut self) -> (Event, Vec<Event>, Vec<u8>) {
        let first = self.recv();
        assert_eq!(first.kind, wyoming::AUDIO_START, "{first:?}");
        let mut chunks = Vec::new();
        loop {
            let event = self.recv();
            if event.kind == wyoming::AUDIO_STOP {
                break;
            }
            assert_eq!(event.kind, wyoming::AUDIO_CHUNK, "{event:?}");
            chunks.push(event);
        }
        let pcm = chunks
            .iter()
            .flat_map(|event| event.payload.clone().unwrap_or_default())
            .collect();
        (first, chunks, pcm)
    }
}

fn sample_pcm() -> Vec<u8> {
    (0..10_240u32).map(|value| (value % 251) as u8).collect()
}

/// Text plus an optional requested voice, for the validation table below.
type ValidationCase<'a> = (&'a str, Option<(&'a str, Option<&'a str>)>, &'a str);

#[test]
fn describe_advertises_bilingual_tts() {
    let harness = Harness::start(&[], FakeSynth::new(sample_pcm()));
    let mut client = harness.client();
    client.send(&wyoming::describe_event());
    let info = client.recv();

    assert_eq!(info.kind, wyoming::INFO);
    let program = &info.data["tts"][0];
    assert_eq!(program["name"], "chibi-tts");
    assert_eq!(program["installed"], true);
    assert_eq!(program["supports_synthesize_streaming"], false);
    let names: Vec<&str> = program["voices"]
        .as_array()
        .expect("voices")
        .iter()
        .map(|voice| voice["name"].as_str().expect("name"))
        .collect();
    assert_eq!(names, ["suqing", "linxi", "luchuan"]);
    for voice in program["voices"].as_array().expect("voices") {
        assert_eq!(voice["languages"], serde_json::json!(["zh-CN", "en-US"]));
        assert_eq!(voice["installed"], true);
    }
}

#[test]
fn describe_only_advertises_installed_voices() {
    let harness = Harness::start(&[("MILI_VOICES", "linxi")], FakeSynth::new(sample_pcm()));
    let mut client = harness.client();
    client.send(&wyoming::describe_event());
    let info = client.recv();
    let voices = info.data["tts"][0]["voices"].as_array().expect("voices");
    assert_eq!(voices.len(), 1);
    assert_eq!(voices[0]["name"], "linxi");
}

#[test]
fn synthesize_returns_start_chunks_stop_and_pcm() {
    let pcm = sample_pcm();
    let synth = FakeSynth::new(pcm.clone());
    let harness = Harness::start(&[], synth.clone());
    let mut client = harness.client();
    let text = "主人，你好！";

    client.synthesize(text, Some(("suqing", None)));
    let (start, chunks, received) = client.read_audio();

    assert_eq!(start.data["rate"], 24_000);
    assert_eq!(start.data["width"], 2);
    assert_eq!(start.data["channels"], 1);
    assert_eq!(received, pcm);
    let sizes: Vec<usize> = chunks
        .iter()
        .map(|chunk| chunk.payload.as_ref().map(Vec::len).unwrap_or_default())
        .collect();
    assert_eq!(sizes, [4096, 4096, 2048]);
    for chunk in &chunks {
        assert_eq!(chunk.data["rate"], 24_000);
        assert_eq!(chunk.data["width"], 2);
        assert_eq!(chunk.data["channels"], 1);
    }
    assert_eq!(synth.calls(), [("suqing".to_string(), text.to_string())]);
}

#[test]
fn voice_name_switches_between_installed_voices() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(&[], synth.clone());
    let mut client = harness.client();
    for name in ["suqing", "linxi", "luchuan"] {
        client.synthesize("你好！", Some((name, None)));
        let (_, _, pcm) = client.read_audio();
        assert!(!pcm.is_empty());
    }
    let voices: Vec<String> = synth.calls().into_iter().map(|(voice, _)| voice).collect();
    assert_eq!(voices, ["suqing", "linxi", "luchuan"]);
}

#[test]
fn language_field_routes_to_the_default_voice() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(&[], synth.clone());
    let mut client = harness.client();
    client.synthesize("Hello!", Some(("", Some("en-US"))));
    client.read_audio();
    assert_eq!(
        synth.calls(),
        [("suqing".to_string(), "Hello!".to_string())]
    );
}

#[test]
fn no_voice_uses_the_configured_default() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(&[("DEFAULT_VOICE", "linxi")], synth.clone());
    let mut client = harness.client();
    client.synthesize("你好", None);
    client.read_audio();
    assert_eq!(synth.calls(), [("linxi".to_string(), "你好".to_string())]);
}

#[test]
fn invalid_voice_returns_a_protocol_error_without_calling_the_engine() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(&[], synth.clone());
    let mut client = harness.client();
    client.synthesize("Hello!", Some(("does-not-exist", None)));
    let error = client.recv();
    assert_eq!(error.kind, wyoming::ERROR);
    assert_eq!(error.data["code"], "invalid_voice");
    assert!(error.data["text"].as_str().unwrap().contains("suqing"));
    assert!(synth.calls().is_empty());
}

#[test]
fn input_validation_and_error_codes() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(
        &[("TTS_MAX_TEXT_CHARS", "8"), ("MILI_VOICES", "suqing")],
        synth.clone(),
    );
    let mut client = harness.client();

    let cases: &[ValidationCase<'_>] = &[
        ("   ", None, "invalid_text"),
        ("a\u{0}b", None, "invalid_text"),
        ("123456789", None, "text_too_long"),
    ];
    for (text, voice, code) in cases {
        client.synthesize(text, *voice);
        let error = client.recv();
        assert_eq!(error.kind, wyoming::ERROR, "{text:?}");
        assert_eq!(error.data["code"], *code, "{text:?}");
    }

    // Unknown language, an uninstalled voice, and a speaker are all rejected.
    client.send(&Event::with_data(
        wyoming::SYNTHESIZE,
        serde_json::json!({"text": "你好", "voice": {"language": "ja-JP"}}),
    ));
    assert_eq!(client.recv().data["code"], "invalid_voice");

    client.synthesize("你好", Some(("linxi", None)));
    assert_eq!(client.recv().data["code"], "invalid_voice");

    client.send(&Event::with_data(
        wyoming::SYNTHESIZE,
        serde_json::json!({"text": "你好", "voice": {"speaker": "someone"}}),
    ));
    assert_eq!(client.recv().data["code"], "unsupported_speaker");

    assert!(synth.calls().is_empty());
}

#[test]
fn ssml_is_rejected() {
    let synth = FakeSynth::new(sample_pcm());
    let harness = Harness::start(&[], synth.clone());
    let mut client = harness.client();
    client.send(&Event::with_data(
        wyoming::SYNTHESIZE,
        serde_json::json!({"text": "<speak>Hello</speak>", "text_format": "ssml"}),
    ));
    let error = client.recv();
    assert_eq!(error.kind, wyoming::ERROR);
    assert_eq!(error.data["code"], "unsupported_text_format");
    assert!(synth.calls().is_empty());
}

#[test]
fn engine_errors_do_not_leak_internals() {
    for (failure, code) in [
        (Failure::InvalidText, "invalid_text"),
        (Failure::Other, "internal_error"),
    ] {
        let synth = FakeSynth {
            failure,
            ..FakeSynth::with(sample_pcm())
        };
        let harness = Harness::start(&[], Arc::new(synth));
        let mut client = harness.client();
        client.synthesize("!!??", None);
        let error = client.recv();
        assert_eq!(error.data["code"], code);
        assert!(!error.data["text"].as_str().unwrap().contains("secret"));
    }
}

#[test]
fn unsupported_events_are_ignored_and_the_connection_stays_usable() {
    let harness = Harness::start(&[], FakeSynth::new(sample_pcm()));
    let mut client = harness.client();
    client.send(&Event::with_data(
        "future-event",
        serde_json::json!({"x": 1}),
    ));
    client.send(&wyoming::describe_event());
    assert_eq!(client.recv().kind, wyoming::INFO);

    client.send(&Event::new(wyoming::SYNTHESIZE));
    let error = client.recv();
    assert_eq!(error.data["code"], "invalid_request");

    client.send(&wyoming::describe_event());
    assert_eq!(client.recv().kind, wyoming::INFO);
}

#[test]
fn busy_request_is_rejected_without_unbounded_queueing() {
    let started = Arc::new(AtomicBool::new(false));
    let (release, wait) = mpsc::channel();
    let synth = Arc::new(FakeSynth {
        started: Some(Arc::clone(&started)),
        release: Some(Arc::new(Mutex::new(wait))),
        ..FakeSynth::with(sample_pcm())
    });
    let harness = Harness::start(
        &[("MAX_CONCURRENCY", "1"), ("MAX_QUEUE", "0")],
        synth.clone(),
    );

    let port = harness.port;
    let first = thread::spawn(move || {
        let mut client = Client::connect(port);
        client.synthesize("first", None);
        client.read_audio().2
    });

    let deadline = std::time::Instant::now() + Duration::from_secs(5);
    while !started.load(Ordering::SeqCst) {
        assert!(
            std::time::Instant::now() < deadline,
            "the first request never started"
        );
        thread::sleep(Duration::from_millis(10));
    }

    let mut second = harness.client();
    second.synthesize("second", None);
    let error = second.recv();
    assert_eq!(error.kind, wyoming::ERROR);
    assert_eq!(error.data["code"], "busy");

    release.send(()).expect("release the first request");
    let pcm = first.join().expect("first request finished");
    assert_eq!(pcm.len(), sample_pcm().len());
    assert_eq!(synth.calls().len(), 1);
}

#[test]
fn timed_out_request_is_bounded_and_the_service_recovers() {
    let synth = Arc::new(FakeSynth {
        delays: Mutex::new(vec![Duration::from_millis(300)]),
        ..FakeSynth::with(sample_pcm())
    });
    let harness = Harness::start(
        &[
            ("MAX_CONCURRENCY", "1"),
            ("MAX_QUEUE", "0"),
            ("SYNTHESIS_TIMEOUT_SECONDS", "0.1"),
        ],
        synth,
    );
    let mut client = harness.client();
    client.synthesize("first", None);
    let error = client.recv();
    assert_eq!(error.data["code"], "timeout");

    // The native call cannot be interrupted; wait for its slot to be released.
    thread::sleep(Duration::from_millis(450));
    client.synthesize("second", None);
    let (_, _, pcm) = client.read_audio();
    assert_eq!(pcm.len(), sample_pcm().len());
}

#[test]
fn healthcheck_handshake_succeeds_and_fails() {
    let harness = Harness::start(&[], FakeSynth::new(sample_pcm()));
    healthcheck::check("127.0.0.1", harness.port, Duration::from_secs(2)).expect("healthy");

    let port = harness.port;
    drop(harness);
    assert!(healthcheck::check("127.0.0.1", port, Duration::from_millis(300)).is_err());
}
