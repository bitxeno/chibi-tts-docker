//! Optional `_wyoming._tcp.local.` advertisement for Home Assistant discovery.

use std::collections::HashMap;
use std::net::UdpSocket;

use mdns_sd::{ServiceDaemon, ServiceInfo};

use crate::config::Settings;

const SERVICE_TYPE: &str = "_wyoming._tcp.local.";

/// Keeps the registration alive; dropping it withdraws the service.
pub struct MdnsRegistration {
    daemon: ServiceDaemon,
}

impl Drop for MdnsRegistration {
    fn drop(&mut self) {
        let _ = self.daemon.shutdown();
    }
}

/// Registers the Wyoming service on the local network.
pub fn register(settings: &Settings) -> Result<MdnsRegistration, String> {
    let host = match &settings.zeroconf_host {
        Some(host) => host.clone(),
        None => detect_local_ipv4().ok_or_else(|| {
            "could not detect a local IPv4 address; set WYOMING_ZEROCONF_HOST".to_string()
        })?,
    };
    let host_name = format!("{}.local.", settings.zeroconf_name);

    let info = ServiceInfo::new(
        SERVICE_TYPE,
        &settings.zeroconf_name,
        &host_name,
        host.as_str(),
        settings.port,
        None::<HashMap<String, String>>,
    )
    .map_err(|error| format!("invalid mDNS service description: {error}"))?;

    let daemon = ServiceDaemon::new().map_err(|error| format!("cannot start mDNS: {error}"))?;
    daemon
        .register(info)
        .map_err(|error| format!("cannot register mDNS service: {error}"))?;

    log::info!(
        "mDNS discovery registered {}.{SERVICE_TYPE} at {host}:{}",
        settings.zeroconf_name,
        settings.port
    );
    Ok(MdnsRegistration { daemon })
}

/// The outbound interface the kernel would use toward the mDNS group.
fn detect_local_ipv4() -> Option<String> {
    let socket = UdpSocket::bind("0.0.0.0:0").ok()?;
    // A UDP connect sends no packets; it only selects a route.
    socket.connect("224.0.0.251:1").ok()?;
    socket
        .local_addr()
        .ok()
        .map(|address| address.ip().to_string())
}
