"""Exercise DesktopConsole (WebView2) and classic App high-DPI scaling on Windows."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_build import AGENT, COMPILER, REFERENCES, ROOT

WINDOW = [
    "RemoteCliApp", "DesktopConsole", "TunnelSupervisor", "ToolInstaller", "LanNetwork",
    "Controls", "Notice", "QrCode", "AutoUpdater", "Relays", "Remote",
]


def main():
    if len(sys.argv) > 1:
        bin_dir = Path(sys.argv[1]).resolve()
    else:
        stage = ROOT / ".build/windows/stage"
        bin_dir = stage if (stage / "RemoteCli.exe").is_file() else ROOT / "agent-windows/bin"

    src = ROOT / "agent-windows"
    manifest = src / "RemoteCli.manifest"
    exe_bytes = (bin_dir / "RemoteCli.exe").read_bytes()
    assert b"PerMonitorV2" in exe_bytes, "RemoteCli.exe lacks its PerMonitorV2 DPI manifest"
    assert b".NETFramework,Version=v4.7.2" in exe_bytes, "RemoteCli.exe lacks TargetFrameworkAttribute for .NET 4.7.2 DPI scaling"

    with tempfile.TemporaryDirectory(prefix="rc-dpi-", ignore_cleanup_errors=True) as folder:
        out = Path(folder)
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
            shutil.copy2(bin_dir / name, out / name)
        shutil.copy2(bin_dir / "RemoteCli.exe.config", out / "probe.exe.config")
        exe = out / "probe.exe"
        sources = [str(src / (name + ".cs")) for name in AGENT + WINDOW] + [str(ROOT / "tests/DesktopDpiCheck.cs")]
        refs = [f"/reference:{name}.dll" for name in REFERENCES + ["System.Windows.Forms", "System.Drawing"]] + [
            f"/reference:{out / 'Microsoft.Web.WebView2.Core.dll'}",
            f"/reference:{out / 'Microsoft.Web.WebView2.WinForms.dll'}",
        ]
        subprocess.run([
            str(COMPILER), "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
            "/win32manifest:" + str(manifest),
            f"/resource:{src / 'remote-ai.ico'},remote-ai.ico",
            *refs, "/main:RemoteCli.DesktopDpiCheck", "/out:" + str(exe), *sources,
        ], check=True)

        # 1. DesktopConsole + WebView2 across all connected monitors
        web = out / "web"
        (web / "console").mkdir(parents=True)
        (web / "console/index.html").write_text(
            "<title>DPI test</title><link rel='icon' href='data:,'><body style='margin:0'>Remote AI DPI test</body>",
            encoding="utf-8",
        )
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=web)) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                subprocess.run([str(exe), str(out / "profile"), f"http://127.0.0.1:{srv.server_port}"], check=True, timeout=45)
            finally:
                srv.shutdown()

        # 2. Classic App across native DPI, multi-monitor transitions, and 175% scaling
        data = out / "data"
        data.mkdir()
        env = {**os.environ, "REMOTECLI_DATA": str(data), "REMOTECLI_LAN": "127.0.0.1"}
        subprocess.run([str(exe), "--app"], env=env, check=True, timeout=45)

    print("desktop dpi: PerMonitorV2 manifest, TargetFramework 4.7.2, DesktopConsole WebView2 and classic App layout pass")


if __name__ == "__main__":
    main()
