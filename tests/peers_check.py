"""Compile and run the peer AI consultation check (tests/PeersCheck.cs), with the tools played by
tests/chat_standin.py and the MCP bridge served over a real Windows named pipe.

    python tests/peers_check.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check
from made_up import Homes

with tempfile.TemporaryDirectory(prefix="remote-ai-peers-") as folder:
    root = Path(folder)
    exe = root / "check.exe"
    compile_check("PeersCheck", exe, [ROOT / "tests" / "PeersCheck.cs"])
    launchers = {}
    for tool in ("claude", "codex", "agy"):
        launcher = root / (tool + ".cmd")
        launcher.write_text('@"%s" "%s" %s %%*\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py", tool), encoding="mbcs")
        launchers[tool] = str(launcher)
    work = root / "work"
    work.mkdir()
    data = root / "data"
    data.mkdir()
    homes = Homes(folder)
    saved = "0199dddd-eeee-7fff-8000-999999999999"
    homes.codex_saved(work, saved, "已关闭的原对话", 1)
    log = root / "prompts.jsonl"
    subprocess.run([str(exe), str(data), launchers["claude"], launchers["codex"], launchers["agy"], str(work), saved],
                   env=homes.environment(STANDIN_PROMPT_LOG=str(log)), check=True, timeout=120)
    delivered = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [(m["method"], m["session"]) for m in delivered if m["text"] == "【Agent 代理跟进】\n恢复并跟进"] == [("thread/resume", saved)]
