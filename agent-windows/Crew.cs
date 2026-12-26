using System;
using System.Collections.Generic;
using System.Linq;

namespace RemoteCli {
/// Which AI is best placed for a kind of work: what each tool is good at, in what order the tools come for each kind,
/// and the choice among those that can work now (installed, allowed, account not used up). It decides nothing about
/// the work itself: Delegations.cs asks it where the conversation that gives work out names no tool, and again where a
/// tool it chose has run out.
public static class Crew {
    /// A tool that may be given work, with the model and effort it is begun with ("" for the tool's own default).
    public sealed class Seat {
        public string Tool = "", Model = "", Effort = "";
    }
    /// A kind of work: the tools in order of preference, and whether it only reads.
    sealed class Kind {
        public string Label = ""; public string[] Order = new string[0]; public bool Reads;
        /// Another tool than the one that gives the work out comes first: it looks with other eyes.
        public bool Other;
    }
    static readonly Dictionary<string, Kind> Known = new Dictionary<string, Kind> {
        { "build", new Kind { Label = "实现、重构、补测试", Order = new[] { "codex", "claude", "agy" } } },
        { "debug", new Kind { Label = "疑难排查", Order = new[] { "codex", "claude", "agy" } } },
        { "ui", new Kind { Label = "界面、交互与界面文字", Order = new[] { "claude", "agy", "codex" } } },
        { "write", new Kind { Label = "文档与文字", Order = new[] { "claude", "agy", "codex" } } },
        { "review", new Kind { Label = "只读审查", Order = new[] { "codex", "claude", "agy" }, Reads = true, Other = true } },
        { "research", new Kind { Label = "只读调查、读长材料", Order = new[] { "agy", "claude", "codex" }, Reads = true } } };
    static readonly Dictionary<string, string> Strengths = new Dictionary<string, string> {
        { "codex", "擅长实现、疑难排查、测试和代码审查；界面与文字较弱" },
        { "claude", "擅长界面与交互、复杂重构、文档文字和交叉审查" },
        { "agy", "擅长界面设计、长材料检索和交叉核对" } };

    public static string[] Kinds { get { return Known.Keys.ToArray(); } }
    public static bool Reads(string kind) { Kind one; return Known.TryGetValue(kind ?? "", out one) && one.Reads; }
    public static string LabelOf(string kind) { Kind one; return Known.TryGetValue(kind ?? "", out one) ? one.Label : ""; }
    public static string StrengthOf(string tool) { string said; return Strengths.TryGetValue(tool ?? "", out said) ? said : ""; }
    /// The kinds in one line, for the AI that chooses one.
    public static string KindsLine() { return String.Join("；", Known.Select(k => k.Key + " " + k.Value.Label)); }

    /// The best placed of `seats` for `kind`; null where none can work. A tool whose account is nearly used up, or
    /// that has work already, gives way to the next one; the order decides between equals.
    public static Seat Pick(string kind, string giver, IEnumerable<Seat> seats, Func<string, double> used, Func<string, int> busy) {
        Kind known;
        if (!Known.TryGetValue(kind ?? "", out known)) known = Known["build"];
        Seat best = null; double least = Double.MaxValue; int tier = 2;
        foreach (var seat in seats) {
            double spent = used(seat.Tool);
            int rank = ToolPolicy.Rank(spent);
            if (rank == 2 || rank > tier) continue;
            int at = Array.IndexOf(known.Order, seat.Tool);
            double cost = (at < 0 ? known.Order.Length : at) + (spent >= 80 ? 2.5 : 0) + busy(seat.Tool) * 0.6 + (known.Other && seat.Tool == giver ? 1.5 : 0);
            if (rank < tier || cost < least) { tier = rank; least = cost; best = seat; }
        }
        return best;
    }
}
}
