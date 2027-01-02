package io.github.kangwang42.remotecli;

import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/** Native counterpart of web/ui/work-state.js. No Android dependencies. */
final class WorkState {
    private WorkState() {}

    static String team(String state, String phase, String status, boolean confirm, boolean question, int waiting) {
        if (confirm || question || waiting > 0 || "choose".equals(state)) return "waiting";
        if ("waiting".equals(status) || "running".equals(status) || "paused".equals(status)
                || "failed".equals(status) || "done".equals(status)) return status;
        if ("paused".equals(state)) return "decision".equals(phase) ? "waiting" : "paused";
        return "running".equals(state) || "failed".equals(state) ? state : "done";
    }

    static String robot(String state, String last, boolean on) {
        if ("confirm".equals(state)) return "waiting";
        if ("running".equals(state) || "running".equals(last)) return "running";
        if ("failed".equals(last)) return "failed";
        return on ? "scheduled" : "paused";
    }

    static String chat(String needs, boolean busy, int activeTasks) {
        return chat(needs, busy, activeTasks, null, false);
    }
    static String chat(String needs, boolean busy, int activeTasks, String limit) {
        return chat(needs, busy, activeTasks, limit, false);
    }
    static String chat(String needs, boolean busy, int activeTasks, String limit, boolean open) {
        if ("confirm".equals(needs)) return "waiting";
        if (busy || activeTasks > 0) return "running";
        if ("switching".equals(limit)) return "running";
        if ("waiting".equals(limit) || "paused".equals(limit)) return "paused";
        if ("failed".equals(limit) || "failed".equals(needs)) return "failed";
        return open || "done".equals(needs) ? "done" : null;
    }
    /** Finished within a day and not looked at since: it stands by itself under 刚完成 until it is. In milliseconds. */
    static boolean fresh(String status, long at, long seen, long now) {
        return "done".equals(status) && at > seen && now - at < 86400000L;
    }
    /** What an AI said, for a line of a list: without the marks of its Markdown. */
    static String said(String text) {
        return (text == null ? "" : text)
            .replaceAll("(?m)^[ \\t]*(?:[-*•>]+|#{1,6})[ \\t]+", "")
            .replaceAll("`+|\\*\\*", "")
            .trim();
    }

    static String label(String status) {
        if (status == null) return "";
        switch (status) {
            case "waiting": return "等我拍板";
            case "running": return "运行中";
            case "paused": return "暂停";
            case "failed": return "失败";
            case "done": return "已完成";
            case "scheduled": return "已安排";
            default: return "";
        }
    }

    private static final Pattern PREFIX = Pattern.compile("^(?:【[^】]{0,20}】|目标\\s*[:：]|任务\\s*[:：]|请你?|麻烦|帮我|帮忙|我想要?|现在|目前|看一?下|看看)\\s*");
    private static final Pattern LISTING = Pattern.compile("\\s*(?:存在|有)(?:着)?(?:以下|如下|下面|这些|一些|几个|很多)(?:的)?(?:几个)?(问题|需求|情况).*$");
    private static final Pattern ASIDE = Pattern.compile("\\s+(?=(?:比如|例如|为什么|就是|然后|还有|另外|顺便|\\d{1,2}\\s*[.、．)）]?\\s*[^\\d\\s.%a-z])).*$", Pattern.CASE_INSENSITIVE);
    private static final Pattern NON_WORD = Pattern.compile("[^\\p{L}\\p{N}]+");
    private static String plain(String text) {
        return text == null ? "" : NON_WORD.matcher(text.toLowerCase(Locale.ROOT)).replaceAll("");
    }
    static String title(String goal) {
        String text = (goal == null ? "" : goal).replaceAll("(?s)```.*?```", " ").replaceAll("https?://\\S+", " ").replaceAll("[\\s\\p{Z}\\uFEFF]+", " ").trim();
        while (true) {
            String next = PREFIX.matcher(text).replaceFirst("");
            if (next.isEmpty() || next.equals(text)) break;
            text = next;
        }
        for (Pattern rest : new Pattern[] { LISTING, ASIDE }) {
            String next = rest.matcher(text).replaceFirst(rest == LISTING ? "$1" : "");
            if (plain(next).length() >= 4) text = next;
        }
        for (String clause : text.split("[。！？!?；;\\n]|[，,:：](?=.{6})")) {
            if (plain(clause).length() >= 4) { text = clause.trim(); break; }
        }
        if (text.isEmpty()) return "未命名任务";
        int room = 40, previous = 0;
        for (int end = 0; end < text.length();) {
            int cp = text.codePointAt(end);
            room -= cp < 0x250 ? 1 : 2;
            if (room < 0) return text.substring(0, previous).trim() + "…";
            previous = end;
            end += Character.charCount(cp);
        }
        return text;
    }

    /** The leader's words without the line meant for the program. */
    static String asked(String text) {
        return said((text == null ? "" : text).replaceFirst("(?i)^[\\s*_`#>]*TEAM\\s*[:：]\\s*(?:WAIT|CONTINUE)[ \\t*_`]*\\r?\\n", ""));
    }

    static boolean aged(String status, long atMs, int days, long nowMs) {
        return "done".equals(status) && days > 0 && atMs > 0 && nowMs - atMs >= days * 86400000L;
    }

    private static final class Pairs {
        final Map<String, Integer> values = new HashMap<>();
        int size;
        Pairs(String text) {
            String word = plain(text);
            for (int i = 0; i < word.length();) {
                int next = word.offsetByCodePoints(i, 1);
                if (next == word.length()) break;
                String pair = word.substring(i, word.offsetByCodePoints(next, 1));
                values.put(pair, values.getOrDefault(pair, 0) + 1);
                size++; i = next;
            }
        }
        int shared(Pairs other) {
            int count = 0;
            for (Map.Entry<String, Integer> pair : values.entrySet())
                count += Math.min(pair.getValue(), other.values.getOrDefault(pair.getKey(), 0));
            return count;
        }
    }
    static boolean sameGoal(String one, String other) {
        String a = plain(one), b = plain(other);
        if (a.isEmpty() || b.isEmpty()) return false;
        if (a.equals(b)) return true;
        if (a.codePointCount(0, a.length()) < 12 || b.codePointCount(0, b.length()) < 12) return false;
        Pairs x = new Pairs(a), y = new Pairs(b);
        return 2.0 * x.shared(y) / (x.size + y.size) >= .8;
    }
    static boolean shelved(String status, boolean archived) {
        return archived && !"waiting".equals(status) && !"running".equals(status);
    }
    static int childRank(String state) {
        if ("waiting".equals(state)) return 0;
        if ("failed".equals(state)) return 1;
        if ("running".equals(state)) return 2;
        if ("queued".equals(state)) return 3;
        return "paused".equals(state) ? 4 : 5;
    }
    static final class Counts {
        int waiting, running, paused, failed, done, scheduled, archived;
        void add(String status, boolean archive) {
            if (status == null) return;
            if (shelved(status, archive)) { archived++; return; }
            switch (status) {
                case "waiting": waiting++; break;
                case "running": running++; break;
                case "paused": paused++; break;
                case "failed": failed++; break;
                case "done": done++; break;
                case "scheduled": scheduled++; break;
            }
        }
    }
    static Counts counts(Iterable<AggregateSessions.Thing> items) {
        Counts counts = new Counts();
        for (AggregateSessions.Thing item : items) counts.add(item.work(), item.entry.archived);
        return counts;
    }
}
