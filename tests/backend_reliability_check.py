"""Compile and run BackendReliabilityCheck covering RelayLink FIFO dedupe & backoff,
Quotas retry backoff & atomic write cleanup, aged-out Schedule/Chain editing,
and Teams single-save End() persistence.

    python tests/backend_reliability_check.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_build  # noqa: E402


def main():
    with tempfile.TemporaryDirectory(prefix="remote-ai-backend-rel-") as tmp:
        exe = Path(tmp) / "check.exe"
        agent_build.compile_check("BackendReliabilityCheck", str(exe), [ROOT / "tests/BackendReliabilityCheck.cs"])
        subprocess.run([str(exe), tmp], check=True, timeout=60)


if __name__ == "__main__":
    main()
