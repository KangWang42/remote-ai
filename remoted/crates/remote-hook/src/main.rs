//! Native zero-script hook binary (`remote-hook <tool> <addr>`) delivering CLI hook
//! payloads over loopback TCP in milliseconds without spawning PowerShell or bash.

use std::io::{self, Read, Write};
use std::net::TcpStream;
use std::time::Duration;

fn forward_hook(tool: &str, addr: &str, stdin_payload: &[u8]) -> io::Result<()> {
    let mut stream = TcpStream::connect(addr)?;
    stream.set_write_timeout(Some(Duration::from_millis(1500)))?;
    stream.set_read_timeout(Some(Duration::from_millis(1500)))?;
    let header = format!(
        "POST /hook/{} HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        tool,
        addr,
        stdin_payload.len()
    );
    stream.write_all(header.as_bytes())?;
    stream.write_all(stdin_payload)?;
    stream.flush()?;
    let mut sink = [0u8; 512];
    let _ = stream.read(&mut sink);
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        eprintln!("usage: remote-hook <tool> <host:port>");
        std::process::exit(2);
    }
    let mut buf = Vec::new();
    let _ = io::stdin().take(256 * 1024).read_to_end(&mut buf);
    if buf.is_empty() {
        buf.extend_from_slice(b"{}");
    }
    if let Err(err) = forward_hook(&args[1], &args[2], &buf) {
        eprintln!("remote-hook forward failed: {err}");
        std::process::exit(1);
    }
}
