"""Small source-level guard for the workbench's compact defaults and readable titles."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
workbench = (ROOT / "android/src/io/github/kangwang42/remotecli/Workbench.java").read_text(encoding="utf-8")
kit = (ROOT / "android/src/io/github/kangwang42/remotecli/Kit.java").read_text(encoding="utf-8")
web = (ROOT / "web/app.js").read_text(encoding="utf-8")
index_html = (ROOT / "web/index.html").read_text(encoding="utf-8")
css = (ROOT / "web/app.css").read_text(encoding="utf-8")
activity = (ROOT / "android/src/io/github/kangwang42/remotecli/MainActivity.java").read_text(encoding="utf-8")
app_pages = (ROOT / "android/src/io/github/kangwang42/remotecli/AppPages.java").read_text(encoding="utf-8")

assert "RECENT = 2" in workbench, "the aggregate recent list must start with two conversations"
assert 'getBoolean("fold-" + section, !"active".equals(section))' in workbench, "running section starts expanded while opened and recent start folded"
assert workbench.index('"正在运行"') < workbench.index('"刚完成 · 未看"'), "running tasks must render above unread completions"
assert "kit.title(entry.shownTitle()" in workbench and "kit.title(project.name" in workbench, "aggregate titles must use the multi-line view"
assert "view.setMaxLines(2)" in kit, "the title view must retain two lines before ellipsis"
assert "TALKS = 16" in workbench, "project drawer must show 16 conversations by default"
assert "shown = 16" in web and "projectFolds = { active: false, live: false, history: false, ended: false }" in web, "project pages must start with 16 history entries and folded sections"
assert 'id="p-ended"' in index_html and 'data-fold="ended"' in index_html and 'aria-expanded="false"' in index_html, "历史终端 folds away like 历史对话"
assert "applyProjectFold('ended')" in web, "the ended fold is applied when the project page is drawn"
assert ".section-head[data-fold].folded ~ :not(#hidden-history) { display: none; }" in css and "child.hidden = !open" not in web, "folding hides a section's body by style and leaves what draw() shows, the more buttons too, to draw()"
print("Workbench UI checks passed: compact sections, two recent conversations, and two-line titles")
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
assert 'activity.together(task.url, "team", entry.id)' in workbench and 'activity.together(url, "team", entry.id)' in workbench, \
    "Workbench team cards must open existing team detail via activity.together"
java_states = (ROOT / "android/src/io/github/kangwang42/remotecli/AggregateSessions.java").read_text(encoding="utf-8")
assert 'AggregateSessions.label(kind)' in app_pages and 'case "team-verify": return "领队验收"' in java_states, \
    "AppPages team rows must keep the 领队验收 label for older computers"
assert "data.device.team_cards" in web and "teamCard(" in web, "Web lists must collapse team members into parent team cards"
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

# The bottom tab is native. Changes to the embedded together.js alone cannot replace it.
assert 'activity.appPage("together")' in workbench and all(
    f"{method}(String url)" in workbench for method in ("workspacesOf", "featuresOf", "chatToolsOf")
), "quick dispatch must be reachable from tasks and use the selected computer's capabilities"
together = app_pages.split("private void buildTogether(", 1)[1]
assert together.index("page.addView(dispatchCard()") < together.index("page.addView(decisions") < \
    together.index("page.addView(running") < together.index("page.addView(legacy"), \
    "native dispatch and decisions precede running tasks and folded legacy rules"
assert "heroCollabCard(" not in together and "robotAction(" not in together and "dp(44)" not in together
assert "if (!legacyOpen) return;" in together and "count == 0 && !errors ? View.GONE" in together, \
    "hide absent legacy rules and do not render their rows before expansion"
assert 'if (draftOpId.isEmpty())' in together and 'postWork(url, "team_start"' in together and \
    'put("auto_roster", true)' in together and 'put("tools", new JSONArray()' in together, \
    "retry with the draft ID and keep both roster and two-tool lead requests"
assert all(part in together for part in (
    '"teams-answer"', '"team_answer"', 'put("ask_id", askId)', 'String.valueOf(idx + 1)',
    'acting.add(key)', '"team_resume"', '!"decision".equals(team.optString("phase"))', '"robot_run"',
    'revision != device.revision',
)), "scope answers to the current question and prevent duplicate actions or stale computer results"
print("Native collaboration guards passed: dispatch, decisions, retries and folded legacy rules")

work = together.split("private JSONObject work(", 1)[1].split("private void postWork(", 1)[0]
assert "String originOf(String savedUrl)" in workbench and "activity.activeOrigin(savedUrl)" in workbench
assert work.index("bench.originOf(url)") < work.index("getCookie(origin)") < work.index('bench.post(origin + "/api/work", cookie, op)') \
    and app_pages.count('"/api/work"') == 1, "all work requests must resolve the active route and scope the cookie to it"
assert 'put("id", newId())' in work and 'String itemId = draftOpId;' in together and \
    'new JSONObject().put("id", itemId).put("mode", "lead")' in together, \
    "retry with a fresh operation receipt ID but keep the same team item ID"
resume = together.split("void refresh(String tab)", 1)[1].split("statsLive.clear()", 1)[0]
assert 'showSending();' in resume and 'send.setEnabled(!sending)' in together and 'goal.setEnabled(!sending)' in together, \
    "returning from the background must restore both dispatch controls"
signature = workbench.split("private static String teamSignature(", 1)[1].split("private static Snapshot read(", 1)[0]
assert all(field in signature for field in ('"state"', '"phase"', 'confirm', '"updated"', '"task_counts"', '"waiting_question"', '"ask_id"'))
assert 'teamSignatures.put(card.optString("id"), teamSignature(card, confirm))' in workbench and \
    '!before.teamSignatures.equals(answer.teamSignatures)' in workbench and \
    'activity.appPages.deviceChanged(url, reload, teamsChanged)' in workbench and \
    'if (teamsChanged) {' in together and 'loadTeams(device, generation)' in together and \
    'if (device.readingTeams)' in together and 'if (device.teamsDirty)' in together, \
    "coalesce team changes per computer and refresh questions without repeatedly loading other lists"
assert '"任务", "项目", "Agent", "我的"' in tabs and 'kit.bold("Agent", 26, kit.INK)' in app_pages, "the tab and its page are named Agent"
assert 'item.put("dirs", new JSONArray(folders))' in together and 'put("dir", folders.get(0))' in together and \
    'folders.size() > 1 && !can.contains("teams-multi-dir")' in together and "MOST_PROJECTS = 8" in app_pages, \
    "several projects go out together only to a computer that takes them, with the first as the main one"
assert 'optJSONArray("dirs")' in together and 'item.optString("dir")' in together, "a task without dirs still names its project"
choose = together.split("private void choose(", 1)[1].split("private void pickProjects(", 1)[0]
assert "if (dirs.equals(chosen)) return;" in choose and 'draftOpId = "";' in choose, "other projects make another task, not a retry"
dispatch_card = together.split("private LinearLayout dispatchCard(", 1)[1].split("private TextView quiet(", 1)[0]
assert dispatch_card.count("kit.solidInk()") == 1 and "accentSoft" not in dispatch_card and "定时自动" not in dispatch_card and \
    "goal.setBackground(null)" in dispatch_card, "the card has one solid button, a frameless input and no rare tools"
print("Agent task page guards passed: name, several projects and one main action")
print("Native collaboration lifecycle, active route, operation IDs and question polling guards passed")
