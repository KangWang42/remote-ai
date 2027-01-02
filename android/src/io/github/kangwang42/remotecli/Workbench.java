package io.github.kangwang42.remotecli;

import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.view.Gravity;
import android.view.View;
import android.webkit.CookieManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.ScrollView;
import android.os.Bundle;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * What the computers say, asked again every few seconds, and what is asked of them. 任务 is drawn from it by TaskList;
 * 项目 is drawn here: each computer with its projects and their conversations.
 */
final class Workbench {
    /** What one computer answered last: "on", "off" or "key" (sign in again), a line about it, and its projects. */
    private static final class Snapshot {
        final String state, line;
        final List<AggregateSessions.Project> projects;
        final boolean marks;        // the computer keeps what is said of single conversations: pinned, hidden
        final Set<String> can = new HashSet<>();        // what else the computer says it does: "delete", "projects"
        JSONArray teams = new JSONArray(), robots = new JSONArray();
        long fetched;
        String inventory = "";
        String rawTerminalJson = "";
        long rawAt;
        List<String> tools = new ArrayList<>();         // the AIs this computer has
        int days;       // finished conversations stand under 已归档 after so many days (0: never)
        String origin;
        final List<Long> agyStarts = new ArrayList<>();
        final List<QuotaLines.Reading> quotas = new ArrayList<>();      // how much of each tool's limits is used (device.quotas)
        Snapshot(String state, String line, List<AggregateSessions.Project> projects, boolean marks) { this.state = state; this.line = line; this.projects = projects; this.marks = marks; }
    }
    String originOf(String savedUrl) {
        String origin = activity.activeOrigin(savedUrl);
        return origin == null || origin.isEmpty() ? savedUrl : origin;
    }
    Set<String> featuresOf(String url) {
        Snapshot one = snapshots.get(url);
        return one == null ? Collections.emptySet() : Collections.unmodifiableSet(one.can);
    }
    /** Null while connecting, empty when ready, otherwise the reason the device is unavailable. */
    String connectionProblem(String url) {
        Snapshot one = snapshots.get(url);
        return one == null ? null : "on".equals(one.state) ? "" : one.line;
    }
    void invalidateWork(String url) {
        Snapshot snap = snapshots.get(url);
        if (snap != null) snap.fetched = 0;
        if (pending.contains(url)) activity.ticker.postDelayed(() -> invalidateWork(url), 300);
        else refresh();
    }
    List<AggregateSessions.Thing> workOf(String url, String name) {
        List<AggregateSessions.Thing> items = new ArrayList<>();
        Snapshot snap = snapshots.get(url);
        if (snap == null) return items;
        Map<String, Long> looked = seen(url);
        for (AggregateSessions.Project project : snap.projects) {
            for (List<AggregateSessions.Entry> rows : java.util.Arrays.asList(project.active, project.ended, project.history, project.children)) {
                for (AggregateSessions.Entry entry : rows) {
                    if (rows == project.history && entry.live && !entry.team) continue;
                    String kind = rows == project.ended ? "ended" : entry.kind(looked);
                    AggregateSessions.Thing item = new AggregateSessions.Thing(url, name, entry, kind);
                    item.offline = !"on".equals(snap.state);
                    item.days = snap.days;
                    item.fresh = entry.fresh(kind, looked, System.currentTimeMillis());
                    items.add(item);
                }
            }
        }
        return items;
    }
    private boolean shown() { return activity.showing("home") || activity.showing("projects"); }
    /** Latest raw /api/terminal JSON for instant WebView first paint when opening Agent on this origin. */
    String cachedTerminalJson(String savedUrl, String origin) {
        if (savedUrl == null || savedUrl.isEmpty() || origin == null || origin.isEmpty()) return "";
        Snapshot s = snapshots.get(savedUrl);
        if (s == null || s.rawTerminalJson == null || s.rawTerminalJson.isEmpty()) return "";
        if (!origin.equals(s.origin)) return "";
        if (System.currentTimeMillis() - s.rawAt > 300_000L) return "";
        return s.rawTerminalJson;
    }

    /** The computers that answer now; all of them while none has been heard of yet. */
    List<String> reachable() {
        List<String> all = new ArrayList<>(), on = new ArrayList<>();
        JSONArray list = activity.computers();
        for (int i = 0; i < list.length(); i++) {
            JSONObject computer = list.optJSONObject(i);
            if (computer == null) continue;
            String url = computer.optString("url");
            Snapshot snapshot = snapshots.get(url);
            all.add(url);
            if (snapshot != null && "on".equals(snapshot.state)) on.add(url);
        }
        return snapshots.isEmpty() ? all : on;
    }
    void organize() {
        List<String> computers = new ArrayList<>();
        for (String url : reachable()) {
            Snapshot snapshot = snapshots.get(url);
            if (snapshot != null && snapshot.can.contains("organize")) computers.add(url);
        }
        if (computers.isEmpty()) {
            android.widget.Toast.makeText(activity, "暂无在线电脑支持对话整理", android.widget.Toast.LENGTH_SHORT).show();
            return;
        }
        activity.pick("整理哪台电脑的对话", computers, url -> activity.organize(url, "", ""));
    }
    /** How many things wait for an answer, on every computer: said on the tab of 任务. */
    private int waiting() {
        int waiting = 0;
        for (Map.Entry<String, Snapshot> one : snapshots.entrySet()) waiting += AggregateSessions.counts(one.getValue().projects, seen(one.getKey()))[0];
        return waiting;
    }
    private static final int SHOWN = 4, TALKS = 16;

    private final MainActivity activity;
    private final Kit kit;
    private final Map<String, Snapshot> snapshots = new HashMap<>();
    private final Map<String, LinearLayout> holders = new HashMap<>();
    private final Map<String, String> marks = new HashMap<>();
    private final Set<String> pending = new HashSet<>(), ending = new HashSet<>(), expanded = new HashSet<>(), collapsed = new HashSet<>(), unfolded = new HashSet<>();
    private final Runnable tick = this::refresh;
    private JSONObject seen;
    private TextView summary;
    final TaskList tasks;

    Workbench(MainActivity activity, Kit kit) { this.activity = activity; this.kit = kit; this.tasks = new TaskList(activity, kit, this); }

    // ---- which finished work the user has already looked at: {record-key: {terminal, conversation or task: when}}
    private JSONObject seenAll() {
        if (seen == null) try { seen = new JSONObject(activity.prefs.getString("seen", "{}")); } catch (Exception broken) { seen = new JSONObject(); }
        return seen;
    }
    /** Stable bucket key for a computer's read marks: record ID survives line/route switches, falling back to URL. */
    private String seenKey(String url) {
        JSONArray list = activity.computers();
        for (int i = 0; i < list.length(); i++) {
            JSONObject item = list.optJSONObject(i);
            if (item == null || !url.equals(item.optString("url"))) continue;
            String id = item.optString("id");
            if (!id.isEmpty()) return "id:" + id;
        }
        return url;
    }
    private Map<String, Long> seen(String url) {
        Map<String, Long> map = new HashMap<>();
        String key = seenKey(url);
        JSONObject all = seenAll();
        JSONObject one = all.optJSONObject(key);
        if (one != null) for (java.util.Iterator<String> keys = one.keys(); keys.hasNext(); ) { String k = keys.next(); map.put(k, one.optLong(k)); }
        if (!key.equals(url)) {
            JSONObject legacy = all.optJSONObject(url);
            if (legacy != null) {
                try {
                    if (one == null) all.put(key, one = new JSONObject());
                    for (java.util.Iterator<String> keys = legacy.keys(); keys.hasNext(); ) {
                        String k = keys.next();
                        long v = Math.max(one.optLong(k), legacy.optLong(k));
                        one.put(k, v);
                        map.put(k, v);
                    }
                    all.remove(url);
                    activity.prefs.edit().putString("seen", all.toString()).apply();
                } catch (Exception ignored) { }
            }
        }
        return map;
    }
    /** Called when a terminal is opened here, and by the terminal/chat page while it is on screen. */
    void markSeen(String url, String id, long at) {
        if (id == null || !id.matches("[\\w.:-]{8,100}")) return;
        long effective = at > 0 ? at : System.currentTimeMillis();
        String key = seenKey(url);
        try {
            JSONObject one = seenAll().optJSONObject(key);
            if (one == null) seenAll().put(key, one = new JSONObject());
            if (effective <= one.optLong(id)) return;
            one.put(id, effective);
            activity.prefs.edit().putString("seen", seenAll().toString()).apply();
        } catch (Exception ignored) { }
    }
    /** Best-effort server-side read acknowledgement (`action: "seen"`), ignored silently on older relays. */
    private void syncSeen(String url, List<String> ids, long at) {
        if (ids == null || ids.isEmpty()) return;
        final List<String> targets = new ArrayList<>();
        for (String id : ids) if (id != null && id.matches("[a-f0-9]{32}")) targets.add(id);
        if (targets.isEmpty()) return;
        activity.net.execute(() -> {
            try {
                JSONObject op = new JSONObject()
                    .put("id", UUID.randomUUID().toString().replace("-", ""))
                    .put("action", "seen");
                if (targets.size() == 1) {
                    op.put("terminal", targets.get(0));
                    if (at > 0) op.put("at", at);
                } else {
                    JSONArray arr = new JSONArray();
                    for (int i = 0; i < Math.min(200, targets.size()); i++) arr.put(targets.get(i));
                    op.put("terminals", arr);
                }
                postWithFailover(url, "/api/terminal", op, 6000);
            } catch (Exception ignored) { }
        });
    }
    /** What is listed as just finished has been looked at. */
    void read(List<AggregateSessions.Thing> tasks) {
        Map<String, List<String>> terminals = new HashMap<>();
        long at = tasks.size() == 1 ? tasks.get(0).entry.at : 0;
        for (AggregateSessions.Thing task : tasks) {
            AggregateSessions.Entry entry = task.entry;
            markSeen(task.url, entry.id, entry.terminal ? entry.at : System.currentTimeMillis());
            if (entry.terminal && (entry.done || "done".equals(task.kind))) terminals.computeIfAbsent(task.url, url -> new ArrayList<>()).add(entry.id);
        }
        for (Map.Entry<String, List<String>> one : terminals.entrySet()) syncSeen(one.getKey(), one.getValue(), at);
    }
    /** Forgets terminals that no longer exist, and computers that were removed. */
    private void prune(String url, Set<String> alive) {
        String key = seenKey(url);
        JSONObject one = seenAll().optJSONObject(key);
        if (one == null) return;
        List<String> gone = new ArrayList<>();
        for (java.util.Iterator<String> keys = one.keys(); keys.hasNext(); ) { String k = keys.next(); if (!alive.contains(k)) gone.add(k); }
        if (gone.isEmpty()) return;
        for (String k : gone) one.remove(k);
        activity.prefs.edit().putString("seen", seenAll().toString()).apply();
    }
    void forget(String url) { forget(url, ""); }
    void forget(String url, String recordId) {
        snapshots.remove(url); expanded.remove(url); collapsed.remove(url);
        boolean changed = seenAll().remove(url) != null;
        if (recordId != null && !recordId.isEmpty() && seenAll().remove("id:" + recordId) != null) changed = true;
        if (changed) activity.prefs.edit().putString("seen", seenAll().toString()).apply();
    }

    // ---- the screens: 任务, or 项目
    View build(String tab, String problem) {
        boolean onTasks = "home".equals(tab);
        JSONArray list = activity.computers();
        LinearLayout page = kit.page("home".equals(tab) && list.length() > 0 ? 4 : 16);
        holders.clear(); marks.clear(); summary = null;
        tasks.leave();

        if (!onTasks || list.length() == 0) {
            summary = kit.standing(list.length() == 0 ? "还没有添加电脑" : "正在连接…");
            View addBtn = list.length() == 0 ? null : kit.framedIconButton(R.drawable.ic_plus, "添加电脑", kit.INK, this::addComputer);
            page.addView(kit.head(onTasks ? "任务" : "项目", list.length() == 0 ? summary : null, addBtn));
        }

        if (!problem.isEmpty()) {
            LinearLayout banner = kit.column();
            banner.setPadding(kit.dp(16), kit.dp(14), kit.dp(16), kit.dp(14));
            banner.setBackground(kit.shape(kit.badSoft(), 0, 10));
            banner.addView(kit.text(problem, 14, kit.INK));
            page.addView(banner, kit.below(14));
        }

        if (list.length() == 0) {
            page.addView(welcome(), kit.below(20));
            page.addView(kit.button("扫码添加电脑", 0, activity::scan), kit.below(20));
            page.addView(kit.button("手动输入地址", 1, () -> activity.add("")), kit.below(10));
        } else if (onTasks) {
            tasks.build(page, !problem.isEmpty());
        } else {
            for (int i = 0; i < list.length(); i++) {
                JSONObject computer = list.optJSONObject(i);
                if (computer == null) continue;
                LinearLayout holder = kit.column();
                holders.put(computer.optString("url"), holder);
                page.addView(holder, kit.below(i == 0 ? 18 : 16));
                drawComputer(computer);
            }
            TextView more = kit.semibold("＋ 添加电脑", 14.5f, kit.MUTED);
            more.setGravity(Gravity.CENTER); more.setMinHeight(kit.dp(54));
            GradientDrawable dashed = kit.shape(kit.PANEL, 0, 10);
            dashed.setStroke(kit.dp(1), kit.LINE, kit.dp(5), kit.dp(4));
            more.setBackground(dashed);
            kit.press(more, this::addComputer);
            page.addView(more, kit.below(14));
            page.addView(kit.text("凭地址和密码即可操作这台电脑上的终端，请妥善保管。", 12.5f, kit.MUTED), kit.below(18));
        }
        activity.message = kit.text("", 13, kit.MUTED);
        page.addView(activity.message);
        draw();
        return page;
    }

    private View welcome() {
        LinearLayout card = kit.cardBox(10);
        card.setPadding(kit.dp(18), kit.dp(18), kit.dp(18), kit.dp(20));
        card.addView(kit.bold("连接第一台电脑", 17, kit.INK));
        String[] steps = { "在电脑上安装并打开 Remote AI", "点下面的“扫码添加电脑”，对准电脑窗口里的二维码", "连上后选一个项目，新建对话" };
        for (int i = 0; i < steps.length; i++) {
            LinearLayout row = new LinearLayout(activity);
            TextView number = kit.bold(String.valueOf(i + 1), 12.5f, kit.accentInk());
            number.setGravity(Gravity.CENTER); number.setBackground(kit.shape(kit.accentSoft(), 0, 12));
            row.addView(number, new LinearLayout.LayoutParams(kit.dp(24), kit.dp(24)));
            TextView step = kit.text(steps[i], 14.5f, kit.INK);
            step.setPadding(kit.dp(12), kit.dp(1), 0, 0);
            row.addView(step, new LinearLayout.LayoutParams(0, -2, 1));
            card.addView(row, kit.below(14));
        }
        return card;
    }
    private View heading(String title, String note) {
        LinearLayout row = kit.row();
        row.setPadding(kit.dp(4), 0, kit.dp(4), 0);
        row.addView(kit.semibold(title, 13, kit.MUTED), new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(kit.text(note, 12, kit.MUTED));
        return row;
    }
    private void addComputer() {
        kit.sheet("添加电脑", "", new String[]{"扫码添加", "手动输入地址"}, new String[]{"对准电脑端窗口里的二维码", "填写电脑端窗口里显示的地址和密码"}, -1,
            which -> { if (which == 0) activity.scan(); else activity.add(""); });
    }

    // ---- asking the computers
    /** Asks every computer what is running; repeats while this screen is shown. */
    void refresh() {
        activity.ticker.removeCallbacks(tick);
        if (!activity.onTabs()) return;
        JSONArray list = activity.computers();
        for (int i = 0; i < list.length(); i++) {
            final JSONObject computer = list.optJSONObject(i);
            if (computer == null) continue;
            final String url = computer.optString("url");
            final String recordId = computer.optString("id");
            if (!pending.add(url)) continue;
            Snapshot previous = snapshots.get(url);
            activity.net.execute(() -> {
                String state = "off", line = "无法连接：电脑未开机，或地址已变更";
                JSONObject data = null;
                String rawJson = "";
                String origin = originOf(url);
                for (int attempt = 0; attempt < 2; attempt++) {
                    String cookie = CookieManager.getInstance().getCookie(origin);
                    HttpURLConnection connection = null;
                    boolean whole = false;
                    try {
                        connection = (HttpURLConnection) new URL(origin + "/api/terminal").openConnection();
                        connection.setConnectTimeout(4000); connection.setReadTimeout(8000); connection.setUseCaches(false);
                        connection.setInstanceFollowRedirects(false);
                        if (cookie != null) connection.setRequestProperty("Cookie", cookie);
                        int code = connection.getResponseCode();
                        if (code == 401) {
                            if (attempt == 0 && !origin.equals(url) && activity.routes != null && activity.routes.ensureDirectCookie(recordId, origin)) continue;
                            state = "key"; line = "需要重新扫码登录"; break;
                        } else if (code != 200) {
                            line = "电脑没有响应（" + code + "）";
                        } else {
                            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                            try (InputStream input = connection.getInputStream()) {
                                byte[] part = new byte[16384]; int n;
                                while ((n = input.read(part)) > 0) {
                                    if (bytes.size() + n > 4000000) throw new Exception("返回内容过大");
                                    bytes.write(part, 0, n);
                                }
                            }
                            whole = true;
                            rawJson = bytes.toString("UTF-8");
                            data = new JSONObject(rawJson);
                            break;
                        }
                    } catch (Exception unreachable) { /* try alternate route once before marking "off" */ }
                    finally { if (connection != null && !whole) connection.disconnect(); }
                    if (attempt == 0 && activity.routes != null && !recordId.isEmpty()) {
                        String next = activity.routes.failover(recordId, url, origin);
                        if (!next.isEmpty() && !next.equals(origin)) { origin = next; continue; }
                    }
                    break;
                }
                if (data != null && activity.routes != null && !recordId.isEmpty()) {
                    JSONObject device = data.optJSONObject("device");
                    if (device != null && device.optBoolean("online")) activity.routes.learnFromDevice(recordId, url, origin, device);
                }
                // Parse and group the inventory on the network worker. Read marks belong to the UI thread.
                Set<String> alive = new HashSet<>();
                Snapshot answer = inventory(data, alive, previous, origin, state, line);
                answer.origin = origin;
                if (!rawJson.isEmpty()) { answer.rawTerminalJson = rawJson; answer.rawAt = System.currentTimeMillis(); }
                else if (previous != null && origin.equals(previous.origin)) { answer.rawTerminalJson = previous.rawTerminalJson; answer.rawAt = previous.rawAt; }
                activity.runOnUiThread(() -> {
                    pending.remove(url);
                    if ("on".equals(answer.state)) prune(url, alive);
                    snapshots.put(url, answer);
                    if ("on".equals(answer.state)) activity.maybePreloadAgent(url);
                    activity.waiting(waiting());
                    if (activity.showing("me")) activity.appPages.drawQuotas();
                    if (!shown()) return;
                    drawComputer(computer); draw();
                });
            });
        }
        activity.ticker.postDelayed(tick, 6000);
    }
    void stop() { activity.ticker.removeCallbacks(tick); }

    // The overview has counts only. Read the full lists once per computer on change, never per card.
    private Snapshot inventory(JSONObject data, Set<String> alive, Snapshot previous, String origin, String state, String line) {
        JSONObject device = data == null ? null : data.optJSONObject("device");
        if (device == null || !device.optBoolean("online") || !device.optBoolean("enabled")) {
            Snapshot gone = data == null ? new Snapshot(state, line, Collections.emptyList(), false) : read(data, alive);
            if (previous == null || "key".equals(gone.state)) return gone;
            Snapshot kept = new Snapshot(gone.state, gone.line, previous.projects, false);
            kept.teams = previous.teams; kept.robots = previous.robots; kept.days = previous.days;
            return kept;
        }
        String mark = device.optString("instance") + device.optString("team_cards");
        long now = System.currentTimeMillis();
        boolean fetch = previous == null || !mark.equals(previous.inventory) || now - previous.fetched > 15000;
        JSONArray teams = previous == null ? new JSONArray() : previous.teams;
        JSONArray robots = previous == null ? new JSONArray() : previous.robots;
        List<String> can = strings(device.optJSONArray("features"));
        boolean retry = false;
        for (String action : new String[]{"teams", "robots"}) {
            if (!fetch || !can.contains(action)) continue;
            try {
                JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", "")).put("action", action);
                JSONArray list = post(origin + "/api/work", CookieManager.getInstance().getCookie(origin), op).getJSONArray(action);
                if ("teams".equals(action)) teams = list; else robots = list;
            } catch (Exception error) { retry = true; }
        }
        Snapshot snap = read(data, alive, teams, robots);
        snap.inventory = mark; snap.fetched = retry ? 0 : fetch ? now : previous.fetched;
        snap.teams = teams; snap.robots = robots;
        return snap;
    }
    private static void seat(AggregateSessions.Entry owner, JSONObject seat, String role) {
        if (seat == null) return;
        String session = seat.optString("session"), terminal = seat.optString("terminal");
        if (!session.isEmpty()) owner.roles.put(seat.optString("tool") + ":" + session, role);
        if (!terminal.isEmpty()) owner.roles.put(terminal, role);
    }
    private static Snapshot read(JSONObject data, Set<String> alive) {
        return read(data, alive, new JSONArray(), new JSONArray());
    }
    private static Snapshot read(JSONObject data, Set<String> alive, JSONArray full, JSONArray robots) {
        JSONObject device = data.optJSONObject("device");
        List<AggregateSessions.Project> none = Collections.emptyList();
        if (device == null || !device.optBoolean("online")) return new Snapshot("off", "电脑端程序没有在运行", none, false);
        if (!device.optBoolean("enabled")) return new Snapshot("off", "电脑端暂停了手机访问", none, false);
        boolean marks = false;
        JSONArray features = device.optJSONArray("features");
        for (int i = 0; features != null && i < features.length(); i++) marks |= "marks".equals(features.optString(i));
        ArrayList<String> names = new ArrayList<>();
        ArrayList<AggregateSessions.Entry> entries = new ArrayList<>();
        JSONArray folders = device.optJSONArray("workspaces");
        for (int i = 0; folders != null && i < folders.length(); i++) names.add(folders.optString(i));
        JSONArray projects = device.optJSONArray("projects");
        for (int i = 0; projects != null && i < projects.length(); i++) {
            JSONObject project = projects.optJSONObject(i);
            if (project != null) names.add(project.optString("name"));
        }
        for (boolean terminal : new boolean[]{true, false}) {
            JSONArray source = data.optJSONArray(terminal ? "terminals" : "sessions");
            for (int i = 0; source != null && i < source.length(); i++) {
                JSONObject entry = source.optJSONObject(i);
                if (entry == null) continue;
                alive.add(entry.optString("id"));
                AggregateSessions.Entry made = new AggregateSessions.Entry(terminal, entry.optString("id"), entry.optString("dir"),
                    entry.optString("title"), entry.optString("tool"), entry.optString("state"),
                    entry.optString("phase"), entry.optString("status"), entry.optBoolean("live"),
                    entry.optString("host"), entry.optString("terminal"), entry.optString("session"),
                    entry.optBoolean("done"), entry.optLong("phase_at"));
                JSONObject link = entry.optJSONObject("child");
                made.ownerTerminal = entry.optString("parent");
                made.taskId = entry.optString("task_id", entry.optString("task"));
                JSONObject limit = entry.optJSONObject("limit");
                if (limit != null) { made.limitState = limit.optString("state"); made.limitReset = limit.optLong("resets"); }
                made.child = link != null || !made.ownerTerminal.isEmpty() || !made.taskId.isEmpty() || "子任务".equals(entry.optString("kind"));
                if (link != null) {
                    made.ownerSession = link.optString("parent_tool") + ":" + link.optString("parent_session");
                    made.result = link.optString("said");
                    made.taskId = link.optString("task_id", made.taskId);
                    made.childState = link.optString("state"); made.childTitle = link.optString("title");
                }
                made.seenAt = terminal ? entry.optLong("seen_at") : 0L;
                made.said = entry.optString(terminal ? "said" : "last");
                if (terminal) made.askText = entry.optString("ask");
                JSONObject organized = entry.optJSONObject("organize");
                if (organized != null) {
                    made.organizedTitle = organized.optString("title");
                    made.originalTitle = organized.optString("original_title");
                    made.organizeSummary = organized.optString("summary");
                    made.organizeTags = strings(organized.optJSONArray("tags"));
                    made.followUp = organized.optBoolean("follow_up");
                }
                JSONArray reach = terminal ? null : entry.optJSONArray("reach");
                made.reached = reach != null;
                made.canTakeover = entry.optBoolean("can_takeover");
                JSONObject ways = entry.optJSONObject("ways");
                made.endWay = ways == null ? null : ways.optString("end");
                made.folder = entry.optString("folder");
                made.transport = entry.optString("transport");
                made.chat = terminal && "chat".equals(entry.optString("form"));
                made.now = terminal || entry.optBoolean("now", true);
                if (!terminal) {
                    made.origin = entry.optString("origin");
                    made.kind = entry.optString("kind");
                    made.pinned = entry.optBoolean("pinned");
                    made.hidden = entry.optBoolean("hidden");
                    JSONObject askObj = entry.optJSONObject("ask");
                    if (askObj != null) {
                        made.askId = askObj.optString("id");
                        made.askText = askObj.optString("text");
                    }
                    made.answerWay = ways != null && !ways.optString("answer").isEmpty() ? ways.optString("answer") : entry.optString("transport");
                    for (int way = 0; reach != null && way < reach.length(); way++) {
                        String w = reach.optString(way);
                        made.canSay |= "say".equals(w);
                        made.canAnswer |= "answer".equals(w);
                    }
                    if (!made.askId.isEmpty() && ("agy-desktop".equals(made.answerWay) || (ways != null && !ways.optString("answer").isEmpty()))) {
                        made.canAnswer = true;
                    }
                } else if (made.chat) {
                    JSONObject approval = entry.optJSONObject("approval");
                    if (approval != null) {
                        made.askId = approval.optString("id");
                        made.askText = approval.optString("text");
                        made.canAnswer = true;
                    }
                }
                made.shell = device.optString("shell");
                made.teamId = entry.optString("team");
                made.used = terminal ? (made.at > 0 ? made.at : entry.optLong("created")) : entry.optLong("updated");
                entries.add(made);
            }
        }
        Map<String, JSONObject> details = new java.util.LinkedHashMap<>(), cards = new java.util.LinkedHashMap<>();
        for (int i = 0; i < full.length(); i++) {
            JSONObject t = full.optJSONObject(i);
            if (t != null) details.put(t.optString("id"), t);
        }
        JSONArray teamCards = device.optJSONArray("team_cards");
        for (int i = 0; teamCards != null && i < teamCards.length(); i++) {
            JSONObject card = teamCards.optJSONObject(i);
            if (card == null || card.optString("id").isEmpty()) continue;
            cards.put(card.optString("id"), card);
        }
        alive.addAll(cards.keySet());
        if (cards.isEmpty()) cards.putAll(details);
        for (JSONObject card : cards.values()) {
            JSONObject detail = details.getOrDefault(card.optString("id"), card);
            Object rawConfirm = card.opt("confirm");
            boolean confirm = rawConfirm instanceof Boolean ? (Boolean) rawConfirm
                : rawConfirm instanceof String ? !((String) rawConfirm).isEmpty()
                : rawConfirm instanceof JSONObject;
            confirm |= card.optJSONObject("waiting_question") != null;
            Map<String, String> models = new java.util.LinkedHashMap<>();
            JSONObject rawModels = card.optJSONObject("models");
            if (rawModels != null) {
                for (java.util.Iterator<String> keys = rawModels.keys(); keys.hasNext(); ) {
                    String k = keys.next();
                    String v = rawModels.optString(k);
                    if (!k.isEmpty() && !v.isEmpty()) models.put(k, v);
                }
            }
            AggregateSessions.Entry team = AggregateSessions.Entry.teamCard(
                card.optString("id"), card.optString("dir"), card.optString("goal"),
                card.optString("mode"), card.optString("state"), card.optString("phase"),
                card.optString("note"), card.optLong("updated"), confirm,
                strings(card.optJSONArray("tools")), models, strings(card.optJSONArray("awaited")));
            team.workStatus = card.optString("status");
            team.shortTitle = card.optString("title", team.shortTitle);
            seat(team, card.optJSONObject("leader"), "领队");
            JSONArray former = card.optJSONArray("former");
            for (int f = 0; former != null && f < former.length(); f++) seat(team, former.optJSONObject(f), "前任领队");
            JSONArray log = detail.optJSONArray("log");
            if ("done".equals(team.state) || "decision".equals(team.teamPhase)) {
                for (int j = log == null ? -1 : log.length() - 1; j >= 0; j--) {
                    JSONObject step = log.optJSONObject(j);
                    if (step == null || !step.optString("who").matches("leader|结果|验收")) continue;
                    String text = step.optString("text").trim();
                    if (text.isEmpty() || text.startsWith("开始：") || text.startsWith("收到：")) continue;
                    team.said = "done".equals(team.state) ? text.split("(?<=[。！？])|\n", 2)[0] : text;
                    break;
                }
            }
            JSONArray pieces = detail.optJSONArray("tasks");
            for (int j = 0; pieces != null && j < pieces.length(); j++) {
                JSONObject part = pieces.optJSONObject(j);
                if (part == null || part.optString("task_id").isEmpty()) continue;
                String tid = part.optString("terminal"), sid = part.optString("session"), tool = part.optString("tool");
                AggregateSessions.Entry child = null;
                for (AggregateSessions.Entry e : entries) if (!e.team && (e.terminal ? !tid.isEmpty() && tid.equals(e.id) : !sid.isEmpty() && sid.equals(e.id) && tool.equals(e.tool))) {
                    child = e; if (e.running()) break;
                }
                if (child == null) {
                    boolean live = !tid.isEmpty() && !part.optBoolean("closed");
                    child = new AggregateSessions.Entry(live, live ? tid : sid, part.optString("dir", team.project), part.optString("title"), tool,
                        live ? "running" : "closed", "", "", false, "", "", sid, false, part.optLong("started"));
                    child.chat = true; entries.add(child);
                }
                child.child = true; child.teamId = team.id; child.taskId = part.optString("task_id");
                child.childState = part.optString("state"); child.childTitle = part.optString("title").split(" · ", 2)[0];
                child.result = part.optString("said", part.optString("question", part.optString("note")));
                seat(team, part, "子任务");
            }
            JSONObject taskCounts = card.optJSONObject("task_counts");
            team.teamWaiting = taskCounts == null ? 0 : taskCounts.optInt("waiting", 0);
            team.retryAt = card.optLong("retry_at");
            team.archived = card.optBoolean("archived");
            entries.add(team);
            JSONArray merged = card.optJSONArray("merged");
            for (int j = 0; merged != null && j < merged.length(); j++) {
                JSONObject old = merged.optJSONObject(j);
                if (old == null || cards.containsKey(old.optString("id"))) continue;
                AggregateSessions.Entry archived = AggregateSessions.Entry.teamCard(old.optString("id"), team.project, old.optString("title"), team.teamMode, old.optString("state"), "", "", 0, false, null, null, null);
                archived.archived = true; entries.add(archived);
            }
        }
        for (int i = 0; i < robots.length(); i++) {
            JSONObject robot = robots.optJSONObject(i);
            if (robot == null) continue;
            JSONObject last = robot.optJSONObject("last");
            String status = WorkState.robot(robot.optString("state"), last == null ? "" : last.optString("state"), robot.optBoolean("on"));
            AggregateSessions.Entry run = AggregateSessions.Entry.teamCard(robot.optString("id"), robot.optString("dir"), robot.optString("name", robot.optString("text")), "robot", status, "", last == null ? "" : last.optString("note"), robot.optLong("next"), false, Collections.singletonList(robot.optString("tool")), null, null);
            run.robot = true; run.workStatus = status;
            if (last != null) {
                seat(run, last, "自动任务");
                if (!last.optString("session").isEmpty()) run.roles.put(run.tool + ":" + last.optString("session"), "自动任务");
            }
            entries.add(run);
        }
        Map<String, AggregateSessions.Entry> saved = new HashMap<>();
        for (AggregateSessions.Entry entry : entries) if (!entry.terminal && !entry.team) saved.put(entry.tool + ':' + entry.id, entry);
        for (AggregateSessions.Entry entry : entries) if (entry.terminal && !entry.session.isEmpty()) {
            AggregateSessions.Entry original = saved.get(entry.tool + ':' + entry.session);
            if (original == null) continue;
            if (original.child) {
                entry.child = true;
                if (entry.taskId.isEmpty()) entry.taskId = original.taskId;
                if (entry.childState.isEmpty()) entry.childState = original.childState;
                if (entry.childTitle.isEmpty()) entry.childTitle = original.childTitle;
                if (entry.ownerSession.isEmpty()) entry.ownerSession = original.ownerSession;
                if (entry.result.isEmpty()) entry.result = original.result;
            } else if (entry.child) {
                original.child = true;
                original.ownerTerminal = entry.ownerTerminal;
                original.ownerSession = entry.ownerSession;
            }
            entry.pinned = original.pinned;
            entry.organizedTitle = original.organizedTitle;
            entry.originalTitle = original.originalTitle;
            entry.organizeSummary = original.organizeSummary;
            entry.organizeTags = original.organizeTags;
            entry.followUp = original.followUp;
        }
        List<AggregateSessions.Project> groups = AggregateSessions.projects(names, entries);
        Map<String, AggregateSessions.Project> byName = new HashMap<>();
        for (AggregateSessions.Project group : groups) byName.put(group.name, group);
        for (int i = 0; projects != null && i < projects.length(); i++) {
            JSONObject project = projects.optJSONObject(i);
            if (project == null) continue;
            AggregateSessions.Project group = byName.get(project.optString("name"));
            if (group == null) continue;
            group.told(strings(project.optJSONArray("tools")), strings(project.optJSONArray("kinds")));
            group.fixed = project.optBoolean("fixed");
        }
        // Both read and unread finished tasks count as open in this computer summary.
        int[] counts = AggregateSessions.counts(groups, null);
        List<String> parts = new ArrayList<>();
        if (counts[0] > 0) parts.add(counts[0] + " 个等我拍板");
        if (counts[1] > 0) parts.add(counts[1] + " 个已打开");
        if (counts[2] > 0) parts.add(counts[2] + " 个在执行");
        String line = !parts.isEmpty() ? android.text.TextUtils.join(" · ", parts) : counts[3] > 0 ? "在线 · " + counts[3] + " 个终端等待输入" : "在线 · 没有任务在运行";
        Snapshot read = new Snapshot("on", line, groups, marks);

        JSONArray starts = device.optJSONArray("agy_external");
        for (int i = 0; starts != null && i < starts.length(); i++) {
            long at = starts.optLong(i);
            if (at > 0) read.agyStarts.add(at);
        }
        for (int i = 0; features != null && i < features.length(); i++) read.can.add(features.optString(i));
        read.tools = strings(device.optJSONArray("tools"));
        read.days = device.optInt("auto_archive", 1);
        JSONArray quotas = device.optJSONArray("quotas");
        for (int i = 0; quotas != null && i < quotas.length(); i++) {
            JSONObject one = quotas.optJSONObject(i);
            if (one == null) continue;
            List<QuotaLines.Window> windows = new ArrayList<>();
            JSONArray told = one.optJSONArray("windows");
            for (int j = 0; told != null && j < told.length(); j++) {
                JSONObject w = told.optJSONObject(j);
                if (w != null) windows.add(new QuotaLines.Window(w.optString("name"), w.optDouble("used", 0), w.optLong("resets"), w.optString("group", "")));
            }
            JSONObject billing = one.optJSONObject("billing");
            String billingType = billing == null ? "" : billing.optString("type");
            String balance = "";
            if ("api".equals(billingType)) {
                String amount = billing.optString("balance"), unit = billing.optString("unit");
                if (!amount.isEmpty() && !unit.isEmpty()) balance = amount + " " + unit;
            } else if ("credits".equals(billingType)) {
                balance = billing.optBoolean("unlimited") ? "不限量" : billing.optString("balance") + " 点";
            }
            read.quotas.add(new QuotaLines.Reading(one.optString("tool"), one.optLong("at"), one.optString("why"), windows, billingType, balance));
        }
        return read;
    }
    /** What the computers that answer tell of the tools' limits: of each tool the newest. */
    List<QuotaLines.Reading> quotas() {
        List<QuotaLines.Reading> all = new ArrayList<>();
        for (Snapshot one : snapshots.values()) all.addAll(one.quotas);
        return QuotaLines.newest(all, System.currentTimeMillis() / 1000);
    }

    private void draw() {
        JSONArray list = activity.computers();
        int known = known(), online = online();
        if (known > 0 && summary != null)
            kit.stands(summary, list.length() == 1 ? (online == 1 ? "电脑在线" : "电脑离线") : online + " / " + list.length() + " 台在线", kit.MUTED, online > 0 ? kit.goodDot() : kit.BAD);
        List<AggregateSessions.Thing> things = new ArrayList<>();
        for (int i = 0; i < list.length(); i++) {
            JSONObject computer = list.optJSONObject(i);
            if (computer != null) things.addAll(workOf(computer.optString("url"), computer.optString("name")));
        }
        tasks.update(things);
    }

    // ---- what the list of tasks asks of it
    private Snapshot on(String url) { Snapshot one = snapshots.get(url); return one != null && "on".equals(one.state) ? one : null; }
    int known() { return snapshots.size(); }
    int online() { int online = 0; for (Snapshot one : snapshots.values()) if ("on".equals(one.state)) online++; return online; }
    private List<String> able(String feature) {
        List<String> all = new ArrayList<>();
        for (String url : reachable()) if (featuresOf(url).contains(feature)) all.add(url);
        return all;
    }
    boolean organizes() { return !able("organize").isEmpty(); }
    /** The computers that put finished work away by themselves. */
    List<String> tidies() { return able("tidy"); }
    int archiveDays(String url) { return snapshots.get(url).days; }
    /** The AIs a piece of a collaboration on this computer can be given to. */
    List<String> toolsOf(String url) {
        Snapshot one = snapshots.get(url);
        List<String> tools = new ArrayList<>();
        for (String tool : new String[]{"claude", "codex", "agy"}) if (one != null && one.tools.contains(tool)) tools.add(tool);
        return tools;
    }
    JSONObject teamOf(String url, String id) {
        Snapshot one = snapshots.get(url);
        for (int i = 0; one != null && i < one.teams.length(); i++) {
            JSONObject team = one.teams.optJSONObject(i);
            if (team != null && id.equals(team.optString("id"))) return team;
        }
        return null;
    }
    /** Antigravity CLI's own windows on the computers: only when they were started is known. */
    List<String> outside() {
        List<String> all = new ArrayList<>();
        for (Map.Entry<String, Snapshot> one : snapshots.entrySet()) {
            JSONObject computer = activity.computerByUrl(one.getKey());
            if ("on".equals(one.getValue().state)) for (long at : one.getValue().agyStarts) all.add((computer == null ? "" : computer.optString("name") + " · ") +
                java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.SHORT, java.text.DateFormat.SHORT).format(new java.util.Date(at)) + " 启动");
        }
        return all;
    }
    boolean ending(AggregateSessions.Thing task) { return ending.contains(task.url + '\n' + task.entry.id); }
    boolean marks(AggregateSessions.Thing task) { Snapshot one = on(task.url); return one != null && one.marks && !task.entry.conversation().isEmpty(); }
    boolean canSay(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        return !entry.team && !"confirm".equals(task.kind) && on(task.url) != null && (entry.terminal && "running".equals(entry.state) || entry.reached && entry.canSay);
    }
    boolean goesOn(AggregateSessions.Thing task) { try { return goOnWith(task) != null; } catch (org.json.JSONException broken) { return false; } }
    boolean ends(AggregateSessions.Thing task) { try { return endWith(task) != null; } catch (org.json.JSONException broken) { return false; } }
    /** Sends one operation and waits until the computer has done it; what went wrong is thrown in its words. */
    JSONObject send(String url, String path, JSONObject op) throws Exception {
        if (!op.has("id")) op.put("id", UUID.randomUUID().toString().replace("-", ""));
        JSONObject result = null;
        long deadline = System.nanoTime() + 45_000_000_000L;
        for (int failed = 0; System.nanoTime() < deadline; Thread.sleep(400)) {
            try { result = postWithFailover(url, path, op, 40000); }
            catch (IOException unreachable) { if (++failed > 3) throw new Exception("连不上这台电脑，请稍后重试"); continue; }
            catch (Exception refused) { if ("不支持此操作".equals(refused.getMessage())) throw new Exception("电脑端版本较早，请更新后再试"); throw refused; }
            if ("error".equals(result.optString("state"))) throw new Exception(result.optString("error", "没有完成，请稍后重试"));
            // (only a terminal's operation is asked again until it is done)
            if (!"/api/terminal".equals(path) || !"queued".equals(result.optString("state"))) return result;
        }
        throw new Exception("电脑没有响应，请稍后重试");
    }
    void closeTerminal(String url, String terminal) throws Exception { send(url, "/api/terminal", new JSONObject().put("action", "close").put("terminal", terminal)); }
    /** Lists read anew, the collaborations too. */
    void refreshSoon() { for (Snapshot one : snapshots.values()) one.fetched = 0; refresh(); }

    private static List<String> strings(JSONArray array) {
        List<String> out = new ArrayList<>();
        for (int i = 0; array != null && i < array.length(); i++) if (!array.optString(i).isEmpty()) out.add(array.optString(i));
        return out;
    }

    boolean canOrganize(AggregateSessions.Thing task) {
        Snapshot snapshot = snapshots.get(task.url);
        return snapshot != null && snapshot.can.contains("organize") && !task.entry.conversation().isEmpty()
            && java.util.Arrays.asList("codex", "claude", "agy").contains(task.entry.tool);
    }

    void openTask(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        if (task.offline || !"".equals(connectionProblem(task.url))) return;
        if (entry.confirmChild != null) {
            openTask(new AggregateSessions.Thing(task.url, task.computer, entry.confirmChild, "confirm"));
            return;
        }
        if (entry.robot) { activity.together(task.url, "robot", entry.id); return; }
        read(Collections.singletonList(task));
        if (entry.team) { activity.together(task.url, "team", entry.id); return; }
        if (!entry.terminal) {
            Snapshot snapshot = snapshots.get(task.url);
            if (!entry.live && snapshot != null && snapshot.can.contains("peek")) activity.readSession(task.url, entry.tool, entry.id, entry.project, entry.shownTitle());
            else activity.openSession(task.url, entry.project, entry.id);
            return;
        }
        activity.openTerminal(task.url, entry.id, entry.chat);
    }

    /** What 继续 does to one task: its request (address path, then the operation), or null where it cannot go on now. */
    private String[] goOnWith(AggregateSessions.Thing task) throws org.json.JSONException {
        AggregateSessions.Entry entry = task.entry;
        Snapshot snapshot = snapshots.get(task.url);
        if (snapshot == null || !"on".equals(snapshot.state)) return null;
        JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", ""));
        boolean quiet = !AggregateSessions.needs(task.kind) && !AggregateSessions.working(task.kind);
        if (entry.team && "panel".equals(entry.teamMode) && "decision".equals(entry.teamPhase)) return null;
        if (entry.team) return "paused".equals(entry.state) ? new String[]{"/api/work", op.put("action", "team_resume").put("team", entry.id).toString()} : null;
        if (entry.terminal && entry.running()) return quiet ? new String[]{"/api/terminal", op.put("action", "say").put("terminal", entry.id).put("text", "继续").toString()} : null;
        if (entry.live) return quiet && entry.reached && entry.canSay ? new String[]{"/api/conversation", op.put("action", "say").put("session", entry.id).put("text", "继续").toString()} : null;
        // ended: gone on with as a conversation on the phone, told 继续
        String session = entry.conversation(), tool = entry.tool;
        boolean chats = snapshot.can.contains("chat") && ("claude".equals(tool) || "codex".equals(tool) || "agy".equals(tool) && snapshot.can.contains("chat-agy"));
        if (session.isEmpty() || entry.project.isEmpty() || !chats) return null;
        return new String[]{"/api/terminal", op.put("action", "start").put("tool", tool).put("dir", entry.project).put("session", session)
            .put("history", false).put("form", "chat").put("text", "继续").toString()};
    }
    /** What 结束 does to one task: its request, or null where there is nothing to end. */
    private String[] endWith(AggregateSessions.Thing task) throws org.json.JSONException {
        AggregateSessions.Entry entry = task.entry;
        JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", ""));
        if (entry.team) return "running".equals(entry.state) || "paused".equals(entry.state) ? new String[]{"/api/work", op.put("action", "team_stop").put("team", entry.id).toString()} : null;
        if (!canEnd(task.url, entry)) return null;
        return entry.terminal ? new String[]{"/api/terminal", op.put("action", "close").put("terminal", entry.id).toString()}
            : new String[]{"/api/conversation", op.put("action", "end").put("session", entry.id).toString()};
    }
    /** 继续 or 停止 for all of them. */
    void each(final List<AggregateSessions.Thing> all, boolean goOn) {
        final List<AggregateSessions.Thing> things = new ArrayList<>();
        final List<String[]> asks = new ArrayList<>();
        for (AggregateSessions.Thing task : all) {
            try {
                String[] request = goOn ? goOnWith(task) : endWith(task);
                if (request != null) { things.add(task); asks.add(request); }
            } catch (org.json.JSONException broken) { /* left out, counted below */ }
        }
        final int skipped = all.size() - asks.size();
        if (asks.isEmpty()) {
            activity.snack(goOn ? "现在不能继续" : "没有可以停止的", null, 3200);
            return;
        }
        Runnable run = () -> {
            activity.net.execute(() -> {
                int done = 0;
                String first = "";
                // one at a time: each computer takes its operations in order, and an ended terminal frees its place first
                for (int i = 0; i < asks.size(); i++) {
                    AggregateSessions.Thing task = things.get(i);
                    try {
                        JSONObject result = postWithFailover(task.url, asks.get(i)[0], new JSONObject(asks.get(i)[1]), 40000);
                        if ("error".equals(result.optString("state"))) throw new Exception(result.optString("error"));
                        done++;
                    } catch (Exception error) {
                        if (first.isEmpty()) first = task.entry.shownTitle() + "：" + (error.getMessage() == null ? "没有完成" : error.getMessage());
                    }
                }
                final String message = (goOn ? "已继续 " : "已停止 ") + done + " 项" + (skipped > 0 ? "，另有 " + skipped + " 项" + (goOn ? "不能继续" : "不用停止") : "")
                    + (done < asks.size() ? "，" + (asks.size() - done) + " 项没有完成：" + first : "");
                activity.runOnUiThread(() -> { activity.snack(message, null, 4000); refreshSoon(); });
            });
        };
        if (goOn) run.run();
        else kit.confirmSheet("停止" + (all.size() == 1 ? "「" + all.get(0).entry.shownTitle() + "」" : " " + asks.size() + " 项") + "？", "正在执行的会被中断，记录保留。", "停止", true, run);
    }

    private void manageProject(String url, AggregateSessions.Project project) {
        Snapshot snapshot = snapshots.get(url);
        if (snapshot == null || project.fixed && !snapshot.can.contains("projects")) return;
        kit.sheet(project.name, "", new String[]{"移除项目"}, null, 0, which -> ask(url, "/api/terminal", "已移除", "没有移除，请稍后重试", op -> op.put("action", "project_remove").put("name", project.name)));
    }
    private interface Filled { void fill(JSONObject op) throws org.json.JSONException; }
    private void ask(String url, String path, String done, String failed, Filled filled) {
        activity.net.execute(() -> {
            String problem = "";
            try {
                JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", ""));
                filled.fill(op);
                JSONObject result = postWithFailover(url, path, op, 8000);
                if ("error".equals(result.optString("state"))) throw new Exception(result.optString("error", failed));
            } catch (Exception error) {
                String said = error.getMessage();
                problem = "不支持此操作".equals(said) ? "这台电脑的电脑端或中转版本较早，请更新后再试" : said == null ? failed : said;
            }
            final String message = problem.isEmpty() ? done : problem;
            activity.runOnUiThread(() -> { android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show(); refresh(); });
        });
    }
    void pin(AggregateSessions.Thing task, boolean on) {
        ask(task.url, "/api/conversation", on ? "已置顶" : "已取消置顶", "没有改成，请稍后重试", op -> op.put("action", "mark").put("session", task.entry.conversation()).put("pinned", on));
    }
    void followUp(AggregateSessions.Thing task, boolean on) {
        activity.net.execute(() -> {
            String problem = "";
            boolean effective = on;
            try {
                JSONObject op = new JSONObject()
                    .put("id", UUID.randomUUID().toString().replace("-", ""))
                    .put("verb", "edit")
                    .put("tool", task.entry.tool)
                    .put("session", task.entry.conversation())
                    .put("follow_up", on);
                JSONObject result = postWithFailover(task.url, "/api/organize", op, 8000);
                JSONObject item = result.optJSONObject("item");
                if (item != null && item.has("follow_up")) effective = item.optBoolean("follow_up", on);
            } catch (Exception error) {
                String said = error.getMessage();
                problem = said == null ? "没有改成，请稍后重试" : said;
            }
            final String message = problem;
            final boolean nextFollow = effective;
            activity.runOnUiThread(() -> {
                if (!message.isEmpty()) android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show();
                else {
                    task.entry.followUp = nextFollow;
                    android.widget.Toast.makeText(activity, nextFollow ? "已加入待跟进" : "已移出待跟进", android.widget.Toast.LENGTH_SHORT).show();
                }
                redraw(); refresh();
            });
        });
    }
    void addFolder(AggregateSessions.Thing task) {
        activity.net.execute(() -> {
            String problem = "";
            try {
                JSONObject op = new JSONObject().put("action", "project_add").put("id", UUID.randomUUID().toString().replace("-", "")).put("path", task.entry.folder).put("name", "").put("create", false);
                JSONObject result = postWithFailover(task.url, "/api/terminal", op, 8000);
                if ("error".equals(result.optString("state"))) throw new Exception(result.optString("error", "没有加上，请稍后重试"));
            } catch (Exception error) { problem = error.getMessage() == null ? "没有加上，请稍后重试" : error.getMessage(); }
            final String message = problem.isEmpty() ? "已加为项目" : problem;
            activity.runOnUiThread(() -> { android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show(); refresh(); });
        });
    }

    private boolean canEnd(String url, AggregateSessions.Entry entry) {
        Snapshot snapshot = snapshots.get(url);
        return snapshot != null && "on".equals(snapshot.state) && entry.canEnd(snapshot.can.contains("end"));
    }
    private View stopButton(AggregateSessions.Thing task) {
        boolean busy = ending.contains(task.url + '\n' + task.entry.id);
        View button = kit.discButton(R.drawable.ic_stop, busy ? "正在结束“" + task.entry.shownTitle() + "”" : "结束“" + task.entry.shownTitle() + "”", kit.badSoft(), kit.BAD, () -> stopTask(task));
        button.setEnabled(!busy); button.setAlpha(busy ? .4f : 1f);
        return button;
    }

    void answer(AggregateSessions.Thing task, boolean allow) {
        final AggregateSessions.Entry entry = task.entry;
        activity.net.execute(() -> {
            String problem = "";
            try {
                JSONObject op = answerPayload(entry.terminal, entry.id, entry.askId, entry.answerWay, allow);
                postWithFailover(task.url, entry.terminal ? "/api/terminal" : "/api/conversation", op, 15000);
            } catch (Exception error) {
                problem = error.getMessage() == null ? "提交确认失败，请重试" : error.getMessage();
            }
            final String message = problem.isEmpty() ? (allow ? "已允许本次操作" : "已拒绝本次操作") : problem;
            activity.runOnUiThread(() -> {
                android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show();
                refresh();
            });
        });
    }

    private void endProjectActive(String url, AggregateSessions.Project project) {
        final List<AggregateSessions.Entry> stoppable = new ArrayList<>();
        for (AggregateSessions.Entry entry : project.active) if (canEnd(url, entry)) stoppable.add(entry);
        if (stoppable.isEmpty()) return;
        kit.sheet("结束“" + project.name + "”中全部 " + stoppable.size() + " 个运行中对话？",
            "正在执行的任务会被中断；已保存的对话记录保留。", new String[]{"全部结束"}, null, 0, which -> {
            if (which != 0) return;
            activity.net.execute(() -> {
                int done = 0;
                for (AggregateSessions.Entry entry : stoppable) {
                    try {
                        JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", ""));
                        if (entry.terminal) {
                            op.put("action", "close").put("terminal", entry.id);
                            postWithFailover(url, "/api/terminal", op, 15000);
                        } else {
                            op.put("action", "end").put("session", entry.id);
                            postWithFailover(url, "/api/conversation", op, 30000);
                        }
                        done++;
                    } catch (Exception ignored) { }
                }
                final int count = done;
                activity.runOnUiThread(() -> {
                    android.widget.Toast.makeText(activity, "已结束 " + count + " 个对话", android.widget.Toast.LENGTH_SHORT).show();
                    refresh();
                });
            });
        });
    }

    void sayTask(AggregateSessions.Thing task) {
        kit.write(task.entry.shownTitle(), task.entry.said.isEmpty() ? task.entry.project + " · " + AggregateSessions.label(task.kind) : task.entry.said,
            "发送消息", "发送", text -> sayRemote(task, text));
    }
    private void sayRemote(AggregateSessions.Thing task, String text) {
        activity.net.execute(() -> {
            String problem = "";
            try {
                JSONObject op = new JSONObject().put("action", "say").put("id", UUID.randomUUID().toString().replace("-", "")).put("text", text);
                op.put(task.entry.terminal ? "terminal" : "session", task.entry.id);
                JSONObject result = null;
                for (int attempt = 0; result == null && attempt < 3; attempt++) {
                    try { result = postWithFailover(task.url, task.entry.terminal ? "/api/terminal" : "/api/conversation", op, task.entry.terminal ? 8000 : 95000); }
                    catch (IOException unreachable) { Thread.sleep(500); }
                }
                if (result == null) throw new Exception("连不上这台电脑，消息没有发出");
                if ("error".equals(result.optString("state"))) throw new Exception(result.optString("error", "消息没有发出"));
            } catch (Exception error) {
                String said = error.getMessage();
                problem = "不支持此操作".equals(said) ? "这台电脑的电脑端或中转版本较早，暂不支持在此发消息，请更新后再试" : said == null ? "消息没有发出，请稍后重试" : said;
            }
            final String message = problem.isEmpty() ? "已发送" : problem;
            activity.runOnUiThread(() -> {
                android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show();
                refresh();
            });
        });
    }

    private void redraw() {
        if (!shown()) return;
        JSONArray list = activity.computers();
        for (int i = 0; i < list.length(); i++) { JSONObject computer = list.optJSONObject(i); if (computer != null) drawComputer(computer); }
        draw();
    }

    void stopTask(AggregateSessions.Thing task) {
        final String key = task.url + '\n' + task.entry.id;
        if (ending.contains(key)) return;
        if (!canEnd(task.url, task.entry)) return;
        kit.sheet("结束“" + task.entry.shownTitle() + "”？", "正在执行的任务会被中断；已保存的对话记录保留。", new String[]{task.entry.terminal ? "结束终端" : "结束电脑上的这段对话"}, null, 0,
            which -> { if (which == 0 && ending.add(key)) { redraw(); closeRemote(task, key); } });
    }
    private void closeRemote(AggregateSessions.Thing task, String key) {
        activity.net.execute(() -> {
            String problem = "";
            try {
                if (!task.entry.terminal) {
                    JSONObject op = new JSONObject().put("action", "end").put("id", UUID.randomUUID().toString().replace("-", "")).put("session", task.entry.id);
                    postWithFailover(task.url, "/api/conversation", op, 40000);
                } else {
                JSONObject op = new JSONObject().put("action", "close").put("id", UUID.randomUUID().toString().replace("-", "")).put("terminal", task.entry.id);
                JSONObject result = null;
                long deadline = System.nanoTime() + 30_000_000_000L;
                for (int attempt = 0; attempt < 60 && System.nanoTime() < deadline; attempt++) {
                    try { result = postWithFailover(task.url, "/api/terminal", op, 8000); }
                    catch (IOException unreachable) { Thread.sleep(400); continue; }
                    String state = result.optString("state");
                    if ("done".equals(state)) break;
                    if ("error".equals(state)) throw new Exception(result.optString("error", "终端没有结束"));
                    if (!"queued".equals(state)) throw new Exception("电脑没有响应");
                    Thread.sleep(400);
                }
                if (result == null || "queued".equals(result.optString("state"))) throw new Exception("电脑没有响应，请稍后重试");
                }
            } catch (Exception error) { problem = error.getMessage() == null ? "结束失败，请刷新后确认当前状态" : error.getMessage(); }
            final String message = problem;
            activity.runOnUiThread(() -> { ending.remove(key); if (!message.isEmpty()) android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show(); redraw(); refresh(); });
        });
    }
    /** Posts to the active origin and retries once on an alternate route if the current origin fails with a transport IOException. */
    private JSONObject postWithFailover(String computerUrl, String path, JSONObject payload, int patience) throws Exception {
        String origin = originOf(computerUrl);
        try {
            return post(origin + path, CookieManager.getInstance().getCookie(origin), payload, patience);
        } catch (IOException unreachable) {
            String alternate = activity.failoverOrigin(computerUrl, origin);
            if (alternate != null && !alternate.isEmpty() && !alternate.equals(origin)) {
                return post(alternate + path, CookieManager.getInstance().getCookie(alternate), payload, patience);
            }
            throw unreachable;
        }
    }
    JSONObject post(String address, String cookie, JSONObject payload) throws Exception { return post(address, cookie, payload, 8000); }
    static JSONObject answerPayload(boolean terminal, String id, String ask, String way, boolean allow) throws Exception {
        JSONObject op = new JSONObject().put("id", UUID.randomUUID().toString().replace("-", ""))
            .put("action", "answer").put("ask", ask);
        if (terminal) return op.put("terminal", id).put("decision", allow ? "allow" : "deny");
        op.put("session", id).put("allow", allow).put("scope", "once");
        if ("agy-desktop".equals(way)) {
            op.put("transport", way);
            if (!allow) op.put("choice", "deny");
        }
        return op;
    }
    static JSONObject post(String address, String cookie, JSONObject payload, int patience) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
        boolean whole = false;
        try {
            connection.setConnectTimeout(4000); connection.setReadTimeout(patience); connection.setUseCaches(false); connection.setDoOutput(true);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestMethod("POST"); connection.setRequestProperty("Content-Type", "application/json");
            if (cookie != null) connection.setRequestProperty("Cookie", cookie);
            byte[] body = payload.toString().getBytes("UTF-8");
            connection.setFixedLengthStreamingMode(body.length);
            try (OutputStream output = connection.getOutputStream()) { output.write(body); }
            int code = connection.getResponseCode();
            if (code == 401) throw new Exception("登录已过期，请重新连接电脑");
            InputStream input = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
            if (input == null) throw new Exception("电脑没有响应（" + code + "）");
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            try (InputStream stream = input) {
                byte[] part = new byte[4096]; int n;
                while ((n = stream.read(part)) > 0) {
                    if (bytes.size() + n > 1000000) throw new Exception("返回内容过大");
                    bytes.write(part, 0, n);
                }
            }
            whole = true;
            JSONObject result = new JSONObject(bytes.toString("UTF-8"));
            if (code != 200) throw new Exception(result.optString("error", "请求失败（" + code + "）"));
            return result;
        } finally { if (!whole) connection.disconnect(); }
    }

    /** One computer: dark hero card + grouped active projects card underneath. */
    private void drawComputer(JSONObject computer) {
        final String url = computer.optString("url");
        LinearLayout holder = holders.get(url);
        if (holder == null) return;
        Snapshot snapshot = snapshots.get(url);
        Map<String, Long> looked = seen(url);
        String name = computer.optString("name").isEmpty() ? MainActivity.host(url) : computer.optString("name");
        String mark = name + '\n' + expanded.contains(url) + '\n' + collapsed.contains(url) + '\n' + unfolded + '\n' + ending + '\n' + (snapshot == null ? "" : snapshot.state + '\n' + snapshot.line + '\n' + snapshot.can.contains("end") + '\n' + AggregateSessions.signature(snapshot.projects, looked));
        if (mark.equals(marks.get(url))) return;
        marks.put(url, mark);
        holder.removeAllViews();

        boolean on = snapshot != null && "on".equals(snapshot.state);
        boolean folded = collapsed.contains(url);
        int[] counts = on ? AggregateSessions.counts(snapshot.projects, looked) : new int[4];

        // Elevated computer status banner (calm surface matching paper/pixel/dark themes)
        LinearLayout hero = kit.row();
        hero.setPadding(kit.dp(14), kit.dp(14), kit.dp(10), kit.dp(kit.isPixel() ? 16 : 14));
        hero.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), 10));
        if (!kit.isPixel() && Kit.light(kit.BG)) kit.elevate(hero, 1f);

        FrameLayout iconWrap = new FrameLayout(activity);
        iconWrap.setBackground(kit.shape(kit.accentSoft(), 0, kit.isPixel() ? 3 : 9));
        iconWrap.addView(kit.icon(R.drawable.ic_computer, kit.accentInk(), 22), new FrameLayout.LayoutParams(kit.dp(22), kit.dp(22), Gravity.CENTER));
        View dot = new View(activity);
        int dotColor = snapshot == null ? kit.MUTED : !on ? ("key".equals(snapshot.state) ? kit.busyDot() : kit.BAD) : counts[0] > 0 ? kit.BAD : kit.goodDot();
        GradientDrawable dotShape = kit.shape(dotColor, 0, 6);
        dotShape.setStroke(kit.dp(2.5f), kit.heroBg());
        dot.setBackground(dotShape);
        FrameLayout.LayoutParams dotLp = new FrameLayout.LayoutParams(kit.dp(12), kit.dp(12), Gravity.BOTTOM | Gravity.END);
        dotLp.setMargins(0, 0, -kit.dp(1), -kit.dp(1));
        iconWrap.addView(dot, dotLp);
        hero.addView(iconWrap, new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48)));

        LinearLayout texts = kit.column();
        texts.setPadding(kit.dp(12), 0, kit.dp(6), 0);
        LinearLayout nameRow = kit.row();
        nameRow.addView(kit.line(name, 16, kit.heroFg(), true));
        String tagText = snapshot == null ? "连接中" : on ? "在线" : "key".equals(snapshot.state) ? "需登录" : "离线";
        int tagFg = snapshot == null ? kit.MUTED : on ? kit.goodInk() : "key".equals(snapshot.state) ? kit.busyInk() : kit.BAD;
        int tagBg = snapshot == null ? kit.RAISED : on ? kit.goodSoft() : "key".equals(snapshot.state) ? kit.busySoft() : kit.badSoft();
        TextView onlineTag = kit.statusPill(tagText, tagFg, tagBg, 0);
        LinearLayout.LayoutParams tagLp = new LinearLayout.LayoutParams(-2, -2);
        tagLp.leftMargin = kit.dp(8);
        nameRow.addView(onlineTag, tagLp);
        texts.addView(nameRow);

        String status = snapshot == null ? "正在连接…" : snapshot.line;
        if (on) {
            int namedProjects = 0;
            for (AggregateSessions.Project project : snapshot.projects) if (!project.name.isEmpty()) namedProjects++;
            status = namedProjects + " 个项目 · " + status;
        }
        texts.addView(kit.line(status, 12.5f, kit.heroMuted(), false), kit.below(3));
        hero.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));

        // Fold toggle + Manage options button
        FrameLayout foldBtn = new FrameLayout(activity);
        View foldDisc = new View(activity);
        foldDisc.setBackground(kit.shape(kit.heroChipBg(), 0, kit.isPixel() ? 3 : 9));
        foldBtn.addView(foldDisc, new FrameLayout.LayoutParams(kit.dp(36), kit.dp(36), Gravity.CENTER));
        View foldIcon = kit.icon(R.drawable.ic_chevron, kit.MUTED, 17);
        foldIcon.setRotation(folded ? 0 : 90);
        foldBtn.addView(foldIcon, new FrameLayout.LayoutParams(kit.dp(17), kit.dp(17), Gravity.CENTER));
        foldBtn.setContentDescription(folded ? "展开" + name : "收起" + name);
        kit.press(foldBtn, () -> { if (!collapsed.remove(url)) collapsed.add(url); drawComputer(computer); });
        hero.addView(foldBtn, new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48)));

        FrameLayout moreBtn = new FrameLayout(activity);
        View moreDisc = new View(activity);
        moreDisc.setBackground(kit.shape(kit.heroChipBg(), 0, kit.isPixel() ? 3 : 9));
        moreBtn.addView(moreDisc, new FrameLayout.LayoutParams(kit.dp(36), kit.dp(36), Gravity.CENTER));
        moreBtn.addView(kit.icon(R.drawable.ic_more, kit.MUTED, 17), new FrameLayout.LayoutParams(kit.dp(17), kit.dp(17), Gravity.CENTER));
        moreBtn.setContentDescription(name + " 的选项");
        kit.press(moreBtn, () -> activity.manage(url));
        hero.addView(moreBtn, new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48)));

        kit.press(hero, () -> activity.open(url, ""));
        hero.setOnLongClickListener(v -> { activity.manage(url); return true; });
        holder.addView(hero);

        if (on && !folded) {
            List<AggregateSessions.Project> order = new ArrayList<>(snapshot.projects);
            order.sort((a, b) -> {
                int aNeed = 0, bNeed = 0, aWork = 0, bWork = 0;
                long aLast = 0, bLast = 0;
                for (AggregateSessions.Entry e : a.active) {
                    String k = e.work(e.kind(looked));
                    if ("waiting".equals(k)) aNeed++;
                    else if ("running".equals(k)) aWork++;
                    aLast = Math.max(aLast, AggregateSessions.recent(e));
                }
                for (AggregateSessions.Entry e : b.active) {
                    String k = e.work(e.kind(looked));
                    if ("waiting".equals(k)) bNeed++;
                    else if ("running".equals(k)) bWork++;
                    bLast = Math.max(bLast, AggregateSessions.recent(e));
                }
                if (aNeed != bNeed) return Integer.compare(bNeed, aNeed);
                if (aWork != bWork) return Integer.compare(bWork, aWork);
                if (a.active.isEmpty() != b.active.isEmpty()) return a.active.isEmpty() ? 1 : -1;
                if (a.ended.isEmpty() != b.ended.isEmpty()) return a.ended.isEmpty() ? 1 : -1;
                return Long.compare(bLast, aLast);
            });
            int busy = 0;
            for (AggregateSessions.Project project : order) if (!project.active.isEmpty()) busy++;

            holder.addView(heading("最近活跃", "按最近使用排序"), kit.below(18));

            LinearLayout card = kit.cardBox(10);
            boolean all = expanded.contains(url);
            int shown = all ? order.size() : Math.max(busy, Math.min(SHOWN, order.size()));
            for (int i = 0; i < shown; i++) {
                if (i > 0) card.addView(kit.insetDivider(0));
                card.addView(projectRow(computer, order.get(i), looked));
            }
            if (order.size() > Math.max(busy, SHOWN) || all && order.size() > SHOWN) {
                card.addView(kit.insetDivider(0));
                TextView toggle = kit.medium(all ? "收起" : "其余 " + (order.size() - shown) + " 个项目 ⌄", 13.5f, kit.accentInk());
                toggle.setGravity(Gravity.CENTER); toggle.setMinHeight(kit.dp(48));
                kit.press(toggle, () -> { if (!expanded.remove(url)) expanded.add(url); drawComputer(computer); });
                card.addView(toggle);
            }
            card.addView(kit.insetDivider(0));
            TextView fresh = kit.semibold(order.isEmpty() ? "＋ 添加项目" : "＋ 新建对话", 13.5f, kit.accentInk());
            fresh.setGravity(Gravity.CENTER); fresh.setMinHeight(kit.dp(48));
            kit.press(fresh, order.isEmpty() ? () -> activity.open(url, "") : () -> activity.startNew(url));
            card.addView(fresh);
            holder.addView(card, kit.below(10));
        } else if (!on && !folded && snapshot != null) {
            LinearLayout card = kit.cardBox(10);
            LinearLayout help = kit.row();
            help.setPadding(kit.dp(14), kit.dp(12), kit.dp(12), kit.dp(12));
            help.addView(kit.text("key".equals(snapshot.state) ? "登录已过期。" : "请确认电脑已开机且 Remote AI 正在运行。退出电脑端或重启电脑后，公网隧道的地址会变更。", 12.5f, kit.MUTED), new LinearLayout.LayoutParams(0, -2, 1));
            TextView remove = kit.semibold("移除", 13.5f, kit.BAD);
            remove.setGravity(Gravity.CENTER); remove.setMinHeight(kit.dp(48)); remove.setPadding(kit.dp(14), 0, kit.dp(14), 0);
            remove.setBackground(kit.shape(kit.badSoft(), 0, 12));
            kit.press(remove, () -> activity.confirmRemoveComputer(url));
            LinearLayout.LayoutParams removeParams = new LinearLayout.LayoutParams(-2, -2);
            removeParams.leftMargin = kit.dp(10);
            help.addView(remove, removeParams);
            TextView again = kit.semibold("重新扫码", 13.5f, kit.accentInk());
            again.setGravity(Gravity.CENTER); again.setMinHeight(kit.dp(48)); again.setPadding(kit.dp(14), 0, kit.dp(14), 0);
            again.setBackground(kit.shape(kit.accentSoft(), 0, 12));
            kit.press(again, activity::scan);
            LinearLayout.LayoutParams beside = new LinearLayout.LayoutParams(-2, -2);
            beside.leftMargin = kit.dp(8);
            help.addView(again, beside);
            card.addView(help);
            holder.addView(card, kit.below(10));
        }
    }

    private View drawerHeading(String text) {
        TextView note = kit.semibold(text, 11.5f, kit.MUTED);
        note.setLetterSpacing(0.03f);
        note.setPadding(kit.dp(10), kit.dp(10), kit.dp(10), kit.dp(4));
        return note;
    }

    /** One project row inside the grouped projects card, with inset collapsible session drawer. */
    private View projectRow(JSONObject computer, AggregateSessions.Project project, Map<String, Long> looked) {
        final String url = computer.optString("url"), key = url + '\n' + project.name;
        int need = 0, work = 0, opened = 0;
        List<AggregateSessions.Entry> confirms = new ArrayList<>(), running = new ArrayList<>(), waiting = new ArrayList<>();
        for (AggregateSessions.Entry entry : project.active) {
            String kind = entry.kind(looked);
            String status = entry.work(kind);
            if ("waiting".equals(status)) { need++; confirms.add(entry); }
            else if ("running".equals(status)) { work++; running.add(entry); }
            else { opened++; waiting.add(entry); }
        }
        waiting.sort(AggregateSessions::compareOpened);
        boolean open = unfolded.contains(key);
        LinearLayout row = kit.row();
        row.setMinimumHeight(kit.dp(60)); row.setPadding(kit.dp(14), kit.dp(12), kit.dp(14), kit.dp(12));

        int folderBg = need > 0 ? kit.badSoft() : work > 0 ? kit.busySoft() : opened > 0 || open ? kit.accentSoft() : kit.RAISED;
        int folderFg = need > 0 ? kit.BAD : work > 0 ? kit.busyInk() : opened > 0 || open ? kit.accentInk() : kit.MUTED;
        row.addView(kit.tintedTile(R.drawable.ic_folder, folderBg, folderFg, 40, 12));

        LinearLayout texts = kit.column();
        texts.setPadding(kit.dp(12), 0, kit.dp(8), 0);
        texts.addView(kit.title(project.name.isEmpty() ? "未加入项目的对话" : project.name, 15, kit.INK, true));

        LinearLayout subRow = kit.row();
        if (need > 0 || work > 0 || opened > 0) {
            int dotCol = need > 0 ? kit.BAD : work > 0 ? kit.busyDot() : kit.ACCENT;
            int hiCol = need > 0 ? kit.BAD : work > 0 ? kit.busyInk() : kit.accentInk();
            String firstLabel = need > 0 ? need + " 个等我拍板" : work > 0 ? work + " 个运行中" : opened + " 个已打开";
            View statusDot = kit.dot(dotCol, 6);
            ((LinearLayout.LayoutParams) statusDot.getLayoutParams()).rightMargin = kit.dp(5);
            subRow.addView(statusDot);
            subRow.addView(kit.medium(firstLabel, 12.5f, hiCol));

            List<String> rest = new ArrayList<>();
            if (need > 0 && work > 0) rest.add(work + " 个运行中");
            if ((need > 0 || work > 0) && opened > 0) rest.add(opened + " 个已打开");
            if (!project.history.isEmpty() && need == 0 && work == 0) rest.add(project.history.size() + " 段历史");
            if (!rest.isEmpty()) subRow.addView(kit.line(" · " + android.text.TextUtils.join(" · ", rest), 12.5f, kit.MUTED, false));
        } else {
            List<String> parts = new ArrayList<>();
            parts.add(!project.ended.isEmpty() ? project.ended.size() + " 个历史终端" : project.history.isEmpty() ? "还没有对话" : project.history.size() + " 段对话");
            if (!project.uses().isEmpty()) parts.add(project.uses());
            subRow.addView(kit.line(android.text.TextUtils.join(" · ", parts), 12.5f, kit.MUTED, false));
        }
        texts.addView(subRow, kit.below(3));
        row.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));

        View chevron = kit.icon(R.drawable.ic_chevron, open ? kit.INK : Kit.tint(kit.MUTED, 150), 17);
        ((LinearLayout.LayoutParams) chevron.getLayoutParams()).leftMargin = kit.dp(6);
        chevron.setRotation(open ? 90 : 0);
        row.addView(chevron);
        kit.press(row, () -> { if (!unfolded.remove(key)) unfolded.add(key); drawComputer(computer); });
        if (!project.name.isEmpty()) row.setOnLongClickListener(v -> { manageProject(url, project); return true; });
        if (!open) return row;

        LinearLayout box = kit.column();
        box.addView(row);
        LinearLayout inside = kit.column();
        inside.setPadding(kit.dp(6), kit.dp(2), kit.dp(6), kit.dp(6));
        inside.setBackground(kit.shape(kit.subSurface(), 0, 10));
        if (!confirms.isEmpty()) inside.addView(drawerHeading("等我拍板"));
        for (AggregateSessions.Entry entry : confirms) inside.addView(talkRow(url, entry, entry.kind(looked), true), kit.below(2));
        if (!running.isEmpty()) inside.addView(drawerHeading("正在运行"));
        for (AggregateSessions.Entry entry : running) inside.addView(talkRow(url, entry, entry.kind(looked), true), kit.below(2));
        if (!waiting.isEmpty()) inside.addView(drawerHeading("已打开"));
        for (AggregateSessions.Entry entry : waiting) inside.addView(talkRow(url, entry, entry.kind(looked), true), kit.below(2));
        int endedShown = Math.min(TALKS, project.ended.size());
        if (endedShown > 0) inside.addView(drawerHeading("历史终端"));
        for (int i = 0; i < endedShown; i++) inside.addView(talkRow(url, project.ended.get(i), "ended", false), kit.below(2));
        List<AggregateSessions.Entry> saved = new ArrayList<>();
        for (AggregateSessions.Entry entry : project.history) if (!entry.hidden || entry.live) saved.add(entry);
        int remaining = Math.max(0, TALKS - endedShown), historyShown = Math.min(remaining, saved.size());
        if (historyShown > 0) inside.addView(drawerHeading("保存的对话"));
        for (int i = 0; i < historyShown; i++) inside.addView(talkRow(url, saved.get(i), saved.get(i).kind(looked), false), kit.below(2));
        int rest = saved.size() - historyShown, hiddenEnded = project.ended.size() - endedShown;
        String more = project.name.isEmpty() ? "查看这台电脑的全部对话" : rest + hiddenEnded > 0 ? "新建对话 · 查看更多记录" : "新建对话 · 进入项目";
        LinearLayout footRow = kit.row();
        TextView enter = kit.semibold(more, 13.5f, kit.accentInk());
        enter.setGravity(Gravity.CENTER_VERTICAL); enter.setMinHeight(kit.dp(48)); enter.setPadding(kit.dp(10), 0, kit.dp(10), 0);
        kit.press(enter, () -> activity.open(url, "", project.name));
        footRow.addView(enter, new LinearLayout.LayoutParams(0, -2, 1));
        int stoppableInProject = 0;
        for (AggregateSessions.Entry entry : project.active) if (canEnd(url, entry)) stoppableInProject++;
        if (!project.name.isEmpty() && stoppableInProject >= 2) {
            TextView endAll = kit.medium("结束全部(" + stoppableInProject + ")", 12.5f, kit.BAD);
            endAll.setGravity(Gravity.CENTER); endAll.setMinHeight(kit.dp(40)); endAll.setPadding(kit.dp(10), 0, kit.dp(10), 0);
            endAll.setBackground(kit.shape(kit.badSoft(), 0, 10));
            kit.press(endAll, () -> endProjectActive(url, project));
            footRow.addView(endAll);
        }
        inside.addView(footRow, kit.below(2));
        LinearLayout.LayoutParams inset = new LinearLayout.LayoutParams(-1, -2);
        inset.setMargins(kit.dp(10), 0, kit.dp(10), kit.dp(10));
        box.addView(inside, inset);
        return box;
    }

    /** One conversation inside an unfolded project drawer: elevated white mini-card for live ones, quiet row for history. */
    private View talkRow(String url, AggregateSessions.Entry entry, String kind, boolean activeCard) {
        LinearLayout row = kit.row();
        row.setMinimumHeight(kit.dp(50));
        row.setPadding(kit.dp(10), kit.dp(9), kit.dp(10), kit.dp(9));
        if (activeCard) {
            row.setBackground(kit.shape(kit.PANEL, 0, 12));
        }
        row.addView(entry.team ? kit.tintedTile(R.drawable.ic_tab_together, kit.toolBadgeBg("agy"), kit.toolBadgeFg("agy"), 30, 9f) : kit.toolBadge(entry.displayTool(), 30));
        LinearLayout texts = kit.column();
        texts.setPadding(kit.dp(10), 0, kit.dp(8), 0);
        texts.addView(kit.title(entry.shownTitle(), 14, AggregateSessions.isPast(kind) ? kit.MUTED : kit.INK, false));
        row.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));
        String used = AggregateSessions.ago(AggregateSessions.recent(entry), System.currentTimeMillis());
        if (AggregateSessions.isPast(kind)) {
            String pastText = entry.team
                ? (used.isEmpty() ? AggregateSessions.label(kind) : AggregateSessions.label(kind) + " · " + used)
                : (used.isEmpty() ? AggregateSessions.label(kind) : used + (entry.terminal ? "结束" : ""));
            row.addView(kit.text(pastText, 12, "team-failed".equals(kind) ? kit.BAD : kit.MUTED));
        } else {
            boolean closing = ending.contains(url + '\n' + entry.id);
            if (closing) row.addView(kit.statusPill("正在结束", kit.MUTED, kit.RAISED, 0));
            else if (AggregateSessions.needs(kind)) row.addView(kit.statusPill(AggregateSessions.label(kind), kit.BAD, kit.badSoft(), kit.BAD));
            else if (AggregateSessions.working(kind)) row.addView(kit.statusPill(AggregateSessions.label(kind), kit.busyInk(), kit.busySoft(), kit.busyDot()));
            else row.addView(kit.statusPill(AggregateSessions.label(kind), kit.accentInk(), kit.accentSoft(), 0));
        }
        if (canEnd(url, entry)) {
            row.setPadding(kit.dp(10), kit.dp(6), kit.dp(2), kit.dp(6));
            View stop = stopButton(new AggregateSessions.Thing(url, "", entry, kind));
            ((LinearLayout.LayoutParams) stop.getLayoutParams()).leftMargin = kit.dp(2);
            row.addView(stop);
        }
        kit.press(row, () -> openTask(new AggregateSessions.Thing(url, "", entry, kind)));
        return row;
    }
}
