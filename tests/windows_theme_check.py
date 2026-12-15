"""Run the Windows UI twice with an isolated pre-upgrade profile."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageColor


def main():
    exe = Path(sys.argv[1]).resolve() / "RemoteCli.exe"
    with tempfile.TemporaryDirectory() as folder:
        profile = Path(folder)
        settings = profile / "config.json"
        old = {"Skin": "paper", "RemoteEnabled": False, "Port": 18721}
        for expected, background in (("pixel", "#f6eedc"), ("night", "#1a1b26")):
            settings.write_text(json.dumps(old), encoding="utf-8")
            picture = profile / f"{expected}.png"
            subprocess.run([exe, "--screenshot", picture], cwd=exe.parent,
                           env=dict(os.environ, REMOTECLI_DATA=folder), check=True, timeout=30)
            old = json.loads(settings.read_text(encoding="utf-8-sig"))
            assert old["Skin"] == expected and old["PixelThemeApplied"] is True
            assert old["Port"] == 18721 and old["RemoteEnabled"] is False
            with Image.open(picture) as image:
                counts = {rgb: n for n, rgb in image.convert("RGB").getcolors(65536)}
                assert counts.get(ImageColor.getrgb(background), 0) > 1000, expected
            old["Skin"] = "night"
    print("Windows upgrade and restart preserved the selected theme and connection settings.")


if __name__ == "__main__":
    main()
