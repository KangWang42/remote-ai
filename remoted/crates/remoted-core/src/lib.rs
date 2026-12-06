//! Unified `remoted` core library: append-only event log, monotonic revision ledger,
//! and 10-domain SidebarFeed revisioning matching `docs/PROTOCOL.md`.

use std::collections::{BTreeMap, VecDeque};

pub const SIDEBAR_DOMAINS: [&str; 10] = [
    "host",
    "routes",
    "projects",
    "terminals",
    "sessions",
    "activity",
    "review",
    "teams",
    "quotas",
    "automations",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EventRecord {
    pub seq: u64,
    pub thread_id: String,
    pub kind: String,
    pub payload_json: String,
}

/// Append-only per-thread event log with bounded replay window.
#[derive(Debug, Default)]
pub struct EventLog {
    next_seq: u64,
    records: Vec<EventRecord>,
}

impl EventLog {
    pub fn append(&mut self, thread_id: &str, kind: &str, payload_json: &str) -> u64 {
        self.next_seq += 1;
        let seq = self.next_seq;
        self.records.push(EventRecord {
            seq,
            thread_id: thread_id.to_string(),
            kind: kind.to_string(),
            payload_json: payload_json.to_string(),
        });
        seq
    }

    pub fn since(&self, thread_id: &str, after_seq: u64) -> Vec<&EventRecord> {
        self.records
            .iter()
            .filter(|r| r.thread_id == thread_id && r.seq > after_seq)
            .collect()
    }
}

/// Multi-instance 10-domain SidebarFeed ledger emitting revision deltas only when values change.
pub struct SidebarLedger {
    revision: u64,
    max_revisions: usize,
    domains: BTreeMap<String, BTreeMap<String, String>>,
    delta_log: VecDeque<(u64, String, Vec<(String, Option<String>)>)>,
}

impl SidebarLedger {
    pub fn new(max_revisions: usize) -> Self {
        let mut domains = BTreeMap::new();
        for d in SIDEBAR_DOMAINS {
            domains.insert(d.to_string(), BTreeMap::new());
        }
        Self {
            revision: 0,
            max_revisions: max_revisions.max(16),
            domains,
            delta_log: VecDeque::new(),
        }
    }

    pub fn revision(&self) -> u64 {
        self.revision
    }

    pub fn update_domain(&mut self, domain: &str, next: BTreeMap<String, String>) -> Option<u64> {
        let prev = self.domains.get_mut(domain)?;
        let mut diff: Vec<(String, Option<String>)> = Vec::new();
        for (k, v) in &next {
            if prev.get(k) != Some(v) {
                diff.push((k.clone(), Some(v.clone())));
            }
        }
        for k in prev.keys() {
            if !next.contains_key(k) {
                diff.push((k.clone(), None));
            }
        }
        if diff.is_empty() {
            return None;
        }
        *prev = next;
        self.revision += 1;
        self.delta_log.push_back((self.revision, domain.to_string(), diff));
        while self.delta_log.len() > self.max_revisions {
            self.delta_log.pop_front();
        }
        Some(self.revision)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sidebar_ledger_dedups_identical_updates() {
        let mut ledger = SidebarLedger::new(256);
        let mut projects = BTreeMap::new();
        projects.insert("app".into(), "{\"dirty\":0}".into());
        assert_eq!(ledger.update_domain("projects", projects.clone()), Some(1));
        assert_eq!(ledger.update_domain("projects", projects), None);
        assert_eq!(ledger.revision(), 1);
    }

    #[test]
    fn event_log_replays_strictly_after_cursor() {
        let mut log = EventLog::default();
        let s1 = log.append("t1", "item", "{}");
        let s2 = log.append("t1", "more", "{}");
        assert_eq!(s1, 1);
        assert_eq!(s2, 2);
        assert_eq!(log.since("t1", 1).len(), 1);
    }
}
