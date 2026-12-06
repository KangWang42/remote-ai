//! Standalone `pty-bridge-v1` framed stream codec, 4 MiB UTF-8-safe circular replay
//! buffer, atomic `CMD_FENCED_WRITE` sequence gate, and zero-downtime handover state.

use std::collections::VecDeque;

pub const PROTOCOL_VERSION: &str = "pty-bridge-v1";
pub const HEADER_BYTES: usize = 8;
pub const MAX_FRAME_BYTES: usize = 1024 * 1024;
pub const DEFAULT_REPLAY_BYTES: usize = 4 * 1024 * 1024;

pub const CMD_AUTH: u16 = 1;
pub const CMD_CREATE: u16 = 2;
pub const CMD_WRITE: u16 = 3;
pub const CMD_FENCED_WRITE: u16 = 4;
pub const CMD_RESIZE: u16 = 5;
pub const CMD_REPLAY: u16 = 6;
pub const CMD_HANDOVER: u16 = 7;
pub const CMD_KILL: u16 = 8;

pub const EVT_ACK: u16 = 101;
pub const EVT_DATA: u16 = 102;
pub const EVT_EXIT: u16 = 103;
pub const EVT_ERROR: u16 = 104;

pub fn encode_frame(opcode: u16, flags: u16, payload: &[u8]) -> Result<Vec<u8>, &'static str> {
    if payload.len() > MAX_FRAME_BYTES {
        return Err("frame payload exceeds 1 MiB limit");
    }
    let mut out = Vec::with_capacity(HEADER_BYTES + payload.len());
    out.extend_from_slice(&(payload.len() as u32).to_be_bytes());
    out.extend_from_slice(&opcode.to_be_bytes());
    out.extend_from_slice(&flags.to_be_bytes());
    out.extend_from_slice(payload);
    Ok(out)
}

pub fn decode_header(buf: &[u8]) -> Result<(usize, u16, u16), &'static str> {
    if buf.len() < HEADER_BYTES {
        return Err("short pty-bridge header");
    }
    let len = u32::from_be_bytes([buf[0], buf[1], buf[2], buf[3]]) as usize;
    if len > MAX_FRAME_BYTES {
        return Err("frame exceeds maximum length");
    }
    let opcode = u16::from_be_bytes([buf[4], buf[5]]);
    let flags = u16::from_be_bytes([buf[6], buf[7]]);
    Ok((len, opcode, flags))
}

fn utf8_safe_tail(data: &[u8], keep: usize) -> &[u8] {
    if data.len() <= keep {
        return data;
    }
    let tail = &data[data.len() - keep..];
    let mut skip = 0usize;
    while skip < tail.len().min(3) && (tail[skip] & 0xC0) == 0x80 {
        skip += 1;
    }
    &tail[skip..]
}

/// Bounded UTF-8-boundary-safe circular byte buffer for reconnect screen replay.
pub struct ReplayRingBuffer {
    max_bytes: usize,
    chunks: VecDeque<Vec<u8>>,
    size: usize,
    truncated: bool,
}

impl ReplayRingBuffer {
    pub fn new(max_bytes: usize) -> Self {
        Self {
            max_bytes: max_bytes.max(4096),
            chunks: VecDeque::new(),
            size: 0,
            truncated: false,
        }
    }

    pub fn append(&mut self, data: &[u8]) {
        if data.is_empty() {
            return;
        }
        if data.len() >= self.max_bytes {
            self.chunks.clear();
            let trimmed = utf8_safe_tail(data, self.max_bytes).to_vec();
            self.size = trimmed.len();
            self.chunks.push_back(trimmed);
            self.truncated = true;
            return;
        }
        self.chunks.push_back(data.to_vec());
        self.size += data.len();
        while self.size > self.max_bytes {
            if let Some(front) = self.chunks.pop_front() {
                self.size -= front.len();
                self.truncated = true;
            }
        }
    }

    pub fn snapshot(&self) -> (Vec<u8>, bool) {
        let mut flat = Vec::with_capacity(self.size);
        for c in &self.chunks {
            flat.extend_from_slice(c);
        }
        let safe = utf8_safe_tail(&flat, self.max_bytes).to_vec();
        (safe, self.truncated)
    }
}

/// Monotonic fence barrier for `CMD_FENCED_WRITE` preventing concurrent input interleaving.
#[derive(Debug, Default)]
pub struct WriteFence {
    last_seq: u64,
}

impl WriteFence {
    pub fn advance(&mut self, seq: u64) -> Result<u64, &'static str> {
        if seq <= self.last_seq {
            return Err("stale write fence sequence");
        }
        self.last_seq = seq;
        Ok(seq)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replay_buffer_preserves_utf8_boundaries() {
        let mut buf = ReplayRingBuffer::new(4096);
        let chinese = "你好世界".repeat(400); // > 4096 bytes
        buf.append(chinese.as_bytes());
        let (snap, truncated) = buf.snapshot();
        assert!(truncated);
        assert!(snap.len() <= 4096);
        assert!(std::str::from_utf8(&snap).is_ok());
    }

    #[test]
    fn write_fence_rejects_stale_sequences() {
        let mut fence = WriteFence::default();
        assert_eq!(fence.advance(1).unwrap(), 1);
        assert!(fence.advance(1).is_err());
        assert!(fence.advance(0).is_err());
        assert_eq!(fence.advance(2).unwrap(), 2);
    }
}
