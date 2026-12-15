"""Tests for multi-client adapter protocol support in relay/relay.py and OSC 7501 in agent-linux/agent.py."""
import base64
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "relay") not in sys.path:
    sys.path.insert(0, str(ROOT / "relay"))


def _load_relay():
    spec = importlib.util.spec_from_file_location("remote_cli_relay_module", ROOT / "relay" / "relay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


relay_mod = _load_relay()


class RelayClientAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.r = relay_mod.Relay(str(Path(self.tmp.name) / "terminal.json"))

    def _online(self, tools, features):
        self.r.agent({
            "info": {
                "instance": "a" * 32,
                "enabled": True,
                "workspaces": ["demo"],
                "tools": tools,
                "features": features,
            },
            "terminals": [],
            "sessions": [],
        }, now=1000)

    def test_chat_features_gate_new_acp_and_pi_tools(self):
        all_tools = ["claude", "codex", "agy", "gemini", "opencode", "cursor", "cline", "kiro", "copilot", "pi", "shell"]
        # Only `chat` and `chat-opencode` advertised: opencode allowed, gemini/pi refused.
        self._online(all_tools, ["chat", "chat-opencode"])
        op = self.r.command({"id": "0" * 16, "action": "start", "tool": "opencode", "dir": "demo", "form": "chat"}, now=1001)
        self.assertEqual(op["state"], "queued")
        with self.assertRaises(relay_mod.RemoteError):
            self.r.command({"id": "1" * 16, "action": "start", "tool": "gemini", "dir": "demo", "form": "chat"}, now=1001)
        with self.assertRaises(relay_mod.RemoteError):
            self.r.command({"id": "2" * 16, "action": "start", "tool": "pi", "dir": "demo", "form": "chat"}, now=1001)

        # Advertise all chat-<tool> features: all structured tools accepted.
        feats = ["chat"] + list(relay_mod.CHAT_FEATURES.values())
        self._online(all_tools, feats)
        for idx, tool in enumerate(("agy", "gemini", "opencode", "cursor", "cline", "kiro", "copilot", "pi")):
            op_id = f"{idx + 10:016x}"
            res = self.r.command({"id": op_id, "action": "start", "tool": tool, "dir": "demo", "form": "chat"}, now=1002)
            self.assertEqual(res["state"], "queued", tool)

    def test_quotas_accepts_expanded_tools_up_to_eight(self):
        raw = [
            {"tool": t, "at": 1700000000000, "why": "", "windows": [{"name": "five_hour", "used": 20.0, "resets": 0}]}
            for t in ("claude", "codex", "agy", "gemini", "copilot", "cursor", "opencode")
        ]
        parsed = relay_mod._quotas(raw)
        self.assertEqual([item["tool"] for item in parsed], ["claude", "codex", "agy", "gemini", "copilot", "cursor", "opencode"])

    def test_phase_honors_osc7501_confirm_on_pty_terminal(self):
        term = {"state": "running", "form": "", "status": "confirm", "out_at": 100.0, "output": []}
        self.assertEqual(relay_mod._phase(term, 100.1), "confirm")
        term["status"] = "busy"
        self.assertEqual(relay_mod._phase(term, 110.0), "busy")
        term["status"] = "idle"
        self.assertEqual(relay_mod._phase(term, 100.1), "idle")

    def test_track_suppresses_done_on_stopped_boundary_and_stale(self):
        # Normal busy -> idle marks done=True
        term = {"state": "running", "form": "chat", "status": "busy", "phase": "busy", "done": False}
        term["status"] = "idle"
        term["outcome"] = "done"
        relay_mod._track(term, 200.0)
        self.assertEqual(term["phase"], "idle")
        self.assertTrue(term["done"])

        # Intentional stop (outcome=stopped) must NOT raise unread done dot
        stopped = {"state": "running", "form": "chat", "status": "idle", "outcome": "stopped", "phase": "busy", "done": False}
        relay_mod._track(stopped, 201.0)
        self.assertEqual(stopped["phase"], "idle")
        self.assertFalse(stopped["done"])

        # Session boundary must NOT raise unread done dot
        boundary = {"state": "running", "form": "chat", "status": "idle", "session_boundary": True, "phase": "busy", "done": False}
        relay_mod._track(boundary, 202.0)
        self.assertFalse(boundary["done"])

        # Stale PTY decays busy -> idle without claiming done=True
        stale_pty = {"state": "running", "form": "", "status": "busy", "stale": True, "phase": "busy", "done": False, "out_at": 100.0, "output": []}
        relay_mod._track(stale_pty, 203.0)
        self.assertEqual(stale_pty["phase"], "idle")
        self.assertFalse(stale_pty["done"])

    def test_agent_report_preserves_pty_confirm_working_mode_and_outcome(self):
        self._online(["claude", "codex", "gemini"], ["chat", "osc-7501"])
        op_pty = self.r.command({"id": "a" * 16, "action": "start", "tool": "gemini", "dir": "demo"}, now=1001)
        op_chat = self.r.command({"id": "b" * 16, "action": "start", "tool": "claude", "dir": "demo", "form": "chat"}, now=1001)
        op_codex = self.r.command({"id": "c" * 16, "action": "start", "tool": "codex", "dir": "demo", "form": "chat"}, now=1001)
        self.r.agent({
            "info": {"instance": "a" * 32, "enabled": True, "workspaces": ["demo"], "tools": ["claude", "codex", "gemini"], "features": ["chat", "osc-7501"]},
            "terminals": [
                {"id": op_pty["terminal"], "state": "running", "status": "confirm", "stale": False, "cols": 80, "rows": 24},
                {"id": op_chat["terminal"], "state": "running", "status": "busy", "working_mode": "monitoring", "outcome": "done", "cols": 80, "rows": 24},
                {"id": op_codex["terminal"], "state": "running", "status": "busy", "working_mode": "compacting", "cols": 80, "rows": 24},
            ],
            "sessions": [],
        }, now=1002)
        view = self.r.overview(now=1002)
        by_id = {t["id"]: t for t in view["terminals"]}
        self.assertEqual(by_id[op_pty["terminal"]]["status"], "confirm")
        self.assertEqual(by_id[op_pty["terminal"]]["phase"], "confirm")
        self.assertEqual(by_id[op_chat["terminal"]]["working_mode"], "monitoring")
        self.assertEqual(by_id[op_chat["terminal"]]["outcome"], "done")
        self.assertEqual(by_id[op_codex["terminal"]]["working_mode"], "compacting")

    def test_multi_tool_session_ids_and_takeover_in_relay(self):
        cases = [
            ("opencode", "ses_0123456789abcdef"),
            ("gemini", "gem-session-42"),
            ("copilot", "copilot-sess-01"),
            ("pi", "pi-sess-99"),
            ("qoder", "11111111-2222-3333-4444-555555555555"),
            ("cursor", "cur-sess-77"),
            ("cline", "1700000000123_abcd12"),
            ("kiro", "sess_11111111-2222-3333-4444-555555555555"),
        ]
        for tool, sid in cases:
            self.assertTrue(relay_mod.session_id_ok(tool, sid), f"{tool}:{sid}")
            self.assertFalse(relay_mod.session_id_ok(tool, "../escape"), f"reject traversal {tool}")

        all_tools = [t for t, _ in cases]
        feats = ["chat", "end", "peek"] + list(relay_mod.CHAT_FEATURES.values())
        self.r.agent({
            "info": {"instance": "a" * 32, "enabled": True, "workspaces": ["demo"], "tools": all_tools, "features": feats},
            "terminals": [],
            "sessions": [
                {"id": sid, "tool": tool, "dir": "demo", "title": f"{tool} task", "updated": 1700000000000 + i,
                 "live": True, "can_takeover": True, "ownership_known": True, "host": "cli", "origin": "Orca"}
                for i, (tool, sid) in enumerate(cases)
            ],
        }, now=1000)

        listed = {(s["tool"], s["id"]): s for s in self.r.overview(now=1001)["sessions"]}
        for tool, sid in cases:
            self.assertIn((tool, sid), listed)
            self.assertTrue(listed[(tool, sid)]["can_takeover"])
            self.assertEqual(listed[(tool, sid)]["origin"], "Orca")

        # Non-takeover start on live session is refused; takeover=True succeeds for every tool
        for idx, (tool, sid) in enumerate(cases):
            with self.assertRaises(relay_mod.RemoteError):
                self.r.command({"id": f"e{idx:015x}", "action": "start", "tool": tool, "dir": "demo", "session": sid, "takeover": False}, now=1002)
            started = self.r.command({"id": f"f{idx:015x}", "action": "start", "tool": tool, "dir": "demo", "session": sid, "takeover": True}, now=1002)
            self.assertEqual(started["state"], "queued", tool)

        # Atomic send-to-takeover (`form="chat"`, `takeover=True`, `text=...`) works for idle external chat sessions
        self.r.agent({
            "info": {"instance": "a" * 32, "enabled": True, "workspaces": ["demo"], "tools": ["agy", "opencode"], "features": ["chat", "chat-agy", "chat-opencode"]},
            "terminals": [],
            "sessions": [
                {"id": "f10723ef-084e-4cc3-82b2-f3f9bf9f7af5", "tool": "agy", "dir": "demo", "title": "LSF task",
                 "updated": 1700000005000, "live": True, "status": "idle", "can_takeover": True, "ownership_known": True, "host": "cli", "origin": "Positron"},
                {"id": "ses_outside0123456789", "tool": "opencode", "dir": "", "folder": "E:\\outside\\proj", "title": "Outside task",
                 "updated": 1700000006000, "live": True, "status": "idle", "can_takeover": True, "ownership_known": True, "host": "cli", "origin": "Orca"},
            ],
        }, now=1010)
        res_agy = self.r.command({
            "id": "a100000000000001", "action": "start", "tool": "agy", "dir": "demo",
            "session": "f10723ef-084e-4cc3-82b2-f3f9bf9f7af5", "form": "chat", "takeover": True, "text": "继续分析",
        }, now=1011)
        self.assertEqual(res_agy["state"], "queued")
        res_oc = self.r.command({
            "id": "a100000000000002", "action": "start", "tool": "opencode", "dir": "",
            "session": "ses_outside0123456789", "form": "chat", "takeover": True, "text": "继续检查",
        }, now=1011)
        self.assertEqual(res_oc["state"], "queued")


class LinuxOsc7501Tests(unittest.TestCase):
    def _load_status_classes(self):
        source = (ROOT / "agent-linux" / "agent.py").read_text(encoding="utf-8")
        start = source.index("OSC7501_QUERY_REPLY =")
        end = source.index("\n\nclass Live:", start)
        ns = {"re": __import__("re"), "base64": base64}
        exec(source[start:end], ns)
        return ns

    def test_scanner_handles_split_probe_and_reports(self):
        ns = self._load_status_classes()
        scanner = ns["Osc7501Scanner"]()

        self.assertFalse(scanner.feed("abc\x1b]75"))
        self.assertTrue(scanner.feed("01;?\x1b\\xyz"))
        msg = base64.b64encode("Approve edit".encode("utf-8")).decode("ascii")
        scanner.feed(f"\x1b]7501;state=blocked:kind=permission:msg={msg}\x1b\\")
        self.assertEqual(scanner.status, "confirm")
        self.assertEqual(scanner.ask, "Approve edit")
        # Child record must not clobber root status
        scanner.feed("\x1b]7501;id=worker1:state=done\x1b\\")
        self.assertEqual(scanner.status, "confirm")
        scanner.feed("\x1b]7501;state=done\x1b\\")
        self.assertEqual(scanner.status, "idle")

    def test_title_scanner_and_status_adjudicator(self):
        ns = self._load_status_classes()
        classify = ns["classify_terminal_title"]
        self.assertEqual(classify("\u2726 Gemini CLI"), "busy")
        self.assertEqual(classify("\u270b Gemini CLI"), "confirm")
        self.assertEqual(classify("\u25c7 Gemini CLI"), "idle")
        self.assertEqual(classify("\u280b Claude Code"), "busy")
        self.assertEqual(classify("\u25d2 Claude Code"), "busy")
        self.assertEqual(classify("\u2733 Claude Code"), "idle")
        self.assertEqual(classify("~/reworking/permission-check"), "")

        tscan = ns["TerminalTitleScanner"]()
        self.assertFalse(tscan.feed("plain text"))
        self.assertTrue(tscan.feed("\x1b]0;\u280b Working\x07"))
        self.assertEqual(tscan.status, "busy")

        adj = ns["StatusAdjudicator"]("agy")
        adj.observe_hook("busy", 1000)
        adj.observe_osc7501("confirm", "Approve", 1500)
        res = adj.resolve(1500)
        self.assertEqual((res["status"], res["source"], res["ask"], res["stale"]), ("confirm", "osc7501", "Approve", False))

        adj2 = ns["StatusAdjudicator"]("codex")
        adj2.observe_osc7501("busy", "", 1000)
        adj2.observe_hook("idle", 2000)
        self.assertEqual(adj2.resolve(2000 + ns["HOOK_SILENCE_FALLBACK_MS"] + 1000)["status"], "idle")

        adj3 = ns["StatusAdjudicator"]("gemini")
        adj3.observe_title("busy", 1000)
        self.assertTrue(adj3.resolve(1000 + ns["STATUS_STALE_AFTER_MS"] + 1)["stale"])


if __name__ == "__main__":
    unittest.main()
