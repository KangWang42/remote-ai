"""Compile and run the check of conversations that the tools' hooks tell of: made-up events are handed to the real
hook program (build the agent first), and the tools' settings are written in a temporary folder only.

    python tests/reach_check.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import agent_build

ROOT = agent_build.ROOT
with tempfile.TemporaryDirectory(prefix="remote-cli-reach-") as folder:
    exe = Path(folder) / "check.exe"
    agent_build.compile_check("ReachCheck", exe, [ROOT / "tests/ReachCheck.cs"])
    program = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "agent-windows/bin"
    subprocess.run([str(exe), str(program.resolve() / "RemoteCliAgent.exe")], check=True, timeout=120)
