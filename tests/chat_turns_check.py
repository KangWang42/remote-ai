"""Compile and run the check of when a conversation the phone runs tells that its turn is over (tests/ChatTurnsCheck.cs),
with the tools played by tests/chat_standin.py.

    python tests/chat_turns_check.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

with tempfile.TemporaryDirectory(prefix="remote-ai-turns-") as folder:
    root = Path(folder)
    exe = root / "check.exe"
    compile_check("ChatTurnsCheck", exe, [ROOT / "tests" / "ChatTurnsCheck.cs"])
    runs = []
    for tool, *more in (("claude",), ("codex", "subagents", "own"), ("codex", "subagents", "shared"), ("codex", "closing"), ("codex", "routes"), ("codex", "late"),
                        *(("codex", "unanswered", how, where) for how in ("exits", "stop") for where in ("own", "shared"))):
        launcher = root / (tool + ".cmd")
        # Parallel cases share the launcher. Never truncate it while another case is starting.
        if not launcher.exists():
            launcher.write_text('@"%s" "%s" %s %%*\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py", tool), encoding="mbcs")
        work = root / "-".join(("work", tool, *more))
        work.mkdir()
        if not more:        # it times how soon a program ends: nothing else runs beside it
            subprocess.run([str(exe), tool, str(launcher), str(work)], check=True, timeout=60)
            continue
        runs.append(subprocess.Popen([str(exe), tool + "-" + more[0], str(launcher), str(work), *more[1:]]))
    try:
        codes = [run.wait(timeout=120) for run in runs]
    finally:
        for run in runs:
            if run.poll() is None:
                run.kill()
    if any(codes):
        sys.exit("chat_turns_check failed: %s" % codes)
