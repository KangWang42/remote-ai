package io.github.kangwang42.remotecli;

import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.webkit.CookieManager;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** 我的, and the answers given on a task's card. Each computer uses its own cookie. */
final class AppPages {
    private static final int TINT_AGY = 0xff5536c9;

    private final MainActivity activity;
    private final Kit kit;
    private final Workbench bench;
    private final StatsStore statsStore;
    private final Set<String> acting = new HashSet<>();
    private final Map<String, TextView> deviceSummaries = new HashMap<>();
    private final Map<String, JSONObject> stats = new HashMap<>();
    private final Map<String, Long> statsSavedAt = new HashMap<>();
    private final java.util.Set<String> statsLive = new java.util.HashSet<>();
    private TextView metricPrompts, metricSessions, metricMinutes, deltaPrompts, deltaSessions, deltaMinutes, coverage, streakBadge, chartInspector, weekFooter;
    private StatsCharts.DailyBarsView dailyChart;
    private LinearLayout toolLegend;
    private StatsRollup.Summary currentSummary;
    private int pickedDay = -1;
    private int generation, answered, expected;

    AppPages(MainActivity activity, Kit kit, Workbench bench) {
        this.activity = activity;
        this.kit = kit;
        this.bench = bench;
        this.statsStore = new StatsStore(activity);
    }

    View build() {
        generation++; deviceSummaries.clear(); stats.clear(); statsSavedAt.clear(); statsLive.clear(); answered = 0; quotaMark = ""; pickedDay = -1; currentSummary = null;
        LinearLayout page = kit.page(16);
        final View[] refreshHolder = new View[1];
        View refreshAction = kit.framedIconButton(R.drawable.ic_refresh, "刷新", kit.INK, () -> {
            Motion.spinOnce(refreshHolder[0]);
            bench.refresh();
            if (expected > 0) refresh();
            else activity.appPage("me");
        });
        refreshHolder[0] = refreshAction;
        JSONArray computers = activity.computers();
        expected = computers.length();
        page.addView(kit.head("我的", kit.text("设备连接与个人偏好", 14, kit.MUTED), refreshAction));

        buildMe(page, computers);
        activity.message = kit.text("", 13, kit.MUTED);
        page.addView(activity.message, kit.below(10));
        return page;
    }

    private LinearLayout quotaCard;
    private String quotaMark = "";
    private final java.util.Set<String> expandedQuotas = new java.util.HashSet<>();
    /** The tools' remaining limits, first on 我的: primary pool per tool by default; secondary pools toggle open on tap. */
    void drawQuotas() {
        if (quotaCard == null) return;
        List<QuotaLines.Reading> shown = bench.quotas();
        long nowMs = System.currentTimeMillis();
        long now = nowMs / 1000;
        StringBuilder sig = new StringBuilder();
        sig.append(now / 60).append('|');
        for (QuotaLines.Reading one : shown) {
            sig.append(one.tool).append(':').append(one.at).append(':').append(one.why).append(':')
                .append(one.billingType).append(':').append(one.balance).append(':')
                .append(expandedQuotas.contains(one.tool)).append(';');
            for (QuotaLines.Window w : one.windows) {
                sig.append(w.group).append('/').append(w.name).append('=').append(Math.round(QuotaLines.remaining(w.used))).append('@').append(w.resets).append(',');
            }
        }
        String nextMark = sig.toString();
        if (nextMark.equals(quotaMark)) return;
        quotaMark = nextMark;
        quotaCard.removeAllViews();
        quotaCard.setVisibility(shown.isEmpty() ? View.GONE : View.VISIBLE);
        if (shown.isEmpty()) return;
        LinearLayout head = kit.row();
        head.addView(kit.semibold("剩余额度", 15, kit.INK), new LinearLayout.LayoutParams(0, -2, 1));
        long newest = QuotaLines.newestAt(shown);
        String ago = AggregateSessions.ago(newest, nowMs);
        if (!ago.isEmpty()) head.addView(kit.text(ago + "更新", 12, kit.MUTED));
        quotaCard.addView(head);
        int barIndex = 0;
        for (QuotaLines.Reading one : shown) {
            if ("api".equals(one.billingType)) quotaLine(quotaCard, "Codex · API 余额", one.balance.isEmpty() ? "暂未读到余额" : one.balance, kit.MUTED, -1, -1);
            if ("credits".equals(one.billingType)) quotaLine(quotaCard, "Codex · 额外额度", one.balance, kit.MUTED, -1, -1);
            if (one.windows.isEmpty() && !one.why.isEmpty()) quotaLine(quotaCard, QuotaLines.tool(one.tool), one.why, kit.MUTED, -1, -1);
            for (QuotaLines.Window w : QuotaLines.primary(one)) {
                quotaLine(quotaCard, QuotaLines.label(one.tool, w), QuotaLines.detail(w, now), QuotaLines.high(w) ? kit.BAD : kit.MUTED, w.used, barIndex++);
            }
            List<QuotaLines.Window> extra = QuotaLines.extra(one);
            if (!extra.isEmpty()) {
                boolean open = expandedQuotas.contains(one.tool);
                boolean warn = !open && QuotaLines.anyHigh(extra);
                int pools = QuotaLines.extraPoolCount(extra);
                LinearLayout toggle = kit.row();
                toggle.setPadding(kit.dp(12), kit.dp(9), kit.dp(12), kit.dp(9));
                toggle.setBackground(kit.shape(kit.subSurface(), 0, kit.isPixel() ? 3 : 8));
                toggle.addView(kit.text("其他 " + pools + " 个池子", 12.5f, kit.MUTED), new LinearLayout.LayoutParams(0, -2, 1));
                toggle.addView(kit.semibold((warn ? "余量不足 · " : "") + (open ? "收起 ▴" : "展开 ▾"), 12.5f, warn ? kit.BAD : kit.accentInk()));
                final String toolKey = one.tool;
                kit.press(toggle, () -> {
                    if (expandedQuotas.contains(toolKey)) expandedQuotas.remove(toolKey);
                    else expandedQuotas.add(toolKey);
                    drawQuotas();
                });
                Motion.springPress(toggle, 0.98f);
                LinearLayout.LayoutParams toggleLp = new LinearLayout.LayoutParams(-1, -2);
                toggleLp.topMargin = kit.dp(10);
                quotaCard.addView(toggle, toggleLp);
                if (open) {
                    LinearLayout sub = kit.column();
                    sub.setPadding(kit.dp(12), kit.dp(2), kit.dp(2), kit.dp(2));
                    LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(-1, -2);
                    subLp.topMargin = kit.dp(4);
                    int extraIdx = 0;
                    for (QuotaLines.Window w : extra) {
                        quotaLine(sub, QuotaLines.label(one.tool, w), QuotaLines.detail(w, now), QuotaLines.high(w) ? kit.BAD : kit.MUTED, w.used, extraIdx++);
                    }
                    quotaCard.addView(sub, subLp);
                    Motion.riseIn(sub, kit.dp(6), 0);
                }
            }
        }
    }
    private void quotaLine(LinearLayout host, String label, String detail, int tone, double used, int barIndex) {
        LinearLayout line = kit.row();
        line.setPadding(0, kit.dp(12), 0, 0);
        line.addView(kit.medium(label, 14, kit.INK), new LinearLayout.LayoutParams(0, -2, 1));
        boolean low = used >= 0 && QuotaLines.level(used) == QuotaLines.Level.HIGH;
        if (low) {
            View dot = kit.dot(kit.BAD, 6);
            ((LinearLayout.LayoutParams) dot.getLayoutParams()).rightMargin = kit.dp(5);
            Motion.pulse(dot, 0.32f, 1.25f, 1600);
            line.addView(dot);
            TextView detailView = kit.semibold(detail, 12, tone);
            detailView.setFontFeatureSettings("tnum");
            line.addView(detailView);
        } else {
            TextView detailView = kit.text(detail, 12, tone);
            detailView.setFontFeatureSettings("tnum");
            line.addView(detailView);
        }
        host.addView(line);
        if (used < 0) return;
        LinearLayout track = new LinearLayout(activity);
        track.setBackground(kit.shape(kit.RAISED, 0, kit.isPixel() ? 1 : 3));
        track.setClipToOutline(true);
        QuotaLines.Level level = QuotaLines.level(used);
        int fill = level == QuotaLines.Level.HIGH ? kit.BAD : level == QuotaLines.Level.ELEVATED ? kit.busyDot() : kit.goodDot();
        float share = QuotaLines.barShare(used);
        if (share > 0f) {
            View part = new View(activity);
            part.setBackground(kit.shape(fill, 0, kit.isPixel() ? 1 : 3));
            track.addView(part, new LinearLayout.LayoutParams(0, -1, share));
            Motion.revealBar(part, barIndex);
        }
        if (share < 100f) track.addView(new View(activity), new LinearLayout.LayoutParams(0, -1, 100f - share));
        LinearLayout.LayoutParams bar = new LinearLayout.LayoutParams(-1, kit.dp(5));
        bar.topMargin = kit.dp(6);
        host.addView(track, bar);
    }

    private void buildMe(LinearLayout page, JSONArray computers) {
        int pxPad = kit.isPixel() ? kit.dp(2) : 0;
        quotaCard = kit.cardBox(10);
        quotaCard.setPadding(kit.dp(16), kit.dp(16), kit.dp(16), kit.dp(16) + pxPad);
        Motion.smoothLayout(quotaCard);
        page.addView(quotaCard, kit.below(14));
        drawQuotas();
        if (quotaCard.getVisibility() == View.VISIBLE) Motion.riseIn(quotaCard, kit.dp(10), 0);

        // Upgraded daily work statistics card with cached continuity + 7-day stacked trend chart
        LinearLayout summary = kit.cardBox(10);
        summary.setPadding(kit.dp(16), kit.dp(15), kit.dp(16), kit.dp(14) + pxPad);
        LinearLayout topRow = kit.row();
        topRow.addView(kit.semibold("工作统计", 15.5f, kit.INK));
        streakBadge = kit.semibold("", 11, kit.goodInk());
        streakBadge.setPadding(kit.dp(8), kit.dp(2), kit.dp(8), kit.dp(2));
        streakBadge.setBackground(kit.shape(kit.goodSoft(), 0, 99));
        streakBadge.setVisibility(View.GONE);
        LinearLayout.LayoutParams streakLp = new LinearLayout.LayoutParams(-2, -2);
        streakLp.leftMargin = kit.dp(8);
        topRow.addView(streakBadge, streakLp);
        topRow.addView(new View(activity), new LinearLayout.LayoutParams(0, 1, 1));
        if (expected > 0) {
            TextView detailPill = kit.semibold("详情 ›", 12.5f, kit.accentInk());
            detailPill.setGravity(Gravity.CENTER);
            detailPill.setPadding(kit.dp(10), kit.dp(4), kit.dp(10), kit.dp(4));
            detailPill.setBackground(kit.shape(kit.accentSoft(), 0, 99));
            kit.press(detailPill, () -> {
                java.util.List<String> urls = new java.util.ArrayList<>();
                JSONArray saved = activity.computers();
                for (int i = 0; i < saved.length(); i++) if (saved.optJSONObject(i) != null) urls.add(saved.optJSONObject(i).optString("url"));
                activity.pick("查看哪台电脑的工作统计", urls, url -> activity.computerPage(url, "me"));
            });
            Motion.springPress(detailPill, 0.94f);
            topRow.addView(detailPill);
        }
        summary.addView(topRow);

        coverage = kit.text(expected == 0 ? "添加电脑后显示统计" : "正在读取…", 12, kit.MUTED);
        summary.addView(coverage, kit.below(3));

        LinearLayout metrics = kit.row();
        metrics.setPadding(0, kit.dp(12), 0, kit.dp(4));
        TextView[] pCell = metricCell(metrics, "今日提问", false);
        metricPrompts = pCell[0]; deltaPrompts = pCell[1];
        TextView[] sCell = metricCell(metrics, "活跃对话", true);
        metricSessions = sCell[0]; deltaSessions = sCell[1];
        TextView[] mCell = metricCell(metrics, "工作时长", true);
        metricMinutes = mCell[0]; deltaMinutes = mCell[1];
        summary.addView(metrics);

        View chartDivider = new View(activity);
        chartDivider.setBackgroundColor(kit.dividerColor());
        summary.addView(chartDivider, new LinearLayout.LayoutParams(-1, kit.hairline()));
        ((LinearLayout.LayoutParams) chartDivider.getLayoutParams()).topMargin = kit.dp(10);

        chartInspector = kit.medium("近 7 天趋势", 12.5f, kit.INK);
        chartInspector.setVisibility(View.GONE);
        summary.addView(chartInspector, kit.below(10));

        dailyChart = new StatsCharts.DailyBarsView(activity, kit);
        dailyChart.setVisibility(View.GONE);
        dailyChart.setOnPick(idx -> {
            pickedDay = idx;
            updateInspector();
        });
        LinearLayout.LayoutParams chartLp = new LinearLayout.LayoutParams(-1, kit.dp(116));
        chartLp.topMargin = kit.dp(6);
        summary.addView(dailyChart, chartLp);

        LinearLayout footRow = kit.row();
        footRow.setPadding(0, kit.dp(8), 0, 0);
        toolLegend = kit.row();
        footRow.addView(toolLegend, new LinearLayout.LayoutParams(0, -2, 1));
        weekFooter = kit.text("", 11.5f, kit.MUTED);
        footRow.addView(weekFooter);
        footRow.setVisibility(View.GONE);
        footRow.setTag("stats-footer");
        summary.addView(footRow);

        page.addView(summary, kit.below(14));
        Motion.riseIn(summary, kit.dp(10), 45);

        // Unified "我的电脑" grouped list
        LinearLayout connections = kit.settingGroup(page, "我的电脑");
        java.util.List<String> activeUrls = new java.util.ArrayList<>();
        for (int i = 0; i < computers.length(); i++) {
            JSONObject computer = computers.optJSONObject(i);
            if (computer == null) continue;
            final String url = computer.optString("url");
            activeUrls.add(url);
            final String name = computer.optString("name", MainActivity.host(url));
            if (connections.getChildCount() > 0) connections.addView(kit.insetDivider(64));
            LinearLayout row = kit.row();
            row.setPadding(kit.dp(14), kit.dp(12), kit.dp(12), kit.dp(12));
            row.setMinimumHeight(kit.dp(60));
            View badge = kit.tintedTile(R.drawable.ic_computer, kit.accentSoft(), kit.accentInk(), 36, kit.isPixel() ? 3 : 9);
            ((LinearLayout.LayoutParams) badge.getLayoutParams()).rightMargin = kit.dp(12);
            row.addView(badge);
            LinearLayout copy = kit.column();
            copy.addView(kit.line(name, 15, kit.INK, true));
            StatsStore.Entry cached = statsStore.load(url);
            String initialSub = MainActivity.host(url) + " · 正在读取统计…";
            if (cached != null) {
                stats.put(url, cached.raw);
                statsSavedAt.put(url, cached.savedAtMs);
                initialSub = today(cached.raw);
            }
            TextView sub = kit.line(initialSub, 12.5f, kit.MUTED, false);
            copy.addView(sub, kit.below(2));
            deviceSummaries.put(url, sub);
            row.addView(copy, new LinearLayout.LayoutParams(0, -2, 1));

            TextView statChip = kit.semibold("统计", 12.5f, kit.accentInk());
            statChip.setGravity(Gravity.CENTER);
            statChip.setMinHeight(kit.dp(48));
            statChip.setPadding(kit.dp(10), 0, kit.dp(10), 0);
            kit.press(statChip, () -> activity.computerPage(url, "me"));
            row.addView(statChip);

            row.addView(kit.icon(R.drawable.ic_chevron, Kit.tint(kit.MUTED, 150), 16));
            kit.press(row, () -> activity.manage(url));
            connections.addView(row);
        }
        statsStore.prune(activeUrls);
        if (!stats.isEmpty()) sum();
        kit.setting(connections, R.drawable.ic_plus, kit.accentInk(), "添加电脑", "扫描电脑端的连接二维码", "", kit.accentInk(), activity::scan);

        // Grouped settings
        LinearLayout preferences = kit.settingGroup(page, "提醒与偏好");
        kit.settingSwitch(preferences, R.drawable.ic_bell, kit.busyInk(), "任务提醒", "需要确认或一轮完成时通知", activity.watching(), activity::toggleWatch);
        String remStatus = activity.reminderStatus();
        int remColor = "已开启".equals(remStatus) ? kit.goodInk() : "需授权".equals(remStatus) ? kit.BAD : kit.MUTED;
        kit.setting(preferences, R.drawable.ic_shield, kit.goodInk(), "提醒与权限", "通知、电池与后台联网", remStatus, remColor, activity::reminderSettings);
        kit.setting(preferences, R.drawable.ic_palette, kit.accentInk(), "外观与文字", "主题、字号与终端阅读方式", activity.appearanceName(), kit.MUTED, activity::look);
        if (expected > 0) {
            kit.setting(preferences, R.drawable.ic_settings, TINT_AGY, "模型与常用参数", "可视化设置模型、思考深度与权限模式", "", kit.MUTED, () -> {
                java.util.List<String> urls = new java.util.ArrayList<>();
                JSONArray saved = activity.computers();
                for (int i = 0; i < saved.length(); i++) if (saved.optJSONObject(i) != null) urls.add(saved.optJSONObject(i).optString("url"));
                activity.pick("选择电脑", urls, url -> activity.computerSettings(url, "part-team-defaults"));
            });
        }

        LinearLayout updates = kit.settingGroup(page, "版本与更新");
        kit.setting(updates, R.drawable.ic_update, kit.toolBadgeFg("agy"), "手机 App 更新", "检查手机安装包更新", "v" + activity.versionName(), kit.MUTED, activity::checkUpdate);
        kit.settingSwitch(updates, R.drawable.ic_refresh, kit.MUTED, "自动检查手机更新", "发现新版时提示，安装前由你确认", activity.autoUpdate(), activity::toggleAutoUpdate);
        kit.settingSwitch(updates, R.drawable.ic_update, kit.MUTED, "接收预发布版本", "关闭时只接收正式版", activity.previewUpdates(), activity::togglePreviewUpdates);
    }

    private TextView[] metricCell(LinearLayout parent, String label, boolean withDivider) {
        if (withDivider) {
            View divider = new View(activity);
            divider.setBackgroundColor(kit.dividerColor());
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(kit.hairline(), kit.dp(42));
            params.setMargins(kit.dp(6), 0, kit.dp(6), 0);
            parent.addView(divider, params);
        }
        LinearLayout cell = kit.column();
        cell.setPadding(kit.dp(4), 0, kit.dp(4), 0);
        TextView value = kit.figure("—", 21, kit.MUTED);
        value.setSingleLine(true);
        cell.addView(value);
        cell.addView(kit.text(label, 12, kit.MUTED), kit.below(2));
        TextView delta = kit.text("", 11, kit.MUTED);
        delta.setSingleLine(true);
        cell.addView(delta, kit.below(1));
        parent.addView(cell, new LinearLayout.LayoutParams(0, -2, 1));
        return new TextView[] { value, delta };
    }

    private void toast(String text) {
        Toast.makeText(activity, text, Toast.LENGTH_SHORT).show();
    }

    private static String newId() { return UUID.randomUUID().toString().replace("-", ""); }

    private interface Fields { void add(JSONObject op) throws Exception; }

    /** Resolve the route and its own cookie on the worker, immediately before each request. */
    private JSONObject work(String url, String action, Fields fields) throws Exception {
        // The computer caches operation receipts. Only team_start.item.id survives a retry.
        JSONObject op = new JSONObject().put("id", newId()).put("action", action);
        if (fields != null) fields.add(op);
        String origin = bench.originOf(url);
        String cookie = CookieManager.getInstance().getCookie(origin);
        return bench.post(origin + "/api/work", cookie, op);
    }

    private void postWork(String url, String action, Fields fields,
                          java.util.function.BiConsumer<JSONObject, String> done) {
        activity.net.execute(() -> {
            try {
                JSONObject result = work(url, action, fields);
                activity.runOnUiThread(() -> done.accept(result, ""));
            } catch (Exception error) {
                activity.runOnUiThread(() -> done.accept(null, problem(error)));
            }
        });
    }

    private static String problem(Exception error) {
        if (error instanceof java.io.IOException) return "连接中断，请确认电脑在线后重试";
        return error.getMessage() == null ? "请求失败，请重试" : error.getMessage();
    }

    void refresh() {
        final int request = ++generation;
        statsLive.clear();
        answered = 0;
        for (final String url : deviceSummaries.keySet()) {
            activity.net.execute(() -> {
                JSONObject result = null; String error = "";
                try {
                    result = work(url, "stats", op -> op.put("days", 7));
                } catch (Exception unavailable) { error = unavailable.getMessage() == null ? "连接失败，请重试" : unavailable.getMessage(); }
                final JSONObject data = result; final String problem = error;
                activity.runOnUiThread(() -> {
                    if (request != generation || !activity.showing("me")) return;
                    answered++;
                    drawQuotas();
                    TextView sub = deviceSummaries.get(url);
                    if (data == null || !problem.isEmpty()) {
                        JSONObject cached = stats.get(url);
                        if (sub != null) {
                            if (cached != null) {
                                sub.setText("离线缓存 · " + today(cached));
                            } else {
                                sub.setText("离线 · " + (problem.isEmpty() ? "请确认电脑在线" : problem));
                            }
                            sub.setTextColor(kit.MUTED);
                        }
                    } else {
                        long nowMs = System.currentTimeMillis();
                        stats.put(url, data);
                        statsSavedAt.put(url, nowMs);
                        statsLive.add(url);
                        statsStore.save(url, data, nowMs);
                        if (sub != null) { sub.setText(today(data)); sub.setTextColor(kit.MUTED); }
                    }
                    sum();
                });
            });
        }
    }

    private JSONObject day(JSONObject data) {
        JSONArray days = data.optJSONArray("days");
        JSONObject last = days == null || days.length() == 0 ? null : days.optJSONObject(days.length() - 1);
        return last == null ? new JSONObject() : last;
    }

    private String today(JSONObject data) {
        JSONObject day = day(data);
        return "今天 " + day.optLong("prompts") + " 次提问 · " + day.optLong("sessions") + " 段对话 · " + StatsRollup.formatDuration(Math.round(day.optDouble("active", 0)));
    }

    private void updateInspector() {
        if (chartInspector == null || currentSummary == null || currentSummary.days.isEmpty()) return;
        int idx = pickedDay >= 0 && pickedDay < currentSummary.days.size() ? pickedDay : currentSummary.days.size() - 1;
        boolean isToday = idx == currentSummary.days.size() - 1;
        chartInspector.setText(StatsRollup.dayInspector(currentSummary.days.get(idx), isToday));
    }

    private void sum() {
        java.util.List<StatsRollup.ComputerSnapshot> snapshots = new java.util.ArrayList<>();
        long newestSaved = 0;
        for (Map.Entry<String, JSONObject> entry : stats.entrySet()) {
            Long savedAt = statsSavedAt.get(entry.getKey());
            long ts = savedAt != null ? savedAt : 0;
            if (ts > newestSaved) newestSaved = ts;
            snapshots.add(StatsStore.parse(entry.getValue(), ts));
        }
        StatsRollup.Summary summary = StatsRollup.aggregate(snapshots, 7);
        currentSummary = summary;
        boolean hasData = !stats.isEmpty() && !summary.days.isEmpty();

        if (metricPrompts != null) {
            if (hasData) Motion.countTo(metricPrompts, summary.todayPrompts); else metricPrompts.setText("—");
            metricPrompts.setTextColor(hasData ? kit.INK : kit.MUTED);
        }
        if (metricSessions != null) {
            if (hasData) Motion.countTo(metricSessions, summary.todaySessions); else metricSessions.setText("—");
            metricSessions.setTextColor(hasData ? kit.INK : kit.MUTED);
        }
        if (metricMinutes != null) {
            metricMinutes.setText(hasData ? StatsRollup.formatDuration(summary.todayActiveSec) : "—");
            metricMinutes.setTextColor(hasData ? kit.INK : kit.MUTED);
        }
        if (deltaPrompts != null) {
            deltaPrompts.setText(hasData ? StatsRollup.formatDelta(summary.todayPrompts, summary.yesterdayPrompts, summary.hasYesterday) : "");
            deltaPrompts.setTextColor(hasData && summary.hasYesterday && summary.todayPrompts > summary.yesterdayPrompts ? kit.goodInk() : kit.MUTED);
        }
        if (deltaSessions != null) {
            deltaSessions.setText(hasData ? StatsRollup.formatDelta(summary.todaySessions, summary.yesterdaySessions, summary.hasYesterday) : "");
            deltaSessions.setTextColor(hasData && summary.hasYesterday && summary.todaySessions > summary.yesterdaySessions ? kit.goodInk() : kit.MUTED);
        }
        if (deltaMinutes != null) {
            deltaMinutes.setText(hasData ? StatsRollup.formatDurationDelta(summary.todayActiveSec, summary.yesterdayActiveSec, summary.hasYesterday) : "");
            deltaMinutes.setTextColor(hasData && summary.hasYesterday && summary.todayActiveSec > summary.yesterdayActiveSec ? kit.goodInk() : kit.MUTED);
        }
        if (streakBadge != null) {
            if (hasData && summary.streak > 0) {
                streakBadge.setText("连续 " + summary.streak + " 天");
                streakBadge.setVisibility(View.VISIBLE);
            } else {
                streakBadge.setVisibility(View.GONE);
            }
        }
        if (dailyChart != null && chartInspector != null) {
            if (hasData) {
                if (pickedDay < 0 || pickedDay >= summary.days.size()) pickedDay = summary.days.size() - 1;
                chartInspector.setVisibility(View.VISIBLE);
                dailyChart.setVisibility(View.VISIBLE);
                dailyChart.setData(summary.days, summary.avgPrompts, pickedDay);
                updateInspector();
            } else {
                chartInspector.setVisibility(View.GONE);
                dailyChart.setVisibility(View.GONE);
            }
        }
        if (toolLegend != null && weekFooter != null) {
            View footRow = (View) toolLegend.getParent();
            toolLegend.removeAllViews();
            if (hasData) {
                boolean light = Kit.light(kit.BG);
                java.util.List<String> active = StatsRollup.activeTools(summary);
                for (int i = 0; i < active.size(); i++) {
                    String tool = active.get(i);
                    int dotColor = "claude".equals(tool) ? (light ? 0xffd06135 : 0xfff0936b)
                        : "codex".equals(tool) ? (light ? 0xff2563eb : 0xff6ea8fe)
                        : "agy".equals(tool) ? (light ? 0xff7c3aed : 0xffb392f0)
                        : kit.ACCENT;
                    View dot = kit.dot(dotColor, 7);
                    LinearLayout.LayoutParams dlp = (LinearLayout.LayoutParams) dot.getLayoutParams();
                    if (i > 0) dlp.leftMargin = kit.dp(10);
                    dlp.rightMargin = kit.dp(4);
                    toolLegend.addView(dot);
                    toolLegend.addView(kit.text(StatsRollup.toolShortName(tool), 11.5f, kit.MUTED));
                }
                String weekText = "近 7 天 " + summary.spanPrompts + " 次";
                if (summary.spanActiveSec > 0) weekText += " · " + StatsRollup.formatDuration(summary.spanActiveSec);
                weekFooter.setText(weekText);
                if (footRow != null) footRow.setVisibility(View.VISIBLE);
            } else if (footRow != null) {
                footRow.setVisibility(View.GONE);
            }
        }
        if (coverage != null) {
            long nowMs = System.currentTimeMillis();
            long refMs = summary.latestUpdatedMs > 0 ? summary.latestUpdatedMs : newestSaved;
            String ago = refMs > 0 ? AggregateSessions.ago(refMs, nowMs) : "";
            String suffix = ago.isEmpty() ? "" : " · " + ago + "更新";
            if (expected == 0) {
                coverage.setText("添加电脑后显示统计");
            } else if (answered < expected) {
                coverage.setText(hasData ? "显示上次统计 · 正在同步 " + statsLive.size() + "/" + expected : "读取中 " + statsLive.size() + "/" + expected);
            } else if (statsLive.isEmpty() && hasData) {
                coverage.setText("电脑离线 · 显示缓存数据" + suffix);
            } else if (statsLive.size() < expected) {
                coverage.setText("已汇总 " + stats.size() + "/" + expected + " 台" + (stats.size() > statsLive.size() ? "（含缓存）" : " · 未连接电脑未计入") + suffix);
            } else {
                coverage.setText("已汇总 " + statsLive.size() + "/" + expected + " 台" + suffix);
            }
        }
    }

    private final class Answers {
        final LinearLayout box;
        final List<TextView> buttons = new ArrayList<>();
        private LinearLayout open;
        Answers(LinearLayout box) { this.box = box; }

        void add(TextView button, boolean small, boolean single) {
            box.setPadding(kit.dp(13), 0, kit.dp(12), kit.dp(12));
            buttons.add(button);
            boolean beside = small && open != null;
            LinearLayout line = beside ? open : kit.row();
            if (!beside) box.addView(line, kit.below(buttons.size() == 1 ? 0 : 8));
            LinearLayout.LayoutParams lp = single ? new LinearLayout.LayoutParams(-2, -2) : new LinearLayout.LayoutParams(0, -1, 1);
            if (beside) lp.leftMargin = kit.dp(8);
            line.addView(button, lp);
            open = small && !single && !beside ? line : null;
        }
    }

    /** `single`: the one thing to do about it (重试, 继续), as wide as its word; otherwise one of several answers. */
    private void actionButton(Answers answers, String label, boolean single, String url, String key, String action,
                              Fields fields, String success) {
        TextView button = kit.medium(label, 14, kit.INK);
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(kit.dp(48));
        button.setBackground(kit.shape(kit.subSurface(), kit.cardBorder(), 12));
        kit.press(button, () -> {
            if (!answers.box.isShown() || !acting.add(key)) return;
            for (TextView one : answers.buttons) one.setEnabled(false);
            answers.box.setAlpha(.5f);
            int request = generation;
            postWork(url, action, fields, (result, error) -> {
                acting.remove(key);
                if (!activity.onTabs()) return;
                if (request == generation) toast(result == null ? error : success);
                // Re-read even after a timeout: the question may have changed on another device.
                bench.invalidateWork(url);
            });
        });
        button.setPadding(kit.dp(single ? 20 : 12), kit.dp(8), kit.dp(single ? 20 : 12), kit.dp(8));
        Motion.springPress(button, 0.97f);
        button.setEnabled(!acting.contains(key));
        if (!button.isEnabled()) button.setAlpha(.5f);
        answers.add(button, label.length() <= 8, single);
    }

    void choices(LinearLayout card, String url, String id, JSONObject task) {
        String taskId = task.optString("task_id"), askId = task.optString("ask_id");
        JSONArray choices = task.optJSONArray("choices");
        if (!bench.featuresOf(url).contains("teams-answer") || taskId.isEmpty() || choices == null || task.optString("question").isEmpty()) return;
        card.addView(kit.medium(task.optString("question"), 14, kit.INK), kit.below(8));
        Answers answers = new Answers(kit.column()); card.addView(answers.box, kit.below(8));
        for (int i = 0; i < choices.length(); i++) {
            final int idx = i;
            actionButton(answers, choices.optString(i), false, url, url + "\n" + id + "\n" + taskId, "team_answer", op -> {
                op.put("team", id).put("task", taskId).put("answer", String.valueOf(idx + 1));
                if (!askId.isEmpty()) op.put("ask_id", askId);
            }, "已回答");
        }
    }
}
