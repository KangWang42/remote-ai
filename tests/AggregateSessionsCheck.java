package io.github.kangwang42.remotecli;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

public final class AggregateSessionsCheck {
    private static final String TERMINAL = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    private static AggregateSessions.Entry terminal(String project, String phase, String state, String session) {
        return new AggregateSessions.Entry(true, TERMINAL, project, "手机终端", "codex", state, phase, "", false, "", "", session);
    }
    private static AggregateSessions.Entry saved(String project, String id, String host, boolean live, String attached) {
        return new AggregateSessions.Entry(false, id, project, "对话", "codex", "", "", "busy", live, host, attached, "");
    }
    private static void require(boolean ok, String reason) { if (!ok) throw new AssertionError(reason); }
    private static void checkBoardIndex() {
        List<AggregateSessions.Thing> items = new java.util.ArrayList<>();
        for (int i = 0; i < 61; i++) {
            AggregateSessions.Entry entry = saved("项目 Alpha", "s" + i, "", false, "");
            entry.used = i;
            entry.kind = i % 2 == 0 ? "终端" : "桌面版";
            entry.followUp = i < 3;
            entry.said = i == 37 ? "Review 最近的日志" : "带有关键词的预览";
            entry.folder = "D:\\work\\年度计划\\alpha";
            if (i == 37) {
                entry.originalTitle = "重构之前的标题";
                entry.organizeTags = Arrays.asList("数据同步", "Node.js");
                entry.organizeSummary = "项目整理";
            }
            if (i == 0) entry.organizedTitle = "关键词";
            items.add(new AggregateSessions.Thing("pc", "电脑", entry, "history"));
        }
        AggregateSessions.BoardIndex index = new AggregateSessions.BoardIndex(items);
        AggregateSessions.Board byTitle = index.filter("关键词", "", "", false);
        require(byTitle.found.size() == 60 && byTitle.found.get(0).entry.id.equals("s0"), "Title comes before more recent preview matches");
        require(byTitle.lastPage(30) == 1 && byTitle.page(1, 30).size() == 30, "Exactly full last page");
        AggregateSessions.Board paths = index.filter("  年度计划   ALPHA   reVIEW  ", "", "", false);
        require(paths.found.size() == 1 && paths.found.get(0).entry.id.equals("s37"), "Match full directory, project and preview across fields");
        AggregateSessions.Entry match = paths.found.get(0).entry;
        require(paths.preview(match).equals("Review 最近的日志"), "Show the matching message on a saved card");
        require(index.filter("年度计划", "", "", false).preview(match).equals(match.folder), "Show a matching full path");
        require(index.filter("重构之前", "", "", false).preview(match).equals("原标题 · 重构之前的标题"), "Show the matching original title");
        AggregateSessions.Board tags = index.filter("重构 node.JS", "", "", false);
        require(tags.found.size() == 1 && tags.preview(match).equals("主题 · Node.js"), "Combine title and detail and list only matching topics");
        require(index.filter("", "", "", false).preview(match).equals("项目整理"), "Clear restores summary");
        require(paths.followCount == 3 && index.filter("review", "codex", "app", false).followCount == 1,
            "Follow-up totals honor tool and source independently of keywords");
        require(index.filter("", "claude", "", true).followCount == 0 && index.filter("", "", "term", true).found.size() == 2, "Follow-up filter");
        AggregateSessions.Board pages = index.filter("项目", "", "", false);
        require(pages.lastPage(30) == 2 && pages.page(2, 30).size() == 1 && pages.page(999, 30).get(0).entry.id.equals("s0"), "Partial last page and upper bound");
        require(pages.page(-1, 30).get(0).entry.id.equals("s60") && pages.page(1, 30).get(0).entry.id.equals("s30"), "First and middle pages");
        require(index.filter("完全不存在", "", "", false).page(1, 30).isEmpty(), "Empty result");
        AggregateSessions.Entry updated = saved("项目 Alpha", "s37", "", false, "");
        updated.said = "新的回复";
        items.set(37, new AggregateSessions.Thing("pc", "电脑", updated, "history"));
        AggregateSessions.BoardIndex next = new AggregateSessions.BoardIndex(items);
        require(next.filter("review", "", "", false).found.isEmpty() && next.filter("新的回复", "", "", false).found.size() == 1,
            "A replacement snapshot invalidates the previous search");
        AggregateSessions.Entry ended = terminal("项目 Alpha", "", "closed", "s37");
        items.add(new AggregateSessions.Thing("pc", "电脑", ended, "ended"));
        items.add(new AggregateSessions.Thing("other", "另一台电脑", ended, "ended"));
        AggregateSessions.Board computers = new AggregateSessions.BoardIndex(items).filter("手机终端", "", "", false);
        require(computers.found.size() == 1 && computers.found.get(0).url.equals("other"), "Only deduplicate a saved session on the same computer");
    }
    private static void delegated() {
        AggregateSessions.Entry parent = terminal("项目", "idle", "running", "owner");
        AggregateSessions.Entry task = new AggregateSessions.Entry(true, "worker", "项目", "检查", "claude", "running", "confirm", "confirm", false, "", "", "worker-session");
        task.child = true;
        task.ownerSession = "codex:owner";
        AggregateSessions.Entry orphan = saved("项目", "lost", "", false, "");
        orphan.child = true;
        List<AggregateSessions.Project> groups = AggregateSessions.projects(Arrays.asList("项目"), Arrays.asList(parent, task, orphan));
        require(groups.get(0).active.size() == 1 && groups.get(0).history.isEmpty(), "children outside project counts");
        require(parent.confirmChild == task && AggregateSessions.counts(groups, null)[0] == 1, "only the owner needs attention");
        List<AggregateSessions.Thing> rows = new java.util.ArrayList<>();
        for (AggregateSessions.Entry e : Arrays.asList(parent, task, orphan)) rows.add(new AggregateSessions.Thing("url", "电脑", e, e.kind(null)));
        AggregateSessions.Board board = AggregateSessions.board(rows, "", "", "");
        require(Arrays.equals(AggregateSessions.counts(groups, null), new int[]{1,0,0,1}), "confirmation is counted once");
        AggregateSessions.Entry busy = new AggregateSessions.Entry(true, "working", "项目", "核对", "claude", "running", "busy", "busy", false, "", "", "busy-session");
        busy.child = true;
        busy.ownerSession = "codex:owner";
        List<AggregateSessions.Project> running = AggregateSessions.projects(Arrays.asList("项目"), Arrays.asList(parent, busy));
        require(Arrays.equals(AggregateSessions.counts(running, null), new int[]{0,0,1,1}), "worker activity rolls up to idle parent");
        require(board.needs.size() == 1 && board.orphans.size() == 1 && board.recent.isEmpty(), "orphans only in folded group");
        require(AggregateSessions.board(rows, "检查", "", "").found.get(0).entry.ownerTitle.equals(parent.shownTitle()), "search with owner");
    }

    public static void main(String[] args) {
        delegated();
        checkBoardIndex();
        for (String name : new String[]{"agy", "opencode", "qoder", "cline", "pi"}) {
            AggregateSessions.Entry entry = new AggregateSessions.Entry(false, "session", "project", "", name, "", "", "", false, "", "", "", false, 1L);
            String label = "agy".equals(name) ? "Antigravity CLI" : "opencode".equals(name) ? "OpenCode" : "qoder".equals(name) ? "Qoder" : "pi".equals(name) ? "Pi" : "Cline";
            require(label.equals(entry.toolName()) && label.equals(entry.shownTitle()), "Tools retain their names on native cards");
            java.util.List<AggregateSessions.Thing> things = java.util.Arrays.asList(new AggregateSessions.Thing("pc", "Computer", entry, "history"));
            require(AggregateSessions.board(things, "", "", "").tools.contains(name), "Tools can be selected in native filters");
            require(AggregateSessions.board(things, label, "", "").found.size() == 1, "Search matches the tool's visible name");
        }
        List<AggregateSessions.Project> groups = AggregateSessions.projects(Arrays.asList("同名项目", "空项目", "同名项目"), Arrays.asList(
            saved("同名项目", "cli", "cli", true, ""),
            terminal("同名项目", "confirm", "running", "phone-session"),
            saved("同名项目", "phone-session", "remote", true, TERMINAL),
            saved("同名项目", "shared", "shared", true, ""),
            saved("同名项目", "unknown", "", true, ""),
            saved("同名项目", "past", "", false, ""),
            terminal("终端独有项目", "busy", "starting", ""),
            terminal("同名项目", "idle", "closed", "")
        ));
        require(groups.size() == 3, "Empty and terminal-only projects must survive without duplicate project rows");
        AggregateSessions.Project group = groups.get(0);
        require(group.active.size() == 4, "open and held conversations are available without duplicating attached sessions");
        require(group.history.size() == 1, "only closed conversations enter history");
        require(group.ended.size() == 1 && "ended".equals(group.ended.get(0).kind(null)), "Closed terminals must remain in their own history section");
        require("等你确认".equals(group.active.get(0).label()), "Confirmation must sort before computer work");
        require("被电脑上的应用占用".equals(group.active.get(2).label()), "shared lock must not display running");
        require("被电脑上的程序占用".equals(group.active.get(3).label()), "legacy host must not imply CLI");
        require("历史对话".equals(group.history.get(0).label()), "saved history label");
        require(groups.get(1).active.isEmpty(), "Empty configured project omitted or polluted");
        require("正在启动".equals(groups.get(2).active.get(0).label()), "Starting terminal must be listed");

        List<AggregateSessions.Project> other = AggregateSessions.projects(Collections.singletonList("同名项目"),
            Collections.singletonList(saved("同名项目", "other", "cli", true, "")));
        require(other.get(0).active.size() == 1 && group.active.size() == 4, "Separate computers with the same project name must remain separate");
        require(!AggregateSessions.signature(groups).equals(AggregateSessions.signature(other)), "Inventory changes must update render signature");
        List<AggregateSessions.Project> copied = AggregateSessions.projects(Arrays.asList("同名项目", "空项目", "同名项目"), Arrays.asList(
            saved("同名项目", "cli", "cli", true, ""), terminal("同名项目", "confirm", "running", "phone-session"),
            saved("同名项目", "phone-session", "remote", true, ""), saved("同名项目", "shared", "shared", true, ""),
            saved("同名项目", "unknown", "", true, ""), saved("同名项目", "past", "", false, ""),
            terminal("终端独有项目", "busy", "starting", ""), terminal("同名项目", "idle", "closed", "")));
        require(AggregateSessions.signature(groups).equals(AggregateSessions.signature(copied)), "Unchanged display must retain its views during refresh");
        require(AggregateSessions.terminalPath(TERMINAL).equals("/terminal/?id=" + TERMINAL), "Terminal link must identify the exact terminal");
        // a terminal that runs a conversation (form "chat") opens the conversation's page, and is a conversation in the lists
        require(AggregateSessions.terminalPath(TERMINAL, true).equals("/chat/?id=" + TERMINAL), "A conversation opens its own page");
        AggregateSessions.Entry talk = new AggregateSessions.Entry(true, TERMINAL, "thesis", "核对回归表", "claude", "running", "busy", "busy", false, "", "", "");
        talk.chat = true;
        require("app".equals(talk.source()) && "手机对话 · thesis".equals(AggregateSessions.where(talk)), AggregateSessions.where(talk));
        boolean refused = false;
        try { AggregateSessions.terminalPath("../?p=secret"); } catch (IllegalArgumentException expected) { refused = true; }
        require(refused, "Terminal route must reject malformed identifiers");
        AggregateSessions.Entry finished = new AggregateSessions.Entry(true, TERMINAL, "项目", "", "claude", "running", "idle", "", false, "", "", "", true, 42L);
        java.util.Map<String, Long> looked = new java.util.HashMap<>();
        require("done".equals(finished.kind(looked)), "Finished work must stay marked until it has been looked at");
        looked.put(TERMINAL, 41L);
        require("done".equals(finished.kind(looked)), "A newer phase change must be marked again");
        looked.put(TERMINAL, 42L);
        require("idle".equals(finished.kind(looked)), "Work that was looked at must fall back to waiting");
        looked.put(TERMINAL, 100L);
        require("idle".equals(finished.kind(looked)), "A later seen timestamp must keep finished work acknowledged");
        AggregateSessions.Entry serverSeen = new AggregateSessions.Entry(true, TERMINAL, "项目", "", "claude", "running", "idle", "", false, "", "", "", true, 42L);
        serverSeen.seenAt = 42L;
        require("idle".equals(serverSeen.kind(Collections.<String, Long>emptyMap())), "Server-side seen_at must clear done even on a fresh login");
        long nowMs = 1_750_000_000_000L;
        AggregateSessions.Entry staleDone = new AggregateSessions.Entry(true, TERMINAL, "项目", "", "claude", "running", "idle", "", false, "", "", "", true, nowMs - 25L * 3600_000L);
        require("idle".equals(staleDone.kind(Collections.<String, Long>emptyMap(), nowMs)), "Old finished terminals (>24h) must not flood unread completions");
        AggregateSessions.Entry zeroAtDone = new AggregateSessions.Entry(true, TERMINAL, "项目", "", "claude", "running", "idle", "", false, "", "", "", true, 0L);
        require("done".equals(zeroAtDone.kind(Collections.<String, Long>emptyMap(), nowMs)), "Unread completion without timestamp starts as done");
        require("idle".equals(zeroAtDone.kind(Collections.singletonMap(TERMINAL, 1L), nowMs)), "Acknowledging a completion without timestamp must clear it");
        require(AggregateSessions.rank("confirm") < AggregateSessions.rank("busy")
            && AggregateSessions.rank("busy") < AggregateSessions.rank("waiting")
            && AggregateSessions.rank("waiting") < AggregateSessions.rank("done")
            && AggregateSessions.rank("done") < AggregateSessions.rank("idle")
            && AggregateSessions.rank("idle") < AggregateSessions.rank("pc-busy"), "Running work must rank ahead of waiting and finished items");
        int[] counts = AggregateSessions.counts(groups, null);
        require(Arrays.equals(counts, new int[]{1, 2, 2, 5}), "confirmation, opened, running, total");
        List<AggregateSessions.Project> one = AggregateSessions.projects(Collections.singletonList("项目"), Collections.singletonList(finished));
        looked.clear();
        String unseen = AggregateSessions.signature(one, looked);
        looked.put(TERMINAL, 42L);
        require(!unseen.equals(AggregateSessions.signature(one, looked)), "Looking at finished work must redraw its row");
        // Saved conversations: the one used last comes first, and each says how long ago that was.
        AggregateSessions.Entry older = saved("项目", "older", "", false, ""), newer = saved("项目", "newer", "", false, "");
        older.used = 1_000_000L; newer.used = 9_000_000L;
        List<AggregateSessions.Project> used = AggregateSessions.projects(Collections.singletonList("项目"), Arrays.asList(older, newer));
        require("newer".equals(used.get(0).history.get(0).id), "The conversation used last must come first");
        AggregateSessions.Entry endedOlder = terminal("项目", "ended", "closed", "old-session"), endedNewer = terminal("项目", "failed", "closed", "new-session");
        endedOlder.used = 1_000_000L; endedNewer.used = 9_000_000L;
        List<AggregateSessions.Project> ended = AggregateSessions.projects(Collections.singletonList("项目"), Arrays.asList(endedOlder, endedNewer));
        require(ended.get(0).active.isEmpty() && ended.get(0).history.isEmpty() && ended.get(0).ended.size() == 2, "Stopped and failed terminals must be separate from active tasks and saved conversations");
        require(ended.get(0).ended.get(0) == endedNewer, "Recently ended terminals must sort by latest use, rather than creation order");
        require(AggregateSessions.counts(ended, null)[3] == 0, "History terminals must never add to the running count");
        require(!AggregateSessions.signature(ended).equals(AggregateSessions.signature(Collections.<AggregateSessions.Project>emptyList())), "History changes must refresh the screen");
        AggregateSessions.Entry reopened = terminal("项目", "busy", "running", "old-session");
        List<AggregateSessions.Project> withReopened = AggregateSessions.projects(Collections.singletonList("项目"), Arrays.asList(endedOlder, reopened, saved("项目", "old-session", "remote", true, TERMINAL)));
        require(withReopened.get(0).active.size() == 1 && withReopened.get(0).ended.size() == 1 && withReopened.get(0).history.isEmpty(), "Reopening a conversation must preserve the previous terminal screen and deduplicate its live session");
        long now = 1_700_000_000_000L;
        require(AggregateSessions.ago(0, now).isEmpty() && "刚刚".equals(AggregateSessions.ago(now - 30_000, now)) && "5 分钟前".equals(AggregateSessions.ago(now - 300_000, now))
            && "3 小时前".equals(AggregateSessions.ago(now - 3 * 3600_000L, now)) && "2 天前".equals(AggregateSessions.ago(now - 2 * 86400_000L, now)), "Last use must read as on the pages");
        // A conversation that the desktop app has open, of which its tool tells: it is at work like a terminal, stands
        // by how it stands, and counts with the terminals. Without that it is one a program holds, as before.
        AggregateSessions.Entry held = new AggregateSessions.Entry(false, "desk", "桌面", "桌面版对话", "codex", "", "", "busy", true, "shared", "", "");
        require(!held.running() && "locked".equals(held.kind(null)), "a conversation a program holds, of which nothing is told, is not one at work");
        String[][] stands = { { "confirm", "confirm", "等你确认" }, { "waiting", "waiting", "等你的消息" }, { "busy", "busy", "正在执行" }, { "idle", "stopped", "已停下" }, { "", "stopped", "已停下" } };
        for (String[] stand : stands) {
            AggregateSessions.Entry told = new AggregateSessions.Entry(false, "desk", "桌面", "桌面版对话", "codex", "", "", stand[0], true, "shared", "", "");
            told.reached = true;
            require(told.running() && stand[1].equals(told.kind(null)) && stand[2].equals(told.label()), "a conversation its tool tells of stands as " + stand[1] + ": " + told.kind(null));
        }
        AggregateSessions.Entry asks = new AggregateSessions.Entry(false, "a", "桌面", "问", "claude", "", "", "confirm", true, "unknown", "", "");
        AggregateSessions.Entry waits = new AggregateSessions.Entry(false, "b", "桌面", "等", "claude", "", "", "waiting", true, "unknown", "", "");
        AggregateSessions.Entry works = new AggregateSessions.Entry(false, "c", "桌面", "做", "codex", "", "", "busy", true, "shared", "", "");
        asks.reached = waits.reached = works.reached = true;
        List<AggregateSessions.Project> desk = AggregateSessions.projects(Collections.singletonList("桌面"), Arrays.asList(works, held, waits, asks));
        require(desk.get(0).active.size() == 4 && desk.get(0).history.isEmpty() && "a".equals(desk.get(0).active.get(0).id) && "c".equals(desk.get(0).active.get(1).id) && "b".equals(desk.get(0).active.get(2).id), "all open conversations remain in their project with running work ahead of waiting");
        require(Arrays.equals(AggregateSessions.counts(desk, null), new int[]{1, 2, 1, 4}), "a retained lock is opened, not executing");
        require(AggregateSessions.rank("busy") < AggregateSessions.rank("waiting") && AggregateSessions.rank("stopped") > AggregateSessions.rank("idle"), "running work stands before waiting replies, and stopped after idle");
        // A retained conversation remains opened, even after it is no longer recently used.
        AggregateSessions.Entry kept = new AggregateSessions.Entry(false, "kept", "桌面", "桌面版加载过的", "claude", "", "", "idle", true, "cli", "", "");
        kept.now = false; kept.reached = true;
        require(!kept.running() && "held".equals(kept.kind(null)) && "电脑上闲置".equals(kept.label()), "held and not in use: " + kept.kind(null));
        List<AggregateSessions.Project> withKept = AggregateSessions.projects(Collections.singletonList("桌面"), Arrays.asList(works, kept));
        require(withKept.get(0).active.size() == 2 && withKept.get(0).history.isEmpty() && Arrays.equals(AggregateSessions.counts(withKept, null), new int[]{0, 1, 1, 2}), "idle retained conversations count as opened");

        // A conversation that a program has open in a folder that is no project: it has no project, says its folder,
        // stands in a group without a name, and counts with the tasks.
        AggregateSessions.Entry outside = new AggregateSessions.Entry(false, "out", "", "整理读书笔记", "codex", "", "", "busy", true, "cli", "", "");
        outside.folder = "D:\\notes\\reading-notes\\"; outside.origin = "Codex 桌面版"; outside.reached = true; outside.used = 500;
        AggregateSessions.Entry posix = new AggregateSessions.Entry(false, "px", "", "别的", "claude", "", "", "", true, "cli", "", "");
        posix.folder = "/srv/读书 笔记";
        require(outside.apart() && "reading-notes".equals(outside.place()) && "读书 笔记".equals(posix.place()) && "app".equals(outside.source()) && "term".equals(posix.source()), "where it is and where it runs: " + outside.place() + " " + posix.place());
        require("Codex 桌面版 · reading-notes（未加入项目）".equals(AggregateSessions.where(outside)), AggregateSessions.where(outside));
        AggregateSessions.Entry lost = new AggregateSessions.Entry(false, "lost", "", "没有文件夹的", "codex", "", "", "", true, "cli", "", "");
        List<AggregateSessions.Project> withOutside = AggregateSessions.projects(Collections.singletonList("桌面"), Arrays.asList(works, outside, posix, lost));
        require(withOutside.size() == 2 && withOutside.get(1).name.isEmpty() && withOutside.get(1).active.size() == 2, "the ones outside every project stand in a group without a name, the last");
        require(AggregateSessions.counts(withOutside, null)[3] == 3 && !AggregateSessions.signature(withOutside).equals(AggregateSessions.signature(desk)), "and count with the tasks");

        // A terminal that took such a conversation on runs in its folder and has no project either: it stands in the same group.
        AggregateSessions.Entry took = new AggregateSessions.Entry(true, "d" + TERMINAL.substring(1), "", "整理读书笔记", "codex", "running", "busy", "", false, "", "", "out-2");
        took.folder = "D:\\notes\\reading-notes";
        AggregateSessions.Entry left = new AggregateSessions.Entry(true, "e" + TERMINAL.substring(1), "", "昨天接过来的", "claude", "closed", "", "", false, "", "", "");
        left.folder = "D:\\notes\\reading-notes";
        AggregateSessions.Entry its = new AggregateSessions.Entry(false, "out-2", "", "整理读书笔记", "codex", "", "", "", false, "", "", "");
        its.folder = took.folder;
        require(took.apart() && "reading-notes".equals(took.place()) && "term".equals(took.source()) && "手机终端 · reading-notes（未加入项目）".equals(AggregateSessions.where(took)), AggregateSessions.where(took));
        List<AggregateSessions.Project> taken = AggregateSessions.projects(Collections.singletonList("桌面"), Arrays.asList(took, left, its, outside));
        AggregateSessions.Project nameless = taken.get(taken.size() - 1);
        require(nameless.name.isEmpty() && nameless.active.size() == 2 && nameless.ended.size() == 1 && nameless.history.isEmpty(), "a terminal outside every project is listed, its own conversation is not listed beside it: " + nameless.active.size() + " " + nameless.ended.size() + " " + nameless.history.size());

        // The workbench's lists: what waits for an answer, what is pinned, what is at work, what was used lately.
        String pc = "https://pc.example", other2 = "https://other.example";
        AggregateSessions.Entry shell = new AggregateSessions.Entry(true, TERMINAL, "thesis", "看日志", "shell", "running", "idle", "", false, "", "", "");
        shell.used = 900;
        AggregateSessions.Entry gone = new AggregateSessions.Entry(true, "b" + TERMINAL.substring(1), "thesis", "昨天的终端", "claude", "closed", "", "", false, "", "", "past-1");
        gone.used = 300;
        AggregateSessions.Entry alone = new AggregateSessions.Entry(true, "c" + TERMINAL.substring(1), "thesis", "只有画面的终端", "shell", "closed", "", "", false, "", "", "");
        alone.used = 250;
        AggregateSessions.Entry past1 = new AggregateSessions.Entry(false, "past-1", "thesis", "摘要翻译", "claude", "", "", "", false, "", "", ""), past2 = new AggregateSessions.Entry(false, "past-2", "web-shop", "给结算页加上优惠券", "claude", "", "", "", false, "", "", ""),
            past3 = new AggregateSessions.Entry(false, "past-3", "web-shop", "旧的讨论", "codex", "", "", "", false, "", "", "");
        past1.used = 400; past2.used = 800; past3.used = 100;
        past2.pinned = true; past3.hidden = true;
        asks.used = 700; waits.used = 600; works.used = 650; works.pinned = true;
        java.util.function.Function<AggregateSessions.Entry, AggregateSessions.Thing> on = entry -> new AggregateSessions.Thing(entry == waits ? other2 : pc, entry == waits ? "台式机" : "笔记本", entry,
            entry.terminal && !entry.running() ? "ended" : entry.kind(null));
        List<AggregateSessions.Thing> things = new java.util.ArrayList<>();
        for (AggregateSessions.Entry entry : Arrays.asList(shell, gone, alone, past1, past2, past3, asks, waits, works, outside, held)) things.add(on.apply(entry));
        java.util.function.Function<List<AggregateSessions.Thing>, String> ids = list -> { StringBuilder all = new StringBuilder(); for (AggregateSessions.Thing thing : list) all.append(thing.entry.terminal ? thing.entry.shownTitle() : thing.entry.id).append(' '); return all.toString().trim(); };
        AggregateSessions.Board board = AggregateSessions.board(things, "", "", "");
        require(board.pendingCount() == 2 && board.nextPending().entry == asks, "confirmation precedes waiting replies and running tasks");
        AggregateSessions.Board waitingBoard = AggregateSessions.board(Arrays.asList(on.apply(waits), on.apply(works)), "", "", "");
        require(waitingBoard.pendingCount() == 1 && waitingBoard.nextPending().entry == waits, "reply remains actionable when work is running");
        AggregateSessions.Board quiet = AggregateSessions.board(Arrays.asList(on.apply(works), on.apply(shell), on.apply(past1), on.apply(past2)), "", "", "");
        require(quiet.pendingCount() == 0 && quiet.nextPending() == null, "running, open, recent and pinned tasks do not add a shortcut");
        require(AggregateSessions.board(things, "no-such-record", "", "").nextPending() == null, "no shortcut outside search results");
        require("a".equals(ids.apply(board.needs)), "only confirmation requests enter needs");
        require("past-2".equals(ids.apply(board.pinned)), "saved pinned records remain in pinned: " + ids.apply(board.pinned));
        require("c out".equals(ids.apply(board.active)), "pinned running tasks remain in the running group");
        require("b".equals(ids.apply(board.replies)) && "desk 看日志".equals(ids.apply(board.opened)), "waiting for a reply is separate from idle terminals");
        held.now = false;
        held.used = 1000;
        require("desk 看日志".equals(ids.apply(AggregateSessions.board(things, "", "", "").opened)), "idle desktop conversations precede phone terminals");
        shell.pinned = true;
        require("看日志 desk".equals(ids.apply(AggregateSessions.board(things, "", "", "").opened)), "explicit pin remains first");
        shell.pinned = false; held.used = 0; held.now = true;
        // an ended terminal whose conversation is listed is not listed twice; hidden history is left out
        require("past-1 只有画面的终端".equals(ids.apply(board.recent)) && !board.searched && board.found.isEmpty(), "what was used lately: " + ids.apply(board.recent));
        require("[claude, codex, shell]".equals(board.tools.toString()) && "[term, app]".equals(board.sources.toString()), board.tools + " " + board.sources);
        // narrowed by tool and by where a thing runs
        AggregateSessions.Board claudeOnly = AggregateSessions.board(things, "", "claude", "");
        require("a".equals(ids.apply(claudeOnly.needs)) && "past-2".equals(ids.apply(claudeOnly.pinned)) && claudeOnly.active.isEmpty() && "b".equals(ids.apply(claudeOnly.replies)) && "past-1".equals(ids.apply(claudeOnly.recent)), "one tool");
        // in a terminal (one of the phone's, a command line on the computer), or in an app
        AggregateSessions.Board termOnly = AggregateSessions.board(things, "", "", "term"), appOnly = AggregateSessions.board(things, "", "", "app");
        require(termOnly.active.isEmpty() && "b".equals(ids.apply(termOnly.replies)) && "看日志".equals(ids.apply(termOnly.opened)) && termOnly.tools.size() == 3, "explicit replies and idle terminals both respect source filtering");
        require("c out".equals(ids.apply(appOnly.active)) && "desk".equals(ids.apply(appOnly.opened)) && !ids.apply(appOnly.recent).contains("past"), "app filtering keeps both running and opened groups");
        // one that no program has open is told by what started it, where the computer says so
        AggregateSessions.Entry drawn = new AggregateSessions.Entry(false, "drawn", "web-shop", "桌面版里画的", "codex", "", "", "", false, "", "", ""), typed = new AggregateSessions.Entry(false, "typed", "web-shop", "终端里写的", "codex", "", "", "", false, "", "", "");
        drawn.kind = "Codex 桌面版"; typed.kind = "终端";
        require("app".equals(drawn.source()) && "term".equals(typed.source()) && past1.source().isEmpty() && "app".equals(AggregateSessions.sourceOfKind("编辑器")), "by what started it");
        // one a program has open is told by what the computer says uses it: a command line inside an editor's terminal is a terminal's
        AggregateSessions.Entry inEditor = new AggregateSessions.Entry(false, "pos", "web-shop", "Positron 的终端里", "claude", "", "", "idle", true, "cli", "", "");
        inEditor.origin = "Positron"; inEditor.kind = "终端";
        AggregateSessions.Entry extension = new AggregateSessions.Entry(false, "ext", "web-shop", "编辑器的扩展里", "claude", "", "", "idle", true, "cli", "", "");
        extension.origin = "VS Code"; extension.kind = "编辑器";
        AggregateSessions.Entry earlier = new AggregateSessions.Entry(false, "old", "web-shop", "较早的电脑端", "claude", "", "", "idle", true, "cli", "", "");
        earlier.origin = "VS Code";
        require("term".equals(inEditor.source()) && "app".equals(extension.source()) && "app".equals(earlier.source()), "by what the computer says, else by where the program runs");
        things.add(on.apply(drawn));
        require(ids.apply(AggregateSessions.board(things, "", "", "app").recent).contains("drawn") && "drawn".equals(ids.apply(AggregateSessions.board(things, "桌面版里画的 codex 桌面版", "", "").found)), "listed and found as an app's");
        things.remove(things.size() - 1);
        // a project is of the tools and kinds its folder is used by: as the computer says of the folder, and by what is in it
        List<AggregateSessions.Project> told = AggregateSessions.projects(Arrays.asList("web-shop", "thesis", "empty"), Arrays.asList(shell, past1, past2, past3));
        require(told.get(0).passes("claude", "") && told.get(0).passes("codex", "") && !told.get(0).passes("", "app") && !told.get(0).passes("", "term"), "by what is in it: the tools, and nothing of where while nothing says");
        require(told.get(1).passes("shell", "term") && told.get(1).passes("claude", "term") && !told.get(1).passes("codex", ""), "a terminal of the phone's makes it one of the terminal");
        require(told.get(2).passes("", "") && !told.get(2).passes("claude", "") && !told.get(2).passes("", "app"), "an empty one passes only where nothing is asked");
        told.get(0).told(Arrays.asList("codex"), Arrays.asList("Codex 桌面版", "终端"));
        told.get(2).told(Arrays.asList("claude"), Collections.singletonList("Claude 桌面版"));
        require(told.get(0).passes("codex", "app") && told.get(0).passes("claude", "term") && told.get(2).passes("claude", "app") && !told.get(2).passes("claude", "term") && !told.get(2).passes("codex", "app"), "as the computer says of the folder");
        require("终端 · 应用".equals(told.get(0).uses()) && "终端".equals(told.get(1).uses()) && "应用".equals(told.get(2).uses()) && new AggregateSessions.Project("x").uses().isEmpty(), "by what it is used, in the words of the filters");
        // where a thing runs is said in words: a saved conversation by what started it, one in an editor's terminal as that
        require("Codex 桌面版 · web-shop".equals(AggregateSessions.where(drawn)) && "终端 · web-shop".equals(AggregateSessions.where(typed)) && "web-shop".equals(AggregateSessions.where(past2)), AggregateSessions.where(drawn) + " | " + AggregateSessions.where(typed) + " | " + AggregateSessions.where(past2));
        require("Positron 的终端 · web-shop".equals(AggregateSessions.where(inEditor)) && "VS Code · web-shop".equals(AggregateSessions.where(extension)), AggregateSessions.where(inEditor) + " | " + AggregateSessions.where(extension));
        for (String origin : Arrays.asList("Positron", "VS Code", "RStudio", "编辑器")) {
            AggregateSessions.Entry sharedTerminal = new AggregateSessions.Entry(false, "shared-term", "web-shop", "命令行对话", "codex", "", "", "idle", true, "shared", "", "");
            sharedTerminal.origin = origin; sharedTerminal.kind = "终端";
            require("term".equals(sharedTerminal.source()) && (origin + " 的终端 · web-shop").equals(AggregateSessions.where(sharedTerminal)), "shared writer preserves terminal provenance: " + AggregateSessions.where(sharedTerminal));
        }
        // one search over all of it: every word, whatever its case, in the name, the place, the tool, the computer; the hidden too
        require("out".equals(ids.apply(AggregateSessions.board(things, " 读书 ", "", "").found)) && AggregateSessions.board(things, "读书", "", "").searched, "by a word of the name");
        require("看日志 past-1 只有画面的终端".equals(ids.apply(AggregateSessions.board(things, "THESIS", "", "").found)), "by the project, what is open first: " + ids.apply(AggregateSessions.board(things, "THESIS", "", "").found));
        require("past-3".equals(ids.apply(AggregateSessions.board(things, "旧的 codex", "", "").found)) && "b".equals(ids.apply(AggregateSessions.board(things, "台式机", "", "").found)), "the hidden one is found; and by the computer");
        require("out".equals(ids.apply(AggregateSessions.board(things, "未加入项目", "", "").found)) && AggregateSessions.board(things, "没有这样的", "", "").found.isEmpty(), "by what a card says; and nothing");
        require(AggregateSessions.board(things, "旧的", "claude", "").found.isEmpty(), "a search stays within what the filters leave");
        past1.organizedTitle = "摘要整理"; past1.originalTitle = "摘要翻译";
        past1.organizeTags = Collections.singletonList("断线重连"); past1.followUp = true;
        past2.organizeSummary = "验证断线重连"; past2.followUp = true;
        require("past-2 past-1".equals(ids.apply(AggregateSessions.board(things, "断线重连", "", "", true).found)), "topic and summary search can span projects");
        require("past-1".equals(ids.apply(AggregateSessions.board(things, "摘要翻译", "", "").found)), "search retains the original title");
        AggregateSessions.Board unread = AggregateSessions.board(Collections.singletonList(on.apply(finished)), "", "", "");
        require(unread.unseen.size() == 1 && unread.pendingCount() == 1 && unread.nextPending().entry == finished, "unread results have a shortcut");
        require("out".equals(outside.conversation()) && "past-1".equals(gone.conversation()) && shell.conversation().isEmpty(), "the conversation a mark is kept of");
        // A single identity moves between groups; pinning must not change its state category.
        for (String status : Arrays.asList("confirm", "busy", "waiting", "idle", "closed")) {
            AggregateSessions.Entry moving = new AggregateSessions.Entry(false, "moving", "web-shop", "same conversation", "codex", "", "", status, !"closed".equals(status), "cli", "", "");
            moving.reached = true; moving.pinned = true;
            AggregateSessions.Board moved = AggregateSessions.board(Collections.singletonList(on.apply(moving)), "", "", "");
            require(moved.needs.size() == ("confirm".equals(status) ? 1 : 0), "confirmation membership: " + status);
            require(moved.active.size() == ("busy".equals(status) ? 1 : 0), "execution membership: " + status);
            require(moved.opened.size() == ("idle".equals(status) ? 1 : 0), "opened membership: " + status);
            require(moved.replies.size() == ("waiting".equals(status) ? 1 : 0), "reply membership: " + status);
            require(moved.pinned.size() == ("closed".equals(status) ? 1 : 0), "saved pin membership: " + status);
        }
        require(AggregateSessions.counts(one, looked)[1] == 1, "completed but still open terminal is counted as opened");
        inEditor.canTakeover = true;
        require(inEditor.canEnd(true) && !inEditor.canEnd(false), "legacy verified editor CLI can be ended when supported");
        inEditor.endWay = "";
        require(!inEditor.canEnd(true), "explicitly unavailable end overrides the legacy capability");
        inEditor.endWay = "process"; inEditor.canTakeover = false;
        require(inEditor.canEnd(true), "per-action capability permits ending from the card");
        AggregateSessions.Entry agyFallback = new AggregateSessions.Entry(true, TERMINAL, "thesis", "Antigravity CLI · thesis", "shell", "running", "idle", "", false, "", "", "");
        require("agy".equals(agyFallback.displayTool()) && "Antigravity CLI".equals(agyFallback.toolName()), "Legacy-relay agy fallback terminal displays as agy");
        require(AggregateSessions.board(Collections.singletonList(new AggregateSessions.Thing("pc", "Computer", agyFallback, "idle")), "", "agy", "").opened.size() == 1, "Legacy-relay agy fallback matches agy filter");

        // Collaboration task parent cards: one entry per task (active & historical), member terminals/sessions collapsed,
        // Unix-second updated timestamps converted, verify phase labelled "领队验收", legacy/standalone items unaffected.
        String teamRunId = "11111111111111111111111111111111", teamDoneId = "22222222222222222222222222222222", teamConfirmId = "33333333333333333333333333333333";
        long nowSec = now / 1000L;
        java.util.Map<String, String> teamModels = new java.util.LinkedHashMap<>();
        teamModels.put("codex", "gpt-5.4");
        teamModels.put("claude", "claude-sonnet-4-6");
        require("会审".equals(AggregateSessions.teamModeLabel("panel")), "Panel label on task cards");
        AggregateSessions.Entry teamVerify = AggregateSessions.Entry.teamCard(
            teamRunId, "web-shop", "重构结算页并验收", "lead", "running", "verify", "正在核对改动",
            nowSec - 120, false, Arrays.asList("codex", "claude", "agy"), teamModels, Collections.singletonList("leader"));
        AggregateSessions.Entry teamDone = AggregateSessions.Entry.teamCard(
            teamDoneId, "web-shop", "补充优惠券测试", "review", "done", "", "已通过",
            nowSec - 3600, false, Arrays.asList("claude", "agy"), Collections.<String, String>emptyMap(), Collections.<String>emptyList());
        AggregateSessions.Entry teamAsk = AggregateSessions.Entry.teamCard(
            teamConfirmId, "web-shop", "等待成员确认的任务", "review", "running", "", "",
            nowSec - 60, false, Arrays.asList("claude", "codex"), Collections.<String, String>emptyMap(), Collections.singletonList("writer"));
        AggregateSessions.Entry childTerm = new AggregateSessions.Entry(true, "f" + TERMINAL.substring(1), "web-shop", "成员终端", "claude", "running", "busy", "busy", false, "", "", "child-sess");
        childTerm.teamId = teamRunId;
        AggregateSessions.Entry childAskTerm = new AggregateSessions.Entry(true, "e" + TERMINAL.substring(1), "web-shop", "等待确认成员", "claude", "running", "confirm", "confirm", false, "", "", "");
        childAskTerm.teamId = teamConfirmId;
        AggregateSessions.Entry childHist = saved("web-shop", "child-hist", "", false, "");
        childHist.teamId = teamDoneId;
        AggregateSessions.Entry orphanChild = saved("web-shop", "orphan-sess", "", false, "");
        orphanChild.teamId = "99999999999999999999999999999999";
        AggregateSessions.Entry solo = new AggregateSessions.Entry(
            false, "solo-sess", "web-shop", "独立对话", "codex", "", "", "idle", true, "cli", "", "");
        solo.used = now - 30_000L;
        List<AggregateSessions.Project> teamProjects = AggregateSessions.projects(Collections.singletonList("web-shop"),
            Arrays.asList(teamVerify, teamDone, teamAsk, childTerm, childAskTerm, childHist, orphanChild, solo));
        AggregateSessions.Project shop = teamProjects.get(0);
        require(shop.active.size() == 3, "Two active team cards + one standalone session, child member terminals collapsed: " + shop.active.size());
        require(shop.history.size() == 2, "One done team card + one orphan fallback session, done child collapsed: " + shop.history.size());
        require("team-verify".equals(teamVerify.kind(null)) && "领队验收".equals(teamVerify.label()), "Verify phase displays 领队验收: " + teamVerify.label());
        AggregateSessions.Entry teamDecision = AggregateSessions.Entry.teamCard(
            teamRunId, "web-shop", "处理成员阻塞", "lead", "running", "decision", "",
            nowSec, false, Arrays.asList("codex", "claude"), teamModels, Collections.singletonList("leader"));
        String decisionKind = teamDecision.kind(null);
        require("领队处理中".equals(teamDecision.label()) && AggregateSessions.working(decisionKind)
            && AggregateSessions.rank(decisionKind) == AggregateSessions.rank(teamVerify.kind(null)), "Decision card stays among active teams");
        require("已暂停".equals(AggregateSessions.label(AggregateSessions.teamKind("paused", "decision", false)))
            && "已完成".equals(AggregateSessions.label(AggregateSessions.teamKind("done", "decision", false)))
            && "已停止".equals(AggregateSessions.label(AggregateSessions.teamKind("stopped", "decision", false)))
            && "等你确认".equals(AggregateSessions.label(AggregateSessions.teamKind("running", "decision", true))), "State and confirmation take precedence over decision");
        require("confirm".equals(teamAsk.kind(null)) && teamAsk.teamConfirm, "Live child confirmation propagates to parent team card");
        require(teamVerify.used == (nowSec - 120) * 1000L && "2 分钟前".equals(AggregateSessions.ago(teamVerify.used, now)), "Unix seconds converted to ms: " + teamVerify.used);
        require(Arrays.equals(AggregateSessions.counts(teamProjects, null), new int[]{1, 1, 1, 3}), "Team confirm, standalone open, team verify active");
        List<AggregateSessions.Thing> teamThings = new java.util.ArrayList<>();
        for (AggregateSessions.Entry e : shop.active) teamThings.add(new AggregateSessions.Thing(pc, "笔记本", e, e.kind(null)));
        for (AggregateSessions.Entry e : shop.history) teamThings.add(new AggregateSessions.Thing(pc, "笔记本", e, e.team ? e.kind(null) : "history"));
        AggregateSessions.Board teamBoard = AggregateSessions.board(teamThings, "", "", "");
        require(teamBoard.needs.size() == 1 && teamConfirmId.equals(teamBoard.needs.get(0).entry.id), "Confirm team card goes to needs");
        require(teamBoard.active.size() == 1 && teamRunId.equals(teamBoard.active.get(0).entry.id), "Verify team card goes to active");
        require(teamBoard.recent.size() == 2 && teamDoneId.equals(teamBoard.recent.get(0).entry.id), "Done team card goes to recent");
        require(AggregateSessions.board(teamThings, "", "agy", "").active.size() == 1, "Tool filter matches secondary team member tool");
        require(AggregateSessions.board(teamThings, "领队验收 gpt-5.4", "", "").found.size() == 1, "Search matches verify phase and selected model");
        String sigBefore = AggregateSessions.signature(teamProjects, null);
        teamVerify.teamPhase = "";
        require(!sigBefore.equals(AggregateSessions.signature(teamProjects, null)), "Team phase changes update render signature");
        System.out.println("Aggregate checks passed: computer isolation, active/history separation, recent ordering, locks, deduplication, stable refresh, collaboration parent cards and exact terminal route.");
    }
}
