use e2ee_v2::PROTOCOL_VERSION as E2EE_VERSION;
use pty_host::PROTOCOL_VERSION as PTY_PROTOCOL;
use remoted_core::SIDEBAR_DOMAINS;

fn main() {
    println!(
        "remoted {} (e2ee=v{}, pty={}, sidebar_domains={})",
        env!("CARGO_PKG_VERSION"),
        E2EE_VERSION,
        PTY_PROTOCOL,
        SIDEBAR_DOMAINS.len()
    );
}
