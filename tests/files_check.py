"""The file pages, end to end, with an isolated relay and agent and a made-up project: what a folder lists, that a
file comes back whole, and that nothing outside the project can be reached. With a browser it also takes a picture
of the folder and of every kind of file. Build the agent first.

    python tests/files_check.py [chrome.exe <folder for the pictures> [<agent folder>]]

The Word, Excel, PowerPoint and PDF samples are made with python-docx, openpyxl, python-pptx and reportlab when
they are installed; without them those kinds are left out.
"""
import base64
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ws_client import Socket

ROOT = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("RCLI_TEST_PORT", "8737"))
password = "test-" + secrets.token_hex(8)

PYTHON = '''"""Relative risk with a confidence interval."""
import math


def relative_risk(a, b, c, d, level=0.95):
    # a, b: exposed with and without the outcome; c, d: unexposed
    risk = (a / (a + b)) / (c / (c + d))
    se = math.sqrt(1 / a - 1 / (a + b) + 1 / c - 1 / (c + d))
    z = 1.959964 if level == 0.95 else 2.575829
    return risk, risk * math.exp(-z * se), risk * math.exp(z * se)


print("RR = %.2f (%.2f, %.2f)" % relative_risk(30, 70, 15, 85))
'''
MARKDOWN = '''---
title: 分析说明
date: 2026-10-09
---

# 队列研究分析说明

本项目比较 **暴露组** 与 *非暴露组* 的结局发生率，脚本见 [analysis.py](analysis.py)。

## 主要结果

| 分组 | 人数 | 事件数 | 发生率 |
| --- | ---: | ---: | ---: |
| 暴露组 | 100 | 30 | 30.0% |
| 非暴露组 | 100 | 15 | 15.0% |

> 相对危险度 RR = 2.00（95% CI 1.15–3.48）。

```r
fit <- glm(event ~ exposed + age, family = binomial, data = cohort)
summary(fit)
```

- [x] 数据清洗
- [ ] 敏感性分析

![趋势图](figures/trend.png)
'''
NOTEBOOK = {"cells": [
    {"cell_type": "markdown", "metadata": {}, "source": ["## 描述统计\n", "先看年龄的分布。"]},
    {"cell_type": "code", "execution_count": 1, "metadata": {}, "source": ["import statistics\n", "ages = [34, 41, 29, 52, 47]\n", "statistics.mean(ages)"],
     "outputs": [{"output_type": "execute_result", "data": {"text/plain": ["40.6"]}, "execution_count": 1, "metadata": {}}]}],
    "metadata": {"language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}


def picture(path):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (640, 360), "#f4f6fb")
    draw = ImageDraw.Draw(image)
    points = [(40 + n * 56, 300 - int(180 * (0.2 + 0.07 * n + 0.05 * ((n * 7) % 3)))) for n in range(11)]
    draw.line([(40, 310), (610, 310)], fill="#9aa3b5", width=2)
    draw.line(points, fill="#2f6fe4", width=5)
    for x, y in points:
        draw.ellipse([x - 6, y - 6, x + 6, y + 6], fill="#2f6fe4")
    image.save(path)


def samples(project):
    """Fills the project; returns the files that were made, by the kind of view they should get."""
    made = {}
    (project / "figures").mkdir()
    (project / "data").mkdir()
    (project / ".git").mkdir()
    (project / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (project / "analysis.py").write_text(PYTHON, encoding="utf-8")
    (project / "README.md").write_text(MARKDOWN, encoding="utf-8")
    (project / "explore.ipynb").write_text(json.dumps(NOTEBOOK), encoding="utf-8")
    (project / "data" / "cohort.csv").write_bytes("编号,分组,年龄,结局\n1,暴露组,34,1\n2,非暴露组,41,0\n3,暴露组,52,1\n".encode("gbk"))
    (project / "model.bin").write_bytes(bytes(range(256)) * 8)
    (project / "notes").write_text("没有后缀的文本文件\n第二行\n", encoding="utf-8")
    (project / "big.log").write_bytes(b"0123456789abcdef" * 150_000)          # 2.4 MB: more than one piece
    (project / "bundle.zip").write_bytes(os.urandom(1_600_000))               # not shown, only saved: three pieces
    made.update(code="analysis.py", markdown="README.md", notebook="explore.ipynb", sheet_csv="data/cohort.csv", unknown="model.bin")
    try:
        picture(project / "figures" / "trend.png")
        made["image"] = "figures/trend.png"
    except ImportError:
        pass
    try:
        import docx
        document = docx.Document()
        document.add_heading("研究方案摘要", 1)
        document.add_paragraph("本研究为回顾性队列研究，纳入 2020 年至 2024 年就诊的成年患者，主要结局为 30 天内再入院。")
        document.add_heading("统计分析", 2)
        document.add_paragraph("采用 Cox 比例风险模型估计风险比及其 95% 置信区间。", style="List Bullet")
        table = document.add_table(rows=3, cols=3)
        table.style = "Table Grid"
        for r, row in enumerate([("变量", "暴露组", "非暴露组"), ("年龄（岁）", "52.3", "51.8"), ("女性（%）", "46.0", "44.5")]):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        document.save(project / "方案.docx")
        made["word"] = "方案.docx"
    except ImportError:
        pass
    try:
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "基线"
        for row in [("变量", "暴露组", "非暴露组", "P 值"), ("年龄", 52.3, 51.8, 0.412), ("BMI", 24.6, 24.1, 0.087), ("吸烟", 0.31, 0.27, 0.203)]:
            sheet.append(row)
        other = book.create_sheet("结局")
        other.append(("分组", "事件数", "人数"))
        other.append(("暴露组", 30, 100))
        book.save(project / "data" / "结果.xlsx")
        made["sheet"] = "data/结果.xlsx"
    except ImportError:
        pass
    try:
        import pptx
        deck = pptx.Presentation()
        first = deck.slides.add_slide(deck.slide_layouts[0])
        first.shapes.title.text = "组会汇报"
        first.placeholders[1].text = "队列研究的初步结果"
        second = deck.slides.add_slide(deck.slide_layouts[1])
        second.shapes.title.text = "主要发现"
        second.placeholders[1].text = "暴露组发生率 30.0%\n非暴露组发生率 15.0%\n相对危险度 2.00"
        if "image" in made:
            second.shapes.add_picture(str(project / "figures" / "trend.png"), pptx.util.Inches(5), pptx.util.Inches(3), width=pptx.util.Inches(4))
        deck.save(project / "汇报.pptx")
        made["slides"] = "汇报.pptx"
    except ImportError:
        pass
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        page = canvas.Canvas(str(project / "paper.pdf"), pagesize=A4)
        for n in range(3):
            page.setFont("Helvetica-Bold", 20)
            page.drawString(72, 760, "Cohort analysis, page %d" % (n + 1))
            page.setFont("Helvetica", 12)
            for line in range(18):
                page.drawString(72, 720 - line * 22, "Line %d of the report: the relative risk was 2.00 (95%% CI 1.15 to 3.48)." % (line + 1))
            page.showPage()
        page.save()
        made["pdf"] = "paper.pdf"
    except ImportError:
        pass
    return made


def main():
    chrome, out = (sys.argv[1], Path(sys.argv[2])) if len(sys.argv) > 2 else (None, None)
    work = ROOT / "09_backup/workbench/file-transfer"
    work.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory(dir=work)
    data, profile, project, outside = (Path(temp.name) / name for name in ("agent", "profile", "cohort-study", "outside"))
    for folder in (data, project, outside):
        folder.mkdir()
    made = samples(project)
    # RCLI_TEST_DOCX and RCLI_TEST_PPTX put a document of one's own in place of the made-up ones, to see how it is shown.
    for wanted, kind in (("RCLI_TEST_DOCX", "word"), ("RCLI_TEST_PPTX", "slides")):
        if os.environ.get(wanted) and kind in made:
            (project / made[kind]).write_bytes(Path(os.environ[wanted]).read_bytes())
    (outside / "secret.txt").write_text("not part of the project")
    for twin in ("twins/a", "twins/b"):         # two files of one name, for finding a file by its name
        (project / twin).mkdir(parents=True, exist_ok=True)
        (project / twin / "same.txt").write_text(twin)
    linked = subprocess.run(["cmd", "/c", "mklink", "/J", str(project / "link"), str(outside)], capture_output=True).returncode == 0
    (data / "config.json").write_text(json.dumps({"Server": "http://127.0.0.1:%d" % PORT, "RemoteEnabled": True, "RemoteMaxMode": "full", "RemoteDirs": ["cohort-study=%s" % project]}), encoding="utf-8")
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW}
    relay = subprocess.Popen([sys.executable, str(ROOT / "relay" / "server.py"), "--port", str(PORT), "--data", str(Path(temp.name) / "relay")],
                             env=dict(os.environ, RCLI_PASSWORD=password, PYTHONUTF8="1"), stdout=subprocess.DEVNULL, **hidden)
    agent_exe = (Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "agent-windows" / "bin") / "RemoteCliAgent.exe"
    subprocess.run([str(agent_exe), "--set-password", str(data)], input=password.encode(), check=True, **hidden)
    agent = subprocess.Popen([str(agent_exe), "--data", str(data)], env=dict(os.environ, REMOTECLI_REMOVED=str(data / "removed")), **hidden)
    try:
        cookie = {}

        def call(path, payload=None, expect=200):
            connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=40)
            body = None if payload is None else json.dumps(payload).encode()
            connection.request("POST" if body is not None else "GET", path, body=body, headers=dict(cookie, **({"Content-Type": "application/json"} if body is not None else {})))
            reply = connection.getresponse()
            text = reply.read()
            if reply.getheader("Set-Cookie"):
                cookie["Cookie"] = reply.getheader("Set-Cookie").split(";")[0]
            assert reply.status == expect, (path, reply.status, text[:200].decode("utf-8", "replace"))
            return json.loads(text)

        files = lambda action, path="", offset=0, expect=200, folder="cohort-study": call("/api/files", {"id": secrets.token_hex(16), "action": action, "dir": folder, "path": path, "offset": offset}, expect)
        for _ in range(40):
            try:
                call("/api/login", {"password": password})
                break
            except OSError:
                time.sleep(0.5)
        for _ in range(60):
            if call("/api/terminal")["device"]["workspaces"]:
                break
            time.sleep(0.5)
        features = call("/api/terminal")["device"]["features"]
        assert "files" in features
        assert "file-upload" in features
        assert "file-manage" in features
        timings = []
        for _ in range(3):
            started = time.monotonic()
            assert files("file_list")["manage"]
            timings.append(round((time.monotonic() - started) * 1000))
        print("Local file_list (ms):", timings, flush=True)
        def manage(action, path, expect=200, **extra):
            return call("/api/files", dict(id=secrets.token_hex(16), action="file_" + action, dir="cohort-study", path=path, **extra), expect)

        manage("mkdir", "操作")
        manage("copy", "twins", to="操作/副本")
        assert (project / "操作/副本/b/same.txt").read_text() == "twins/b"
        manage("move", "操作/副本", to="操作/改名")
        manage("move", "操作", to="操作/改名/递归", expect=400)
        manage("copy", "twins", to="操作/改名", expect=400)
        manage("recycle", "操作", expect=400)
        if linked:
            for src, dest in (("link", "操作/外部"), ("link/secret.txt", "操作/拒绝"), ("twins", "link/out")):
                manage("copy", src, to=dest, expect=400)
            assert not (outside / "out").exists()
        manage("recycle", "操作", confirmed=True)
        assert (data / "removed/操作/改名/a/same.txt").is_file() and not (project / "操作").exists()
        def upload(action, path, upload_id, expect=200, **extra):
            return call("/api/files", dict(id=secrets.token_hex(16), action="file_upload_" + action, dir="cohort-study", path=path, upload=upload_id, **extra), expect)

        pending = secrets.token_hex(16)
        upload("start", "未完成.txt", pending, size=0)
        config_file = data / "config.json"
        original = config_file.read_text(encoding="utf-8")
        config_file.write_text(json.dumps(dict(json.loads(original), RemoteMaxMode="read")), encoding="utf-8")
        try:
            listing = files("file_list")
            assert listing["manage"] is False and listing["upload"] is False
            assert "只读" in manage("mkdir", "只读", expect=400)["error"]
            assert "只读" in upload("finish", "未完成.txt", pending, expect=400)["error"]
            assert "只读" in upload("start", "只读.txt", secrets.token_hex(16), expect=400, size=1)["error"]
            assert not (project / "未完成.txt").exists() and not list(project.glob(".remoteai-upload-*"))
            assert not (project / "只读").exists()
        finally:
            config_file.write_text(original, encoding="utf-8")

        contents = os.urandom(1600001)
        upload_id, target = secrets.token_hex(16), "data/手机上传.bin"
        upload("start", target, upload_id, size=len(contents))
        assert not (project / target).exists()
        for at in range(0, len(contents), 737280):
            chunk = contents[at:at + 737280]
            assert upload("chunk", target, upload_id, offset=at, data=base64.b64encode(chunk).decode())["offset"] == at + len(chunk)
        upload("finish", target, upload_id)
        assert (project / target).read_bytes() == contents
        assert "同名" in upload("start", target, secrets.token_hex(16), expect=400, size=1)["error"]
        for path in ("../outside/new.txt", "C:/new.txt", "file:stream", "NUL.txt"):
            upload("start", path, secrets.token_hex(16), expect=400, size=0)
        if linked:
            upload("start", "link/new.txt", secrets.token_hex(16), expect=400, size=0)
            assert not (outside / "new.txt").exists()
        upload_id = secrets.token_hex(16)
        upload("start", "cancelled.bin", upload_id, size=1)
        upload("chunk", "cancelled.bin", upload_id, offset=0, data="YQ==")
        upload("cancel", "cancelled.bin", upload_id)
        assert not (project / "cancelled.bin").exists()
        assert not list(project.rglob(".remoteai-upload-*.tmp"))

        top = files("file_list")
        names = {e["name"]: e for e in top["entries"]}
        assert names["figures"]["dir"] and not names["analysis.py"]["dir"] and names["analysis.py"]["size"] == (project / "analysis.py").stat().st_size, names
        assert names[".git"]["hidden"] and not names["README.md"]["hidden"] and abs(names["README.md"]["modified"] / 1000 - time.time()) < 600
        assert "cohort.csv" in [e["name"] for e in files("file_list", "data")["entries"]]
        # a file larger than one piece arrives whole
        whole, at = b"", 0
        while True:
            piece = files("file_read", "big.log", at)
            whole += base64.b64decode(piece["data"])
            at = len(whole)
            if piece["end"]:
                break
        assert piece["size"] == 2_400_000 and hashlib.sha256(whole).digest() == hashlib.sha256((project / "big.log").read_bytes()).digest()
        assert base64.b64decode(files("file_read", "data/cohort.csv")["data"]).decode("gbk").startswith("编号")
        # nothing outside the project
        for path in ("..", "../outside/secret.txt", "data/../../outside/secret.txt", "C:\\Windows\\win.ini", "\\\\localhost\\c$\\Windows\\win.ini"):
            for action in ("file_list", "file_read"):
                error = files(action, path, expect=400)["error"]
                assert "项目文件夹" in error or "无效" in error or "不存在" in error, (path, error)
        if linked:
            assert "之外" in files("file_list", "link", expect=400)["error"] and "之外" in files("file_read", "link/secret.txt", expect=400)["error"]
        assert "没有这个项目" in files("file_list", folder="other", expect=400)["error"]
        assert "不存在" in files("file_read", "missing.txt", expect=400)["error"]
        # a file named without its folder, as answers name them, is found by that name: nearest first, never outside
        assert "file-find" in features
        assert files("file_find", "cohort.csv") == {"found": ["data/cohort.csv"], "more": False}
        assert files("file_find", "DATA\\Cohort.CSV")["found"] == ["data/cohort.csv"]
        assert files("file_find", "same.txt")["found"] == ["twins/a/same.txt", "twins/b/same.txt"]
        assert files("file_find", "missing.txt")["found"] == [] and files("file_find", "secret.txt")["found"] == []
        for path in ("", "../outside/secret.txt", "a//b.txt"):
            assert "无效" in files("file_find", path, expect=400)["error"], path
        assert "文件夹" in files("file_read", "data", expect=400)["error"] and "不是文件夹" in files("file_list", "analysis.py", expect=400)["error"]
        cookie.clear()
        call("/api/files", {"id": secrets.token_hex(16), "action": "file_list", "dir": "cohort-study", "path": ""}, 401)
        report = {"listed": len(top["entries"]), "pieces_of_big_file": -(-2_400_000 // 737_280), "outside_refused": True, "junction_refused": linked, "samples": sorted(made)}

        if chrome:
            out.mkdir(parents=True, exist_ok=True)
            # The browser is driven in real time: a PDF is drawn by a helper thread that a browser on "virtual time" never runs.
            browser = subprocess.Popen([chrome, "--headless=new", "--enable-unsafe-swiftshader", "--hide-scrollbars", "--no-first-run", "--user-data-dir=" + str(profile),
                                        "--remote-debugging-port=%d" % (PORT + 1), "--remote-allow-origins=*", "--window-size=500,960", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(60):
                    try:
                        connection = http.client.HTTPConnection("127.0.0.1", PORT + 1, timeout=5)
                        connection.request("PUT", "/json/new?about:blank")
                        page = json.loads(connection.getresponse().read())
                        break
                    except (OSError, ValueError):
                        time.sleep(0.5)
                pipe = Socket("http://127.0.0.1:%d" % (PORT + 1), "/devtools/page/" + page["id"], "", 20)
                sent, said = [0], []

                def ask(method, **params):
                    sent[0] += 1
                    pipe.send({"id": sent[0], "method": method, "params": params})
                    while True:
                        message = pipe.receive(30)
                        if message.get("method") == "Runtime.consoleAPICalled" and message["params"]["type"] in ("error", "warning"):
                            said.append(" ".join(str(a.get("value", a.get("description", ""))) for a in message["params"]["args"])[:300])
                        if message.get("method") == "Runtime.exceptionThrown":
                            said.append(str(message["params"]["exceptionDetails"].get("exception", {}).get("description", message["params"]["exceptionDetails"].get("text")))[:300])
                        if message.get("id") == sent[0]:
                            return message.get("result", {})

                ask("Page.enable")
                ask("Runtime.enable")
                ask("Emulation.setDeviceMetricsOverride", width=500, height=960, deviceScaleFactor=1, mobile=True)

                def shot(url, name, ready="true", seconds=20):
                    """Opens the page, waits until `ready` (an expression in the page) holds and nothing is loading, and saves a picture."""
                    del said[:]
                    ask("Page.navigate", url=url)
                    deadline = time.time() + seconds
                    settled = "document.readyState === 'complete' && !!document.getElementById('loading') && document.getElementById('loading').hidden !== false && (%s)" % ready
                    while time.time() < deadline:
                        time.sleep(0.4)
                        if ask("Runtime.evaluate", expression=settled, returnByValue=True).get("result", {}).get("value") is True:
                            break
                    else:
                        raise AssertionError("%s did not finish: %s" % (name, said[:3]))
                    time.sleep(0.6)
                    (out / name).write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                    assert not said, (name, said[:3])        # the page reported a problem of its own

                skin = os.environ.get("RCLI_TEST_SKIN", "")
                base = "http://127.0.0.1:%d" % PORT
                ask("Page.navigate", url=base + "/" + ("?skin=" + skin if skin else "") + "#p=" + password)       # signs in and keeps the skin
                time.sleep(3)
                view = lambda path: base + "/files/?dir=cohort-study" + ("&path=" + quote(path.rsplit("/", 1)[0]) if "/" in path else "") + "&file=" + quote(path.rsplit("/", 1)[-1])
                drawn = {"pdf": "document.querySelectorAll('.sheet-of-paper canvas').length > 0", "image": "!!document.querySelector('.picture img') && document.querySelector('.picture img').naturalWidth > 0",
                         "markdown": "Array.from(document.querySelectorAll('.doc img')).every(i => i.naturalWidth > 0) && !!document.querySelector('.doc h1')",
                         "word": "document.querySelectorAll('.word-looks section.docx table').length > 0", "sheet": "document.querySelectorAll('.grid td').length > 8", "sheet_csv": "document.querySelectorAll('.grid td').length > 8",
                         "slides": "document.querySelectorAll('.slide-looks .pptx-preview-wrapper > *').length >= 2", "notebook": "!!document.querySelector('.notebook .code')", "code": "!!document.querySelector('.code .hljs-keyword')",
                         "unknown": "!!document.querySelector('.unknown')"}
                shot(base + "/?project=cohort-study", "project.png", "!document.getElementById('project').hidden")
                # a link that names a file without its folder opens the one file of that name, or offers the several
                shot(base + "/files/?dir=cohort-study&from=terminal&file=cohort.csv", "found.png", "document.querySelectorAll('.grid td').length > 8")
                assert ask("Runtime.evaluate", expression="location.search", returnByValue=True)["result"]["value"].endswith("&path=data&file=cohort.csv")
                shot(base + "/files/?dir=cohort-study&from=terminal&file=same.txt", "found-several.png", "document.querySelectorAll('#entries li').length === 2")
                assert ask("Runtime.evaluate", expression="[...document.querySelectorAll('#entries .meta')].map(m => m.textContent).join('|')", returnByValue=True)["result"]["value"] == "twins/a|twins/b"
                shot(base + "/files/?dir=cohort-study", "folder.png", "document.querySelectorAll('#entries li').length > 5")
                # No boxed action toolbar: upload lives in header.top, root hides #crumbs, and #entries uses .group.
                folder_chrome = ask("Runtime.evaluate", expression="""(() => {
                  const upload = document.getElementById('upload'), crumbs = document.getElementById('crumbs'), entries = document.getElementById('entries');
                  return {
                    hasActionsBar: !!document.getElementById('file-actions'),
                    uploadInHeader: !!(upload && upload.closest('header.top')),
                    uploadHidden: upload ? upload.hidden : null,
                    uploadIcon: !!(upload && upload.classList.contains('icon')),
                    crumbsHidden: crumbs ? crumbs.hidden : null,
                    groupedEntries: !!(entries && entries.classList.contains('group'))
                  };
                })()""", returnByValue=True)["result"]["value"]
                assert folder_chrome == {"hasActionsBar": False, "uploadInHeader": True, "uploadHidden": False, "uploadIcon": True, "crumbsHidden": True, "groupedEntries": True}, folder_chrome
                # Subfolder shows #crumbs aligned with the main content column.
                shot(base + "/files/?dir=cohort-study&path=data", "subfolder.png", "document.querySelectorAll('#entries li').length >= 1")
                sub_crumbs = ask("Runtime.evaluate", expression="""(() => {
                  const crumbs = document.getElementById('crumbs'), entries = document.getElementById('entries');
                  const first = crumbs.querySelector('button');
                  return {
                    hidden: crumbs.hidden,
                    labels: [...crumbs.querySelectorAll('button')].map(b => b.textContent),
                    padLeft: getComputedStyle(crumbs).paddingLeft,
                    deltaLeft: Math.round(first.getBoundingClientRect().left - entries.getBoundingClientRect().left)
                  };
                })()""", returnByValue=True)["result"]["value"]
                assert sub_crumbs["hidden"] is False and sub_crumbs["labels"] == ["cohort-study", "data"] and sub_crumbs["padLeft"] == "16px" and abs(sub_crumbs["deltaLeft"]) <= 1, sub_crumbs
                shot(base + "/files/?dir=cohort-study", "folder.png", "document.querySelectorAll('#entries li').length > 5")
                # The menu at the top right is a page of the sheet the other pages use (web/ui/sheet.js): how the folder
                # is ordered is one of three, hidden files a switch, and pressing them changes the list behind it.
                def menu(name, expected, sections=None):
                    ask("Runtime.evaluate", expression="document.getElementById('more').click()")
                    until = time.time() + 5
                    while time.time() < until and not ask("Runtime.evaluate", expression="!!document.querySelector('dialog.rs[open] .rs-row')", returnByValue=True)["result"].get("value"):
                        time.sleep(.2)
                    time.sleep(.4)
                    if name:
                        (out / name).write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                    info = ask("Runtime.evaluate", expression="""(() => {
                      const dlg = document.querySelector('dialog.rs[open]');
                      const rows = [...dlg.querySelectorAll('.rs-row')];
                      const lefts = rows.map(r => Math.round(r.querySelector('b').getBoundingClientRect().left));
                      const multiInset = [...dlg.querySelectorAll('.rs-group')].filter(g => g.children.length > 1).every(g => g.classList.contains('inset'));
                      return {
                        shown: [...dlg.querySelectorAll('.rs-row b, .rs-seg button')].map(n => n.textContent),
                        sections: [...dlg.querySelectorAll('.rs-label')].map(n => n.textContent),
                        allIcons: rows.every(r => !!r.querySelector('.rs-glyph')),
                        alignSpan: lefts.length ? Math.max(...lefts) - Math.min(...lefts) : 0,
                        multiInset
                      };
                    })()""", returnByValue=True)["result"]["value"]
                    assert info["shown"] == expected, info
                    if sections is not None:
                        assert info["sections"] == sections, info
                    assert info["allIcons"] and info["alignSpan"] <= 1 and info["multiInset"], info
                    assert not ask("Runtime.evaluate", expression="!!document.querySelector('#sheet, .choice')", returnByValue=True)["result"]["value"]
                ask("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
                menu("folder-menu.png", ["名称", "修改时间", "大小", "显示隐藏的文件", "刷新", "回到项目"], ["排列", "列表", "返回"])
                ask("Emulation.setDeviceMetricsOverride", width=500, height=960, deviceScaleFactor=1, mobile=True)
                ask("Runtime.evaluate", expression="document.querySelector('dialog.rs[open] .rs-seg button[data-value=size]').click()")
                time.sleep(.5)
                assert ask("Runtime.evaluate", expression="localStorage.getItem('rcli-files-sort')", returnByValue=True)["result"]["value"] == "size"
                ask("Runtime.evaluate", expression="document.querySelector('dialog.rs[open] .rs-switch').click()")
                time.sleep(.3)
                assert ask("Runtime.evaluate", expression="document.querySelector('dialog.rs[open] .rs-switch').getAttribute('aria-checked')", returnByValue=True)["result"]["value"] == "true"
                ask("Runtime.evaluate", expression="document.querySelector('dialog.rs[open] .rs-switch').click(); history.back()")
                time.sleep(.8)
                assert ask("Runtime.evaluate", expression="!document.querySelector('dialog.rs[open]') && document.querySelectorAll('#entries li').length > 5", returnByValue=True)["result"]["value"], "the menu closes by the back key and the folder stays"
                ask("Runtime.evaluate", expression="localStorage.removeItem('rcli-files-sort')")
                # A real browser File input, including multiple files and a zero-byte document.
                local = Path(temp.name) / "本地文件.bin"
                local.write_bytes(contents)
                empty = Path(temp.name) / "空文件.txt"
                empty.write_bytes(b"")
                ask("Page.setInterceptFileChooserDialog", enabled=True)
                ask("Runtime.evaluate", expression="document.getElementById('upload').click()")
                document = ask("DOM.getDocument")
                node = ask("DOM.querySelector", nodeId=document["root"]["nodeId"], selector="#upload-input")
                ask("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(local), str(empty)])
                deadline = time.time() + 45
                while time.time() < deadline:
                    status = ask("Runtime.evaluate", expression="document.getElementById('transfer-text').textContent", returnByValue=True).get("result", {}).get("value", "")
                    if status.startswith("已上传"):
                        break
                    time.sleep(.2)
                assert "已上传 2/2" in status, status
                assert not ask("Runtime.evaluate", expression="document.getElementById('transfer').classList.contains('error')", returnByValue=True)["result"]["value"]
                assert (project / local.name).read_bytes() == contents
                assert (project / empty.name).read_bytes() == b""
                geometry = []
                for width in (320, 390, 430, 1440):
                    ask("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=width < 500)
                    time.sleep(.2)
                    metrics = ask("Runtime.evaluate", expression="[innerWidth, document.documentElement.clientWidth, document.documentElement.scrollWidth, document.body.scrollWidth]", returnByValue=True)["result"]["value"]
                    assert metrics[0] == width and max(metrics[2:]) <= metrics[1] + 1, metrics
                    geometry.append(metrics)
                    (out / ("upload-%s.png" % width)).write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                report["upload_viewports"] = geometry
                report["uploaded_bytes"] = len(contents)
                assert not said, said
                # The conflict dialog lets the user skip an item without replacing it.
                ask("Runtime.evaluate", expression="document.getElementById('upload').click()")
                ask("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(local)])
                for _ in range(80):
                    if ask("Runtime.evaluate", expression="!!document.querySelector('.fm-dialog[open]')", returnByValue=True)["result"]["value"]:
                        break
                    time.sleep(.1)
                else:
                    raise AssertionError("Missing duplicate name prompt")
                ask("Runtime.evaluate", expression="document.querySelector('.fm-dialog button').click()")
                deadline = time.time() + 30
                while time.time() < deadline:
                    status = ask("Runtime.evaluate", expression="document.getElementById('transfer-text').textContent", returnByValue=True).get("result", {}).get("value", "")
                    if "同名" in status:
                        break
                    time.sleep(.2)
                assert "同名" in status and (project / local.name).read_bytes() == contents, status
                err_banner = ask("Runtime.evaluate", expression="({err: document.getElementById('transfer').classList.contains('error'), closeVisible: !document.getElementById('transfer-close').hidden, padTop: getComputedStyle(document.getElementById('transfer')).paddingTop, padBottom: getComputedStyle(document.getElementById('transfer')).paddingBottom})", returnByValue=True)["result"]["value"]
                assert err_banner["err"] is True and err_banner["closeVisible"] is True and err_banner["padTop"] == err_banner["padBottom"], err_banner
                (out / "upload-conflict.png").write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                ask("Runtime.evaluate", expression="document.getElementById('transfer-close').click()")
                assert ask("Runtime.evaluate", expression="document.getElementById('transfer').hidden", returnByValue=True)["result"]["value"] is True
                ask("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
                def evaluate(script):
                    response = ask("Runtime.evaluate", expression=script, returnByValue=True)
                    assert "exceptionDetails" not in response, response.get("exceptionDetails")
                    return response["result"].get("value")

                def ready(script):
                    for _ in range(150):
                        if evaluate(script):
                            return
                        time.sleep(.1)
                    raise AssertionError((script, evaluate("document.querySelector('.fm-status').textContent"), said))

                ready("""!!document.querySelector('[data-entry="analysis.py"]')""")
                evaluate("""document.querySelector('[data-entry="analysis.py"] [data-pick]').click()""")
                evaluate("""document.querySelector('[data-entry="big.log"] [data-pick]').click()""")
                assert evaluate("document.querySelectorAll('.fm-picked').length") == 2
                (out / "mobile-select.png").write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                evaluate("document.querySelector('.fm-bar [data-cmd=copy]').click()")
                evaluate("""document.querySelector('[data-entry="data"] [data-open]').click()""")
                ready("""!!document.querySelector('[data-entry="cohort.csv"]')""")
                evaluate("document.querySelector('.fm-bar [data-cmd=paste]').click()")
                ready("document.querySelectorAll('[data-entry]').length >= 3 && document.querySelector('.fm-status').textContent.includes('已复制 2/2')")
                for name in ("analysis.py", "big.log"):
                    assert (project / "data" / name).read_bytes() == (project / name).read_bytes()
                evaluate("""document.querySelector('[data-entry="analysis.py"] [data-pick]').click()""")
                evaluate("document.querySelector('.fm-bar [data-cmd=cut]').click()")
                evaluate("document.querySelector('#crumbs button').click()")
                ready("""!!document.querySelector('[data-entry="twins"]')""")
                evaluate("document.querySelector('.fm-bar [data-cmd=paste]').click()")
                ready("!!document.querySelector('.fm-dialog[open] input')")
                evaluate("document.querySelector('.fm-dialog input').value='另存.py'; document.querySelector('.fm-dialog button:last-child').click()")
                ready("""!!document.querySelector('[data-entry="另存.py"]')""")
                assert not (project / "data/analysis.py").exists() and (project / "另存.py").read_bytes() == (project / "analysis.py").read_bytes()
                evaluate("""(() => {
                    const dt = new DataTransfer();
                    dt.items.add(new File(['粘贴内容'], '粘贴.txt'));
                    document.querySelector('#folder').dispatchEvent(new ClipboardEvent('paste', {clipboardData:dt, bubbles:true, cancelable:true}));
                })()""")
                ready("""!!document.querySelector('[data-entry="粘贴.txt"]')""")
                assert (project / "粘贴.txt").read_text(encoding="utf-8") == "粘贴内容"
                # Chrome delivers native file and directory handles, not a synthetic list of filenames.
                drop = Path(temp.name) / "拖入"
                (drop / "空目录").mkdir(parents=True)
                (drop / "研究.txt").write_bytes(contents)
                x, y = evaluate("""(() => { const e = document.querySelector('[data-entry="data"]'); e.scrollIntoView({block:'center'});
                    const r = e.getBoundingClientRect(); return [r.x + r.width/2, r.y + r.height/2]; })()""")
                for event in ("dragEnter", "dragOver", "drop"):
                    ask("Input.dispatchDragEvent", type=event, x=x, y=y, data={"items": [], "files": [str(drop)], "dragOperationsMask": 1})
                ready("document.querySelector('#transfer-text').textContent.includes('已上传 1/1 项到 cohort-study/data')")
                assert (project / "data/拖入/空目录").is_dir()
                assert (project / "data/拖入/研究.txt").read_bytes() == contents
                assert not said, said
                for kind, path in sorted(made.items()):
                    shot(view(path), kind + ".png", drawn[kind], seconds=60 if kind in ("word", "slides") else 20)
                # The bar of views (预览 / 源码) stays above the file and takes presses: the dock of the app's own pages
                # (#tabs in app.css) is not it.
                shot(view(made["markdown"]), "markdown.png", drawn["markdown"])
                bar = ask("Runtime.evaluate", expression="(s => [s.position, s.pointerEvents])(getComputedStyle(document.getElementById('views')))", returnByValue=True)["result"]["value"]
                assert bar[0] != "fixed" and bar[1] != "none", bar
                ask("Runtime.evaluate", expression="[...document.querySelectorAll('#views button')].find(b => b.textContent === '源码').click()")
                time.sleep(.6)
                assert ask("Runtime.evaluate", expression="!!document.querySelector('#view .code') && !document.querySelector('#view .doc h1')", returnByValue=True)["result"]["value"], "源码 shows the source"
                shot(view(made["code"]), "code.png", drawn["code"])
                assert ask("Runtime.evaluate", expression="document.getElementById('upload').hidden && !document.getElementById('download')", returnByValue=True)["result"]["value"]
                menu("file-menu.png", ["下载文件", "复制路径", "长行自动换行", "回到项目"], ["文件操作", "阅读", "返回"])
                ask("Runtime.evaluate", expression="history.back()")
                time.sleep(.8)
                # Saving inside the app: the page hands the file to the phone piece by piece. A stand-in for the app
                # collects the pieces; together they must be the file.
                stand_in = ask("Page.addScriptToEvaluateOnNewDocument", source="window.RemoteCliNative = { got: [], saveStart(n) { this.name = n; this.got = []; return ''; }, "
                               "savePiece(d) { this.got.push(d); return ''; }, saveEnd() { this.done = true; return '下载 / RemoteAI'; }, saveCancel() { this.cancelled = true; }, openSaved() {}, chrome() {}, pref() { return ''; }, setPref() {} };")
                # Previewable file saves through the sheet menu ("保存到手机").
                shot(view(made["code"]), "code-native.png", drawn["code"])
                menu(None, ["保存到手机", "复制路径", "长行自动换行", "回到项目"], ["文件操作", "阅读", "返回"])
                ask("Runtime.evaluate", expression="document.getElementById('menu-download').click()")
                deadline = time.time() + 20
                while time.time() < deadline and ask("Runtime.evaluate", expression="window.RemoteCliNative.done === true", returnByValue=True).get("result", {}).get("value") is not True:
                    time.sleep(0.2)
                assert ask("Runtime.evaluate", expression="window.RemoteCliNative.name === 'analysis.py' && window.RemoteCliNative.done === true", returnByValue=True)["result"]["value"]
                (out / "code-native.png").unlink()
                # Unpreviewable file keeps only its center save button, with no duplicate download entry in the menu.
                shot(view("bundle.zip"), "save.png", "!!document.querySelector('.unknown button')")
                menu(None, ["复制路径", "回到项目"], ["文件操作", "返回"])
                ask("Runtime.evaluate", expression="history.back()")
                time.sleep(.6)
                ask("Runtime.evaluate", expression="document.querySelector('.unknown button').click()")
                deadline = time.time() + 30
                while time.time() < deadline and ask("Runtime.evaluate", expression="window.RemoteCliNative.done === true", returnByValue=True).get("result", {}).get("value") is not True:
                    time.sleep(0.3)
                digest = ask("Runtime.evaluate", awaitPromise=True, returnByValue=True, expression="(async () => { const n = window.RemoteCliNative, raw = n.got.map(p => atob(p)).join(''), bytes = Uint8Array.from(raw, c => c.charCodeAt(0)); "
                             "const hash = await crypto.subtle.digest('SHA-256', bytes); return n.name + ' ' + n.got.length + ' ' + Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join(''); })()")["result"]["value"]
                assert digest == "bundle.zip 3 " + hashlib.sha256((project / "bundle.zip").read_bytes()).hexdigest(), digest
                time.sleep(0.8)
                assert ask("Runtime.evaluate", expression="(d => !!d && d.innerText.includes('已保存到手机') && d.innerText.includes('下载 / RemoteAI'))(document.querySelector('dialog.rs[open]'))", returnByValue=True)["result"]["value"]
                (out / "save.png").write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                for mode in ("cancel", "changed"):
                    shot(view("bundle.zip"), "download-" + mode + ".png", "!!document.querySelector('.unknown button')")
                    if mode == "changed":
                        ask("Runtime.evaluate", expression="""window.originalFetch = window.fetch;
                            window.fetch = async (...args) => {
                              const response = await originalFetch(...args), payload = args[1] && JSON.parse(args[1].body);
                              if (payload && payload.action === 'file_read' && payload.offset > 0) {
                                const body = await response.json(); body.modified++;
                                return new Response(JSON.stringify(body), {status: 200});
                              }
                              return response;
                            };""")
                    ask("Runtime.evaluate", expression="document.querySelector('.unknown button').click();" + ("document.getElementById('transfer-cancel').click();" if mode == "cancel" else ""))
                    deadline = time.time() + 30
                    while time.time() < deadline:
                        state = ask("Runtime.evaluate", expression="({cancelled: RemoteCliNative.cancelled, done: RemoteCliNative.done, text: document.getElementById('transfer-text').textContent, err: document.getElementById('transfer').classList.contains('error'), closeVisible: !document.getElementById('transfer-close').hidden})", returnByValue=True)["result"]["value"]
                        if state.get("cancelled"):
                            break
                        time.sleep(.2)
                    assert state.get("cancelled") and not state.get("done"), (mode, state)
                    assert ("已取消" if mode == "cancel" else "已变化") in state["text"], state
                    assert state.get("err") is (mode == "changed") and state.get("closeVisible") is True, (mode, state)
                    (out / ("download-" + mode + ".png")).write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
                ask("Page.removeScriptToEvaluateOnNewDocument", identifier=stand_in["identifier"])
                report["saved_in_pieces"] = 3
                pipe.close()
            finally:
                browser.kill()
            report["pictures"] = sorted(p.name for p in out.glob("*.png"))
        print(json.dumps(report, ensure_ascii=False))
    finally:
        agent.kill()
        relay.kill()
        time.sleep(1)
        if linked:
            os.rmdir(project / "link")       # only the junction, never its target
        try:
            temp.cleanup()
        except OSError:
            pass


if __name__ == "__main__":
    main()
