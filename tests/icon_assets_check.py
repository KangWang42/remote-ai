"""Source-level and binary guard for the shared Remote AI application mark across Android, Windows and Web."""
from pathlib import Path
import json
import re
import struct
import xml.etree.ElementTree as ET

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]

# 1. Shared web favicon and HTML links
svg = ROOT / "web/favicon.svg"
assert svg.is_file(), "web favicon source is required"
svg_text = svg.read_text(encoding="utf-8")
for needle in ("pixel cat", "terminal prompt", "#FF894B", "#47BBA9", "#FFC531", "#FFEDBF"):
    assert needle in svg_text, f"favicon mark is missing {needle}"

for page in (
    ROOT / "web/index.html",
    ROOT / "web/console/index.html",
    ROOT / "web/chat/index.html",
    ROOT / "web/computer/index.html",
    ROOT / "web/files/index.html",
    ROOT / "web/terminal/index.html",
):
    text = page.read_text(encoding="utf-8")
    href = "favicon.svg" if page.parent == ROOT / "web" else "../favicon.svg"
    assert f'type="image/svg+xml" href="{href}"' in text, f"{page} must use the shared favicon"

# 2. Android adaptive launcher & fallback launcher resources
manifest = (ROOT / "android/AndroidManifest.xml").read_text(encoding="utf-8")
assert 'android:icon="@mipmap/ic_launcher"' in manifest, "Android must keep the launcher icon reference"
assert (ROOT / "android/res/mipmap/ic_launcher.xml").is_file(), "Android needs a default launcher resource"
adaptive = (ROOT / "android/res/mipmap-anydpi-v26/ic_launcher.xml").read_text(encoding="utf-8")
assert "@drawable/ic_launcher_background" in adaptive and "@drawable/ic_launcher_foreground" in adaptive, "Android adaptive icon layers missing"
assert "@drawable/ic_launcher_monochrome" in adaptive, "Android adaptive icon must include monochrome layer"

android_bg = (ROOT / "android/res/drawable/ic_launcher_background.xml").read_text(encoding="utf-8")
android_fg = (ROOT / "android/res/drawable/ic_launcher_foreground.xml").read_text(encoding="utf-8")
android_mono = (ROOT / "android/res/drawable/ic_launcher_monochrome.xml").read_text(encoding="utf-8")
assert "#FFFFEDBF" in android_bg
assert all(color in android_fg for color in ("#FFFF894B", "#FF47BBA9", "#FFFFC531", "#FF351731"))
assert 'viewportWidth="108"' in android_mono and "#FFFFFFFF" in android_mono, "Android monochrome layer must be a 108dp vector"
attr = "{http://schemas.android.com/apk/res/android}"
for layer in (android_fg, android_mono):
    group = ET.fromstring(layer).find("group")
    assert group is not None and len(group)
    for path in group:
        runs = re.findall(r"M(\d+),(\d+)h(\d+)v1h-\d+z", path.get(attr + "pathData"))
        assert runs
        for x, y, width in runs:
            for edge_x in (int(x), int(x) + int(width)):
                for edge_y in (int(y), int(y) + 1):
                    dx = edge_x * float(group.get(attr + "scaleX")) + float(group.get(attr + "translateX")) - 54
                    dy = edge_y * float(group.get(attr + "scaleY")) + float(group.get(attr + "translateY")) - 54
                    assert dx * dx + dy * dy <= 33**2, "outside the 66dp adaptive safe circle"

ios = ROOT / "ios/Resources/Assets.xcassets/AppIcon.appiconset"
assert json.loads((ios / "Contents.json").read_text(encoding="utf-8"))["images"][0]["filename"] == "AppIcon-1024.png"
for file, size in ((ios / "AppIcon-1024.png", 1024), (ROOT / "web/apple-touch-icon.png", 180)):
    with Image.open(file) as image:
        assert image.mode == "RGB" and image.size == (size, size)
        assert image.getpixel((0, 0)) == (255, 237, 191)
        assert {(255, 137, 75), (71, 187, 169), (255, 197, 49)} <= {rgb for _, rgb in image.getcolors()}

android_build = (ROOT / "android/build.ps1").read_text(encoding="utf-8")
assert "'.svg'='image/svg+xml'" in android_build, "Android build must register favicon.svg MIME type in web-assets.properties"

# 3. Windows multi-size ICO (DIB for small/medium + PNG for large) and unified runtime/installer references
icon = ROOT / "agent-windows/remote-ai.ico"
raw = icon.read_bytes()
reserved, kind, count = struct.unpack_from("<HHH", raw)
assert (reserved, kind) == (0, 1) and count >= 7, "Windows icon must be a multi-size ICO"
entries = {}
for i in range(count):
    w, h, _, _, _, bpp, sz, off = struct.unpack_from("<BBBBHHII", raw, 6 + i * 16)
    size = w or 256
    chunk = raw[off:off + sz]
    entries[size] = (bpp, chunk[:4] == b"\x89PNG")
for required in (16, 24, 32, 48, 64, 128, 256):
    assert required in entries, f"Windows ICO missing {required}px frame"
for dib_size in (16, 24, 32, 48, 64):
    assert entries[dib_size] == (32, False), f"Windows ICO {dib_size}px frame must be 32-bit DIB for .NET/Win32 compatibility"
assert entries[256] == (32, True), "Windows ICO 256px frame must be PNG-compressed"
with Image.open(icon) as ico:
    for size in entries:
        frame = ico.ico.getimage((size, size))
        assert (255, 197, 49, 255) in {rgba for _, rgba in frame.getcolors()}

build = (ROOT / "agent-windows/build.ps1").read_text(encoding="utf-8")
assert '"/win32icon:$icon"' in build and '"/resource:$icon,remote-ai.ico"' in build, "Windows builds must embed the shared ICO as both Win32 icon and managed resource"

package = (ROOT / "tools/package_windows.py").read_text(encoding="utf-8")
assert '"/win32icon:" + str(icon)' in package and '"/resource:%s,remote-ai.ico"' in package, "Windows installer must embed the shared ICO"

controls = (ROOT / "agent-windows/Controls.cs").read_text(encoding="utf-8")
for token in ('"remote-ai.ico"', "ApplyIcon(Form form)", "TrayIcon()", "0x0080"):
    assert token in controls, f"Controls.cs missing unified icon helper: {token}"

app_cs = (ROOT / "agent-windows/RemoteCliApp.cs").read_text(encoding="utf-8")
assert "Theme.ApplyIcon(this)" in app_cs and "Theme.TrayIcon()" in app_cs and "Theme.ApplyIcon(dialog)" in app_cs, "RemoteCliApp must apply the shared icon to windows and tray"

setup_cs = (ROOT / "agent-windows/Setup.cs").read_text(encoding="utf-8")
assert "Theme.ApplyIcon(form)" in setup_cs, "Installer dialog must apply the shared icon"

tool_installer_cs = (ROOT / "agent-windows/ToolInstaller.cs").read_text(encoding="utf-8")
assert "Theme.ApplyIcon(dialog)" in tool_installer_cs, "ToolInstaller dialog must apply the shared icon"

print("Icon asset checks passed")
