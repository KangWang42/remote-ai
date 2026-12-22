package io.github.kangwang42.remotecli;

import java.util.ArrayList;
import java.util.List;

/**
 * Pure-Java declarative shell capability descriptor (`grants`), hot-swap safety parser,
 * and 4-step network diagnostics formatter shared by the Android thin shell and JVM tests.
 */
final class ShellGrants {
    static final long FOREGROUND_DUAL_RACE_MS = 150L;
    static final long PAGE_COVER_FALLBACK_MS = 900L;
    /** What a page may put on the clipboard: an amount one system call carries, and only while the phone is in use. */
    static final int CLIPBOARD_CHARS = 300_000;
    static final long CLIPBOARD_AFTER_USE_MS = 8000L;

    static final class SwapSafety {
        final boolean safe;
        final String reason;

        SwapSafety(boolean safe, String reason) {
            this.safe = safe;
            this.reason = reason == null ? "" : reason;
        }
    }

    static List<String> buildGrants(boolean canDictate, boolean hasNotifications) {
        List<String> out = new ArrayList<>();
        out.add("native.storage");
        out.add("native.clipboard");
        out.add("native.haptics");
        out.add("native.file.share");
        out.add("native.file.pick");
        out.add("native.qr.scan");
        out.add("native.route.select");
        out.add("native.terminal.keyrail");
        out.add("native.pdf.view");
        if (canDictate) out.add("native.speech.dictation");
        if (hasNotifications) out.add("native.notifications");
        return out;
    }

    static String descriptorJson(String shellVersion, String bundleGeneration, boolean canDictate, boolean hasNotifications) {
        List<String> grants = buildGrants(canDictate, hasNotifications);
        StringBuilder sb = new StringBuilder(256);
        sb.append("{\"platform\":\"android\",\"shellVersion\":\"").append(escape(shellVersion))
            .append("\",\"bundleGeneration\":\"").append(escape(bundleGeneration))
            .append("\",\"grants\":[");
        for (int i = 0; i < grants.size(); i++) {
            if (i > 0) sb.append(',');
            sb.append('"').append(escape(grants.get(i))).append('"');
        }
        sb.append("]}");
        return sb.toString();
    }

    /**
     * Evaluates the JSON string returned by `window.RemoteAiConsoleSwapSafe()`.
     * Legacy pages returning null/"null"/empty are treated as safe to swap.
     */
    static SwapSafety evaluateSwapSafetyJson(String raw) {
        if (raw == null) return new SwapSafety(true, "");
        String trimmed = raw.trim();
        if (trimmed.isEmpty() || "null".equals(trimmed) || "\"null\"".equals(trimmed)) {
            return new SwapSafety(true, "");
        }
        // WebView.evaluateJavascript wraps string results in quotes with escaped inner quotes.
        if (trimmed.startsWith("\"") && trimmed.endsWith("\"") && trimmed.length() >= 2) {
            trimmed = trimmed.substring(1, trimmed.length() - 1).replace("\\\"", "\"").replace("\\\\", "\\");
        }
        boolean blocked = trimmed.contains("\"safe\":false") || trimmed.contains("\"safe\": false");
        if (!blocked) return new SwapSafety(true, "");
        if (trimmed.contains("unsent_draft")) return new SwapSafety(false, "unsent_draft");
        if (trimmed.contains("open_modal")) return new SwapSafety(false, "open_modal");
        if (trimmed.contains("active_upload")) return new SwapSafety(false, "active_upload");
        if (trimmed.contains("active_dictation")) return new SwapSafety(false, "active_dictation");
        return new SwapSafety(false, "busy");
    }

    /** Builds a clean, copyable 4-step network diagnostics report without leaking passwords or cookies. */
    static String formatDiagnosticsReport(
        String computerName,
        String savedOrigin,
        String activeOrigin,
        String routeSummary,
        String environmentId,
        int routeCount,
        String lastIssue
    ) {
        StringBuilder sb = new StringBuilder(320);
        sb.append("Remote AI 连接诊断\n");
        sb.append("1. 目标电脑：").append(nonEmpty(computerName, "未命名电脑")).append('\n');
        sb.append("2. 当前线路：").append(nonEmpty(routeSummary, "直连"))
            .append("（共 ").append(Math.max(1, routeCount)).append(" 条候选路由）\n");
        sb.append("3. 活动地址：").append(redactOrigin(activeOrigin))
            .append(" / 主地址：").append(redactOrigin(savedOrigin)).append('\n');
        sb.append("4. 实例标识：").append(nonEmpty(environmentId, "尚未握手"))
            .append(" · 最近状态：").append(nonEmpty(lastIssue, "正常"));
        return sb.toString();
    }

    static String redactOrigin(String url) {
        if (url == null || url.trim().isEmpty()) return "未连接";
        String clean = url.trim();
        int hash = clean.indexOf('#');
        if (hash >= 0) clean = clean.substring(0, hash);
        int query = clean.indexOf('?');
        if (query >= 0) clean = clean.substring(0, query);
        if (clean.matches("^https?://[^/]+/c/[a-f0-9]{20}(/.*)?$")) {
            return "公共中转 (/c/****)";
        }
        return clean;
    }

    private static String nonEmpty(String value, String fallback) {
        return value == null || value.trim().isEmpty() ? fallback : value.trim();
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "").replace("\r", "");
    }
}
