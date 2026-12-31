"""The desktop console (web-app/ → web/console/) on the real relay and the Windows agent just built, with made-up
homes of Claude Code and Codex and stand-ins for both (tests/made_up.py, tests/chat_standin.py): nothing real is
listed or started. A conversation is listed once however it runs; a saved one is gone on with by a message, as a
chat; a chat is shown on its tool's own screen and back with the same conversation (`reopen`); menus, the
hand-over, the new conversation's project picker and the branch menu are on top of what lies under them; a file's
changes open in the middle; a narrow window shows the list or what was opened from it.

    python tests/console_ui_check.py <chrome.exe> <folder for the pictures> [<folder of RemoteCliAgent.exe>]
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
from made_up import Homes          # noqa: E402
from skin_colors import check_skin_colors  # noqa: E402
import readme_pictures as pictures  # noqa: E402

PASSWORD = "console-1234"
WIDE = dict(width=1440, height=900, deviceScaleFactor=1, mobile=False)
SAVED = "11111111-2222-3333-4444-555555555555"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def empty_switch(browser, origin, out, data, prompt_log, phone, legacy):
    """Switch an unindexed ACP conversation after a page reload, then send the draft with a file."""
    value, until = browser.value, browser.until
    query = "fetch('/api/terminal').then(r=>r.json()).then(j=>j.terminals.filter(t=>t.state==='running'))"
    workspace = "" if legacy else ",worktree:true,branch:'draft-test'"
    value("""fetch('/api/terminal',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({id:crypto.randomUUID().replaceAll('-',''),action:'start',tool:'agy',
          form:'chat',dir:'web-shop',mode:'edit'%s})}).then(r=>r.ok)""" % workspace)
    until(query + ".then(ts=>ts.length===1 && ts[0].status==='idle' && ts[0].session)", "ACP ready")
    old, = value(query)
    if legacy:
        assert "empty" not in old
    else:
        assert old["worktree"] and old["branch"] == "draft-test" and old["empty"]
    if phone:
        browser.open(origin + "/chat/?id=" + old["id"], "document.querySelector('#standing')?.textContent==='等你的消息'",
                     "phone ready", width=390, height=844, mobile=True, deviceScaleFactor=1)
        value("document.querySelector('#menu').click()")
        until("!!document.querySelector('dialog.rs[open] .rs-row')", "chat options")
        assert not value("document.querySelector('dialog.rs[open]').innerText.includes('在终端界面中继续')")
        value("history.back()")
        until("!document.querySelector('dialog.rs[open]')", "back to chat")
        button, tab, field, chip, submit = "#params-btn", ".rs-agent-tab", "#box", ".attach-chip", "#send"
        model = "Array.from(document.querySelectorAll('dialog.rs[open] .rs-row')).find(b=>b.textContent.includes('Astra'))"
    else:
        if sys.argv[4] == "restore":
            good = [".remote-ai/attachments/20261227-123456-abcdef-%d.txt" % n for n in range(5)]
            paths = ["../bad.txt", ".remote-ai/attachments/../bad.txt", 42, good[0], *good]
            value("localStorage.setItem('rcli-drafts-v2', JSON.stringify(%s))" %
                  json.dumps({"rcli-draft:t:%s:attachments" % old["id"]: json.dumps(paths)}))
        browser.open(origin + "/console/", "!!document.querySelector('.proj .th-row')", "reloaded", **WIDE)
        value("document.querySelector('.proj .th-row').click()")
        button, tab, field, chip, submit = ".tool-switch-btn", ".tsp-tool-tab", ".composer textarea", ".pic-chip", ".composer button[type=submit]"
        model = """document.querySelector('.tsp-row[data-model="gpt-6.2-astra"]')"""
    until(f"!!document.querySelector('{button}') && !!document.querySelector('input[type=file]')", "composer")
    if sys.argv[4] == "restore":
        labels = value("Array.from(document.querySelectorAll('.pic-chip'), n=>n.textContent.trim())")
        assert len(labels) == 4 and all(s.startswith("%d.txt" % i) for i, s in enumerate(labels)), labels
        browser.picture(out / "restore.png")
        print("restored four unique validated paths")
        return
    value(f"""(b=>{{b.value='只读请教 首条草稿'; b.dispatchEvent(new Event('input',{{bubbles:true}}))}})(document.querySelector('{field}'))""")
    value("""(input=>{const d=new DataTransfer();d.items.add(new File(['test'],'draft.txt',{type:'text/plain'}));
        input.files=d.files; input.dispatchEvent(new Event('change',{bubbles:true}))})(document.querySelector('#write input[type=file], .composer input[type=file]'))""")
    until(f"!!document.querySelector('{chip}')", "attachment ready")
    if legacy:
        value("window.confirm = () => false")
    value(f"document.querySelector('{button}').click()")
    until(f"""!!document.querySelector('{tab}[data-tool="codex"]')""", "Codex tab")
    value(f"""document.querySelector('{tab}[data-tool="codex"]').click()""")
    until("!!" + model, "Astra")
    assert value(f"Array.from(document.querySelectorAll('{tab}')).every(b=>b.scrollWidth<=b.clientWidth+1)"), "overlapping AI labels"
    browser.picture(out / "select.png")
    if not legacy:
        value(model.replace("Astra", "GPT-5.4").replace("gpt-6.2-astra", "gpt-5.4") + ".click()")
        until("document.querySelector('dialog.rs[open],.tool-switch-pop')?.innerText.includes('新 AI 启动失败')", "rejected model")
        assert value(query + ".then(ts=>ts.length===1 && ts[0].id==='%s')" % old["id"])
        assert value(f"document.querySelector('{field}').value==='只读请教 首条草稿' && !!document.querySelector('{chip}')")
        browser.picture(out / "retry.png")
    value(model + ".click()")
    if legacy and not value("fetch('/api/terminal?terminal=%s&after=0').then(r=>r.json()).then(j=>j.chunks.some(c=>c.data.includes('\"empty\"')))" % old["id"]):
        confirm = "#rs-confirm" if phone else ".dlg .switch-confirm"
        until(f"!!document.querySelector('{confirm}')", "in-app confirmation with native dialogs disabled")
        until(f"""(b=>{{const r=b.getBoundingClientRect(); return r.bottom<=innerHeight &&
            b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}})(document.querySelector('{confirm}'))""",
              "confirmation is on screen")
        time.sleep(.3)
        browser.picture(out / "confirm.png")
        value(f"document.querySelector('{confirm}').click()")
    until(query + ".then(ts=>ts.length===1 && ts[0].model==='gpt-6.2-astra' && ts[0].status==='idle')", "switched")
    new, = value(query)
    assert all(new.get(k) == old.get(k) for k in ("dir", "mode", "branch", "worktree")) and new["tool"] == "codex"
    if not legacy:
        entries = value("fetch('/api/terminal').then(r=>r.json()).then(j=>j.terminals.map(t=>[t.tool,t.state,t.empty]))")
        assert entries == [["codex", "running", True]], entries
        if not phone:
            until("!Array.from(document.querySelectorAll('.proj .th-row')).some(row=>row.textContent.includes('Antigravity'))", "old row removed")
    kept = f"document.querySelector('{field}')?.value==='只读请教 首条草稿' && /astra/i.test(document.querySelector('{button}')?.textContent) && !!document.querySelector('{chip}')"
    until(kept, "draft and attachment preserved")
    assert not value("!!document.querySelector('.tool-switch-btn.is-staged,#switch-bar:not([hidden])')"), "staged empty chat"
    browser.picture(out / "switched.png")
    if not legacy:
        value(f"document.querySelector('{button}').click()")
        if phone:
            params = "Array.from(document.querySelectorAll('dialog.rs[open] .rs-row')).find(b=>b.textContent.includes('思考深度与权限'))"
            until("!!" + params, "parameters")
            value(params + ".click()")
            until("""!!document.querySelector('button[data-value="high"]')""", "thinking effort")
            value("""document.querySelector('button[data-value="high"]').click();document.querySelector('#params-apply').click()""")
        else:
            until("!!document.querySelector('.tsp-head select option[value=high]')", "thinking effort")
            value("((s)=>{s.value='high';s.dispatchEvent(new Event('change',{bubbles:true}))})(document.querySelector('.tsp-head select'))")
        until(query + ".then(ts=>ts.length===1 && ts[0].effort==='high' && ts[0].empty)", "changed thinking effort")
        final, = value(query)
        assert final["id"] != new["id"] and final["worktree"] == old["worktree"] and final["mode"] == old["mode"]
        until(kept + (" && location.search.includes('%s')" % final["id"] if phone else " && !document.querySelector('.tool-switch-pop')"), "draft after effort change")
    assert not (data / "handovers.json").exists()
    assert value("document.documentElement.scrollWidth <= innerWidth && !window.__errors.length")
    value(f"document.querySelector('{submit}').click()")
    until(f"document.querySelector('{field}')?.value==='' && !document.querySelector('{chip}')", "sent")
    until(query + ".then(ts=>ts.length===1 && !!ts[0].outcome)", "reply")
    prompt = json.loads(prompt_log.read_text(encoding="utf-8").splitlines()[-1])["text"]
    assert "只读请教 首条草稿" in prompt and "draft.txt" in prompt and "【对话交接】" not in prompt
    browser.picture(out / "sent.png")
    print("empty chat: Agy to Codex Astra, permissions, draft and attachment OK", "legacy fallback" if legacy else "retry, worktree and effort OK")


def main():
    chrome, out = sys.argv[1], Path(sys.argv[2])
    program = Path(sys.argv[3] if len(sys.argv) > 3 else ROOT / "agent-windows" / "bin") / "RemoteCliAgent.exe"
    out.mkdir(parents=True, exist_ok=True)
    # (a short folder: the made-up homes name projects by their whole path)
    with tempfile.TemporaryDirectory(prefix="rc-", ignore_cleanup_errors=True) as temporary:
        base = Path(temporary)
        data, shop, notes = base / "agent", base / "web-shop", base / "notes"
        for folder in (data, shop, notes):
            folder.mkdir()
        (shop / "docs").mkdir()
        (shop / "docs" / "notes.md").write_text("# 结算说明\n\n按分计算金额，避免浮点小数误差。\n", encoding="utf-8")
        (shop / "a-old.txt").write_text("older note\n", encoding="utf-8")
        (shop / "app.js").write_text("export const total = items => items.reduce((a, b) => a + b.price, 0);\n", encoding="utf-8")
        for step in (["init", "-q"], ["add", "."], ["commit", "-qm", "init"]):
            subprocess.run(["git", "-c", "user.email=check@example.com", "-c", "user.name=check"] + step, cwd=shop, check=True)
        old_ts = time.time() - 72 * 3600
        os.utime(shop / "a-old.txt", (old_ts, old_ts))
        os.utime(shop / "docs" / "notes.md", (old_ts, old_ts))
        os.utime(shop / "docs", (old_ts, old_ts))
        (shop / "app.js").write_text("export const total = items => items.reduce((a, b) => a + b.price * b.count, 0);\n", encoding="utf-8")
        homes = Homes(temporary)
        long_thought = "\n".join(f"思考步骤 {i}：核对结算金额舍入与分单位换算边界条件" for i in range(1, 21))
        reply = ("已经改成按分计算。\n\n### 检查结果\n1. 已核对**“金额与 `total`”**两项。\n   - `total` 已复算\n"
                 "\n---\n\n> 第一项\n>\n> 第二项\n\n" + r"公式 $r^2$ 和 $r_{i,\Delta}\approx 1$。代码 `$r^2$`，价格 $5 和 $10。"
                 + "\n\n```md\n### 原样示例\n```")
        homes.claude_saved(shop, SAVED, "结算页金额多一位小数", 0.05, said=("结算页的金额有时多一位小数", reply),
                           worked=({"type": "thinking", "thinking": long_thought},))
        homes.codex_saved(shop, "019a0000-0000-7000-8000-000000000001", "补充单元测试", 0.1)
        homes.codex_saved(notes, "019a0000-0000-7000-8000-000000000002", "整理周报", 50)
        model_log = base / "model.jsonl"
        prompt_log = base / "prompts.jsonl"
        compact_gate = base / "finish-compaction"
        environment = homes.environment(RCLI_PASSWORD=PASSWORD, STANDIN_MODEL_LOG=str(model_log),
                                        STANDIN_COMPACT_GATE=str(compact_gate),
                                        STANDIN_SAVE_TRANSCRIPT="1", STANDIN_TEAM_AUTO="1", STANDIN_PROMPT_LOG=str(prompt_log))
        if len(sys.argv) > 4:
            environment["STANDIN_REFUSE_MODEL"] = "gpt-5.4"
        (data / "quotas").mkdir()
        (data / "quotas" / "claude.json").write_text(json.dumps({
            "tool": "claude", "why": "", "at": int(time.time() * 1000),
            "windows": [dict(name=str(i), used=n, resets=0) for i, n in enumerate((50, 50.1, 79.9, 80))],
        }), encoding="utf-8")
        tools = homes.stand_ins(temporary)
        for name in (("claude", "codex", "agy") if len(sys.argv) > 4 else ("claude", "codex")):
            (tools / (name + ".cmd")).write_text('@if "%%1"=="--help" (echo stand-in) else ("%s" "%s" %s %%*)\r\n'
                                                 % (sys.executable, ROOT / "tests" / "chat_standin.py", name), encoding="mbcs")
        environment["PATH"] = str(tools) + ";" + environment["PATH"]
        port = free_port()
        (data / "config.json").write_text(json.dumps({"Server": "http://127.0.0.1:%d" % port, "RemoteEnabled": True, "RemoteMaxMode": "full",
                                                      "RemoteDirs": ["web-shop=" + str(shop), "notes=" + str(notes)]}), encoding="utf-8")
        server = Path(sys.argv[5]) if len(sys.argv) > 5 else ROOT / "relay" / "server.py"
        relay = subprocess.Popen([sys.executable, str(server), "--host", "127.0.0.1", "--port", str(port), "--data", str(base / "relay"),
                                  "--web", str(ROOT / "web")], env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([str(program), "--set-password", str(data)], input=PASSWORD.encode(), check=True)
        agent = subprocess.Popen([str(program), "--data", str(data)], env=environment)
        browser = None
        try:
            browser = pictures.Browser(chrome, temporary)
            value, until = browser.value, browser.until
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source="window.__errors = []; addEventListener('error', e => __errors.push(String(e.message)));"
                        " addEventListener('unhandledrejection', e => __errors.push('rejected: ' + (e.reason && e.reason.message || e.reason)));")
            origin = "http://127.0.0.1:%d" % port
            q = json.dumps
            titles = "Array.from(document.querySelectorAll('.proj .th-row .th-title')).map(n => n.textContent)"
            press = lambda scope, text: until("(() => { const b = Array.from(document.querySelectorAll(%s)).find(b => b.textContent.trim() === %s && !b.disabled); if (!b) return false; b.click(); return true; })()"
                                              % (q(scope), q(text)), "press " + text)
            # the element at the middle of what is found is that element or within it: nothing lies over it
            on_top = lambda selector: value("(n => { if (!n) return false; const r = n.getBoundingClientRect(); const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !!at && (n === at || n.contains(at)); })(document.querySelector(%s))" % q(selector))
            listed = lambda: value("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running').map(t => [t.id, t.form || '', t.session || '']))")
            errors = lambda: value("JSON.stringify(window.__errors)")

            # ---- the list: conversations by project, each once; today badges and sidebar filters
            browser.open(origin + "/console/#p=" + PASSWORD, "!!document.querySelector('.proj')", "the console's projects", **WIDE)
            if len(sys.argv) > 4:
                compact_gate.touch()
                return empty_switch(browser, origin, out, data, prompt_log, sys.argv[4] == "phone", len(sys.argv) > 5)
            # The first scan of the fixture histories can finish after the first 20-second overview poll.
            deadline = time.monotonic() + 40
            while value("document.querySelectorAll('.proj .th-row').length") != 3:
                assert time.monotonic() < deadline, ("initial history scan", value(titles), errors())
                time.sleep(0.2)
            until("document.documentElement.dataset.skin === 'pixel' && document.querySelector('.brand-mark')?.naturalWidth === 180", "fresh install theme and logo")
            assert value("RemoteAiConsoleIdle()") == "home"
            assert sorted(value(titles)) == sorted(["整理周报", "补充单元测试", "结算页金额多一位小数"]), value(titles)
            assert value("document.querySelectorAll('.proj-name').length") == 2
            assert value("document.querySelectorAll('.sidebar .th-row').length") == 3
            press(".side-filters button", "待处理")
            until("document.querySelector('.side-empty')?.textContent.includes('没有待处理') && !document.querySelector('.th-row')", "empty attention filter")
            assert value("RemoteAiConsoleIdle()") == "keep"
            press(".side-filters button", "待处理")
            until("document.querySelectorAll('.proj .th-row').length === 3", "toggle off attention filter")
            assert value("Array.from(document.querySelectorAll('.proj .th-row')).filter(n => n.querySelector('.th-time:is(.is-recent, .is-today)')).map(n => n.querySelector('.th-title').textContent).sort()") == sorted(["补充单元测试", "结算页金额多一位小数"])
            assert value("Array.from(document.querySelectorAll('.proj')).find(n => n.querySelector('.proj-name')?.textContent === 'web-shop')?.querySelector('.proj-today')?.textContent") == "今日 2"
            assert not value("Array.from(document.querySelectorAll('.proj')).find(n => n.querySelector('.proj-name')?.textContent === 'notes')?.querySelector('.proj-today')")
            value("Array.from(document.querySelectorAll('.side-filters .filter-pill')).find(b => b.textContent.startsWith('今日')).click()")
            until("document.querySelectorAll('.proj .th-row').length === 2", "today sidebar filter")
            assert sorted(value(titles)) == sorted(["补充单元测试", "结算页金额多一位小数"]), value(titles)
            # Folding/unfolding a project must work inside filtered views too (e.g. 今日 / 运行中 / 已打开).
            value("document.querySelector('.proj .proj-toggle').click()")
            until("document.querySelectorAll('.proj .th-row').length === 0 && document.querySelector('.proj .proj-toggle')?.getAttribute('aria-expanded') === 'false'", "project folds inside filtered view")
            value("document.querySelector('.proj .proj-toggle').click()")
            until("document.querySelectorAll('.proj .th-row').length === 2 && document.querySelector('.proj .proj-toggle')?.getAttribute('aria-expanded') === 'true'", "project unfolds inside filtered view")
            # Separate 运行中 vs 已打开 filters both exist in sidebar
            filter_labels = value("Array.from(document.querySelectorAll('.side-filters .filter-pill')).map(b => b.textContent.trim())")
            assert any(l.startswith("运行中") for l in filter_labels) and any(l.startswith("已打开") for l in filter_labels), filter_labels
            # T3-style status grouping toggle in sidebar
            press(".view-switch button", "按状态")
            until("document.querySelectorAll('.status-shelf').length >= 1", "status shelves rendered")
            press(".view-switch button", "按项目")
            until("document.querySelectorAll('.proj .th-row').length === 2", "project grouping restored")
            value("Array.from(document.querySelectorAll('.side-filters .filter-pill')).find(b => b.textContent.startsWith('全部')).click()")
            until("document.querySelectorAll('.proj .th-row').length === 3", "all sidebar filter restored")
            # Sidebar workspace nav -> 并行看板 -> add a thread to board -> back to 总览
            press(".side-nav .nav-item", "并行看板")
            until("!!document.querySelector('.board-page')", "parallel board opened from sidebar nav")
            press(".board-recent button", "加入看板")
            until("document.querySelectorAll('.board-tile').length === 1", "thread pinned onto parallel board")
            until("!!document.querySelector('.board-tile .role-assistant .md-root hr')", "formatted board reply")
            browser.picture(out / "board.png")
            press(".side-nav .nav-item", "总览")
            until("!!document.querySelector('.home-kpi-strip')", "returned to overview from sidebar nav")
            home_geom = value("(() => { const kpis = Array.from(document.querySelectorAll('.home-kpi-strip .kpi-val')).map(n => n.textContent); const cards = Array.from(document.querySelectorAll('.home-grid .home-card')).map(n => { const r = n.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }); const earlier = Array.from(document.querySelectorAll('.home-list-row .hl-title')).map(n => n.textContent); const stripes = [...document.querySelectorAll('.th-row, .home-card')].filter(n => getComputedStyle(n, '::before').content !== 'none').length; return { kpis, cards, earlier, stripes }; })()")
            assert home_geom["kpis"] == ["0", "0", "0", "2", "3"], home_geom
            assert len(home_geom["cards"]) == 2 and abs(home_geom["cards"][0][0] - home_geom["cards"][1][0]) <= 2 and abs(home_geom["cards"][0][1] - home_geom["cards"][1][1]) <= 2, home_geom
            assert home_geom["earlier"] == ["整理周报"], home_geom
            assert home_geom["stripes"] == 0, ("no left accent stripes on rows/cards", home_geom)
            assert value("document.querySelectorAll('.home-hub .hub-tile').length") >= 3, "overview task hub shows teams, schedules and chains"
            until("!document.querySelector('.home-hub').innerText.includes('读取中')", "loaded workspace counts")
            check_skin_colors(value, [
                (".side-nav", "backgroundColor", "panel"),
                (".nav-item.on", "backgroundColor", "accent-soft"),
                (".nav-item.on", "color", "accent-ink"),
                (".resume-thread", "backgroundColor", "panel"),
                (".resume-info strong", "color", "ink"),
                (".resume-info span", "color", "muted"),
                (".resume-go", "color", "accent-ink"),
            ])
            browser.picture(out / "list.png")
            # The hover checkbox must never replace the tool badge or move the title.
            for row in (".home-card", ".home-list-row"):
                browser.ask("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
                value(f"document.querySelector('{row}').scrollIntoView({{block:'center'}})")
                badge = f"""(() => {{
                    const row = document.querySelector('{row}'), mark = row.querySelector('.tool-mark');
                    const r = mark.getBoundingClientRect(), style = getComputedStyle(mark);
                    return [r.x, r.y, r.width, r.height, style.color, style.backgroundColor,
                            row.querySelector('.hc-title,.hl-title').getBoundingClientRect().x];
                }})()"""
                before = value(badge)
                x, y, width, height = before[:4]
                assert width and height, before
                browser.ask("Input.dispatchMouseEvent", type="mouseMoved", x=x+width/2, y=y+height/2)
                until(f"document.querySelector('{row}').matches(':hover')", "hover overview row")
                assert value(badge) == before and on_top(row + " .tool-mark"), (row, before, value(badge))
                assert on_top(row + " .hc-check"), row
            value("document.querySelector('.resume-thread').scrollIntoView({block:'center'})")
            assert on_top(".resume-thread")
            value("window.resumeTitle = document.querySelector('.resume-thread strong').textContent; document.querySelector('.resume-thread').click()")
            until("document.querySelector('.head-title')?.textContent.includes(resumeTitle)", "resume the displayed conversation")
            press(".side-nav .nav-item", "总览")
            until("!!document.querySelector('.home-kpi-strip')", "back from resumed conversation")
            # Multi-select batch mode right in Overview
            press(".home-head-acts button", "多选")
            until("!!document.querySelector('.home-batch-bar')", "overview batch selection bar")
            assert value("RemoteAiConsoleIdle()") == "keep"
            value("document.querySelectorAll('.home-grid .home-card')[0].click()")
            value("document.querySelectorAll('.home-grid .home-card')[1].click()")
            until("document.querySelector('.batch-count')?.textContent === '已选 2 个对话' && document.querySelectorAll('.home-card.is-picked .hc-check.on').length === 2", "two overview cards selected")
            time.sleep(0.2)
            browser.picture(out / "batch.png")
            press(".home-batch-bar button", "完成")
            until("!document.querySelector('.home-batch-bar')", "exited multi-select mode")
            # Schedule creation & management in the hub's legacy section
            press(".side-nav .nav-label", "托管中心")
            until("(s => s && (s.click(), true))(document.querySelector('.legacy-rules:not([open]) > summary'))", "expand legacy rules")
            until("document.querySelector('.legacy-rules[open] .legacy-schedules h2')?.textContent.includes('定时提问')", "legacy schedules opened")
            press(".home-sec-head button", "新建定时")
            until("!!document.querySelector('.dlg textarea')", "schedule creation dialog")
            value("(t => { t.value = '每天检查测试结果'; t.dispatchEvent(new Event('input', { bubbles: true })); })(document.querySelector('.dlg textarea'))")
            press(".dlg-foot button", "保存")
            until("!document.querySelector('.dlg') && document.querySelectorAll('.auto-grid .auto-card').length === 1", "created schedule card visible")
            browser.picture(out / "schedules.png")
            press(".side-nav .nav-label", "总览")
            until("document.querySelectorAll('.home-grid .home-card').length === 2", "back to overview")
            press(".side-foot button", "设置")
            until("document.querySelectorAll('.quota-bar').length >= 4", "account quota windows")
            assert not value("document.querySelector('.dlg a[href*=\"/computer/\"]')"), "settings dialog must never navigate away to mobile /computer/"
            assert value("Array.from(document.querySelectorAll('.dlg h3')).some(h => h.textContent.includes('电脑端与更新'))"), "settings dialog shows host & update section"
            assert value("Array.from(document.querySelectorAll('.quota-bar')).slice(0,4).map(n => n.className)") == [
                "quota-bar", "quota-bar elevated", "quota-bar elevated", "quota-bar high"]
            colors = value("Array.from(document.querySelectorAll('.quota-bar span')).slice(0,4).map(n => getComputedStyle(n).backgroundColor.match(/\\d+/g).map(Number))")
            assert colors[0][2] > colors[0][0] and colors[3][0] > colors[3][2], colors
            value("document.querySelector('.dlg-head button').click()")

            # ---- a right click on a conversation: its menu, with the reasons of what cannot be done now
            value("(n => n.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 120, clientY: 300 })))(Array.from(document.querySelectorAll('.th-row')).find(n => n.textContent.includes('结算页')))")
            until("!!document.querySelector('.ctx-menu')", "the conversation's menu")
            items = value("Array.from(document.querySelectorAll('.ctx-item .ctx-label')).map(n => n.textContent)")
            assert "转发给其他对话…" in items and "在终端界面中继续" in items and "停止这一轮" in items, items
            assert value("Array.from(document.querySelectorAll('.ctx-item')).find(n => n.textContent.startsWith('转发给其他对话…')).disabled"), "forwarding is disabled when no other open conversation exists"
            assert value("Array.from(document.querySelectorAll('.ctx-item')).find(n => n.textContent.startsWith('停止这一轮')).disabled"), "a stop of what does not run is greyed"
            assert on_top(".ctx-menu .ctx-item"), "the menu is on top"
            press(".ctx-item .ctx-label", "转为协作…")
            until("document.querySelector('.promote-source')?.innerText.includes('恢复原对话')", "saved session promotion")
            assert listed() == [], "opening setup does not resume or send"
            value("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))")
            until("!document.querySelector('.ctx-menu,.dlg')", "the menu closed")

            # ---- a saved conversation is gone on with by a message: a chat that runs it, listed once; thought expands without clipping
            value("""window.reads = [];
                const fetchRecord = window.fetch;
                window.fetch = async (path, options) => {
                    const response = await fetchRecord(path, options);
                    if (String(path).endsWith('/api/conversation') && options?.body) {
                        const request = JSON.parse(options.body);
                        if (request.action === 'read') {
                            const raw = await response.clone().arrayBuffer(), body = JSON.parse(new TextDecoder().decode(raw));
                            reads.push({since:request.since, stamp:body.stamp, same:body.same,
                                        count:body.messages?.length, bytes:raw.byteLength});
                        }
                    }
                    return response;
                }""")
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('结算页')).click()")
            until("document.querySelectorAll('.tl-item').length === 3 && !!document.querySelector('.thought-card')", "its saved messages with thought")
            assert value("RemoteAiConsoleIdle()") == "keep", "history has no live terminal to restore"
            value("document.querySelector('[aria-label=快捷命令]').click()")
            until("!!document.querySelector('.composer-ac-item') && document.querySelector('.composer textarea').value === '/'", "command picker")
            # openSuggestions restores the slash caret on the next frame, before the next edit.
            value("new Promise(done => requestAnimationFrame(() => done(true)))")
            value("document.querySelector('.composer textarea').dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}))")
            value("(b => { b.value = '参考 文件'; b.dispatchEvent(new Event('input',{bubbles:true})); b.setSelectionRange(2,2); })(document.querySelector('.composer textarea'))")
            value("document.querySelector('[aria-label=引用项目文件]').click()")
            until("document.querySelector('.composer textarea').value === '参考 @ 文件' && document.querySelector('.composer textarea').selectionStart === 4", "file trigger at the caret")
            value("(b => { b.value = ''; b.dispatchEvent(new Event('input',{bubbles:true})); })(document.querySelector('.composer textarea'))")
            assert value("""(() => {
              const md = document.querySelector('.msg-assistant .md-root');
              return md?.querySelector('h3')?.textContent === '检查结果' &&
                md.querySelector('ol > li strong')?.textContent === '“金额与 total”' &&
                md.querySelector('ol ul li code')?.textContent === 'total' && !!md.querySelector('hr') &&
                md.querySelectorAll('blockquote > p').length === 2 &&
                md.querySelectorAll('math').length === 2 && !!md.querySelector('math msup') &&
                !!md.querySelector('math msub') && md.querySelector('math msub').textContent.includes('Δ') &&
                md.textContent.includes('$5 和 $10') && Array.from(md.querySelectorAll('code')).some(c => c.textContent === '$r^2$') &&
                md.querySelector('pre code')?.textContent.trim() === '### 原样示例' && !!md.querySelector('.md-copy');
            })()"""), "reply sections, nested list, quotes and literal code example"
            assert value("document.querySelector('.thought-head').getAttribute('aria-expanded')") == "false"
            assert not value("document.querySelector('.thought-body')")
            value("document.querySelector('.thought-head').click()")
            until("document.querySelector('.thought-head')?.getAttribute('aria-expanded') === 'true' && !!document.querySelector('.thought-body.is-full')", "expanded full thought")
            thought_info = value("(() => { const b = document.querySelector('.thought-body.is-full'); const cs = getComputedStyle(b); return { text: b.textContent, maxHeight: cs.maxHeight, clipped: b.scrollHeight > b.clientHeight + 2 }; })()")
            assert "思考步骤 1：" in thought_info["text"] and "思考步骤 20：" in thought_info["text"], thought_info
            assert thought_info["maxHeight"] == "none" and not thought_info["clipped"], thought_info
            assert value("!!document.querySelector('.thought-foot')"), "long thought has bottom collapse button"
            value("document.dispatchEvent(new Event('visibilitychange'))")
            until("reads.length >= 2 && reads.at(-1).same", "conditional read of unchanged transcript")
            assert value("reads[0].stamp && reads.at(-1).since === reads[0].stamp && !reads.at(-1).count && reads.at(-1).bytes < reads[0].bytes")
            assert value("document.querySelectorAll('.tl-item').length === 3 && !!document.querySelector('.thought-body.is-full')")
            print("Saved conversation, response bytes for full and conditional reads:", value("[reads[0].bytes, reads.at(-1).bytes]"), flush=True)
            value("window.fetch = fetchRecord")
            browser.picture(out / "thought.png")
            value("document.querySelector('.thought-foot').click()")
            until("document.querySelector('.thought-head')?.getAttribute('aria-expanded') === 'false' && !document.querySelector('.thought-body')", "collapsed thought")
            until("!!document.querySelector('.thread-head .branch .chip')", "the project's branch")
            assert on_top(".thread-head .branch .chip"), "the branch is reachable"
            value("document.querySelector('.thread-head .branch .chip').click()")
            until("!!document.querySelector('.branch-pop')", "the branch menu")
            assert on_top(".branch-pop .pop-item"), "the branch menu is on top of the conversation"
            value("document.querySelector('.thread-head .branch .chip').click()")
            value("(b => { b.focus(); b.value = '再检查一下优惠券'; b.dispatchEvent(new Event('input', { bubbles: true })); })(document.querySelector('.composer textarea'))")
            value("document.querySelector('.composer textarea').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))")
            until("!!document.querySelector('.ask-card')", "the chat that goes on with it, asking first")
            texts = value("Array.from(document.querySelectorAll('.tl-item')).map(n => n.innerText.trim().split('\\n')[0])")
            assert texts[0] == "结算页的金额有时多一位小数" and "已经改成按分计算。" in texts and "再检查一下优惠券" in texts and "我先看看。" in texts, texts
            assert value(titles).count("结算页金额多一位小数") == 1, value(titles)
            chats = [t for t in listed() if t[2] == SAVED]
            assert len(chats) == 1 and chats[0][1] == "chat", chats
            until("RemoteAiConsoleIdle() === " + q(chats[0][0]), "active chat has a restore target")
            # With a conversation open, no overview item needs to be selected.
            check_skin_colors(value, [
                (".side-nav", "backgroundColor", "panel"),
                (".side-nav", "borderRightColor", "divider"),
                (".nav-item:not(.on) .nav-label", "color", "muted"),
                (".thread-head", "backgroundColor", "chat-bg"),
            ])
            original_skin = value("document.documentElement.dataset.skin")
            value("RemoteCliPaint('paper')")
            until("!document.getAnimations().some(a => a instanceof CSSTransition)", "paper colours settled")
            browser.picture(out / "chat.png")
            value("RemoteCliPaint(%s)" % json.dumps(original_skin))
            assert value("document.querySelectorAll('.sidebar .th-row').length === 3")
            value("document.querySelector('.side-filters button:nth-child(2)').click()")
            until("document.querySelector('.side-filters .on')?.textContent === '待处理1' && document.querySelectorAll('.proj .th-row').length === 1", "confirmation filter")
            assert value(titles) == ["结算页金额多一位小数"]
            press(".side-filters button", "全部")
            value("""(() => {
              const input = document.querySelector('.composer input[type=file]');
              const transfer = new DataTransfer();
              transfer.items.add(new File(['sample'], '会议记录.txt', {type: 'text/plain'}));
              input.files = transfer.files; input.dispatchEvent(new Event('change', {bubbles: true}));
            })()""")
            until("document.querySelector('.pic-chip')?.textContent.includes('会议记录.txt')", "document attached in the desktop composer")
            until("RemoteAiConsoleIdle() === 'keep'", "retain attached file")
            uploaded, = (shop / ".remote-ai" / "attachments").glob("*-会议记录.txt")
            assert uploaded.read_bytes() == b"sample"
            value("document.querySelector('.pic-chip button').click()")
            press(".ask-card button", "允许")
            until("Array.from(document.querySelectorAll('.thread-head .seg button')).some(b => b.textContent === '终端' && !b.disabled)", "the turn ended: it can be shown the other way")

            # Switch the model from the conversation and check the actual tool invocation.
            # the button at the end of the box: AI tabs on top, and only the selected AI's models below
            value("document.querySelector('.composer .tool-switch-btn').click()")
            until("!!document.querySelector('.tool-switch-pop .tsp-row[data-model=\"sonnet\"]') && document.querySelectorAll('.tool-switch-pop .tsp-tool-tab').length >= 2", "the tool's model list with AI tabs")
            tabs = value("Array.from(document.querySelectorAll('.tool-switch-pop .tsp-tool-tab')).map(n => n.dataset.tool)")
            assert "claude" in tabs and "codex" in tabs, tabs
            assert value("document.querySelector('.tool-switch-pop .tsp-head span').textContent") == "Claude Code"
            browser.picture(out / "switch.png")
            value("document.querySelector('.tool-switch-pop .tsp-row[data-model=\"sonnet\"]').click()")
            until("!document.querySelector('.tool-switch-pop') && document.querySelector('.tool-switch-btn')?.textContent.includes('Sonnet')", "the original chat on the new model")
            until("fetch('../api/terminal').then(r=>r.json()).then(j=>j.terminals.some(t=>t.state==='running' && t.model==='sonnet' && t.session===%s))" % q(SAVED), "running model")
            def compose(text, button="发送"):
                value("(b => { b.value = %s; b.dispatchEvent(new Event('input', {bubbles:true})); })(document.querySelector('.composer textarea'))" % q(text))
                press(".composer button", button)

            compose("慢一点执行")
            until("document.querySelector('.run-status')?.textContent.includes('等待确认')", "waiting for confirmation")
            launches = [json.loads(line) for line in model_log.read_text(encoding="utf-8").splitlines()]
            assert any(a[a.index("--resume") + 1] == SAVED and "--model" in a and a[a.index("--model") + 1] == "sonnet" for a in launches if "--resume" in a)
            press(".ask-card button", "允许")
            until("!!document.querySelector('[role=timer]')", "elapsed running time")
            first = value("document.querySelector('[role=timer]').textContent")
            until("!!document.querySelector('[role=timer]') && document.querySelector('[role=timer]').textContent !== %s" % q(first), "clock ticks")
            # at work the model is not changed: the list says why
            value("document.querySelector('.composer .tool-switch-btn').click()")
            until("Array.from(document.querySelectorAll('.tool-switch-pop .tsp-note')).some(n => n.textContent.includes('这一轮结束'))", "why the model waits")
            value("document.querySelector('.composer .tool-switch-btn').click()")
            compose("随后检查第二项", "加入待发")
            compose("顺便核对第三项", "加入待发")
            compose("临时误发", "加入待发")
            until("document.querySelectorAll('.pending-list li').length === 3 && document.querySelector('.pending-panel')?.textContent.includes('合并一次发出')", "three stacked pending messages")
            value("Array.from(document.querySelectorAll('.pending-list li')).find(li => li.textContent.includes('临时误发')).querySelector('.pending-del').click()")
            until("document.querySelectorAll('.pending-list li').length === 2", "removed mistaken pending message")
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n=>n.textContent.includes('补充单元测试')).click()")
            until("document.querySelector('.head-title')?.textContent === '补充单元测试' && !document.querySelector('.pending-panel')", "another conversation has its own status")
            assert value("RemoteAiConsoleIdle()") == "busy", "a queue in another thread must keep running"
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n=>n.textContent.includes('结算页')).click()")
            until("document.querySelectorAll('.pending-list li').length === 2 && document.querySelector('.pending-panel')?.textContent.includes('随后检查第二项') && document.querySelector('.pending-panel')?.textContent.includes('顺便核对第三项') && !!document.querySelector('[role=timer]')", "pending batch and timer restored")
            browser.picture(out / "pending.png")
            press(".pending-head button", "停止并合并发送")
            until("!document.querySelector('.pending-panel') && Array.from(document.querySelectorAll('.tl-item')).some(n => n.textContent.includes('随后检查第二项') && n.textContent.includes('顺便核对第三项'))", "merged batch sent as one user message after stop")
            press(".ask-card button", "允许")
            until("document.querySelector('.run-status')?.textContent === '等待消息' && !document.querySelector('[role=timer]')", "the clock stops")

            # Stop a running turn and immediately dispatch a new instruction while pausing any old queued items.
            compose("慢一点再跑")
            until("document.querySelector('.run-status')?.textContent.includes('等待确认')", "second slow confirmation")
            press(".ask-card button", "允许")
            until("!!document.querySelector('[role=timer]')", "second slow running")
            compose("待会再做的旧项", "加入待发")
            until("document.querySelector('.pending-panel')?.textContent.includes('待会再做的旧项')", "old pending queued")
            compose("先改这个紧急项", "停止并发送")
            until("!!document.querySelector('.pending-group.is-paused') && Array.from(document.querySelectorAll('.tl-item')).some(n => n.textContent.includes('先改这个紧急项'))", "stopped and ran new instruction while pausing old queue")
            press(".ask-card button", "允许")
            until("document.querySelector('.run-status')?.textContent === '等待消息' && !document.querySelector('[role=timer]')", "finished emergency instruction")
            assert value("RemoteAiConsoleIdle()") == "keep", "paused messages survive tray close"
            press(".pending-group.is-paused button", "清空")
            until("!document.querySelector('.pending-panel')", "cleared paused queue")

            # ---- the same conversation on its tool's own screen, and back: one terminal at a time, the same conversation
            press(".thread-head .seg button", "终端")
            until("!!document.querySelector('.screen-frame')", "its own screen")
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running' && t.session === %s).map(t => t.form || 'screen').join() === 'screen')" % q(SAVED),
                  "one terminal runs it, on its screen")
            running = [t for t in listed() if t[2] == SAVED]
            assert len(running) == 1 and running[0][0] != chats[0][0], running
            assert value(titles).count("结算页金额多一位小数") == 1
            browser.picture(out / "screen.png")
            until("Array.from(document.querySelectorAll('.thread-head .seg button')).some(b => b.textContent === '对话' && !b.disabled)", "it can be a chat again")
            press(".thread-head .seg button", "对话")
            until("!document.querySelector('.screen-frame') && document.querySelectorAll('.tl-item').length >= 2", "a chat again")
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running' && t.session === %s).map(t => t.form || 'screen').join() === 'chat')" % q(SAVED),
                  "one terminal runs it, as a chat")

            # ---- cold-restart the live chat in-place to reload cold-loaded configs while preserving session
            before_restart = [t[0] for t in listed() if t[2] == SAVED]
            assert len(before_restart) == 1, before_restart
            assert value("document.querySelectorAll('.active-strip .as-tab .as-tab-x').length") >= 1, "top tab bar renders close button"
            press(".thread-head button", "重启")
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.some(t => t.state === 'running' && t.form === 'chat' && t.session === %s && t.id !== %s))" % (q(SAVED), q(before_restart[0])),
                  "cold restart replaced terminal on the same session")
            until("Array.from(document.querySelectorAll('.tl-item')).some(n => n.textContent.includes('已重启对话进程'))",
                  "cold restart emitted confirmation note in timeline")

            # ---- no redundant top-right handoff/forward button when no other open conversation exists
            head_btns = value("Array.from(document.querySelectorAll('.thread-head button')).map(b => b.textContent.trim())")
            assert "交接" not in head_btns and "转发" not in head_btns, head_btns

            # ---- in-place AI switch (Claude -> Codex): same conversation, switch divider, clean user bubble, single list item
            value("document.querySelector('.composer .tool-switch-btn').click()")
            until("!!document.querySelector('.tool-switch-pop .tsp-tool-tab[data-tool=\"codex\"]')", "Codex tab in switcher")
            value("document.querySelector('.tool-switch-pop .tsp-tool-tab[data-tool=\"codex\"]').click()")
            until("document.querySelector('.tool-switch-pop .tsp-head span')?.textContent === 'Codex'", "Codex models shown")
            value("document.querySelector('.tool-switch-pop .tsp-row[data-model=\"\"]').click()")
            until("!document.querySelector('.tool-switch-pop') && document.querySelector('.switch-banner')?.textContent.includes('Codex')", "staged in-place switch banner")
            compose("继续核对优惠券边界")
            until("document.querySelector('.run-status [role=status]')?.textContent === '正在压缩上下文' && document.querySelector('.head-state')?.textContent.includes('正在压缩上下文')", "Codex compacting before echo")
            timer = "document.querySelector('.run-status [role=timer]').textContent"
            until(timer + " !== " + q(value(timer)), "compaction clock advances")
            browser.picture(out / "chat-compacting.png")
            compact_gate.touch()
            until("!!document.querySelector('.timeline-switch') && !!document.querySelector('.ask-card')", "Codex took over in-place with switch divider")
            assert "压缩" not in value("document.querySelector('.run-status').textContent")
            assert "以下由 Codex 继续" in value("document.querySelector('.timeline-switch').textContent")
            user_bubbles = value("Array.from(document.querySelectorAll('.msg-user .msg-bubble')).map(n => n.textContent)")
            assert "继续核对优惠券边界" in user_bubbles and not any("【对话交接】" in b for b in user_bubbles), user_bubbles
            press(".ask-card button", "允许")
            until("document.querySelector('.run-status')?.textContent === '等待消息'", "Codex finished handover turn")
            until("Array.from(document.querySelectorAll('.proj .th-row .th-title')).filter(n => n.textContent === '结算页金额多一位小数').length === 1", "handed-over conversation still listed once under original title")
            assert value("document.querySelectorAll('.proj .th-row').length") == 3, (value(titles), value("fetch('../api/terminal').then(r=>r.json()).then(j=>({terminals:j.terminals.map(t=>({id:t.id,tool:t.tool,state:t.state,session:t.session,title:t.title})),sessions:j.sessions.map(s=>({id:s.id,tool:s.tool,title:s.title,live:s.live}))}))"))
            browser.picture(out / "handover-inline.png")

            # ---- switch back in-place (Codex -> Claude): resumes SAVED Claude session with delta summary in chronological order
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.sessions.some(s => s.tool === 'codex' && s.title === '结算页金额多一位小数'))",
                  "Codex handover session indexed in relay sessions")
            value("document.querySelector('.composer .tool-switch-btn').click()")
            until("!!document.querySelector('.tool-switch-pop .tsp-tool-tab[data-tool=\"claude\"]')", "Claude tab in switcher")
            value("document.querySelector('.tool-switch-pop .tsp-tool-tab[data-tool=\"claude\"]').click()")
            until("document.querySelector('.tool-switch-pop .tsp-head span')?.textContent === 'Claude Code'", "Claude models shown")
            value("document.querySelector('.tool-switch-pop .tsp-row[data-model=\"\"]').click()")
            until("!document.querySelector('.tool-switch-pop') && document.querySelector('.switch-banner')?.textContent.includes('Claude Code')", "staged switch-back banner")
            compose("回到 Claude 汇总确认")
            until("document.querySelectorAll('.timeline-switch').length === 2 && !!document.querySelector('.ask-card')", "Claude resumed in-place with second switch divider")
            press(".ask-card button", "允许")
            until("document.querySelector('.run-status')?.textContent === '等待消息'", "Claude finished round-trip handover turn")

            dividers = value("Array.from(document.querySelectorAll('.timeline-switch')).map(n => n.textContent)")
            assert len(dividers) == 2 and "以下由 Codex 继续" in dividers[0] and "以下由 Claude Code 继续" in dividers[1], dividers
            timeline_rows = value("Array.from(document.querySelectorAll('.timeline-switch, .msg-user .msg-bubble')).map(n => n.textContent)")
            idx_early = next(i for i, t in enumerate(timeline_rows) if "再检查一下优惠券" in t)
            idx_div_codex = next(i for i, t in enumerate(timeline_rows) if "以下由 Codex 继续" in t)
            idx_codex = next(i for i, t in enumerate(timeline_rows) if "继续核对优惠券边界" in t)
            idx_div_claude = next(i for i, t in enumerate(timeline_rows) if "以下由 Claude Code 继续" in t)
            idx_claude = next(i for i, t in enumerate(timeline_rows) if "回到 Claude 汇总确认" in t)
            assert idx_early < idx_div_codex < idx_codex < idx_div_claude < idx_claude, timeline_rows
            user_bubbles_2 = value("Array.from(document.querySelectorAll('.msg-user .msg-bubble')).map(n => n.textContent)")
            assert "继续核对优惠券边界" in user_bubbles_2 and "回到 Claude 汇总确认" in user_bubbles_2 and not any("【对话交接】" in b for b in user_bubbles_2), user_bubbles_2
            assert value("document.querySelectorAll('.proj .th-row').length") == 3
            assert value("Array.from(document.querySelectorAll('.proj .th-row .th-title')).filter(n => n.textContent === '结算页金额多一位小数').length") == 1
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.some(t => t.state === 'running' && t.tool === 'claude' && t.session === %s) && j.sessions.some(s => s.tool === 'claude' && s.id === %s && s.title === '结算页金额多一位小数'))" % (q(SAVED), q(SAVED)),
                  "resumed Claude terminal running with SAVED session and original title")
            browser.picture(out / "handover-roundtrip.png")

            disk_read = value("fetch('../api/conversation', { method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ id: '9'.repeat(32), session: %s }) }).then(r => r.json())" % q(SAVED))
            disk_roles = [(m.get("role"), m.get("tool")) for m in disk_read.get("messages", [])]
            assert [m for m in disk_roles if m[0] == "switch"] == [("switch", "codex"), ("switch", "claude")], disk_roles

            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('补充单元测试')).click()")
            until("document.querySelector('.head-title')?.textContent === '补充单元测试'", "switched to another thread")
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('结算页')).click()")
            until("document.querySelector('.head-title')?.textContent === '结算页金额多一位小数' && document.querySelectorAll('.timeline-switch').length === 2", "returning still shows both chronological dividers")

            prompts = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            claude_prompts = [p for p in prompts if p.get("tool") == "claude"]
            assert claude_prompts, prompts
            last_claude = claude_prompts[-1]
            assert "--resume" in last_claude["args"] and last_claude["args"][last_claude["args"].index("--resume") + 1] == SAVED, last_claude["args"]
            assert last_claude["text"].startswith("【对话交接】上面你暂停之后，我切到 Codex"), last_claude["text"]
            value("(b => { b.value = '优先审查表 2'; b.dispatchEvent(new Event('input',{bubbles:true})); })(document.querySelector('.composer textarea'))")
            press(".head-actions .promote-btn", "转为协作")
            until("document.querySelector('.promote-plan .seg .on')?.innerText==='会审'", "default to panel")
            press(".promote-goals button", "使用输入框草稿")
            assert value("document.querySelector('.promote-goal').value") == '优先审查表 2'
            press(".promote-goals button", "论文精修")
            assert value("document.querySelector('.promote-goal').value.includes('稿件版本')")
            press(".promote-plan .team-row .seg button", "5 轮")
            assert on_top(".dlg-foot .primary")
            time.sleep(.25)
            browser.picture(out / "promote-desktop.png")
            press(".dlg-foot button", "取消")
            until("!document.querySelector('.dlg')", "cancel promotion")
            assert value("document.querySelector('.composer textarea').value") == '优先审查表 2'
            assert "继续核对优惠券边界" in last_claude["text"] and "【现在的要求】\n回到 Claude 汇总确认" in last_claude["text"], last_claude["text"]
            assert "下面是我在另一段对话里的进展" not in last_claude["text"], last_claude["text"]

            # ---- a new conversation: the project picker opens over the page and chooses
            value("document.querySelector('.new-btn').click()")
            until("!!document.querySelector('.new-page')", "the new conversation")
            value("document.querySelector('.new-field .cselect-trigger').click()")
            until("!!document.querySelector('.cselect-menu')", "the projects")
            assert on_top(".cselect-menu .cselect-item:last-child"), "the project picker is not covered"
            press(".cselect-menu .cselect-item-label", "notes")
            assert value("document.querySelector('.new-field .cselect-val').textContent") == "notes"
            browser.picture(out / "new.png")
            press(".new-field .seg button", "多个 AI 协作")
            press(".team-mode-bar button", "会审")
            until("document.querySelector('.team-plan')?.innerText.includes('只读审查')", "panel reviewer selection")
            press(".team-row .seg button", "5 轮")
            until("document.querySelector('.team-row .seg .on')?.innerText === '5 轮'", "panel rounds")
            browser.picture(out / "panel.png")
            press(".new-field .seg button", "一个 AI")

            # ---- a file's changes and file explorer recency/git badges, sort, filter, direct diff, and per-thread file memory
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('结算页')).click()")
            until("document.querySelector('.head-title')?.textContent === '结算页金额多一位小数'", "back to web-shop thread")
            press(".insp-head .seg button", "文件")
            until("document.querySelectorAll('.file-row-wrap').length >= 3 && !!document.querySelector('.git-st-btn.st-M')", "files with git & recency badges")
            file_names = lambda: value("Array.from(document.querySelectorAll('.file-row-wrap .file-name')).map(n => n.textContent)")
            assert file_names()[:3] == ["docs", "a-old.txt", "app.js"], file_names()
            assert value("Array.from(document.querySelectorAll('.file-row-wrap')).find(n => n.querySelector('.file-name')?.textContent === 'app.js')?.querySelector('.rec-tag')?.textContent") == "刚改"
            assert not value("Array.from(document.querySelectorAll('.file-row-wrap')).find(n => n.querySelector('.file-name')?.textContent === 'a-old.txt')?.querySelector('.rec-tag')")
            assert value("Array.from(document.querySelectorAll('.file-row-wrap')).filter(n => getComputedStyle(n, '::before').content !== 'none').length") == 0, "no left accent stripes on file rows"
            assert value("document.querySelector('.fm-bar [data-cmd=explorer]').hidden"), "no shell in a regular browser"
            value("""window.shellEvents = []; window.chrome.webview = { postMessage(msg) {
              if (msg.startsWith('project-files:')) shellEvents.push(JSON.parse(msg.slice('project-files:'.length)));
            } }""")
            value("document.querySelector('.files-sort-btn').click()")
            until("Array.from(document.querySelectorAll('.file-row-wrap .file-name')).map(n => n.textContent)[1] === 'app.js'", "sorted by recent modified")
            value("Array.from(document.querySelectorAll('.files-controls .filter-pill')).find(b => b.textContent.startsWith('今日')).click()")
            until("document.querySelectorAll('.file-row-wrap').length === 1", "today file filter")
            assert file_names() == ["app.js"], file_names()
            assert on_top('.fm-bar [data-cmd=explorer]')
            assert value("new Set(Array.from(document.querySelectorAll('.fm-bar button:not([hidden])'), b => b.offsetTop)).size") == 1
            value("document.querySelector('.fm-bar [data-cmd=explorer]').click()")
            assert value("shellEvents.pop()") == {"action": "open", "dir": "web-shop", "paths": [""]}
            browser.picture(out / "files.png")
            value("Array.from(document.querySelectorAll('.files-controls .filter-pill')).find(b => b.textContent.startsWith('全部')).click()")
            until("document.querySelectorAll('.file-row-wrap').length >= 3", "all files restored")

            # Select, preview, copy across folders, rename and drag via the tree.
            def file_event(name, event="click", modifiers=""):
                value(f"""document.querySelector('[data-entry="{name}"] [data-open]').dispatchEvent(
                  new MouseEvent('{event}', {{bubbles:true, cancelable:true, {modifiers}}}))""")

            def file_key(key, modifiers=""):
                value(f"""document.querySelector('.files-panel').dispatchEvent(
                  new KeyboardEvent('keydown', {{key:'{key}', bubbles:true, cancelable:true, {modifiers}}}))""")

            value("document.querySelector('.file-wide-btn').click()")
            until("!!document.querySelector('.file-wide')", "expanded file manager")
            file_event("docs", "contextmenu")
            value("document.querySelector('.fm-menu[open] [data-cmd=explorer]').click()")
            assert value("shellEvents.pop()") == {"action": "open", "dir": "web-shop", "paths": ["docs"]}
            file_event("app.js", "contextmenu")
            value("document.querySelector('.fm-menu[open] [data-cmd=reveal]').click()")
            assert value("shellEvents.pop()") == {"action": "reveal", "dir": "web-shop", "paths": ["app.js"]}
            file_event("app.js")
            until("document.querySelector('.file-side-preview .fpreview-code')?.innerText.includes('b.count')", "preview beside list")
            assert on_top('.fm-bar [data-cmd=copy]')
            assert value("[innerWidth,document.documentElement.clientWidth,document.documentElement.scrollWidth,document.body.scrollWidth]") == [1440] * 4
            assert value("Array.from(document.querySelectorAll('.file-scroll,.file-content,.fm-bar,.files-top-row')).every(n => n.scrollWidth <= n.clientWidth + 1)")
            browser.picture(out / "explorer.png")
            file_event("a-old.txt", modifiers="ctrlKey:true")
            assert value("document.querySelectorAll('.fm-picked').length") == 2
            file_key("c", "ctrlKey:true")
            assert value("shellEvents.pop()") == {"action": "copy", "dir": "web-shop", "paths": ["app.js", "a-old.txt"]}
            file_event("docs", "dblclick")
            until("!!document.querySelector('[data-entry=\"notes.md\"]')", "entered destination")
            value("document.querySelector('.fm-bar [data-cmd=explorer]').click()")
            assert value("shellEvents.pop()") == {"action": "open", "dir": "web-shop", "paths": ["docs"]}
            file_key("v", "ctrlKey:true")
            until("document.querySelectorAll('.file-row-wrap').length === 3", "copied both items")
            for f in ("a-old.txt", "app.js"):
                assert (shop / "docs" / f).read_bytes() == (shop / f).read_bytes()
            file_event("app.js", "contextmenu", "clientX:1438,clientY:898")
            until("!!document.querySelector('.fm-menu[open]')", "context menu")
            assert on_top('.fm-menu [data-cmd=rename]')
            browser.picture(out / "file-menu.png")
            value("document.querySelector('.fm-menu [data-cmd=rename]').click()")
            until("!!document.querySelector('.fm-dialog[open] input')", "rename dialog")
            value("document.querySelector('.fm-dialog input').value='副本.js'; document.querySelector('.fm-dialog button:last-child').click()")
            until("!!document.querySelector('[data-entry=\"副本.js\"]')", "renamed")
            assert (shop / "docs/副本.js").is_file() and not (shop / "docs/app.js").exists()
            file_event("notes.md")
            until("document.querySelector('.file-side-preview .fpreview-md')?.textContent.includes('结算说明')", "markdown pane")
            browser.picture(out / "file-notes.png")
            until("!!document.querySelector('.tree-item[data-folder=\"\"]')", "root drop target")
            tree_menu = """document.querySelector('.tree-item[data-folder=""]').dispatchEvent(
              new MouseEvent('contextmenu', {bubbles:true, cancelable:true, clientX:65, clientY:195}))"""
            file_key("c", "ctrlKey:true")
            value(tree_menu)
            value("document.querySelector('.fm-menu[open] [data-cmd=explorer]').click()")
            assert value("shellEvents.pop()") == {"action": "open", "dir": "web-shop", "paths": [""]}
            value(tree_menu)
            value("document.querySelector('.fm-menu[open] [data-cmd=paste]').click()")
            until("document.querySelector('.fm-status').textContent.includes('已复制 1/1')", "paste into tree root")
            assert (shop / "notes.md").read_bytes() == (shop / "docs/notes.md").read_bytes()
            value("delete window.chrome.webview")
            value("""(() => {
              const source = document.querySelector('[data-entry="副本.js"] [data-open]');
              const root = document.querySelector('.tree-item[data-folder=""]');
              const dataTransfer = new DataTransfer();
              const event = type => new DragEvent(type, {dataTransfer,bubbles:true,cancelable:true});
              source.dispatchEvent(event('dragstart')); root.dispatchEvent(event('dragover')); root.dispatchEvent(event('drop'));
              source.dispatchEvent(event('dragend'));
            })()""")
            until("document.querySelector('.fm-status').textContent.includes('已移动 1/1')", "moved to tree root")
            assert (shop / "副本.js").read_bytes() == (shop / "app.js").read_bytes()
            assert not (shop / "docs/副本.js").exists()
            file_key("n", "ctrlKey:true,shiftKey:true")
            until("!!document.querySelector('.fm-dialog[open] input')", "new folder")
            value("document.querySelector('.fm-dialog input').value='资料'; document.querySelector('.fm-dialog button:last-child').click()")
            until("!!document.querySelector('[data-entry=\"资料\"]')", "created folder")
            assert (shop / "docs/资料").is_dir()
            file_event("资料")
            file_key("Delete")
            until("!!document.querySelector('.fm-dialog .danger')", "delete confirmation")
            assert value("document.activeElement.textContent") == "取消"
            value("document.querySelector('.fm-dialog button').click()")
            assert (shop / "docs/资料").is_dir()
            value("document.querySelector('.file-wide-btn').click()")
            # Open docs/notes.md in the right pane, switch to another project's conversation and back: preview & folder must be remembered.
            until("Array.from(document.querySelectorAll('.file-row-wrap .file-name')).some(n => n.textContent === 'notes.md')", "entered docs folder")
            file_event("notes.md", "dblclick")
            until("document.querySelector('.fpreview-name')?.textContent === 'notes.md' && document.querySelector('.fpreview-md')?.textContent.includes('结算说明')", "opened notes.md preview")
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('整理周报')).click()")
            until("document.querySelector('.head-title')?.textContent === '整理周报' && !document.querySelector('.fpreview')", "switched to notes project thread")
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('结算页')).click()")
            until("document.querySelector('.head-title')?.textContent === '结算页金额多一位小数' && document.querySelector('.fpreview-name')?.textContent === 'notes.md' && document.querySelector('.fpreview-md')?.textContent.includes('结算说明')", "restored notes.md preview on returning to thread")
            press(".insp-head .seg button", "变更")
            until("!!document.querySelector('.fc-main')", "switched to changes tab")
            press(".insp-head .seg button", "文件")
            until("document.querySelector('.fpreview-name')?.textContent === 'notes.md'", "restored notes.md preview across inspector tab switch")
            press(".fpreview-head button", "← 返回目录")
            until("document.querySelector('.crumb-btn.current')?.textContent === 'docs' && Array.from(document.querySelectorAll('.file-row-wrap .file-name')).some(n => n.textContent === 'notes.md')", "returned to docs subfolder instead of root")
            value("document.querySelector('.files-crumb .crumb-btn').click()")
            until("!!document.querySelector('.git-st-btn.st-M')", "returned to project root")
            value("document.querySelector('.git-st-btn.st-M').click()")
            until("document.querySelectorAll('.d-line.k-add').length === 1 && document.querySelectorAll('.d-line.k-del').length === 1", "the file's changes from explorer git badge")
            browser.picture(out / "diff.png")
            assert errors() == "[]", errors()

            # ---- sidebar batch-close workflows: live bar, multi-select with group checkboxes, confirm dialog, hover quick-close, status shelf batch-close
            for title_part, msg in (("补充单元测试", "看下边界用例"), ("整理周报", "汇总本周改动")):
                value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes(%s)).click()" % q(title_part))
                until("document.querySelector('.head-title')?.textContent === %s" % q(title_part), "opened " + title_part)
                compose(msg)
                until("!!document.querySelector('.ask-card')", "ask card for " + title_part)
                press(".ask-card button", "允许")
                until("document.querySelector('.run-status')?.textContent === '等待消息'", "idle open for " + title_part)

            until("document.querySelector('.side-live-bar')?.textContent.includes('运行对话 3') && document.querySelector('.side-live-bar')?.textContent.includes('关空闲 (3)')",
                  "sidebar live bar shows 3 endable conversations")
            browser.picture(out / "side-live-bar.png")
            # Project context menu exposes project-level batch close
            value("(n => n.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 120, clientY: 220 })))(Array.from(document.querySelectorAll('.proj')).find(n => n.querySelector('.proj-name')?.textContent === 'web-shop').querySelector('.proj-head'))")
            until("Array.from(document.querySelectorAll('.ctx-item .ctx-label')).some(n => n.textContent === '关闭空闲对话 (2)')", "project menu has idle batch close")
            value("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))")
            until("!document.querySelector('.ctx-menu')", "project menu closed")
            # Thread context menu exposes close-others action
            value("(n => n.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 120, clientY: 300 })))(Array.from(document.querySelectorAll('.th-row')).find(n => n.textContent.includes('结算页')))")
            until("Array.from(document.querySelectorAll('.ctx-item .ctx-label')).some(n => n.textContent === '结束其它运行对话 (2)')", "thread menu has close others")
            value("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))")
            until("!document.querySelector('.ctx-menu')", "thread menu closed")
            # Enter sidebar multi-select mode -> group checkbox on web-shop -> batch-end dialog with per-item toggle
            press(".side-live-bar button", "多选")
            until("!!document.querySelector('.side-batch') && document.querySelectorAll('.grp-check').length >= 2 && document.querySelectorAll('.proj .th-check').length === 3",
                  "sidebar multi-select mode with group & row checkboxes")
            value("Array.from(document.querySelectorAll('.proj')).find(n => n.querySelector('.proj-name')?.textContent === 'web-shop').querySelector('.grp-check').click()")
            until("document.querySelector('.side-batch-head')?.textContent.includes('已选 2 项')", "group checkbox selected 2 web-shop threads")
            browser.picture(out / "side-batch.png")
            press(".side-batch-acts button", "结束 (2)")
            until("!!document.querySelector('.end-dlg-list') && document.querySelectorAll('.end-dlg-row').length === 2", "batch-end confirmation dialog opened")
            browser.picture(out / "side-end-dialog.png")
            value("Array.from(document.querySelectorAll('.end-dlg-row')).find(n => n.textContent.includes('结算页')).querySelector('input').click()")
            until("Array.from(document.querySelectorAll('.dlg-foot button')).some(b => b.textContent.trim() === '关闭 1 个对话')", "unchecked one thread in dialog")
            press(".dlg-foot button", "关闭 1 个对话")
            until("!document.querySelector('.dlg') && !document.querySelector('.side-batch')", "closed selected thread and exited multi-select")
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running').length === 2)", "2 live terminals remain after batch close")
            assert value("document.querySelectorAll('.proj .th-row').length") == 3, "closed thread stays listed as saved conversation"
            # Top active-strip tab close button closes an idle-open tab immediately without confirmation dialog
            value("Array.from(document.querySelectorAll('.active-strip .as-tab')).find(n => n.textContent.includes('整理周报')).querySelector('.as-tab-x').click()")
            until("!document.querySelector('.dlg') && fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running').length === 1)",
                  "top tab close button ended idle-open thread without modal")
            # Status shelf batch close for remaining open thread
            press(".view-switch button", "按状态")
            until("Array.from(document.querySelectorAll('.status-shelf .shelf-act')).some(b => b.textContent.trim() === '全部关闭')", "open status shelf exposes batch close")
            press(".status-shelf .shelf-act", "全部关闭")
            until("!!document.querySelector('.end-dlg-list') && document.querySelectorAll('.end-dlg-row').length === 1", "shelf batch-end dialog opened")
            press(".dlg-foot button", "关闭 1 个对话")
            until("!document.querySelector('.dlg') && fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.filter(t => t.state === 'running').length === 0)",
                  "all live terminals closed via status shelf")
            press(".view-switch button", "按项目")
            until("!document.querySelector('.side-live-bar') && document.querySelectorAll('.proj .th-row').length === 3",
                  "live bar hidden when no running threads remain and all 3 saved threads kept")
            assert errors() == "[]", errors()

            # ---- a compact desktop window (e.g. half-screen / high-DPI): sidebar and main console stay side by side
            browser.open(origin + "/console/", "document.querySelectorAll('.proj .th-row').length >= 3", "the console, compact desktop", width=780, height=700, deviceScaleFactor=1, mobile=False)
            assert value("getComputedStyle(document.querySelector('.col-side')).display") != "none"
            assert value("getComputedStyle(document.querySelector('.col-main')).display") != "none"

            # ---- a narrow window: the list, or what was opened from it
            browser.open(origin + "/console/", "document.querySelectorAll('.proj .th-row').length >= 3", "the list, narrow", width=390, height=844, deviceScaleFactor=1, mobile=True)
            assert value("getComputedStyle(document.querySelector('.col-main')).display") == "none"
            value("Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.textContent.includes('补充单元测试')).click()")
            until("getComputedStyle(document.querySelector('.col-side')).display === 'none' && !!document.querySelector('.thread-head')", "the conversation, narrow")
            assert value("document.documentElement.scrollWidth <= innerWidth"), "nothing wider than the window"
            browser.picture(out / "narrow.png")
            value("document.querySelector('.thread-head [title=更多操作]').click()")
            press(".ctx-item .ctx-label", "转为协作…")
            until("!!document.querySelector('.promote-plan')", "narrow promotion dialog")
            for width in (320, 390, 430):
                browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=True)
                until(f"innerWidth === {width}", "mobile viewport")
                assert value("[innerWidth,document.documentElement.clientWidth,document.documentElement.scrollWidth,document.body.scrollWidth]") == [width] * 4
                assert value("Array.from(document.querySelectorAll('.dlg,.dlg-body,.promote-plan,.team-row')).every(el=>el.scrollWidth<=el.clientWidth+1)")
                browser.picture(out / f"promote-{width}.png")
            press(".dlg-foot button", "取消")
            assert errors() == "[]", errors()

            # An empty Claude chat has an ID but no transcript until its first message.
            browser.ask("Emulation.setDeviceMetricsOverride", **WIDE)
            until("getComputedStyle(document.querySelector('.col-side')).display !== 'none'", "desktop sidebar visible again")
            value("document.querySelector('.new-btn').click()")
            until("!!document.querySelector('.new-page')", "new empty chat form")
            press(".new-page button", "开始")
            until("document.querySelector('.run-status')?.textContent === '等待消息' && document.querySelector('.tool-switch-btn')?.textContent.includes('Claude')", "empty Claude chat ready")
            original, = listed()
            assert original[2], original
            until("""(() => {
              const button = document.querySelector('.composer .tool-switch-btn');
              if (button?.getAttribute('aria-expanded') === 'false') button.click();
              return !!document.querySelector('.tool-switch-pop .tsp-row[data-model="sonnet"]');
            })()""", "empty chat model choices")
            value("(b => { b.value = '首条消息草稿'; b.dispatchEvent(new Event('input', {bubbles:true})); })(document.querySelector('.composer textarea'))")
            value("document.querySelector('.tool-switch-pop .tsp-row[data-model=\"sonnet\"]').click()")
            until("fetch('../api/terminal').then(r => r.json()).then(j => j.terminals.some(t => t.id !== %s && t.session && t.state === 'running' && t.model === 'sonnet'))" % q(original[0]),
                  "computer opened the empty conversation on Sonnet")
            until("!document.querySelector('.tool-switch-pop') && document.querySelector('.tool-switch-btn')?.textContent.includes('Sonnet') && document.querySelector('.composer textarea')?.value === '首条消息草稿'", "console follows the new model and keeps the draft")
            desktop_chat, = listed()
            assert desktop_chat[0] != original[0] and desktop_chat[2] != original[2], (original, desktop_chat)
            browser.picture(out / "empty-model-console.png")
            assert errors() == "[]", errors()

            browser.open(origin + "/chat/?id=" + desktop_chat[0], "document.getElementById('params-btn')?.hidden === false", "empty chat on phone",
                         width=390, height=844, deviceScaleFactor=1, mobile=True)
            until("document.getElementById('standing')?.textContent === '等你的消息'", "phone chat ready")
            value("(b => { b.value = '手机首条消息草稿'; b.dispatchEvent(new Event('input')); })(document.getElementById('box'))")
            value("document.getElementById('params-btn').click()")
            press("dialog.rs[open] .rs-row", "工具默认")
            until("new URLSearchParams(location.search).get('id') !== %s && document.getElementById('box')?.value === '手机首条消息草稿'" % q(desktop_chat[0]),
                  "phone follows the new model and keeps the draft")
            assert value("document.documentElement.scrollWidth <= innerWidth")
            browser.picture(out / "empty-model-phone.png")
            value("document.getElementById('write').requestSubmit()")
            until("document.querySelector('.user:not(.going)')?.textContent.includes('手机首条消息草稿')", "first message reaches the switched chat")
            assert errors() == "[]", errors()

            # Convert a saved conversation with two real CLI protocol stand-ins. The original session edits.
            saved_row = "Array.from(document.querySelectorAll('.proj .th-row')).find(n => n.querySelector('.th-title')?.textContent === '结算页金额多一位小数')"
            browser.open(origin + "/console/", "!!document.querySelector('.proj .th-row')", "projects for promotion", **WIDE)
            # The empty-chat model switches above can push the saved chat below the visible history limit.
            value("document.querySelectorAll('.proj .th-more').forEach(b => { if (b.textContent.includes('更早的')) b.click(); })")
            until(f"!!{saved_row}", "saved chat for promotion")
            value(saved_row + ".click()")
            until("document.querySelector('.head-title')?.textContent === '结算页金额多一位小数' && !!document.querySelector('.head-actions .promote-btn')", "saved chat eligible")
            press(".head-actions .promote-btn", "转为协作")
            until("document.querySelector('.promote-source')?.innerText.includes('恢复原对话')", "will resume saved editor")
            press(".promote-goals button", "论文精修")
            # Only these two tools have scripted panel responses.
            for wanted in (False, True):
                value("""Array.from(document.querySelectorAll('.promote-plan .team-row .chip')).filter(n =>
                    /Claude|Codex/.test(n.innerText) === %s && n.getAttribute('aria-pressed') !== '%s'
                ).forEach(n => n.click())""" % (json.dumps(wanted), json.dumps(wanted)))
            assert value("document.querySelectorAll('.promote-plan .chip.on').length") == 2
            press(".dlg-foot button", "开始会审")
            until("!!document.querySelector('.team-body')", "original chat promoted")
            try:
                until("document.querySelector('.thread-head')?.textContent.includes('已完成')", "editor received both reviews")
            except AssertionError:
                browser.picture(out / "promotion-failed.png")
                print(value("document.querySelector('.team-body').innerText.slice(0, 1000)"))
                raise
            turns = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            reviews = [p for p in turns if p['text'].startswith('【协作任务 · 独立会审')]
            edits = [p for p in turns if p['text'].startswith('【协作任务 · 会审主笔')]
            assert len(reviews) == 2 and {p['tool'] for p in reviews} == {'claude', 'codex'}
            assert reviews[0]['text'] == reviews[1]['text'] and '当前论文' in reviews[0]['text'] and '回到 Claude 汇总确认' in reviews[0]['text']
            assert '优先审查表 2' not in reviews[0]['text']
            assert len(edits) == 1 and edits[0]['session'] == SAVED and all(p['session'] != SAVED for p in reviews)
            assert '已核对表图' in edits[0]['text'] and '已核对原稿' in edits[0]['text']
            assert value("((el) => el.scrollWidth <= el.clientWidth + 1)(document.querySelector('.head-main .chip'))")
            browser.picture(out / "promoted-team.png")
            # 自动任务: made from an example, begun at once, its answer read, and removed
            press(".side-nav .nav-label", "托管中心")
            until("document.querySelector('.hub-robots .home-sec h2')?.textContent === '自动任务'", "robots in the hub")
            press(".home-sec-head button", "新建自动任务")
            until("document.querySelectorAll('.dlg .robot-example').length === 4", "the examples of a new robot")
            value("document.querySelectorAll('.dlg .robot-example')[3].click()")
            until("document.querySelector('.dlg .robot-whole').textContent.includes('可指挥')", "an example that commands another AI")
            time.sleep(0.2)
            browser.picture(out / "robot-new.png")
            value("document.querySelectorAll('.dlg .robot-example')[0].click()")
            press(".dlg .chip", "Codex")
            until("document.querySelector('.dlg .robot-whole').textContent.startsWith('每天 09:30，Codex 在 ')", "said in a sentence")
            press(".dlg-foot button", "保存")
            until("!document.querySelector('.dlg') && document.querySelectorAll('.auto-grid .auto-card').length === 1", "the robot is listed")
            press(".auto-card-acts button", "立即执行")
            until("document.querySelector('.auto-card .auto-ok')?.textContent.includes('已完成')", "the robot is done")
            press(".auto-card-acts button", "记录")
            until("document.querySelector('.robot-run[open] .md-root')?.textContent.includes('已检查 3 个文件')", "its answer")
            time.sleep(0.2)
            browser.picture(out / "robot-runs.png")
            press(".dlg-foot button", "关闭")
            browser.picture(out / "robots.png")
            press(".auto-card-acts button", "编辑")
            press(".dlg-foot button", "删除"); press(".dlg-foot button", "确认删除")
            until("!document.querySelector('.dlg') && !document.querySelector('.auto-card')", "the robot is removed")
            assert errors() == "[]", errors()
        finally:
            if browser:
                browser.close()
            for process in (agent, relay):
                process.kill()
            homes.close()
    print("console: conversations listed once by project; menus with reasons; a saved one gone on with as a chat; shown on its own screen and back with the same conversation; hand-over; project picker and branch menu on top; a file's changes; narrow window")


if __name__ == "__main__":
    main()
