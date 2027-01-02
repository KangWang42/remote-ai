package io.github.kangwang42.remotecli;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Queue;
import java.util.Set;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;

/**
 * Putting work away: archiving, deleting, and trying a failed piece again, as web/ui/tidy.js does on the pages. What is
 * pressed leaves the list at once and is sent after a few seconds, so that it can be undone.
 */
final class Tidy {
    private static final long UNDO_MS = 6000;
    private static final String AGAIN = "上次没有完成。请先看清停在哪里，再接着做完，并写清这次的结果。";
    private interface Act { void run(AggregateSessions.Thing task) throws Exception; }
    private final class Batch {
        final List<AggregateSessions.Thing> list; final String word; final Act act;
        final Runnable due = () -> flush();
        Batch(List<AggregateSessions.Thing> list, String word, Act act) { this.list = list; this.word = word; this.act = act; }
    }
    private final MainActivity activity;
    private final Workbench bench;
    private final Runnable changed;
    private final Set<String> gone = new HashSet<>();       // off the lists while they wait or are on their way
    private Batch waiting;

    Tidy(MainActivity activity, Workbench bench, Runnable changed) { this.activity = activity; this.bench = bench; this.changed = changed; }

    static String key(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        String session = entry.conversation();
        return task.url + '\n' + (session.isEmpty() ? "view:" + entry.id : entry.tool + ':' + session);
    }
    boolean hides(AggregateSessions.Thing task) { return gone.contains(key(task)); }

    /** Why it cannot be closed or deleted, or nothing. */
    static String noArchive(AggregateSessions.Thing task) {
        if (task.entry.robot) return "自动任务请在它的设置里停用";
        return "";
    }
    static String noRemove(AggregateSessions.Thing task) {
        AggregateSessions.Entry entry = task.entry;
        if (entry.robot) return "自动任务请在它的设置里删除";
        if (!entry.team && !entry.terminal && entry.live) return "电脑上还开着，请先在电脑上关闭";
        return !entry.team && entry.conversation().isEmpty() && !entry.running() ? "没有可删除的记录" : "";
    }

    void archive(List<AggregateSessions.Thing> all) {
        List<AggregateSessions.Thing> can = new ArrayList<>();
        for (AggregateSessions.Thing task : all) if (!task.offline && !task.archived() && noArchive(task).isEmpty()) can.add(task);
        begin(can, all, "关闭", task -> {
            AggregateSessions.Entry entry = task.entry;
            if (entry.team) {
                if ("running".equals(task.work()) || "waiting".equals(task.work()))
                    try { bench.send(task.url, "/api/work", new JSONObject().put("action", "team_stop").put("team", entry.id)); } catch (Exception stopped) { /* already ended */ }
                bench.send(task.url, "/api/work", new JSONObject().put("action", "team_archive").put("team", entry.id).put("on", true));
                return;
            }
            if (entry.terminal && entry.running()) bench.closeTerminal(task.url, entry.id);
            if (!entry.conversation().isEmpty()) closed(task, new JSONObject().put("action", "mark").put("session", entry.conversation()).put("hidden", true).put("pinned", false));
        });
    }
    void remove(List<AggregateSessions.Thing> all) { remove(all, () -> {}); }
    /** `gone`: run when the owner has said yes. */
    void remove(List<AggregateSessions.Thing> all, Runnable gone) {
        List<AggregateSessions.Thing> can = new ArrayList<>();
        int busy = 0;
        for (AggregateSessions.Thing task : all) if (!task.offline && noRemove(task).isEmpty()) { can.add(task); if ("running".equals(task.work())) busy++; }
        if (can.isEmpty()) { activity.snack(all.size() == 1 && !noRemove(all.get(0)).isEmpty() ? noRemove(all.get(0)) : "没有可以删除的项目", null, 3200); return; }
        activity.kit.confirmSheet(can.size() == 1 ? "删除「" + can.get(0).entry.shownTitle() + "」？" : "删除 " + can.size() + " 项？",
            (busy > 0 ? "其中 " + busy + " 项还在进行，会先停止。" : "") + "只删除任务和对话记录，项目里的文件不受影响。", "删除", true, () -> { gone.run(); begin(can, all, "删除", task -> {
                AggregateSessions.Entry entry = task.entry;
                if (entry.team) {
                    if ("running".equals(task.work()) || "waiting".equals(task.work()))
                        try { bench.send(task.url, "/api/work", new JSONObject().put("action", "team_stop").put("team", entry.id)); } catch (Exception stopped) { /* it had ended */ }
                    bench.send(task.url, "/api/work", new JSONObject().put("action", "team_remove").put("team", entry.id));
                    return;
                }
                if (entry.terminal && entry.running()) bench.closeTerminal(task.url, entry.id);
                if (!entry.conversation().isEmpty()) closed(task, new JSONObject().put("action", "delete").put("session", entry.conversation()));
            }); });
    }
    /** A conversation that was just closed is let go of by the computer a moment later. */
    private void closed(AggregateSessions.Thing task, JSONObject op) throws Exception {
        for (int n = 0; ; n++) {
            try { bench.send(task.url, "/api/conversation", op); return; }
            catch (Exception error) {
                String said = String.valueOf(error.getMessage());
                if (n >= 7 || !said.contains("开着") && !said.contains("没有找到")) throw error;
                Thread.sleep(1500);
            }
        }
    }
    void restore(AggregateSessions.Thing task) {
        now("已重新打开", () -> bench.send(task.url, task.entry.team ? "/api/work" : "/api/conversation", task.entry.team
            ? new JSONObject().put("action", "team_archive").put("team", task.entry.id).put("on", false)
            : new JSONObject().put("action", "mark").put("session", task.entry.conversation()).put("hidden", false)));
    }
    /** Tried again by the AI that had it, or given to another `tool`. */
    void retry(AggregateSessions.Thing team, AggregateSessions.Entry piece, String tool) {
        now(tool.isEmpty() ? "已重试" : "已交给 " + AggregateSessions.toolName(tool), () -> bench.send(team.url, "/api/work", tool.isEmpty() && !piece.conversation().isEmpty()
            ? new JSONObject().put("action", "team_say").put("team", team.entry.id).put("target", piece.taskId).put("text", AGAIN)
            : new JSONObject().put("action", "team_swap").put("team", team.entry.id).put("role", piece.taskId).put("tool", tool.isEmpty() ? piece.tool : tool)));
    }
    interface Work { void run() throws Exception; }
    void now(String done, Work work) {
        activity.net.execute(() -> {
            String said = done;
            try { work.run(); } catch (Exception error) { said = error.getMessage() == null ? "没有完成，请稍后重试" : error.getMessage(); }
            final String message = said;
            activity.runOnUiThread(() -> { activity.snack(message, null, 3200); bench.refreshSoon(); });
        });
    }

    private void begin(List<AggregateSessions.Thing> list, List<AggregateSessions.Thing> asked, String word, Act act) {
        if (list.isEmpty()) { activity.snack(asked.size() == 1 && !noArchive(asked.get(0)).isEmpty() ? noArchive(asked.get(0)) : "没有可以" + word + "的项目", null, 3200); return; }
        flush();
        Batch batch = new Batch(list, word, act);
        waiting = batch;
        for (AggregateSessions.Thing task : list) gone.add(key(task));
        activity.ticker.postDelayed(batch.due, UNDO_MS);
        changed.run();
        int left = asked.size() - list.size();
        activity.snack("已" + word + (list.size() == 1 ? "「" + list.get(0).entry.shownTitle() + "」" : " " + list.size() + " 项") + (left > 0 ? "，另有 " + left + " 项不能" + word : ""), () -> {
            if (waiting != batch) return;
            activity.ticker.removeCallbacks(batch.due);
            waiting = null;
            for (AggregateSessions.Thing task : list) gone.remove(key(task));
            changed.run();
        }, UNDO_MS);
    }
    /** Sends what still waits. */
    void flush() {
        Batch batch = waiting;
        if (batch == null) return;
        activity.ticker.removeCallbacks(batch.due);
        waiting = null;
        Queue<AggregateSessions.Thing> rest = new ConcurrentLinkedQueue<>(batch.list);
        Queue<String> failed = new ConcurrentLinkedQueue<>();
        int workers = Math.min(2, batch.list.size());       // (one thread stays free for the lists)
        AtomicInteger left = new AtomicInteger(workers);
        for (int i = 0; i < workers; i++) activity.net.execute(() -> {
            for (AggregateSessions.Thing task; (task = rest.poll()) != null; ) {
                try { batch.act.run(task); }
                catch (Exception error) {
                    String name = key(task);
                    failed.add("「" + task.entry.shownTitle() + "」没有" + batch.word + "：" + (error.getMessage() == null ? "请稍后重试" : error.getMessage()));
                    activity.runOnUiThread(() -> gone.remove(name));
                }
            }
            if (left.decrementAndGet() > 0) return;
            activity.runOnUiThread(() -> {
                if (!failed.isEmpty()) activity.snack(failed.size() == 1 ? failed.peek() : failed.size() + " 项没有" + batch.word + "。" + failed.peek(), null, 5000);
                bench.refreshSoon();
                // the computer's next report no longer has them
                activity.ticker.postDelayed(() -> { for (AggregateSessions.Thing task : batch.list) gone.remove(key(task)); changed.run(); }, 2500);
            });
        });
    }
}
