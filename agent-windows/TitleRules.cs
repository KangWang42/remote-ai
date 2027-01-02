using System;
using System.Text.RegularExpressions;

namespace RemoteCli {

/// Deterministic title cleanup, secret redaction and category-prefix normalization.
/// Leaves ordinary user/tool titles untouched while preventing IPs, ports, credentials,
/// handover boilerplate and deep local paths from cluttering conversation lists.
internal static class TitleRules {
    static readonly Regex Ipv4WithPorts = new Regex(
        @"\b(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}(?::\d{1,5})?(?:\s+\d{2,5}(?:[-–]\d{1,5})?)*",
        RegexOptions.Compiled);
    static readonly Regex SecretToken = new Regex(
        @"\b(?:sk-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9]{12,}|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._~+/=-]{12,})\b",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);
    static readonly Regex SecretPair = new Regex(
        @"(?i)(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|token|密码|口令|密钥)\s*[:：=]\s*\S+",
        RegexOptions.Compiled);
    static readonly Regex SecretWordOnly = new Regex(
        @"(?i)(?:密码|口令|密钥|端口|账号|用户名|root|admin|ssh|password|passwd|pwd|port|user|host|ip)",
        RegexOptions.Compiled);
    static readonly Regex HandoverEnglish = new Regex(
        @"^Continue\s+(?:(?<proj>[A-Za-z0-9._-]{2,40})\s+)?conversation\s+handov(?:er|\.{3}|…)?\b.*$",
        RegexOptions.Compiled | RegexOptions.IgnoreCase);
    static readonly Regex HandoverChineseQuoted = new Regex(
        @"^【对话交接】[^\r\n]*?“(?<title>[^”]{2,60})”",
        RegexOptions.Compiled);
    static readonly Regex HandoverChinesePrefix = new Regex(
        @"^【对话交接】[^\r\n]*?(?:请接着处理[。.]?\s*)?",
        RegexOptions.Compiled);
    static readonly Regex DeepPath = new Regex(
        @"^(?:[A-Za-z]:\\|\\\\[^\\]+\\|/(?:Users|home|var|etc|opt|mnt|tmp)/|[^\s/\\:]{1,40}(?:\\[^\s/\\:]{1,40}){2,})(?<rest>.*)$",
        RegexOptions.Compiled);
    static readonly Regex TrailingJunk = new Regex(
        @"[。！!；;，,：:\s]+$",
        RegexOptions.Compiled);
    static readonly Regex CategorySeparator = new Regex(
        @"^(?:【(?<cat>[\u4e00-\u9fff]{2})】\s*|\[(?<cat>[\u4e00-\u9fff]{2})\]\s*|(?<cat>[\u4e00-\u9fff]{2})\s*(?:[·•・\|/]|[:：\-—–])\s*)(?<body>.+)$",
        RegexOptions.Compiled);

    /// True when `raw` carries an IP address, secret token or credential assignment.
    internal static bool HasSensitive(string raw) {
        if (String.IsNullOrWhiteSpace(raw)) return false;
        return Ipv4WithPorts.IsMatch(raw) || SecretToken.IsMatch(raw) || SecretPair.IsMatch(raw);
    }

    /// Replaces credentials, tokens and IPv4+port strings without changing harmless titles.
    internal static string RedactSecrets(string raw) {
        string text = Transcripts.Tidy(raw);
        if (text.Length == 0 || !HasSensitive(text)) return text;
        bool hasIp = Ipv4WithPorts.IsMatch(text);
        string stripped = SecretToken.Replace(text, " ");
        stripped = SecretPair.Replace(stripped, " ");
        stripped = Ipv4WithPorts.Replace(stripped, " ");
        string residual = Regex.Replace(SecretWordOnly.Replace(stripped, " "), @"[\s\p{P}\p{S}\d]+", "").Trim();
        if (residual.Length < 4) return hasIp ? "配置 · 服务器连接信息" : "配置 · 凭据与密钥信息";
        string safe = SecretToken.Replace(text, "[已隐藏]");
        safe = SecretPair.Replace(safe, m => {
            int sep = m.Value.IndexOfAny(new[] { ':', '：', '=' });
            return sep > 0 ? m.Value.Substring(0, sep + 1) + "[已隐藏]" : "[已隐藏]";
        });
        safe = Ipv4WithPorts.Replace(safe, "服务器");
        return Transcripts.Tidy(safe);
    }

    /// Cleans fallback display titles (secrets, handover boilerplate, deep local paths) while keeping normal titles as-is.
    internal static string Sanitize(string raw) {
        string text = Transcripts.Tidy(raw);
        if (text.Length == 0) return "";
        if (HasSensitive(text)) text = RedactSecrets(text);

        var en = HandoverEnglish.Match(text);
        if (en.Success) {
            string proj = en.Groups["proj"].Value.Trim();
            return proj.Length > 0 ? "续接 · " + proj + " 对话" : "续接 · 对话任务";
        }
        if (text.StartsWith("【对话交接】", StringComparison.Ordinal)) {
            string stripped = Handovers.StripAsk(raw ?? "");
            if (!stripped.StartsWith("【对话交接】", StringComparison.Ordinal) && stripped.Trim().Length > 0) {
                text = Transcripts.Tidy(stripped);
            } else {
                var quoted = HandoverChineseQuoted.Match(text);
                if (quoted.Success) {
                    text = Transcripts.Tidy(quoted.Groups["title"].Value);
                } else {
                    string rest = HandoverChinesePrefix.Replace(text, "").Trim();
                    text = rest.Length >= 2 ? Transcripts.Tidy(rest) : "续接 · 对话任务";
                }
            }
        }

        if (DeepPath.IsMatch(text)) {
            int space = text.IndexOf(' ');
            string pathPart = space > 0 ? text.Substring(0, space) : text;
            string tail = space > 0 ? text.Substring(space + 1).Trim() : "";
            string leaf = pathPart.TrimEnd('\\', '/');
            int slash = leaf.LastIndexOfAny(new[] { '\\', '/' });
            if (slash >= 0 && slash + 1 < leaf.Length) leaf = leaf.Substring(slash + 1);
            if (leaf.Length > 0) {
                text = tail.Length >= 4 ? Transcripts.Tidy(tail) : Transcripts.Tidy("文档 · " + leaf);
            }
        }

        return text;
    }

    /// Normalizes a model-generated title into clean `分类 · 动宾短语` formatting and ensures no secret leaks through.
    internal static string NormalizeOrganized(string title) {
        string text = Sanitize(title);
        if (text.Length == 0) return "";
        text = TrailingJunk.Replace(text, "").Trim();
        var m = CategorySeparator.Match(text);
        if (m.Success) {
            string cat = m.Groups["cat"].Value.Trim();
            string body = TrailingJunk.Replace(m.Groups["body"].Value.Trim(), "").Trim();
            if (cat.Length == 2 && body.Length > 0) text = cat + " · " + body;
        }
        return Transcripts.Tidy(text);
    }

    /// Whether a tool's own `named` title represents an explicit manual rename by the user that should stay ahead of
    /// AI-generated catalog titles. Only Claude Code's `customTitle` is strictly manual; Codex's `thread_name` and
    /// Antigravity's `conversation_summaries.db` title are auto-generated or raw first prompts.
    internal static bool KeepNative(string tool, string original, bool named) {
        if (!named || !String.Equals(tool, "claude", StringComparison.OrdinalIgnoreCase)) return false;
        string text = Transcripts.Tidy(original);
        if (text.Length == 0 || HasSensitive(text)) return false;
        if (HandoverEnglish.IsMatch(text) || text.StartsWith("【对话交接】", StringComparison.Ordinal)) return false;
        return true;
    }
}

}
