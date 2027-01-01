//! Request validation, admission control, and bounded worker execution.

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use crate::config::Settings;
use crate::engine::{AudioResult, SynthError, Synthesizer};

/// An error that is safe to return to a Wyoming client.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SynthesisError {
    pub code: &'static str,
    pub message: String,
}

impl SynthesisError {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

struct Job {
    voice: String,
    text: String,
    reply: Sender<Result<AudioResult, SynthError>>,
}

/// Validates, admits, and executes synthesis requests on bounded workers.
pub struct SynthesisService {
    synth: Arc<dyn Synthesizer>,
    max_text_chars: usize,
    timeout: Duration,
    capacity: usize,
    pending: Arc<AtomicUsize>,
    sender: Mutex<Option<Sender<Job>>>,
    workers: Mutex<Vec<JoinHandle<()>>>,
    closing: AtomicBool,
}

impl SynthesisService {
    pub fn new(settings: &Settings, synth: Arc<dyn Synthesizer>) -> Self {
        let (sender, receiver) = mpsc::channel::<Job>();
        let receiver = Arc::new(Mutex::new(receiver));
        let pending = Arc::new(AtomicUsize::new(0));

        let mut workers = Vec::with_capacity(settings.max_concurrency);
        for index in 0..settings.max_concurrency {
            let receiver = Arc::clone(&receiver);
            let pending = Arc::clone(&pending);
            let synth = Arc::clone(&synth);
            let handle = std::thread::Builder::new()
                .name(format!("mili-tts-{index}"))
                .spawn(move || worker_loop(&receiver, &pending, synth.as_ref()))
                .expect("failed to spawn a synthesis worker");
            workers.push(handle);
        }

        Self {
            synth,
            max_text_chars: settings.max_text_chars,
            timeout: settings.synthesis_timeout,
            capacity: settings.max_concurrency + settings.max_queue,
            pending,
            sender: Mutex::new(Some(sender)),
            workers: Mutex::new(workers),
            closing: AtomicBool::new(false),
        }
    }

    /// The engine behind this service (used by tests and diagnostics).
    pub fn synthesizer(&self) -> &Arc<dyn Synthesizer> {
        &self.synth
    }

    /// Validates the request, waits for a worker, and bounds the wait.
    pub fn synthesize(&self, voice: &str, text: &str) -> Result<AudioResult, SynthesisError> {
        if self.closing.load(Ordering::SeqCst) {
            return Err(SynthesisError::new(
                "service_unavailable",
                "The speech service is shutting down.",
            ));
        }
        if text.trim().is_empty() {
            return Err(SynthesisError::new(
                "invalid_text",
                "The text must not be empty.",
            ));
        }
        let chars = text.chars().count();
        if chars > self.max_text_chars {
            return Err(SynthesisError::new(
                "text_too_long",
                format!(
                    "The text exceeds the {}-character limit.",
                    self.max_text_chars
                ),
            ));
        }
        if text.contains('\0') {
            return Err(SynthesisError::new(
                "invalid_text",
                "The text must not contain NUL characters.",
            ));
        }
        if !self.try_acquire() {
            return Err(SynthesisError::new(
                "busy",
                "The speech service is busy; retry the request later.",
            ));
        }

        let (reply, responses) = mpsc::channel();
        let job = Job {
            voice: voice.to_string(),
            text: text.to_string(),
            reply,
        };
        let submitted = match self.sender.lock() {
            Ok(guard) => match guard.as_ref() {
                Some(sender) => sender.send(job).is_ok(),
                None => false,
            },
            Err(_) => false,
        };
        if !submitted {
            self.pending.fetch_sub(1, Ordering::SeqCst);
            return Err(SynthesisError::new(
                "service_unavailable",
                "The speech service is shutting down.",
            ));
        }

        let started = Instant::now();
        match responses.recv_timeout(self.timeout) {
            Ok(Ok(result)) => {
                log::info!(
                    "Synthesized voice={voice} chars={chars} audio={:.2}s in {:.0} ms",
                    result.duration_seconds,
                    started.elapsed().as_secs_f64() * 1000.0
                );
                Ok(result)
            }
            Ok(Err(SynthError::InvalidText)) => {
                log::info!("Text rejected by {voice} front end (chars={chars})");
                Err(SynthesisError::new(
                    "invalid_text",
                    "The text contains nothing pronounceable by the selected voice.",
                ))
            }
            Ok(Err(SynthError::Failure(detail))) => {
                log::error!("Speech engine failed (voice={voice}, chars={chars}): {detail}");
                Err(SynthesisError::new(
                    "internal_error",
                    "Speech synthesis failed inside the service.",
                ))
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                log::warn!(
                    "Synthesis timed out after {:.1}s (voice={voice}, chars={chars})",
                    self.timeout.as_secs_f64()
                );
                Err(SynthesisError::new(
                    "timeout",
                    "Speech synthesis exceeded the time limit.",
                ))
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => Err(SynthesisError::new(
                "internal_error",
                "Speech synthesis failed inside the service.",
            )),
        }
    }

    /// Stops accepting requests and joins the workers.
    pub fn shutdown(&self) {
        self.closing.store(true, Ordering::SeqCst);
        if let Ok(mut guard) = self.sender.lock() {
            drop(guard.take());
        }
        if let Ok(mut workers) = self.workers.lock() {
            for worker in workers.drain(..) {
                let _ = worker.join();
            }
        }
    }

    fn try_acquire(&self) -> bool {
        let mut current = self.pending.load(Ordering::SeqCst);
        loop {
            if current >= self.capacity {
                return false;
            }
            match self.pending.compare_exchange(
                current,
                current + 1,
                Ordering::SeqCst,
                Ordering::SeqCst,
            ) {
                Ok(_) => return true,
                Err(actual) => current = actual,
            }
        }
    }
}

fn worker_loop(receiver: &Mutex<Receiver<Job>>, pending: &AtomicUsize, synth: &dyn Synthesizer) {
    loop {
        let job = {
            let guard = match receiver.lock() {
                Ok(guard) => guard,
                Err(_) => return,
            };
            match guard.recv() {
                Ok(job) => job,
                Err(_) => return,
            }
        };
        let result = synth.synthesize(&job.voice, &job.text);
        pending.fetch_sub(1, Ordering::SeqCst);
        // A timed-out caller may already have dropped its receiver.
        let _ = job.reply.send(result);
    }
}
