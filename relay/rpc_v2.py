"""Wire Protocol v2 runtime primitives for Remote AI relays (standard library only).

Every component is multi-instance and carries no module-level mutable state:
- CommandOutputHub: out-of-band command output streaming with bounded LRU & slow-reader replace fallback.
- SidebarFeed: 10-domain incremental paginated feed with 256-rev / 2 MiB change ring & immutable page pins.
- WireFrameSplitter / WireFrameAssembler: 48 KiB surrogate-safe text frame splitting & reassembly.
- ThreadLiveCoalescer: 50 ms streaming update coalescing with hard item/byte backpressure budgets.
- ReviewNotesStore: persistent per-(project, worktree) Diff & Markdown review annotations.
- E2eeRelayBroker: 0-RTT E2EE v2 upgrade header validator & bounded splice backpressure guard.
"""

from __future__ import annotations

import base64
from collections import OrderedDict, deque
import json
import os
import secrets
import threading
import time

FRAME_SPLIT_THRESHOLD_BYTES = 48 * 1024
FRAME_PART_PREFIX = "\u001e"

SIDEBAR_DOMAINS = (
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
)


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


_CANONICAL_ENCODE = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode


def _canonical_json(value) -> str:
    return _CANONICAL_ENCODE(value)


def _trim_tail_on_newline(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    sliced = text[-max_chars:]
    nl = sliced.find("\n")
    # Cut at a newline boundary when feasible so ANSI CSI/OSC sequences are never split mid-escape.
    if nl != -1 and len(sliced) - (nl + 1) >= max_chars // 2:
        sliced = sliced[nl + 1 :]
    return sliced, True


def split_wire_frame(payload: str, max_bytes: int = FRAME_SPLIT_THRESHOLD_BYTES) -> list[str]:
    """Splits a text frame into UTF-8 byte-bounded parts without splitting codepoints."""
    if max_bytes < 16:
        raise ValueError("max_bytes must be at least 16")
    raw = payload.encode("utf-8")
    if len(raw) <= max_bytes:
        return [payload]

    budget = max_bytes - 1  # reserve 1 byte for FRAME_PART_PREFIX
    parts: list[str] = []
    pos = 0
    total = len(raw)
    while pos < total:
        end = min(total, pos + budget)
        # Back up past UTF-8 continuation bytes (10xxxxxx) to stay on a clean codepoint boundary.
        while end < total and end > pos and (raw[end] & 0xC0) == 0x80:
            end -= 1
        if end == pos:
            # Single codepoint larger than budget is impossible for budget >= 15, guard anyway.
            end = min(total, pos + 4)
        piece = raw[pos:end].decode("utf-8")
        is_last = end >= total
        parts.append(piece if is_last else FRAME_PART_PREFIX + piece)
        pos = end
    return parts


class WireFrameAssembler:
    """Reassembles split text wire frames with a strict memory cap."""

    def __init__(self, max_chars: int = 8 * 1024 * 1024):
        self._max_chars = max_chars
        self._parts: list[str] = []
        self._chars = 0

    def feed(self, frame: str) -> tuple[str | None, bool]:
        if frame.startswith(FRAME_PART_PREFIX):
            piece = frame[1:]
            self._chars += len(piece)
            if self._chars > self._max_chars:
                self.reset()
                raise ValueError("split wire frame exceeded max buffer")
            self._parts.append(piece)
            return None, True
        if not self._parts:
            return frame, False
        self._parts.append(frame)
        complete = "".join(self._parts)
        self.reset()
        return complete, False

    def reset(self) -> None:
        self._parts.clear()
        self._chars = 0


class CommandOutputSubscriber:
    """Per-viewer subscription handle for a single expanded command row."""

    def __init__(self, max_append_chars: int, frame_interval_ms: int, replace_interval_ms: int):
        self._max_append_chars = max_append_chars
        self._frame_interval_ms = frame_interval_ms
        self._replace_interval_ms = replace_interval_ms
        self._pending_append: list[str] = []
        self._pending_chars = 0
        self._needs_replace = True
        self._overflowed = False
        self._settled_sent = False
        self._last_frame_ms: int | None = None
        self._throttle_ms = frame_interval_ms
        self._seq = 0
        self.wakeup = threading.Event()
        self._hub: CommandOutputHub | None = None
        self._key: tuple[str, str] = ("", "")

    def _bind(self, hub: "CommandOutputHub", key: tuple[str, str]) -> None:
        self._hub = hub
        self._key = key
        self.wakeup.set()

    def _on_chunk_locked(self, chunk: str) -> None:
        if not self._needs_replace:
            self._pending_append.append(chunk)
            self._pending_chars += len(chunk)
            if self._pending_chars > self._max_append_chars:
                self._pending_append.clear()
                self._pending_chars = 0
                self._needs_replace = True
                self._overflowed = True
                self._throttle_ms = self._replace_interval_ms
        self.wakeup.set()

    def _on_evict_or_settle_locked(self) -> None:
        self._pending_append.clear()
        self._pending_chars = 0
        self._needs_replace = True
        self.wakeup.set()

    def poll_frame(self, now_ms: int | None = None) -> dict | None:
        """Returns the next throttled frame or None when idle / waiting on throttle."""
        if self._hub is None:
            return None
        now = int(time.monotonic() * 1000) if now_ms is None else now_ms
        return self._hub._build_frame(self, now)


class CommandOutputHub:
    """Out-of-band command output fanout keeping heavy build logs out of chat transcripts."""

    def __init__(
        self,
        max_live: int = 64,
        max_finished: int = 16,
        tail_chars: int = 32 * 1024,
        max_append_chars: int = 16 * 1024,
        frame_interval_ms: int = 100,
        replace_interval_ms: int = 500,
    ):
        self.max_live = max_live
        self.max_finished = max_finished
        self.tail_chars = tail_chars
        self.max_append_chars = max_append_chars
        self.frame_interval_ms = frame_interval_ms
        self.replace_interval_ms = replace_interval_ms
        self._lock = threading.Lock()
        self._live: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._finished: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._subs: dict[tuple[str, str], set[CommandOutputSubscriber]] = {}

    def live_keys(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._live.keys())

    def append(self, terminal: str, item_id: str, chunk: str) -> None:
        if not terminal or not item_id or not chunk:
            return
        key = (terminal, item_id)
        with self._lock:
            entry = self._live.get(key)
            if entry is None:
                entry = {"text": "", "truncated": False, "seq": 0}
            else:
                self._live.move_to_end(key)
            combined = entry["text"] + chunk
            trimmed, was_trimmed = _trim_tail_on_newline(combined, self.tail_chars)
            entry["text"] = trimmed
            entry["truncated"] = entry["truncated"] or was_trimmed
            entry["seq"] += 1
            self._live[key] = entry
            while len(self._live) > self.max_live:
                evicted_key, _ = self._live.popitem(last=False)
                for sub in self._subs.get(evicted_key, ()):
                    sub._on_evict_or_settle_locked()
            for sub in self._subs.get(key, ()):
                sub._on_chunk_locked(chunk)

    def finish(self, terminal: str, item_id: str, ok: bool = True, final_text: str | None = None, exit_code: int | None = None) -> None:
        if not terminal or not item_id:
            return
        key = (terminal, item_id)
        with self._lock:
            entry = self._live.pop(key, None) or {"text": "", "truncated": False, "seq": 0}
            if final_text is not None and not entry["text"]:
                trimmed, was_trimmed = _trim_tail_on_newline(final_text, self.tail_chars)
                entry["text"] = trimmed
                entry["truncated"] = entry["truncated"] or was_trimmed
            entry["settled"] = True
            entry["ok"] = bool(ok)
            if exit_code is not None:
                entry["exitCode"] = exit_code
            self._finished[key] = entry
            self._finished.move_to_end(key)
            while len(self._finished) > self.max_finished:
                self._finished.popitem(last=False)
            for sub in self._subs.get(key, ()):
                sub._on_evict_or_settle_locked()

    def subscribe(self, terminal: str, item_id: str) -> CommandOutputSubscriber:
        key = (terminal, item_id)
        sub = CommandOutputSubscriber(self.max_append_chars, self.frame_interval_ms, self.replace_interval_ms)
        sub._bind(self, key)
        with self._lock:
            self._subs.setdefault(key, set()).add(sub)
        return sub

    def unsubscribe(self, terminal: str, item_id: str, sub: CommandOutputSubscriber) -> None:
        key = (terminal, item_id)
        with self._lock:
            group = self._subs.get(key)
            if group is not None:
                group.discard(sub)
                if not group:
                    self._subs.pop(key, None)

    def _build_frame(self, sub: CommandOutputSubscriber, now_ms: int) -> dict | None:
        with self._lock:
            if sub._settled_sent:
                sub.wakeup.clear()
                return None
            if sub._last_frame_ms is not None and now_ms - sub._last_frame_ms < sub._throttle_ms:
                return None
            key = sub._key
            finished = self._finished.get(key)
            if finished is not None:
                sub._settled_sent = True
                sub._last_frame_ms = now_ms
                sub.wakeup.clear()
                frame = {
                    "kind": "settled",
                    "text": finished["text"],
                    "truncated": bool(finished["truncated"]),
                    "ok": bool(finished.get("ok", True)),
                }
                if "exitCode" in finished:
                    frame["exitCode"] = finished["exitCode"]
                return frame
            live = self._live.get(key)
            if sub._needs_replace:
                sub._needs_replace = False
                overflowed = sub._overflowed
                sub._overflowed = False
                sub._pending_append.clear()
                sub._pending_chars = 0
                sub._last_frame_ms = now_ms
                sub._seq += 1
                if not overflowed:
                    sub._throttle_ms = sub._frame_interval_ms
                sub.wakeup.clear()
                text = live["text"] if live else ""
                truncated = bool(live["truncated"]) if live else False
                return {
                    "kind": "replace",
                    "text": text,
                    "truncated": truncated,
                    "overflowed": overflowed,
                    "seq": sub._seq,
                }
            if sub._pending_append:
                chunk = "".join(sub._pending_append)
                sub._pending_append.clear()
                sub._pending_chars = 0
                sub._last_frame_ms = now_ms
                sub._seq += 1
                sub._throttle_ms = sub._frame_interval_ms
                sub.wakeup.clear()
                return {"kind": "append", "text": chunk, "seq": sub._seq}
            sub.wakeup.clear()
            return None


class SidebarFeed:
    """10-domain incremental sidebar feed with ring log and byte-budgeted page pins."""

    def __init__(
        self,
        max_revisions: int = 256,
        max_log_bytes: int = 2 * 1024 * 1024,
        pin_ttl_seconds: float = 30.0,
        max_pins: int = 8,
    ):
        self.generation = secrets.token_hex(8)
        self._max_revisions = max_revisions
        self._max_log_bytes = max_log_bytes
        self._pin_ttl = pin_ttl_seconds
        self._max_pins = max_pins
        self._lock = threading.Lock()
        self._rev = 0
        self._domains: dict[str, dict[str, object]] = {d: {} for d in SIDEBAR_DOMAINS}
        self._domain_json: dict[str, dict[str, str]] = {d: {} for d in SIDEBAR_DOMAINS}
        self._domain_blob: dict[str, str] = {}
        self._log: deque[dict] = deque()
        self._log_bytes = 0
        self._pins: OrderedDict[str, dict] = OrderedDict()

    @property
    def revision(self) -> int:
        with self._lock:
            return self._rev

    def _update_domain_locked(self, domain: str, entries: dict[str, object]) -> dict | None:
        normalized = {str(key): val for key, val in entries.items()}
        whole_blob = _canonical_json(normalized)
        if whole_blob == self._domain_blob.get(domain):
            return None

        old_json = self._domain_json[domain]
        new_json: dict[str, str] = {}
        upserts: dict[str, object] = {}
        for k, val in normalized.items():
            encoded = _canonical_json(val)
            new_json[k] = encoded
            if old_json.get(k) != encoded:
                upserts[k] = val
        removed = [k for k in old_json.keys() if k not in new_json]
        self._domain_blob[domain] = whole_blob
        if not upserts and not removed:
            return None

        self._domains[domain] = normalized
        self._domain_json[domain] = new_json
        self._rev += 1
        patch = {"domain": domain}
        if upserts:
            patch["upsert"] = upserts
        if removed:
            patch["remove"] = removed
        entry_bytes = _utf8_len(_canonical_json(patch))
        self._log.append({"rev": self._rev, "patch": patch, "bytes": entry_bytes})
        self._log_bytes += entry_bytes
        while len(self._log) > self._max_revisions or (len(self._log) > 1 and self._log_bytes > self._max_log_bytes):
            dropped = self._log.popleft()
            self._log_bytes -= dropped["bytes"]
        return {"generation": self.generation, "revision": self._rev, "domains": [domain]}

    def update_domain(self, domain: str, entries: dict[str, object]) -> dict | None:
        """Diffs canonical serialized entries and records a compact delta if anything changed."""
        if domain not in self._domains or not isinstance(entries, dict):
            return None
        with self._lock:
            return self._update_domain_locked(domain, entries)

    def update_from_overview(self, overview: dict, domains: list[str] | tuple[str, ...] | set[str] | None = None) -> dict | None:
        """Projects a Relay overview payload into the keyed domains, returning a doorbell if changed.
        When `domains` is given, only those domains are constructed and diffed."""
        wanted = None if domains is None else set(domains)
        device = overview.get("device") if isinstance(overview.get("device"), dict) else {}
        terminals = overview.get("terminals") if isinstance(overview.get("terminals"), list) else []
        sessions = overview.get("sessions") if isinstance(overview.get("sessions"), list) else []

        updates: list[tuple[str, dict[str, object]]] = []
        if wanted is None or "host" in wanted:
            updates.append(("host", {
                "self": {
                    "online": bool(device.get("online")),
                    "enabled": bool(device.get("enabled")),
                    "version": device.get("version", ""),
                    "newer": device.get("newer", ""),
                    "environment_id": device.get("environment_id", ""),
                    "shell": device.get("shell", ""),
                    "max_mode": device.get("max_mode", ""),
                    "tools": device.get("tools", []),
                    "features": device.get("features", []),
                }
            }))
        if wanted is None or "routes" in wanted:
            updates.append(("routes", {str(i): r for i, r in enumerate(device.get("routes") or [])}))
        if wanted is None or "projects" in wanted:
            updates.append(("projects", {str(p.get("name") or i): p for i, p in enumerate(device.get("projects") or []) if isinstance(p, dict)}))
        if wanted is None or "terminals" in wanted:
            updates.append(("terminals", {str(t.get("id")): t for t in terminals if isinstance(t, dict) and t.get("id")}))
        if wanted is None or "sessions" in wanted:
            updates.append(("sessions", {f"{s.get('tool','')}:{s.get('id','')}": s for s in sessions if isinstance(s, dict) and s.get("id")}))
        if wanted is None or "activity" in wanted:
            updates.append(("activity", {
                str(t.get("id")): {
                    "state": t.get("state", ""),
                    "phase": t.get("phase", ""),
                    "status": t.get("status", ""),
                    "working_mode": t.get("working_mode", ""),
                    "outcome": t.get("outcome", ""),
                    "phase_at": t.get("phase_at", 0),
                    "seen_at": t.get("seen_at", 0),
                    "done": bool(t.get("done")),
                    "stale": bool(t.get("stale")),
                    "ask": t.get("ask", ""),
                    "said": t.get("said", ""),
                }
                for t in terminals
                if isinstance(t, dict) and t.get("id")
            }))
        if wanted is None or "teams" in wanted:
            updates.append(("teams", {str(c.get("id") or i): c for i, c in enumerate(device.get("team_cards") or []) if isinstance(c, dict)}))
        if wanted is None or "quotas" in wanted:
            updates.append(("quotas", {str(q.get("tool") or i): q for i, q in enumerate(device.get("quotas") or []) if isinstance(q, dict)}))

        changed_domains: list[str] = []
        with self._lock:
            for dom, data in updates:
                bell = self._update_domain_locked(dom, data)
                if bell:
                    changed_domains.append(dom)
            if not changed_domains:
                return None
            return {"generation": self.generation, "revision": self._rev, "domains": changed_domains}

    def read_page(
        self,
        since_rev: int = 0,
        generation: str = "",
        page_token: str | None = None,
        max_bytes: int = 256 * 1024,
    ) -> dict:
        budget = max(16 * 1024, min(256 * 1024, int(max_bytes)))
        now = time.monotonic()
        with self._lock:
            self._gc_pins_locked(now)
            if page_token:
                pin = self._pins.get(page_token)
                if pin is not None:
                    pin["touched"] = now
                    return self._slice_pin_locked(page_token, pin, budget)

            # Determine whether incremental delta is possible.
            can_delta = (
                since_rev > 0
                and (not generation or generation == self.generation)
                and since_rev <= self._rev
                and (since_rev == self._rev or (self._log and self._log[0]["rev"] <= since_rev + 1))
            )
            if can_delta:
                if since_rev == self._rev:
                    return {
                        "generation": self.generation,
                        "revision": self._rev,
                        "kind": "delta",
                        "patches": [],
                        "pageToken": None,
                    }
                items = [entry["patch"] for entry in self._log if entry["rev"] > since_rev]
                kind = "delta"
            else:
                items = [
                    {"domain": d, "replace": dict(self._domains[d])}
                    for d in SIDEBAR_DOMAINS
                    if self._domains[d]
                ]
                kind = "snapshot"

            token = secrets.token_hex(12)
            pin = {"rev": self._rev, "kind": kind, "items": items, "cursor": 0, "touched": now}
            page = self._slice_pin_locked(token, pin, budget)
            if page["pageToken"] is not None:
                self._pins[token] = pin
                while len(self._pins) > self._max_pins:
                    self._pins.popitem(last=False)
            return page

    def _slice_pin_locked(self, token: str, pin: dict, budget: int) -> dict:
        patches: list[dict] = []
        used = 128
        items = pin["items"]
        cursor = pin["cursor"]
        while cursor < len(items):
            candidate = items[cursor]
            size = _utf8_len(_canonical_json(candidate))
            if patches and used + size > budget:
                break
            patches.append(candidate)
            used += size
            cursor += 1
        pin["cursor"] = cursor
        has_more = cursor < len(items)
        if not has_more:
            self._pins.pop(token, None)
        return {
            "generation": self.generation,
            "revision": pin["rev"],
            "kind": pin["kind"],
            "patches": patches,
            "pageToken": token if has_more else None,
        }

    def _gc_pins_locked(self, now: float) -> None:
        expired = [k for k, v in self._pins.items() if now - v["touched"] > self._pin_ttl]
        for k in expired:
            self._pins.pop(k, None)


class ThreadLiveCoalescer:
    """50 ms coalescing queue with hard item/byte backpressure cap for thread event streams."""

    def __init__(self, max_items: int = 1000, max_bytes: int = 8 * 1024 * 1024):
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._items: list[dict] = []
        self._coalesce_index: dict[str, int] = {}
        self._bytes = 0

    def push(self, event: dict) -> None:
        key = self._coalesce_key(event)
        size = _utf8_len(_canonical_json(event))
        if key is not None and key in self._coalesce_index:
            idx = self._coalesce_index[key]
            prev = self._items[idx]
            if event.get("t") == "more" and prev.get("t") == "more":
                merged_text = str(prev.get("text") or "") + str(event.get("text") or "")
                merged = dict(prev, text=merged_text)
                old_size = _utf8_len(_canonical_json(prev))
                new_size = _utf8_len(_canonical_json(merged))
                self._items[idx] = merged
                self._bytes += new_size - old_size
            else:
                old_size = _utf8_len(_canonical_json(prev))
                self._items[idx] = event
                self._bytes += size - old_size
        else:
            if key is None:
                # Non-coalescible control event acts as a barrier.
                self._coalesce_index.clear()
            else:
                self._coalesce_index[key] = len(self._items)
            self._items.append(event)
            self._bytes += size
        if len(self._items) > self._max_items or self._bytes > self._max_bytes:
            self.drain()
            raise BufferError("live stream backpressure limit exceeded")

    def drain(self) -> list[dict]:
        out = list(self._items)
        self._items.clear()
        self._coalesce_index.clear()
        self._bytes = 0
        return out

    @staticmethod
    def _coalesce_key(event: dict) -> str | None:
        t = event.get("t")
        item_id = event.get("id")
        if t == "more" and isinstance(item_id, str) and item_id:
            return f"more:{item_id}"
        return None


class ReviewNotesStore:
    """Host/relay persistent review annotations scoped by (project, worktree)."""

    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()
        self._notes: dict[str, dict] = {}
        self._loaded = False

    def _ensure_loaded_locked(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, list):
                for item in raw[:2000]:
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        self._notes[item["id"]] = item
        except (OSError, ValueError):
            pass

    def _persist_locked(self) -> None:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self._path)), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(list(self._notes.values()), fh, ensure_ascii=False)
            os.replace(tmp, self._path)
        except OSError:
            pass

    def list(self, project: str, worktree: str = "") -> list[dict]:
        with self._lock:
            self._ensure_loaded_locked()
            out = [
                dict(n)
                for n in self._notes.values()
                if n.get("project") == project and (n.get("worktree") or "") == (worktree or "")
            ]
            out.sort(key=lambda x: (str(x.get("filePath") or ""), int(x.get("lineNumber") or 0), int(x.get("createdAt") or 0)))
            return out

    def upsert(self, note: dict) -> dict:
        project = str(note.get("project") or "").strip()
        file_path = str(note.get("filePath") or "").strip()
        body = str(note.get("body") or "").strip()
        if not project or not file_path or not body:
            raise ValueError("批注缺少项目、文件或内容")
        worktree = str(note.get("worktree") or "").strip()
        note_id = str(note.get("id") or "").strip() or secrets.token_hex(12)
        source = note.get("source") if note.get("source") in ("diff", "markdown", "browser") else "diff"
        intent = note.get("intent") if note.get("intent") in ("fix", "change", "question", "approve") else "fix"
        line_number = max(0, int(note.get("lineNumber") or 0))
        start_line_raw = note.get("startLine")
        start_line = max(0, int(start_line_raw)) if start_line_raw is not None else None
        selected_text = str(note.get("selectedText") or "")[:400] or None

        with self._lock:
            self._ensure_loaded_locked()
            existing = self._notes.get(note_id)
            now_ms = int(time.time() * 1000)
            record = {
                "id": note_id,
                "project": project,
                "worktree": worktree,
                "filePath": file_path[:500],
                "lineNumber": line_number,
                "source": source,
                "intent": intent,
                "body": body[:4000],
                "createdAt": existing["createdAt"] if existing else now_ms,
            }
            if start_line is not None and start_line > 0:
                record["startLine"] = start_line
            if selected_text:
                record["selectedText"] = selected_text
            # Editing an already-sent note clears `sentAt` so it re-enters the next Send batch.
            if existing and existing.get("sentAt") and existing.get("body") == record["body"]:
                record["sentAt"] = existing["sentAt"]
            self._notes[note_id] = record
            self._persist_locked()
            return dict(record)

    def mark_sent(self, note_ids: list[str], sent_at: int | None = None) -> int:
        ts = int(time.time() * 1000) if sent_at is None else int(sent_at)
        updated = 0
        with self._lock:
            self._ensure_loaded_locked()
            for nid in note_ids:
                item = self._notes.get(str(nid))
                if item is not None and not item.get("sentAt"):
                    item["sentAt"] = ts
                    updated += 1
            if updated:
                self._persist_locked()
        return updated

    def delete(self, note_ids: list[str]) -> int:
        removed = 0
        with self._lock:
            self._ensure_loaded_locked()
            for nid in note_ids:
                if self._notes.pop(str(nid), None) is not None:
                    removed += 1
            if removed:
                self._persist_locked()
        return removed


class E2eeRelayBroker:
    """Validates 0-RTT E2EE v2 headers and enforces per-splice byte backpressure on relays."""

    MAX_HEADER_BYTES = 4096
    HIGH_WATER_BYTES = 256 * 1024
    LOW_WATER_BYTES = 64 * 1024
    HARD_CAP_BYTES = 8 * 1024 * 1024
    WEDGE_TIMEOUT_SECONDS = 10.0

    def __init__(self):
        self._lock = threading.Lock()
        self._host_pub_b64 = ""
        self._e2ee_latched = False
        self._pending_hellos: dict[str, dict] = {}
        self._queued_bytes: dict[str, int] = {}
        self._wedged_since: dict[str, float] = {}

    @staticmethod
    def decode_header_json(header_value: str) -> dict:
        if not isinstance(header_value, str) or not header_value.strip():
            raise ValueError("empty E2EE header")
        raw_b64 = header_value.strip()
        if len(raw_b64) > E2eeRelayBroker.MAX_HEADER_BYTES:
            raise ValueError("E2EE header exceeds 4096 bytes")
        padded = raw_b64 + "=" * (-len(raw_b64) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        obj = json.loads(decoded.decode("utf-8"))
        if not isinstance(obj, dict) or obj.get("v") != 2:
            raise ValueError("invalid E2EE v2 envelope")
        return obj

    def register_host_key(self, host_pub_b64: str) -> None:
        if not isinstance(host_pub_b64, str) or len(host_pub_b64) < 32:
            raise ValueError("invalid host public key")
        with self._lock:
            self._host_pub_b64 = host_pub_b64
            self._e2ee_latched = True

    def host_public_key(self) -> str:
        with self._lock:
            return self._host_pub_b64

    def is_latched(self) -> bool:
        with self._lock:
            return self._e2ee_latched

    def admit_client_hello(self, conn_id: str, hello_header: str) -> dict:
        hello = self.decode_header_json(hello_header)
        if hello.get("t") != "e2ee_hello":
            raise ValueError("expected e2ee_hello")
        if not isinstance(hello.get("clientEphemeralPubB64"), str) or not isinstance(hello.get("clientNonceB64"), str):
            raise ValueError("missing ephemeral key or nonce")
        with self._lock:
            self._pending_hellos[conn_id] = hello
            self._queued_bytes[conn_id] = 0
        return hello

    def account_queued(self, conn_id: str, delta_bytes: int, now: float | None = None) -> str:
        """Tracks per-splice queued bytes. Returns 'ok' | 'pause' | 'resume' | 'drop'."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            cur = max(0, self._queued_bytes.get(conn_id, 0) + int(delta_bytes))
            self._queued_bytes[conn_id] = cur
            if cur > self.HARD_CAP_BYTES:
                return "drop"
            if cur >= self.HIGH_WATER_BYTES:
                since = self._wedged_since.setdefault(conn_id, ts)
                if ts - since >= self.WEDGE_TIMEOUT_SECONDS:
                    return "drop"
                return "pause"
            if cur <= self.LOW_WATER_BYTES:
                self._wedged_since.pop(conn_id, None)
                return "resume"
            return "ok"

    def close_conn(self, conn_id: str) -> None:
        with self._lock:
            self._pending_hellos.pop(conn_id, None)
            self._queued_bytes.pop(conn_id, None)
            self._wedged_since.pop(conn_id, None)


class RpcSession:
    """Multiplexed bidirectional WS RPC v2 session over one authenticated WebSocket channel.

    Handles concurrent RPC calls, 48 KiB surrogate-safe frame splitting, and multiplexed
    subscriptions (`sidebar.subscribe`, `thread.subscribe`, `commandOutput.subscribe`)
    without blocking the receive loop.
    """

    MAX_SUBSCRIPTIONS = 32
    MAX_INFLIGHT_RPCS = 16

    def __init__(self, relay_obj, channel, is_token_valid, remote_error_cls):
        self._relay = relay_obj
        self._channel = channel
        self._is_token_valid = is_token_valid
        self._remote_error = remote_error_cls
        self._assembler = WireFrameAssembler()
        self._lock = threading.Lock()
        self._subs: dict[str, threading.Event] = {}
        self._inflight = 0
        self._closed = threading.Event()

    def _send(self, payload: dict) -> None:
        if self._closed.is_set() or self._channel.closed.is_set():
            return
        self._channel.send_split(payload, split_wire_frame)

    def run(self) -> None:
        heartbeat = threading.Thread(target=self._heartbeat_loop, daemon=True)
        heartbeat.start()
        try:
            while not self._closed.is_set() and not self._channel.closed.is_set():
                raw = self._channel.receive()
                if not self._is_token_valid():
                    self._channel.close(1008)
                    break
                complete, need_virtual_pong = self._assembler.feed(raw)
                if need_virtual_pong:
                    self._send({"t": "pong", "ts": int(time.time() * 1000), "virtual": True})
                    continue
                if complete is None:
                    continue
                frame = json.loads(complete)
                if not isinstance(frame, dict):
                    continue
                self._handle_frame(frame)
        finally:
            self.close()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            stops = list(self._subs.values())
            self._subs.clear()
        for stop in stops:
            stop.set()
        self._channel.closed.set()

    def _heartbeat_loop(self) -> None:
        while not self._closed.wait(15.0):
            if self._channel.closed.is_set():
                return
            if not self._is_token_valid():
                self._channel.close(1008)
                self.close()
                return
            try:
                self._channel.send(b"", opcode=9)
            except OSError:
                self.close()
                return

    def _handle_frame(self, frame: dict) -> None:
        kind = frame.get("t")
        if kind == "ping":
            self._send({"t": "pong", "ts": int(frame.get("ts") or time.time() * 1000)})
            return
        if kind == "pong":
            return
        if kind == "cancel":
            sub_id = frame.get("sub")
            if isinstance(sub_id, str) and sub_id:
                with self._lock:
                    stop = self._subs.pop(sub_id, None)
                if stop is not None:
                    stop.set()
            return
        if kind != "req":
            return
        req_id = str(frame.get("id") or "")
        method = str(frame.get("method") or "")
        params = frame.get("params") if isinstance(frame.get("params"), dict) else {}
        if not req_id or not method:
            return
        with self._lock:
            if self._inflight >= self.MAX_INFLIGHT_RPCS:
                self._send({"t": "res", "id": req_id, "ok": False, "error": {"code": "busy", "message": "并发请求过多", "retryable": True}})
                return
            self._inflight += 1
        threading.Thread(target=self._dispatch_req, args=(req_id, method, params), daemon=True).start()

    def _dispatch_req(self, req_id: str, method: str, params: dict) -> None:
        after_send = []
        try:
            result = self._execute(method, params, after_send)
            self._send({"t": "res", "id": req_id, "ok": True, "result": result})
            for callback in after_send:
                callback()
        except self._remote_error as exc:
            self._send({"t": "res", "id": req_id, "ok": False, "error": {"code": "remote_error", "message": str(exc), "retryable": False}})
        except (ValueError, TypeError) as exc:
            self._send({"t": "res", "id": req_id, "ok": False, "error": {"code": "invalid_params", "message": str(exc) or "请求参数无效", "retryable": False}})
        except OSError:
            self._send({"t": "res", "id": req_id, "ok": False, "error": {"code": "io_error", "message": "终端记录保存失败", "retryable": True}})
        finally:
            with self._lock:
                self._inflight = max(0, self._inflight - 1)

    def _execute(self, method: str, params: dict, after_send: list | None = None):
        r = self._relay
        if method == "overview.get":
            return r.overview(
                str(params.get("terminal") or ""),
                int(params.get("after") or 0),
                wait=max(0.0, min(25.0, float(params.get("wait") or 0))),
                rev=max(0, int(params.get("rev") or 0)),
            )
        if method == "sidebar.read":
            return r.sidebar_feed.read_page(
                since_rev=max(0, int(params.get("sinceRev") or 0)),
                generation=str(params.get("generation") or ""),
                page_token=params.get("pageToken") if isinstance(params.get("pageToken"), str) else None,
                max_bytes=int(params.get("maxBytes") or 256 * 1024),
            )
        if method == "sidebar.subscribe":
            sub_id = str(params.get("sub") or f"sb:{secrets.token_hex(6)}")
            return self._start_sidebar_sub(
                sub_id,
                max(0, int(params.get("sinceRev") or 0)),
                str(params.get("generation") or ""),
                after_send,
            )
        if method == "thread.history":
            return r.thread_history_window(
                str(params.get("terminal") or ""),
                anchor=params.get("anchor"),
                before_seq=params.get("beforeSeq"),
                limit=int(params.get("limit") or 75),
                detach=params.get("detach") is True,
                strip_command_output=params.get("stripCommandOutput") is not False,
            )
        if method == "thread.subscribe":
            sub_id = str(params.get("sub") or f"th:{secrets.token_hex(6)}")
            return self._start_thread_sub(
                sub_id,
                str(params.get("terminal") or ""),
                max(0, int(params.get("after") or 0)),
                params.get("stripCommandOutput") is not False,
                after_send,
                stream_seconds=float(params.get("_streamSeconds") or 3600),
                recent_turns=params.get("recentTurns") is True,
            )
        if method == "commandOutput.subscribe":
            sub_id = str(params.get("sub") or f"co:{secrets.token_hex(6)}")
            return self._start_command_output_sub(
                sub_id,
                str(params.get("terminal") or ""),
                str(params.get("itemId") or ""),
                after_send,
            )
        if method == "terminal.op":
            wait_sec = float(params.get("wait") or 25.0)
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            body.pop("wait", None)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.wait_command(body, wait=wait_sec)
        if method == "git.op":
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.git(body)
        if method == "files.op":
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.files(body)
        if method == "work.op":
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.work(body)
        if method == "conversation.op":
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.conversation(body)
        if method == "computer.op":
            body = dict(params.get("payload") if isinstance(params.get("payload"), dict) else params)
            if not body.get("id"):
                body["id"] = secrets.token_hex(16)
            return r.computer(body)
        if method in ("review.list", "review.upsert", "review.markSent", "review.delete"):
            action_map = {
                "review.list": "review_notes_list",
                "review.upsert": "review_note_upsert",
                "review.markSent": "review_note_mark_sent",
                "review.delete": "review_note_delete",
            }
            return r.review(action_map[method], params)
        raise ValueError(f"不支持的 RPC 方法：{method}")

    def _register_sub(self, sub_id: str) -> threading.Event:
        stop = threading.Event()
        with self._lock:
            old = self._subs.get(sub_id)
            if old is not None:
                old.set()
            if len(self._subs) >= self.MAX_SUBSCRIPTIONS and sub_id not in self._subs:
                raise ValueError("订阅数量已达上限")
            self._subs[sub_id] = stop
        return stop

    def _start_sidebar_sub(self, sub_id: str, since_rev: int, generation: str, after_send: list | None = None) -> dict:
        stop = self._register_sub(sub_id)
        # Prime sidebar feed from current overview if still at rev 0.
        if self._relay.sidebar_feed.revision == 0:
            self._relay.sidebar_feed.update_from_overview(self._relay.overview())
        initial_page = self._relay.sidebar_feed.read_page(since_rev=since_rev, generation=generation)

        def pump() -> None:
            last_rev = initial_page["revision"]
            last_list_rev = self._relay._list_rev[0]
            seq = 0
            while not stop.is_set() and not self._closed.is_set():
                try:
                    snap = self._relay.overview(rev=last_list_rev, wait=15.0)
                except Exception:
                    if stop.wait(1.0):
                        return
                    continue
                if stop.is_set() or self._closed.is_set():
                    return
                new_list_rev = int(snap.get("rev") or last_list_rev)
                if not snap.get("unchanged"):
                    last_list_rev = new_list_rev
                    self._relay.sidebar_feed.update_from_overview(snap)
                    # 50 ms coalescing window so burst updates emit one doorbell.
                    if stop.wait(0.05):
                        return
                    cur_rev = self._relay.sidebar_feed.revision
                    if cur_rev > last_rev:
                        last_rev = cur_rev
                        seq += 1
                        try:
                            self._send({
                                "t": "push",
                                "sub": sub_id,
                                "seq": seq,
                                "event": "sidebar.doorbell",
                                "data": {"generation": self._relay.sidebar_feed.generation, "revision": cur_rev},
                            })
                        except OSError:
                            self.close()
                            return

        def start_pump() -> None:
            if not stop.is_set() and not self._closed.is_set():
                threading.Thread(target=pump, daemon=True).start()

        if after_send is not None:
            after_send.append(start_pump)
        else:
            start_pump()
        return {"sub": sub_id, "initial": initial_page}

    def _start_thread_sub(
        self,
        sub_id: str,
        terminal: str,
        after: int,
        strip_command_output: bool,
        after_send: list | None = None,
        stream_seconds: float = 3600.0,
        recent_turns: bool = False,
    ) -> dict:
        stop = self._register_sub(sub_id)
        window_seconds = max(0.05, min(3600.0, float(stream_seconds)))
        stream_iter = self._relay.stream(terminal, after, seconds=window_seconds, recent_turns=recent_turns)
        first = next(stream_iter)
        if strip_command_output and isinstance(first.get("chunks"), list):
            first = dict(first, chunks=[
                {"seq": c["seq"], "data": self._relay._strip_heavy_chat_output(c["data"])}
                for c in first["chunks"]
            ])

        def pump() -> None:
            seq = 0
            cur_after = int(first.get("after") or after)
            cur_iter = stream_iter
            first_rollover_item = False
            try:
                while not stop.is_set() and not self._closed.is_set():
                    for item in cur_iter:
                        if stop.is_set() or self._closed.is_set():
                            return
                        chunks = item.get("chunks") or []
                        cur_after = int(item.get("after") or cur_after)
                        if first_rollover_item:
                            first_rollover_item = False
                            if not chunks and not item.get("reset"):
                                continue
                        if strip_command_output and chunks:
                            item = dict(item, chunks=[
                                {"seq": c["seq"], "data": self._relay._strip_heavy_chat_output(c["data"])}
                                for c in chunks
                            ])
                        seq += 1
                        self._send({"t": "push", "sub": sub_id, "seq": seq, "event": "thread.update", "data": item})
                    if stop.is_set() or self._closed.is_set():
                        return
                    # Renew the underlying stream iterator seamlessly when its window rolls over.
                    cur_iter = self._relay.stream(terminal, cur_after, seconds=window_seconds, recent_turns=recent_turns)
                    first_rollover_item = True
            except (StopIteration, OSError, ValueError, self._remote_error):
                pass
            finally:
                with self._lock:
                    if self._subs.get(sub_id) is stop:
                        self._subs.pop(sub_id, None)

        # Guarantee `res(initial)` is written to the wire strictly before any `thread.update` push.
        def start_pump() -> None:
            if not stop.is_set() and not self._closed.is_set():
                threading.Thread(target=pump, daemon=True).start()

        if after_send is not None:
            after_send.append(start_pump)
        else:
            start_pump()
        return {"sub": sub_id, "initial": first}

    def _start_command_output_sub(self, sub_id: str, terminal: str, item_id: str, after_send: list | None = None) -> dict:
        if not terminal or not item_id:
            raise ValueError("缺少终端或步骤编号")
        stop = self._register_sub(sub_id)
        sub = self._relay.command_hub.subscribe(terminal, item_id)

        def pump() -> None:
            seq = 0
            try:
                while not stop.is_set() and not self._closed.is_set():
                    frame = sub.poll_frame()
                    if frame is not None:
                        seq += 1
                        self._send({"t": "push", "sub": sub_id, "seq": seq, "event": "commandOutput.frame", "data": frame})
                        if frame.get("kind") in ("settled", "error"):
                            return
                        stop.wait(0.05)
                    else:
                        sub.wakeup.wait(0.25)
            except OSError:
                self.close()
            finally:
                self._relay.command_hub.unsubscribe(terminal, item_id, sub)
                with self._lock:
                    if self._subs.get(sub_id) is stop:
                        self._subs.pop(sub_id, None)

        def start_pump() -> None:
            if not stop.is_set() and not self._closed.is_set():
                threading.Thread(target=pump, daemon=True).start()

        if after_send is not None:
            after_send.append(start_pump)
        else:
            start_pump()
        return {"sub": sub_id}

