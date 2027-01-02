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
 * Two of the app's four lists, both over every computer. 任务, the app's first screen: computer status pill,
 * 3-column KPI bar, tool filter chips, hero running/confirm cards, and grouped session cards, with search.
 * 项目: each computer as a dark hero status card with its grouped active projects and collapsible session drawers.
 */
final class Workbench {
    /** What one computer answered last: "on", "off" or "key" (sign in again), a line about it, and its projects. */
    private static final class Snapshot {
        final String state, line;
        final List<AggregateSessions.Project> projects;
        final boolean marks;        // the computer keeps what is said of single conversations: pinned, hidden
        final Set<String> can = new HashSet<>();        // what else the computer says it does: "delete", "projects"
        final List<String> workspaces = new ArrayList<>(), chatTools = new ArrayList<>();
        JSONArray teams = new JSONArray(), robots = new JSONArray();
        long fetched;
        String inventory = "";
        String origin;
        final List<Long> agyStarts = new ArrayList<>();
        final List<QuotaLines.Reading> quotas = new ArrayList<>();      // how much of each tool's limits is used (device.quotas)
        Snapshot(String state, String line, List<AggregateSessions.Project> projects, boolean marks) { this.state = state; this.line = line; this.projects = projects; this.marks = marks; }
    }
    String originOf(String savedUrl) {
        String origin = activity.activeOrigin(savedUrl);
        return origin == null || origin.isEmpty() ? savedUrl : origin;
    }
    List<String> workspacesOf(String url) {
        Snapshot one = snapshots.get(url);
        return one == null ? Collections.emptyList() : Collections.unmodifiableList(one.workspaces);
    }
    Set<String> featuresOf(String url) {
        Snapshot one = snapshots.get(url);
        return one == null ? Collections.emptySet() : Collections.unmodifiableSet(one.can);
    }
    List<String> chatToolsOf(String url) {
        Snapshot one = snapshots.get(url);
        return one == null ? Collections.emptyList() : Collections.unmodifiableList(one.chatTools);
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
    JSONArray robotsOf(String url) {
        Snapshot snap = snapshots.get(url);
        return snap == null ? new JSONArray() : snap.robots;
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
                    items.add(item);
                }
            }
        }
        return items;
    }
    private boolean shown() { return activity.showing("home") || activity.showing("projects"); }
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
    /** A new conversation: on the computer that is online, or on the one that is chosen. Its page asks the rest (web/begin.js). */
    private void newConversation() { activity.pick("新任务", reachable(), activity::startNew); }

    private void organize() {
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
    private static final int SHOWN = 4, TASKS = 12, TALKS = 16, RECENT = 2, RECENT_ALL = 20, FOUND = 30;

    private final MainActivity activity;
    private final Kit kit;
    private final Map<String, Snapshot> snapshots = new HashMap<>();
    private final Map<String, LinearLayout> holders = new HashMap<>();
    private final Map<String, String> marks = new HashMap<>();
    private final Set<String> pending = new HashSet<>(), ending = new HashSet<>(), expanded = new HashSet<>(), collapsed = new HashSet<>(), unfolded = new HashSet<>();
    private final Runnable tick = this::refresh;
    private JSONObject seen;
    private LinearLayout attention, recent, statusPillHost;
    private static final String[] FOCUS_KEYS = {"needs", "active", "paused"};
    private LinearLayout monitorCard;
    private LinearLayout[] metricCells;
    private TextView[] metricLabels, metrics;
    private TextView summary, pillName, pillState;
    private View pillDotWrap;
    private TextView external;
    private EditText searchBox;
    private LinearLayout searchBar;
    private boolean searchOpen;
    private String attentionMark;
    private boolean recentOpen;         // "最近" shows more than its first few
    // What is searched for, and what the lists are narrowed to: a tool, and where a thing runs ("" for any).
    private String query = "", tool = "", source = "", focusState = "";
    private boolean followOnly;
    private int foundPage, scrollY, rowOffset;
    private AggregateSessions.BoardIndex taskIndex;
    private final Map<AggregateSessions.Thing, String> taskPreviews = new HashMap<>();
    private int computerCount, onlineCount, knownCount;
    private boolean supportsOrganize;
    private String rowAnchor = "";
    private final Map<String, View> taskRows = new java.util.LinkedHashMap<>();
    private View organizeButton;
    private ScrollView taskScroll;
    private LinearLayout filters;
    private String filtersMark;
    private final Map<String, TextView> peeks = new HashMap<>();       // address, line break, terminal -> the line it last said

    /** 多选: several tasks chosen and told 继续 or ended together. */
    private final Selection selection;

    Workbench(MainActivity activity, Kit kit) { this.activity = activity; this.kit = kit; this.selection = new Selection(kit); }

    void rememberPosition(ScrollView scroll) {
        scrollY = scroll.getScrollY();
        rowAnchor = "";
        int[] viewport = new int[2], position = new int[2];
        scroll.getLocationInWindow(viewport);
        for (Map.Entry<String, View> item : taskRows.entrySet()) {
            View row = item.getValue();
            if (!row.isShown()) continue;
            row.getLocationInWindow(position);
            int top = position[1] - viewport[1];
            if (top + row.getHeight() <= 0 || top >= scroll.getHeight()) continue;
            rowAnchor = item.getKey();
            rowOffset = top;
            break;
        }
    }

    void restorePosition(ScrollView scroll) {
        taskScroll = scroll;
        scroll.post(() -> {
            if (!scroll.isShown()) return;
            View row = taskRows.get(rowAnchor);
            int y = scrollY;
            if (row != null && row.isShown()) {
                int[] viewport = new int[2], position = new int[2];
                scroll.getLocationInWindow(viewport);
                row.getLocationInWindow(position);
                y = scroll.getScrollY() + position[1] - viewport[1] - rowOffset;
            }
            scroll.scrollTo(0, Math.max(0, y));
        });
    }

    Bundle saveState() {
        Bundle state = new Bundle();
        state.putString("query", query);
        state.putString("tool", tool);
        state.putString("source", source);
        state.putString("focusState", focusState);
        state.putString("row", rowAnchor);
        state.putInt("offset", rowOffset);
        state.putInt("scroll", scrollY);
        state.putInt("foundPage", foundPage);
        state.putBoolean("search", searchOpen);
        state.putBoolean("follow", followOnly);
        state.putBoolean("recent", recentOpen);
        return state;
    }

    void restoreState(Bundle state) {
        if (state == null) return;
        query = state.getString("query", "");
        tool = state.getString("tool", "");
        source = state.getString("source", "");
        focusState = state.getString("focusState", "");
        rowAnchor = state.getString("row", "");
        rowOffset = state.getInt("offset");
        scrollY = state.getInt("scroll");
        foundPage = Math.max(0, state.getInt("foundPage"));
        searchOpen = state.getBoolean("search");
        followOnly = state.getBoolean("follow");
        recentOpen = state.getBoolean("recent");
    }

    // ---- which finished work the user has already looked at: {record-key: {terminal: phase change}}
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
        if (id == null || !id.matches("[a-f0-9]{16,32}")) return;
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
        boolean tasks = "home".equals(tab);
        JSONArray list = activity.computers();
        LinearLayout page = kit.page(16);
        holders.clear(); marks.clear(); attentionMark = null; filtersMark = null; filters = null; attention = null; recent = null;
        monitorCard = null;
        metrics = null; metricCells = null; metricLabels = null; external = null;
        summary = null; statusPillHost = null; pillName = null; pillState = null; pillDotWrap = null; searchBox = null;
        organizeButton = null; taskRows.clear(); taskScroll = null; peeks.clear();
        searchBar = null; taskIndex = null;
        selection.stop();       // (a screen built anew has no bar at its foot)

        if (tasks) {
            if (list.length() > 0) {
                // Top utility row: Computer status pill on left, Search & New Task circular buttons on right
                LinearLayout topBar = kit.row();
                statusPillHost = buildStatusPill(list);
                LinearLayout pillHolder = kit.row();
                pillHolder.addView(statusPillHost);
                topBar.addView(pillHolder, new LinearLayout.LayoutParams(0, -2, 1));
                View searchBtn = kit.circleAction(R.drawable.ic_search, "搜索对话、终端和项目", false, this::toggleSearch);
                topBar.addView(searchBtn);
                topBar.addView(kit.circleAction(R.drawable.ic_tab_together, "派任务", false, () -> activity.appPage("together")));
                View addBtn = kit.circleAction(R.drawable.ic_plus, "新任务", true, this::newConversation);
                LinearLayout.LayoutParams addLp = (LinearLayout.LayoutParams) addBtn.getLayoutParams();
                addLp.leftMargin = kit.dp(2);
                topBar.addView(addBtn, addLp);
                page.addView(topBar);

                TextView heroTitle = kit.bold("工作台", 26, kit.INK);
                kit.decorateHeading(heroTitle);
                heroTitle.setIncludeFontPadding(false);
                heroTitle.setLetterSpacing(-0.02f);
                LinearLayout heading = kit.row();
                heading.addView(heroTitle, new LinearLayout.LayoutParams(0, -2, 1));
                organizeButton = filterChip("整理对话", "", false, this::organize);
                organizeButton.setMinimumHeight(kit.dp(48));
                organizeButton.setVisibility(View.GONE);
                heading.addView(organizeButton);
                page.addView(heading, kit.below(10));
            } else {
                summary = kit.standing("还没有添加电脑");
                page.addView(kit.head("工作台", summary));
            }
        } else {
            summary = kit.standing(list.length() == 0 ? "还没有添加电脑" : "正在连接…");
            View addBtn = list.length() == 0 ? null : kit.circleAction(R.drawable.ic_plus, "添加电脑", true, this::addComputer);
            page.addView(kit.head("项目", list.length() == 0 ? summary : null, addBtn));
        }

        if (!problem.isEmpty()) {
            LinearLayout banner = kit.column();
            banner.setPadding(kit.dp(16), kit.dp(14), kit.dp(16), kit.dp(14));
            banner.setBackground(kit.shape(kit.badSoft(), Kit.mix(kit.BAD, kit.LINE, .45f), 18));
            banner.addView(kit.text(problem, 14, kit.INK));
            page.addView(banner, kit.below(14));
        }

        if (list.length() == 0) {
            page.addView(welcome(), kit.below(20));
            page.addView(kit.button("扫码添加电脑", 0, activity::scan), kit.below(20));
            page.addView(kit.button("手动输入地址", 1, () -> activity.add("")), kit.below(10));
        } else if (tasks) {
            monitorCard = kit.cardBox(18);
            monitorCard.setPadding(kit.dp(5), kit.dp(5), kit.dp(5), kit.dp(5));
            LinearLayout monitor = kit.row();
            String[] labels = {"等我拍板", "运行中", "暂停"};
            metrics = new TextView[labels.length];
            metricCells = new LinearLayout[labels.length];
            metricLabels = new TextView[labels.length];
            for (int i = 0; i < labels.length; i++) {
                final String key = FOCUS_KEYS[i];
                if (i > 0) {
                    View divider = new View(activity);
                    divider.setBackgroundColor(kit.dividerColor());
                    LinearLayout.LayoutParams line = new LinearLayout.LayoutParams(kit.hairline(), kit.dp(26));
                    line.leftMargin = line.rightMargin = kit.dp(3);
                    monitor.addView(divider, line);
                }
                LinearLayout cell = kit.column();
                cell.setGravity(Gravity.CENTER);
                cell.setMinimumHeight(kit.dp(56));
                StateListDrawable background = new StateListDrawable();
                background.addState(new int[]{android.R.attr.state_selected}, kit.shape(kit.accentSoft(), 0, 13));
                background.addState(new int[0], kit.shape(kit.PANEL, 0, 13));
                cell.setBackground(background);
                metrics[i] = kit.figure("—", 19, kit.INK);
                metrics[i].setGravity(Gravity.CENTER);
                metricLabels[i] = kit.medium(labels[i], 12.5f, kit.MUTED);
                metricLabels[i].setGravity(Gravity.CENTER);
                cell.addView(metrics[i]);
                cell.addView(metricLabels[i]);
                metricCells[i] = cell;
                kit.press(cell, () -> {
                    focusState = key.equals(focusState) ? "" : key;
                    closeKeyboard();
                    if (!focusState.isEmpty() && !"needs".equals(key) && folded(key)) {
                        activity.prefs.edit().putBoolean("fold-" + key, false).apply();
                    }
                    drawTasks();
                });
                monitor.addView(cell, new LinearLayout.LayoutParams(0, -2, 1));
            }
            monitorCard.addView(monitor);

            page.addView(monitorCard, kit.below(8));
            external = kit.medium("", 13, kit.accentInk());
            external.setMinHeight(kit.dp(48)); external.setGravity(Gravity.CENTER_VERTICAL);
            external.setPadding(kit.dp(16), kit.dp(6), kit.dp(16), kit.dp(6));
            external.setBackground(kit.shape(kit.accentSoft(), 0, 12));
            external.setVisibility(View.GONE);
            page.addView(external, kit.below(6));

            // Inline search bar (revealed by Search circle button, or stays open while query is active)
            page.setFocusable(true); page.setFocusableInTouchMode(true);
            searchBar = kit.row();
            searchBox = kit.field("搜索标题、项目或最近消息", android.text.InputType.TYPE_CLASS_TEXT);
            searchBox.setMinHeight(kit.dp(48)); searchBox.setTextSize(15); searchBox.setText(query);
            searchBox.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), 24));
            android.graphics.drawable.Drawable searchIcon = activity.getDrawable(R.drawable.ic_search);
            if (searchIcon != null) {
                searchIcon = searchIcon.mutate();
                searchIcon.setTint(kit.MUTED);
                searchIcon.setBounds(0, 0, kit.dp(18), kit.dp(18));
                searchBox.setCompoundDrawables(searchIcon, null, null, null);
                searchBox.setCompoundDrawablePadding(kit.dp(10));
            }
            searchBar.addView(searchBox, new LinearLayout.LayoutParams(0, -2, 1));
            TextView clear = kit.medium("清除", 14, kit.accentInk());
            clear.setGravity(Gravity.CENTER);
            clear.setContentDescription("清除搜索内容");
            clear.setVisibility(query.isEmpty() ? View.GONE : View.VISIBLE);
            kit.press(clear, () -> { searchBox.setText(""); searchBox.requestFocus(); });
            searchBar.addView(clear, new LinearLayout.LayoutParams(kit.dp(52), kit.dp(48)));
            searchBox.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
            searchBox.setOnEditorActionListener((v, action, event) -> {
                if (action != android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH) return false;
                closeKeyboard();
                return true;
            });
            searchBox.addTextChangedListener(new android.text.TextWatcher() {
                @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
                @Override public void onTextChanged(CharSequence text, int start, int before, int count) { }
                @Override public void afterTextChanged(android.text.Editable text) {
                    query = text.toString();
                    clear.setVisibility(query.isEmpty() ? View.GONE : View.VISIBLE);
                    refilter();
                }
            });
            searchBar.setVisibility(searchOpen || !query.isEmpty() ? View.VISIBLE : View.GONE);
            page.addView(searchBar, kit.below(12));

            // Horizontal agent monogram filter chips
            filters = kit.row();
            android.widget.HorizontalScrollView across = new android.widget.HorizontalScrollView(activity);
            across.setHorizontalScrollBarEnabled(false); across.addView(filters);
            page.addView(across, kit.below(12));

            attention = kit.column();
            page.addView(attention);
            recent = kit.column();
            page.addView(recent);
            if (!problem.isEmpty()) page.addView(kit.button("重新扫码连接电脑", 0, activity::scan), kit.below(16));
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
            GradientDrawable dashed = kit.shape(kit.PANEL, 0, 20);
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

    private LinearLayout buildStatusPill(JSONArray list) {
        LinearLayout wrap = kit.row();
        wrap.setMinimumHeight(kit.dp(48));
        LinearLayout pill = kit.row();
        pill.setMinimumHeight(kit.dp(48));
        pill.setPadding(kit.dp(12), kit.dp(6), kit.dp(12), kit.dp(6));
        pill.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), 99));
        pillDotWrap = kit.haloDot(kit.MUTED, kit.RAISED);
        Motion.pulse(pillDotWrap, 0.68f, 1.12f, 2200);
        LinearLayout.LayoutParams dotLp = (LinearLayout.LayoutParams) pillDotWrap.getLayoutParams();
        dotLp.rightMargin = kit.dp(8);
        pill.addView(pillDotWrap, dotLp);

        String first = list.length() == 1 ? list.optJSONObject(0).optString("name", MainActivity.host(list.optJSONObject(0).optString("url"))) : list.length() + " 台电脑";
        pillName = kit.semibold(first, 13.5f, kit.INK);
        pillName.setSingleLine(true);
        pillName.setEllipsize(android.text.TextUtils.TruncateAt.END);
        pillName.setMaxWidth(kit.dp(135));
        pill.addView(pillName, new LinearLayout.LayoutParams(-2, -2, 1));

        pillState = kit.medium("连接中", 12.5f, kit.MUTED);
        pillState.setSingleLine(true);
        LinearLayout.LayoutParams stLp = new LinearLayout.LayoutParams(-2, -2);
        stLp.leftMargin = kit.dp(6);
        stLp.rightMargin = kit.dp(4);
        pill.addView(pillState, stLp);

        View down = kit.icon(R.drawable.ic_chevron, kit.MUTED, 14);
        down.setRotation(90);
        pill.addView(down);
        wrap.addView(pill);
        kit.press(wrap, () -> {
            JSONArray saved = activity.computers();
            if (saved.length() == 1) activity.manage(saved.optJSONObject(0).optString("url"));
            else activity.appPage("projects");
        });
        Motion.springPress(wrap, 0.96f);
        return wrap;
    }

    private void toggleSearch() {
        if (searchBox == null) return;
        if (searchBar.getVisibility() == View.VISIBLE && query.isEmpty()) {
            searchOpen = false;
            closeKeyboard();
            searchBar.setVisibility(View.GONE);
        } else {
            searchOpen = true;
            searchBar.setVisibility(View.VISIBLE);
            Motion.riseIn(searchBar, -kit.dp(8), 0);
            searchBox.requestFocus();
            android.view.inputmethod.InputMethodManager imm = (android.view.inputmethod.InputMethodManager) activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);
            if (imm != null) imm.showSoftInput(searchBox, android.view.inputmethod.InputMethodManager.SHOW_IMPLICIT);
        }
    }

    private void closeKeyboard() {
        android.view.inputmethod.InputMethodManager imm = (android.view.inputmethod.InputMethodManager) activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(searchBox.getWindowToken(), 0);
        searchBox.clearFocus();
    }

    private View welcome() {
        LinearLayout card = kit.cardBox(22);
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
        row.addView(kit.semibold(title, 15, kit.INK), new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(kit.text(note, 13, kit.MUTED));
        return row;
    }
    /** The heading of a section that folds away: the whole row is pressed, and the line beside the title stays. */
    private View heading(String title, String note, boolean folded, Runnable toggle) {
        LinearLayout row = (LinearLayout) heading(title, note);
        row.setMinimumHeight(kit.dp(48));
        View chevron = kit.icon(R.drawable.ic_chevron, Kit.tint(kit.MUTED, 160), 16);
        ((LinearLayout.LayoutParams) chevron.getLayoutParams()).leftMargin = kit.dp(6);
        chevron.setRotation(folded ? 0 : 90);
        row.addView(chevron);
        row.setContentDescription((folded ? "展开" : "收起") + title + "，" + note);
        kit.press(row, toggle);
        return row;
    }
    // A folded section stays folded the next time the app is opened.
    private boolean folded(String section) { return activity.prefs.getBoolean("fold-" + section, !"active".equals(section)); }
    private void fold(String section) { activity.prefs.edit().putBoolean("fold-" + section, !folded(section)).apply(); drawTasks(); }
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
                            data = new JSONObject(bytes.toString("UTF-8"));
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
                activity.runOnUiThread(() -> {
                    pending.remove(url);
                    if ("on".equals(answer.state)) prune(url, alive);
                    Snapshot before = snapshots.put(url, answer);
                    activity.waiting(waiting());
                    if (activity.showing("me")) activity.appPages.drawQuotas();
                    if (activity.showing("together")) {
                        boolean reload = before == null || !before.state.equals(answer.state) || !before.can.equals(answer.can)
                            || !answer.origin.equals(before.origin);
                        activity.appPages.deviceChanged(url, reload);
                    }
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
            kept.teams = previous.teams; kept.robots = previous.robots;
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
                if (terminal) alive.add(entry.optString("id"));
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
        if (counts[0] > 0) parts.add(counts[0] + " 个等你确认");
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
        // The overview is GET /api/terminal. Only registered workspaces are valid team_start targets.
        read.workspaces.addAll(strings(folders));
        JSONObject policies = device.optJSONObject("tool_policy");
        for (String tool : strings(device.optJSONArray("tools"))) {
            boolean chat = read.can.contains("chat") && ("claude".equals(tool) || "codex".equals(tool)
                || read.can.contains("chat-" + tool));
            if (!chat) continue;
            JSONObject policy = policies == null ? null : policies.optJSONObject(tool);
            if (policy != null && (!"auto".equals(policy.optString("mode")) || !"ready".equals(policy.optString("state")))) continue;
            if (!read.chatTools.contains(tool)) read.chatTools.add(tool);
        }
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
        List<AggregateSessions.Thing> things = new ArrayList<>();
        int online = 0, known = 0;
        boolean organizes = false;
        List<String> agyProcesses = new ArrayList<>();
        int[] total = new int[4];
        for (int i = 0; i < list.length(); i++) {
            JSONObject computer = list.optJSONObject(i);
            if (computer == null) continue;
            String url = computer.optString("url"), name = computer.optString("name");
            Snapshot snapshot = snapshots.get(url);
            if (snapshot == null) continue;
            known++;
            if (attention != null) things.addAll(workOf(url, name));
            if (!"on".equals(snapshot.state)) continue;
            online++;
            organizes |= snapshot.can.contains("organize");
            for (long at : snapshot.agyStarts) agyProcesses.add(name + " · " +
                java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.SHORT, java.text.DateFormat.SHORT).format(new java.util.Date(at)) + " 启动");
            Map<String, Long> looked = seen(url);
            int[] counts = AggregateSessions.counts(snapshot.projects, looked);
            for (int k = 0; k < 4; k++) total[k] += counts[k];
        }
        if (known > 0 && summary != null) {
            List<String> parts = new ArrayList<>();
            parts.add(list.length() == 1 ? (online == 1 ? "电脑在线" : "电脑离线") : online + " / " + list.length() + " 台在线");
            kit.stands(summary, android.text.TextUtils.join(" · ", parts), total[0] > 0 ? kit.BAD : kit.MUTED, online > 0 ? kit.goodDot() : kit.BAD);
        }
        if (known > 0 && pillState != null && pillDotWrap != null) {
            boolean anyOnline = online > 0;
            String label = list.length() == 1 ? (anyOnline ? "在线" : "离线") : online + "/" + list.length() + " 在线";
            pillState.setText(label);
            pillState.setTextColor(anyOnline ? kit.goodInk() : kit.BAD);
            pillDotWrap.setBackground(kit.shape(anyOnline ? kit.goodSoft() : kit.badSoft(), 0, 7));
            ((FrameLayout) pillDotWrap).getChildAt(0).setBackground(kit.shape(anyOnline ? kit.goodDot() : kit.BAD, 0, 4));
        }
        if (external != null) {
            external.setVisibility(agyProcesses.isEmpty() ? View.GONE : View.VISIBLE);
            if (!agyProcesses.isEmpty()) {
                external.setText("电脑上的 Antigravity CLI · " + agyProcesses.size() + " 个进程  ›");
                kit.press(external, () -> kit.sheet("电脑上的 Antigravity CLI",
                    android.text.TextUtils.join("\n", agyProcesses) + "\n\n独立进程仅显示启动时间。要在手机上输入，请从项目新建 Antigravity 终端。",
                    new String[]{"关闭"}, null, -1, which -> {}));
            }
        }
        if (attention == null) return;
        if (organizeButton != null) organizeButton.setVisibility(organizes ? View.VISIBLE : View.GONE);
        computerCount = list.length();
        onlineCount = online;
        knownCount = known;
        supportsOrganize = organizes;
        taskIndex = new AggregateSessions.BoardIndex(things);
        drawTasks();
    }

    private void refilter() {
        foundPage = 0;
        if (!focusState.isEmpty() && (followOnly || !query.trim().isEmpty())) {
            focusState = "";
            draw();
        } else drawTasks();
    }

    private void drawMonitor(AggregateSessions.Board board) {
        monitorCard.setVisibility(board.searched ? View.GONE : View.VISIBLE);
        if (board.searched) return;
        int[] counts = {board.counts.waiting, board.counts.running, board.counts.paused};
        for (int i = 0; i < counts.length; i++) {
            boolean picked = FOCUS_KEYS[i].equals(focusState);
            metricCells[i].setSelected(picked);
            metricLabels[i].setTextColor(picked ? kit.accentInk() : kit.MUTED);
            metrics[i].setTextColor(picked || (i == 0 && counts[i] > 0) ? kit.accentInk() : kit.INK);
            if (knownCount == 0) metrics[i].setText("—");
            else Motion.countTo(metrics[i], counts[i]);
        }
    }

    private void drawTasks() {
        if (taskIndex == null) return;
        AggregateSessions.Board board = taskIndex.filter(query, tool, source, followOnly);
        board.groupHistory();
        drawMonitor(board);
        drawFilters(board, supportsOrganize, board.followCount);
        boolean several = computerCount > 1;
        boolean showNeeds = focusState.isEmpty() || "needs".equals(focusState);
        boolean showActive = focusState.isEmpty() || "active".equals(focusState);
        boolean showOpened = focusState.isEmpty();
        int shown = Math.min(recentOpen ? RECENT_ALL : RECENT, board.recent.size());
        int lastPage = board.lastPage(FOUND);
        int page = Math.min(foundPage, lastPage);
        // While computers reconnect, the page saved by the activity may still arrive.
        if (knownCount == computerCount && onlineCount > 0) foundPage = page;
        List<AggregateSessions.Thing> visible = new ArrayList<>();
        if (board.searched) visible.addAll(board.page(page, FOUND));
        else {
            if (showNeeds) visible.addAll(board.needs);
            if (focusState.isEmpty()) {
                visible.addAll(board.replies);
                visible.addAll(board.unseen);
            }
            if (focusState.isEmpty() || "paused".equals(focusState)) visible.addAll(board.paused);
            if (focusState.isEmpty()) {
                visible.addAll(board.failed); visible.addAll(board.offline);
                if (!folded("archived")) visible.addAll(board.archived);
            }
            if (showActive && !folded("active")) visible.addAll(board.active.subList(0, Math.min(board.active.size(), TASKS)));
            if (showOpened && !folded("opened")) visible.addAll(board.opened.subList(0, Math.min(board.opened.size(), TASKS)));
            if (focusState.isEmpty()) {
                visible.addAll(board.pinned);
                if (!folded("orphans")) visible.addAll(board.orphans);
                if (!folded("recent")) visible.addAll(board.recent.subList(0, shown));
            }
        }
        long now = System.currentTimeMillis();
        StringBuilder mark = new StringBuilder();
        for (List<AggregateSessions.Thing> part : java.util.Arrays.asList(board.needs, board.replies, board.unseen, board.pinned, board.active, board.opened, board.recent, board.orphans, board.paused, board.failed, board.offline, board.archived, board.found)) {
            mark.append(part.size()).append('|');
        }
        taskPreviews.clear();
        for (AggregateSessions.Thing task : visible) {
            AggregateSessions.Entry entry = task.entry;
            mark.append(task.work()).append(task.offline).append(entry.retryAt).append(entry.limitReset).append(entry.said).append(folded("archived"));
            for (AggregateSessions.Entry m : entry.members) mark.append(m.id).append(m.taskId).append(m.childTitle).append(m.childStatus()).append(m.result);
            String preview = board.preview(entry);
            taskPreviews.put(task, preview);
            mark.append(taskKey(task)).append('\n').append(entry.id).append('\n').append(task.kind).append('\n').append(entry.shownTitle()).append('\n').append(entry.taskDetail()).append('\n').append(task.computer).append('\n')
                .append(AggregateSessions.where(entry)).append('\n').append(entry.pinned).append(entry.hidden).append(canEnd(task.url, entry)).append(ending.contains(task.url + '\n' + entry.id))
                .append(entry.team ? "\nT:" + entry.teamPhase + ":" + entry.teamNote + ":" + entry.teamConfirm : "")
                .append(preview).append('\n').append(entry.organizeSummary).append(entry.organizeTags).append(entry.followUp).append('\n')
                .append(entry.askId).append('\n').append(entry.askText).append('\n').append(entry.answerWay).append(entry.canAnswer).append(entry.canSay).append(canOrganize(task)).append('\n');
            if ("done".equals(task.kind)) mark.append(entry.at).append('\n');
            if (!task.running()) mark.append(AggregateSessions.ago(AggregateSessions.recent(entry), now)).append('\n');
        }
        mark.append(folded("archived")).append(folded("orphans")).append(recentOpen).append(folded("active")).append(folded("opened")).append(folded("recent")).append(board.searched)
            .append(page).append(followOnly).append(query.trim().isEmpty()).append(several).append(tool).append('|').append(source).append('|').append(focusState).append(onlineCount).append('/').append(knownCount).append('/').append(computerCount);
        if (mark.toString().equals(attentionMark)) {
            for (AggregateSessions.Thing task : visible) {
                TextView peek = peeks.get(task.url + '\n' + task.entry.id);
                if (peek == null) continue;
                if (!task.entry.said.contentEquals(peek.getText())) peek.setText(task.entry.said);
                peek.setVisibility(task.entry.said.isEmpty() ? View.GONE : View.VISIBLE);
            }
            return;
        }
        attentionMark = mark.toString();
        if (taskScroll != null && !taskRows.isEmpty()) rememberPosition(taskScroll);
        taskRows.clear();
        if (taskScroll != null && (scrollY > 0 || !rowAnchor.isEmpty())) restorePosition(taskScroll);
        peeks.clear();
        attention.removeAllViews(); recent.removeAllViews();
        if (board.searched) {
            String resultTitle = followOnly && query.trim().isEmpty() ? "待跟进" : "搜索结果";
            String resultCount = board.found.isEmpty() ? "没有找到" : board.found.size() + " 个";
            if (lastPage > 0) resultCount += " · " + (page + 1) + " / " + (lastPage + 1) + " 页";
            View title = heading(resultTitle, resultCount);
            title.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            attention.addView(title, kit.below(14));
            if (onlineCount < computerCount) attention.addView(kit.text(
                knownCount < computerCount ? "正在连接其余电脑…" : "仅搜索在线电脑", 13, kit.MUTED), kit.below(6));
            if (!visible.isEmpty()) {
                if (lastPage > 0) attention.addView(pager(page, lastPage), kit.below(8));
                groupedSection(attention, "", "", visible, FOUND, several, null, null);
                if (lastPage > 0 && visible.size() > 5) attention.addView(pager(page, lastPage), kit.below(8));
            } else if (knownCount == computerCount && onlineCount == 0) {
                attention.addView(kit.button("查看电脑", 1, () -> activity.appPage("projects")), kit.below(12));
            } else if (!tool.isEmpty() || !source.isEmpty() || followOnly) {
                attention.addView(kit.button("清除筛选条件", 1, this::clearFilters), kit.below(12));
            } else if (onlineCount > 0) {
                attention.addView(kit.text("可尝试更短的标题、项目名或最近消息中的关键词。", 13, kit.MUTED), kit.below(8));
            }
            return;
        }
        if (showNeeds) {
            heroSection(attention, "等我拍板", board.counts.waiting + " 个", board.needs, board.needs.size(), several, null);
        }
        if (showActive) {
            heroSection(attention, "运行中", board.counts.running + " 个", board.active, TASKS, several, "active");
            if (!folded("active") && board.active.size() > TASKS) attention.addView(kit.text("另外 " + (board.active.size() - TASKS) + " 个在各自的项目里。", 12.5f, kit.MUTED), kit.below(8));
        }
        if (focusState.isEmpty() || "paused".equals(focusState)) heroSection(attention, "暂停", board.counts.paused + " 个", board.paused, board.paused.size(), several, null);
        if (focusState.isEmpty()) {
            heroSection(attention, "失败", board.counts.failed + " 个", board.failed, board.failed.size(), several, null);
            heroSection(attention, "已完成", board.counts.done + " 个", board.unseen, board.unseen.size(), several, null);
            groupedSection(attention, "电脑离线", "上次内容", board.offline, board.offline.size(), true, null, null);
            groupedSection(attention, "等你回复", board.replies.size() + " 个", board.replies, board.replies.size(), several, null, null);
        }
        if (showOpened) {
            groupedSection(attention, "已打开", "等待输入的排在前面", board.opened, TASKS, several, "opened", null);
            if (!folded("opened") && board.opened.size() > TASKS) attention.addView(kit.text("另外 " + (board.opened.size() - TASKS) + " 个可以搜索到，也在对应的项目里。", 12.5f, kit.MUTED), kit.below(8));
        }
        if (!focusState.isEmpty()) {
            if (attention.getChildCount() == 0 && onlineCount > 0) {
                String empty = "needs".equals(focusState) ? "没有等我拍板的任务" : "active".equals(focusState) ? "没有正在运行的任务" : "没有暂停的任务";
                attention.addView(kit.text(empty, 14, kit.MUTED), kit.below(14));
            }
            TextView resetFocus = kit.semibold("显示全部任务与历史", 13.5f, kit.accentInk());
            resetFocus.setGravity(Gravity.CENTER);
            resetFocus.setMinHeight(kit.dp(48));
            resetFocus.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), 14));
            kit.press(resetFocus, () -> { focusState = ""; drawTasks(); });
            attention.addView(resetFocus, kit.below(14));
            return;
        }
        groupedSection(attention, "置顶记录", board.pinned.size() + " 个", board.pinned, board.pinned.size(), several, null, null);
        groupedSection(recent, "历史子任务", board.orphans.size() + " 个", board.orphans, board.orphans.size(), several, "orphans", null);
        Runnable moreRecent = board.recent.size() > RECENT ? () -> { recentOpen = !recentOpen; drawTasks(); } : null;
        String moreLabel = recentOpen ? "只显示前 " + RECENT + " 个" : "显示前 " + Math.min(RECENT_ALL, board.recent.size()) + " 个";
        groupedSection(recent, "最近", board.recent.size() + " 个", board.recent, shown, several, "recent", moreRecent != null ? new Object[]{moreLabel, moreRecent} : null);
        if (!board.recent.isEmpty() && !folded("recent") && recentOpen && board.recent.size() > shown) {
            recent.addView(kit.text("另外 " + (board.recent.size() - shown) + " 个可以搜索到，也在对应的项目里。", 12.5f, kit.MUTED), kit.below(6));
        }
        groupedSection(recent, "已归档", board.counts.archived + " 个", board.archived, board.archived.size(), several, "archived", null);
        if (attention.getChildCount() > 0 || recent.getChildCount() > 0) return;
        if (!tool.isEmpty() || !source.isEmpty()) {
            LinearLayout empty = kit.cardBox(22);
            empty.setPadding(kit.dp(20), kit.dp(28), kit.dp(20), kit.dp(28));
            empty.setGravity(Gravity.CENTER_HORIZONTAL);
            empty.addView(kit.medium("这里暂时没有会话", 14.5f, kit.INK));
            empty.addView(kit.text("没有符合当前筛选的对话或终端", 12.5f, kit.MUTED), kit.below(4));
            attention.addView(empty, kit.below(16));
        } else if (onlineCount > 0) {
            LinearLayout empty = kit.cardBox(22);
            empty.setPadding(kit.dp(20), kit.dp(32), kit.dp(20), kit.dp(28));
            empty.setGravity(Gravity.CENTER_HORIZONTAL);
            empty.addView(kit.semibold("还没有对话", 15.5f, kit.INK));
            empty.addView(kit.text("新建一段对话，或在电脑上打开 AI 工具即可同步到这里", 12.5f, kit.MUTED), kit.below(4));
            LinearLayout.LayoutParams middle = new LinearLayout.LayoutParams(-2, -2);
            middle.gravity = Gravity.CENTER_HORIZONTAL; middle.topMargin = kit.dp(16);
            empty.addView(kit.button("新任务", 0, this::newConversation), middle);
            attention.addView(empty, kit.below(18));
        } else if (knownCount == computerCount) {
            LinearLayout empty = kit.cardBox(22);
            empty.setPadding(kit.dp(20), kit.dp(32), kit.dp(20), kit.dp(28));
            empty.setGravity(Gravity.CENTER_HORIZONTAL);
            empty.addView(kit.semibold(computerCount == 1 ? "电脑不在线" : "电脑都不在线", 15.5f, kit.INK));
            LinearLayout.LayoutParams middle = new LinearLayout.LayoutParams(-2, -2);
            middle.gravity = Gravity.CENTER_HORIZONTAL; middle.topMargin = kit.dp(14);
            empty.addView(kit.button("查看电脑", 1, () -> activity.appPage("projects")), middle);
            attention.addView(empty, kit.below(18));
        }
    }

    private View pager(int page, int last) {
        LinearLayout row = kit.row();
        row.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), 16));
        String[] labels = {"首页", "上一页", "下一页", "末页"};
        int[] targets = {0, page - 1, page + 1, last};
        for (int i = 0; i < labels.length; i++) {
            int target = targets[i];
            boolean enabled = target >= 0 && target <= last && target != page;
            TextView button = kit.medium(labels[i], 13, enabled ? kit.accentInk() : kit.MUTED);
            button.setGravity(Gravity.CENTER);
            button.setMinHeight(kit.dp(48));
            kit.press(button, () -> {
                closeKeyboard();
                foundPage = target;
                drawTasks();
                ScrollView scroll = taskScroll;
                if (scroll != null) scroll.post(() -> {
                    if (scroll == taskScroll && attention != null) scroll.scrollTo(0, attention.getTop());
                });
            });
            button.setEnabled(enabled);
            row.addView(button, new LinearLayout.LayoutParams(0, -2, 1));
        }
        return row;
    }

    /** Hero cards for active/confirm tasks (separate elevated 22dp cards with live status strip + actions). */
    private void heroSection(LinearLayout into, String title, String note, List<AggregateSessions.Thing> things, int most, boolean several, String fold) {
        if (things.isEmpty()) return;
        boolean folded = fold != null && folded(fold);
        if (!title.isEmpty()) into.addView(fold == null ? heading(title, note) : heading(title, note, folded, () -> fold(fold)), kit.below(into.getChildCount() == 0 ? 16 : 20));
        for (int i = 0; !folded && i < Math.min(most, things.size()); i++) {
            into.addView(heroTaskCard(things.get(i), several), kit.below(i == 0 && fold != null ? 2 : 10));
        }
    }

    /** Unified 22dp white container card for opened/pinned/recent sessions, with crisp dividers. */
    private void groupedSection(LinearLayout into, String title, String note, List<AggregateSessions.Thing> things, int most, boolean several, String fold, Object[] footer) {
        if (things.isEmpty()) return;
        boolean folded = fold != null && folded(fold);
        if (!title.isEmpty()) into.addView(fold == null ? heading(title, note) : heading(title, note, folded, () -> fold(fold)), kit.below(into.getChildCount() == 0 ? 16 : 20));
        if (folded) return;
        LinearLayout group = kit.cardBox(22);
        int count = Math.min(most, things.size());
        for (int i = 0; i < count; i++) {
            if (i > 0) group.addView(kit.insetDivider(66));
            group.addView(compactTaskRow(things.get(i), several));
        }
        if (footer != null) {
            group.addView(kit.insetDivider(0));
            TextView more = kit.medium((String) footer[0], 13.5f, kit.accentInk());
            more.setGravity(Gravity.CENTER);
            more.setMinHeight(kit.dp(48));
            kit.press(more, (Runnable) footer[1]);
            group.addView(more);
        }
        into.addView(group, kit.below(fold != null ? 2 : 10));
    }

    private static List<String> strings(JSONArray array) {
        List<String> out = new ArrayList<>();
        for (int i = 0; array != null && i < array.length(); i++) if (!array.optString(i).isEmpty()) out.add(array.optString(i));
        return out;
    }

    private void clearFilters() {
        tool = "";
        source = "";
        followOnly = false;
        refilter();
    }

    private void drawFilters(AggregateSessions.Board board, boolean organizes, int followCount) {
        if (filters == null) return;
        List<String> tools = new ArrayList<>(board.tools), sources = new ArrayList<>(board.sources);
        for (Snapshot snapshot : snapshots.values()) for (AggregateSessions.Project project : snapshot.projects) {
            for (String known : new String[]{"claude", "codex", "agy", "opencode", "qoder", "cline", "pi", "omp"}) if (project.tools.contains(known) && !tools.contains(known)) tools.add(known);
            for (String known : new String[]{"term", "app"}) if (project.sources.contains(known) && !sources.contains(known)) sources.add(known);
        }
        if (!tool.isEmpty() && !tools.contains(tool)) tools.add(tool);
        if (!source.isEmpty() && !sources.contains(source)) sources.add(source);
        if (tools.size() < 2 && tool.isEmpty()) tools.clear();
        if (sources.size() < 2 && source.isEmpty()) sources.clear();
        String mark = tools + "|" + sources + "|" + tool + "|" + source + "|" + organizes + "|" + followOnly + "|" + followCount;
        if (mark.equals(filtersMark)) return;
        filtersMark = mark;
        filters.removeAllViews();
        boolean showFollow = (organizes && followCount > 0) || followOnly;
        if (tools.isEmpty() && sources.isEmpty() && !showFollow) return;
        filters.addView(filterChip("全部", "", tool.isEmpty() && source.isEmpty() && !followOnly, this::clearFilters));
        if (showFollow) filters.addView(filterChip(followCount > 0 ? "待跟进 · " + followCount : "待跟进", "", followOnly, () -> { followOnly = !followOnly; refilter(); }));
        for (final String one : tools) filters.addView(filterChip(AggregateSessions.toolName(one), one, one.equals(tool), () -> { tool = one.equals(tool) ? "" : one; refilter(); }));
        if (!tools.isEmpty() && !sources.isEmpty()) {
            View between = new View(activity);
            between.setBackgroundColor(kit.LINE);
            LinearLayout.LayoutParams thin = new LinearLayout.LayoutParams(kit.dp(1), kit.dp(18));
            thin.rightMargin = kit.dp(8);
            filters.addView(between, thin);
        }
        for (final String one : sources) filters.addView(filterChip(AggregateSessions.sourceLabel(one), "", one.equals(source), () -> { source = one.equals(source) ? "" : one; refilter(); }));
    }

    private View filterChip(String label, String toolKey, boolean on, Runnable action) {
        FrameLayout wrap = new FrameLayout(activity);
        wrap.setMinimumHeight(kit.dp(48));
        LinearLayout pill = kit.row();
        String mono = toolKey.isEmpty() ? "" : Kit.toolMono(toolKey);
        int bg = on ? kit.accentSoft() : kit.PANEL;
        int fg = on ? kit.accentInk() : kit.INK;
        int bd = on ? Kit.mix(kit.ACCENT, kit.cardBorder(), .32f) : kit.cardBorder();
        pill.setBackground(kit.shape(bg, bd, 99));
        pill.setPadding(kit.dp(mono.isEmpty() ? 16 : 7), 0, kit.dp(16), 0);
        if (!mono.isEmpty()) {
            TextView badge = kit.bold(mono, 10, kit.toolBadgeFg(toolKey));
            badge.setGravity(Gravity.CENTER);
            badge.setIncludeFontPadding(false);
            badge.setBackground(kit.shape(kit.toolBadgeBg(toolKey), on ? Kit.tint(kit.ACCENT, 40) : 0, 13));
            LinearLayout.LayoutParams bLp = new LinearLayout.LayoutParams(kit.dp(26), kit.dp(26));
            bLp.rightMargin = kit.dp(8);
            pill.addView(badge, bLp);
        }
        TextView text = on ? kit.semibold(label, 13.5f, fg) : kit.medium(label, 13.5f, fg);
        text.setSingleLine(true);
        pill.addView(text);
        wrap.addView(pill, new FrameLayout.LayoutParams(-2, kit.dp(40), Gravity.CENTER_VERTICAL));
        wrap.setContentDescription(label + (on ? "，已选" : ""));
        kit.press(wrap, action);
        Motion.springPress(wrap, 0.94f);
        LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(-2, -2);
        gap.rightMargin = kit.dp(8);
        wrap.setLayoutParams(gap);
        return wrap;
    }

    private View childPreview(AggregateSessions.Thing task) {
        List<AggregateSessions.Entry> children = task.entry.children();
        List<AggregateSessions.Entry> members = new ArrayList<>();
        for (AggregateSessions.Entry member : task.entry.members) if (!member.child && !task.entry.robot) members.add(member);
        if (children.isEmpty() && members.isEmpty()) return null;
        LinearLayout box = kit.column();
        box.setPadding(kit.dp(10), kit.dp(7), kit.dp(10), kit.dp(4));
        box.setBackground(kit.shape(kit.RAISED, 0, 12));
        LinearLayout more = kit.column();
        int shown = Math.min(3, children.size());
        for (int i = 0; i < children.size(); i++) {
            AggregateSessions.Entry child = children.get(i);
            LinearLayout row = kit.row();
            row.setMinimumHeight(kit.dp(48));
            TextView title = kit.medium(child.childTitle.isEmpty() ? child.shownTitle() : child.childTitle, 13.5f, kit.INK);
            title.setSingleLine(true); title.setEllipsize(android.text.TextUtils.TruncateAt.END);
            LinearLayout texts = kit.column();
            texts.addView(title);
            String childWork = child.childStatus();
            String status = "waiting".equals(childWork) ? "等回答" : "queued".equals(childWork) ? "排队中" : "cancelled".equals(childWork) ? "已停止" : WorkState.label(childWork);
            String note = !child.result.isEmpty() ? child.result : child.said;
            long childRetry = child.retryAt > 0 ? child.retryAt : "waiting".equals(child.limitState) ? child.limitReset : 0;
            if ("paused".equals(childWork) && childRetry > 0) {
                String time = new java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault())
                    .format(new java.util.Date(childRetry * 1000L));
                note = time + " 自动继续" + (note.isEmpty() ? "" : " · " + note);
            }
            String meta = child.toolName() + " · " + status + (note.isEmpty() ? "" : " · " + note);
            TextView detail = kit.line(meta, 12, kit.MUTED, false);
            detail.setSingleLine(true); detail.setEllipsize(android.text.TextUtils.TruncateAt.END);
            texts.addView(detail, kit.below(1));
            row.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));
            final AggregateSessions.Entry picked = child;
            kit.press(row, () -> openTask(picked.id.isEmpty() ? task : new AggregateSessions.Thing(task.url, task.computer, picked, picked.kind(null))));
            (i < shown ? box : more).addView(row);
        }
        if (children.size() > shown) {
            more.setVisibility(View.GONE);
            TextView toggle = kit.medium("还有 " + (children.size() - shown) + " 个", 12.5f, kit.accentInk());
            toggle.setGravity(Gravity.CENTER_VERTICAL); toggle.setMinHeight(kit.dp(48));
            kit.press(toggle, () -> { boolean open = more.getVisibility() != View.VISIBLE; more.setVisibility(open ? View.VISIBLE : View.GONE); toggle.setText(open ? "收起子任务" : "还有 " + (children.size() - shown) + " 个"); });
            box.addView(toggle);
        }
        box.addView(more);
        if (!members.isEmpty()) {
            LinearLayout rows = kit.column(); rows.setVisibility(View.GONE);
            TextView toggle = kit.medium("成员与前任领队", 13, kit.accentInk());
            toggle.setMinHeight(kit.dp(48)); toggle.setGravity(Gravity.CENTER_VERTICAL);
            kit.press(toggle, () -> rows.setVisibility(rows.getVisibility() == View.GONE ? View.VISIBLE : View.GONE));
            for (AggregateSessions.Entry m : members) {
                TextView row = kit.medium(m.role + " · " + m.toolName() + " · " + m.place(), 13, kit.INK);
                row.setMinHeight(kit.dp(48)); row.setGravity(Gravity.CENTER_VERTICAL);
                kit.press(row, () -> openTask(new AggregateSessions.Thing(task.url, task.computer, m, m.kind(null))));
                rows.addView(row);
            }
            box.addView(toggle); box.addView(rows);
        }
        return box;
    }

    /** Hero elevated card for running & needs-confirmation sessions, faithful to the design. */
    View heroTaskCard(AggregateSessions.Thing task, boolean several) {
        final AggregateSessions.Entry entry = task.entry;
        boolean confirm = AggregateSessions.needs(task.kind);
        boolean closing = ending.contains(task.url + '\n' + entry.id);

        LinearLayout card = kit.cardBox(22);
        card.setPadding(kit.dp(16), kit.dp(16), kit.dp(16), kit.dp(16));

        // Header: 42dp tool monogram badge + title + project/location row
        LinearLayout header = kit.row();
        header.setGravity(Gravity.TOP);
        header.addView(entry.team ? kit.tintedTile(R.drawable.ic_tab_together, kit.toolBadgeBg("agy"), kit.toolBadgeFg("agy"), 42, 13f) : kit.toolBadge(entry.displayTool(), 42));
        LinearLayout info = kit.column();
        info.setPadding(kit.dp(12), 0, 0, 0);
        info.addView(kit.title(entry.shownTitle(), 16, kit.INK, true));
        LinearLayout placeRow = kit.row();
        if (!entry.place().isEmpty()) {
            View tag = projectTag(entry);
            ((LinearLayout.LayoutParams) tag.getLayoutParams()).rightMargin = kit.dp(6);
            ((LinearLayout.LayoutParams) tag.getLayoutParams()).topMargin = 0;
            placeRow.addView(tag);
        }
        String loc = entry.team
            ? AggregateSessions.teamWho(entry) + (several ? " · " + task.computer : "")
            : entry.toolName() + (AggregateSessions.location(entry).isEmpty() ? "" : " · " + AggregateSessions.location(entry)) + (several ? " · " + task.computer : "");
        placeRow.addView(kit.line(loc, 12.5f, kit.MUTED, false), new LinearLayout.LayoutParams(0, -2, 1));
        info.addView(placeRow, kit.below(6));
        header.addView(info, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(header);

        // Live status strip (warm amber for running, soft red for confirm)
        LinearLayout strip = kit.column();
        strip.setPadding(kit.dp(12), kit.dp(11), kit.dp(12), kit.dp(11));
        int stripBg = confirm ? kit.badSoft() : kit.busySoft();
        int stripFg = confirm ? kit.BAD : kit.busyInk();
        int dotColor = confirm ? kit.BAD : kit.busyDot();
        strip.setBackground(kit.shape(stripBg, 0, 14));
        LinearLayout stripTop = kit.row();
        View dot = kit.dot(dotColor, 8);
        ((LinearLayout.LayoutParams) dot.getLayoutParams()).rightMargin = kit.dp(8);
        Motion.pulse(dot, 0.32f, 1.28f, 1500);
        stripTop.addView(dot);
        String work = entry.work(task.kind);
        String retry = "";
        long retryAt = entry.retryAt > 0 ? entry.retryAt : "waiting".equals(entry.limitState) ? entry.limitReset : 0;
        if ("paused".equals(work) && retryAt > 0) {
            retry = new java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault())
                .format(new java.util.Date(retryAt * 1000L)) + " 自动继续";
        }
        String stripLabel = task.offline ? "电脑离线" : closing ? "正在结束" : !retry.isEmpty() ? retry : entry.robot && "paused".equals(work) ? "已停用" : WorkState.label(work);
        if (!entry.taskDetail().isEmpty()) stripLabel += " · " + entry.taskDetail();
        stripTop.addView(kit.semibold(stripLabel, 13, stripFg), new LinearLayout.LayoutParams(0, -2, 1));
        String when = AggregateSessions.ago(AggregateSessions.recent(entry), System.currentTimeMillis());
        if (!when.isEmpty()) stripTop.addView(kit.mono(when, 12, stripFg));
        strip.addView(stripTop);

        if (entry.team) {
            String teamPeek = !entry.said.isEmpty() ? entry.said : ("team-verify".equals(task.kind) ? "领队正在验收成员改动与结果" : "");
            if (!teamPeek.isEmpty()) {
                TextView peek = kit.text(teamPeek, 12, confirm ? kit.BAD : kit.busyInk());
                peek.setSingleLine(!confirm);
                peek.setEllipsize(android.text.TextUtils.TruncateAt.END);
                strip.addView(peek, kit.below(6));
            }
        } else if (entry.terminal || entry.reached) {
            String snippet = confirm && !entry.askText.isEmpty() ? entry.askText : entry.said;
            TextView peek = kit.mono(snippet, 12, confirm ? kit.BAD : kit.busyInk());
            peek.setSingleLine(!confirm);
            peek.setEllipsize(android.text.TextUtils.TruncateAt.END);
            peek.setVisibility(snippet.isEmpty() ? View.GONE : View.VISIBLE);
            strip.addView(peek, kit.below(6));
            if (!confirm) peeks.put(task.url + '\n' + entry.id, peek);
        }
        card.addView(strip, kit.below(14));
        View children = childPreview(task);
        if (children != null) card.addView(children, kit.below(12));

        // Bottom action bar: inline Allow/Deny for confirm tasks when supported, or primary open/say/stop controls
        LinearLayout actions = kit.row();
        if (confirm && entry.team && !task.offline) {
            Snapshot snap = snapshots.get(task.url);
            for (int i = 0; snap != null && i < snap.teams.length(); i++) {
                JSONObject team = snap.teams.optJSONObject(i);
                if (team == null || !entry.id.equals(team.optString("id"))) continue;
                JSONArray pieces = team.optJSONArray("tasks");
                for (int j = 0; pieces != null && j < pieces.length(); j++) {
                    JSONObject part = pieces.optJSONObject(j);
                    if (part != null && "waiting".equals(part.optString("state"))) activity.appPages.choices(card, task.url, entry.id, part);
                }
            }
        }
        AggregateSessions.Entry approval = entry;
        for (AggregateSessions.Entry m : entry.members) if (m.canAnswer && !m.askId.isEmpty() && "confirm".equals(m.kind(null))) { approval = m; break; }
        final AggregateSessions.Thing answer = approval == entry ? task : new AggregateSessions.Thing(task.url, task.computer, approval, "confirm");
        boolean inlineApprove = !task.offline && confirm && approval.canAnswer && !approval.askId.isEmpty() && !approval.askText.isEmpty();
        if (inlineApprove && approval != entry) card.addView(kit.medium(approval.askText, 14, kit.INK), kit.below(8));
        if (inlineApprove) {
            TextView allowBtn = kit.semibold("允许一次", 14, kit.onSolidInk());
            allowBtn.setGravity(Gravity.CENTER);
            allowBtn.setMinHeight(kit.dp(48));
            allowBtn.setBackground(kit.shape(kit.solidInk(), 0, 14));
            kit.press(allowBtn, () -> answerRemote(answer, true));
            Motion.springPress(allowBtn, 0.97f);
            actions.addView(allowBtn, new LinearLayout.LayoutParams(0, kit.dp(48), 1));

            TextView denyBtn = kit.semibold("拒绝", 14, kit.BAD);
            denyBtn.setGravity(Gravity.CENTER);
            denyBtn.setMinHeight(kit.dp(48));
            denyBtn.setPadding(kit.dp(16), 0, kit.dp(16), 0);
            denyBtn.setBackground(kit.shape(kit.badSoft(), 0, 14));
            kit.press(denyBtn, () -> answerRemote(answer, false));
            Motion.springPress(denyBtn, 0.96f);
            LinearLayout.LayoutParams dLp = new LinearLayout.LayoutParams(-2, kit.dp(48));
            dLp.leftMargin = kit.dp(8);
            actions.addView(denyBtn, dLp);

            TextView viewBtn = kit.medium("详情", 13.5f, kit.INK);
            viewBtn.setGravity(Gravity.CENTER);
            viewBtn.setMinHeight(kit.dp(48));
            viewBtn.setPadding(kit.dp(14), 0, kit.dp(14), 0);
            viewBtn.setBackground(kit.shape(kit.RAISED, 0, 14));
            kit.press(viewBtn, () -> openTask(task));
            LinearLayout.LayoutParams vLp = new LinearLayout.LayoutParams(-2, kit.dp(48));
            vLp.leftMargin = kit.dp(8);
            actions.addView(viewBtn, vLp);
        } else {
            String primaryLabel = entry.team
                ? ("confirm".equals(task.kind) ? "去确认 ›" : "team-choose".equals(task.kind) ? "去选方案 ›" : "查看任务 ›")
                : (confirm ? "去确认 ›" : "打开会话 ›");
            TextView openBtn = kit.semibold(primaryLabel, 14, kit.onSolidInk());
            openBtn.setGravity(Gravity.CENTER);
            openBtn.setMinHeight(kit.dp(48));
            openBtn.setBackground(kit.shape(confirm ? kit.BAD : kit.solidInk(), 0, 14));
            kit.press(openBtn, () -> openTask(task));
            Motion.springPress(openBtn, 0.97f);
            actions.addView(openBtn, new LinearLayout.LayoutParams(0, kit.dp(48), 1));
        }

        boolean canQuickSay = !entry.team && !confirm && ((entry.terminal && "running".equals(entry.state)) || (entry.reached && entry.canSay));
        if (canQuickSay) {
            FrameLayout sayBtn = new FrameLayout(activity);
            sayBtn.setBackground(kit.shape(kit.RAISED, 0, 14));
            sayBtn.addView(kit.icon(R.drawable.ic_say, kit.INK, 18), new FrameLayout.LayoutParams(kit.dp(18), kit.dp(18), Gravity.CENTER));
            sayBtn.setContentDescription("给“" + entry.shownTitle() + "”发消息");
            kit.press(sayBtn, () -> sayTask(task));
            Motion.springPress(sayBtn, 0.93f);
            LinearLayout.LayoutParams sLp = new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48));
            sLp.leftMargin = kit.dp(8);
            actions.addView(sayBtn, sLp);
        }
        if (canEnd(task.url, entry)) {
            FrameLayout stopBtn = new FrameLayout(activity);
            stopBtn.setBackground(kit.shape(kit.badSoft(), 0, 14));
            stopBtn.addView(kit.icon(R.drawable.ic_stop, kit.BAD, 16), new FrameLayout.LayoutParams(kit.dp(16), kit.dp(16), Gravity.CENTER));
            stopBtn.setContentDescription(closing ? "正在结束“" + entry.shownTitle() + "”" : "结束“" + entry.shownTitle() + "”");
            stopBtn.setEnabled(!closing);
            stopBtn.setAlpha(closing ? .4f : 1f);
            kit.press(stopBtn, () -> stopTask(task));
            Motion.springPress(stopBtn, 0.93f);
            LinearLayout.LayoutParams stLp = new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48));
            stLp.leftMargin = kit.dp(8);
            actions.addView(stopBtn, stLp);
        }
        if (canOrganize(task)) actions.addView(organizeMenu(task));
        card.addView(actions, kit.below(12));

        kit.press(card, () -> press(task));
        card.setOnLongClickListener(v -> { if (selection.active()) choose(task); else manage(task); return true; });
        taskRows.put(taskKey(task), card);
        selection.dress(card, taskKey(task));
        return card;
    }

    /** Clean compact row inside a grouped 22dp card for opened/pinned/recent sessions. */
    private View compactTaskRow(AggregateSessions.Thing task, boolean several) {
        final AggregateSessions.Entry entry = task.entry;
        LinearLayout row = kit.row();
        row.setMinimumHeight(kit.dp(64));
        row.setPadding(kit.dp(14), kit.dp(12), kit.dp(14), kit.dp(12));
        row.addView(entry.team ? kit.tintedTile(R.drawable.ic_tab_together, kit.toolBadgeBg("agy"), kit.toolBadgeFg("agy"), 40, 13f) : kit.toolBadge(entry.displayTool(), 40));

        LinearLayout texts = kit.column();
        texts.setPadding(kit.dp(12), 0, kit.dp(8), 0);
        texts.addView(kit.title(entry.shownTitle(), 15, kit.INK, false));
        List<String> metaParts = new ArrayList<>();
        if (!entry.taskDetail().isEmpty()) metaParts.add(entry.taskDetail());
        if (!entry.place().isEmpty()) metaParts.add(entry.place() + (entry.apart() ? " · 未加入项目" : ""));
        metaParts.add(entry.team ? AggregateSessions.teamWho(entry) : entry.toolName());
        if (several) metaParts.add(task.computer);
        if (entry.pinned) metaParts.add("置顶");
        if (entry.followUp) metaParts.add("待跟进");
        texts.addView(kit.line(android.text.TextUtils.join(" · ", metaParts), 12.5f, kit.MUTED, false), kit.below(3));
        String preview = taskPreviews.getOrDefault(task, entry.organizeSummary);
        if (!preview.isEmpty()) texts.addView(kit.line(preview, 12, kit.MUTED, false), kit.below(3));
        View children = childPreview(task);
        if (children != null) texts.addView(children, kit.below(6));

        if (entry.team) {
            if (!entry.said.isEmpty()) texts.addView(kit.line(entry.said, 12, kit.MUTED, false), kit.below(3));
        } else if (entry.terminal || entry.reached) {
            TextView peek = kit.line(entry.said, 12, kit.MUTED, false);
            peek.setVisibility(entry.said.isEmpty() ? View.GONE : View.VISIBLE);
            texts.addView(peek, kit.below(3));
            peeks.put(task.url + '\n' + entry.id, peek);
        }
        row.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));

        boolean closing = ending.contains(task.url + '\n' + entry.id), organizer = canOrganize(task);
        // The state stays a compact tag at the right of the row: inside the text column a pill took the whole width
        // and read as a bar under every conversation.
        LinearLayout status = row;
        if (AggregateSessions.isPast(task.kind)) {
            String when = AggregateSessions.ago(AggregateSessions.recent(entry), System.currentTimeMillis());
            String pastText = entry.team
                ? (when.isEmpty() ? AggregateSessions.label(task.kind) : AggregateSessions.label(task.kind) + " · " + when)
                : (when.isEmpty() ? AggregateSessions.label(task.kind) : when + (entry.terminal ? "结束" : ""));
            status.addView(kit.text(pastText, 12, "team-failed".equals(task.kind) ? kit.BAD : kit.MUTED));
        } else if (closing) {
            status.addView(kit.statusPill("正在结束", kit.MUTED, kit.RAISED, 0));
        } else if (AggregateSessions.needs(task.kind)) {
            status.addView(kit.statusPill(AggregateSessions.label(task.kind), kit.BAD, kit.badSoft(), kit.BAD));
        } else if ("done".equals(task.kind) || "waiting".equals(task.kind)) {
            status.addView(kit.statusPill("done".equals(task.kind) ? "已完成" : "等你回复", kit.accentInk(), kit.accentSoft(), kit.ACCENT));
        } else if (AggregateSessions.working(task.kind)) {
            status.addView(kit.statusPill(AggregateSessions.label(task.kind), kit.busyInk(), kit.busySoft(), kit.busyDot()));
        } else if ("team-paused".equals(task.kind)) {
            status.addView(kit.statusPill("已暂停", kit.busyInk(), kit.busySoft(), 0));
        } else {
            status.addView(kit.statusPill(entry.hidden ? "已隐藏" : AggregateSessions.label(task.kind), kit.MUTED, kit.RAISED, 0));
        }

        kit.press(row, () -> press(task));
        row.setOnLongClickListener(v -> { if (selection.active()) choose(task); else manage(task); return true; });
        if (organizer) row.addView(organizeMenu(task));
        taskRows.put(taskKey(task), row);
        selection.dress(row, taskKey(task));
        return row;
    }

    private String taskKey(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        String session = entry.conversation();
        return task.url + '\n' + (session.isEmpty() ? "view:" + entry.id : entry.tool + ':' + session);
    }

    private boolean canOrganize(AggregateSessions.Thing task) {
        Snapshot snapshot = snapshots.get(task.url);
        return snapshot != null && snapshot.can.contains("organize") && !task.entry.conversation().isEmpty()
            && java.util.Arrays.asList("codex", "claude", "agy").contains(task.entry.tool);
    }

    /** A quiet "more" mark at the end of a row: an icon without a disc, so it does not compete with the state. */
    private View organizeMenu(AggregateSessions.Thing task) {
        android.widget.FrameLayout box = new android.widget.FrameLayout(activity);
        box.addView(kit.icon(R.drawable.ic_more, kit.MUTED, 18), new android.widget.FrameLayout.LayoutParams(kit.dp(18), kit.dp(18), Gravity.CENTER));
        box.setContentDescription("对话操作：" + task.entry.shownTitle());
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(kit.dp(32), kit.dp(48));
        size.setMarginStart(kit.dp(2));
        box.setLayoutParams(size);
        kit.press(box, () -> manage(task));
        return box;
    }

    private void openTask(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        if (task.offline || !"".equals(connectionProblem(task.url))) return;
        if (entry.confirmChild != null) {
            openTask(new AggregateSessions.Thing(task.url, task.computer, entry.confirmChild, "confirm"));
            return;
        }
        if (entry.robot) { activity.together(task.url, "robot", entry.id); return; }
        if (entry.team) { activity.together(task.url, "team", entry.id); return; }
        if (!entry.terminal) {
            Snapshot snapshot = snapshots.get(task.url);
            if (!entry.live && snapshot != null && snapshot.can.contains("peek")) activity.readSession(task.url, entry.tool, entry.id, entry.project, entry.shownTitle());
            else activity.openSession(task.url, entry.project, entry.id);
            return;
        }
        markSeen(task.url, entry.id, entry.at);
        if (entry.done || "done".equals(task.kind)) syncSeen(task.url, Collections.singletonList(entry.id), entry.at);
        activity.openTerminal(task.url, entry.id, entry.chat);
    }

    // ---- what is done with a thing besides opening it: pinned, hidden, its folder made a project, ended
    private void manage(AggregateSessions.Thing task) {
        final AggregateSessions.Entry entry = task.entry;
        Snapshot snapshot = snapshots.get(task.url);
        boolean marks = snapshot != null && snapshot.marks && !entry.conversation().isEmpty();
        final List<String> labels = new ArrayList<>(), does = new ArrayList<>();
        labels.add("多选"); does.add("select");
        if (entry.team) { labels.add("查看任务"); does.add("open"); }
        if (canOrganize(task)) {
            labels.add(entry.followUp ? "移出待跟进" : "加入待跟进");
            does.add("follow_up");
            labels.add("整理这段对话");
            does.add("organize");
        }
        boolean canQuickSay = !"confirm".equals(task.kind) && ((entry.terminal && "running".equals(entry.state)) || (entry.reached && entry.canSay));
        if (canQuickSay) { labels.add("发消息"); does.add("say"); }
        if (marks) { labels.add(entry.pinned ? "取消置顶" : "置顶"); does.add("pin"); }
        if (marks && "history".equals(task.kind)) { labels.add(entry.hidden ? "取消隐藏" : "从列表隐藏"); does.add("hide"); }
        if (entry.apart()) { labels.add("把 " + entry.place() + " 加为项目"); does.add("add"); }
        int danger = -1;
        if (canEnd(task.url, entry)) { danger = labels.size(); labels.add(entry.terminal ? "结束终端" : "结束电脑上的这段对话"); does.add("end"); }
        if (snapshot != null && snapshot.can.contains("delete") && "history".equals(task.kind) && !entry.terminal && !entry.project.isEmpty()) { danger = labels.size(); labels.add("删除对话"); does.add("delete"); }
        if (labels.isEmpty()) return;
        kit.sheet(entry.shownTitle(), AggregateSessions.where(entry), labels.toArray(new String[0]), null, danger, which -> {
            String what = does.get(which);
            if ("select".equals(what)) beginChoosing(task);
            else if ("open".equals(what)) openTask(task);
            else if ("follow_up".equals(what)) followUpRemote(task, !entry.followUp);
            else if ("organize".equals(what)) activity.organize(task.url, entry.tool, entry.conversation());
            else if ("say".equals(what)) sayTask(task);
            else if ("pin".equals(what)) markRemote(task, true, !entry.pinned);
            else if ("hide".equals(what)) markRemote(task, false, !entry.hidden);
            else if ("add".equals(what)) addFolder(task);
            else if ("delete".equals(what)) deleteTask(task);
            else stopTask(task);
        });
    }
    // ---- 多选: chosen by presses, then each told 继续 or ended (Selection keeps the choice)
    private void press(AggregateSessions.Thing task) { if (selection.active()) choose(task); else openTask(task); }
    private void beginChoosing(AggregateSessions.Thing task) {
        selection.start(taskKey(task), task);
        activity.foot(selection.bar(this::endChoosing, () -> batch(true), () -> batch(false)));
        dressRows();
    }
    private void choose(AggregateSessions.Thing task) { selection.toggle(taskKey(task), task); dressRows(); }
    private void endChoosing() { selection.stop(); activity.foot(null); dressRows(); }
    private void dressRows() { for (Map.Entry<String, View> row : taskRows.entrySet()) selection.dress(row.getValue(), row.getKey()); }
    /** Whether the back key was taken to end choosing. */
    boolean back() { if (!selection.active()) return false; endChoosing(); return true; }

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
    private void batch(boolean goOn) {
        final List<AggregateSessions.Thing> all = selection.chosen();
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
            android.widget.Toast.makeText(activity, goOn ? "选中的对话现在不能继续" : "选中的对话没有可结束的", android.widget.Toast.LENGTH_SHORT).show();
            return;
        }
        Runnable run = () -> {
            endChoosing();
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
                final String message = (goOn ? "已继续 " : "已结束 ") + done + " 个" + (skipped > 0 ? "，" + skipped + " 个" + (goOn ? "不能继续" : "没有可结束的") : "")
                    + (done < asks.size() ? "，" + (asks.size() - done) + " 个没有完成：" + first : "");
                activity.runOnUiThread(() -> { android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_LONG).show(); refresh(); });
            });
        };
        if (goOn) run.run();
        else kit.sheet("结束选中的 " + asks.size() + " 个？", "正在执行的会被中断；对话记录保留，之后可以继续。", new String[]{"结束"}, null, 0, which -> run.run());
    }

    private void deleteTask(AggregateSessions.Thing task) {
        kit.sheet("删除“" + task.entry.shownTitle() + "”？", "", new String[]{"删除"}, null, 0, which -> ask(task.url, "/api/conversation", "已删除", "没有删除，请稍后重试", op -> op.put("action", "delete").put("session", task.entry.id)));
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
    private void markRemote(AggregateSessions.Thing task, boolean pin, boolean on) {
        activity.net.execute(() -> {
            String problem = "";
            try {
                JSONObject op = new JSONObject().put("action", "mark").put("id", UUID.randomUUID().toString().replace("-", "")).put("session", task.entry.conversation());
                if (pin) op.put("pinned", on); else { op.put("hidden", on); if (on) op.put("pinned", false); }
                postWithFailover(task.url, "/api/conversation", op, 8000);
            } catch (Exception error) {
                String said = error.getMessage();
                problem = "不支持此操作".equals(said) ? "这台电脑的电脑端或中转版本较早，暂不支持置顶和隐藏，请更新后再试" : said == null ? "没有改成，请稍后重试" : said;
            }
            final String message = problem;
            activity.runOnUiThread(() -> {
                if (!message.isEmpty()) android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_SHORT).show();
                else if (pin) task.entry.pinned = on;
                else { task.entry.hidden = on; if (on) task.entry.pinned = false; }
                redraw(); refresh();
            });
        });
    }
    private void followUpRemote(AggregateSessions.Thing task, boolean on) {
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
    private void addFolder(AggregateSessions.Thing task) {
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
    private View projectTag(AggregateSessions.Entry entry) {
        TextView tag = kit.medium(entry.place() + (entry.apart() ? " · 未加入项目" : ""), 12, kit.INK);
        tag.setSingleLine(true); tag.setEllipsize(android.text.TextUtils.TruncateAt.END);
        tag.setPadding(kit.dp(8), kit.dp(2), kit.dp(8), kit.dp(2));
        tag.setBackground(kit.shape(kit.RAISED, 0, 6));
        LinearLayout.LayoutParams space = new LinearLayout.LayoutParams(-2, -2);
        space.topMargin = kit.dp(4);
        tag.setLayoutParams(space);
        tag.setContentDescription((entry.apart() ? "文件夹：" : "项目：") + entry.place());
        return tag;
    }
    private View stopButton(AggregateSessions.Thing task) {
        boolean busy = ending.contains(task.url + '\n' + task.entry.id);
        View button = kit.discButton(R.drawable.ic_stop, busy ? "正在结束“" + task.entry.shownTitle() + "”" : "结束“" + task.entry.shownTitle() + "”", kit.badSoft(), kit.BAD, () -> stopTask(task));
        button.setEnabled(!busy); button.setAlpha(busy ? .4f : 1f);
        return button;
    }

    private void markAllUnseen(List<AggregateSessions.Thing> unseen) {
        if (unseen == null || unseen.isEmpty()) return;
        Map<String, List<String>> byUrl = new HashMap<>();
        for (AggregateSessions.Thing task : unseen) {
            if (!task.entry.terminal) continue;
            markSeen(task.url, task.entry.id, task.entry.at > 0 ? task.entry.at : System.currentTimeMillis());
            List<String> ids = byUrl.get(task.url);
            if (ids == null) byUrl.put(task.url, ids = new ArrayList<>());
            ids.add(task.entry.id);
        }
        for (Map.Entry<String, List<String>> entry : byUrl.entrySet()) syncSeen(entry.getKey(), entry.getValue(), 0L);
        android.widget.Toast.makeText(activity, "已将 " + unseen.size() + " 个完成提醒标为已读", android.widget.Toast.LENGTH_SHORT).show();
        draw();
    }

    private void answerRemote(AggregateSessions.Thing task, boolean allow) {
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

    private void sayTask(AggregateSessions.Thing task) {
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

    private void stopTask(AggregateSessions.Thing task) {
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

        // Elevated computer status banner (calm surface matching paper/dark themes)
        LinearLayout hero = kit.row();
        hero.setPadding(kit.dp(14), kit.dp(14), kit.dp(10), kit.dp(14));
        hero.setBackground(kit.shape(kit.heroBg(), kit.heroBorder(), 22));
        kit.elevate(hero, 1.5f);

        FrameLayout iconWrap = new FrameLayout(activity);
        iconWrap.setBackground(kit.shape(kit.accentSoft(), 0, 14));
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
        foldDisc.setBackground(kit.shape(kit.heroChipBg(), 0, 12));
        foldBtn.addView(foldDisc, new FrameLayout.LayoutParams(kit.dp(38), kit.dp(38), Gravity.CENTER));
        View foldIcon = kit.icon(R.drawable.ic_chevron, kit.MUTED, 17);
        foldIcon.setRotation(folded ? 0 : 90);
        foldBtn.addView(foldIcon, new FrameLayout.LayoutParams(kit.dp(17), kit.dp(17), Gravity.CENTER));
        foldBtn.setContentDescription(folded ? "展开" + name : "收起" + name);
        kit.press(foldBtn, () -> { if (!collapsed.remove(url)) collapsed.add(url); drawComputer(computer); });
        hero.addView(foldBtn, new LinearLayout.LayoutParams(kit.dp(48), kit.dp(48)));

        FrameLayout moreBtn = new FrameLayout(activity);
        View moreDisc = new View(activity);
        moreDisc.setBackground(kit.shape(kit.heroChipBg(), 0, 12));
        moreBtn.addView(moreDisc, new FrameLayout.LayoutParams(kit.dp(38), kit.dp(38), Gravity.CENTER));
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
                    String k = e.kind(looked);
                    if (AggregateSessions.needs(k)) aNeed++;
                    else if (AggregateSessions.working(k)) aWork++;
                    aLast = Math.max(aLast, AggregateSessions.recent(e));
                }
                for (AggregateSessions.Entry e : b.active) {
                    String k = e.kind(looked);
                    if (AggregateSessions.needs(k)) bNeed++;
                    else if (AggregateSessions.working(k)) bWork++;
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

            LinearLayout card = kit.cardBox(22);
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
            LinearLayout card = kit.cardBox(20);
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
            if (AggregateSessions.needs(kind)) { need++; confirms.add(entry); }
            else if (AggregateSessions.working(kind)) { work++; running.add(entry); }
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
            String firstLabel = need > 0 ? need + " 个等你确认" : work > 0 ? work + " 个运行中" : opened + " 个已打开";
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
        inside.setBackground(kit.shape(kit.subSurface(), 0, 16));
        if (!confirms.isEmpty()) inside.addView(drawerHeading("等你确认"));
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
            kit.elevate(row, 1f);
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
        kit.press(row, () -> {
            if (entry.robot) { activity.together(url, "robot", entry.id); return; }
            if (entry.team) { activity.together(url, "team", entry.id); return; }
            if (!entry.terminal) {
                Snapshot snapshot = snapshots.get(url);
                if (!entry.live && snapshot != null && snapshot.can.contains("peek")) activity.readSession(url, entry.tool, entry.id, entry.project, entry.shownTitle());
                else activity.openSession(url, entry.project, entry.id);
                return;
            }
            markSeen(url, entry.id, entry.at);
            if (entry.done || "done".equals(kind)) syncSeen(url, Collections.singletonList(entry.id), entry.at);
            activity.openTerminal(url, entry.id, entry.chat);
        });
        return row;
    }
}
