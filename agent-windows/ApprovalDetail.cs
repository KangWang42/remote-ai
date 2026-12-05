using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Extracts clean shell command previews and risk metadata from tool permission prompts so desktop and mobile UIs
/// can highlight dangerous operations and clamp overly verbose payloads cleanly.
public static class ApprovalDetail {
    public sealed class ApprovalInfo {
        public string Command { get; set; }
        public string Risk { get; set; }
        public string RiskReason { get; set; }
        public string Preview { get; set; }
        public string Full { get; set; }
    }

    static readonly Regex RmRf = new Regex(@"(?i)(?:^|[;&|]\s*|\s)(?:rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|rm\s+--recursive\b.*--force|remove-item\b[^\r\n]*-(?:recurse|r)\b[^\r\n]*-(?:force|fo)|rd\s+/s\s+/q|rmdir\s+/s\s+/q|del\s+/f\s+/s\s+/q)", RegexOptions.Compiled);
    static readonly Regex GitForce = new Regex(@"(?i)\bgit\s+(?:push\b[^\r\n]*(?:--force(?:-with-lease)?|\s-f(?:\s|$))|reset\s+--hard\b|clean\s+-[a-z]*f[a-z]*d|clean\s+-[a-z]*d[a-z]*f)", RegexOptions.Compiled);
    static readonly Regex PipeExec = new Regex(@"(?i)\b(?:curl|wget|irm|invoke-restmethod|invoke-webrequest)\b[^\r\n]*\|\s*(?:sh|bash|zsh|pwsh|powershell|iex|invoke-expression)\b", RegexOptions.Compiled);
    static readonly Regex Elevated = new Regex(@"(?i)(?:^|[;&|]\s*)\s*(?:sudo|runas)\s+|\bchmod\s+-R\s+777\b|\b(?:mkfs|fdisk|diskpart|format\s+[a-z]:)\b|\bdd\s+if=", RegexOptions.Compiled);
    static readonly Regex DropSql = new Regex(@"(?i)\bdrop\s+(?:database|table|schema)\b|\btruncate\s+table\b", RegexOptions.Compiled);

    /// Inspects an ask prompt's kind/title/text, unpacking JSON shell inputs, detecting high-risk shell commands,
    /// and creating a bounded 4-line / 512-char preview when the full text is long.
    public static ApprovalInfo Inspect(string kind, string title, string text) {
        string raw = text ?? "";
        string command = "";
        bool sandboxDisabled = false;
        string display = raw;

        if (raw.Length > 0 && raw.TrimStart().StartsWith("{", StringComparison.Ordinal)) {
            Dictionary<string, object> parsed = TryParseObject(raw);
            if (parsed != null) {
                object cmdObj;
                if (parsed.TryGetValue("command", out cmdObj) && cmdObj is string && !String.IsNullOrWhiteSpace((string)cmdObj)) {
                    command = ((string)cmdObj).Trim();
                    object sandboxObj;
                    if (parsed.TryGetValue("dangerouslyDisableSandbox", out sandboxObj) && true.Equals(sandboxObj)) {
                        sandboxDisabled = true;
                    }
                    var extras = new List<string>();
                    if (sandboxDisabled) extras.Add("已请求关闭沙箱保护");
                    object descObj;
                    if (parsed.TryGetValue("description", out descObj) && descObj is string) {
                        string desc = ((string)descObj).Trim();
                        if (desc.Length > 0 && (title == null || title.IndexOf(desc, StringComparison.Ordinal) < 0)) {
                            extras.Add(desc);
                        }
                    }
                    display = extras.Count > 0 ? String.Join("\n", extras.ToArray()) + "\n" + command : command;
                }
            }
        } else if (kind == "command" || IsShellTitle(title)) {
            command = ExtractCommandLine(raw);
        }

        string risk = "normal";
        string riskReason = "";
        string target = command.Length > 0 ? command : raw;
        if (sandboxDisabled) {
            risk = "high";
            riskReason = "该命令请求关闭沙箱保护";
        } else if (kind == "command" || command.Length > 0 || IsShellTitle(title)) {
            if (RmRf.IsMatch(target)) { risk = "high"; riskReason = "包含强制递归删除命令"; }
            else if (GitForce.IsMatch(target)) { risk = "high"; riskReason = "包含会覆盖或清空历史的 Git 操作"; }
            else if (PipeExec.IsMatch(target)) { risk = "high"; riskReason = "包含从网络下载并直接执行的管道命令"; }
            else if (Elevated.IsMatch(target)) { risk = "high"; riskReason = "包含提权、磁盘或高危权限变更命令"; }
            else if (DropSql.IsMatch(target)) { risk = "high"; riskReason = "包含删库或删表操作"; }
        }

        string full = ProcessText.TruncateSafe(display, 4000, "…");
        string preview = BuildPreview(full, 512, 4);
        return new ApprovalInfo {
            Command = ProcessText.TruncateSafe(command, 1000, "…"),
            Risk = risk,
            RiskReason = riskReason,
            Preview = preview,
            Full = full
        };
    }

    /// Returns a 4-line / maxChars surrogate-safe preview, or empty string when `detail` already fits in full.
    public static string BuildPreview(string detail, int maxChars = 512, int maxLines = 4) {
        if (String.IsNullOrEmpty(detail)) return "";
        string normalized = detail.Replace("\r\n", "\n").Replace('\r', '\n');
        string[] lines = normalized.Split('\n');
        bool clippedByLines = lines.Length > maxLines;
        string head = clippedByLines ? String.Join("\n", lines, 0, maxLines) : normalized;
        bool clippedByChars = head.Length > maxChars;
        if (!clippedByLines && !clippedByChars) return "";
        string sliced = clippedByChars ? ProcessText.SliceSafeChars(head, maxChars).TrimEnd() : head.TrimEnd();
        return sliced + "…";
    }

    static bool IsShellTitle(string title) {
        if (String.IsNullOrEmpty(title)) return false;
        string lower = title.ToLowerInvariant();
        return lower == "bash" || lower == "shell" || lower == "terminal" || lower == "powershell"
            || lower.IndexOf("运行命令", StringComparison.Ordinal) >= 0
            || lower.IndexOf("execute", StringComparison.Ordinal) >= 0;
    }

    static string ExtractCommandLine(string raw) {
        if (String.IsNullOrEmpty(raw)) return "";
        string trimmed = raw.Trim();
        // If there are multiple lines (e.g. description + command), inspect the full block for commands.
        return trimmed;
    }

    static Dictionary<string, object> TryParseObject(string raw) {
        try {
            var ser = new JavaScriptSerializer();
            return ser.Deserialize<Dictionary<string, object>>(raw);
        } catch {
            return null;
        }
    }
}
}
