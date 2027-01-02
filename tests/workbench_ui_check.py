"""Small source-level guard for the workbench's compact defaults and readable titles."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
workbench = (ROOT / "android/src/io/github/kangwang42/remotecli/Workbench.java").read_text(encoding="utf-8")
tasks = (ROOT / "android/src/io/github/kangwang42/remotecli/TaskList.java").read_text(encoding="utf-8")
tidy = (ROOT / "android/src/io/github/kangwang42/remotecli/Tidy.java").read_text(encoding="utf-8")
kit = (ROOT / "android/src/io/github/kangwang42/remotecli/Kit.java").read_text(encoding="utf-8")
web = (ROOT / "web/app.js").read_text(encoding="utf-8")
index_html = (ROOT / "web/index.html").read_text(encoding="utf-8")
css = (ROOT / "web/app.css").read_text(encoding="utf-8")
activity = (ROOT / "android/src/io/github/kangwang42/remotecli/MainActivity.java").read_text(encoding="utf-8")
app_pages = (ROOT / "android/src/io/github/kangwang42/remotecli/AppPages.java").read_text(encoding="utf-8")

for name, label in (("waiting", "等我拍板"), ("running", "运行中"), ("fresh", "刚完成"), ("failed", "失败"), ("paused", "暂停")):
    assert f'fold(folds, "{name}", "{label}", board.{name}, true)' in tasks, f"the list must render the {label} group open by default"
assert tasks.index('fold(folds, "waiting"') < tasks.index('fold(folds, "running"') < tasks.index('fold(folds, "fresh"') < tasks.index('fold(folds, "failed"') < tasks.index('fold(folds, "paused"') < \
    tasks.index('fold(folds, "done"'), "what needs the owner comes first; what is finished is folded at the foot"
assert all(f'fold(folds, "{name}"' in tasks for name in ("teams", "done", "scheduled", "quiet")) and "unfolded = new HashSet" in tasks and "collapsed = new HashSet" in tasks, \
    "finished collaborations, completed chats, scheduled and history start folded while active work starts open"
assert "kit.title(project.name" in workbench, "project names may take two lines"
assert "view.setMaxLines(2)" in kit, "the title view must retain two lines before ellipsis"
assert "TALKS = 16" in workbench, "project drawer must show 16 conversations by default"
assert "shown = 16" in web and "projectFolds = { active: true, live: true, history: true, ended: false }" in web, "project pages must start with 16 history entries and keep only historical terminal folded"
assert 'id="p-ended"' in index_html and 'data-fold="ended"' in index_html and 'aria-expanded="false"' in index_html, "历史终端 folds away like 历史对话"
assert "applyProjectFold('ended')" in web, "the ended fold is applied when the project page is drawn"
assert ".section-head[data-fold].folded ~ :not(#hidden-history) { display: none; }" in css and "child.hidden = !open" not in web, "folding hides a section's body by style and leaves what draw() shows, the more buttons too, to draw()"
print("Workbench UI checks passed: groups in order, finished work folded, and two-line titles")
assert 'if (list.length() == 1) open(' not in activity, "a single computer must not bypass the app workbench"
assert 'shell.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1))' in activity, "app navigation must stay outside the scrolling content"
assert 'if (!project.name.isEmpty() && project.passes(' not in workbench, "unregistered conversations must be accessible in each computer group"
assert 'request != generation' in app_pages and 'CookieManager.getInstance().getCookie(origin)' in app_pages, "late responses must not replace a new screen or share another computer's cookie"
assert '"未连接电脑未计入"' in app_pages or '未连接电脑未计入' in app_pages, "partial aggregate statistics must say what is missing"
print("App shell guards passed: aggregate default, fixed navigation, unregistered groups, scoped requests and partial totals")
aggregate = (ROOT / "tests/android_aggregate_check.py").read_text(encoding="utf-8")
assert 'os.name == "nt"' in aggregate, "the JDK tools must be named for the runner's platform, not Windows only"
print("Android check runner guards passed: JDK tools are named for the host")
tabs = (ROOT / "android/src/io/github/kangwang42/remotecli/Tabs.java").read_text(encoding="utf-8")
assert 'if (web != null) { root.removeView(web); filePicker.cancel(); web.destroy();' not in activity, \
    "navigating away must not destroy the WebView: keep its session, bridge and scroll"
assert "onSaveInstanceState" in activity and "connectionBanner" in activity, \
    "a transient disconnect offers an inline retry, and process death restores the tab"
assert "new JSONArray(json)" in activity, "the custom key bridge must validate what the page sends"
assert "detachWeb()" in activity and "getParent() instanceof ViewGroup" in activity, \
    "the reusable WebView must be detached from its real parent, not from root"
assert "dp(44)" not in kit and "COMPLEX_UNIT_DIP, .7f * root()" not in tabs, \
    "touch targets are at least 48dp and tab labels follow the system font scale"
print("Android UI guards passed: one WebView, inline retry, state restore, 48dp and SP text")
assert (ROOT / "android/res/mipmap/ic_launcher.xml").is_file(), \
    "the launcher icon needs a default configuration, not only mipmap-anydpi-v26"
assert "reconnect(view, origin, health)" in activity and "reconnect(checked, origin, health)" in activity, \
    "WebView errors and asynchronous checks must retain their own page's health state"
assert 'if (!health.isActive() || web != failed || !"web".equals(screen)) return;' in activity, \
    "a queued reconnect from a retired page cannot stop the current page"
assert "again.setOnClickListener(v -> openPage(address, password, path))" in activity, \
    "retry must restart connection monitoring as well as reload the page"
assert "catch (IllegalStateException" in activity, \
    "a missing page bundle must answer with a message, not crash the app"
assert 'if (web == null || !"web".equals(screen)) return; bars(shade);' in activity, \
    "a detached page's late chrome() must not recolour the app's own bars"
print("Shell robustness guards passed: page health retained, missing bundle degrades, late chrome is screened")

teams_js = (ROOT / "web/teams.js").read_text(encoding="utf-8")
bridge_js = (ROOT / "web/terminal/bridge.js").read_text(encoding="utf-8")
assert 'optJSONArray("team_cards")' in workbench and 'optString("team")' in workbench, \
    "Workbench must parse device.team_cards and child team membership"
assert 'activity.together(task.url, "team", entry.id)' in workbench and 'openTask(new AggregateSessions.Thing(url, "", entry, kind))' in workbench, \
    "Workbench team cards must open existing team detail via activity.together"
java_states = (ROOT / "android/src/io/github/kangwang42/remotecli/AggregateSessions.java").read_text(encoding="utf-8")
assert 'case "team-verify": return "领队验收"' in java_states, \
    "legacy team phases retain their user-facing labels"
assert "teams-models" in teams_js and "team_models" in teams_js and "teams-effort" in teams_js and "成员在做" in teams_js and "member_sessions" in teams_js and "分工协作" in teams_js and "tasksOf(" in teams_js, \
    "Teams UI must support teams-models, teams-effort, the pieces of work a leader gave out and member_sessions history fallback"
assert "do=team&item=" in bridge_js, "Member chat back button must return to the parent team detail"
print("Collaboration parent card and model UI guards passed")
motion = (ROOT / "android/src/io/github/kangwang42/remotecli/Motion.java").read_text(encoding="utf-8")
quotas_java = (ROOT / "android/src/io/github/kangwang42/remotecli/QuotaLines.java").read_text(encoding="utf-8")
chat_js = (ROOT / "web/chat/chat.js").read_text(encoding="utf-8")
assert "areAnimatorsEnabled()" in motion and "FlowLineView" in motion, "Native motion helpers must respect animator scale and provide pipeline flow"
assert "QuotaLines.remaining(" in app_pages and "剩余额度" in app_pages and "barShare(" in quotas_java, "Native quota UI must display remaining percentage and remaining bar share"
assert "模型与常用参数" in app_pages and "params-btn" in chat_js and "RemoteRestart.paramsPage" in chat_js, "App and chat UI must expose visual model & parameter controls"
skins_js = (ROOT / "web/terminal/skins.js").read_text(encoding="utf-8")
chat_css = (ROOT / "web/chat/chat.css").read_text(encoding="utf-8")
sheet_css = (ROOT / "web/ui/sheet.css").read_text(encoding="utf-8")
assert "--vv-h" in skins_js and "--vv-top" in skins_js and "--kb-h" in skins_js and "--vv-h" in chat_css and "--kb-h" in sheet_css, "Soft-keyboard visualViewport sync must protect chat, sheets and modals"
stats_cs = (ROOT / "agent-windows/Stats.cs").read_text(encoding="utf-8")
stats_store = (ROOT / "android/src/io/github/kangwang42/remotecli/StatsStore.java").read_text(encoding="utf-8")
stats_charts = (ROOT / "android/src/io/github/kangwang42/remotecli/StatsCharts.java").read_text(encoding="utf-8")
me_js = (ROOT / "web/me.js").read_text(encoding="utf-8")
assert "LedgerVersion" in stats_cs and "SaveLedger" in stats_cs and "Agy(" in stats_cs, "Stats.cs must persist continuous ledger and include Antigravity CLI"
assert "StatsStore" in app_pages and "StatsCharts.DailyBarsView" in app_pages and "remote-ai-stats" in stats_store and "DailyBarsView" in stats_charts, "Android 我的 must cache stats continuously and render native 7-day chart"
assert "rcli:stats:v2:" in me_js and "token-card" in me_js and "avg-line" in me_js, "Embedded me.js must cache stats and render token breakdown and stacked daily bars"
print("Remaining quota, native motion, visual parameter, soft-keyboard viewport, and continuous stats guards passed")

# Agent opens the computer's page. The native task header starts an ordinary chat separately.
assert 'if ("together".equals(tab)) { dispatch(); return; }' in activity and 'together(on.contains(last) ? last : on.get(0))' in activity and \
    'void together(String address) { openPage(address, "", "/?tab=together"); }' in activity, "the tab opens the computer's page"
assert 'void startNew(String address) { openPage(address, "", "/?tab=tasks&new=1"); }' in activity and "activity.startNew(url)" in workbench, "a new conversation has a way of its own"
assert "buildTogether" not in app_pages and "dispatchCard" not in app_pages and '"team_start"' not in app_pages, "no second page of 协作"
assert '"任务", "项目", "Agent", "我的"' in tabs and "together: 'Agent'" in web and 'data-tab="together"><span class="glyph"></span><span>Agent</span>' in index_html, \
    "native and embedded tabs must both say Agent"
header = tasks.split("void build(LinearLayout page, boolean problem) {", 1)[1].split("page.addView(top);", 1)[0]
assert header.rstrip().endswith('top.addView(kit.circleAction(R.drawable.ic_plus, "新建对话", true, this::newConversation));'), \
    "the top-right button must start a chat even when the task list is populated"
assert 'activity.pick("新建对话", bench.reachable(), activity::startNew)' in tasks and 'kit.button("新建对话", 0, this::newConversation)' in tasks, \
    "the header and empty state must open the chat picker on a reachable computer"
assert 'work != null && !"done".equals(work) && "failed".equals(child.childStatus())' in tasks, \
    "failed subtasks of quiet history stay folded until requested"
print("One dispatch page guards passed")

aggregate = (ROOT / "android/src/io/github/kangwang42/remotecli/AggregateSessions.java").read_text(encoding="utf-8")
assert "String originOf(String savedUrl)" in workbench and "activity.activeOrigin(savedUrl)" in workbench
assert 'AggregateSessions.signature(snapshot.projects' in workbench and 'entry.teamPhase' in aggregate and 'entry.teamConfirm' in aggregate, \
    "refresh signatures must include how a collaboration stands"
assert all(f"board.counts.{name}" in tasks for name in ("waiting", "running", "paused", "failed", "done")) and "new AggregateSessions.BoardIndex(left)" in tasks, \
    "the numbers are counted once, from the lists that are shown"
assert 'taskId' in aggregate and 'childStatus()' in aggregate and 'seenChildren' in aggregate, \
    "native child rows must remain unique by task id and keep their status"
assert '"failed".equals(child.childStatus())' in tasks and 'small("重试"' in tasks and 'small("换 AI 接手"' in tasks, \
    "a failed piece is in sight and can be tried again or given to another AI"
assert all(word in tidy for word in ("UNDO_MS = 6000", '"team_archive"', '"team_remove"', '"delete"', '"hidden", true', "confirmSheet(")) and \
    "new SwipeRow(" in tasks and "bench.tasks.tidy.flush()" in activity, \
    "anything can be put away or deleted, asked before, undone after, and sent when the app is left"
print("Native task list guards passed: one count, failed pieces, archive, delete and undo")
