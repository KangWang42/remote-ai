using System;

namespace RemoteCli {
/// Per-terminal multi-signal status adjudicator combining Hook, OSC 7501, and OSC 0/2 Window Title evidence
/// with authority precedence, silence fallback, settled-turn anti-reopen protection, and stale decay.
public sealed class StatusAdjudicator {
    /// Sustained hook silence after which OSC 7501 may take over from a stuck hook state (2 minutes).
    public const long HookSilenceFallbackMs = 2 * 60 * 1000;
    /// Non-structured non-idle states without fresh evidence decay to stale/unverifiable after 30 minutes.
    public const long StaleAfterMs = 30 * 60 * 1000;

    public sealed class Resolution {
        public string Status { get; set; }
        public string Source { get; set; }
        public string Ask { get; set; }
        public bool Stale { get; set; }
    }

    readonly string tool;
    string hookStatus = "";
    long hookAt;
    long hookDoneAt;

    string oscStatus = "";
    string oscAsk = "";
    long oscAt;
    long oscWorkingSince;

    string titleStatus = "";
    long titleAt;

    public StatusAdjudicator(string tool) {
        this.tool = (tool ?? "").Trim().ToLowerInvariant();
    }

    static string Normalize(string raw) {
        string s = (raw ?? "").Trim().ToLowerInvariant();
        if (s == "waiting") return "idle";
        if (s == "busy" || s == "confirm" || s == "idle") return s;
        return "";
    }

    public void ObserveHook(string status, long nowMs) {
        string norm = Normalize(status);
        if (norm.Length == 0) return;
        hookStatus = norm;
        hookAt = nowMs;
        if (norm == "idle") hookDoneAt = nowMs;
    }

    public void ObserveOsc7501(string status, string ask, long nowMs) {
        string norm = Normalize(status);
        if (norm.Length == 0) {
            oscStatus = "";
            oscAsk = "";
            oscAt = nowMs;
            oscWorkingSince = 0;
            return;
        }
        if (norm == "busy" && oscStatus != "busy") oscWorkingSince = nowMs;
        else if (norm != "busy") oscWorkingSince = 0;
        oscStatus = norm;
        oscAsk = ask ?? "";
        oscAt = nowMs;
    }

    public void ObserveTitle(string status, long nowMs) {
        string norm = Normalize(status);
        if (norm.Length == 0) return;
        titleStatus = norm;
        titleAt = nowMs;
    }

    /// Resolves the authoritative status for a PTY terminal at `nowMs`.
    public Resolution Resolve(long nowMs) {
        string status = "";
        string source = "";
        string ask = "";
        long observedAt = 0;

        bool hasHook = hookStatus.Length > 0;
        bool hasOsc = oscStatus.Length > 0;
        bool hasTitle = titleStatus.Length > 0;

        if (hasHook) {
            status = hookStatus;
            source = "hook";
            observedAt = hookAt;

            if (hasOsc && oscStatus != hookStatus) {
                bool yieldToOsc = false;
                // agy has no PermissionRequest hook: OSC 7501 confirm immediately overrides hook busy.
                if (tool == "agy" && hookStatus == "busy" && oscStatus == "confirm") {
                    yieldToOsc = true;
                } else if (hookStatus == "idle") {
                    // A settled hook turn only yields to OSC work that began strictly after the hook settled.
                    if (oscStatus == "confirm" && oscAt > hookDoneAt) yieldToOsc = true;
                    else if (oscStatus == "busy" && oscWorkingSince > hookDoneAt && nowMs - hookAt >= HookSilenceFallbackMs) yieldToOsc = true;
                } else if (tool == "opencode") {
                    // OpenCode's OSC 7501 covers all sessions in the folder: only global idle can override a silent hook.
                    if (oscStatus == "idle" && nowMs - hookAt >= HookSilenceFallbackMs) yieldToOsc = true;
                } else if (nowMs - hookAt >= HookSilenceFallbackMs && oscAt > hookAt) {
                    yieldToOsc = true;
                }
                if (yieldToOsc) {
                    status = oscStatus;
                    source = "osc7501";
                    ask = oscAsk;
                    observedAt = oscAt;
                }
            }
        } else if (hasOsc) {
            status = oscStatus;
            source = "osc7501";
            ask = oscAsk;
            observedAt = oscAt;
        } else if (hasTitle) {
            status = titleStatus;
            source = "title";
            observedAt = titleAt;
        }

        bool stale = (status == "busy" || status == "confirm") && observedAt > 0 && nowMs - observedAt > StaleAfterMs;
        return new Resolution {
            Status = status,
            Source = source,
            Ask = status == "confirm" ? ask : "",
            Stale = stale
        };
    }
}
}
