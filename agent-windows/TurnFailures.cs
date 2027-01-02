using System;
using System.Text;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// Classifies and redacts provider turn errors and unexpected process exits into concise, actionable Chinese
/// diagnostics so tokens/ANSI garbage never leak into chat timelines and users know how to recover.
public static class TurnFailures {
    public sealed class ClassifiedFailure {
        public string Kind { get; set; }
        public string Summary { get; set; }
        public string Hint { get; set; }
        public string Detail { get; set; }
    }

    static readonly Regex AnsiSeq = new Regex(@"\x1B(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1B]*(?:\x07|\x1B\\)|[@-Z\\-_])", RegexOptions.Compiled);
    static readonly Regex SecretPattern = new Regex(
        @"(?i)(?:Bearer\s+[A-Za-z0-9\-._~+/]+=*|\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{12,}\b|\bAIza[0-9A-Za-z_\-]{20,}\b|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b|\bxox[baprs]-[A-Za-z0-9\-]{12,}\b)",
        RegexOptions.Compiled);

    /// Strips ANSI escape sequences, redacts common credentials/tokens, collapses control characters, and caps length safely.
    public static string Redact(string text, int maxLen = 512) {
        if (String.IsNullOrEmpty(text)) return "";
        string cleaned = AnsiSeq.Replace(text, "");
        cleaned = SecretPattern.Replace(cleaned, "[REDACTED]");
        var sb = new StringBuilder(cleaned.Length);
        bool prevSpace = false;
        for (int i = 0; i < cleaned.Length; i++) {
            char ch = cleaned[i];
            if (ch == '\r' || ch == '\n' || ch == '\t') {
                if (!prevSpace && sb.Length > 0) { sb.Append(' '); prevSpace = true; }
                continue;
            }
            if (Char.IsControl(ch)) continue;
            if (ch == ' ') {
                if (!prevSpace && sb.Length > 0) { sb.Append(' '); prevSpace = true; }
                continue;
            }
            sb.Append(ch);
            prevSpace = false;
        }
        string result = sb.ToString().Trim();
        if (maxLen > 0 && result.Length > maxLen) return ProcessText.TruncateSafe(result, maxLen, "…");
        return result;
    }

    /// Classifies a raw turn error or process exit into a stable failure kind and user-facing recovery hint.
    public static ClassifiedFailure Classify(string rawError, int? exitCode = null) {
        string detail = Redact(rawError ?? "", 400);
        string lower = detail.ToLowerInvariant();

        if (MatchesAny(lower, "unauthorized", "invalid api key", "invalid_api_key", "authentication failed", "not authenticated",
                "login required", "please log in", "sign in", "session expired", "token expired", "http 401", "status 401", "status_code=401", "401 ")) {
            return Make("auth", "登录凭据已失效或未认证", "请在电脑端重新登录该工具后再试", detail);
        }
        if (MatchesAny(lower, "quota", "insufficient_quota", "billing", "credit balance", "usage limit", "limit reached", "out of credits", "额度", "配额")) {
            return Make("quota", "账号额度或配额已用尽", "可切换到其它可用 AI 或等待额度重置", detail);
        }
        if (MatchesAny(lower, "rate limit", "rate_limit", "too many requests", "http 429", "status 429", "429 ", "overloaded", "try again later", "throttl")) {
            return Make("rate_limit", "请求过于频繁或服务端繁忙", "请稍候片刻再重试", detail);
        }
        if (MatchesAny(lower, "context length", "context_length", "maximum context", "too many tokens", "token limit", "prompt is too long", "context window", "长度上限")) {
            return Make("context_limit", "上下文长度超出限制", "建议压缩上下文或新开一段对话继续", detail);
        }
        if (MatchesAny(lower, "model not found", "model_not_found", "unknown model", "unsupported model", "does not exist", "没有提供模型", "不能使用模型")) {
            return Make("model_unavailable", "当前所选模型不可用", "请切换模型或恢复为工具默认模型", detail);
        }
        if (MatchesAny(lower, "econnrefused", "econnreset", "etimedout", "enotfound", "network error", "fetch failed", "connection refused",
                "connection reset", "socket hang up", "tls", "ssl", "proxy", "dns", "timed out", "无法连接")) {
            return Make("network", "网络连接异常", "请检查电脑网络或代理设置后重试", detail);
        }
        if (MatchesAny(lower, "enoent", "command not found", "is not recognized", "找不到", "not found")) {
            return Make("not_found", "未找到工具或依赖命令", "请确认该 CLI 已正确安装并在 PATH 中", detail);
        }
        if (exitCode.HasValue && exitCode.Value != 0) {
            return Make("process_crash", "工具进程意外退出（代码 " + exitCode.Value + "）", "可以重试或重新打开对话", detail);
        }
        return Make("unknown", "", "", detail);
    }

    static string Transient(string lower) {
        if (Regex.IsMatch(lower, @"empty prompt")) return "内容是空的，没有发出";
        if (Regex.IsMatch(lower, @"tim(?:ed?[ -]?)out|deadline exceeded|超时")) return "等了太久，工具没有回应";
        if (Regex.IsMatch(lower, @"econn|disconnected|connection (?:lost|closed|reset|aborted|refused|dropped|terminated)|socket|stream (?:closed|ended|disconnected)|fetch failed|unexpected eof|broken pipe|连接断开|连接中断")) return "和工具的连接断开了";
        if (Regex.IsMatch(lower, @"process .{0,30}exit|exited|crash|进程退出|意外退出|工具已退出|子任务的对话已经结束")) return "工具意外退出了";
        if (Regex.IsMatch(lower, @"temporar(?:y|ily)|transient|service unavailable|try again|overloaded|\b5\d\d\b|临时错误|暂时不可用")) return "工具的服务暂时繁忙";
        return "";
    }
    public static bool Interrupted(string raw) {
        string lower = (raw ?? "").ToLowerInvariant();
        if (Regex.IsMatch(lower, @"permission|denied|forbidden|unauthori[sz]ed|not logged in|access rejected|\b40[13]\b|cancelled|canceled|interrupted by user|model.{0,30}(?:unavailable|invalid|not found|not supported)|权限|拒绝|用户停止|已停止|模型不可用|登录|额度|配额")) return false;
        string kind = Classify(raw).Kind;
        return kind == "network" || kind == "rate_limit" || kind == "unknown" && Transient(lower).Length > 0;
    }
    /// Keep provider details separate from the message shown on a failed turn.
    public static string FormatTurnError(string rawError, int? exitCode = null) {
        var info = Classify(rawError, exitCode);
        if (info.Kind != "quota" && info.Kind != "rate_limit") {
            string lower = info.Detail.ToLowerInvariant();
            if (Regex.IsMatch(lower, @"(?:session|conversation|thread).{0,30}(?:not found|does not exist|missing)|no (?:saved )?(?:session|conversation|thread) found")) return "找不到原来的对话";
            if (info.Kind == "network" || info.Kind == "unknown") {
                if (Regex.IsMatch(lower, @"[\u3400-\u9fff]")) return info.Detail;
                string temporary = Transient(lower);
                if (temporary.Length > 0) return temporary;
                if (info.Kind == "unknown") return "工具出错，没有完成这一轮";
            }
            return info.Summary + (String.IsNullOrEmpty(info.Hint) ? "" : "（" + info.Hint + "）");
        }
        if (String.IsNullOrEmpty(info.Detail)) return info.Summary + (String.IsNullOrEmpty(info.Hint) ? "" : "（" + info.Hint + "）");
        // Avoid duplicating the summary when the detail already contains it verbatim.
        bool duplicate = info.Detail.IndexOf(info.Summary, StringComparison.OrdinalIgnoreCase) >= 0;
        string head = duplicate ? info.Detail : info.Summary + "：" + info.Detail;
        if (!String.IsNullOrEmpty(info.Hint) && head.IndexOf(info.Hint, StringComparison.OrdinalIgnoreCase) < 0) {
            head = head + "（" + info.Hint + "）";
        }
        return ProcessText.TruncateSafe(head, 560, "…");
    }

    static ClassifiedFailure Make(string kind, string summary, string hint, string detail) {
        return new ClassifiedFailure { Kind = kind, Summary = summary, Hint = hint, Detail = detail };
    }

    static bool MatchesAny(string lower, params string[] needles) {
        if (String.IsNullOrEmpty(lower)) return false;
        for (int i = 0; i < needles.Length; i++) {
            if (lower.IndexOf(needles[i], StringComparison.Ordinal) >= 0) return true;
        }
        return false;
    }
}
}
