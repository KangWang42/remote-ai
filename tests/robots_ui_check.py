"""Robots on the phone page: made from an example, saved as chosen, begun and stopped, read, switched off and removed,
with the real pages and relay and a played computer.

    python tests/robots_ui_check.py <chrome.exe> <evidence directory>
"""
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "relay"))
import readme_pictures as pictures

HOUR = 3600000


def standing(now):
    """Two robots as the computer lists them, and what came of their runs."""
    run = lambda at, state, note, **more: dict({"at": at, "ended": at + 312000, "state": state, "trigger": "time", "tool": "codex", "session": pictures.EXPORT, "terminal": "", "note": note, "times": 1, "result": ""}, **more)
    runs = [run(now - 2 * HOUR, "done", "导出脚本的 2 个用例失败", result="**导出脚本的 2 个用例失败**，都在 `export.py`。\n\n| 用例 | 原因 |\n| --- | --- |\n| 空表 | 没有写表头 |\n| 中文文件名 | 编码不对 |\n\n建议先改第二个。"),
            run(now - 26 * HOUR, "quiet", "没有新情况"), run(now - 50 * HOUR, "failed", "额度已用完"),
            run(now - 74 * HOUR, "skipped", "电脑当时没有运行，已错过", session="", times=2)]
    last = lambda one: {k: v for k, v in one.items() if k != "result"}
    base = {"model": "", "effort": "", "read": False, "quiet": False, "keep": False, "crew": [], "days": [], "on": True, "state": "idle"}
    first = dict(base, id="1" * 32, name="夜间测试", tool="codex", dir="web-shop", text="运行项目的测试。有失败时找出原因，写明涉及的文件和建议的改法。", quiet=True, crew=["agy", "claude"],
                 kind="daily", time="02:00", days=[1, 2, 3, 4, 5], next=now + 9 * HOUR, runs=4, last=last(runs[0]))
    second = dict(base, id="2" * 32, name="文献更新", tool="agy", dir="thesis", text="看看有没有新的相关文献。", kind="every", minutes=240, next=0, on=False, runs=0, last=None)
    return [first, second], {first["id"]: runs}


out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="remote-ai-robots-", ignore_cleanup_errors=True) as temporary:
    played, browser = pictures.Played(temporary), pictures.Browser(sys.argv[1], temporary)
    try:
        value, until = browser.value, browser.until
        played.info["tools"] = ["claude", "codex", "agy", "shell"]
        played.info["features"] += ["chat", "chat-agy", "teams", "teams-models"]
        played.team_models = {"codex": [{"id": "gpt-6.2-astra", "label": "GPT-6.2 Astra", "efforts": ["medium", "high"], "default_effort": "high", "is_default": True}, {"id": "gpt-5.4", "label": "GPT-5.4", "efforts": ["low"]}],
                              "agy": [{"id": "gemini-4-neon", "label": "Gemini 4 Neon", "efforts": ["low", "high"], "default_effort": "high", "is_default": True}]}
        played.robots, played.robot_runs = standing(played.now)
        browser.ask("Page.addScriptToEvaluateOnNewDocument", source="window.__errors=[];addEventListener('error',e=>__errors.push(e.message));addEventListener('unhandledrejection',e=>__errors.push(String(e.reason)));")
        live = "document.querySelector('dialog.rs:not(.closing)')"
        closed = "!" + live
        has = lambda name: "!!" + live + "?.querySelector('#" + name + "')"
        press = lambda name: until("(b => b && !b.disabled && (b.click(), true))(%s?.querySelector('#%s'))" % (live, name), "press " + name)
        words = lambda text: until("(b => b && !b.disabled && (b.click(), true))([...(%s?.querySelectorAll('button') || [])].find(b => b.innerText.trim().startsWith(%s)))" % (live, json.dumps(text)), "press " + text)
        typed = lambda name, text: value("(n=>{n.value=%s;n.dispatchEvent(new Event('input',{bubbles:true}));n.dispatchEvent(new Event('change',{bubbles:true}));})(%s.querySelector('#%s'))" % (json.dumps(text), live, name))
        listed = "document.querySelectorAll('#robots .card:not(.add)').length===%d"
        look = lambda name, width=390: (time.sleep(.35), browser.picture(out / (name + "-" + str(width) + ".png")))
        phone = lambda width: dict(width=width, height=844, deviceScaleFactor=2 if width < 500 else 1, mobile=True)
        page = lambda query, ready, width=390: browser.open(played.origin + "/?tab=together" + query, ready, query or "collaboration", **phone(width))

        # listed with how each stands
        page("", listed % 1)
        first = value("document.querySelector('#robots .card').innerText")
        assert "夜间测试" in first and "工作日 02:00" in first and "下次" in first, first
        look("list")
        paused = "document.querySelector('[data-robot=\\\"%s\\\"]')" % ("2" * 32)
        value("document.querySelector('[data-tab=tasks]').click()")
        until(paused + "?.innerText.includes('已停用')", 'disabled work is paused')

        # The single entry carries timing and the selected example into the detailed form.
        page("&do=robot", "!!document.getElementById('new-example-3')"); look("new")
        value("document.getElementById('new-more').click()"); until(has("robot-text"), "an empty form")
        press("robot-save"); until(live + "?.querySelector('.rs-said')?.textContent === '请写下要做的事'", "what to do is asked for")
        typed("robot-text", "看看依赖有没有更新，列出来")
        assert value(live + ".querySelector('#robot-name').placeholder") == "看看依赖有没有更新", "a name from its words"
        value(live + ".querySelector('.rs-back').click()"); until("!!document.getElementById('new-example-3')", "back at the examples")
        value("document.getElementById('new-example-3').click()")
        until("!!document.getElementById('new-more') && !document.getElementById('new-more').disabled", "example selected")
        value("document.getElementById('new-more').click()")
        until(live + "?.querySelector('#robot-text')?.value.trim().length > 10", "the example fills the form")
        typed("robot-name", "分工完成")
        assert value(live + ".querySelector('#robot-dir').innerText.includes('web-shop')"), 'default workspace selected'
        press("robot-dir"); words("thesis"); until(has("robot-model"), "back at the form")
        words("Antigravity")
        until(live + "?.querySelector('[aria-label=谁来做] [aria-pressed=true]')?.innerText.includes('Antigravity')", 'AI selected')
        value(live + ".querySelectorAll('[aria-label=可以指挥] button').forEach(b=>b.click())")
        until(live + "?.querySelector('.robot-whole')?.textContent.startsWith('每天 09:00，Antigravity CLI 在 thesis 里做，可指挥 ')", "said in a sentence")
        press("robot-model"); words("Gemini 4 Neon"); words("高"); look("model"); press("robot-model-done")
        until(has("robot-time"), "the time"); typed("robot-time", "07:15"); words("工作日")
        until(live + ".querySelector('.robot-whole').textContent.startsWith('工作日 07:15')", "the sentence follows the time")
        look("filled")
        press("robot-save"); until(closed + " && " + (listed % 2), "saved and listed")
        made = played.robots[-1]
        assert (made["name"], made["tool"], made["model"], made["effort"], made["dir"], made["kind"], made["time"], made["days"], made["on"]) == ("分工完成", "agy", "gemini-4-neon", "high", "thesis", "daily", "07:15", [1, 2, 3, 4, 5], True), made
        assert sorted(made["crew"]) == ["claude", "codex"], made

        # one opened by a link: its runs, an answer read whole
        page("&do=robot&item=" + "1" * 32, live + "?.innerText.includes('没有新情况')")
        said = value(live + ".innerText")
        assert "共 2 次" in said and "额度已用完" in said and "可以指挥" in said and "Antigravity CLI" in said, said
        look("detail")
        words("导出脚本的 2 个用例失败")
        until("!!" + live + "?.querySelector('.robot-result table')", "the answer with its table")
        look("result")
        value(live + ".querySelector('.rs-back').click()"); until(has("robot-run"), "back at the robot")

        # begun and stopped by hand
        press("robot-run"); until(has("robot-stop") + " && " + live + ".innerText.includes('正在执行')", "at work")
        look("running")
        press("robot-stop"); until(has("robot-run") + " && " + live + ".innerText.includes('已停止')", "stopped")

        # read only takes away whom it may give work to
        press("robot-edit"); until(has("robot-read"), "its form")
        look("edit"); value(live + ".querySelector('#robot-read .rs-switch').click()")
        until("!" + live + ".innerText.includes('可以指挥')", "nobody to give work to"); press("robot-save")
        until(has("robot-run"), "back at the robot")
        assert played.robots[0]["read"] is True and played.robots[0]["crew"] == [] and played.robots[0]["days"] == [1, 2, 3, 4, 5], played.robots[0]

        # switched off in the list; removed on the second press
        page("", listed % 2)
        value("document.querySelector('#robots .rs-switch').click()")
        until(listed % 1, "switched off")
        assert played.robots[0]["on"] is False
        value("document.querySelector('[data-tab=tasks]').click()")
        until(paused + "?.innerText.includes('已停用')", "paused robot")
        value(paused + ".querySelector('.row-main').click()"); until(has("robot-edit"), "the second"); press("robot-edit")
        until(has("robot-remove"), "its form"); press("robot-remove")
        until(live + "?.querySelector('#robot-remove').innerText.includes('确认删除')", "asked once more"); press("robot-remove")
        until(closed + " && !" + paused, "removed")

        # every width, light and dark
        for width in (320, 390, 1440):
            for name, query, ready in (("list", "", listed % 1), ("form", "&do=robot", "!!document.getElementById('new-more')"), ("detail", "&do=robot&item=" + "1" * 32, has("robot-run"))):
                page(query + ("&skin=night" if width == 320 else "&skin=paper"), ready, width)
                if name == "form":
                    value("document.getElementById('new-more').click()"); until(has("robot-text"), "full schedule form")
                time.sleep(.3)
                metrics = value("""(() => { const p=document.documentElement, f=document.querySelector('dialog.rs[open] .rs-body'), ids=[...document.querySelectorAll('[id]')].map(n=>n.id);
                  return {scroll:Math.max(p.scrollWidth, document.body.scrollWidth), sheet:f ? f.scrollWidth - f.clientWidth : 0, duplicates:ids.filter((id,i)=>ids.indexOf(id)!==i), errors:window.__errors,
                    unnamed:f ? [...f.querySelectorAll('input,textarea')].filter(n=>!n.labels.length&&!n.getAttribute('aria-label')).length : 0}; })()""")
                assert metrics["scroll"] <= width and metrics["sheet"] <= 0 and not metrics["duplicates"] and not metrics["errors"] and not metrics["unnamed"], (name, width, metrics)
                browser.picture(out / ("%s-%s.png" % (name, "dark" if width == 320 else width)))

        # a computer whose program does not know robots shows none of it
        played.info["features"].remove("robots")
        page("&skin=paper", "document.querySelectorAll('#schedules .card:not(.add)').length===1")
        assert value("document.getElementById('robots').hidden && !document.getElementById('add-robot')")
    finally:
        browser.close(); played.close()
print("Robots on the phone: list, example, AI and project, runs, answer, begin, stop, read only, switch, removal, three widths and an older computer passed")
