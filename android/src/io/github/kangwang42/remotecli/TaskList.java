package io.github.kangwang42.remotecli;

import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 任务, the app's first screen: how many things wait, run and are done, then each of them as a row, by how it stands.
 * What is finished, scheduled or put away is folded at the foot. The same page as the console's (web-app Home.tsx).
 */
final class TaskList {
    private static final String[] STATES = {"waiting", "running", "paused", "failed", "done"};
    private static final int STEP = 30;
    private final MainActivity activity;
    private final Kit kit;
    private final Workbench bench;
    private final Selection selection;
    final Tidy tidy;

    private LinearLayout strip, body, searchBar;
    private TextView[] figures, captions;
    private TextView standing;
    private EditText searchBox;
    private ScrollView scroller;
    private final Map<String, View> rows = new LinkedHashMap<>();
    private final Map<String, TextView> notes = new HashMap<>();       // a row's second line, kept up to date without drawing anew
    private List<AggregateSessions.Thing> things = new ArrayList<>();
    private AggregateSessions.Board board;
    private String drawn;

    private String query = "", focus = "", anchor = "", lastToggledFold = "";
    private boolean searching, followOnly, lastToggledOpen;
    private int scrollY, offset, found = STEP;
    private final Set<String> unfolded = new HashSet<>(), collapsed = new HashSet<>(), opened = new HashSet<>(), whole = new HashSet<>();

    TaskList(MainActivity activity, Kit kit, Workbench bench) {
        this.activity = activity; this.kit = kit; this.bench = bench;
        selection = new Selection(kit);
        tidy = new Tidy(activity, bench, this::draw);
    }

    // ---- where the owner was
    void rememberPosition(ScrollView scroll) {
        scrollY = scroll.getScrollY();
        anchor = "";
        int[] viewport = new int[2], position = new int[2];
        scroll.getLocationInWindow(viewport);
        for (Map.Entry<String, View> item : rows.entrySet()) {
            View row = item.getValue();
            if (!row.isShown()) continue;
            row.getLocationInWindow(position);
            int top = position[1] - viewport[1];
            if (top + row.getHeight() <= 0 || top >= scroll.getHeight()) continue;
            anchor = item.getKey(); offset = top;
            break;
        }
    }
    void restorePosition(ScrollView scroll) {
        scroller = scroll;
        scroll.post(() -> {
            if (!scroll.isShown()) return;
            View row = scrollY > 0 ? rows.get(anchor) : null;       // (at the top it stays at the top, whatever came in above)
            int y = scrollY;
            if (row != null && row.isShown()) {
                int[] viewport = new int[2], position = new int[2];
                scroll.getLocationInWindow(viewport);
                row.getLocationInWindow(position);
                y = scroll.getScrollY() + position[1] - viewport[1] - offset;
            }
            scroll.scrollTo(0, Math.max(0, y));
        });
    }
    Bundle saveState() {
        Bundle state = new Bundle();
        state.putString("query", query); state.putString("focus", focus); state.putString("row", anchor);
        state.putInt("offset", offset); state.putInt("scroll", scrollY); state.putInt("found", found);
        state.putBoolean("search", searching); state.putBoolean("follow", followOnly);
        state.putStringArrayList("unfolded", new ArrayList<>(unfolded));
        state.putStringArrayList("collapsed", new ArrayList<>(collapsed));
        return state;
    }
    void restoreState(Bundle state) {
        if (state == null) return;
        query = state.getString("query", ""); focus = state.getString("focus", ""); anchor = state.getString("row", "");
        offset = state.getInt("offset"); scrollY = state.getInt("scroll"); found = Math.max(STEP, state.getInt("found"));
        searching = state.getBoolean("search"); followOnly = state.getBoolean("follow");
        if (state.getStringArrayList("unfolded") != null) unfolded.addAll(state.getStringArrayList("unfolded"));
        if (state.getStringArrayList("collapsed") != null) collapsed.addAll(state.getStringArrayList("collapsed"));
    }
    /** Whether the back key was taken: it ends choosing first, then the search. */
    boolean back() {
        if (selection.active()) { endChoosing(); return true; }
        if (searchBox != null && (searching || followOnly || !query.isEmpty())) { closeSearch(); return true; }
        return false;
    }
    /** The screen is another one now. */
    void leave() { body = null; rows.clear(); notes.clear(); selection.stop(); }

    private void newConversation() {
        activity.pick("新建对话", bench.reachable(), activity::startNew);
    }

    private View computers() {
        JSONArray list = activity.computers();
        JSONObject only = list.length() == 1 ? list.optJSONObject(0) : null;
        String name = only == null ? list.length() + " 台电脑" : only.optString("name");
        if (only != null && name.isEmpty()) name = MainActivity.host(only.optString("url"));
        LinearLayout pill = kit.row();
        pill.setMinimumHeight(kit.dp(28));
        pill.setPadding(kit.dp(9), kit.dp(2), kit.dp(9), kit.dp(2));
        pill.setBackground(kit.shape(kit.PANEL, kit.cardBorder(), kit.isPixel() ? 3 : 14));
        TextView computer = kit.line(name, 12f, kit.INK, true);
        computer.setMaxWidth(kit.dp(88));
        pill.addView(computer, new LinearLayout.LayoutParams(-2, -2));
        standing = kit.standing("");
        standing.setTextSize(11.5f);
        standing.setPadding(kit.dp(6), 0, 0, 0);
        pill.addView(standing);
        LinearLayout target = kit.row();
        target.setMinimumHeight(kit.dp(48));
        target.addView(pill);
        kit.press(target, () -> {
            JSONArray saved = activity.computers();
            if (saved.length() == 1) activity.manage(saved.optJSONObject(0).optString("url")); else activity.appPage("projects");
        });
        return target;
    }

    // ---- the page
    void build(LinearLayout page, boolean problem) {
        drawn = null; rows.clear(); notes.clear(); scroller = null;
        selection.stop();       // (a screen built anew has no bar at its foot)
        page.setFocusable(true); page.setFocusableInTouchMode(true);
        LinearLayout top = kit.row();
        LinearLayout lead = kit.row();
        TextView title = kit.bold("任务", 22, kit.INK);
        kit.decorateHeading(title);
        title.setIncludeFontPadding(false);
        title.setSingleLine(true);
        lead.addView(title);
        View devicePill = computers();
        LinearLayout.LayoutParams pillLp = new LinearLayout.LayoutParams(0, -2, 1);
        pillLp.leftMargin = kit.dp(8);
        lead.addView(devicePill, pillLp);
        top.addView(lead, new LinearLayout.LayoutParams(0, -2, 1));
        top.addView(kit.framedIconButton(R.drawable.ic_search, "搜索对话、终端和项目", kit.INK, () -> { if (searchBar.getVisibility() == View.VISIBLE) closeSearch(); else openSearch(); }));
        top.addView(kit.framedIconButton(R.drawable.ic_more, "更多", kit.INK, this::menu));
        top.addView(kit.circleAction(R.drawable.ic_plus, "新建对话", true, this::newConversation));
        page.addView(top);

        strip = kit.row();
        strip.setPadding(kit.dp(3), kit.dp(3), kit.dp(3), kit.dp(3));
        figures = new TextView[STATES.length]; captions = new TextView[STATES.length];
        LinearLayout face = face();
        for (int i = 0; i < STATES.length; i++) {
            final String state = STATES[i];
            if (i > 0) {
                View sep = new View(activity);
                sep.setBackgroundColor(kit.dividerColor());
                LinearLayout.LayoutParams sepLp = new LinearLayout.LayoutParams(kit.dp(1), kit.dp(26));
                sepLp.gravity = Gravity.CENTER_VERTICAL;
                strip.addView(sep, sepLp);
            }
            LinearLayout cell = kit.column();
            cell.setGravity(Gravity.CENTER); cell.setMinimumHeight(kit.dp(56));
            cell.setPadding(kit.dp(2), kit.dp(4), kit.dp(2), kit.dp(4));
            figures[i] = kit.figure("–", 19, kit.INK); figures[i].setGravity(Gravity.CENTER);
            captions[i] = kit.text(WorkState.label(state), 11.5f, kit.MUTED);
            captions[i].setGravity(Gravity.CENTER); captions[i].setSingleLine(true);
            captions[i].setIncludeFontPadding(false);
            cell.addView(figures[i]);
            LinearLayout.LayoutParams capLp = new LinearLayout.LayoutParams(-2, -2);
            capLp.topMargin = kit.dp(2);
            cell.addView(captions[i], capLp);
            kit.press(cell, () -> { focus = state.equals(focus) ? "" : state; closeKeyboard(); draw(); });
            strip.addView(cell, new LinearLayout.LayoutParams(0, -2, 1));
        }
        face.addView(strip);
        page.addView(face, kit.below(8));

        searchBar = kit.row();
        searchBox = kit.field("搜索标题、项目或最近消息", android.text.InputType.TYPE_CLASS_TEXT);
        searchBox.setMinHeight(kit.dp(48)); searchBox.setTextSize(15); searchBox.setText(query);
        searchBar.addView(searchBox, new LinearLayout.LayoutParams(0, -2, 1));
        TextView close = link("取消", this::closeSearch);
        searchBar.addView(close);
        searchBox.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        searchBox.setOnEditorActionListener((v, action, event) -> { if (action != EditorInfo.IME_ACTION_SEARCH) return false; closeKeyboard(); return true; });
        searchBox.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) { }
            @Override public void afterTextChanged(android.text.Editable text) { query = text.toString(); found = STEP; draw(); }
        });
        searchBar.setVisibility(searching || !query.isEmpty() ? View.VISIBLE : View.GONE);
        page.addView(searchBar, kit.below(10));

        body = kit.column();
        page.addView(body);
        if (problem) page.addView(kit.button("重新扫码连接电脑", 0, activity::scan), kit.below(16));
    }

    /** The computers told something new. */
    void update(List<AggregateSessions.Thing> things) {
        this.things = things;
        draw();
    }

    private void draw() {
        if (body == null) return;
        int all = activity.computers().length(), known = bench.known(), online = bench.online();
        if (known > 0) kit.stands(standing, all == 1 ? (online == 1 ? "在线" : "离线") : online + "/" + all + " 在线", kit.MUTED, online > 0 ? kit.goodDot() : kit.BAD);
        List<AggregateSessions.Thing> left = new ArrayList<>();
        for (AggregateSessions.Thing task : things) if (!tidy.hides(task)) left.add(task);
        board = new AggregateSessions.BoardIndex(left).filter(query, followOnly);
        int[] counts = {board.counts.waiting, board.counts.running, board.counts.paused, board.counts.failed, board.counts.done};
        ((View) strip.getParent()).setVisibility(board.searched ? View.GONE : View.VISIBLE);
        for (int i = 0; i < counts.length; i++) {
            boolean on = STATES[i].equals(focus);
            boolean urgent = !on && "waiting".equals(STATES[i]) && counts[i] > 0;
            if (known == 0) figures[i].setText("–"); else Motion.countTo(figures[i], counts[i]);
            figures[i].setTextColor(counts[i] == 0 ? Kit.tint(kit.MUTED, 125) : ink(STATES[i]));
            captions[i].setTextColor(on ? (counts[i] > 0 ? ink(STATES[i]) : kit.accentInk()) : urgent ? kit.BAD : kit.MUTED);
            View cell = (View) figures[i].getParent();
            cell.setSelected(on);
            float rad = kit.isPixel() ? 2 : 6;
            cell.setForeground(on ? kit.shape(Kit.tint(softBg(STATES[i]), 210), 0, rad)
                : urgent ? kit.shape(Kit.tint(kit.badSoft(), 150), 0, rad) : null);
            cell.setContentDescription(WorkState.label(STATES[i]) + " " + counts[i] + (on ? "，只看这些" : ""));
        }
        if (SwipeRow.busy()) return;        // (a row that is being drawn aside is left under the finger)
        String mark = signature(known, online, all);
        if (mark.equals(drawn)) {
            for (List<AggregateSessions.Thing> list : Arrays.asList(board.running, board.waiting)) for (AggregateSessions.Thing task : list) {
                TextView note = notes.get(Tidy.key(task));
                String text = snippet(task);
                if (note != null) {
                    if (!text.contentEquals(note.getText())) note.setText(text);
                    note.setVisibility(text.isEmpty() ? View.GONE : View.VISIBLE);
                }
            }
            return;
        }
        boolean first = drawn == null;
        drawn = mark;
        if (scroller != null && !rows.isEmpty()) rememberPosition(scroller);
        rows.clear(); notes.clear(); body.removeAllViews();
        if (board.searched) drawFound();
        else if (!focus.isEmpty()) drawFocus();
        else drawAll(known, online, all);
        lastToggledFold = "";
        if (scroller != null && (scrollY > 0 || first)) restorePosition(scroller);
    }
    private String signature(int known, int online, int all) {
        StringBuilder mark = new StringBuilder(4096);
        mark.append(known).append('/').append(online).append('/').append(all).append(focus).append(followOnly).append(query).append(found)
            .append(unfolded).append(collapsed).append(opened).append(whole).append(selection.active());
        long now = System.currentTimeMillis();
        for (List<AggregateSessions.Thing> list : Arrays.asList(board.waiting, board.running, board.fresh, board.failed, board.paused, board.offline, board.done, board.scheduled, board.quiet, board.archived, board.found)) {
            mark.append('|').append(list.size());
            boolean live = list == board.running || list == board.waiting;
            for (int i = 0; i < Math.min(list.size(), list == board.found ? found : STEP * 2); i++) {
                AggregateSessions.Thing task = list.get(i);
                AggregateSessions.Entry entry = task.entry;
                mark.append('\n').append(Tidy.key(task)).append(task.work()).append(task.kind).append(task.offline).append(entry.shownTitle()).append(live ? "" : note(task))
                    .append(AggregateSessions.ago(AggregateSessions.recent(entry), now)).append(entry.pinned).append(entry.askId).append(entry.askText).append(entry.canAnswer);
                for (AggregateSessions.Entry child : entry.children()) mark.append(child.taskId).append(child.childStatus()).append(child.result).append(child.askId);
                if (task.entry.team && "waiting".equals(task.work())) mark.append(entry.teamNote).append(question(task));
            }
        }
        return mark.toString();
    }

    private void drawAll(int known, int online, int all) {
        List<AggregateSessions.Thing> doneTeams = new ArrayList<>(), doneChats = new ArrayList<>();
        for (AggregateSessions.Thing t : board.done) {
            if (t.entry.team) doneTeams.add(t); else doneChats.add(t);
        }
        List<AggregateSessions.Thing> history = new ArrayList<>(board.quiet.size() + board.archived.size());
        Set<String> seenHistory = new HashSet<>();
        for (AggregateSessions.Thing t : board.quiet) if (seenHistory.add(Tidy.key(t))) history.add(t);
        for (AggregateSessions.Thing t : board.archived) if (seenHistory.add(Tidy.key(t))) history.add(t);
        Collections.sort(history, (a, b) -> Long.compare(AggregateSessions.recent(b.entry), AggregateSessions.recent(a.entry)));

        LinearLayout folds = face();
        fold(folds, "waiting", "等我拍板", board.waiting, true);
        fold(folds, "running", "运行中", board.running, true);
        fold(folds, "fresh", "刚完成", board.fresh, true);
        fold(folds, "failed", "失败", board.failed, true);
        fold(folds, "paused", "暂停", board.paused, true);
        fold(folds, "offline", "电脑离线", board.offline, true);
        fold(folds, "teams", "协作", doneTeams);
        fold(folds, "done", board.fresh.isEmpty() ? "已完成" : "其他已完成", doneChats);
        fold(folds, "scheduled", "已安排", board.scheduled);
        fold(folds, "quiet", "历史对话", history);
        if (folds.getChildCount() > 0) {
            body.addView(folds, kit.below(10));
        } else if (known < all && online == 0) {
            body.addView(empty("正在连接电脑…"), kit.below(20));
        } else if (online == 0) {
            body.addView(empty(all == 1 ? "电脑不在线" : "电脑都不在线"), kit.below(20));
            body.addView(kit.button("查看电脑", 1, () -> activity.appPage("projects")), kit.below(12));
        } else if (things.isEmpty()) {
            body.addView(empty("还没有对话"), kit.below(20));
            body.addView(kit.button("新建对话", 0, this::newConversation));
        } else {
            body.addView(empty("现在没有要处理的任务"), kit.below(20));
        }
    }
    private void drawFocus() {
        if ("done".equals(focus)) section("刚完成", board.fresh);
        List<AggregateSessions.Thing> list = "waiting".equals(focus) ? board.waiting : "running".equals(focus) ? board.running : "paused".equals(focus) ? board.paused : "failed".equals(focus) ? board.failed : board.done;
        if (list.isEmpty() && body.getChildCount() == 0) { body.addView(empty("没有" + WorkState.label(focus) + "的任务"), kit.below(20)); return; }
        section(body.getChildCount() > 0 ? "其他已完成" : WorkState.label(focus), list);
    }
    private void drawFound() {
        LinearLayout head = kit.row();
        head.addView(kit.semibold(board.found.isEmpty() ? "没有找到" : (query.trim().isEmpty() ? "待跟进 " : "找到 ") + board.found.size() + " 项", 13, kit.MUTED), new LinearLayout.LayoutParams(0, -2, 1));
        head.setMinimumHeight(kit.dp(40)); head.setPadding(kit.dp(4), 0, 0, 0);
        if (followOnly) head.addView(link("看全部", () -> { followOnly = false; draw(); }));
        body.addView(head, kit.below(6));
        if (board.found.isEmpty()) return;
        LinearLayout face = face();
        fill(face, board.found, found);
        body.addView(face);
    }

    private LinearLayout face() {
        LinearLayout face = kit.cardBox(10);
        if (!kit.isPixel()) face.setPadding(kit.dp(1), kit.dp(1), kit.dp(1), kit.dp(1));     // (its edge stays in sight beside the rows)
        return face;
    }
    private TextView empty(String words) {
        TextView said = kit.text(words, 14, kit.MUTED);
        said.setGravity(Gravity.CENTER); said.setMinHeight(kit.dp(64));
        return said;
    }
    private TextView link(String words, Runnable action) {
        TextView link = kit.medium(words, 13.5f, kit.accentInk());
        link.setGravity(Gravity.CENTER); link.setMinHeight(kit.dp(48)); link.setPadding(kit.dp(12), 0, kit.dp(12), 0);
        kit.press(link, action);
        return link;
    }
    /** Compact tinted pill action inside a 48dp touch target, used for section-level actions. */
    private View pillAction(String words, Runnable action) {
        FrameLayout box = new FrameLayout(activity);
        TextView pill = kit.semibold(words, 12f, kit.accentInk());
        pill.setGravity(Gravity.CENTER); pill.setSingleLine(true); pill.setIncludeFontPadding(false);
        pill.setPadding(kit.dp(10), 0, kit.dp(10), 0);
        pill.setBackground(kit.shape(kit.accentSoft(), 0, kit.isPixel() ? 3 : 6));
        box.addView(pill, new FrameLayout.LayoutParams(-2, kit.dp(28), Gravity.CENTER));
        box.setPadding(kit.dp(6), 0, kit.dp(6), 0);
        box.setContentDescription(words);
        kit.press(box, action);
        box.setLayoutParams(new LinearLayout.LayoutParams(-2, kit.dp(48)));
        return box;
    }
    /** What is done with a whole list: close finished work, mark fresh read, or select all. */
    private View whole(String key, List<AggregateSessions.Thing> list) {
        if (selection.active()) return pillAction("全选", () -> { for (AggregateSessions.Thing task : list) if (!selection.has(Tidy.key(task))) selection.toggle(Tidy.key(task), task); dress(); });
        if ("fresh".equals(key)) return pillAction("全部已读", () -> read(list));
        return "done".equals(key) || "teams".equals(key) ? pillAction("全部关闭", () -> tidy.archive(list)) : null;
    }
    private void section(String title, List<AggregateSessions.Thing> list) {
        if (list.isEmpty()) return;
        LinearLayout head = kit.row();
        head.setPadding(kit.dp(4), 0, 0, 0);
        TextView name = kit.semibold(title, 13, kit.MUTED);
        head.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
        View act = whole(list == board.done ? "done" : list == board.fresh ? "fresh" : "", list);
        if (act != null) head.addView(act);
        body.addView(head, kit.below(act != null ? 6 : body.getChildCount() == 0 ? 14 : 18));
        LinearLayout face = face();
        fill(face, list, STEP * 2);
        body.addView(face, kit.below(act != null ? 2 : 6));
    }
    private void fold(LinearLayout into, String key, String title, List<AggregateSessions.Thing> list) {
        fold(into, key, title, list, false);
    }
    private void fold(LinearLayout into, String key, String title, List<AggregateSessions.Thing> list, boolean defaultOpen) {
        if (list.isEmpty()) return;
        boolean open = defaultOpen ? !collapsed.contains(key) : unfolded.contains(key);
        boolean urgent = "waiting".equals(key) || "failed".equals(key);
        if (into.getChildCount() > 0) into.addView(kit.insetDivider(0));
        LinearLayout head = kit.row();
        head.setMinimumHeight(kit.dp(48)); head.setPadding(kit.dp(12), 0, kit.dp(6), 0);
        if (urgent) head.setBackgroundColor(Kit.tint(kit.badSoft(), open ? 155 : 105));
        else if (open) head.setBackgroundColor(kit.subSurface());
        View chevron = kit.icon(R.drawable.ic_chevron, urgent ? kit.BAD : kit.MUTED, 14);
        boolean justToggled = key.equals(lastToggledFold);
        if (justToggled) Motion.rotateTo(chevron, lastToggledOpen ? 0 : 90, lastToggledOpen ? 90 : 0);
        else chevron.setRotation(open ? 90 : 0);
        ((LinearLayout.LayoutParams) chevron.getLayoutParams()).rightMargin = kit.dp(8);
        head.addView(chevron);
        head.addView(urgent ? kit.semibold(title, 14.5f, kit.BAD) : kit.medium(title, 14.5f, kit.INK));
        int countColor = urgent ? kit.BAD : "running".equals(key) ? ink("running") : "fresh".equals(key) ? ink("done") : kit.MUTED;
        TextView count = kit.figure(String.valueOf(list.size()), 13, countColor);
        count.setPadding(kit.dp(8), 0, 0, 0);
        head.addView(count, new LinearLayout.LayoutParams(0, -2, 1));
        View act = whole(key, list);
        if (act != null) head.addView(act);
        head.setContentDescription((open ? "收起" : "展开") + title + "，" + list.size() + " 项");
        kit.press(head, () -> {
            boolean nextOpen;
            if (defaultOpen) { nextOpen = collapsed.remove(key); if (!nextOpen) collapsed.add(key); }
            else { nextOpen = unfolded.add(key); if (!nextOpen) unfolded.remove(key); }
            lastToggledFold = key;
            lastToggledOpen = nextOpen;
            draw();
        });
        into.addView(head);
        if (!open) return;
        LinearLayout content = kit.column();
        content.addView(kit.insetDivider(0));
        fill(content, list, STEP * 2);
        into.addView(content);
        if (justToggled) Motion.revealDisclosure(content, kit.dp(6));
    }
    private void fill(LinearLayout into, List<AggregateSessions.Thing> list, int most) {
        int shown = Math.min(most, list.size());
        for (int i = 0; i < shown; i++) {
            if (i > 0) into.addView(kit.insetDivider(32));
            into.addView(task(list.get(i)));
        }
        if (shown == list.size()) return;
        into.addView(kit.insetDivider(0));
        if (list == board.found) into.addView(link("再显示 " + Math.min(STEP, list.size() - shown) + " 项", () -> { found += STEP; draw(); }));
        else into.addView(empty("另有 " + (list.size() - shown) + " 项，可以搜索到"));
    }

    // ---- one piece of work
    private int ink(String state) {
        if (state == null) return kit.MUTED;
        switch (state) {
            case "waiting": case "failed": return kit.BAD;
            case "running": return kit.busyInk();
            case "done": case "completed": return kit.goodInk();
            default: return kit.MUTED;
        }
    }
    private int dot(String state) {
        if (state == null) return Kit.tint(kit.MUTED, 110);
        switch (state) {
            case "waiting": case "failed": return kit.BAD;
            case "running": return kit.busyDot();
            case "done": case "completed": return kit.goodDot();
            default: return kit.MUTED;
        }
    }
    private int softBg(String state) {
        if (state == null) return kit.accentSoft();
        switch (state) {
            case "waiting": case "failed": return kit.badSoft();
            case "running": return kit.busySoft();
            case "done": case "completed": return kit.goodSoft();
            case "paused": return kit.RAISED;
            default: return kit.accentSoft();
        }
    }
    private static String clock(long seconds) { return new SimpleDateFormat("HH:mm", Locale.getDefault()).format(new Date(seconds * 1000L)); }
    private static String line(String text) {
        for (String raw : text.trim().split("\n")) {
            String trimmed = raw.trim();
            if (trimmed.isEmpty() || trimmed.matches("^【[^】]{1,8}】$")) continue;
            return trimmed;
        }
        return text.trim().split("\n", 2)[0].trim();
    }
    /** Clean one-line metadata without message prose (project, status note, multi-computer name). */
    private String meta(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        String work = task.work();
        List<String> parts = new ArrayList<>();
        long retry = entry.retryAt > 0 ? entry.retryAt : "waiting".equals(entry.limitState) ? entry.limitReset : 0;
        if (task.offline) parts.add("电脑离线");
        else if (bench.ending(task)) parts.add("正在结束");
        else if ("paused".equals(work)) parts.add(retry > 0 ? clock(retry) + " 自动继续" : entry.robot ? "已停用" : "已暂停");
        else if ("scheduled".equals(work) && entry.used > 0) parts.add("下次 " + new SimpleDateFormat("M月d日 HH:mm", Locale.getDefault()).format(new Date(AggregateSessions.millis(entry.used))));
        if (entry.pinned) parts.add("置顶");
        parts.add(entry.place().isEmpty() ? "项目待定" : entry.place());
        if (activity.computers().length() > 1) parts.add(task.computer);
        return TextUtils.join(" · ", parts);
    }
    /** Cleaned single-line summary snippet for the optional third line of a row. */
    private String snippet(AggregateSessions.Thing task) {
        String work = task.work();
        if ("waiting".equals(work) || result(task)) return "";
        return line(WorkState.said(task.entry.said));
    }
    /** Combined summary string used for redraw signatures. */
    private String note(AggregateSessions.Thing task) {
        String m = meta(task), s = snippet(task);
        return s.isEmpty() ? m : m + " · " + s;
    }
    private View task(AggregateSessions.Thing task) {
        final AggregateSessions.Entry entry = task.entry;
        final String key = Tidy.key(task);
        String work = task.work();
        LinearLayout line = kit.row();
        line.setMinimumHeight(kit.dp(60)); line.setPadding(kit.dp(12), kit.dp(10), 0, kit.dp(10));
        line.setBackgroundColor(kit.PANEL);
        LinearLayout texts = kit.column();
        LinearLayout first = kit.row();         // (full title width; timestamp sits cleanly on the metadata line)
        View dot = kit.statusDot(task.offline ? kit.MUTED : dot(work), "running".equals(work) && !task.offline);
        ((LinearLayout.LayoutParams) dot.getLayoutParams()).rightMargin = kit.dp(8);
        first.addView(dot);
        TextView title = kit.line(entry.shownTitle(), 15, "done".equals(work) && !task.fresh || work == null ? Kit.mix(kit.INK, kit.PANEL, .78f) : kit.INK, false);
        title.setTypeface(kit.medium("", 15, 0).getTypeface());
        first.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        texts.addView(first);

        LinearLayout second = kit.row();
        second.setPadding(kit.dp(22), 0, kit.dp(2), 0);
        String toolKey = entry.team ? (entry.teamTools.isEmpty() ? "" : entry.teamTools.get(0)) : entry.tool;
        String toolName = entry.team ? (entry.teamTools.isEmpty() ? "协作" : AggregateSessions.toolName(entry.teamTools.get(0))) : entry.toolName();
        if (!toolName.isEmpty()) {
            TextView chip = kit.toolChip(toolName, toolKey);
            LinearLayout.LayoutParams chipLp = new LinearLayout.LayoutParams(-2, -2);
            chipLp.rightMargin = kit.dp(6);
            second.addView(chip, chipLp);
        }
        TextView metaText = kit.line(meta(task), 12f, kit.MUTED, false);
        second.addView(metaText, new LinearLayout.LayoutParams(0, -2, 1));
        String when = "scheduled".equals(work) ? "" : AggregateSessions.ago(AggregateSessions.recent(entry), System.currentTimeMillis());
        if (!when.isEmpty()) {
            TextView time = kit.text(when, 11.5f, kit.MUTED);
            time.setFontFeatureSettings("tnum");
            time.setSingleLine(true); time.setPadding(kit.dp(8), 0, 0, 0);
            second.addView(time);
        }
        texts.addView(second, kit.below(3));

        List<AggregateSessions.Entry> children = entry.children();
        if (!children.isEmpty()) {
            View pill = subPill(task, children);
            LinearLayout.LayoutParams togLp = new LinearLayout.LayoutParams(-2, -2);
            togLp.leftMargin = kit.dp(8);
            second.addView(pill, togLp);
            pill.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
                android.graphics.Rect area = new android.graphics.Rect();
                pill.getHitRect(area);
                area.left -= kit.dp(10); area.right += kit.dp(8); area.top -= kit.dp(10); area.bottom += kit.dp(10);
                second.setTouchDelegate(new android.view.TouchDelegate(area, pill));
            });
        }

        String peek = snippet(task);
        if (!peek.isEmpty() || "running".equals(work)) {
            TextView snippetView = kit.line(peek, 12.5f, "running".equals(work) ? kit.busyInk() : kit.MUTED, false);
            snippetView.setPadding(kit.dp(22), 0, kit.dp(4), 0);
            if (peek.isEmpty()) snippetView.setVisibility(View.GONE);
            notes.put(key, snippetView);
            texts.addView(snippetView, kit.below(3));
        }

        line.addView(texts, new LinearLayout.LayoutParams(0, -2, 1));
        View more = kit.iconButton(R.drawable.ic_more, "更多操作：" + entry.shownTitle(), () -> manage(task));
        ((LinearLayout.LayoutParams) more.getLayoutParams()).width = kit.dp(36);
        if (selection.active()) line.setPadding(kit.dp(12), kit.dp(10), kit.dp(12), kit.dp(10)); else line.addView(more);
        kit.press(line, () -> { if (selection.active()) choose(task); else bench.openTask(task); });
        line.setOnLongClickListener(v -> { if (selection.active()) choose(task); else manage(task); return true; });
        rows.put(key, line);
        selection.dress(line, key);

        LinearLayout box = kit.column();
        boolean fixed = entry.robot || task.offline || selection.active();
        box.addView(fixed ? line : new SwipeRow(activity, behind(task), line));
        if (selection.active()) return box;
        if ("waiting".equals(work) && !task.offline && !task.archived()) ask(box, task);
        else if (result(task)) came(box, task);
        LinearLayout subs = kit.column();
        if (!task.archived()) for (AggregateSessions.Entry child : children)
            if (work != null && !"done".equals(work) && "failed".equals(child.childStatus())) subs.addView(child(task, child, null));
        if (subs.getChildCount() > 0) {
            subs.setPadding(kit.dp(34), kit.dp(2), kit.dp(12), kit.dp(10));
            box.addView(subs);
        }
        return box;
    }

    /** GitHub-Checks-style status-dot progress pill; tapping opens the subtasks bottom drawer without expanding the list. */
    private View subPill(AggregateSessions.Thing task, List<AggregateSessions.Entry> children) {
        int done = 0, running = 0, failed = 0, waiting = 0;
        for (AggregateSessions.Entry c : children) {
            String st = c.childStatus();
            if ("done".equals(st)) done++;
            else if ("running".equals(st)) running++;
            else if ("failed".equals(st)) failed++;
            else if ("waiting".equals(st)) waiting++;
        }
        boolean hasBad = failed > 0 || waiting > 0;
        boolean hasBusy = !hasBad && running > 0;
        int bg = hasBad ? kit.badSoft() : hasBusy ? kit.busySoft() : kit.RAISED;
        int fg = hasBad ? kit.BAD : hasBusy ? kit.busyInk() : kit.MUTED;
        LinearLayout pill = kit.row();
        pill.setGravity(Gravity.CENTER_VERTICAL);
        pill.setMinimumHeight(kit.dp(26));
        pill.setPadding(kit.dp(7), kit.dp(3), kit.dp(7), kit.dp(3));
        pill.setBackground(kit.shape(bg, 0, kit.isPixel() ? 2 : 6));
        int dots = Math.min(children.size(), 5);
        for (int i = 0; i < dots; i++) {
            View d = kit.dot(dot(children.get(i).childStatus()), 5);
            LinearLayout.LayoutParams dlp = (LinearLayout.LayoutParams) d.getLayoutParams();
            dlp.rightMargin = kit.dp(i == dots - 1 ? 5 : 3);
            pill.addView(d);
        }
        TextView text = kit.medium(done + "/" + children.size() + " ›", 11.5f, fg);
        text.setFontFeatureSettings("tnum");
        text.setSingleLine(true); text.setIncludeFontPadding(false);
        pill.addView(text);
        pill.setContentDescription("查看子任务，" + done + " / " + children.size() + " 完成");
        kit.press(pill, () -> showSubtasksSheet(task));
        return pill;
    }

    /** Bottom drawer showing every sub-agent's tool, status, summary and quick jump/retry actions. */
    private void showSubtasksSheet(AggregateSessions.Thing task) {
        List<AggregateSessions.Entry> children = task.entry.children();
        if (children.isEmpty()) return;
        int done = 0, running = 0, failed = 0, waiting = 0;
        for (AggregateSessions.Entry c : children) {
            String st = c.childStatus();
            if ("done".equals(st)) done++;
            else if ("running".equals(st)) running++;
            else if ("failed".equals(st)) failed++;
            else if ("waiting".equals(st)) waiting++;
        }
        List<String> summary = new ArrayList<>();
        summary.add("子任务 " + done + "/" + children.size() + " 完成");
        if (waiting > 0) summary.add(waiting + " 等回答");
        if (running > 0) summary.add(running + " 运行中");
        if (failed > 0) summary.add(failed + " 失败");
        kit.customSheet(task.entry.shownTitle(), TextUtils.join(" · ", summary), (content, dialog) -> {
            for (AggregateSessions.Entry c : children) content.addView(child(task, c, dialog));
            if (task.entry.team) {
                content.addView(kit.button("打开协作详情", 0, () -> { dialog.dismiss(); bench.openTask(task); }), kit.below(10));
            }
        });
    }
    private LinearLayout behind(AggregateSessions.Thing task) {
        LinearLayout behind = kit.row();
        boolean closedItem = task.archived();
        behind.addView(edge(closedItem ? "打开" : "关闭", kit.RAISED, kit.INK, () -> { if (!closedItem) tidy.archive(Collections.singletonList(task)); else bench.openTask(task); }));
        behind.addView(edge("删除", kit.BAD, 0xffffffff, () -> tidy.remove(Collections.singletonList(task))));
        return behind;
    }
    private View edge(String words, int fill, int ink, Runnable action) {
        TextView edge = kit.semibold(words, 14, ink);
        edge.setGravity(Gravity.CENTER); edge.setBackground(new ColorDrawable(fill));
        kit.press(edge, () -> { SwipeRow.closeAny(); action.run(); });
        edge.setLayoutParams(new LinearLayout.LayoutParams(kit.dp(68), -1));
        return edge;
    }

    /** What is asked, in full, and its answers. */
    private void ask(LinearLayout box, AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        LinearLayout card = kit.column();
        card.setPadding(kit.dp(32), 0, kit.dp(12), kit.dp(10));
        AggregateSessions.Entry asked = null;
        List<AggregateSessions.Entry> all = new ArrayList<>(entry.members);
        all.add(0, entry);
        for (AggregateSessions.Entry one : all) if (one.canAnswer && !one.askId.isEmpty() && "confirm".equals(one.confirmChild != null ? "" : one.kind(null))) { asked = one; break; }
        if (asked != null) {
            final AggregateSessions.Thing answer = new AggregateSessions.Thing(task.url, task.computer, asked, "confirm");
            card.addView(words("ask\n" + asked.askId, asked.askText.isEmpty() ? "要执行一步需要允许的操作" : asked.askText, kit.INK));
            LinearLayout acts = kit.row();
            acts.addView(small("允许一次", 0, () -> bench.answer(answer, true)));
            acts.addView(small("拒绝", 1, () -> bench.answer(answer, false)));
            acts.addView(small("详情", 2, () -> bench.openTask(answer)));
            card.addView(acts, kit.below(4));
        } else if (entry.team) {
            JSONObject part = question(task);
            if (part != null) activity.appPages.choices(card, task.url, entry.id, part);
            if (card.getChildCount() == 0) {
                String said = part != null && !part.optString("question").isEmpty() ? part.optString("question") : entry.said.isEmpty() ? entry.teamNote : entry.said;
                said = WorkState.asked(said);
                if (!said.isEmpty()) card.addView(words("ask\n" + Tidy.key(task), said, kit.INK));
                LinearLayout acts = kit.row();
                if (part == null && "lead".equals(entry.teamMode) && "decision".equals(entry.teamPhase)) {
                    acts.addView(small("同意", 0, () -> reply(task, "同意")));
                    acts.addView(small("先不做", 1, () -> reply(task, "先不做这一步。请先完成不受影响的部分，并给出其他做法。")));
                    acts.addView(small("补充…", 2, () -> kit.write(entry.shownTitle(), "", "补充", "发送", text -> reply(task, text))));
                } else acts.addView(small("去答复", 0, () -> bench.openTask(task)));
                card.addView(acts, kit.below(4));
            }
        } else {
            if (!entry.askText.isEmpty() || !entry.said.isEmpty()) card.addView(words("ask\n" + Tidy.key(task), entry.askText.isEmpty() ? entry.said : entry.askText, kit.INK));
            LinearLayout acts = kit.row();
            acts.addView(small("去确认", 0, () -> bench.openTask(task)));
            card.addView(acts, kit.below(4));
        }
        box.addView(card);
    }
    /** Whether what came of it is shown under its row: it has just finished, and nobody has looked. */
    private boolean result(AggregateSessions.Thing task) { return task.fresh && !task.offline && !task.archived() && "done".equals(task.work()) && !task.entry.said.trim().isEmpty(); }
    /** What it said last, and quick actions to mark read or reply. */
    private void came(LinearLayout box, AggregateSessions.Thing task) {
        String key = "came\n" + Tidy.key(task);
        LinearLayout said = kit.column();
        said.setPadding(kit.dp(34), 0, kit.dp(12), kit.dp(8));
        TextView last = words(key, WorkState.said(task.entry.said), Kit.mix(kit.INK, kit.MUTED, .72f));
        if (!whole.contains(key)) last.setMaxLines(2);
        said.addView(last);
        LinearLayout acts = kit.row();
        acts.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
        acts.addView(small("已读", 2, () -> read(Collections.singletonList(task))));
        if (bench.canSay(task)) acts.addView(small("回复", 1, () -> bench.sayTask(task)));
        LinearLayout.LayoutParams actLp = new LinearLayout.LayoutParams(-1, -2);
        actLp.topMargin = -kit.dp(4);
        said.addView(acts, actLp);
        box.addView(said);
    }
    private void read(List<AggregateSessions.Thing> list) {
        bench.read(list);
        Set<String> looked = new HashSet<>();
        for (AggregateSessions.Thing task : list) looked.add(Tidy.key(task));
        for (AggregateSessions.Thing task : things) if (looked.contains(Tidy.key(task))) task.fresh = false;       // (the lists may have been read anew since)
        draw();
    }
    private void reply(AggregateSessions.Thing task, String text) {
        tidy.now("已送达", () -> bench.send(task.url, "/api/work", new JSONObject().put("action", "team_say").put("team", task.entry.id).put("text", text)));
    }
    private JSONObject question(AggregateSessions.Thing task) {
        JSONObject team = bench.teamOf(task.url, task.entry.id);
        if (team == null) return null;
        JSONObject open = team.optJSONObject("waiting_question");
        if (open != null) return open;
        JSONArray pieces = team.optJSONArray("tasks");
        for (int i = 0; pieces != null && i < pieces.length(); i++) {
            JSONObject part = pieces.optJSONObject(i);
            if (part != null && "waiting".equals(part.optString("state")) && !part.optString("question").isEmpty()) return part;
        }
        return null;
    }
    /** Some lines of a text; pressed, all of it. */
    private TextView words(String key, String text, int ink) {
        TextView words = kit.text(text.trim(), 13.5f, ink);
        words.setEllipsize(TextUtils.TruncateAt.END);
        words.setMaxLines(whole.contains(key) ? 200 : 3);
        words.setOnClickListener(v -> { if (!whole.remove(key)) whole.add(key); draw(); });
        return words;
    }
    /** A button of a row: 0 the main action, 1 an ordinary one, 2 only words. 48dp to press, lower to look at. */
    private View small(String words, int kind, Runnable action) {
        FrameLayout box = new FrameLayout(activity);
        TextView face = kit.semibold(words, 13.5f, kind == 0 ? kit.onSolidInk() : kind == 1 ? kit.INK : kit.MUTED);
        face.setGravity(Gravity.CENTER); face.setSingleLine(true); face.setPadding(kit.dp(kind == 2 ? 8 : 14), 0, kit.dp(kind == 2 ? 8 : 14), 0);
        if (kind < 2) face.setBackground(kit.shape(kind == 0 ? kit.solidInk() : kit.PANEL, kind == 0 ? 0 : kit.cardBorder(), 8));
        box.addView(face, new FrameLayout.LayoutParams(-2, kit.dp(34), Gravity.CENTER_VERTICAL));
        box.setContentDescription(words);
        kit.press(box, action);
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-2, kit.dp(48));
        size.rightMargin = kit.dp(8);
        box.setLayoutParams(size);
        return box;
    }

    /** One of its parts: what came of it can be read whole, one that failed can be tried again. */
    private View child(AggregateSessions.Thing task, AggregateSessions.Entry child, android.app.Dialog sheet) {
        String state = child.childStatus();
        boolean failed = "failed".equals(state);
        String status = "waiting".equals(state) ? "等回答" : "queued".equals(state) ? "排队中" : "cancelled".equals(state) ? "已停止" : WorkState.label(state);
        long retry = child.retryAt > 0 ? child.retryAt : "waiting".equals(child.limitState) ? child.limitReset : 0;
        if ("paused".equals(state) && retry > 0) status = clock(retry) + " 自动继续";
        LinearLayout box = kit.column();
        box.setPadding(kit.dp(12), kit.dp(10), kit.dp(12), kit.dp(failed ? 4 : 10));
        int fill = failed ? kit.badSoft() : sheet != null ? kit.PANEL : kit.subSurface();
        int edge = failed ? Kit.tint(kit.BAD, 88) : sheet != null ? kit.cardBorder() : kit.dividerColor();
        box.setBackground(kit.shape(fill, edge, kit.isPixel() ? 3 : 8));
        LinearLayout.LayoutParams gap = kit.below(sheet != null ? 8 : 6);
        box.setLayoutParams(gap);

        LinearLayout head = kit.column();
        if (!child.id.isEmpty()) head.setMinimumHeight(kit.dp(48));
        LinearLayout titleRow = kit.row();
        View statusDot = kit.dot(dot(state), 6);
        ((LinearLayout.LayoutParams) statusDot.getLayoutParams()).rightMargin = kit.dp(8);
        titleRow.addView(statusDot);
        TextView childTitle = kit.title(child.childTitle.isEmpty() ? child.shownTitle() : child.childTitle, 13.5f, kit.INK, true);
        titleRow.addView(childTitle, new LinearLayout.LayoutParams(0, -2, 1));
        if (!child.id.isEmpty()) {
            View chev = kit.icon(R.drawable.ic_chevron, Kit.tint(kit.MUTED, 150), 14);
            ((LinearLayout.LayoutParams) chev.getLayoutParams()).leftMargin = kit.dp(6);
            titleRow.addView(chev);
        }
        head.addView(titleRow);

        LinearLayout metaRow = kit.row();
        metaRow.setPadding(kit.dp(14), 0, 0, 0);
        String toolName = child.toolName();
        if (!toolName.isEmpty()) {
            TextView chip = kit.toolChip(toolName, child.tool);
            LinearLayout.LayoutParams chipLp = new LinearLayout.LayoutParams(-2, -2);
            chipLp.rightMargin = kit.dp(6);
            metaRow.addView(chip, chipLp);
        }
        TextView stateText = kit.medium(status, 11.5f, ink(state));
        stateText.setSingleLine(true);
        metaRow.addView(stateText);
        head.addView(metaRow, kit.below(4));
        if (!child.id.isEmpty()) kit.press(head, () -> { if (sheet != null) sheet.dismiss(); bench.openTask(new AggregateSessions.Thing(task.url, task.computer, child, child.kind(null))); });
        box.addView(head);

        String rawResult = "waiting".equals(state) ? "" : child.result.isEmpty() ? child.said : child.result;
        String cleanResult = WorkState.said(rawResult);
        if (!cleanResult.isEmpty()) {
            View sep = kit.insetDivider(0);
            ((LinearLayout.LayoutParams) sep.getLayoutParams()).topMargin = kit.dp(8);
            box.addView(sep);
            TextView body = words(Tidy.key(task) + child.taskId, cleanResult, failed ? kit.INK : Kit.mix(kit.INK, kit.MUTED, .75f));
            if (sheet != null) {
                body.setMaxLines(4);
                body.setOnClickListener(v -> body.setMaxLines(body.getMaxLines() > 4 ? 4 : 200));
            }
            body.setTextSize(13f);
            body.setLineSpacing(kit.dp(3.5f), 1f);
            box.addView(body, kit.below(7));
        }
        if (failed && task.entry.team && "lead".equals(task.entry.teamMode) && !child.taskId.isEmpty() && !task.offline) {
            LinearLayout acts = kit.row();
            acts.addView(small("重试", 0, () -> { if (sheet != null) sheet.dismiss(); tidy.retry(task, child, ""); }));
            final List<String> others = bench.toolsOf(task.url);
            others.remove(child.tool);
            if (!others.isEmpty()) acts.addView(small("换 AI 接手", 1, () -> {
                if (sheet != null) sheet.dismiss();
                String[] names = new String[others.size()];
                for (int i = 0; i < names.length; i++) names[i] = AggregateSessions.toolName(others.get(i));
                kit.sheet("换谁来做", "", names, null, -1, which -> tidy.retry(task, child, others.get(which)));
            }));
            box.addView(acts, kit.below(4));
        }
        return box;
    }

    // ---- what is done with one, and with several
    private void manage(AggregateSessions.Thing task) {
        final AggregateSessions.Entry entry = task.entry;
        final Map<String, Runnable> does = new LinkedHashMap<>();
        does.put("打开", () -> bench.openTask(task));
        if (!task.offline) {
            if (bench.canSay(task)) does.put("发消息", () -> bench.sayTask(task));
            if (entry.team && !entry.robot && !task.archived()) does.put("补充…", () -> kit.write(entry.shownTitle(), "", "补充", "发送", text -> reply(task, text)));
            if (entry.team && bench.goesOn(task)) does.put("继续", () -> bench.each(Collections.singletonList(task), true));
            if (bench.ends(task)) does.put("停止", () -> { if (entry.team) bench.each(Collections.singletonList(task), false); else bench.stopTask(task); });
            if (task.fresh && "done".equals(task.work())) does.put("标为已读", () -> read(Collections.singletonList(task)));
            if (bench.marks(task)) does.put(entry.pinned ? "取消置顶" : "置顶", () -> bench.pin(task, !entry.pinned));
            if (bench.canOrganize(task)) {
                does.put(entry.followUp ? "移出待跟进" : "加入待跟进", () -> bench.followUp(task, !entry.followUp));
                does.put("整理这段对话", () -> activity.organize(task.url, entry.tool, entry.conversation()));
            }
            if (entry.apart()) does.put("把 " + entry.place() + " 加为项目", () -> bench.addFolder(task));
            if (task.put()) does.put("重新打开", () -> tidy.restore(task));
            else if (!task.archived() && Tidy.noArchive(task).isEmpty()) does.put("关闭", () -> tidy.archive(Collections.singletonList(task)));
        }
        does.put("多选", () -> beginChoosing(task));
        int danger = -1;
        if (!task.offline && Tidy.noRemove(task).isEmpty()) { danger = does.size(); does.put("删除", () -> tidy.remove(Collections.singletonList(task))); }
        pick(entry.shownTitle(), does, danger);
    }
    private void pick(String title, Map<String, Runnable> does, int danger) {
        final List<Runnable> acts = new ArrayList<>(does.values());
        kit.sheet(title, "", does.keySet().toArray(new String[0]), null, danger, which -> acts.get(which).run());
    }
    private void menu() {
        final Map<String, Runnable> does = new LinkedHashMap<>();
        if (!things.isEmpty()) does.put("多选", () -> beginChoosing(null));
        if (board != null && board.followCount > 0) does.put("待跟进（" + board.followCount + "）", () -> { followOnly = true; draw(); });
        if (bench.organizes()) does.put("整理对话", bench::organize);
        final List<String> tidies = bench.tidies();
        if (!tidies.isEmpty()) {
            int days = bench.archiveDays(tidies.get(0));
            does.put("已完成自动关闭：" + (days == 0 ? "关" : days + " 天后"), () -> archiveAfter(tidies, days));
        }
        final List<String> outside = bench.outside();
        if (!outside.isEmpty()) does.put("电脑上的 Antigravity CLI（" + outside.size() + "）", () -> kit.sheet("电脑上的 Antigravity CLI", TextUtils.join("\n", outside), new String[]{"知道了"}, null, -1, which -> {}));
        does.put("电脑与项目", () -> activity.appPage("projects"));
        pick("任务", does, -1);
    }
    private void archiveAfter(List<String> computers, int now) {
        final int[] days = {0, 1, 3, 7};
        String[] labels = {"不自动归档", "1 天后", "3 天后", "7 天后"}, said = new String[4];
        for (int i = 0; i < 4; i++) if (days[i] == now) said[i] = "当前使用";
        kit.sheet("已完成的任务", "", labels, said, -1, which -> tidy.now("已保存", () -> {
            for (String url : computers) bench.send(url, "/api/computer", new JSONObject().put("action", "settings_change").put("name", "auto_archive").put("value", String.valueOf(days[which])));
        }));
    }
    private void beginChoosing(AggregateSessions.Thing task) {
        selection.start(task == null ? null : Tidy.key(task), task);
        activity.foot(selection.bar(this::endChoosing, () -> clear(true), () -> clear(false), () -> {
            final List<AggregateSessions.Thing> chosen = selection.chosen();
            kit.sheet("已选 " + chosen.size() + " 项", "", new String[]{"继续", "停止"}, null, 1, which -> { endChoosing(); bench.each(chosen, which == 0); });
        }));
        draw();
    }
    private void clear(boolean archive) {
        final List<AggregateSessions.Thing> chosen = selection.chosen();
        if (archive) { endChoosing(); tidy.archive(chosen); } else tidy.remove(chosen, this::endChoosing);
    }
    private void choose(AggregateSessions.Thing task) { selection.toggle(Tidy.key(task), task); dress(); }
    private void endChoosing() { selection.stop(); activity.foot(null); draw(); }
    private void dress() { for (Map.Entry<String, View> row : rows.entrySet()) selection.dress(row.getValue(), row.getKey()); }

    // ---- searching
    private void openSearch() {
        searching = true; searchBar.setVisibility(View.VISIBLE);
        Motion.riseIn(searchBar, -kit.dp(8), 0);
        searchBox.requestFocus();
        InputMethodManager keys = (InputMethodManager) activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);
        if (keys != null) keys.showSoftInput(searchBox, InputMethodManager.SHOW_IMPLICIT);
    }
    private void closeSearch() {
        searching = false; followOnly = false; closeKeyboard();
        searchBar.setVisibility(View.GONE);
        if (searchBox.getText().length() > 0) searchBox.setText(""); else draw();
    }
    private void closeKeyboard() {
        InputMethodManager keys = (InputMethodManager) activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);
        if (keys != null) keys.hideSoftInputFromWindow(searchBox.getWindowToken(), 0);
        searchBox.clearFocus();
    }
}
