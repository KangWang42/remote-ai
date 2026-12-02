"""Verifies that hidden / desktop-console launch never leaks a second Win32-visible legacy App window."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from agent_build import AGENT, COMPILER, REFERENCES, ROOT

WINDOW = ["RemoteCliApp", "DesktopConsole", "TunnelSupervisor", "ToolInstaller", "LanNetwork", "Controls", "Notice", "QrCode", "AutoUpdater", "Relays", "Remote"]


def main():
    bin_dir = ROOT / "agent-windows" / "bin"
    with tempfile.TemporaryDirectory(prefix="rc-win-", ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
            shutil.copy2(bin_dir / name, out / name)
        shutil.copy2(ROOT / "agent-windows" / "RemoteCli.exe.config", out / "check.exe.config")
        exe = out / "check.exe"
        sources = [str(ROOT / "agent-windows" / (name + ".cs")) for name in AGENT + WINDOW] + [str(ROOT / "tests" / "DesktopWindowCheck.cs")]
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
    print("desktop window: hidden launch stays Win32-invisible and Reveal restores it; desktop console launch shows only DesktopConsole")


if __name__ == "__main__":
    main()
