"""End-to-end browser check for Agent multi-reference chips and timed multi-AI crew.

    python tests/agent_references_check.py <chrome.exe> <output folder>
"""
import functools
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tools")]
from console_scale_check import Static  # noqa: E402
from readme_pictures import Browser  # noqa: E402


class MockRelay:
    def __init__(self):
        self.now = int(time.time() * 1000)
        self.work_calls = []
        self.conv_calls = []
        self.sessions = [
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "tool": "claude",
                "dir": "web-shop",
                "title": "核对结算页折扣与优惠券接口边界条件",
                "live": True,
                "status": "idle",
                "updated": self.now - 60_000,
                "ways": {"say": "claude-chat"},
                "reach": ["say"],
            },
            {
                "id": "22222222-2222-2222-2222-222222222222",
                "tool": "codex",
                "dir": "probe-app",
                "title": "探针线路切换时的断流重连与健康探测",
                "live": True,
                "status": "idle",
                "updated": self.now - 120_000,
                "ways": {"say": "codex-chat"},
                "reach": ["say"],
            },
            {
                "id": "33333333-3333-3333-3333-333333333333",
                "tool": "agy",
                "dir": "thesis",
                "title": "第三章实验表核对与英文摘要润色（等待确认）",
                "live": True,
                "status": "confirm",
                "ask": "允许覆盖 chapter3.tex 吗？",
                "updated": self.now - 30_000,
                "ways": {"say": "agy-chat"},
                "reach": ["say"],
            },
            {
                "id": "44444444-4444-4444-4444-444444444444",
                "tool": "claude",
                "dir": "web-shop",
                "title": "很长很长的第四段参考对话标题用来检验窄屏换行和截断不会撑出屏幕",
                "live": True,
                "status": "idle",
                "updated": self.now - 180_000,
                "ways": {"say": "claude-chat"},
                "reach": ["say"],
            },
        ]
        self.device = {
            "online": True,
            "enabled": True,
            "instance": "mock-inst-1",
            "shell": "PowerShell",
            "workspaces": ["web-shop", "probe-app", "thesis"],
            "tools": ["claude", "codex", "agy", "shell"],
            "features": [
                "work", "chains", "schedules", "robots", "robots-v2",
                "teams", "teams-v2", "teams-roster", "teams-models", "teams-effort",
                "teams-autonomy", "teams-multi-dir", "teams-auto-dir", "teams-status",
                "chat", "chat-agy", "schedule-days",
            ],
            "team_cards": [],
        }

    def handler(self):
        relay = self

        class Handler(Static):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

            def _send_json(self, obj, status=200):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path == "/api/session":
                    return self._send_json({"signed_in": True, "version": "2.14.4"})
                if path == "/api/terminal":
                    return self._send_json({
                        "rev": 1,
                        "device": relay.device,
                        "terminals": [],
                        "sessions": relay.sessions,
                    })
                return super().do_GET()

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                path = self.path.split("?", 1)[0]
                if path == "/api/conversation":
                    relay.conv_calls.append(body)
                    return self._send_json({"ok": True, "status": "sent"})
                if path == "/api/work":
                    relay.work_calls.append(body)
                    action = body.get("action")
                    if action == "chains":
                        return self._send_json({"chains": []})
                    if action == "schedules":
                        return self._send_json({"schedules": []})
                    if action == "robots":
                        return self._send_json({"robots": []})
                    if action == "teams":
                        return self._send_json({"teams": []})
                    if action == "team_start":
                        item = body.get("item", {})
                        return self._send_json({
                            "team": {
                                "id": item.get("id", "t1"),
                                "dir": item.get("dir", "web-shop"),
                                "dirs": item.get("dirs", []),
                                "goal": item.get("goal", ""),
                                "context": item.get("context", ""),
                                "mode": item.get("mode", "lead"),
                                "state": "running",
                                "tools": item.get("tools", ["claude"]),
                                "log": [],
                            }
                        })
                    if action == "robot_set":
                        item = body.get("item", {})
                        return self._send_json({"robot": dict(item, on=True, next=relay.now + 3600_000)})
                    return self._send_json({"ok": True})
                return self._send_json({"error": "not found"}, 404)

        return Handler


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, *args):
        pass


def main():
    chrome, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    relay = MockRelay()
    with Server(("127.0.0.1", 0), relay.handler()) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = Browser(chrome, folder)
        origin = f"http://127.0.0.1:{server.server_port}"
        phone = dict(width=390, height=844, deviceScaleFactor=2, mobile=True)

        def write_goal(text):
            browser.value(
                "((t)=>{const n=document.getElementById('new-goal');n.value=t;n.dispatchEvent(new Event('input',{bubbles:true}));})(%s)"
                % json.dumps(text, ensure_ascii=False)
            )

        def open_picker_and_pick(substrings, shot=None):
            browser.until("!document.querySelector('dialog.rs')", "previous sheet gone")
            browser.value("document.getElementById('new-ref-add').click()")
            browser.until("!!document.querySelector('dialog.rs[open]:not(.closing) #ref-search') && document.querySelectorAll('dialog.rs[open]:not(.closing) .ref-picker-list .rs-row').length >= 4", "ref picker opened")
            for sub in substrings:
                browser.value(
                    "((s)=>{const r=[...document.querySelectorAll('dialog.rs[open]:not(.closing) .ref-picker-list .rs-row')].find(x=>x.innerText.includes(s)); if(!r) throw new Error('missing '+s); r.click();})(%s)"
                    % json.dumps(sub, ensure_ascii=False)
                )
            if shot:
                time.sleep(0.25)
                browser.picture(out / shot)
            browser.value("document.querySelector('dialog.rs[open]:not(.closing) #ref-picker-done').click()")
            browser.until("!document.querySelector('dialog.rs')", "ref picker closed")

        try:
            # 1) Pick 2 cross-project conversations -> multi-ref team dispatch with structured context + separate
            browser.open(origin + "/?tab=together&skin=pixel", "!!document.getElementById('new-ref-add')", "agent pixel", **phone)
            open_picker_and_pick(["结算页折扣", "探针线路"], shot="agent-refs-picker-390.png")
            assert browser.value("document.getElementById('new-send').textContent") == "开始（联动 2 个对象）"
            assert not browser.value("document.getElementById('new-broadcast').hidden"), "分别发送 offered for 2 sayable sessions"
            assert "2 个项目" in browser.value("document.getElementById('new-project').innerText")
            write_goal("把这两边接口对齐并补齐验证")
            time.sleep(0.2)
            browser.picture(out / "agent-refs-2-pixel-390.png")
            browser.value("document.getElementById('new-send').click()")
            browser.until("document.getElementById('home').dataset.tab === 'tasks'", "dispatched multi-ref task")
            starts = [c for c in relay.work_calls if c.get("action") == "team_start"]
            assert len(starts) == 1, starts
            item = starts[0]["item"]
            assert item["duplicate"] == "separate", item
            assert "11111111-1111-1111-1111-111111111111" in item.get("context", "") and "22222222-2222-2222-2222-222222222222" in item.get("context", ""), item
            assert set(item.get("dirs", [])) == {"web-shop", "probe-app"}, item

            # 2) Timed mode preserves multi-AI crew AND attaches references
            browser.open(origin + "/?tab=together&skin=paper", "!!document.getElementById('new-ref-add')", "agent paper", **phone)
            open_picker_and_pick(["结算页折扣", "探针线路"])
            browser.value("((s)=>{s.value='later';s.dispatchEvent(new Event('change',{bubbles:true}));})(document.getElementById('new-when'))")
            browser.until("!document.querySelector('.task-timing').hidden", "timing fields shown")
            assert browser.value("document.getElementById('new-send').textContent") == "保存定时任务"
            write_goal("每天巡检这两个对话的进展并继续推进")
            time.sleep(0.2)
            browser.picture(out / "agent-refs-timed-390.png")
            browser.value("document.getElementById('new-send').click()")
            browser.until("document.getElementById('new-goal').value === ''", "robot saved")
            robots = [c for c in relay.work_calls if c.get("action") == "robot_set"]
            assert len(robots) == 1, robots
            ritem = robots[0]["item"]
            assert len(ritem.get("crew", [])) >= 1, f"timed robot must keep multi-AI crew, got: {ritem}"
            assert "11111111-1111-1111-1111-111111111111" in ritem["text"] and "22222222-2222-2222-2222-222222222222" in ritem["text"], ritem

            # 3) Single non-waiting conversation -> sends directly without creating a new team card
            open_picker_and_pick(["结算页折扣"])
            browser.value("((s)=>{s.value='now';s.dispatchEvent(new Event('change',{bubbles:true}));})(document.getElementById('new-when'))")
            assert browser.value("document.getElementById('new-send').textContent") == "发送到原对话"
            assert not browser.value("document.getElementById('new-separate').hidden") and browser.value("document.getElementById('new-separate').textContent") == "作为参考新建"
            write_goal("顺便把错误提示改短")
            before_starts = len([c for c in relay.work_calls if c.get("action") == "team_start"])
            browser.value("document.getElementById('new-send').click()")
            browser.until("document.getElementById('new-goal').value === ''", "direct message sent")
            assert len([c for c in relay.work_calls if c.get("action") == "team_start"]) == before_starts, "must not start a duplicate team"
            assert relay.conv_calls and relay.conv_calls[-1]["session"] == "11111111-1111-1111-1111-111111111111", relay.conv_calls

            # 4) Single waiting conversation -> warns & disables direct send, allows 作为参考新建
            open_picker_and_pick(["等待确认"])
            assert browser.value("document.getElementById('new-send').disabled") is True
            assert "请先处理原确认" in browser.value("document.getElementById('new-send').textContent")
            assert "正在等确认" in browser.value("document.querySelector('.task-match-box.is-warn').innerText")
            assert not browser.value("document.getElementById('new-separate').disabled")

            # 5) 4 long-titled references at 390px pixel skin: zero overflow, textarea + send visible in viewport
            browser.open(origin + "/?tab=together&skin=pixel", "!!document.getElementById('new-ref-add')", "4 refs pixel", **phone)
            open_picker_and_pick(["结算页折扣", "探针线路", "等待确认", "很长很长的第四段"])
            time.sleep(0.25)
            metrics = browser.value("""(() => {
              const g = document.getElementById('new-goal').getBoundingClientRect();
              const s = document.getElementById('new-send').getBoundingClientRect();
              return {
                sw: document.documentElement.scrollWidth,
                cw: document.documentElement.clientWidth,
                chips: document.querySelectorAll('.task-ref-chip').length,
                goalVisible: g.top >= 0 && g.bottom <= innerHeight,
                sendVisible: s.top >= 0 && s.bottom <= innerHeight
              };
            })()""")
            assert metrics["sw"] <= metrics["cw"] + 1 and metrics["chips"] == 4 and metrics["goalVisible"] and metrics["sendVisible"], metrics
            browser.picture(out / "agent-refs-4-pixel-390.png")
            print("Agent references & timed multi-AI crew checks PASSED (all 5 acceptance cases)")
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    main()
