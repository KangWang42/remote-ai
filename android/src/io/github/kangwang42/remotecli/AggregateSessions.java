package io.github.kangwang42.remotecli;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** One computer's project inventory. Kept independent of Android views for regression checks. */
final class AggregateSessions {
    static String toolName(String tool) {
        if ("claude".equals(tool)) return "Claude Code";
        if ("codex".equals(tool)) return "Codex";
        if ("agy".equals(tool)) return "Antigravity CLI";
        if ("opencode".equals(tool)) return "OpenCode";
        if ("qoder".equals(tool)) return "Qoder";
        if ("cline".equals(tool)) return "Cline";
        if ("pi".equals(tool)) return "Pi";
        if ("omp".equals(tool)) return "OMP";
        return "终端";
    }

    static final class Entry {
        String workStatus = "", shortTitle = "", role = "";
        String limitState = "";
        long limitReset;
        boolean archived, robot;
        long retryAt;
        final List<Entry> members = new ArrayList<>();
        final Map<String, String> roles = new LinkedHashMap<>();
        String work(String kind) {
            if (team) return robot ? (teamConfirm ? "waiting" : workStatus) : WorkState.team(state, teamPhase, workStatus, teamConfirm, false, teamWaiting);
            return WorkState.chat(kind, "busy".equals(kind) || "starting".equals(kind) || "pc-busy".equals(kind), workers, limitState);
        }
        boolean child;
        String taskId = "", childState = "", childTitle = "";
        String childStatus() {
            if ("completed".equals(childState)) return "done";
            return childState.isEmpty() ? work(kind(null)) : childState;
        }
        List<Entry> children() {
            List<Entry> result = new ArrayList<>();
            for (Entry e : members) if (e.child) result.add(e);
            result.sort((a, b) -> Integer.compare(WorkState.childRank(a.childStatus()), WorkState.childRank(b.childStatus())));
            return result;
        }
        String ownerSession = "", ownerTerminal = "", ownerTitle = "", result = "";
        Entry confirmChild;
        int workers;
        String taskDetail() {
            if (child) return ownerTitle.isEmpty() ? "历史子任务" : "属于：" + ownerTitle;
            int total = 0, completed = 0;
            for (Entry e : members) if (e.child) { total++; if ("done".equals(e.childStatus())) completed++; }
            return total == 0 ? "" : completed + "/" + total + " 完成";
        }
        final boolean terminal, live, done;
        /** A terminal of the phone's that runs a conversation through its tool's structured mode (form "chat"): a conversation, shown as one. */
        boolean chat;
        final long at;
        long seenAt;
        final String id, project, title, tool, state, phase, status, host, attached, session;
        String said = "";       // one line of what a running terminal last said; changes often and is left out of signatures
        /**
         * A conversation that a program on the computer has open, of which its tool tells (the relay's `reach`): it
         * is at work there like a terminal, and stands among the tasks by how it stands. canSay: a message can be left for it.
         */
        boolean reached, canSay, canTakeover, canAnswer;
        String endWay;          // null for older computers without per-action capabilities
        String askId = "", askText = "", answerWay = "";
        /** Collaboration task parent card fields (`device.team_cards`), and child membership (`team`). */
        boolean team, teamConfirm;
        String teamId = "", teamMode = "", teamPhase = "", teamNote = "";
        int teamWaiting;
        final List<String> teamTools = new ArrayList<>(), teamAwaited = new ArrayList<>();
        final Map<String, String> teamModels = new LinkedHashMap<>();
        /** Whether this entry matches a tool filter ("" for any). */
        boolean matchesTool(String filterTool) {
            if (filterTool == null || filterTool.isEmpty()) return true;
            return team ? teamTools.contains(filterTool) : filterTool.equals(displayTool());
        }
        static Entry teamCard(String id, String dir, String goal, String mode, String state, String phase,
                              String note, long updated, boolean confirm, List<String> tools,
                              Map<String, String> models, List<String> awaited) {
            long updatedMs = updated > 0 && updated < 10_000_000_000L ? updated * 1000L : updated;
            String primaryTool = tools == null || tools.isEmpty() ? "" : tools.get(0);
            String status = WorkState.team(state, phase, "", confirm, false, 0);
            boolean active = !"done".equals(status) && !"failed".equals(status);
            Entry e = new Entry(false, id == null ? "" : id, dir == null ? "" : dir, goal == null ? "" : goal,
                primaryTool, state == null ? "" : state, phase == null ? "" : phase, "", active, "", "", "", false, updatedMs);
            e.team = true;
            e.shortTitle = WorkState.title(goal);
            e.teamMode = mode == null ? "" : mode;
            e.teamPhase = phase == null ? "" : phase;
            e.teamNote = note == null ? "" : note;
            e.teamConfirm = confirm;
            e.said = e.teamNote;
            e.used = updatedMs;
            if (tools != null) e.teamTools.addAll(tools);
            if (models != null) e.teamModels.putAll(models);
            if (awaited != null) e.teamAwaited.addAll(awaited);
            return e;
        }
        boolean canEnd(boolean supported) {
            if (team) return false;
            return terminal ? running() : supported && live && attached.isEmpty() && (endWay == null ? canTakeover : "process".equals(endWay));
        }
        /**
         * Whether a conversation that a program on the computer holds is in use now (the computer says: at work, asking,
         * in a window of its own, or used a moment ago). A desktop app keeps every conversation it has loaded held; one
         * that is held and not in use is opened but idle. A computer that does not say takes every held one for one in use.
         */
        boolean now = true;
        String origin = "";     // where a conversation on the computer runs, as the computer says it: "Codex 桌面版", "命令行", "VS Code"
        String kind = "";       // by what it is used, as the computer says it: "终端", "Codex 桌面版", "Claude 桌面版", "编辑器"; "" where it does not say
        long used;              // latest terminal phase change or saved conversation update; 0 when not known
        /** The folder of a conversation that is open where there is no project, or of the terminal that took it on (the project is then ""). */
        String folder = "";
        /** What the owner said of the conversation, kept by the computer: it stands first, or is left out of the lists. */
        boolean pinned, hidden;
        String organizedTitle = "", originalTitle = "", organizeSummary = "";
        List<String> organizeTags = Collections.emptyList();
        boolean followUp;
        boolean apart() { return project.isEmpty() && !folder.isEmpty(); }
        /** Where it is, in a word: its project, or the name of the folder it is open in. */
        String place() {
            if (!project.isEmpty() || folder.isEmpty()) return project;
            String path = folder.replaceAll("[\\\\/]+$", "");
            int cut = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
            return cut >= 0 && cut < path.length() - 1 ? path.substring(cut + 1) : path;
        }
        /**
         * Where it runs: "term" (a terminal: one of the phone's, or a command line on the computer) or "app" (a desktop
         * app, an editor). One that no program has open is told by what started it; "" where the computer does not say.
         */
        String source() {
            if (team) return "app";
            if (terminal) return chat ? "app" : "term";
            // the computer says by what it is used (a command line inside an editor's terminal is a terminal's)
            if (!live || !kind.isEmpty()) return sourceOfKind(kind);
            return origin.contains("桌面版") || origin.contains("后台服务") || "shared".equals(host) || (!origin.isEmpty() && !"命令行".equals(origin) && !"电脑独立终端".equals(origin)) ? "app" : "term";
        }
        /** The conversation a mark is kept of: a terminal's own, or the saved one itself; "" for a terminal without one. */
        String conversation() { return team ? "" : terminal ? session : id; }
        Entry(boolean terminal, String id, String project, String title, String tool, String state,
              String phase, String status, boolean live, String host, String attached, String session) {
            this(terminal, id, project, title, tool, state, phase, status, live, host, attached, session, false, 0);
        }
        /** done: the terminal finished a piece of work before it went idle; at: when its phase last changed. */
        Entry(boolean terminal, String id, String project, String title, String tool, String state,
              String phase, String status, boolean live, String host, String attached, String session, boolean done, long at) {
            this.terminal = terminal; this.id = id; this.project = project; this.title = title;
            this.tool = tool; this.state = state; this.phase = phase; this.status = status;
            this.live = live; this.host = host; this.attached = attached; this.session = session;
            this.done = done; this.at = at;
        }
        boolean running() {
            if (team) return "waiting".equals(work(null)) || "running".equals(work(null));
            return terminal ? "running".equals(state) || "starting".equals(state) : live && now && ("cli".equals(host) || reached);
        }
        boolean open() {
            if (confirmChild != null || workers > 0) return true;
            if (team) return running() || !archived && "paused".equals(work(null));
            return terminal ? running() : live;
        }
        /**
         * A phone terminal is confirm, done, busy, starting, idle or ended; a saved conversation is pc-busy, pc-idle,
         * held (a program has it and nobody is at it), locked, remote, unknown or history, and one whose tool tells of it is confirm, waiting (it has stopped and
         * waits for a message from the phone), busy or stopped. seen maps a terminal to the phase change the user has already looked at:
         * finished work is "done" until then, as in the pages.
         */
        static final long DONE_MAX_AGE_MS = 24L * 60 * 60 * 1000;
        String kind(Map<String, Long> seen) {
            return kind(seen, System.currentTimeMillis());
        }
        String kind(Map<String, Long> seen, long now) {
            if (confirmChild != null) return "confirm";
            if (workers > 0 && !"confirm".equals(phase) && !"confirm".equals(status)) return "busy";
            if (team) {
                String status = work(null);
                if ("waiting".equals(status)) return "choose".equals(state) ? "team-choose" : "confirm";
                return teamKind("done".equals(status) && "stopped".equals(state) ? state : status, teamPhase, false);
            }
            if (!terminal) {
                if (!live) return "history";
                if (!this.now) return "held";
                if (reached) return "confirm".equals(status) ? "confirm" : "waiting".equals(status) ? "waiting" : "busy".equals(status) ? "busy" : "stopped";
                if ("shared".equals(host)) return "locked";
                if ("remote".equals(host)) return "remote";
                if (!"cli".equals(host)) return "unknown";
                if ("confirm".equals(status) || "waiting".equals(status)) return status;
                return "busy".equals(status) ? "pc-busy" : "pc-idle";
            }
            if ("starting".equals(state)) return "starting";
            if (!running()) return "failed".equals(phase) ? "failed" : "ended";
            String value = phase.isEmpty() ? ("busy".equals(status) ? "busy" : "idle") : phase;
            if ("confirm".equals(value) || "busy".equals(value) || "starting".equals(value)) return value;
            boolean finished = done || "done".equals(value);
            if (!finished) return "idle";
            Long looked = seen == null ? null : seen.get(id);
            long ack = Math.max(looked == null ? 0L : looked, seenAt);
            boolean fresh = at <= 1_000_000_000_000L || now <= 0L || (now - at) <= DONE_MAX_AGE_MS;
            boolean unread = fresh && (at > 0L ? ack < at : ack <= 0L);
            return unread ? "done" : "idle";
        }
        String label() { return AggregateSessions.label(kind(null)); }
        int rank() { return AggregateSessions.rank(kind(null)); }
        /** What the computer calls its plain terminal ("PowerShell", "bash"); empty from a computer that does not say. */
        String shell = "";
        /** Display tool identity: legacy-relay agy fallback runs inside a renamed PowerShell terminal. */
        String displayTool() {
            if (terminal && "shell".equals(tool) && (title.startsWith("Antigravity CLI") || title.equals("agy") || title.startsWith("agy ·"))) return "agy";
            return tool;
        }
        String toolName() { String shown = displayTool(); return "shell".equals(shown) ? (shell.isEmpty() ? "PowerShell" : shell) : AggregateSessions.toolName(shown); }
        String shownTitle() { return team ? shortTitle : !organizedTitle.isEmpty() ? organizedTitle : title.isEmpty() ? (team ? "协作任务" : toolName()) : title; }
    }
    static String teamModeLabel(String mode) {
        if ("lead".equals(mode)) return "分工协作";
        if ("compare".equals(mode)) return "比稿";
        if ("panel".equals(mode)) return "会审";
        return "写审";
    }
    static String teamWho(Entry entry) {
        StringBuilder sb = new StringBuilder("协作 · ").append(teamModeLabel(entry.teamMode));
        if (!entry.teamTools.isEmpty()) {
            sb.append(" · ");
            if ("review".equals(entry.teamMode) && entry.teamTools.size() >= 2) {
                sb.append(toolName(entry.teamTools.get(0))).append(" 写 · ").append(toolName(entry.teamTools.get(1))).append(" 审");
            } else if ("compare".equals(entry.teamMode)) {
                for (int i = 0; i < entry.teamTools.size(); i++) {
                    if (i > 0) sb.append(" vs ");
                    sb.append(toolName(entry.teamTools.get(i)));
                }
            } else {
                sb.append(toolName(entry.teamTools.get(0)));
                if (entry.teamTools.size() > 1) {
                    sb.append("panel".equals(entry.teamMode) ? " 主笔 · 审查 " : " 带 ");
                    for (int i = 1; i < entry.teamTools.size(); i++) {
                        if (i > 1) sb.append("、");
                        sb.append(toolName(entry.teamTools.get(i)));
                    }
                }
            }
        }
        return sb.toString();
    }
    static String teamKind(String state, String phase, boolean confirm) {
        if (confirm) return "confirm";
        switch (state) {
            case "choose": return "team-choose";
            case "paused": return "team-paused";
            case "stopped": return "team-stopped";
            case "failed": return "team-failed";
            case "running":
                if ("decision".equals(phase)) return "team-decision";
                if ("verify".equals(phase)) return "team-verify";
                if ("discuss".equals(phase)) return "team-discuss";
                return "team-running";
            default: return "team-done";
        }
    }
    static String label(String kind) {
        switch (kind) {
            case "confirm": return "等你确认";
            case "team-choose": return "待选方案";
            case "team-decision": return "领队处理中";
            case "team-verify": return "领队验收";
            case "team-discuss": return "讨论方案";
            case "team-running": return "进行中";
            case "team-paused": return "已暂停";
            case "team-done": return "已完成";
            case "team-stopped": return "已停止";
            case "team-failed": return "没有开始";
            case "done": return "已完成";
            case "waiting": return "等你的消息";
            case "stopped": return "已停下";
            case "busy": return "正在执行";
            case "starting": return "正在启动";
            case "idle": return "等待输入";
            case "ended": return "已结束";
            case "pc-busy": return "电脑上正在执行";
            case "pc-idle": return "电脑上打开着";
            case "held": return "电脑上闲置";
            case "locked": return "被电脑上的应用占用";
            case "remote": return "被另一个远程终端占用";
            case "unknown": return "被电脑上的程序占用";
            default: return "历史对话";
        }
    }
    /** What needs the user comes first, in the order the pages use. */
    static int rank(String kind) {
        if ("confirm".equals(kind) || "team-choose".equals(kind)) return 0;
        if ("busy".equals(kind) || activeTeam(kind)) return 1;
        if ("starting".equals(kind)) return 2;
        if ("waiting".equals(kind)) return 3;
        if ("done".equals(kind)) return 4;
        if ("idle".equals(kind) || "team-paused".equals(kind)) return 5;
        if ("stopped".equals(kind)) return 6;
        if ("pc-busy".equals(kind)) return 7;
        if ("pc-idle".equals(kind)) return 8;
        return 9;
    }
    /** How long ago, in the words the pages use; nothing for a time that is not known. */
    static String ago(long then, long now) {
        if (then <= 0) return "";
        long seconds = Math.max(0, (now - then) / 1000);
        return seconds < 90 ? "刚刚" : seconds < 3600 ? Math.round(seconds / 60.0) + " 分钟前" : seconds < 86400 ? Math.round(seconds / 3600.0) + " 小时前" : Math.round(seconds / 86400.0) + " 天前";
    }
    static String sourceLabel(String source) { return "term".equals(source) ? "终端" : "app".equals(source) ? "应用" : ""; }
    /** Every word the computer has for what uses a folder or a conversation is an app's, but the terminal's. */
    static String sourceOfKind(String kind) { return kind == null || kind.isEmpty() ? "" : "终端".equals(kind) ? "term" : "app"; }
    /** By what a thing runs and where it is, in the words of a card: "手机终端 · thesis", "Codex 桌面版 · notes（未加入项目）". */
    static String where(Entry entry) {
        if (entry.team) {
            String who = teamWho(entry);
            String place = entry.place();
            return place.isEmpty() ? who : who + " · " + place;
        }
        String runs = location(entry);
        String place = entry.place() + (entry.apart() ? "（未加入项目）" : "");
        return runs.isEmpty() ? place : place.isEmpty() ? runs : runs + " · " + place;
    }
    static String location(Entry entry) {
        if (entry.team) return teamWho(entry);
        // a terminal of the phone's; the program that has a conversation open (and whether it is an editor's terminal);
        // for one that is only saved, by what it was started
        return entry.terminal ? (entry.running() ? (entry.chat ? "手机对话" : "手机终端") : "")
            : !entry.live ? entry.kind
            : "电脑独立终端".equals(entry.origin) ? ""
            : entry.origin + ("终端".equals(entry.kind) && !entry.origin.isEmpty() && !"命令行".equals(entry.origin) && !entry.origin.contains("桌面版") ? " 的终端" : "");
    }

    /** An entry on one of the computers, as the workbench lists it, and how it stands (kind). */
    static final class Thing {
        final String url, computer, kind;
        final Entry entry;
        Thing(String url, String computer, Entry entry, String kind) { this.url = url; this.computer = computer; this.entry = entry; this.kind = kind; }
        boolean offline;
        String work() { return offline && "running".equals(entry.work(kind)) ? null : entry.work(kind); }
        boolean running() { return !offline && entry.running(); }
        /** The title is indexed separately so title matches can be listed first. */
        String searchDetails() {
            StringBuilder sb = new StringBuilder(128);
            if (entry.team) {
                sb.append(entry.title).append('\n').append(entry.place()).append("\n协作任务\n")
                  .append(teamModeLabel(entry.teamMode)).append('\n').append(entry.teamNote);
                for (String t : entry.teamTools) sb.append('\n').append(toolName(t)).append('\n').append(t);
                for (String m : entry.teamModels.values()) sb.append('\n').append(m);
            } else {
                sb.append(entry.taskDetail()).append('\n').append(entry.result).append('\n').append(entry.project).append('\n').append(entry.folder).append('\n').append(entry.said)
                  .append('\n').append(entry.toolName()).append('\n').append(entry.origin).append('\n').append(entry.kind)
                  .append('\n').append(entry.organizeSummary);
                for (String tag : entry.organizeTags) sb.append('\n').append(tag);
                if (entry.terminal && entry.running()) sb.append(entry.chat ? "\n手机对话" : "\n手机终端");
                if (entry.apart()) sb.append("\n未加入项目");
                if (entry.pinned) sb.append("\n置顶");
                if (entry.hidden) sb.append("\n已隐藏");
            }
            return sb.append('\n').append(computer).append('\n').append(label(kind)).append('\n')
                .append(sourceLabel(entry.source())).toString().toLowerCase(java.util.Locale.ROOT);
        }
    }
    static boolean needs(String kind) { return "confirm".equals(kind) || "team-choose".equals(kind); }
    static boolean activeTeam(String kind) {
        return "team-running".equals(kind) || "team-decision".equals(kind) || "team-verify".equals(kind) || "team-discuss".equals(kind);
    }
    static boolean working(String kind) { return "busy".equals(kind) || "starting".equals(kind) || "pc-busy".equals(kind) || activeTeam(kind); }
    static boolean isPast(String kind) { return "ended".equals(kind) || "history".equals(kind) || "team-done".equals(kind) || "team-stopped".equals(kind) || "team-failed".equals(kind); }
    static int compareOpened(Entry a, Entry b) {
        return a.pinned != b.pinned ? (a.pinned ? -1 : 1)
            : a.terminal != b.terminal ? (a.terminal ? 1 : -1) : Long.compare(recent(b), recent(a));
    }
    /**
     * The workbench's lists, by what needs the owner: what waits for an answer, what is pinned, what is at work, what
     * was used lately. A conversation that is open but waiting for input belongs in opened; with words to search for there is one list instead (found): everything that has all of them,
     * what is hidden too. tool and source narrow every list ("" for any).
     */
    static final class Board {
        final List<Thing> needs = new ArrayList<>(), replies = new ArrayList<>(), unseen = new ArrayList<>(), pinned = new ArrayList<>(), active = new ArrayList<>(), opened = new ArrayList<>(), recent = new ArrayList<>(), found = new ArrayList<>();
        private final String[] words;
        boolean searched;
        final List<Thing> orphans = new ArrayList<>(), archived = new ArrayList<>(), paused = new ArrayList<>(), failed = new ArrayList<>(), offline = new ArrayList<>();
        final WorkState.Counts counts = new WorkState.Counts();
        // Saved history still indexes finished teams. The phone presents them once in 已完成.
        void groupHistory() {
            for (java.util.Iterator<Thing> it = recent.iterator(); it.hasNext();) {
                Thing t = it.next();
                if ("done".equals(t.work())) { unseen.add(t); it.remove(); }
            }
        }
        Board(String[] words) { this.words = words; searched = words.length > 0; }
        int followCount;
        final Set<String> tools = new java.util.LinkedHashSet<>(), sources = new java.util.LinkedHashSet<>();     // what there is to tell apart by, before narrowing

        int pendingCount() { return needs.size() + replies.size() + unseen.size(); }

        Thing nextPending() {
            if (!needs.isEmpty()) return needs.get(0);
            if (!replies.isEmpty()) return replies.get(0);
            return unseen.isEmpty() ? null : unseen.get(0);
        }

        int lastPage(int size) { return Math.max(0, found.size() - 1) / size; }
        List<Thing> page(int page, int size) {
            int start = Math.max(0, Math.min(page, lastPage(size))) * size;
            return found.subList(start, Math.min(start + size, found.size()));
        }

        /** Explain a match in a secondary field. Live cards already show their latest message. */
        String preview(Entry entry) {
            if (words.length == 0) return entry.organizeSummary;
            List<String> topics = new ArrayList<>();
            for (String tag : entry.organizeTags) if (mentions(tag)) topics.add(tag);
            if (!topics.isEmpty()) return "主题 · " + String.join("、", topics);
            if (mentions(entry.organizeSummary)) return entry.organizeSummary;
            if (!entry.team && !entry.terminal && !entry.reached && mentions(entry.said)) return entry.said;
            if (mentions(entry.originalTitle) && !entry.originalTitle.equals(entry.shownTitle())) return "原标题 · " + entry.originalTitle;
            if (mentions(entry.folder)) return entry.folder;
            return entry.organizeSummary;
        }

        private boolean mentions(String text) {
            if (text.isEmpty()) return false;
            String lower = text.toLowerCase(java.util.Locale.ROOT);
            for (String word : words) if (lower.contains(word)) return true;
            return false;
        }
    }
    static Board board(List<Thing> things, String query, String tool, String source) {
        return board(things, query, tool, source, false);
    }
    static Board board(List<Thing> things, String query, String tool, String source, boolean followOnly) {
        return new BoardIndex(things).filter(query, tool, source, followOnly);
    }

    /** One index per inventory. Typing and changing filters reuse it until the next computer update. */
    static final class BoardIndex {
        private final List<Thing> entries = new ArrayList<>();
        private final List<String> tools = new ArrayList<>(), sources = new ArrayList<>();
        private final Comparator<Thing> lately = (a, b) -> Long.compare(recent(b.entry), recent(a.entry));
        private final Comparator<Thing> standing = Comparator.comparingInt((Thing t) -> rank(t.kind)).thenComparing(lately);
        private final Comparator<Thing> open = (a, b) -> a.entry.open() != b.entry.open()
            ? (a.entry.open() ? -1 : 1) : a.entry.open() ? standing.compare(a, b) : lately.compare(a, b);
        private final Comparator<Thing> pinnedFirst = Comparator.comparing((Thing t) -> !t.entry.pinned).thenComparing(standing);
        private List<Thing> ordered;
        private String[] titles, details;

        BoardIndex(List<Thing> things) {
            Set<String> ended = new HashSet<>(), available = new HashSet<>(), origins = new HashSet<>();
            for (Thing thing : things) {
                Entry entry = thing.entry;
                if (entry.terminal && !entry.running() && !entry.session.isEmpty())
                    ended.add(thing.url + '\n' + entry.tool + '\n' + entry.session);
                if (entry.team) available.addAll(entry.teamTools);
                else available.add(entry.displayTool());
                origins.add(entry.source());
            }
            for (String name : new String[]{"claude", "codex", "agy", "opencode", "qoder", "cline", "pi", "omp", "shell"})
                if (available.contains(name)) tools.add(name);
            for (String name : new String[]{"term", "app"}) if (origins.contains(name)) sources.add(name);
            Set<String> unique = new HashSet<>();
            // Only a saved conversation on this same computer can replace its ended terminal.
            for (Thing thing : things) {
                Entry entry = thing.entry;
                if (!entry.terminal && !entry.team) ended.remove(thing.url + '\n' + entry.tool + '\n' + entry.id);
            }
            for (Thing thing : things) {
                Entry entry = thing.entry;
                if (entry.terminal && !entry.running() && !entry.session.isEmpty()
                    && !ended.contains(thing.url + '\n' + entry.tool + '\n' + entry.session)) continue;
                String type = entry.robot ? "robot" : entry.team ? "team" : entry.terminal ? "terminal" : entry.tool;
                if (unique.add(thing.url + '\n' + type + '\n' + entry.id)) entries.add(thing);
            }
        }

        Board filter(String query, String tool, String source, boolean followOnly) {
            String text = query.trim().toLowerCase(java.util.Locale.ROOT);
            String[] words = text.isEmpty() ? new String[0] : text.split("\\s+");
            Board board = new Board(words);
            board.tools.addAll(tools);
            board.sources.addAll(sources);
            if (followOnly) board.searched = true;
            if (board.searched && ordered == null) {
                ordered = new ArrayList<>(entries);
                ordered.sort(open);
                titles = new String[ordered.size()];
                details = new String[ordered.size()];
            }
            List<Thing> secondary = new ArrayList<>();
            List<Thing> items = board.searched ? ordered : entries;
            for (int i = 0; i < items.size(); ++i) {
                Thing thing = items.get(i);
                Entry entry = thing.entry;
                if (!entry.matchesTool(tool) || !source.isEmpty() && !source.equals(entry.source())) continue;
                if (entry.child && words.length == 0) {
                    if (entry.ownerTitle.isEmpty() && !entry.hidden) board.orphans.add(thing);
                    continue;
                }
                String work = thing.work();
                if (!entry.child && !entry.hidden) board.counts.add(work, entry.archived);
                if (WorkState.shelved(work, entry.archived)) { board.archived.add(thing); continue; }
                if (entry.followUp) board.followCount++;
                else if (followOnly) continue;
                if (board.searched) {
                    if (words.length == 0) {
                        board.found.add(thing);
                        continue;
                    }
                    if (titles[i] == null) {
                        String title = entry.shownTitle();
                        if (!entry.originalTitle.isEmpty()) title += '\n' + entry.originalTitle;
                        titles[i] = title.toLowerCase(java.util.Locale.ROOT);
                    }
                    boolean titleOnly = true, match = true;
                    for (String word : words) {
                        if (titles[i].contains(word)) continue;
                        titleOnly = false;
                        if (details[i] == null) details[i] = thing.searchDetails();
                        if (!details[i].contains(word)) { match = false; break; }
                    }
                    if (match) (titleOnly ? board.found : secondary).add(thing);
                } else if ("waiting".equals(thing.work())) board.needs.add(thing);
                else if (thing.offline) board.offline.add(thing);
                else if ("paused".equals(thing.work())) board.paused.add(thing);
                else if ("failed".equals(thing.work())) board.failed.add(thing);
                else if ("running".equals(thing.work())) board.active.add(thing);
                else if (entry.open() && "waiting".equals(thing.kind)) board.replies.add(thing);
                else if (entry.open() && "done".equals(thing.work())) board.unseen.add(thing);
                else if (entry.open()) board.opened.add(thing);
                else if (entry.pinned && isPast(thing.kind)) board.pinned.add(thing);
                else if (!entry.hidden && isPast(thing.kind)) board.recent.add(thing);
            }
            if (board.searched) {
                board.found.addAll(secondary);
                return board;
            }
            board.needs.sort(pinnedFirst);
            board.replies.sort(pinnedFirst);
            board.unseen.sort(pinnedFirst);
            board.active.sort(pinnedFirst);
            board.opened.sort((a, b) -> compareOpened(a.entry, b.entry));
            board.pinned.sort(open);
            board.recent.sort(lately);
            return board;
        }

    }

    static final class Project {
        final String name;
        // All open records; the view splits these into confirmation, execution and opened groups.
        final List<Entry> children = new ArrayList<>();
        final List<Entry> active = new ArrayList<>(), ended = new ArrayList<>(), history = new ArrayList<>();
        /** With which tools and where its folder is used: as the computer says of the folder, and by what is in it now. */
        final Set<String> tools = new HashSet<>(), sources = new HashSet<>();
        boolean fixed;          // it stands in the computer's own settings: changed from the phone only where the computer says so
        Project(String name) { this.name = name; }
        /** By what it is used, in the words of the filters: "终端", "应用", "终端 · 应用"; "" where nothing says. */
        String uses() { return (sources.contains("term") ? "终端" : "") + (sources.contains("term") && sources.contains("app") ? " · " : "") + (sources.contains("app") ? "应用" : ""); }
        /** What the computer says of the folder: the tools, and by what it is used ("终端", "Codex 桌面版", …). */
        void told(List<String> tools, List<String> kinds) {
            this.tools.addAll(tools);
            for (String kind : kinds) if (!sourceOfKind(kind).isEmpty()) sources.add(sourceOfKind(kind));
        }
        /** Whether it is one of that tool and that source ("" for any). */
        boolean passes(String tool, String source) { return (tool.isEmpty() || tools.contains(tool)) && (source.isEmpty() || sources.contains(source)); }
    }
    static List<Project> projects(List<String> folders, List<Entry> entries) {
        LinkedHashMap<String, Project> groups = new LinkedHashMap<>();
        for (String name : folders) if (!name.isEmpty() && !groups.containsKey(name)) groups.put(name, new Project(name));
        LinkedHashMap<String, Entry> teamCards = new LinkedHashMap<>();
        for (Entry entry : entries) if (entry.team && !entry.id.isEmpty() && !teamCards.containsKey(entry.id)) teamCards.put(entry.id, entry);
        Map<String, Entry> membership = new LinkedHashMap<>();
        for (Entry parent : teamCards.values()) {
            parent.members.clear();
            for (String key : parent.roles.keySet()) membership.put(key, parent);
        }
        for (Entry e : entries) if (!e.team && teamCards.containsKey(e.teamId)) {
            Entry parent = teamCards.get(e.teamId);
            if (!e.conversation().isEmpty()) membership.put(e.tool + ":" + e.conversation(), parent);
            if (e.terminal) membership.put(e.id, parent);
        }
        Set<String> phoneSessions = new HashSet<>();
        for (Entry e : entries) if (e.terminal && e.running() && !e.session.isEmpty()) phoneSessions.add(e.tool + ":" + e.session);
        Set<Entry> nested = new HashSet<>();
        Map<Entry, Set<String>> childKeys = new HashMap<>();
        for (Entry e : entries) {
            if (e.team) continue;
            String key = e.tool + ":" + e.conversation();
            Entry parent = teamCards.get(e.teamId);
            if (parent == null) parent = membership.get(key);
            if (parent == null && e.terminal) parent = membership.get(e.id);
            if (parent == null) parent = membership.get(e.ownerSession);
            if (parent == null) parent = membership.get(e.ownerTerminal);
            if (parent == null) continue;
            nested.add(e);
            if (e.open() && "waiting".equals(e.work(e.kind(null)))) parent.teamConfirm = true;
            if (!e.terminal && phoneSessions.contains(key)) continue;
            e.role = parent.roles.getOrDefault(key, parent.roles.getOrDefault(e.id, e.child ? "子任务" : "成员"));
            Set<String> seenChildren = childKeys.computeIfAbsent(parent, ignored -> new HashSet<>());
            String childKey = e.child && !e.taskId.isEmpty() ? "task:" + e.taskId : e.tool + ":" + e.conversation();
            if (seenChildren.add(childKey)) parent.members.add(e);
            if (e.child && "waiting".equals(e.childStatus())) parent.teamConfirm = true;
        }
        Map<String, Entry> owners = new LinkedHashMap<>();
        Set<String> saved = new HashSet<>();
        for (Entry entry : entries) {
            if (entry.team || entry.child || nested.contains(entry)) continue;
            entry.members.clear();
            entry.confirmChild = null;
            entry.workers = 0;
            if (entry.terminal) owners.put(entry.id, entry);
            String ref = entry.tool + ":" + entry.conversation();
            if (!entry.conversation().isEmpty() && (entry.running() || !owners.containsKey(ref) || !entry.terminal && !owners.get(ref).running())) owners.put(ref, entry);
        }
        for (Entry e : entries) if (e.child && !e.terminal) saved.add(e.tool + ":" + e.id);
        Project apart = new Project("");
        for (Entry e : entries) {
            if (!e.child || nested.contains(e)) continue;
            String ref = e.tool + ":" + e.conversation();
            if (e.terminal ? !e.running() && saved.contains(ref) : phoneSessions.contains(ref)) continue;
            Entry parent = owners.get(e.ownerSession);
            if (parent == null) parent = owners.get(e.ownerTerminal);
            e.ownerTitle = parent == null || parent.hidden ? "" : parent.shownTitle();
            if (!e.ownerTitle.isEmpty()) {
                Set<String> seenChildren = childKeys.computeIfAbsent(parent, ignored -> new HashSet<>());
                String childKey = !e.taskId.isEmpty() ? "task:" + e.taskId : e.tool + ":" + e.conversation();
                if (seenChildren.add(childKey)) {
                    parent.members.add(e);
                    if ("waiting".equals(e.childStatus())) parent.confirmChild = e;
                    else if ("running".equals(e.childStatus())) parent.workers++;
                }
            }
            Project home = groups.get(e.project);
            (home == null ? apart : home).children.add(e);
        }
        Set<String> addedTeams = new HashSet<>();
        for (Entry entry : entries) {
            if (entry.child || nested.contains(entry)) continue;
            if (entry.team) {
                if (entry.robot && "scheduled".equals(entry.work(null))) continue;
                if (entry.id.isEmpty() || !addedTeams.add(entry.id)) continue;
                Project group = entry.project.isEmpty() ? apart : groups.computeIfAbsent(entry.project, Project::new);
                group.tools.addAll(entry.teamTools);
                group.sources.add("app");
                (entry.open() ? group.active : group.history).add(entry);
                continue;
            }
            // what is open where there is no project stands in a group without a name, the last one
            if (entry.project.isEmpty()) continue;
            if (!groups.containsKey(entry.project)) groups.put(entry.project, new Project(entry.project));
            groups.get(entry.project).tools.add(entry.tool);
            if (!entry.source().isEmpty()) groups.get(entry.project).sources.add(entry.source());
            if (!entry.terminal && (!entry.attached.isEmpty() || phoneSessions.contains(entry.tool + ":" + entry.id))) continue;
            Project group = groups.get(entry.project);
            if (entry.terminal && !entry.open()) group.ended.add(entry);
            else if (entry.open()) group.active.add(entry); else group.history.add(entry);
        }
        for (Entry entry : entries) {
            if (entry.child || nested.contains(entry)) continue;
            if (entry.team) continue;
            if (!entry.apart() || !entry.terminal && (!entry.live || !entry.attached.isEmpty() || phoneSessions.contains(entry.tool + ":" + entry.id))) continue;
            (entry.open() ? apart.active : entry.terminal ? apart.ended : apart.history).add(entry);
        }
        if (!apart.children.isEmpty() || !apart.active.isEmpty() || !apart.ended.isEmpty() || !apart.history.isEmpty()) groups.put("", apart);
        for (Project group : groups.values()) {
            Collections.sort(group.active, (a, b) -> a.pinned != b.pinned ? (a.pinned ? -1 : 1) : Integer.compare(a.rank(), b.rank()));
            Collections.sort(group.ended, (a, b) -> Long.compare(recent(b), recent(a)));
            Collections.sort(group.history, (a, b) -> Long.compare(b.used, a.used));       // stable: without times the order stays as sent
        }
        return new ArrayList<>(groups.values());
    }
    static long recent(Entry entry) { return entry.used > 0 ? entry.used : entry.at; }
    /** How many open tasks need confirmation, are waiting, are executing, and are open in all. */
    static int[] counts(List<Project> projects, Map<String, Long> seen) {
        WorkState.Counts counts = new WorkState.Counts();
        int open = 0;
        for (Project project : projects) for (Entry entry : project.active) {
            counts.add(entry.work(entry.kind(seen)), entry.archived);
            open++;
        }
        return new int[]{counts.waiting, open - counts.waiting - counts.running, counts.running, open};
    }

    static String terminalPath(String id) { return terminalPath(id, false); }
    /** A terminal's page, or a conversation's for one that runs a conversation (web/chat/). */
    static String terminalPath(String id, boolean chat) {
        if (id == null || !id.matches("[a-f0-9]{32}")) throw new IllegalArgumentException("终端编号无效");
        return (chat ? "/chat/?id=" : "/terminal/?id=") + id;
    }
    static String signature(List<Project> projects) { return signature(projects, null); }
    static String signature(List<Project> projects, Map<String, Long> seen) {
        StringBuilder key = new StringBuilder();
        for (Project project : projects) {
            add(key, project.name);
            for (List<Entry> entries : Arrays.asList(project.active, project.ended, project.history)) {
                key.append(entries.size()).append(':');
                for (Entry entry : entries) {
                    add(key, entry.id); add(key, entry.shownTitle()); add(key, entry.tool);
                    add(key, label(entry.kind(seen))); add(key, entry.host); add(key, entry.origin);
                    add(key, entry.folder); add(key, entry.endWay == null ? "legacy" : entry.endWay); key.append(entry.pinned ? 'p' : '-').append(entry.hidden ? 'h' : '-').append(entry.canTakeover ? 'e' : '-');
                    if (entry.team) {
                        key.append('T'); add(key, entry.teamMode); add(key, entry.teamPhase); add(key, entry.teamNote); key.append(entry.teamConfirm ? 'c' : '-');
                        add(key, entry.teamTools.toString()); add(key, entry.teamModels.toString());
                    }
                    if (entries == project.history || entries == project.ended) add(key, ago(recent(entry), System.currentTimeMillis()));
                }
            }
        }
        return key.toString();
    }
    private static void add(StringBuilder key, String value) { key.append(value.length()).append(':').append(value); }
}

