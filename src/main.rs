//! Command-line entry point: run the service, or probe it for Docker.

use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use chibi_tts_docker::config::Settings;
use chibi_tts_docker::engine::{MiliSynthesizer, Synthesizer};
use chibi_tts_docker::server::Server;
use chibi_tts_docker::{healthcheck, logging, mdns, VERSION};

static STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn on_signal(_signal: libc::c_int) {
    STOP.store(true, Ordering::SeqCst);
}

fn install_signal_handlers() {
    // SIGINT/SIGTERM only set STOP; the accept loop polls it.
    unsafe {
        libc::signal(libc::SIGINT, on_signal as *const () as libc::sighandler_t);
        libc::signal(libc::SIGTERM, on_signal as *const () as libc::sighandler_t);
    }
}

fn usage() -> String {
    format!(
        "chibi-tts {VERSION}\n\n\
         Usage: chibi-tts [--healthcheck | --help]\n\n\
         With no arguments, serves the Wyoming protocol on $WYOMING_HOST:$WYOMING_PORT.\n\
         --healthcheck  send a describe request and exit 0 when a voice is installed\n\
         --help         print this message"
    )
}

fn main() -> ExitCode {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    if arguments
        .iter()
        .any(|argument| argument == "--help" || argument == "-h")
    {
        println!("{}", usage());
        return ExitCode::SUCCESS;
    }
    if arguments.iter().any(|argument| argument == "--healthcheck") {
        return match healthcheck::run() {
            Ok(()) => {
                println!("healthy");
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!("unhealthy: {error}");
                ExitCode::FAILURE
            }
        };
    }
    run()
}

fn run() -> ExitCode {
    let settings = match Settings::from_env() {
        Ok(settings) => settings,
        Err(error) => {
            eprintln!("configuration error: {error}");
            return ExitCode::from(2);
        }
    };
    logging::init(settings.log_level);
    log::info!(
        "Starting chibi-tts-docker {VERSION} (voices={}, default={}, concurrency={}, queue={})",
        settings.voices.join(","),
        settings.default_voice,
        settings.max_concurrency,
        settings.max_queue
    );

    let synthesizer: Arc<dyn Synthesizer> = match MiliSynthesizer::load(
        &settings.model_dir,
        &settings.voices,
        settings.speed,
        settings.seed,
    ) {
        Ok(synthesizer) => Arc::new(synthesizer),
        Err(error) => {
            log::error!("Model startup failed: {error}");
            return ExitCode::FAILURE;
        }
    };

    for voice in &settings.voices {
        match synthesizer.synthesize(voice, "你好。") {
            Ok(result) => log::info!(
                "Warm-up {voice} completed: {:.2} seconds of audio",
                result.duration_seconds
            ),
            Err(error) => {
                log::error!("Warm-up {voice} failed: {error:?}");
                return ExitCode::FAILURE;
            }
        }
    }

    let server = match Server::bind(&settings, Arc::clone(&synthesizer)) {
        Ok(server) => server,
        Err(error) => {
            log::error!(
                "Cannot listen on {}:{}: {error}",
                settings.host,
                settings.port
            );
            return ExitCode::FAILURE;
        }
    };

    let _mdns = if settings.zeroconf {
        match mdns::register(&settings) {
            Ok(registration) => Some(registration),
            Err(error) => {
                server.shutdown();
                log::error!("mDNS registration failed: {error}");
                return ExitCode::FAILURE;
            }
        }
    } else {
        None
    };

    log::info!(
        "Listening on {}:{} with voices: {}",
        settings.host,
        server.bound_port(),
        settings.voices.join(", ")
    );

    install_signal_handlers();
    let result = server.run(&STOP);

    log::info!("Stopping Wyoming server");
    server.shutdown();
    match result {
        Ok(()) => {
            log::info!("Shutdown complete");
            ExitCode::SUCCESS
        }
        Err(error) => {
            log::error!("Wyoming server failed: {error}");
            ExitCode::FAILURE
        }
    }
}
