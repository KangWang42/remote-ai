"""A question to another AI that takes longer than one call may wait (tests/ConsultationsCheck.cs): it is not stopped,
and its answer is fetched afterwards. The AI asked is played by tests/chat_standin.py.

    python tests/consultations_check.py          # about 30 seconds, with a waiting time of 2 seconds
    python tests/consultations_check.py full     # about 200 seconds, with the released 168 seconds for Antigravity CLI
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

full = sys.argv[1:] == ["full"]
with tempfile.TemporaryDirectory(prefix="remote-ai-consultations-") as folder:
    root = Path(folder)
    exe = root / "check.exe"
    compile_check("ConsultationsCheck", exe, [ROOT / "tests" / "ConsultationsCheck.cs"])
    launcher = root / "claude.cmd"
    launcher.write_text('@"%s" "%s" claude %%*\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py"), encoding="mbcs")
    subprocess.run([str(exe), str(root), str(launcher), *(["240", "195"] if full else ["2", "5"])], check=True, timeout=300)
