"""The real Antigravity CLI asks Claude Code something that takes longer than its 180-second limit for an MCP call
(tests/AgyConsultLive.cs). Costs a turn of the agy account, and with `real` a long one of the Claude account; not in CI.

    python tests/agy_consult_live.py          # Claude Code played by chat_standin.py, at work for 200 seconds
    python tests/agy_consult_live.py real     # Claude Code itself, reviewing a copy of this program's sources
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_build import ROOT, compile_check

agy = Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / "agy.exe"
real = sys.argv[1:] == ["real"]
# a tool started from within another tool's conversation would take itself for a part of it
env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "REMOTECLI")) and k.upper() not in ("MSYSTEM", "SHELL")}
with tempfile.TemporaryDirectory(prefix="remote-ai-agy-consult-", ignore_cleanup_errors=True) as folder:
    root = Path(folder)
    exe, work, data = root / "check.exe", root / "work", root / "data"
    data.mkdir()
    compile_check("AgyConsultLive", exe, [ROOT / "tests" / "AgyConsultLive.cs"])
    if real:
        shutil.copytree(ROOT / "agent-windows", work, ignore=shutil.ignore_patterns("bin", "obj"))
        claude = shutil.which("claude")
        question = ("请完整通读 Chats.cs、AcpChat.cs、Delegations.cs、Teams.cs、Reach.cs 五个文件（不要只搜索，不要用子代理），逐个文件查找并发与资源释放方面的缺陷，"
                    "每条给出文件、行号和触发条件；最终回答的第一行只写：审查完毕-7319")
        proof = "审查完毕-7319"
    else:
        work.mkdir()
        claude = root / "claude.cmd"
        claude.write_text('@"%s" "%s" claude %%*\r\n' % (sys.executable, ROOT / "tests" / "chat_standin.py"), encoding="mbcs")
        env["STANDIN_PEER_LOG"] = str(root / "peer.jsonl")
        question, proof = "深读 200 秒，锁的边界是否正确", "第 1 轮"
    code = subprocess.run([str(exe), str(agy), str(claude), str(work), str(data), question, proof], env=env, timeout=900).returncode
    if not real:
        log = (root / "peer.jsonl").read_text(encoding="utf-8")
        print(log)
        if '"stopped"' in log or log.count('"asked"') != 1:
            sys.exit("FAIL: asked again, or stopped")
    sys.exit(code)
