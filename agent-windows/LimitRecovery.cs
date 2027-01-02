using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using JsonMap = System.Collections.Generic.Dictionary<string, object>;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Per-agent recovery journal. Only sanitized context is kept across an update.
public sealed class LimitRecovery {
    public const long MaxOverdueArmMs = 24L * 60L * 60L * 1000L;
    public sealed class Armed {
        public string TerminalId = "", Tool = "", RunId = "", Session = "", DeliveryId = "";
        public string State = "paused", Error = "", Target = "", Suggest = "", Prompt = "";
        public double Remaining;
        public long ResetAtMs, FailedAtMs;
        public bool Tried, Fired, AutoWait;
    }
    public sealed class FailoverCandidate {
        public string Tool = "";
        public double PrimaryUsedPercent;
        public string Reason = "";
    }
    sealed class Journal {
        public bool Automatic;
        public Dictionary<string, Armed> Items = new Dictionary<string, Armed>();
    }
    readonly object gate = new object();
    readonly string file;
    readonly Journal journal = new Journal();
    public LimitRecovery(string directory = null) {
        if (directory == null) { journal.Automatic = true; return; }
        file = Path.Combine(directory, "limit-recovery.json");
        if (!File.Exists(file)) { journal.Automatic = true; return; }
        try {
            var saved = new JavaScriptSerializer().Deserialize<Journal>(File.ReadAllText(file));
            if (saved == null || saved.Items == null) return;
            journal.Automatic = saved.Automatic;
            foreach (var pair in saved.Items) {
                var row = pair.Value;
                if (row == null || pair.Key != row.TerminalId || String.IsNullOrEmpty(row.RunId)) continue;
                if (row.State == "switching") { row.State = "failed"; row.Error = "电脑端已重启，请重试"; row.Tried = true; }
                journal.Items[pair.Key] = row;
            }
        } catch (ArgumentException) { } catch (IOException) { } catch (InvalidOperationException) { } catch (UnauthorizedAccessException) { }
    }
    void Save() {
        if (file == null) return;
        File.WriteAllText(file + ".tmp", new JavaScriptSerializer().Serialize(journal));
        if (File.Exists(file)) File.Replace(file + ".tmp", file, null); else File.Move(file + ".tmp", file);
    }
    public bool Automatic {
        get { lock (gate) return journal.Automatic; }
        set {
            lock (gate) {
                journal.Automatic = value;
                if (!value) foreach (var row in journal.Items.Values.Where(r => r.AutoWait && r.State == "waiting")) {
                    row.AutoWait = false; row.State = "paused"; row.Tried = true;
                }
                Save();
            }
        }
    }
    public Armed Get(string id) { lock (gate) { Armed row; return journal.Items.TryGetValue(id, out row) ? row : null; } }
    public object View(string id) {
        lock (gate) {
            var row = Get(id);
            if (row == null) return null;
            return new { tool = row.Tool, state = row.State, run = row.RunId, resets = row.ResetAtMs / 1000,
                suggest = row.Suggest, remaining = row.Remaining, auto = journal.Automatic, target = row.Target, error = row.Error };
        }
    }
    public void Put(Armed row) {
        lock (gate) { journal.Items[row.TerminalId] = row; Save(); }
    }
    public void Clear(string id) { lock (gate) { if (journal.Items.Remove(id)) Save(); } }
    public Armed Arm(string terminalId, string tool, string runId, long failedAtMs, long resetAtMs, bool autoResume, long nowMs, bool automatic = false) {
        if (String.IsNullOrEmpty(terminalId) || String.IsNullOrEmpty(runId)) return null;
        if (autoResume && (resetAtMs <= failedAtMs || nowMs - resetAtMs > MaxOverdueArmMs)) return null;
        lock (gate) {
            var row = Get(terminalId);
            if (row == null || row.RunId != runId) row = new Armed { TerminalId = terminalId, Tool = tool, RunId = runId,
                FailedAtMs = failedAtMs, ResetAtMs = resetAtMs, DeliveryId = "limit-resume:" + terminalId + ":" + runId + ":" + resetAtMs };
            if (!row.Fired) {
                row.State = autoResume ? "waiting" : "paused";
                row.AutoWait = autoResume && automatic;
                row.Target = row.Error = "";
            }
            Put(row);
            return row;
        }
    }
    public Armed[] Waiting() {
        lock (gate) return journal.Items.Values.Where(x => x.State == "waiting" && !x.Fired).ToArray();
    }
    public bool Fire(Armed row, long nowMs) {
        lock (gate) {
            if (Get(row.TerminalId) != row || row.State != "waiting" || row.Fired || row.ResetAtMs > nowMs
                || nowMs - row.ResetAtMs > MaxOverdueArmMs) return false;
            // Persist before dispatch. If the process exits between dispatch and acknowledgement, never replay it.
            row.Tried = row.Fired = true;
            row.State = "failed";
            row.Target = "";
            row.Error = "续发结果未知，请检查对话";
            Save();
            return true;
        }
    }
    public long NextWakeAtMs() {
        lock (gate) return journal.Items.Values.Where(x => x.State == "waiting" && !x.Fired).Select(x => x.ResetAtMs).DefaultIfEmpty(0).Min();
    }
    public static bool Exhausted(string how, string text) {
        if (how != "failed" && how != "done" || String.IsNullOrWhiteSpace(text)) return false;
        if (Regex.IsMatch(text, @"rate[ _-]?limit|too many requests|限流|请求过于频繁", RegexOptions.IgnoreCase)) return false;
        return Teams.QuotaStop(text) || how == "failed" && TurnFailures.Classify(text).Kind == "quota";
    }
    // Defer ambiguous streaming prefixes until the complete message distinguishes a quota notice from prose.
    static readonly string[] QuotaPrefixes = {
        "quota reached", "quota exceeded", "quota exhausted", "usage limit reached", "usage limit exceeded",
        "out of credits", "credit balance is too low", "upgrade your plan", "upgrade your subscription",
        "hit your ", "额度已用完", "额度已用尽", "额度用完", "额度用尽", "已达上限", "已达到上限", "已达使用上限", "已达到使用上限"
    };
    internal static bool BodyStarted(string text) {
        string part = text.TrimStart();
        if (part.Length == 0 || Exhausted("done", part)) return false;
        if (part.Length > 80) return true;
        foreach (string lead in new[] { "individual ", "your ", "you've ", "you’ve ", "you have ", "you ", "您的", "你的" }) {
            if (lead.StartsWith(part, StringComparison.OrdinalIgnoreCase)) return false;
            if (part.StartsWith(lead, StringComparison.OrdinalIgnoreCase)) { part = part.Substring(lead.Length); break; }
        }
        return !part.StartsWith("hit your ", StringComparison.OrdinalIgnoreCase)
            && !QuotaPrefixes.Any(p => p.StartsWith(part, StringComparison.OrdinalIgnoreCase));
    }
    internal static string Clean(string value, int size) {
        string safe = Regex.Replace(value ?? "", @"(?is)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)", "[已隐藏]");
        safe = Regex.Replace(safe, @"(?i)\b(?:api[_-]?key|authorization|password|secret|[\w-]*token)\b[\x22']?\s*[:=]\s*[^\r\n]+", "[已隐藏]");
        return TurnFailures.Redact(safe, size).Replace(Handovers.AskMarker, "原要求");
    }
    public const string Instruction = "先查看检查点和 git diff，核对已完成的工作，不要重做。";
    public static string Prompt(TerminalAgent.SessionInfo source, List<Dictionary<string, object>> messages,
                                string checkpoint, string last, string request) {
        var rows = messages.Select(m => new Dictionary<string, object> {
            {"role", m["role"]}, {"text", Clean(Convert.ToString(m["text"]), 8000)},
            {"result", m.ContainsKey("result") ? Clean(Convert.ToString(m["result"]), 400) : ""} }).ToList();
        string summary = TerminalAgent.Brief(source, new Dictionary<string, object> {{"messages", rows}}, "");
        int header = summary.IndexOf('\n', summary.IndexOf('\n') + 1);
        string details = "\n" + Instruction + "\n" + checkpoint + "\n最近对话：\n" + String.Join("\n",
            rows.Skip(Math.Max(0, rows.Count - 6)).Select(m => Clean(Convert.ToString(m["text"]), 600)));
        return summary.Insert(header < 0 ? summary.Length : header, details) + "\n最后的输出或错误：" + Clean(last, 800)
            + "\n\n" + Handovers.AskMarker + "\n" + Clean(Handovers.StripAsk(request), 8000);
    }
    /// Picks the best available peer chat tool with available primary quota.
    /// Ignores expired windows (`resets <= nowSeconds`) so already-reset limits never cause false blocks,
    /// and treats a missing current primary window as unknown, regardless of quota diagnostics.
    public static FailoverCandidate PickFailoverTool(
        string currentTool,
        IEnumerable<string> availableChatTools,
        IEnumerable<Dictionary<string, object>> quotaReadings,
        ToolPolicy policy, long? nowSeconds = null) {
        long nowSec = nowSeconds ?? (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        var usedByTool = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);

        if (quotaReadings != null) {
            foreach (var entry in quotaReadings) {
                if (entry == null) continue;
                object tObj, wObj;
                if (!entry.TryGetValue("tool", out tObj) || !(tObj is string)) continue;
                string toolName = (string)tObj;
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
                if (activePrimary > 0)
                    usedByTool[toolName] = maxPrimary;
            }
        }

        FailoverCandidate bestKnown = null;
        FailoverCandidate bestUnknown = null;
        foreach (string candidate in (availableChatTools ?? new string[0])) {
            if (String.IsNullOrEmpty(candidate) || String.Equals(candidate, currentTool, StringComparison.OrdinalIgnoreCase)) continue;
            if (!policy.Allows(candidate, true)) continue;
            double used;
            if (!usedByTool.TryGetValue(candidate, out used)) used = Double.NaN;
            int rank = ToolPolicy.Rank(used);
            if (rank == 2) continue;
            if (rank == 1) {
                if (bestUnknown == null) {
                    bestUnknown = new FailoverCandidate {
                        Tool = candidate,
                        PrimaryUsedPercent = Double.NaN,
                        Reason = "额度状态未知，作为备选"
                    };
                }
                continue;
            }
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

}

public sealed partial class TerminalAgent {
    internal int HandoverSilenceMs = 90000;
    readonly HashSet<string> limitFolders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    void RequireFreeFolder(string place) {
        if (limitFolders.Contains(place)) throw new ArgumentException("这个目录正在转交，请稍候");
    }
    bool Individual(LiveTerminal live) {
        return live.Chat != null && live.Dir.Length > 0 && live.Chat.Session.Length > 0
            && Teams.TeamOf(live.Id, live.Tool, live.Chat.Session).Length == 0
            && TaskOf(live.Id, "parent").Length == 0 && TaskOf(live.Id, "id").Length == 0 && !Robots.Owns(live.Id);
    }
    LimitRecovery.FailoverCandidate SuggestLimit(string tool) {
        var best = LimitRecovery.PickFailoverTool(tool, Policy.Chats(true), Quotas.Report().OfType<JsonMap>(), Policy);
        return best != null && !Double.IsNaN(best.PrimaryUsedPercent) ? best : null;
    }
    long LimitReset(string tool, long now) {
        var limits = Quotas.Of(tool).Where(w => String.IsNullOrEmpty(w.Group) && w.Used >= 99.5).ToArray();
        return limits.Length == 0 || limits.Any(w => w.Resets * 1000 <= now) ? 0 : limits.Max(w => w.Resets) * 1000;
    }
    bool PauseLimit(LiveTerminal live, Chat chat, string words, int request) {
        LiveTerminal current;
        string place;
        lock (work) {
            if (!terminals.TryGetValue(live.Id, out current) || current != live || !Individual(live)) return false;
            if (chat.RequestNumber != request || live.StoppedRequest == request) return true;
            place = Place(live, AllDirs(Preferences()));
            if (place == null || chat.Closing) return false;
            live.SavingLimit = request;
        }
        try { return SaveLimit(live, chat, words, request, place); }
        finally {
            lock (work) if (live.SavingLimit == request) live.SavingLimit = null;
        }
    }
    bool SaveLimit(LiveTerminal live, Chat chat, string words, int request, string place) {
        long now = Milliseconds(DateTime.UtcNow);
        if (Policy.Allows(live.Tool)) {
            switch (live.Tool) {
                case "claude": Quotas.AskClaude(FindTool("claude"), true); break;
                case "codex": Quotas.AskCodex(FindTool("codex"), true); break;
                case "agy": Quotas.AskAgy(FindTool("agy"), true); break;
            }
        }
        var messages = chat.RecentMessages();
        var last = messages.LastOrDefault(m => Get(m, "role") == "user");
        if (last == null) return false;
        if (chat.FirstRequest.Length > 0 && Get(messages[0], "text") != chat.FirstRequest)
            messages.Insert(0, new JsonMap { {"role", "user"}, {"text", chat.FirstRequest} });
        var source = new SessionInfo { Tool = live.Tool, Id = chat.Session, Dir = LimitRecovery.Clean(live.Dir, 100), Title = LimitRecovery.Clean(live.Title, 100) };
        string snapshot = "检查点未创建，请核对工作区。";
        try {
            var taking = Task.Run(() => Worktrees.RecoverySnapshot(place));
            if (taking.Wait(5000)) snapshot = taking.Result;
        } catch (AggregateException) { }
        string prompt = LimitRecovery.Prompt(source, messages, snapshot, chat.LastOutput + " " + words, Get(last, "text"));
        long reset = LimitReset(live.Tool, now);
        var best = SuggestLimit(live.Tool);
        lock (work) {
            LiveTerminal current;
            if (!terminals.TryGetValue(live.Id, out current) || current != live || chat.Closing || chat.RequestNumber != request ||
                live.StoppedRequest == request || !Individual(live)) return true;
            var row = new LimitRecovery.Armed { TerminalId = live.Id, Tool = live.Tool, RunId = Guid.NewGuid().ToString("N"),
                FailedAtMs = now, ResetAtMs = reset, Session = chat.Session, Prompt = prompt, Tried = live.AutomaticHop || !LimitRecovery.Automatic || LimitBlocked(live),
                Suggest = best == null ? "" : best.Tool, Remaining = best == null ? 0 : 100 - best.PrimaryUsedPercent };
            row.DeliveryId = "limit-resume:" + live.Id + ":" + row.RunId + ":" + reset;
            LimitRecovery.Put(row);
            soon = true;
        }
        Wake();
        return true;
    }
    void ChooseLimit(LiveTerminal live, JsonMap op, JsonMap prefs) {
        var row = LimitRecovery.Get(live.Id);
        if (row == null || row.RunId != Get(op, "run") || row.State == "switching" || !Individual(live)
            || live.Chat.Session != row.Session || live.Chat.Status != "idle") throw new ArgumentException("对话已变更，请刷新后重试");
        string choice = Get(op, "choice");
        if (choice == "switch") {
            StartLimitSwitch(live, row, prefs, Get(op, "tool"), Get(op, "model"), Get(op, "effort"), false);
            return;
        }
        bool wait = choice == "wait";
        if (!wait && (choice != "cancel" || row.State != "waiting")) throw new ArgumentException("请选择如何继续");
        long now = Milliseconds(DateTime.UtcNow);
        if (wait && (row.ResetAtMs <= now || row.Fired)) throw new ArgumentException("没有可用的重置时间，请手动继续");
        row.Tried = true;
        LimitRecovery.Arm(live.Id, row.Tool, row.RunId, row.FailedAtMs, row.ResetAtMs, wait, now);
    }
    static bool LimitBlocked(LiveTerminal live) {
        var chat = live.Chat;
        return live.StoppedRequest == chat.RequestNumber || chat.LastOutcome == "stopped" || chat.Asking.Length > 0 ||
            chat.Status == "confirm" || chat.Status == "waiting" || live.Status == "confirm";
    }
    void RecoverLimits(JsonMap prefs, long now) {
        foreach (var row in LimitRecovery.Waiting()) {
            LiveTerminal live;
            string reason = "";
            if (!terminals.TryGetValue(row.TerminalId, out live) || live.Pty.Closed || live.Chat == null || live.Chat.Closing)
                reason = "原对话已关闭";
            else if (now - row.ResetAtMs > LimitRecovery.MaxOverdueArmMs) reason = "已超过重置时间 24 小时";
            else if (live.Tool != row.Tool || live.Chat.Session.Length > 0 && live.Chat.Session != row.Session) reason = "原会话已更换";
            else if (!Policy.Allows(live.Tool)) reason = "工具已停用或未安装";
            else if (live.Chat.Session.Length == 0) continue;
            else if (!Individual(live)) reason = "对话已加入协作";
            if (reason.Length > 0) {
                row.State = "failed"; row.Target = ""; row.Error = reason; row.Tried = true; row.ResetAtMs = 0;
                LimitRecovery.Put(row);
                soon = true;
                continue;
            }
            if (now < row.ResetAtMs || !live.Chat.HandshakeComplete || live.Chat.Status != "idle"
                || LimitBlocked(live) || replacingDrafts.Contains(live.Id)) continue;
            string place = Place(live, AllDirs(prefs));
            if (!Directory.Exists(place) || limitFolders.Contains(place) || !LimitRecovery.Fire(row, now)) continue;
            soon = true;
            try { if (row.AutoWait) live.AutomaticHop = true; live.Chat.Say("继续", row.DeliveryId); }
            catch (Exception) { row.Error = "没有发出，请手动继续"; LimitRecovery.Put(row); continue; }
            LimitRecovery.Clear(live.Id);
        }
        foreach (var live in terminals.Values) {
            var row = LimitRecovery.Get(live.Id);
            if (row == null || live.Chat == null || row.State == "switching" || row.Session != live.Chat.Session) continue;
            var best = SuggestLimit(live.Tool);
            string suggest = best == null ? "" : best.Tool;
            double remaining = best == null ? 0 : 100 - best.PrimaryUsedPercent;
            long reset = row.State == "waiting" || row.Fired ? 0 : LimitReset(live.Tool, now);
            if (row.Suggest != suggest || row.Remaining != remaining || reset > 0 && reset != row.ResetAtMs) {
                row.Suggest = suggest;
                row.Remaining = remaining;
                if (reset > 0) row.ResetAtMs = reset;
                LimitRecovery.Put(row);
                soon = true;
            }
            if (!LimitRecovery.Automatic || row.State != "paused" || row.Tried || row.Fired || now - row.FailedAtMs > LimitRecovery.MaxOverdueArmMs
                || live.Pty.Closed || !Individual(live) || live.Chat.Status != "idle" || LimitBlocked(live)) continue;
            if (best == null) {
                if (row.ResetAtMs > now) {
                    row.Tried = true;
                    LimitRecovery.Arm(live.Id, row.Tool, row.RunId, row.FailedAtMs, row.ResetAtMs, true, now, true);
                    soon = true;
                }
                continue;
            }
            row.Tried = true;
            LimitRecovery.Put(row);
            try { StartLimitSwitch(live, row, prefs, best.Tool, "", "", true); }
            catch (ArgumentException) { }
        }
    }
    void StartLimitSwitch(LiveTerminal left, LimitRecovery.Armed row, JsonMap prefs, string tool, string model, string effort, bool automatic, JsonMap legacy = null) {
        var dirs = AllDirs(prefs);
        string place = Place(left, dirs);
        if (!Individual(left) || left.Chat.Asking.Length > 0 || place == null || row.Session != left.Chat.Session || !Directory.Exists(place) || replacingDrafts.Contains(left.Id)
            || limitFolders.Contains(place) || terminals.Values.Any(t => t != left && !t.Pty.Closed && SamePath(Place(t, dirs), place)
                && (t.Chat == null || t.Chat.Status != "idle"))) throw new ArgumentException("请等这个目录中的任务结束后再转交");
        if (tool == left.Tool && (automatic || model.Length == 0 || model == left.Model) || Tool.Of(tool) == null || !Tool.Of(tool).Chats) throw new ArgumentException("请选择其他可用的 AI");
        string launcher = Policy.Require(tool, automatic);
        if (model.Length > 0 && !Models.Valid(model) || effort.Length > 0 && Models.CleanEffort(effort).Length == 0)
            throw new ArgumentException("请重新选择模型和思考深度");
        if (model.Length == 0) model = Models.Default(tool);
        string targetId = legacy == null ? left.Id : Get(legacy, "terminal");
        string mode = ClampMode(left.Mode, Get(prefs, "RemoteMaxMode"));
        if (legacy != null) mode = ClampMode(Get(legacy, "mode"), mode);
        var live = new LiveTerminal { Id = targetId, Tool = tool, Dir = left.Dir, Title = left.Title, LimitFrom = left.Tool,
            Folder = left.Folder, WorktreeId = left.WorktreeId, WorktreePath = left.WorktreePath, Branch = left.Branch,
            Model = model, Effort = Models.CleanEffort(effort), AutomaticHop = automatic,
            Mode = mode };
        row.State = "switching"; row.Target = tool; row.Tried = true; row.Error = "";
        LimitRecovery.Put(row);
        limitFolders.Add(place);
        replacingDrafts.Add(left.Id);
        var transferCancel = left.Transfer = new CancellationTokenSource();
        bool committed = false;
        Func<JsonMap> transfer = () => {
            try {
                ReplaceDriver(left, live, () => {
                    string session = Tool.Named(tool).NamedAtStart ? Guid.NewGuid().ToString() : "";
                    live.Pty = Chat.Open(tool, launcher, place, session, false, live.Mode, Emitted(live), Quotas,
                        live.Mode == "read" ? null : Peers.Offer(tool, place, live.Id, live.Dir), model, live.Effort);
                    live.Chat.ModelsObserved = Models.RecordLive;
                }, () => {
                    lock (work) {
                        transferCancel.Token.ThrowIfCancellationRequested();
                        ValidateReplacement(left, live, place);
                        if (!Individual(left) || left.Chat.Status != "idle" || left.Chat.Asking.Length > 0 || LimitRecovery.Get(left.Id) != row
                            || automatic && (LimitBlocked(left) || !LimitRecovery.Automatic || !Policy.Allows(tool, true) || ToolPolicy.Rank(ToolPolicy.Usage(Quotas.Of(tool))) != 0))
                            throw new InvalidOperationException("原对话已变更");
                    }
                    if (legacy != null) live.Chat.Before(left.Chat.RecentMessages(), false);
                    string prompt = row.Prompt + (legacy == null ? "" : "\n" + LimitRecovery.Clean(Get(legacy, "text"), 8000));
                    live.Chat.Say(prompt, legacy == null ? row.RunId : Get(legacy, "id"));
                    if (!live.Chat.WaitForHandover(HandoverSilenceMs, transferCancel.Token))
                        throw new InvalidOperationException("没有接上");
                    lock (work) {
                        transferCancel.Token.ThrowIfCancellationRequested();
                        if (restarting || LimitRecovery.Get(left.Id) != row || left.Chat.Closing || !terminals.ContainsKey(left.Id)
                            || terminals[left.Id] != left) throw new InvalidOperationException("原对话已变更");
                        live.Session = live.Chat.Session;
                        if (legacy != null) terminals.Remove(left.Id);
                        else lock (gate) {
                            left.Generation++;
                            Seal(left);
                            live.Seq = left.Seq; live.BaseSeq = left.BaseSeq; live.Output = left.Output;
                            live.History = left.History; live.HistorySize = left.HistorySize;
                            live.Pending.Insert(0, json.Serialize(new { t = "note", text = "已交给 " + Label(tool), at = Milliseconds(DateTime.UtcNow) }) + "\n");
                        }
                        terminals[live.Id] = live;
                        committed = true;
                        limitFolders.Remove(place);
                        replacementCandidates.Remove(live);
                        Heard(live);
                        LimitRecovery.Clear(left.Id);
                        if (live.Session.Length > 0) {
                            Handovers.Add(tool, live.Session, left.Tool, row.Session, left.Title, model);
                            sessions = sessions.Where(s => !Handovers.GoneOn(s.Tool, s.Id)).ToList();
                        }
                        else live.HandedFrom = new SessionInfo {Tool = left.Tool, Id = row.Session, Title = left.Title, Dir = left.Dir};
                        sessionsDirty = true;
                        if (live.Chat.HandoverEnded && live.Chat.LimitFailure)
                            Task.Run(() => PauseLimit(live, live.Chat, live.Chat.LastError, 1));
                    }
                }, transferCancel.Token);
                return null;
            } catch (Exception ex) {
                lock (work) {
                    if (committed) return null;
                    if (live.Chat != null) HideReplaced(live);
                    if (transferCancel.IsCancellationRequested) {
                        if (LimitRecovery.Get(left.Id) == row) {
                            row.State = "paused";
                            row.Target = "";
                            LimitRecovery.Put(row);
                        }
                        if (legacy != null) throw new InvalidOperationException("已取消转交");
                    } else if (LimitRecovery.Get(left.Id) == row) {
                        row.State = "failed";
                        row.Error = ex is TimeoutException ? "长时间没有输出，请重试" : live.Chat == null ? "启动失败" : live.Chat.LimitFailure ? "接手的 AI 额度也已用完" :
                            live.Chat.HandoverEnded ? "接手前对话已停止" : "未能就绪，请检查工具后重试";
                        LimitRecovery.Put(row);
                        if (legacy != null) throw new InvalidOperationException(row.Error + "，已保留原对话");
                    }
                }
                return null;
            } finally {
                lock (work) {
                    left.Transfer = null;
                    transferCancel.Dispose();
                    if (!committed) limitFolders.Remove(place);
                    soon = true;
                }
                Wake();
            }
        };
        if (legacy == null) Task.Run(transfer);
        else RunAsync(Get(legacy, "id"), transfer, e => e.Message, rescan: true, markActivity: true, limited: false);
    }
}
}
