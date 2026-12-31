package io.github.kangwang42.remotecli;

import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.webkit.CookieManager;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Native collaboration inbox and personal statistics. Each computer uses its own cookie. */
final class AppPages {
    private static final int TINT_WARN = 0xff9a5b00, TINT_RELAY = 0xff5536c9, TINT_AGY = 0xff5536c9;

    private final MainActivity activity;
    private final Kit kit;
    private final Workbench bench;
    private final StatsStore statsStore;
    private final Map<String, DeviceWork> devices = new LinkedHashMap<>();
    private final Set<String> acting = new HashSet<>();
    private LinearLayout decisions, running, legacy;
    private EditText goal;
    private TextView send, computer, project, level;
    private String selected = "", dir = "", autonomy = "auto", draft = "", draftOpId = "";
    private boolean pinned, sending, legacyOpen;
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

    View build(String tab) {
        generation++; devices.clear(); deviceSummaries.clear(); stats.clear(); statsSavedAt.clear(); statsLive.clear(); answered = 0; quotaMark = ""; pickedDay = -1; currentSummary = null;
        boolean mine = "me".equals(tab);
        LinearLayout page = kit.page(16);
        final View[] refreshHolder = new View[1];
        View refreshAction = kit.circleAction(R.drawable.ic_refresh, "刷新", false, () -> {
            Motion.spinOnce(refreshHolder[0]);
            bench.refresh();
            if (expected > 0) refresh(tab);
            else activity.appPage(tab);
        });
        refreshHolder[0] = refreshAction;
        page.addView(kit.head(mine ? "我的" : "协作", kit.text(mine ? "设备连接与个人偏好" : "随手交代一句，待拍板与运行进展一目了然", 14, kit.MUTED), refreshAction));
        JSONArray computers = activity.computers();
        expected = computers.length();

        if (mine) {
            buildMe(page, computers);
        } else {
            buildTogether(page, computers);
        }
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
                toggle.setBackground(kit.shape(kit.subSurface(), 0, 12));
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
            line.addView(kit.semibold(detail, 12, tone));
        } else {
            line.addView(kit.text(detail, 12, tone));
        }
        host.addView(line);
        if (used < 0) return;
        LinearLayout track = new LinearLayout(activity);
        track.setBackground(kit.shape(kit.RAISED, 0, 3));
        track.setClipToOutline(true);
        QuotaLines.Level level = QuotaLines.level(used);
        int fill = level == QuotaLines.Level.HIGH ? kit.BAD : level == QuotaLines.Level.ELEVATED ? kit.BUSY : kit.ACCENT;
        float share = QuotaLines.barShare(used);
        if (share > 0f) {
            View part = new View(activity);
            part.setBackground(kit.shape(fill, 0, 3));
            track.addView(part, new LinearLayout.LayoutParams(0, -1, share));
            Motion.revealBar(part, barIndex);
        }
        if (share < 100f) track.addView(new View(activity), new LinearLayout.LayoutParams(0, -1, 100f - share));
        LinearLayout.LayoutParams bar = new LinearLayout.LayoutParams(-1, kit.dp(6));
        bar.topMargin = kit.dp(6);
        host.addView(track, bar);
    }

    private void buildMe(LinearLayout page, JSONArray computers) {
        quotaCard = kit.cardBox(22);
        quotaCard.setPadding(kit.dp(16), kit.dp(16), kit.dp(16), kit.dp(16));
        Motion.smoothLayout(quotaCard);
        page.addView(quotaCard, kit.below(18));
        drawQuotas();
        if (quotaCard.getVisibility() == View.VISIBLE) Motion.riseIn(quotaCard, kit.dp(10), 0);

        // Upgraded daily work statistics card with cached continuity + 7-day stacked trend chart
        LinearLayout summary = kit.cardBox(22);
        summary.setPadding(kit.dp(16), kit.dp(15), kit.dp(16), kit.dp(14));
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
            View badge = kit.tintedTile(R.drawable.ic_computer, kit.accentSoft(), kit.accentInk(), 36, 11);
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

    private static final class DeviceWork {
        final String url, name;
        WorkList teams, robots, schedules, chains;
        int revision;
        boolean readingTeams, teamsDirty;
        DeviceWork(String url, String name) { this.url = url; this.name = name; }
    }

    private void buildTogether(LinearLayout page, JSONArray computers) {
        for (int i = 0; i < computers.length(); i++) {
            JSONObject saved = computers.optJSONObject(i);
            if (saved == null) continue;
            String url = saved.optString("url");
            devices.put(url, new DeviceWork(url, saved.optString("name", MainActivity.host(url))));
        }
        if (devices.isEmpty()) {
            page.addView(kit.text("添加电脑后，就能交代任务、回答问题和查看进展。", 14, kit.MUTED), kit.below(18));
            page.addView(kit.button("扫码添加电脑", 0, activity::scan), kit.below(12));
            return;
        }
        if (!devices.containsKey(selected)) {
            pinned = false;
            selectComputer(devices.keySet().iterator().next());
        }
        page.addView(dispatchCard(), kit.below(14));
        decisions = kit.column();
        running = kit.column();
        legacy = kit.column();
        legacyOpen = false;
        page.addView(decisions, kit.below(16));
        page.addView(running, kit.below(16));
        page.addView(legacy, kit.below(12));
        updateOptions();
    }

    private LinearLayout dispatchCard() {
        LinearLayout card = kit.cardBox(22);
        card.setPadding(kit.dp(12), kit.dp(12), kit.dp(12), kit.dp(8));
        card.addView(kit.semibold("交代一件事", 15, kit.INK));
        LinearLayout line = kit.row();
        goal = kit.field("随手交代一句，AI 自动分工推进…", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        goal.setSingleLine(false);
        goal.setMinLines(2);
        goal.setMaxLines(3);
        goal.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
        goal.setPadding(kit.dp(12), kit.dp(8), kit.dp(12), kit.dp(8));
        goal.setText(draft);
        goal.setSelection(draft.length());
        goal.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            public void onTextChanged(CharSequence text, int start, int before, int count) {
                if (draft.contentEquals(text)) return;
                draft = text.toString();
                draftOpId = "";
            }
            public void afterTextChanged(Editable text) { }
        });
        LinearLayout.LayoutParams input = new LinearLayout.LayoutParams(0, -2, 1);
        input.rightMargin = kit.dp(8);
        line.addView(goal, input);
        send = kit.button("交代", 0, this::dispatch);
        line.addView(send);
        card.addView(line, kit.below(8));
        LinearLayout options = strip(card, 8);
        computer = chip(options, "电脑", this::pickComputer);
        computer.setVisibility(devices.size() > 1 ? View.VISIBLE : View.GONE);
        project = chip(options, "项目", this::pickProject);
        level = chip(options, "全托管", this::pickLevel);
        chip(options, "+ 定时自动", () -> activity.together(selected, "robot"));
        chip(options, "更多工具 ▾", this::moreTools);
        LinearLayout templates = strip(card, 4);
        chip(templates, "多线开发", () -> template("把开发任务拆成独立模块并行实现，合并后跑测试并汇报。需求：", "auto"));
        chip(templates, "文档审查", () -> template("请交叉审查项目文档，列出矛盾、遗漏和修改建议，先不改文件。", "semi"));
        chip(templates, "好价巡检", () -> template("比较各平台到手价，低于目标价时告诉我，不下单。商品与目标价：", "semi"));
        chip(templates, "夜间托管", () -> template("今晚按优先级推进未完成事项，遇到需要确认的先跳过，早上汇总进展和测试结果。", "auto"));
        showSending();
        return card;
    }

    private LinearLayout strip(LinearLayout card, int gap) {
        HorizontalScrollView scroll = new HorizontalScrollView(activity);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = kit.row();
        scroll.addView(row);
        card.addView(scroll, kit.below(gap));
        return row;
    }

    private TextView pill(String label, Runnable action) {
        TextView button = kit.medium(label, 13, kit.accentInk());
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(kit.dp(48));
        button.setMinWidth(kit.dp(48));
        button.setPadding(kit.dp(10), kit.dp(6), kit.dp(10), kit.dp(6));
        button.setBackground(kit.shape(kit.accentSoft(), 0, 99));
        kit.press(button, action);
        return button;
    }

    private TextView chip(LinearLayout row, String label, Runnable action) {
        TextView button = pill(label, () -> { if (!sending) action.run(); });
        button.setSingleLine(true);
        button.setMaxWidth(kit.dp(150));
        button.setEllipsize(android.text.TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        if (row.getChildCount() > 0) lp.leftMargin = kit.dp(5);
        row.addView(button, lp);
        return button;
    }

    private void selectComputer(String url) {
        if (!url.equals(selected)) {
            selected = url;
            dir = draftOpId = "";
        }
    }

    private void updateOptions() {
        // A failed request or a draft with a destination must never silently move to another PC.
        if (!pinned && !sending && draftOpId.isEmpty() && (draft.isEmpty() || dir.isEmpty())) {
            for (String url : devices.keySet()) {
                if ("".equals(bench.connectionProblem(url))) { selectComputer(url); break; }
            }
        }
        List<String> folders = bench.workspacesOf(selected);
        if (!sending && !folders.isEmpty() && (dir.isEmpty() || draft.isEmpty() && !folders.contains(dir))) {
            dir = folders.get(0);
            draftOpId = "";
        }
        computer.setText(devices.get(selected).name + " ▾");
        computer.setContentDescription("选择电脑，当前为" + devices.get(selected).name);
        project.setText((dir.isEmpty() ? "选择项目" : dir) + " ▾");
        project.setContentDescription(dir.isEmpty() ? "选择项目" : "选择项目，当前为" + dir);
        level.setText(levelName(autonomy) + " ▾");
        Set<String> features = bench.featuresOf(selected);
        level.setVisibility(features.isEmpty() || features.contains("teams-autonomy")
            ? View.VISIBLE : View.GONE);
    }

    private void pickComputer() {
        List<DeviceWork> list = new ArrayList<>(devices.values());
        String[] labels = new String[list.size()], notes = new String[list.size()];
        for (int i = 0; i < list.size(); i++) {
            DeviceWork device = list.get(i);
            labels[i] = device.name;
            String why = bench.connectionProblem(device.url);
            notes[i] = (selected.equals(device.url) ? "当前使用 · " : "") + (why == null ? "连接中" : why.isEmpty() ? "在线" : why);
        }
        kit.sheet("选择电脑", "", labels, notes, -1, i -> {
            pinned = true;
            selectComputer(list.get(i).url);
            updateOptions();
        });
    }

    private void pickProject() {
        String url = selected;
        List<String> folders = bench.workspacesOf(url);
        if (folders.isEmpty()) {
            String why = bench.connectionProblem(url);
            toast(why == null ? "正在读取项目，请稍后再试" : why.isEmpty() ? "请先在电脑端添加项目" : why);
            bench.refresh();
            return;
        }
        String[] notes = new String[folders.size()];
        if (folders.contains(dir)) notes[folders.indexOf(dir)] = "当前使用";
        kit.sheet("选择项目", devices.get(url).name, folders.toArray(new String[0]), notes, -1, i -> {
            pinned = true;
            selectComputer(url);
            if (!dir.equals(folders.get(i))) draftOpId = "";
            dir = folders.get(i);
            updateOptions();
        });
    }

    private static String levelName(String value) {
        return "manual".equals(value) ? "手动" : "semi".equals(value) ? "半托管" : "全托管";
    }

    private void pickLevel() {
        String[] levels = {"auto", "semi", "manual"};
        kit.sheet("自治档位", "", new String[]{"全托管", "半托管", "手动"}, null, -1, i -> {
            if (!autonomy.equals(levels[i])) draftOpId = "";
            autonomy = levels[i];
            updateOptions();
        });
    }

    private void template(String text, String recommended) {
        if (!autonomy.equals(recommended)) draftOpId = "";
        autonomy = recommended;
        goal.setText(text);
        goal.setSelection(text.length());
        goal.requestFocus();
        updateOptions();
    }

    private void moreTools() {
        String url = selected;
        String[] actions = {"team", "robot", "handoff", "many", "schedule", "chain"};
        kit.sheet("更多工具", devices.get(url).name,
            new String[]{"高级协作任务", "新建自动任务", "转发给其他对话", "同时提问", "定时提问", "自动接力"},
            null, -1, i -> activity.together(url, actions[i]));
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

    private void showSending() {
        if (!draft.contentEquals(goal.getText())) goal.setText(draft);
        send.setEnabled(!sending);
        send.setText(sending ? "交代中" : "交代");
        goal.setEnabled(!sending);
    }

    private void dispatch() {
        if (sending) return;
        String text = draft.trim(), url = selected, folder = dir, mode = autonomy;
        if (text.isEmpty()) { goal.requestFocus(); toast("请先写下要做的事"); return; }
        if (text.length() > 4000) { toast("任务目标最多 4000 字"); return; }
        String why = bench.connectionProblem(url);
        if (why == null || !why.isEmpty()) {
            toast(why == null ? "正在连接电脑，请稍后再试" : why);
            bench.refresh();
            return;
        }
        Set<String> can = bench.featuresOf(url);
        List<String> tools = bench.chatToolsOf(url);
        if (!can.contains("teams")) { toast("这台电脑不支持协作，请更新电脑端"); return; }
        if (tools.isEmpty()) { toast("没有可自动使用的聊天工具，请检查电脑端的登录与 AI 设置"); return; }
        if (!can.contains("teams-roster") && tools.size() < 2) { toast("这台电脑需要两个可用的聊天工具才能协作"); return; }
        if (!bench.workspacesOf(url).contains(folder)) { pickProject(); return; }
        if (draftOpId.isEmpty()) draftOpId = newId();
        String itemId = draftOpId;
        int request = generation;
        sending = true;
        showSending();
        postWork(url, "team_start", op -> {
            JSONObject item = new JSONObject().put("id", itemId).put("mode", "lead").put("dir", folder).put("goal", text);
            if (can.contains("teams-roster")) {
                String leaderTool = tools.get(0);
                for (String preferred : new String[]{"codex", "claude", "agy"}) {
                    if (tools.contains(preferred)) { leaderTool = preferred; break; }
                }
                JSONObject leader = new JSONObject().put("role", "leader").put("tool", leaderTool);
                item.put("auto_roster", true).put("roster", new JSONArray().put(leader));
            } else {
                item.put("tools", new JSONArray().put(tools.get(0)).put(tools.get(1)));
            }
            if (can.contains("teams-autonomy")) item.put("autonomy", mode);
            op.put("item", item);
        }, (result, error) -> {
            sending = false;
            boolean same = itemId.equals(draftOpId);
            if (result != null && same) draft = draftOpId = "";
            if (!activity.showing("together") || devices.isEmpty()) return;
            // A newer page may have been built while sending. Rebind it from current state only.
            if (request != generation) { refresh("together"); return; }
            showSending();
            updateOptions();
            if (result == null) { toast(error); return; }
            JSONObject team = result.optJSONObject("team");
            String returnedId = team == null || team.optString("id").isEmpty() ? itemId : team.optString("id");
            refresh("together");
            if (same) activity.together(url, "team", returnedId);
        });
    }

    void refresh(String tab) {
        final int request = ++generation;
        if ("together".equals(tab)) {
            if (devices.isEmpty()) return;
            showSending();
            updateOptions();
            for (DeviceWork device : devices.values()) load(device, request);
            drawWork();
            drawLegacy();
            return;
        }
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
                    if (request != generation || !activity.showing(tab)) return;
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

    /** Also handles a cold start where the overview arrives after the tab is already visible. */
    void deviceChanged(String url, boolean reload, boolean teamsChanged) {
        DeviceWork device = devices.get(url);
        if (device == null || !activity.showing("together")) return;
        updateOptions();
        if (teamsChanged) {
            loadTeams(device, generation);
            return;
        }
        if (reload) load(device, generation);
        drawWork();
        if (reload) drawLegacy();
    }

    private static final class WorkList {
        JSONArray items = new JSONArray();
        String error = "";
        boolean visible() { return items.length() > 0 || !error.isEmpty(); }
    }

    private WorkList readList(String url, String action, boolean supported) {
        WorkList list = new WorkList();
        if (!supported) return list;
        try {
            list.items = work(url, action, null).getJSONArray(action);
        } catch (Exception error) { list.error = problem(error); }
        return list;
    }

    /** One in-flight team read per device, with at most one follow-up for intervening changes. */
    private void loadTeams(DeviceWork device, int request) {
        if (device.readingTeams) { device.teamsDirty = true; return; }
        if (!bench.featuresOf(device.url).contains("teams")) {
            device.teams = new WorkList();
            return;
        }
        int revision = device.revision;
        device.readingTeams = true;
        device.teamsDirty = false;
        activity.net.execute(() -> {
            WorkList teams = readList(device.url, "teams", true);
            activity.runOnUiThread(() -> {
                if (request != generation || revision != device.revision || !activity.showing("together")) return;
                device.readingTeams = false;
                if (device.teamsDirty) {
                    loadTeams(device, request);
                    return;
                }
                device.teams = teams;
                drawWork();
            });
        });
    }

    private void load(DeviceWork device, int request) {
        String url = device.url;
        device.teams = device.robots = device.schedules = device.chains = null;
        device.readingTeams = device.teamsDirty = false;
        int revision = ++device.revision;
        if (!"".equals(bench.connectionProblem(url))) return;
        loadTeams(device, request);
        Set<String> can = bench.featuresOf(url);
        activity.net.execute(() -> {
            WorkList robots = readList(url, "robots", can.contains("robots"));
            activity.runOnUiThread(() -> {
                if (request != generation || revision != device.revision || !activity.showing("together")) return;
                device.robots = robots;
                drawWork();
                // Slow legacy rules must not delay any computer's questions or current tasks.
                activity.net.execute(() -> {
                    WorkList schedules = readList(url, "schedules", can.contains("work"));
                    WorkList chains = readList(url, "chains", can.contains("chains"));
                    activity.runOnUiThread(() -> {
                        if (request != generation || revision != device.revision || !activity.showing("together")) return;
                        device.schedules = schedules;
                        device.chains = chains;
                        drawLegacy();
                    });
                });
            });
        });
    }

    private void drawWork() {
        decisions.removeAllViews();
        running.removeAllViews();
        running.addView(kit.semibold("正在进行与自动托管", 15, kit.INK));
        for (DeviceWork device : devices.values()) {
            if (devices.size() > 1) running.addView(kit.medium(device.name, 13, kit.MUTED), kit.below(12));
            LinearLayout card = kit.cardBox(22);
            running.addView(card, kit.below(8));
            if (device.teams == null && device.robots == null) {
                String why = bench.connectionProblem(device.url);
                addRowMessage(card, why == null || why.isEmpty() ? "正在读取…" : why, kit.MUTED);
                continue;
            }
            if (device.teams != null) {
                if (!device.teams.error.isEmpty()) addRowMessage(card, "协作任务读取失败：" + device.teams.error, kit.BAD);
                teamRows(card, device, false);
            }
            if (device.robots != null) {
                if (!device.robots.error.isEmpty()) addRowMessage(card, "自动任务读取失败：" + device.robots.error, kit.BAD);
                robotRows(card, device);
            }
            if (device.teams != null) teamRows(card, device, true);
            if (device.teams == null || device.robots == null) addRowMessage(card, "正在读取…", kit.MUTED);
            else if (card.getChildCount() == 0) addRowMessage(card, "暂无协作或自动任务", kit.MUTED);
        }
        decisions.setVisibility(decisions.getChildCount() == 0 ? View.GONE : View.VISIBLE);
        if (decisions.getChildCount() > 0) {
            decisions.addView(kit.semibold("待我拍板（" + decisions.getChildCount() + "）", 15, kit.busyInk()), 0);
        }
    }

    private void drawLegacy() {
        legacy.removeAllViews();
        int count = 0;
        boolean errors = false;
        for (DeviceWork device : devices.values()) {
            if (device.schedules == null) continue;
            count += device.schedules.items.length() + device.chains.items.length();
            errors |= !device.schedules.error.isEmpty() || !device.chains.error.isEmpty();
        }
        legacy.setVisibility(count == 0 && !errors ? View.GONE : View.VISIBLE);
        if (legacy.getVisibility() == View.GONE) return;
        TextView toggle = kit.medium("旧版定时提问与接力（" + count + "）" + (legacyOpen ? "▴" : "▾"), 14, kit.MUTED);
        toggle.setMinHeight(kit.dp(48));
        toggle.setGravity(Gravity.CENTER_VERTICAL);
        kit.press(toggle, () -> { legacyOpen = !legacyOpen; drawLegacy(); });
        legacy.addView(toggle);
        if (!legacyOpen) return;
        for (DeviceWork device : devices.values()) {
            if (device.schedules == null || !device.schedules.visible() && !device.chains.visible()) continue;
            if (devices.size() > 1) legacy.addView(kit.medium(device.name, 13, kit.MUTED), kit.below(8));
            LinearLayout card = kit.cardBox(22);
            legacy.addView(card, kit.below(6));
            if (!device.schedules.error.isEmpty()) addRowMessage(card, "定时提问读取失败：" + device.schedules.error, kit.BAD);
            rows(card, device.url, device.schedules.items, false);
            if (!device.chains.error.isEmpty()) addRowMessage(card, "接力读取失败：" + device.chains.error, kit.BAD);
            rows(card, device.url, device.chains.items, true);
        }
    }

    private void addRowMessage(LinearLayout body, String text, int color) {
        TextView note = kit.text(text, 13, color);
        note.setPadding(kit.dp(16), kit.dp(12), kit.dp(16), kit.dp(12));
        body.addView(note);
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

    private LinearLayout decision(DeviceWork device, String type, String id, String title, String status, String note) {
        LinearLayout card = kit.cardBox(22);
        card.setPadding(kit.dp(12), kit.dp(10), kit.dp(12), kit.dp(10));
        card.setBackground(kit.shape(kit.PANEL, Kit.tint(kit.BUSY, 130), 22));
        LinearLayout body = kit.column();
        body.setMinimumHeight(kit.dp(48));
        LinearLayout heading = kit.row();
        heading.addView(kit.title(title, 15, kit.INK, true), new LinearLayout.LayoutParams(0, -2, 1));
        boolean failed = "执行失败".equals(status);
        heading.addView(kit.statusPill(status, failed ? kit.BAD : kit.busyInk(), failed ? kit.badSoft() : kit.busySoft(), 0));
        body.addView(heading);
        if (devices.size() > 1) body.addView(kit.line(device.name, 12, kit.MUTED, false), kit.below(3));
        if (!note.isEmpty()) body.addView(kit.text(note, 14, kit.INK), kit.below(6));
        kit.press(body, () -> activity.together(device.url, type, id));
        card.addView(body);
        LinearLayout actions = kit.column();
        card.addView(actions);
        decisions.addView(card, kit.below(8));
        return actions;
    }

    private void actionButton(LinearLayout actions, String label, String url, String key, String action,
                              Fields fields, String success) {
        TextView button = pill(label, () -> {
            if (!actions.isShown() || !acting.add(key)) return;
            for (int i = 0; i < actions.getChildCount(); i++) actions.getChildAt(i).setEnabled(false);
            actions.setAlpha(.5f);
            int request = generation;
            postWork(url, action, fields, (result, error) -> {
                acting.remove(key);
                if (!activity.showing("together") || !devices.containsKey(url)) return;
                if (request == generation) toast(result == null ? error : success);
                // Re-read even after a timeout: the question may have changed on another device.
                refresh("together");
            });
        });
        button.setEnabled(!acting.contains(key));
        if (!button.isEnabled()) button.setAlpha(.5f);
        actions.addView(button, kit.below(6));
    }

    private void teamDecision(DeviceWork device, JSONObject team, List<JSONObject> waiting, boolean confirm) {
        String state = team.optString("state"), id = team.optString("id"), url = device.url;
        boolean paused = "paused".equals(state), failed = "failed".equals(state), choose = "choose".equals(state);
        if (!confirm && waiting.isEmpty() && !paused && !failed && !choose) return;
        String title = team.optString("goal", "协作任务");
        String key = url + "\nteam\n" + id;
        for (JSONObject task : waiting) {
            String question = task.optString("question");
            String subject = task.optString("title");
            if (!subject.isEmpty()) question = subject + (question.isEmpty() ? "" : " · " + question);
            if (question.isEmpty()) question = team.optString("note");
            LinearLayout actions = decision(device, "team", id, title, "等你回答", question.isEmpty() ? "打开详情查看子任务问题" : question);
            JSONArray choices = task.optJSONArray("choices");
            String taskId = task.optString("task_id"), askId = task.isNull("ask_id") ? "" : task.optString("ask_id");
            if (!bench.featuresOf(url).contains("teams-answer") || taskId.isEmpty() || choices == null) continue;
            for (int i = 0; i < choices.length(); i++) {
                final int idx = i;
                String choice = choices.optString(i);
                if (choice.isEmpty()) continue;
                actionButton(actions, choice, url, key + "\n" + taskId, "team_answer", op -> {
                    op.put("team", id).put("task", taskId).put("answer", String.valueOf(idx + 1));
                    if (!askId.isEmpty()) op.put("ask_id", askId);
                }, "已回答");
            }
        }
        if (!waiting.isEmpty() && !paused && !choose && !failed) return;
        String status = failed ? "执行失败" : paused ? "已暂停" : "待决定";
        String note = confirm ? bench.questionOf(url, id) : "";
        if (note.isEmpty()) note = team.optString("note");
        if (note.isEmpty()) note = choose ? "打开详情选择要采用的方案" : paused ? "打开详情查看暂停原因"
            : failed ? "打开详情查看失败原因" : "协作成员正在等待你的确认";
        LinearLayout actions = decision(device, "team", id, title, status, note);
        if (paused && !"decision".equals(team.optString("phase"))) {
            actionButton(actions, "继续", url, key, "team_resume", op -> op.put("team", id), "已继续");
        }
    }

    private void teamRows(LinearLayout body, DeviceWork device, boolean past) {
        JSONArray items = device.teams.items;
        String url = device.url;
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item == null) continue;
            String id = item.optString("id"), state = item.optString("state", "failed"), mode = item.optString("mode");
            boolean confirm = item.optBoolean("confirm") || "confirm".equals(state) || bench.teamNeedsConfirmation(url, id, state);
            String kind = AggregateSessions.teamKind(state, item.optString("phase"), confirm);
            if (past != AggregateSessions.isPast(kind)) continue;
            String desc = ("team-failed".equals(kind) ? "执行失败" : AggregateSessions.label(kind)) + " · " + AggregateSessions.teamModeLabel(mode);
            if (!"compare".equals(mode) && (item.has("autonomy") || bench.featuresOf(url).contains("teams-autonomy"))) {
                desc += " · " + levelName(item.optString("autonomy"));
            }
            if ("review".equals(mode) || "panel".equals(mode)) desc += " · 第 " + item.optInt("round", 1) + " / " + item.optInt("rounds", 3) + " 轮";
            JSONArray pieces = item.optJSONArray("tasks");
            List<JSONObject> waiting = new ArrayList<>();
            int active = 0, done = 0;
            for (int n = 0; pieces != null && n < pieces.length(); n++) {
                JSONObject task = pieces.optJSONObject(n);
                if (task == null) continue;
                switch (task.optString("state")) {
                    case "waiting": waiting.add(task); break;
                    case "running": active++; break;
                    case "completed": done++; break;
                }
            }
            teamDecision(device, item, waiting, confirm);
            if (pieces != null && pieces.length() > 0) {
                desc += " · " + (active > 0 ? active + " 进行中" : done + " 已完成") + " / " + pieces.length() + " 项";
                if (!waiting.isEmpty()) desc += " · " + waiting.size() + " 待拍板";
            }
            if (!item.optString("note").isEmpty()) desc += " · " + item.optString("note");
            kit.setting(body, R.drawable.ic_tab_together, TINT_AGY, item.optString("goal", "协作任务"), desc, "",
                () -> activity.together(url, "team", id));
        }
    }

    private void robotRows(LinearLayout body, DeviceWork device) {
        JSONArray robots = device.robots.items;
        String url = device.url;
        for (int i = 0; i < robots.length(); i++) {
            JSONObject robot = robots.optJSONObject(i);
            if (robot == null) continue;
            String id = robot.optString("id"), title = robot.optString("name", "自动任务"), state = robot.optString("state");
            JSONObject last = robot.optJSONObject("last");
            boolean confirm = "confirm".equals(state), active = "running".equals(state);
            boolean failed = last != null && "failed".equals(last.optString("state"));
            String note = last == null ? "" : last.optString("note");
            if (confirm || failed) {
                String reason = confirm && last != null ? bench.questionOf(url, last.optString("terminal")) : "";
                if (reason.isEmpty()) reason = note.isEmpty() ? (confirm ? "打开详情确认本次执行" : "打开详情查看上次失败原因") : note;
                LinearLayout actions = decision(device, "robot", id, title, confirm ? "待决定" : "执行失败", reason);
                if (failed && !confirm && !active) {
                    actionButton(actions, "重试", url, url + "\nrobot\n" + id, "robot_run", op -> op.put("robot", id), "已开始重试");
                }
            }
            String desc = confirm ? "等你确认" : active ? "执行中" : robot.optBoolean("on") ? "已启用"
                : "once".equals(robot.optString("kind")) && last != null ? "已执行" : "已停用";
            if (robot.optBoolean("on") && robot.optLong("next") > 0) {
                desc += " · 下次 " + android.text.format.DateFormat.format("MM-dd HH:mm", robot.optLong("next"));
            }
            if (!robot.isNull("check") && !robot.optString("check").trim().isEmpty()) desc += " · 带预检";
            if (failed) desc += " · 上次失败";
            if (!note.isEmpty()) desc += " · " + note;
            kit.setting(body, R.drawable.ic_auto_task, TINT_AGY, title, desc, "", () -> activity.together(url, "robot", id));
        }
    }

    private void rows(LinearLayout body, String url, JSONArray items, boolean chain) {
        int size = items == null ? 0 : items.length();
        for (int i = 0; i < size; i++) {
            JSONObject item = items.optJSONObject(i); if (item == null) continue;
            String title = chain ? item.optString("from_title", "来源对话") + " → " + item.optString("to_title", "接手对话") : item.optString("text");
            String state = chain ? item.optInt("left") > 0 ? "还剩 " + item.optInt("left") + " 次" : "已用完"
                : item.optBoolean("on") && item.optLong("next") > 0 ? "下次 " + android.text.format.DateFormat.format("MM-dd HH:mm", item.optLong("next"))
                : "once".equals(item.optString("kind")) && item.optJSONObject("last") != null ? "已执行" : "已停用";
            JSONObject last = item.optJSONObject("last");
            String description = state + (chain ? " · " + item.optString("text") : " · " + item.optString("title", "对话"));
            if (last != null) description += " · " + (last.optBoolean("ok") ? "上次成功" : "上次失败：" + last.optString("note"));
            kit.setting(body, chain ? R.drawable.ic_tab_together : R.drawable.ic_clock, chain ? TINT_RELAY : TINT_WARN,
                title, description, "", kit.MUTED, () -> activity.together(url, chain ? "chain" : "schedule", item.optString("id")));
        }
    }
}
