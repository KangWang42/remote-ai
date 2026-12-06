//! Wire-compatible E2EE v2 primitives matching `packages/contracts/src/e2ee.ts`
//! and `docs/PROTOCOL.md` (42-byte logical header, deterministic 12-byte IV,
//! length-prefixed transcript builder, monotonic u64 directional counters, and
//! fail-closed anti-downgrade host latch).

use std::collections::HashSet;

pub const PROTOCOL_VERSION: u8 = 2;
pub const LOGICAL_HEADER_BYTES: usize = 42;
pub const GCM_IV_BYTES: usize = 12;
pub const SESSION_ID_BYTES: usize = 32;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Direction {
    ClientToHost = 0,
    HostToClient = 1,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum PayloadKind {
    ControlJson = 0,
    PtyBytes = 1,
    FileChunk = 2,
    CommandOutput = 3,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LogicalHeader {
    pub version: u8,
    pub direction: u8,
    pub payload_kind: u8,
    pub flags: u8,
    pub session_id: [u8; SESSION_ID_BYTES],
    pub counter: u64,
}

impl LogicalHeader {
    pub fn encode(&self) -> [u8; LOGICAL_HEADER_BYTES] {
        let mut out = [0u8; LOGICAL_HEADER_BYTES];
        out[0] = self.version;
        out[1] = self.direction;
        out[2] = self.payload_kind;
        out[3] = self.flags;
        out[4..36].copy_from_slice(&self.session_id);
        out[36..42].copy_from_slice(&self.counter.to_be_bytes()[2..8]);
        out
    }

    pub fn decode(bytes: &[u8]) -> Result<Self, &'static str> {
        if bytes.len() != LOGICAL_HEADER_BYTES {
            return Err("invalid logical header length");
        }
        let mut session_id = [0u8; SESSION_ID_BYTES];
        session_id.copy_from_slice(&bytes[4..36]);
        let mut cbuf = [0u8; 8];
        cbuf[2..8].copy_from_slice(&bytes[36..42]);
        Ok(Self {
            version: bytes[0],
            direction: bytes[1],
            payload_kind: bytes[2],
            flags: bytes[3],
            session_id,
            counter: u64::from_be_bytes(cbuf),
        })
    }
}

/// Deterministic 12-byte AES-GCM IV derived from sessionId prefix, direction, payload kind & counter.
pub fn build_aes_gcm_iv(
    session_id: &[u8; SESSION_ID_BYTES],
    direction: Direction,
    kind: PayloadKind,
    counter: u64,
) -> [u8; GCM_IV_BYTES] {
    let mut iv = [0u8; GCM_IV_BYTES];
    iv[0] = session_id[0] ^ (direction as u8);
    iv[1] = session_id[1] ^ (kind as u8);
    iv[2] = session_id[2];
    iv[3] = session_id[3];
    iv[4..12].copy_from_slice(&counter.to_be_bytes());
    iv
}

/// Unambiguous u32be length-prefixed transcript encoding preventing concatenation ambiguity.
pub fn build_transcript_bytes(parts: &[&[u8]]) -> Vec<u8> {
    let total: usize = parts.iter().map(|p| 4 + p.len()).sum();
    let mut out = Vec::with_capacity(total);
    for p in parts {
        out.extend_from_slice(&(p.len() as u32).to_be_bytes());
        out.extend_from_slice(p);
    }
    out
}

/// Strict monotonic directional counter guard rejecting replays and out-of-order frames.
#[derive(Debug, Default)]
pub struct DirectionalCounter {
    next_send: u64,
    expected_recv: u64,
}

impl DirectionalCounter {
    pub fn next_outbound(&mut self) -> Result<u64, &'static str> {
        let cur = self.next_send;
        self.next_send = cur.checked_add(1).ok_or("counter exhausted")?;
        Ok(cur)
    }

    pub fn verify_inbound(&mut self, seen_counter: u64) -> Result<(), &'static str> {
        if seen_counter != self.expected_recv {
            return Err("replay or out-of-order counter");
        }
        self.expected_recv = seen_counter.checked_add(1).ok_or("counter exhausted")?;
        Ok(())
    }
}

/// Fail-closed anti-downgrade host latch store.
#[derive(Debug, Default)]
pub struct HostLatchStore {
    hydrated: bool,
    latched_hosts: HashSet<String>,
}

impl HostLatchStore {
    pub fn new(hydrated: bool) -> Self {
        Self {
            hydrated,
            latched_hosts: HashSet::new(),
        }
    }

    pub fn mark_hydrated(&mut self) {
        self.hydrated = true;
    }

    pub fn latch(&mut self, host_pub_b64: &str) {
        if !host_pub_b64.is_empty() {
            self.latched_hosts.insert(host_pub_b64.to_string());
        }
    }

    pub fn assert_no_downgrade(
        &self,
        host_pub_b64: &str,
        negotiated_version: Option<u8>,
    ) -> Result<(), &'static str> {
        if !self.hydrated {
            return Err("latch store not hydrated (fail closed)");
        }
        if self.latched_hosts.contains(host_pub_b64) && negotiated_version != Some(PROTOCOL_VERSION)
        {
            return Err("e2ee downgrade blocked for latched host");
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn header_and_iv_round_trip() {
        let sid = [7u8; SESSION_ID_BYTES];
        let hdr = LogicalHeader {
            version: PROTOCOL_VERSION,
            direction: Direction::ClientToHost as u8,
            payload_kind: PayloadKind::ControlJson as u8,
            flags: 0,
            session_id: sid,
            counter: 42,
        };
        let encoded = hdr.encode();
        let decoded = LogicalHeader::decode(&encoded).unwrap();
        assert_eq!(hdr, decoded);

        let iv1 = build_aes_gcm_iv(&sid, Direction::ClientToHost, PayloadKind::ControlJson, 42);
        let iv2 = build_aes_gcm_iv(&sid, Direction::HostToClient, PayloadKind::ControlJson, 42);
        assert_ne!(iv1, iv2);
    }

    #[test]
    fn counter_and_latch_reject_replay_and_downgrade() {
        let mut ctr = DirectionalCounter::default();
        assert_eq!(ctr.next_outbound().unwrap(), 0);
        assert!(ctr.verify_inbound(0).is_ok());
        assert!(ctr.verify_inbound(0).is_err());
        assert!(ctr.verify_inbound(2).is_err());

        let unhydrated = HostLatchStore::new(false);
        assert!(unhydrated.assert_no_downgrade("pubA", None).is_err());

        let mut store = HostLatchStore::new(true);
        store.latch("pubA");
        assert!(store.assert_no_downgrade("pubA", Some(2)).is_ok());
        assert!(store.assert_no_downgrade("pubA", None).is_err());
        assert!(store.assert_no_downgrade("pubA", Some(1)).is_err());
    }
}
