using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace RemoteCli {
/// Quota-aware automatic resume & cross-AI failover coordinator (multi-instance, no globals).
/// Inspired by T3 Code's UsageLimitRecoveryWorker combined with Remote AI's local quota telemetry:
/// 1) Arms a one-shot idempotent wake-up at `resetAtMs` when a turn fails due to `quota`/`rate_limit`
///    (guarding against expired timestamps and >24h stale windows so retry loops never happen).
/// 2) Recommends a headroom-available peer tool and builds a token-budgeted portable handoff prompt
///    (preserving initial ask, recent turns, trailing command error output, and never truncating the new ask).
public sealed class LimitRecovery {
    public const long MaxOverdueArmMs = 24L * 60L * 60L * 1000L;
    public const int DefaultHandoffBudgetChars = 16000;

    public sealed class Armed {
        public string TerminalId = "";
        public string Tool = "";
        public string RunId = "";
        public long ResetAtMs;
        public long FailedAtMs;
        public bool AutoResume;
        public bool Fired;
        public string DeliveryId = "";
    }

    public sealed class FailoverCandidate {
        public string Tool = "";
        public double PrimaryUsedPercent;
        public string Reason = "";
    }

    readonly object gate = new object();
    readonly Dictionary<string, Armed> armedByTerminal = new Dictionary<string, Armed>(StringComparer.Ordinal);

    /// Arms recovery for a terminal that failed with quota/rate_limit. Returns null if ineligible.
    public Armed Arm(string terminalId, string tool, string runId, long failedAtMs, long resetAtMs, bool autoResume, long nowMs) {
        if (String.IsNullOrEmpty(terminalId) || String.IsNullOrEmpty(runId)) return null;
        // Reject already-expired windows reported alongside a fresh failure to prevent infinite retry loops.
        if (resetAtMs <= failedAtMs) return null;
        if (nowMs - resetAtMs > MaxOverdueArmMs) return null;
        lock (gate) {
            Armed existing;
            if (armedByTerminal.TryGetValue(terminalId, out existing)
                && existing.RunId == runId
                && existing.ResetAtMs == resetAtMs) {
                return existing;
            }
            var item = new Armed {
                TerminalId = terminalId,
                Tool = tool ?? "",
                RunId = runId,
                ResetAtMs = resetAtMs,
                FailedAtMs = failedAtMs,
                AutoResume = autoResume,
                Fired = false,
                DeliveryId = "limit-resume:" + terminalId + ":" + runId + ":" + resetAtMs
            };
            armedByTerminal[terminalId] = item;
            return item;
        }
    }

    public void Clear(string terminalId) {
        if (String.IsNullOrEmpty(terminalId)) return;
        lock (gate) armedByTerminal.Remove(terminalId);
    }

    /// Returns all armed items whose reset window has now elapsed and marks them fired once.
    public List<Armed> TakeDue(long nowMs) {
        var due = new List<Armed>();
        lock (gate) {
            foreach (var item in armedByTerminal.Values) {
                if (item.AutoResume && !item.Fired && item.ResetAtMs <= nowMs) {
                    item.Fired = true;
                    due.Add(item);
                }
            }
        }
        return due;
    }

    /// Earliest upcoming wake timestamp (ms since epoch), or 0 when idle (zero-polling hint).
    public long NextWakeAtMs() {
        long earliest = 0;
        lock (gate) {
            foreach (var item in armedByTerminal.Values) {
                if (!item.AutoResume || item.Fired) continue;
                if (earliest == 0 || item.ResetAtMs < earliest) earliest = item.ResetAtMs;
            }
        }
        return earliest;
    }

    /// Picks the best available peer chat tool with healthy quota headroom (<90% primary pool used).
    /// Ignores expired windows (`resets <= nowSeconds`) so already-reset limits never cause false blocks,
    /// and prefers tools with verified healthy windows over tools reporting an error/unauthenticated `why`.
    public static FailoverCandidate PickFailoverTool(
        string currentTool,
        IEnumerable<string> availableChatTools,
        IEnumerable<Dictionary<string, object>> quotaReadings,
        long? nowSeconds = null) {
        long nowSec = nowSeconds ?? (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        var usedByTool = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        var unknownByTool = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (quotaReadings != null) {
            foreach (var entry in quotaReadings) {
                if (entry == null) continue;
                object tObj, wObj, whyObj;
                if (!entry.TryGetValue("tool", out tObj) || !(tObj is string)) continue;
                string toolName = (string)tObj;
                string why = entry.TryGetValue("why", out whyObj) && whyObj != null ? Convert.ToString(whyObj).Trim() : "";
                double maxPrimary = 0;
                int activePrimary = 0;
                if (entry.TryGetValue("windows", out wObj) && wObj is System.Collections.IEnumerable) {
                    foreach (object w in (System.Collections.IEnumerable)wObj) {
                        var wd = w as Dictionary<string, object>;
                        if (wd == null) continue;
                        object gObj, uObj, rObj;
                        string grp = wd.TryGetValue("group", out gObj) && gObj != null ? Convert.ToString(gObj) : "";
                        if (!String.IsNullOrEmpty(grp)) continue; // primary pool only
                        long resets = 0;
                        if (wd.TryGetValue("resets", out rObj) && rObj != null) {
                            double rNum;
                            if (Double.TryParse(Convert.ToString(rObj, CultureInfo.InvariantCulture), NumberStyles.Float, CultureInfo.InvariantCulture, out rNum)) {
                                resets = rNum > 100000000000 ? (long)(rNum / 1000) : (long)rNum;
                            }
                        }
                        if (resets > 0 && resets <= nowSec) continue; // expired window has already reset
                        if (wd.TryGetValue("used", out uObj) && uObj != null) {
                            double u;
                            if (Double.TryParse(Convert.ToString(uObj, CultureInfo.InvariantCulture), NumberStyles.Float, CultureInfo.InvariantCulture, out u)) {
                                activePrimary++;
                                if (u > maxPrimary) maxPrimary = u;
                            }
                        }
                    }
                }
                if (activePrimary == 0 && why.Length > 0) unknownByTool.Add(toolName);
                else usedByTool[toolName] = maxPrimary;
            }
        }

        FailoverCandidate bestKnown = null;
        FailoverCandidate bestUnknown = null;
        foreach (string candidate in (availableChatTools ?? new string[0])) {
            if (String.IsNullOrEmpty(candidate) || String.Equals(candidate, currentTool, StringComparison.OrdinalIgnoreCase)) continue;
            if (unknownByTool.Contains(candidate)) {
                if (bestUnknown == null) {
                    bestUnknown = new FailoverCandidate {
                        Tool = candidate,
                        PrimaryUsedPercent = 0,
                        Reason = "额度状态未知，作为备选"
                    };
                }
                continue;
            }
            double used = usedByTool.ContainsKey(candidate) ? usedByTool[candidate] : 0;
            if (used >= 90.0) continue;
            if (bestKnown == null || used < bestKnown.PrimaryUsedPercent) {
                bestKnown = new FailoverCandidate {
                    Tool = candidate,
                    PrimaryUsedPercent = used,
                    Reason = used > 0 ? String.Format("主池已用 {0:0}%，余量充足", used) : "当前无明显限额占用"
                };
            }
        }
        return bestKnown ?? bestUnknown;
    }

    /// Builds a token-budgeted portable handoff prompt that preserves the original request,
    /// recent turns, and trailing command outcomes without ever truncating `newUserPrompt`.
    public static string BuildPortableHandoff(
        string sourceTool,
        IList<KeyValuePair<string, string>> turns,
        string newUserPrompt,
        int historyBudgetChars = DefaultHandoffBudgetChars) {
        int budget = Math.Max(1024, Math.Min(64000, historyBudgetChars));
        var selected = new List<string>();
        int used = 0;

        if (turns != null && turns.Count > 0) {
            // Always prioritize the first user turn so the overarching goal stays intact.
            string first = FormatTurn(turns[0], 1200);
            if (first.Length <= budget) {
                selected.Add(first);
                used += first.Length + 2;
            }
            var tail = new List<string>();
            for (int i = turns.Count - 1; i >= 1; i--) {
                string formatted = FormatTurn(turns[i], 2000);
                if (used + formatted.Length + 2 > budget) break;
                tail.Add(formatted);
                used += formatted.Length + 2;
            }
            tail.Reverse();
            if (turns.Count > 1 + tail.Count) {
                selected.Add(String.Format("…（已按预算省略中间 {0} 条历史，必要时可检查当前工作区文件）…", turns.Count - 1 - tail.Count));
            }
            selected.AddRange(tail);
        }

        string header = "【对话交接 · 来自 " + (sourceTool ?? "AI") + "】\n" + String.Join("\n\n", selected);
        string req = (newUserPrompt ?? "").Trim();
        if (req.Length == 0) req = "请接手并继续完成上述未尽任务。";
        return header + "\n\n【现在的要求】\n" + req;
    }

    static string FormatTurn(KeyValuePair<string, string> turn, int maxChars) {
        string role = String.IsNullOrEmpty(turn.Key) ? "note" : turn.Key;
        string body = (turn.Value ?? "").Trim();
        if (body.Length > maxChars) {
            body = ProcessText.FoldHeadTail(body, maxChars);
        }
        return "[" + role + "] " + body;
    }
}
}
