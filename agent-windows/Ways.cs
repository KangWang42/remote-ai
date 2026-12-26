using System;
using System.Collections.Generic;
using System.Linq;

namespace RemoteCli {
/// What the phone can do to a conversation that a program on this computer has open, and by which way. It is said
/// in one place, for the list the phone is shown and for carrying out what it asks, so that the two cannot differ;
/// and it is said the same for every tool, each by what is its own.
///
/// A conversation has up to three ways in. For each thing that can be done the best one that is there is used, and
/// the next one where it is not:
///   App    the application's own channel (Codex's desktop app: CodexDesktopControl); it takes a message while
///          the conversation works too, into the turn that runs. Newer versions can wake a queued follow-up.
///   Hook   the tool's hooks (Reach): what is said is left for a conversation at work and handed to it when it
///          stops, a request is answered, Claude Code is told to stop before its next step
///   Wake   the tool's own way to a conversation that sits idle: Claude Code's messages between conversations (its
///          desktop app's too), Codex's queue for its command line
/// Ending is another thing: the program that has the conversation is closed (Process), where it is known for
/// certain which one that is. Where a thing cannot be done, `Why` says so in words the phone shows as they are.
///
/// A tool or a channel that is added gets its lines in `Of`; nothing else decides any of this.
public sealed class Ways {
    public const string App = "codex-desktop", Hook = "hook", Wake = "wake", Process = "process";
    public const string AgyApp = "agy-desktop", AgyDesktop = "Antigravity 桌面版";
    public const string CodexDesktop = "Codex 桌面版", ClaudeDesktop = "Claude 桌面版";      // by what a conversation of a desktop app is told (SessionInfo.Origin)
    /// Whether a conversation runs in a desktop application, as its origin says.
    public static bool InApplication(string origin) { return origin == CodexDesktop || origin == ClaudeDesktop || origin == AgyDesktop; }
    public static readonly string[] Things = { "say", "stop", "answer", "end" };
    /// Said of an Antigravity CLI conversation that its hooks have not told of: it was opened before they were put in
    /// (it reads them as it starts), or they are switched off.
    const string AgyBefore = "这段 Antigravity CLI 对话是在装上 Remote AI 钩子之前打开的，在电脑上重新打开它之后，才能从手机发消息和停止";

    /// The way used for each thing, "" where there is none.
    public string Say = "", Stop = "", Answer = "", End = "";
    /// For what cannot be done (by the names in Things): why, in words.
    public readonly Dictionary<string, string> Why = new Dictionary<string, string>();
    /// How it stands (busy, confirm, waiting, idle), whether it is in use now, and the turn the application's channel would stop.
    public string Status = "", Turn = "";
    public bool Now;
    /// Whether its tool or its application tells of it at all: of one that neither does, the phone is told nothing.
    public bool Told;
    string channel = "";

    /// As the phone is told: what it can do, by name.
    public string[] Reach { get { return !Told ? null : new[] { Say.Length > 0 ? "say" : null, Stop.Length > 0 ? "stop" : null, Answer.Length > 0 ? "answer" : null }.Where(way => way != null).ToArray(); } }
    /// The way of each thing by its name.
    public Dictionary<string, object> Named { get { return new Dictionary<string, object> { { "say", Say }, { "stop", Stop }, { "answer", Answer }, { "end", End } }; } }
    /// For a relay or a page that knows one way for a conversation only: the application's channel where it has
    /// one, else the hooks where they stop it.
    public string Transport { get { return channel.Length > 0 ? channel : Stop == Hook ? Hook : ""; } }
    /// What is said is handed to it where it sits idle, and it is woken: that takes some seconds.
    public bool Woken { get { return Say == Wake; } }
    internal bool QueueInDesktop { get; private set; }

    public static Ways Of(TerminalAgent.SessionInfo s, Reach.Open known, CodexDesktopSessions.State channel, AntigravityDesktopClient.State agyChannel = null) {
        var ways = new Ways { Status = TerminalAgent.ObservedStatus(s, known), Now = s.Now };
        if (!s.Live) { foreach (string thing in Things) ways.Why[thing] = "这段对话没有在电脑上开着"; return ways; }
        if (s.Tool == "claude" && s.MultipleOwners) {
            ways.Told = true;
            foreach (string thing in Things) ways.Why[thing] = ClaudeSessions.MultipleReason;
            return ways;
        }
        if (agyChannel != null) {
            ways.Told = true;
            ways.channel = AgyApp;
            ways.Now = agyChannel.Waiting || agyChannel.Busy;
            ways.Status = agyChannel.Waiting ? "confirm" : agyChannel.Busy ? "busy" : "idle";
            if (agyChannel.Waiting) ways.Why["say"] = "请先处理上方的确认或提问";
            else ways.Say = AgyApp;
            if (agyChannel.Busy) ways.Stop = AgyApp;
            else ways.Why["stop"] = "这段对话现在没有在执行";
            if (agyChannel.Waiting && !String.IsNullOrEmpty(agyChannel.AskId)) ways.Answer = AgyApp;
            else ways.Why["answer"] = agyChannel.Waiting ? "请在电脑上处理这个问题" : "这段对话现在没有在等确认";
            ways.Why["end"] = "请在 Antigravity 桌面版关闭这段对话";
            return ways;
        }
        bool claude = s.Tool == "claude", agy = s.Tool == "agy", desktop = s.Origin == CodexDesktop, asks = known != null && known.Status == "confirm";
        if (channel != null) {
            // The application says how it stands; a request that its tool's hook tells of stands before that.
            ways.Status = asks ? "confirm" : channel.Busy ? "busy" : channel.Ready ? "waiting" : "confirm";
            ways.Now = channel.Busy || ways.Status == "confirm";
            ways.Turn = channel.Turn ?? "";
            ways.channel = App;
        }
        bool busy = ways.Status == "busy";
        ways.Told = known != null || channel != null || (s.Wakes && !desktop);

        // ---- saying something to it
        string toolLabel = s.Tool == "codex" ? "Codex 命令行" : Tool.LabelOf(s.Tool);
        if (channel != null && (channel.Ready || channel.Takes) && !asks) ways.Say = App;
        else if (known != null && known.Sayable) ways.Say = Hook;
        else if (desktop && s.DesktopQueue && channel == null && !busy && ways.Status != "confirm") {
            ways.QueueInDesktop = true;
            ways.Told = true;
            ways.Say = ways.channel = App;
        }
        // The ordinary CLI route cannot tell the desktop app to pick up its queue.
        else if (s.Wakes && !desktop && !asks) ways.Say = Wake;
        else ways.Why["say"] = channel != null ? "Codex 桌面版还没有就绪：等它当前的执行或电脑上的确认结束后再发"
            : desktop ? "暂时无法连接 Codex 原对话。请在电脑上打开这段对话后刷新手机。也可在手机上新开副本继续，无需先添加项目"
            : agy ? (known == null ? AgyBefore : "Antigravity CLI 停下后只能在电脑上输入；它执行时发的消息会在它下一次思考前交给它")
            : "电脑上的 " + toolLabel + " 现在收不到手机的消息：它执行时发的消息会在它做完后收到";

        // ---- stopping what it is at; it stays open
        if (channel != null && ways.Turn.Length > 0) ways.Stop = App;
        else if (known != null && known.Stoppable) ways.Stop = Hook;
        else ways.Why["stop"] = !busy ? "这段对话现在没有在执行"
            : channel != null ? "Codex 桌面版正在执行一个目标，或同时有几轮在进行：这种情况只能在电脑上停止"
            : claude ? "这段对话是在可以从手机停止之前打开的，在电脑上重新打开它之后才行"
            : desktop ? "这段对话的桌面停止接口不可用，请在电脑上的 Codex 中停止本轮执行"
            : agy ? AgyBefore
            : s.Tool == "codex" ? "Codex 命令行的回答不能从外面单独停止"
            : toolLabel + " 的回答不能从外面单独停止";

        // ---- answering what it asks
        if (asks && known.Answerable) ways.Answer = Hook;
        else ways.Why["answer"] = asks ? "这个确认请求只能在电脑上回答" : "这段对话现在没有在等确认";

        // ---- ending the program that has it
        if (s.CanTakeover) ways.End = Process;
        else ways.Why["end"] = String.IsNullOrEmpty(s.TakeoverReason) ? "这段对话由电脑上的应用管理，请在那里关闭它" : s.TakeoverReason;
        return ways;
    }
}
}
