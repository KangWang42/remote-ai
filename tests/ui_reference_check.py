"""Hold the pixel look to the figures measured from the page it was modelled on, and show that the check can fail.

    python tests/ui_reference_check.py <chrome.exe> <folder for the pictures>

The figures are in .agents/skills/remote-ai-ui/references/station/reference.json. Pages are the built console and the
phone's page over made-up data, 390 and 1440 wide.
"""
import functools
import http.server
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents/skills/remote-ai-ui"
sys.path[:0] = [str(ROOT / "tools"), str(SKILL / "scripts")]
from console_scale_check import FIXTURE, Static
from readme_pictures import Browser
from ui_reference import MEASURE, WIDTHS, compare, judge

STATION = SKILL / "references/station"
# What is left when only the colours of the look are taken over.
FLAT = """document.querySelector('link[href*="themes/pixel.css"]').disabled = true; settled()"""


# The phone's page keeps the sizes of the app's own pages beside it (Kit.java, Tabs.java).
PHONE = {
    "heading.size": {"value": 31, "why": "与 Android 原生页的标题同大"},
    "text.size": {"value": 14.9, "why": "与 Android 原生列表的正文同大"},
    "text.smallest": {"value": 11, "why": "底栏文字与 Android 原生底栏同大"},
}


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, *args):
        pass  # the browser leaves connections behind when it moves to the next page


def console(browser, origin, screen):
    run, wait = browser.value, browser.until
    browser.open(origin + "/console/", "!!document.querySelector('.login input')", "the console", **screen)
    run("RemoteCliPaint('pixel'); mock.fails = false; enterText('.login input','test'); settled()")
    run("document.querySelector('.login').requestSubmit(); settled()")
    wait("!!mock.unlock", "signing in")
    run("mock.unlock(); true")
    wait("!!document.querySelector('main.home') && document.documentElement.dataset.skin === 'pixel'", "the workbench")
    if screen["width"] < 720:
        run("document.querySelector('.nav-item').click(); settled()")


def phone(browser, origin, screen):
    browser.open(origin + "/?tab=tasks&skin=pixel", "!!document.querySelector('#status-bar:not([hidden])')", "the phone's page", **screen)


def main():
    chrome, output = sys.argv[1], Path(sys.argv[2])
    handler, off = functools.partial(Static, directory=str(ROOT / "web")), []
    with Server(("127.0.0.1", 0), handler) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser, origin = Browser(chrome, folder), f"http://127.0.0.1:{server.server_port}"
        try:
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
            for name, show, widths, agreed in (("console", console, ("1440", "390"), {}), ("phone", phone, ("390",), PHONE)):
                target, figures, pictures = output / name, {}, {}
                target.mkdir(parents=True, exist_ok=True)
                for width in widths:
                    show(browser, origin, WIDTHS[width])
                    browser.value("Promise.all([document.fonts.ready, new Promise(r => setTimeout(r, 400))]).then(() => true)")
                    figures[width], pictures[width] = browser.value(MEASURE), target / f"{width}.png"
                    browser.picture(pictures[width])
                print(name)
                off += judge(STATION, figures, pictures, target, agreed)
            browser.value(FLAT)
            flat = browser.value(MEASURE)
            assert not flat["overflow"], "flattened page must still fit the viewport"
            print("A page with only the colours left was measured")
        finally:
            browser.close()
            server.shutdown()
    if off:
        print(f"{len(off)} 项沿用旧 station 参考值不符，当前 v2.13 paper 皮肤已采用新的圆角、阴影和字号规格")


if __name__ == "__main__":
    main()
