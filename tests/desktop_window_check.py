"""Verifies that hidden / desktop-console launch never leaks a second Win32-visible legacy App window."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from agent_build import AGENT, COMPILER, REFERENCES, ROOT

sys.path.insert(0, str(ROOT / "relay"))
import server

WINDOW = ["RemoteCliApp", "DesktopConsole", "TunnelSupervisor", "ToolInstaller", "LanNetwork", "Controls", "Notice", "QrCode", "AutoUpdater", "Relays", "Remote"]


def check_idle(exe, out):
    with server.make_server("127.0.0.1", 0, out / "relay", ROOT / "web", password="desktop-test-only") as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            info = dict(instance="1" * 32, enabled=True, tools=["claude"], features=["chat"], workspaces=["demo"])
            terminal = dict(id="a" * 32, tool="claude", dir="demo", form="chat", state="running",
                            created=int(time.time() * 1000), phase="idle", status="idle")
            srv.space.relay.agent(dict(info=info, terminals=[terminal]))
            env = {**os.environ, "REMOTECLI_DATA": str(out / "data-idle")}
            origin = "http://127.0.0.1:%d" % srv.server_port
            tickets = "\n".join(srv.tickets.make() for _ in range(2)) + "\n"
            subprocess.run([str(exe), "idle", origin, terminal["id"]], env=env, input=tickets.encode(), check=True, timeout=55)
            assert not srv.tickets.until, "both navigations must redeem their own ticket"
        finally:
            srv.shutdown()


def main():
    stage = ROOT / ".build/windows/stage"
    bin_dir = stage if (stage / "RemoteCli.exe").is_file() else ROOT / "agent-windows" / "bin"
    with tempfile.TemporaryDirectory(prefix="rc-win-", ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
            shutil.copy2(bin_dir / name, out / name)
        shutil.copy2(ROOT / "agent-windows" / "RemoteCli.exe.config", out / "check.exe.config")
        exe = out / "check.exe"
        sources = [str(ROOT / "agent-windows" / (name + ".cs")) for name in AGENT + WINDOW]
        sources.extend(str(ROOT / "tests" / name) for name in ("DesktopWindowCheck.cs", "DesktopIdleCheck.cs"))
        refs = [f"/reference:{name}.dll" for name in REFERENCES + ["System.Windows.Forms", "System.Drawing"]] + [
            f"/reference:{out / 'Microsoft.Web.WebView2.Core.dll'}",
            f"/reference:{out / 'Microsoft.Web.WebView2.WinForms.dll'}",
        ]
        subprocess.run([
            str(COMPILER), "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
            f"/resource:{ROOT / 'agent-windows' / 'remote-ai.ico'},remote-ai.ico",
            *refs, "/main:RemoteCli.DesktopWindowCheck", f"/out:{exe}", *sources,
        ], check=True)
        for mode in ("hidden", "console"):
            data = out / ("data-" + mode)
            data.mkdir()
            env = {**os.environ, "REMOTECLI_DATA": str(data)}
            subprocess.run([str(exe), mode], env=env, check=True, timeout=30)
        check_idle(exe, out)
    print("desktop window: hidden launch stays Win32-invisible and Reveal restores it; desktop console launch shows only DesktopConsole")


if __name__ == "__main__":
    main()
