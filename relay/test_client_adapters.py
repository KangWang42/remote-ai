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


class LinuxOsc7501Tests(unittest.TestCase):
    def test_scanner_handles_split_probe_and_reports(self):
        source = (ROOT / "agent-linux" / "agent.py").read_text(encoding="utf-8")
        start = source.index("OSC7501_QUERY_REPLY =")
        end = source.index("\n\nclass Live:", start)
        ns = {"re": __import__("re"), "base64": base64}
        exec(source[start:end], ns)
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


if __name__ == "__main__":
    unittest.main()
