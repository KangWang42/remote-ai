"""Compile and run the check of 分工协作 (a leader that gives work out with the task tools), its conversations played.

    python tests/lead_check.py
"""
import subprocess
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

with tempfile.TemporaryDirectory(prefix="remote-ai-lead-") as folder:
    exe = Path(folder) / "check.exe"
    compile_check("LeadCheck", exe, [ROOT / "tests" / "LeadCheck.cs"])
    subprocess.run([str(exe)], check=True, timeout=60)
