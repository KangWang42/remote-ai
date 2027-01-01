"""Compile and run the check of 分工协作 (a leader that gives work out with the task tools), its conversations played, and of
what its owner allows to be done online (tests/live_grant_cases.json, read by agent-linux/test_live_grant.py too).

    python tests/lead_check.py
"""
import subprocess
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

with tempfile.TemporaryDirectory(prefix="remote-ai-lead-") as folder:
    exe = Path(folder) / "check.exe"
    compile_check("LeadCheck", exe, [ROOT / "tests" / "LeadCheck.cs"])
    subprocess.run([str(exe), str(ROOT / "tests" / "live_grant_cases.json")], check=True, timeout=60)
