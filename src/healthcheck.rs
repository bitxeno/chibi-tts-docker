//! Container health probe using the real Wyoming describe handshake.

use std::io::BufReader;
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::time::Duration;

use crate::config::Settings;
use crate::wyoming;

/// Sends `describe` and requires at least one installed voice.
pub fn run() -> Result<(), String> {
    let settings = Settings::from_env().map_err(|error| error.to_string())?;
    let host = match settings.host.as_str() {
        "0.0.0.0" | "*" => "127.0.0.1".to_string(),
        "::" | "[::]" => "::1".to_string(),
        other => other.to_string(),
    };
    check(&host, settings.port, Duration::from_secs(3))
}

/// Probes `host:port` with the Wyoming `describe` handshake.
pub fn check(host: &str, port: u16, timeout: Duration) -> Result<(), String> {
    let addresses: Vec<SocketAddr> = (host, port)
        .to_socket_addrs()
        .map_err(|error| format!("cannot resolve {host}:{port}: {error}"))?
        .collect();
    let mut stream = None;
    for address in addresses {
        if let Ok(candidate) = TcpStream::connect_timeout(&address, timeout) {
            stream = Some(candidate);
            break;
        }
    }
    let stream =
        stream.ok_or_else(|| format!("cannot connect to {host}:{port} within {timeout:?}"))?;
    stream
        .set_read_timeout(Some(timeout))
        .map_err(|error| error.to_string())?;
    stream
        .set_write_timeout(Some(timeout))
        .map_err(|error| error.to_string())?;

    let mut reader = BufReader::new(stream.try_clone().map_err(|error| error.to_string())?);
    let mut writer = stream;
    wyoming::write_event(&mut writer, &wyoming::describe_event())
        .map_err(|error| format!("cannot send describe: {error}"))?;

    let event = wyoming::read_event(&mut reader)
        .ok_or_else(|| "server closed the connection before replying".to_string())?;
    if event.kind == wyoming::ERROR {
        let text = event
            .data
            .get("text")
            .and_then(serde_json::Value::as_str)
            .unwrap_or("unknown error");
        return Err(format!("server returned an error: {text}"));
    }
    if event.kind != wyoming::INFO {
        return Err(format!("unexpected reply event type: {}", event.kind));
    }
    if !wyoming::info_has_installed_voice(&event) {
        return Err("server advertised no installed TTS voices".to_string());
    }
    Ok(())
}
