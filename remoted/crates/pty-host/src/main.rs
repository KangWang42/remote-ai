use pty_host::PROTOCOL_VERSION;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--version" || a == "-V") {
        println!("pty-host {} ({})", env!("CARGO_PKG_VERSION"), PROTOCOL_VERSION);
        return;
    }
    eprintln!(
        "pty-host {} ready (protocol: {})",
        env!("CARGO_PKG_VERSION"),
        PROTOCOL_VERSION
    );
}
