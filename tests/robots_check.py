"""Robots that work by themselves at their time (agent-windows/Robots.cs): RobotsCheck.cs, with made-up conversations."""
import subprocess
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

with tempfile.TemporaryDirectory(prefix="remote-ai-robots-") as folder:
    exe = Path(folder) / "check.exe"
    compile_check("RobotsCheck", exe, [ROOT / "tests/RobotsCheck.cs"])
    subprocess.run([str(exe), folder], check=True, timeout=60)
