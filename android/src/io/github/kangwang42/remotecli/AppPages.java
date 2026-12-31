package io.github.kangwang42.remotecli;

import android.app.Dialog;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.InsetDrawable;
import android.graphics.drawable.LayerDrawable;
import android.text.Editable;
import android.text.InputType;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.webkit.CookieManager;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Agent 代理任务 (hand work out, answer, follow) and 我的. Each computer uses its own cookie. */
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
    private TextView send, target, project, level;
    private View ideas;
    private String selected = "", autonomy = "auto", draft = "", draftOpId = "";
    /** The projects the draft is for, in the order they were ticked; the first is the main one. */
    private final List<String> dirs = new ArrayList<>();
    /** `autoDir`: the computer finds the projects from the goal and `dirs` is empty. `picked`: they were chosen by hand. */
    private boolean autoDir, picked;
    private boolean pinned, sending, legacyOpen, pastOpen;
    private Runnable projectPanel;      // redraws the open sheet of projects when its computer answers anew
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
        JSONArray computers = activity.computers();
        expected = computers.length();
        page.addView(mine ? kit.head("我的", kit.text("设备连接与个人偏好", 14, kit.MUTED), refreshAction) : agentHead(refreshAction));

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

    /** The most projects a computer takes in one task ("teams-multi-dir"). */
    private static final int MOST_PROJECTS = 8;
    /** How many ended tasks are listed before 全部 is pressed. */
    private static final int PAST = 3;

    private static final class DeviceWork {
        final String url, name;
        WorkList teams, robots, schedules, chains;
        int revision;
        boolean readingTeams, teamsDirty;
        DeviceWork(String url, String name) { this.url = url; this.name = name; }
    }

    /** A longer name than the other tabs have: at the size of 工作台 it stays on one line beside two buttons. */
    private LinearLayout agentHead(View refreshAction) {
        LinearLayout head = kit.row(), titles = kit.column();
        TextView name = kit.bold("Agent", 26, kit.INK);
        kit.decorateHeading(name);
        name.setIncludeFontPadding(false);
        name.setLetterSpacing(-0.02f);
        titles.addView(name);
        titles.addView(kit.line("随时交代，多项目持续跟进", 13, kit.MUTED, false), kit.below(4));
        head.addView(titles, new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(refreshAction);
        if (expected > 0) head.addView(kit.circleAction(R.drawable.ic_more, "更多", false, this::moreTools));
        return head;
    }

    private void buildTogether(LinearLayout page, JSONArray computers) {
        for (int i = 0; i < computers.length(); i++) {
            JSONObject saved = computers.optJSONObject(i);
            if (saved == null) continue;
            String url = saved.optString("url");
            devices.put(url, new DeviceWork(url, saved.optString("name", MainActivity.host(url))));
        }
        if (devices.isEmpty()) {
            page.addView(kit.text("添加电脑后，就能派任务、回答问题和查看进展。", 14, kit.MUTED), kit.below(18));
            page.addView(kit.button("扫码添加电脑", 0, activity::scan), kit.below(12));
            return;
        }
        if (!devices.containsKey(selected)) {
            pinned = false;
            selectComputer(devices.keySet().iterator().next());
        }
        page.addView(dispatchCard(), kit.below(18));
        page.addView(ideas, kit.below(2));
        decisions = kit.column();
        running = kit.column();
        legacy = kit.column();
        legacyOpen = pastOpen = false;
        page.addView(decisions, kit.below(18));
        page.addView(running, kit.below(18));
        page.addView(legacy, kit.below(12));
        showSending();
        updateOptions();
    }

    /** One surface: what is to be done above the line; where, how freely, and the one solid button below it. */
    private LinearLayout dispatchCard() {
        LinearLayout card = kit.cardBox(22);
        card.setPadding(kit.dp(16), kit.dp(16), kit.dp(16), kit.dp(4));
        target = kit.line("", 12.5f, kit.MUTED, false);
        target.setPadding(0, 0, 0, kit.dp(6));
        target.setVisibility(devices.size() > 1 ? View.VISIBLE : View.GONE);
        card.addView(target);

        goal = new EditText(activity);
        goal.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        goal.setSingleLine(false);
        goal.setBackground(null);
        goal.setPadding(0, 0, 0, 0);
        goal.setHint("交代一件事，支持同时跟进多个项目…");
        goal.setHintTextColor(kit.MUTED);
        goal.setTextColor(kit.INK);
        goal.setTextSize(15);
        goal.setLineSpacing(kit.dp(4), 1f);
        goal.setMinHeight(kit.dp(48));
        goal.setMinLines(2);
        goal.setMaxLines(4);
        goal.setGravity(Gravity.TOP | Gravity.START);
        goal.setText(draft);
        goal.setSelection(draft.length());
        goal.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence text, int start, int count, int after) { }
            public void onTextChanged(CharSequence text, int start, int before, int count) {
                if (draft.contentEquals(text)) return;
                draft = text.toString();
                draftOpId = "";
                showIdeas();
                showProject();
            }
            public void afterTextChanged(Editable text) { }
        });
        card.addView(goal, new LinearLayout.LayoutParams(-1, -2));

        View divider = new View(activity);
        divider.setBackgroundColor(kit.dividerColor());
        LinearLayout.LayoutParams line = new LinearLayout.LayoutParams(-1, kit.hairline());
        line.topMargin = kit.dp(12);
        line.bottomMargin = kit.dp(4);
        card.addView(divider, line);

        LinearLayout foot = kit.row(), choices = kit.row();
        project = quiet("选择项目 ▾", 13, kit.INK, kit.subSurface(), kit.cardBorder(), 8, () -> { if (!sending) pickProjects(dirs); });
        // What a 360dp screen leaves beside the level and the button; wider screens give the name the rest.
        int spare = activity.getResources().getDisplayMetrics().widthPixels - kit.dp(360);
        project.setMaxWidth(kit.dp(106) + Math.max(0, Math.min(spare, kit.dp(130))));
        choices.addView(project);
        level = quiet("全托管 ▾", 13, kit.MUTED, kit.subSurface(), kit.cardBorder(), 8, () -> { if (!sending) pickLevel(); });
        LinearLayout.LayoutParams beside = new LinearLayout.LayoutParams(-2, -2);
        beside.leftMargin = kit.dp(6);
        choices.addView(level, beside);
        foot.addView(choices, new LinearLayout.LayoutParams(0, -2, 1));
        send = quiet("派给 Agent", 14, kit.onSolidInk(), kit.solidInk(), 0, 4, this::dispatch);
        send.setPadding(kit.dp(14), 0, kit.dp(14), 0);
        LinearLayout.LayoutParams end = new LinearLayout.LayoutParams(-2, -2);
        end.leftMargin = kit.dp(8);
        foot.addView(send, end);
        card.addView(foot);

        HorizontalScrollView scroll = new HorizontalScrollView(activity);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = kit.row();
        scroll.addView(row);
        idea(row, "全局跟进", () -> template("查看本机所有正在进行的对话和任务进展，汇总卡点并帮我接着推进。重点：", "auto"));
        idea(row, "多项目并行", this::manyTemplate);
        idea(row, "多线开发", () -> template("把开发任务拆成独立模块并行实现，合并后跑测试并汇报。需求：", "auto"));
        idea(row, "文档审查", () -> template("请交叉审查项目文档，列出矛盾、遗漏和修改建议，先不改文件。", "semi"));
        idea(row, "好价巡检", () -> template("比较各平台到手价，低于目标价时告诉我，不下单。商品与目标价：", "semi"));
        ideas = scroll;
        return card;
    }

    /** A pill that looks small and is pressed over 48dp: `inset` is what it stays short of that above and below. */
    private TextView quiet(String label, float size, int ink, int fill, int stroke, int inset, Runnable action) {
        TextView view = kit.medium(label, size, ink);
        view.setSingleLine(true);
        view.setEllipsize(TextUtils.TruncateAt.END);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(kit.dp(48));
        view.setMinWidth(kit.dp(48));
        dress(view, fill, stroke, inset, action);
        Motion.springPress(view, 0.96f);
        return view;
    }

    private void dress(TextView view, int fill, int stroke, int inset, Runnable action) {
        view.setBackground(new InsetDrawable(kit.hairlineShape(fill, stroke, 99), 0, kit.dp(inset), 0, kit.dp(inset)));
        kit.press(view, action);
        view.setPadding(kit.dp(10), 0, kit.dp(10), 0);      // (a new background brings its own padding)
    }

    private void idea(LinearLayout row, String label, Runnable action) {
        TextView view = quiet(label, 12.5f, kit.MUTED, kit.BG, kit.cardBorder(), 9, () -> { if (!sending) action.run(); });
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        if (row.getChildCount() > 0) lp.leftMargin = kit.dp(6);
        row.addView(view, lp);
    }

    private void showIdeas() { ideas.setVisibility(draft.isEmpty() && !sending ? View.VISIBLE : View.GONE); }

    private void selectComputer(String url) {
        if (!url.equals(selected)) {
            selected = url;
            dirs.clear();
            autoDir = picked = false;
            draftOpId = "";
        }
    }

    private boolean manyProjects(String url) { return bench.featuresOf(url).contains("teams-multi-dir"); }
    private boolean findsProjects(String url) { return bench.featuresOf(url).contains("teams-auto-dir"); }

    private void updateOptions() {
        // A failed request or a draft with a destination must never silently move to another PC.
        if (!pinned && !sending && draftOpId.isEmpty() && (draft.isEmpty() || dirs.isEmpty() && !autoDir)) {
            for (String url : devices.keySet()) {
                if ("".equals(bench.connectionProblem(url))) { selectComputer(url); break; }
            }
        }
        if (!sending) settleProjects();
        target.setText("发到 " + devices.get(selected).name);
        showProject();
        level.setText(levelName(autonomy) + " ▾");
        level.setContentDescription("自治档位，当前为" + levelName(autonomy));
        level.setVisibility(bench.featuresOf(selected).contains("teams-autonomy") ? View.VISIBLE : View.GONE);
    }

    /** Projects chosen by hand stay; otherwise the computer finds them, or an older one gets its first project. */
    private void settleProjects() {
        List<String> folders = bench.workspacesOf(selected), kept = new ArrayList<>(dirs);
        kept.retainAll(folders);
        if (draft.isEmpty() && !folders.isEmpty() && kept.isEmpty()) picked = false;
        if (findsProjects(selected)) {
            // A draft that was already sent once keeps its destination, so that a retry is the same task.
            if (!picked && draftOpId.isEmpty()) useAuto(true);
        } else if (!bench.featuresOf(selected).isEmpty()) {
            useAuto(false);     // (no features at all is a computer that has not answered, not an older one)
        }
        if (autoDir || folders.isEmpty() || !dirs.isEmpty() && !draft.isEmpty()) return;
        if (kept.size() > 1 && !manyProjects(selected)) kept.subList(1, kept.size()).clear();
        if (kept.isEmpty()) kept.add(folders.get(0));
        choose(kept);
    }

    /** The pill of projects. In automatic mode it only hints at the names in the goal; the computer decides. */
    private void showProject() {
        List<String> shown = autoDir ? mentioned(bench.workspacesOf(selected), draft) : dirs;
        int size = shown.size();
        String some = size == 1 ? shown.get(0) : size + " 个项目";
        project.setText((autoDir ? size == 0 ? "自动选项目" : "自动 · " + some : size == 0 ? "选择项目" : some) + " ▾");
        project.setTextColor(size > (autoDir ? 0 : 1) ? kit.accentInk() : kit.INK);
        String names = TextUtils.join("、", shown);
        project.setContentDescription("选择项目，" + (autoDir ? "当前为自动选项目" + (size == 0 ? "" : "，任务中提到" + names)
            : size == 0 ? "尚未选择" : "当前为" + names) + "，电脑：" + devices.get(selected).name);
    }

    /** The projects named in the text, longest name first; a name inside a longer one that matched is not counted. */
    static List<String> mentioned(List<String> folders, String text) {
        List<String> names = new ArrayList<>(new LinkedHashSet<>(folders)), found = new ArrayList<>();
        names.sort((a, b) -> b.length() - a.length());
        String rest = text.toLowerCase(Locale.ROOT);
        for (String name : names) {
            String key = name.trim().toLowerCase(Locale.ROOT);
            if (key.isEmpty() || !rest.contains(key)) continue;
            found.add(name);
            rest = rest.replace(key, "\n");
        }
        return found;
    }

    /** Between automatic and chosen projects the draft becomes another task, as with other projects. */
    private void useAuto(boolean on) {
        if (autoDir == on) return;
        autoDir = on;
        dirs.clear();
        draftOpId = "";
    }

    /** Another set of projects makes the draft another task: a retry must not reuse the first one's ID. */
    private void choose(List<String> chosen) {
        if (dirs.equals(chosen)) return;
        List<String> next = new ArrayList<>(chosen);
        autoDir = false;
        dirs.clear();
        dirs.addAll(next);
        draftOpId = "";
    }

    /** The sheet of projects: ticked and confirmed where the computer takes several, otherwise a tap decides. */
    private void pickProjects(List<String> suggested) {
        final Dialog dialog = new Dialog(activity);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        final String[] at = {selected}, drawn = {null};
        final Set<String> picks = new LinkedHashSet<>(suggested);
        LinearLayout box = kit.column();
        box.setPadding(kit.dp(16), kit.dp(8), kit.dp(16), kit.dp(16));
        GradientDrawable back = new GradientDrawable();
        back.setColor(kit.BG);
        float round = kit.dp(24);
        back.setCornerRadii(new float[]{round, round, round, round, 0, 0, 0, 0});
        box.setBackground(back);
        View grip = new View(activity);
        grip.setBackground(kit.shape(Kit.tint(kit.MUTED, 97), 0, 3));
        LinearLayout.LayoutParams middle = new LinearLayout.LayoutParams(kit.dp(38), kit.dp(5));
        middle.gravity = Gravity.CENTER_HORIZONTAL;
        box.addView(grip, middle);

        LinearLayout heading = kit.row();
        heading.setMinimumHeight(kit.dp(48));
        LinearLayout titles = kit.column();
        titles.addView(kit.bold("选择项目", 17, kit.INK));
        final TextView hint = kit.line("可单选，也可一次勾选多个项目，最多 " + MOST_PROJECTS + " 个", 12, kit.MUTED, false);
        titles.addView(hint, kit.below(2));
        heading.addView(titles, new LinearLayout.LayoutParams(0, -2, 1));
        TextView all = kit.medium("全选", 14, kit.accentInk());
        all.setGravity(Gravity.CENTER);
        all.setMinHeight(kit.dp(48));
        all.setMinWidth(kit.dp(48));
        heading.addView(all);
        box.addView(heading, kit.below(4));

        final LinearLayout machines = kit.row();
        if (devices.size() > 1) {
            HorizontalScrollView strip = new HorizontalScrollView(activity);
            strip.setHorizontalScrollBarEnabled(false);
            strip.addView(machines);
            LinearLayout.LayoutParams under = kit.below(0);
            under.bottomMargin = kit.dp(4);
            box.addView(strip, under);
        }
        final int most = activity.getResources().getDisplayMetrics().heightPixels / 2;
        ScrollView scroll = new ScrollView(activity) {
            @Override protected void onMeasure(int width, int height) {
                if (MeasureSpec.getMode(height) == MeasureSpec.EXACTLY) { super.onMeasure(width, height); return; }
                int room = MeasureSpec.getMode(height) == MeasureSpec.AT_MOST ? Math.min(most, MeasureSpec.getSize(height)) : most;
                super.onMeasure(width, MeasureSpec.makeMeasureSpec(room, MeasureSpec.AT_MOST));
            }
        };
        final LinearLayout list = kit.cardBox(20);
        scroll.addView(list);
        box.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        final Runnable[] commit = new Runnable[1];
        final TextView confirm = kit.button("确认", 0, () -> commit[0].run());
        box.addView(confirm, kit.below(12));

        // Nothing ticked is the automatic mode, unless this computer's projects were being chosen by hand.
        final java.util.function.BooleanSupplier auto = () ->
            picks.isEmpty() && findsProjects(at[0]) && (autoDir || !at[0].equals(selected));
        final Runnable automatic = () -> {
            dialog.dismiss();
            pinned = true;
            selectComputer(at[0]);
            picked = false;
            useAuto(true);
            updateOptions();
        };
        commit[0] = () -> {
            if (auto.getAsBoolean()) { automatic.run(); return; }
            if (picks.isEmpty()) return;
            dialog.dismiss();
            pinned = true;
            selectComputer(at[0]);
            picked = true;
            choose(new ArrayList<>(picks));
            updateOptions();
        };
        final Runnable[] draw = new Runnable[1];
        draw[0] = () -> {
            final List<String> folders = bench.workspacesOf(at[0]);
            final boolean many = manyProjects(at[0]), finds = findsProjects(at[0]);
            String why = bench.connectionProblem(at[0]);
            // Called again whenever the computer answers: rows are rebuilt only for something new.
            String now = at[0] + "\n" + folders + many + finds + autoDir + why + picks;
            if (now.equals(drawn[0])) return;
            if (!folders.isEmpty()) picks.retainAll(folders);
            drawn[0] = at[0] + "\n" + folders + many + finds + autoDir + why + picks;
            machines.removeAllViews();
            for (DeviceWork device : devices.values()) {
                boolean on = device.url.equals(at[0]), ready = "".equals(bench.connectionProblem(device.url));
                TextView machine = quiet(device.name, 13, on ? kit.accentInk() : ready ? kit.INK : kit.MUTED,
                    on ? kit.accentSoft() : kit.PANEL, on ? 0 : kit.cardBorder(), 7, () -> {
                        if (device.url.equals(at[0])) return;
                        at[0] = device.url;
                        picks.clear();
                        if (device.url.equals(selected)) picks.addAll(dirs);
                        if (!"".equals(bench.connectionProblem(device.url))) bench.refresh();
                        draw[0].run();
                    });
                machine.setMaxWidth(kit.dp(180));
                machine.setSelected(on);
                machine.setContentDescription(device.name + (on ? "，已选中" : "") + (ready ? "" : "，未连接"));
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
                if (machines.getChildCount() > 0) lp.leftMargin = kit.dp(6);
                machines.addView(machine, lp);
            }
            final boolean automatically = auto.getAsBoolean();
            hint.setVisibility(many ? View.VISIBLE : View.GONE);
            list.removeAllViews();
            if (finds) {
                LinearLayout row = kit.row(), says = kit.column();
                row.setMinimumHeight(kit.dp(60));
                row.setPadding(kit.dp(16), kit.dp(8), kit.dp(16), kit.dp(8));
                says.addView(kit.title("自动选项目", 15.5f, kit.INK, automatically));
                says.addView(kit.text("按任务内容自动匹配一个或多个项目", 12, kit.MUTED), kit.below(2));
                row.addView(says, new LinearLayout.LayoutParams(0, -2, 1));
                View mark = kit.icon(R.drawable.ic_check, automatically ? kit.accentInk() : Color.TRANSPARENT, 20);
                ((LinearLayout.LayoutParams) mark.getLayoutParams()).leftMargin = kit.dp(10);
                row.addView(mark);
                row.setSelected(automatically);
                row.setContentDescription("自动选项目，按任务内容自动匹配一个或多个项目" + (automatically ? "，已选中" : ""));
                kit.press(row, automatic);
                list.addView(row);
            }
            if (folders.isEmpty()) {
                addRowMessage(list, why == null ? "正在读取项目…" : why.isEmpty() ? "请先在电脑端添加项目" : why, kit.MUTED);
            }
            for (String folder : folders) {
                boolean on = picks.contains(folder);
                if (list.getChildCount() > 0) list.addView(kit.insetDivider(16));
                LinearLayout row = kit.row();
                row.setMinimumHeight(kit.dp(54));
                row.setPadding(kit.dp(16), kit.dp(8), kit.dp(16), kit.dp(8));
                row.addView(kit.title(folder, 15.5f, kit.INK, on), new LinearLayout.LayoutParams(0, -2, 1));
                boolean main = many && picks.size() > 1 && folder.equals(picks.iterator().next());
                if (main) row.addView(kit.text("主项目", 12, kit.MUTED));
                View mark = many ? kit.tintedTile(R.drawable.ic_check, on ? kit.solidInk() : kit.PANEL, on ? kit.onSolidInk() : kit.PANEL, 22, 11)
                    : kit.icon(R.drawable.ic_check, on ? kit.accentInk() : Color.TRANSPARENT, 20);
                if (many && !on) mark.setBackground(kit.shape(kit.PANEL, Kit.tint(kit.MUTED, 120), 11));
                ((LinearLayout.LayoutParams) mark.getLayoutParams()).leftMargin = kit.dp(10);
                row.addView(mark);
                row.setSelected(on);
                row.setContentDescription(folder + (on ? "，已选中" : "") + (main ? "，主项目" : ""));
                kit.press(row, () -> {
                    if (!many) { picks.clear(); picks.add(folder); commit[0].run(); return; }
                    if (!picks.remove(folder)) {
                        if (picks.size() >= MOST_PROJECTS) { toast("一次最多 " + MOST_PROJECTS + " 个项目"); return; }
                        picks.add(folder);
                    }
                    draw[0].run();
                });
                list.addView(row);
            }
            boolean full = picks.size() == folders.size();
            all.setVisibility(many && folders.size() > 1 && folders.size() <= MOST_PROJECTS ? View.VISIBLE : View.GONE);
            all.setText(full ? "清空" : "全选");
            kit.press(all, () -> { if (full) picks.clear(); else picks.addAll(folders); draw[0].run(); });
            confirm.setVisibility(many && !folders.isEmpty() ? View.VISIBLE : View.GONE);
            confirm.setText(picks.size() > 1 ? "确认 · " + picks.size() + " 个项目" : "确认");
            boolean ready = automatically || !picks.isEmpty();
            confirm.setEnabled(ready);
            confirm.setAlpha(ready ? 1f : .45f);
        };
        draw[0].run();
        projectPanel = draw[0];
        dialog.setOnDismissListener(gone -> { if (projectPanel == draw[0]) projectPanel = null; });
        if (bench.workspacesOf(at[0]).isEmpty()) bench.refresh();
        dialog.setContentView(box);
        dialog.show();
        Window window = dialog.getWindow();
        if (window == null) return;
        window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        window.setDimAmount(0.36f);
        window.setLayout(-1, -2);
        window.setGravity(Gravity.BOTTOM);
        Motion.riseIn(box, kit.dp(36), 0);
    }

    private static String levelName(String value) {
        return "manual".equals(value) ? "手动" : "semi".equals(value) ? "半托管" : "全托管";
    }

    private void pickLevel() {
        String[] levels = {"auto", "semi", "manual"};
        String[] says = {"自己拆派、推进到完成", "关键节点停下来等你确认", "先列计划，你同意后再做"};
        for (int i = 0; i < levels.length; i++) if (levels[i].equals(autonomy)) says[i] = "当前使用 · " + says[i];
        kit.sheet("自治档位", "", new String[]{"全托管", "半托管", "手动"}, says, -1, i -> {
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

    /** Work over several projects at any time: named in the goal, or ticked where the computer does not find them. */
    private void manyTemplate() {
        boolean many = manyProjects(selected);
        boolean single = !autoDir && !many && !bench.featuresOf(selected).isEmpty();
        template(single ? "按模块拆分推进这个项目，并汇总结果：" : "同时跟进多个项目，按项目拆分推进并分别汇总结果：", "auto");
        if (!autoDir && many) pickProjects(dirs);
    }

    /** What is needed now and then, on the computer it is for. */
    private void moreTools() {
        String[] actions = {"robot", "handoff", "many", "schedule", "chain", "team"};
        kit.sheet("更多", "", new String[]{"新建定时自动任务", "转发对话", "同时提问", "定时提问", "自动接力", "讨论与方案对比"},
            null, -1, i -> activity.pick("选择电脑", bench.reachable(), url -> activity.together(url, actions[i])));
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
        send.setText(sending ? "派出中…" : "派给 Agent");
        send.setAlpha(sending ? .5f : 1f);
        goal.setEnabled(!sending);
        showIdeas();
    }

    private void dispatch() {
        if (sending) return;
        String text = draft.trim(), url = selected, mode = autonomy;
        List<String> folders = new ArrayList<>(dirs);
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
        if (!can.contains("teams")) { toast("这台电脑不支持 Agent 任务，请更新电脑端"); return; }
        if (tools.isEmpty()) { toast("没有可自动使用的聊天工具，请检查电脑端的登录与 AI 设置"); return; }
        if (!can.contains("teams-roster") && tools.size() < 2) { toast("这台电脑需要两个可用的聊天工具才能接任务"); return; }
        boolean auto = autoDir && can.contains("teams-auto-dir");
        if (!auto && (folders.isEmpty() || !bench.workspacesOf(url).containsAll(folders))) { toast("请选择项目"); pickProjects(dirs); return; }
        if (folders.size() > 1 && !can.contains("teams-multi-dir")) {
            toast("这台电脑一次只能跟进一个项目，请选一个或更新电脑端");
            pickProjects(folders.subList(0, 1));
            return;
        }
        if (draftOpId.isEmpty()) draftOpId = newId();
        String itemId = draftOpId;
        int request = generation;
        sending = true;
        showSending();
        postWork(url, "team_start", op -> {
            JSONObject item = new JSONObject().put("id", itemId).put("mode", "lead").put("goal", text);
            if (auto) item.put("auto_dir", true); else item.put("dir", folders.get(0));
            if (folders.size() > 1) item.put("dirs", new JSONArray(folders));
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
        if (projectPanel != null) projectPanel.run();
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
        LinearLayout tasks = kit.cardBox(20), chats = kit.cardBox(20), robots = kit.cardBox(20), ended = kit.cardBox(20), notices = kit.column();
        List<Runnable> past = new ArrayList<>();
        boolean reading = false;
        for (DeviceWork device : devices.values()) {
            String why = bench.connectionProblem(device.url);
            if (device.teams == null && device.robots == null && why != null && !why.isEmpty()) {
                notice(notices, device, why, kit.MUTED);
                continue;
            }
            reading |= device.teams == null || device.robots == null;
            if (device.teams != null) {
                if (!device.teams.error.isEmpty()) notice(notices, device, "Agent 任务读取失败：" + device.teams.error, kit.BAD);
                teamRows(tasks, ended, past, device);
            }
            if (device.robots != null) {
                if (!device.robots.error.isEmpty()) notice(notices, device, "自动任务读取失败：" + device.robots.error, kit.BAD);
                robotRows(robots, device);
                chatRows(chats, device);        // (once it is known which of them the automatic tasks show)
            }
        }
        section("进行中", tasks);
        section("进行中的对话", chats);
        section("定时自动任务", robots);
        for (int i = 0; i < past.size() && (pastOpen || i < PAST); i++) past.get(i).run();
        if (past.size() > PAST) {
            TextView more = kit.medium(pastOpen ? "收起 ▴" : "全部 " + past.size() + " 项 ▾", 13, kit.MUTED);
            more.setGravity(Gravity.CENTER);
            more.setMinHeight(kit.dp(48));
            kit.press(more, () -> { pastOpen = !pastOpen; drawWork(); });
            ended.addView(kit.insetDivider(16));
            ended.addView(more);
        }
        section("已结束", ended);
        if (reading) notice(notices, null, "正在读取…", kit.MUTED);
        else if (running.getChildCount() == 0 && decisions.getChildCount() == 0 && notices.getChildCount() == 0) notice(notices, null, "还没有任务", kit.MUTED);
        if (notices.getChildCount() > 0) running.addView(notices);

        int waiting = decisions.getChildCount();
        decisions.setVisibility(waiting == 0 ? View.GONE : View.VISIBLE);
        if (waiting > 0) {
            LinearLayout heading = kit.row();
            heading.setPadding(kit.dp(4), 0, kit.dp(4), 0);
            heading.addView(kit.semibold("待我拍板", 14, kit.INK));
            LinearLayout.LayoutParams beside = new LinearLayout.LayoutParams(-2, -2);
            beside.leftMargin = kit.dp(8);
            heading.addView(kit.statusPill(String.valueOf(waiting), kit.BAD, kit.badSoft(), 0), beside);
            decisions.addView(heading, 0);
        }
    }

    private void section(String title, LinearLayout card) {
        if (card.getChildCount() == 0) return;
        TextView heading = kit.semibold(title, 14, kit.INK);
        heading.setPadding(kit.dp(4), 0, kit.dp(4), 0);
        running.addView(heading, kit.below(running.getChildCount() == 0 ? 0 : 20));
        running.addView(card, kit.below(8));
    }

    private void notice(LinearLayout notices, DeviceWork device, String text, int color) {
        TextView line = kit.text(device != null && devices.size() > 1 ? device.name + " · " + text : text, 13, color);
        line.setPadding(kit.dp(4), kit.dp(10), kit.dp(4), 0);
        notices.addView(line);
    }

    /** The projects of a task: `dirs` where it has several, `dir` from a computer that knows only one.
     *  With `auto_dir` and no `dirs` yet, `dir` is only where the computer starts looking. */
    private static String projectsOf(JSONObject item) {
        JSONArray many = item.optJSONArray("dirs");
        int size = many == null ? 0 : many.length();
        if (size > 2) return many.optString(0) + " 等 " + size + " 个项目";
        if (size == 0 && item.optBoolean("auto_dir")) return "自动选项目";
        if (size == 2) return many.optString(0) + " · " + many.optString(1);
        return size == 1 ? many.optString(0) : item.optString("dir");
    }

    /** Where a task is: its computer, when there are several, and its projects. */
    private List<String> placeOf(DeviceWork device, JSONObject item) {
        List<String> meta = new ArrayList<>();
        if (devices.size() > 1) meta.add(device.name);
        String projects = projectsOf(item);
        if (!projects.isEmpty()) meta.add(projects);
        return meta;
    }

    private void taskRow(LinearLayout card, String title, List<String> meta, TextView state, Runnable open) {
        if (card.getChildCount() > 0) card.addView(kit.insetDivider(16));
        LinearLayout row = kit.column();
        row.setMinimumHeight(kit.dp(64));
        row.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout top = kit.row();
        top.addView(kit.title(title, 15, kit.INK, false), new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams right = new LinearLayout.LayoutParams(-2, -2);
        right.leftMargin = kit.dp(10);
        top.addView(state, right);
        row.addView(top);
        if (!meta.isEmpty()) {
            TextView line = kit.text(TextUtils.join(" · ", meta), 12.5f, kit.MUTED);
            line.setMaxLines(2);
            line.setEllipsize(TextUtils.TruncateAt.END);
            row.addView(line, kit.below(3));
        }
        kit.press(row, open);
        row.setPadding(kit.dp(16), kit.dp(12), kit.dp(14), kit.dp(12));
        card.addView(row);
    }

    private TextView asksPill(String label) { return kit.statusPill(label, kit.BAD, kit.badSoft(), 0); }
    private TextView worksPill(String label) { return kit.statusPill(label, kit.goodInk(), kit.goodSoft(), kit.goodDot()); }
    private TextView restsPill(String label) { return kit.statusPill(label, kit.MUTED, kit.RAISED, 0); }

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
        TextView toggle = kit.text("旧版定时提问与接力 " + count + (legacyOpen ? " ▴" : " ▾"), 12.5f, kit.MUTED);
        toggle.setMinHeight(kit.dp(48));
        toggle.setGravity(Gravity.CENTER_VERTICAL);
        kit.press(toggle, () -> { legacyOpen = !legacyOpen; drawLegacy(); });
        toggle.setPadding(kit.dp(4), 0, kit.dp(4), 0);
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

    /** What waits for the owner. Pressing the question opens the task; its answers go into the box returned. */
    private Answers decision(DeviceWork device, JSONObject item, String type, String title, String status, String note) {
        String id = item.optString("id");
        return decision(placeOf(device, item), title, status, note, () -> activity.together(device.url, type, id));
    }

    private Answers decision(List<String> meta, String title, String status, String note, Runnable open) {
        boolean failed = "执行失败".equals(status);
        LinearLayout card = kit.cardBox(18), inner = kit.column();
        LayerDrawable edge = new LayerDrawable(new Drawable[]{new ColorDrawable(failed ? kit.BAD : kit.busyDot())});
        edge.setLayerWidth(0, kit.dp(3));
        edge.setLayerGravity(0, Gravity.START | Gravity.FILL_VERTICAL);
        inner.setBackground(edge);
        inner.setPadding(kit.dp(3), 0, 0, 0);
        LinearLayout body = kit.column();
        LinearLayout heading = kit.row();
        LinearLayout where = kit.row();
        String place = TextUtils.join(" · ", meta);
        if (!place.isEmpty()) {
            TextView badge = kit.statusPill(place, kit.MUTED, kit.subSurface(), 0);
            badge.setEllipsize(TextUtils.TruncateAt.END);
            where.addView(badge);
        }
        heading.addView(where, new LinearLayout.LayoutParams(0, -2, 1));
        TextView state = kit.semibold(status, 12.5f, failed ? kit.BAD : kit.busyInk());
        LinearLayout.LayoutParams right = new LinearLayout.LayoutParams(-2, -2);
        right.leftMargin = kit.dp(10);
        heading.addView(state, right);
        heading.addView(kit.icon(R.drawable.ic_chevron, Kit.tint(kit.MUTED, 150), 14));
        body.addView(heading);
        body.addView(kit.line(title, 13, kit.MUTED, false), kit.below(8));
        body.addView(kit.medium(note, 15, kit.INK), kit.below(3));
        kit.press(body, open);
        body.setPadding(kit.dp(13), kit.dp(12), kit.dp(12), kit.dp(14));
        inner.addView(body);
        Answers answers = new Answers(kit.column());
        inner.addView(answers.box);
        card.addView(inner);
        decisions.addView(card, kit.below(8));
        return answers;
    }

    /** The answers under one question: two short ones share a line, a long one has its own. */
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
                if (!activity.showing("together") || !devices.containsKey(url)) return;
                if (request == generation) toast(result == null ? error : success);
                // Re-read even after a timeout: the question may have changed on another device.
                refresh("together");
            });
        });
        button.setPadding(kit.dp(single ? 20 : 12), kit.dp(8), kit.dp(single ? 20 : 12), kit.dp(8));
        Motion.springPress(button, 0.97f);
        button.setEnabled(!acting.contains(key));
        if (!button.isEnabled()) button.setAlpha(.5f);
        answers.add(button, label.length() <= 8, single);
    }

    private void teamDecision(DeviceWork device, JSONObject team, List<JSONObject> waiting, boolean confirm) {
        String state = team.optString("state"), id = team.optString("id"), url = device.url;
        boolean paused = "paused".equals(state), failed = "failed".equals(state), choose = "choose".equals(state);
        if (!confirm && waiting.isEmpty() && !paused && !failed && !choose) return;
        String title = team.optString("goal", "Agent 任务");
        String key = url + "\nteam\n" + id;
        for (JSONObject task : waiting) {
            String question = task.optString("question");
            String subject = task.optString("title");
            if (!subject.isEmpty()) question = subject + (question.isEmpty() ? "" : " · " + question);
            if (question.isEmpty()) question = team.optString("note");
            Answers answers = decision(device, team, "team", title, "等你回答", question.isEmpty() ? "打开详情查看子任务问题" : question);
            JSONArray choices = task.optJSONArray("choices");
            String taskId = task.optString("task_id"), askId = task.isNull("ask_id") ? "" : task.optString("ask_id");
            if (!bench.featuresOf(url).contains("teams-answer") || taskId.isEmpty() || choices == null) continue;
            for (int i = 0; i < choices.length(); i++) {
                final int idx = i;
                String choice = choices.optString(i);
                if (choice.isEmpty()) continue;
                actionButton(answers, choice, false, url, key + "\n" + taskId, "team_answer", op -> {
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
            : failed ? "打开详情查看失败原因" : "正在等待你的确认";
        Answers answers = decision(device, team, "team", title, status, note);
        if (paused && !"decision".equals(team.optString("phase"))) {
            actionButton(answers, "继续", true, url, key, "team_resume", op -> op.put("team", id), "已继续");
        }
    }

    /** The tasks under way into `tasks`; each ended one is left in `past` as what adds its row to `ended`. */
    private void teamRows(LinearLayout tasks, LinearLayout ended, List<Runnable> past, DeviceWork device) {
        JSONArray items = device.teams.items;
        String url = device.url;
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item == null) continue;
            String id = item.optString("id"), state = item.optString("state", "failed"), mode = item.optString("mode");
            boolean confirm = item.optBoolean("confirm") || "confirm".equals(state) || bench.teamNeedsConfirmation(url, id, state);
            String kind = AggregateSessions.teamKind(state, item.optString("phase"), confirm);
            JSONArray pieces = item.optJSONArray("tasks");
            List<JSONObject> waiting = new ArrayList<>();
            int total = pieces == null ? 0 : pieces.length(), done = 0;
            for (int n = 0; n < total; n++) {
                JSONObject task = pieces.optJSONObject(n);
                if (task == null) continue;
                if ("waiting".equals(task.optString("state"))) waiting.add(task);
                else if ("completed".equals(task.optString("state"))) done++;
            }
            teamDecision(device, item, waiting, confirm);

            List<String> meta = placeOf(device, item);
            if (!"lead".equals(mode)) meta.add(AggregateSessions.teamModeLabel(mode));
            if (!"compare".equals(mode) && (item.has("autonomy") || bench.featuresOf(url).contains("teams-autonomy"))) {
                meta.add(levelName(item.optString("autonomy")));
            }
            if ("review".equals(mode) || "panel".equals(mode)) meta.add("第 " + item.optInt("round", 1) + " / " + item.optInt("rounds", 3) + " 轮");
            if (total > 0) meta.add(done + "/" + total + " 项");
            boolean over = AggregateSessions.isPast(kind);
            boolean failed = "team-failed".equals(kind);
            boolean asks = !over && (confirm || !waiting.isEmpty());
            String label = failed ? "执行失败" : asks ? "待拍板" : AggregateSessions.label(kind);
            TextView pill = failed || asks || "team-choose".equals(kind) ? asksPill(label)
                : over || "team-paused".equals(kind) ? restsPill(label) : worksPill(label);
            Runnable add = () -> taskRow(over ? ended : tasks, item.optString("goal", "Agent 任务"), meta, pill,
                () -> activity.together(url, "team", id));
            if (over) past.add(add); else add.run();
        }
    }

    private void robotRows(LinearLayout card, DeviceWork device) {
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
                Answers answers = decision(device, robot, "robot", title, confirm ? "待决定" : "执行失败", reason);
                if (failed && !confirm && !active) {
                    actionButton(answers, "重试", true, url, url + "\nrobot\n" + id, "robot_run", op -> op.put("robot", id), "已开始重试");
                }
            }
            List<String> meta = placeOf(device, robot);
            if (robot.optBoolean("on") && robot.optLong("next") > 0) {
                meta.add("下次 " + android.text.format.DateFormat.format("MM-dd HH:mm", robot.optLong("next")));
            }
            if (!robot.isNull("check") && !robot.optString("check").trim().isEmpty()) meta.add("带预检");
            if (robot.has("autonomy")) meta.add(levelName(robot.optString("autonomy")));
            TextView pill = confirm ? asksPill("待拍板") : active ? worksPill("运行中") : failed ? asksPill("上次失败")
                : restsPill(robot.optBoolean("on") ? "已启用" : "once".equals(robot.optString("kind")) && last != null ? "已执行" : "已停用");
            taskRow(card, title, meta, pill, () -> activity.together(url, "robot", id));
        }
    }

    /** Conversations beside the Agent tasks: one that asks joins 待我拍板, one at work is a row. */
    private void chatRows(LinearLayout card, DeviceWork device) {
        Set<String> robots = new HashSet<>(), asking = new HashSet<>();
        for (int i = 0; i < device.robots.items.length(); i++) {
            JSONObject robot = device.robots.items.optJSONObject(i), last = robot == null ? null : robot.optJSONObject("last");
            if (last == null || last.optString("terminal").isEmpty()) continue;
            robots.add(last.optString("terminal"));
            if ("confirm".equals(robot.optString("state"))) asking.add(last.optString("terminal"));
        }
        for (AggregateSessions.Thing chat : bench.activeChatsOf(device.url)) {
            AggregateSessions.Entry entry = chat.entry;
            boolean asks = "confirm".equals(chat.kind);
            // The list of automatic tasks is read less often: a question it does not show yet is shown here.
            if ((asks ? asking : robots).contains(entry.id)) continue;
            List<String> meta = new ArrayList<>();
            if (devices.size() > 1) meta.add(device.name);
            if (!entry.place().isEmpty()) meta.add(entry.place());
            meta.add(entry.toolName());
            Runnable open = () -> bench.openChat(chat);
            if (asks) decision(meta, entry.shownTitle(), AggregateSessions.label(chat.kind), Workbench.chatNote(entry), open);
            else taskRow(card, entry.shownTitle(), meta, worksPill("运行中"), open);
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
