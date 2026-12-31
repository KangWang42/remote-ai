"""Compile and run the check of the tasks a conversation gives out (tests/DelegationsCheck.cs).

    python tests/delegations_check.py
"""
import subprocess
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

protocol = (ROOT / "docs/PROTOCOL.md").read_text(encoding="utf-8").split("#### Tasks a conversation gives out", 1)[1]
assert "files?, references?, after?" in protocol and "`references` is an optional array of read-only project-relative file paths" in protocol

with tempfile.TemporaryDirectory(prefix="remote-ai-delegations-") as folder:
    exe = Path(folder) / "check.exe"
    compile_check("DelegationsCheck", exe, [ROOT / "tests" / "DelegationsCheck.cs"])
    subprocess.run([str(exe)], check=True, timeout=60)
