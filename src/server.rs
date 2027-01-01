//! Wyoming TCP server: accept loop and per-connection event handling.

use std::io::{self, BufReader};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use crate::config::Settings;
use crate::engine::Synthesizer;
use crate::service::SynthesisService;
use crate::voices::resolve_voice;
use crate::wyoming::{self, Event};

/// How long the accept loop sleeps while no client is connecting.
const ACCEPT_POLL: Duration = Duration::from_millis(50);

/// Lifecycle wrapper around the listener, the service, and the `info` reply.
pub struct Server {
    settings: Settings,
    service: Arc<SynthesisService>,
    listener: TcpListener,
    info: Event,
}

impl Server {
    /// Binds the listener and starts the synthesis workers.
    pub fn bind(settings: &Settings, synth: Arc<dyn Synthesizer>) -> io::Result<Self> {
        let listener = TcpListener::bind((settings.host.as_str(), settings.port))?;
        listener.set_nonblocking(true)?;
        Ok(Self {
            settings: settings.clone(),
            service: Arc::new(SynthesisService::new(settings, synth)),
            listener,
            info: wyoming::info_event(settings),
        })
    }

    /// The real listening port (useful when the configured port is 0).
    pub fn bound_port(&self) -> u16 {
        self.listener
            .local_addr()
            .map(|address| address.port())
            .unwrap_or(self.settings.port)
    }

    pub fn service(&self) -> &Arc<SynthesisService> {
        &self.service
    }

    /// Accepts connections until `shutdown` is set.
    pub fn run(&self, shutdown: &AtomicBool) -> io::Result<()> {
        while !shutdown.load(Ordering::SeqCst) {
            match self.listener.accept() {
                Ok((stream, peer)) => {
                    let service = Arc::clone(&self.service);
                    let settings = self.settings.clone();
                    let info = self.info.clone();
                    thread::Builder::new()
                        .name(format!("wyoming-{peer}"))
                        .spawn(move || {
                            if let Err(error) =
                                handle_connection(stream, &service, &settings, &info)
                            {
                                log::debug!("Connection from {peer} ended: {error}");
                            }
                        })?;
                }
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                    thread::sleep(ACCEPT_POLL);
                }
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }

    /// Stops the synthesis workers.
    pub fn shutdown(&self) {
        self.service.shutdown();
    }
}

fn handle_connection(
    stream: TcpStream,
    service: &SynthesisService,
    settings: &Settings,
    info: &Event,
) -> io::Result<()> {
    // The listener is non-blocking so the accept loop can poll for shutdown;
    // BSD/macOS accept() inherits that flag, Linux does not. Set it back
    // explicitly or the first read without buffered bytes looks like EOF.
    stream.set_nonblocking(false)?;
    stream.set_nodelay(true).ok();
    let mut writer = stream;
    let mut reader = BufReader::new(writer.try_clone()?);

    while let Some(event) = wyoming::read_event(&mut reader) {
        match event.kind.as_str() {
            wyoming::DESCRIBE => wyoming::write_event(&mut writer, info)?,
            wyoming::SYNTHESIZE => handle_synthesize(&mut writer, service, settings, &event)?,
            // Forward compatibility: clients may pipeline newer event types.
            other => log::debug!("Ignoring unsupported Wyoming event type {other:?}"),
        }
    }
    Ok(())
}

fn handle_synthesize(
    writer: &mut TcpStream,
    service: &SynthesisService,
    settings: &Settings,
    event: &Event,
) -> io::Result<()> {
    let request = match wyoming::parse_synthesize(event) {
        Ok(request) => request,
        Err(detail) => {
            log::debug!("Malformed synthesize request: {detail}");
            return wyoming::write_event(
                writer,
                &wyoming::error_event("invalid_request", "Malformed synthesize request."),
            );
        }
    };

    if let Some(format) = request.text_format.as_deref() {
        if format != "text" {
            return wyoming::write_event(
                writer,
                &wyoming::error_event(
                    "unsupported_text_format",
                    "Only plain text synthesis is supported; SSML is not supported.",
                ),
            );
        }
    }

    let voice = match resolve_voice(
        request.voice.as_ref(),
        &settings.voices,
        &settings.default_voice,
    ) {
        Ok(voice) => voice,
        Err(error) => {
            log::info!(
                "Rejected synthesis request: code={} chars={}",
                error.code,
                request.text.chars().count()
            );
            return wyoming::write_event(writer, &wyoming::error_event(error.code, &error.message));
        }
    };

    match service.synthesize(&voice, &request.text) {
        Ok(result) => {
            wyoming::write_event(writer, &wyoming::audio_start_event(result.sample_rate))?;
            for chunk in result.pcm.chunks(wyoming::AUDIO_CHUNK_BYTES) {
                wyoming::write_event(
                    writer,
                    &wyoming::audio_chunk_event(result.sample_rate, chunk),
                )?;
            }
            wyoming::write_event(writer, &wyoming::audio_stop_event())
        }
        Err(error) => {
            if !matches!(error.code, "invalid_text" | "invalid_request" | "timeout") {
                log::info!(
                    "Rejected synthesis request: code={} chars={}",
                    error.code,
                    request.text.chars().count()
                );
            }
            wyoming::write_event(writer, &wyoming::error_event(error.code, &error.message))
        }
    }
}
