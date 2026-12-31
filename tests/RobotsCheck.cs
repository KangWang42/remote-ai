// Robots that work by themselves at their time (Robots.cs): when a run begins and when it is let pass, what the AI is
// told, how a run ends, and what is kept. The conversations are made up here; the time is given.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using RemoteCli;

static class RobotsCheck {
    static int checks;
    static void Require(bool ok, string what) { checks++; if (!ok) throw new Exception("FAILED: " + what); }
    static string Refused(Action act) { try { act(); return ""; } catch (ArgumentException e) { return e.Message; } catch (InvalidOperationException e) { return e.Message; } }

    /// The agent as a robot sees it: what it was asked to do, and how the conversations stand.
    sealed class Stand {
        public readonly List<Robots.Opening> Begun = new List<Robots.Opening>();
        public readonly List<string> Said = new List<string>(), Closed = new List<string>(), Stopped = new List<string>();
        public readonly Dictionary<string, string> States = new Dictionary<string, string>();
        public readonly HashSet<string> Owing = new HashSet<string>();
        public string Refuses = "", Held = "";
        public Robots.Hands Hands() {
            return new Robots.Hands {
                Begin = one => { if (Refuses.Length > 0) throw new InvalidOperationException(Refuses); Begun.Add(one); States[one.Terminal] = "busy"; },
                Holding = (tool, session) => Held, Say = (terminal, words) => { Said.Add(terminal + "|" + words); States[terminal] = "busy"; },
                StateOf = t => { string s; return States.TryGetValue(t ?? "", out s) ? s : ""; }, SessionOf = t => "session-of-" + t.Substring(0, 4),
                Pending = t => Owing.Contains(t), Stop = t => Stopped.Add(t), Close = t => { Closed.Add(t); States.Remove(t); } };
        }
    }
    static Dictionary<string, object> Item(string id, params object[] more) {
        var item = new Dictionary<string, object> { { "id", new string(id[0], 32) }, { "name", "晨检" }, { "tool", "codex" }, { "dir", "shop" }, { "text", "检查昨天的提交" }, { "kind", "daily" }, { "time", "09:00" }, { "on", true } };
        for (int i = 0; i < more.Length; i += 2) item[(string)more[i]] = more[i + 1];
        return item;
    }
    static Dictionary<string, object> Of(Robots robots, string id) { return robots.All().First(r => (string)r["id"] == new string(id[0], 32)); }
    static Dictionary<string, object> Last(Robots robots, string id) { return (Dictionary<string, object>)Of(robots, id)["last"]; }

    static readonly DateTime day = new DateTime(2026, 12, 30, 8, 0, 0, DateTimeKind.Local);       // a Wednesday
    static DateTime clock;
    static Robots Made(string file, Stand stand) { clock = day; return new Robots(file, stand.Hands()) { Clock = () => clock }; }
    static void Step(Robots robots, DateTime at) { clock = at; robots.Step(); }

    static int Main(string[] args) {
        string file = Path.Combine(args[0], "robots.dat");
        string a = new string('a', 32), b = new string('b', 32);

        // what is refused
        var stand = new Stand(); var robots = Made(file, stand);
        foreach (var wrong in new[] { new[] { "name", " ", "名称" }, new[] { "text", "", "要做的事" }, new[] { "dir", "", "项目" }, new[] { "tool", "shell", "工具" }, new[] { "kind", "x", "重复方式" }, new[] { "time", "9:00", "09:30" }, new[] { "model", "a b;c", "模型" } })
            Require(Refused(() => robots.Set(Item("a", wrong[0], wrong[1]))).Contains(wrong[2]), "refused with words: " + wrong[0]);
        Require(Refused(() => robots.Set(Item("a", "read", true, "crew", new object[] { "agy" }))).Contains("只读"), "one that only reads commands nobody");
        Require(robots.All().Length == 0, "nothing kept of what was refused");

        // begun at its time, once; its words; its result
        robots.Set(Item("a", "tool", "claude", "crew", new object[] { "codex", "agy" }));
        Step(robots, day.AddMinutes(59)); Require(stand.Begun.Count == 0, "not before its time");
        Step(robots, day.AddMinutes(60)); Step(robots, day.AddMinutes(61));
        Require(stand.Begun.Count == 1, "begun once at its time");
        var first = stand.Begun[0];
        Require(first.Tool == "claude" && first.Dir == "shop" && first.Title == "晨检" && first.Commands && !first.Read && first.Session == "", "begun as it was set");
        Require(first.Words.Contains("检查昨天的提交") && first.Words.Contains("codex（Codex）") && first.Words.Contains("agy（") && first.Words.Contains("delegate_task") && !first.Words.Contains(Robots.Nothing), "told its work and whom it may give work to");
        Require(robots.CrewOf(first.Terminal).Select(s => s.Tool).SequenceEqual(new[] { "codex", "agy" }) && robots.CrewOf("other") == null, "its crew is what it may command");
        Require((string)Of(robots, "a")["state"] == "running", "shown at work");
        stand.States[first.Terminal] = "confirm"; Require((string)Of(robots, "a")["state"] == "confirm", "shown waiting for its owner");
        stand.Owing.Add(first.Terminal); robots.Turned(first.Terminal, "done", "已交给 Codex。");
        Require((string)Of(robots, "a")["state"] != "idle", "not over while what it gave out is at work");
        stand.Owing.Clear(); robots.Turned(first.Terminal, "done", "测试正在运行，完成后汇报。");
        Require(stand.Said.Count == 1 && (string)Of(robots, "a")["state"] != "idle", "a note of progress is no result: sent back once more");
        robots.Turned(first.Terminal, "done", "## 结论：**3 处**需要修改\n\n细节");
        stand.States[first.Terminal] = "idle";
        Require((string)Last(robots, "a")["state"] == "done" && (string)Last(robots, "a")["note"] == "结论：3 处需要修改", "its first line in the list, plain");
        Require(((string)robots.History(a)[0]["result"]).Contains("细节") && (string)robots.History(a)[0]["session"] == "session-of-" + first.Terminal.Substring(0, 4), "its whole answer and its conversation in the history");
        Require(stand.Closed.Count == 0, "left open for an answer");
        Step(robots, clock.AddMinutes(10)); Require(stand.Closed.Count == 0, "still open after ten minutes");

        // the next day: the last result comes along, the old conversation closes
        Step(robots, day.AddDays(1).AddHours(2));
        Require(stand.Begun.Count == 2 && stand.Closed.Contains(first.Terminal) && stand.Begun[1].Words.Contains("上一次执行的结果") && stand.Begun[1].Words.Contains("3 处"), "late by an hour still begins, with the last result");
        // stopped by its owner
        robots.Stop(a); Require(stand.Stopped.Count == 1, "stop goes to its conversation");
        Require(Refused(() => robots.Remove(a)).Contains("先停止") && Refused(() => robots.RunNow(a)).Contains("正在执行"), "one at work is neither removed nor begun again");
        robots.Turned(stand.Begun[1].Terminal, "stopped", ""); Require((string)Last(robots, "a")["state"] == "stopped", "stopped");
        Step(robots, day.AddDays(2).AddHours(15));
        Require(stand.Begun.Count == 2 && (string)Last(robots, "a")["state"] == "skipped" && ((string)Last(robots, "a")["note"]).Contains("错过"), "later than half a day: let pass, and said so");
        Require(Convert.ToInt64(Of(robots, "a")["next"]) == Timing.Ms(day.AddDays(3).AddHours(1).ToUniversalTime()), "and due again at its next time");

        // nothing to tell; one that is still at work when it comes due again; a conversation gone on with
        stand = new Stand(); robots = Made(null, stand);
        robots.Set(Item("b", "kind", "every", "minutes", 5, "quiet", true, "keep", true, "read", true));
        Step(robots, day.AddMinutes(5)); Step(robots, day.AddMinutes(10)); Step(robots, day.AddMinutes(15));
        Require(stand.Begun.Count == 1 && stand.Begun[0].Read && stand.Begun[0].Words.Contains(Robots.Nothing) && stand.Begun[0].Words.Contains("不修改任何文件"), "read only, and may say nothing");
        Require(robots.History(b).Length == 2 && Convert.ToInt32(robots.History(b)[1]["times"]) == 2 && (string)Of(robots, "b")["state"] == "running", "skips while at work, kept as one");
        string quiet = stand.Begun[0].Terminal; robots.Turned(quiet, "done", "`NO_REPLY`\n");
        Require((string)Last(robots, "b")["state"] == "quiet" && stand.Closed.Contains(quiet), "nothing to tell: its conversation closes, so the phone is not told");
        Require(!Robots.IsNothing("NO_REPLY.md 已更新") && !Robots.IsNothing("") && Robots.IsNothing("**NO_REPLY**。"), "only the word itself");
        Step(robots, day.AddMinutes(20)); Require(stand.Begun[1].Session == "session-of-" + quiet.Substring(0, 4), "goes on with its conversation");
        robots.Turned(stand.Begun[1].Terminal, "done", "有一处变化"); stand.States[stand.Begun[1].Terminal] = "idle"; stand.Held = stand.Begun[1].Terminal;
        Step(robots, day.AddMinutes(25)); Require(stand.Begun.Count == 2 && stand.Said.Last().StartsWith(stand.Held) && !stand.Closed.Contains(stand.Held), "told in the terminal that is still open");
        robots.Turned(stand.Held, "failed", "Individual quota reached"); Require((string)Last(robots, "b")["state"] == "failed", "an account run out fails the run");

        // what could not begin; one whose conversation went away; an answer of the owner's keeps the conversation
        stand = new Stand(); robots = Made(null, stand); robots.Set(Item("a", "on", false));
        Step(robots, day.AddDays(1)); Require(stand.Begun.Count == 0, "switched off: not by itself");
        stand.Refuses = "没有空位"; Require(Refused(() => robots.RunNow(a)) == "没有空位" && (string)Last(robots, "a")["note"] == "没有空位", "why it did not begin");
        stand.Refuses = ""; robots.RunNow(a); Require(stand.Begun.Count == 1 && stand.Begun[0].Words.Contains("手动"), "by hand though it is off");
        stand.States.Clear(); Step(robots, day); Require((string)Last(robots, "a")["state"] == "failed", "its conversation gone: failed");
        robots.RunNow(a); string open = stand.Begun[1].Terminal; robots.Turned(open, "done", "好了"); stand.States[open] = "idle";
        Step(robots, clock.AddMinutes(31)); Require(stand.Closed.Contains(open), "left open for half an hour, then closed");
        robots.RunNow(a); open = stand.Begun[2].Terminal; robots.Turned(open, "done", "好了"); stand.States[open] = "idle"; robots.OwnerSpoke(open);
        Step(robots, clock.AddMinutes(31)); robots.RunNow(a); Require(!stand.Closed.Contains(open), "one its owner wrote in stays");

        // no more than three at once; the rest wait their turn
        stand = new Stand(); robots = Made(null, stand);
        foreach (string id in new[] { "a", "b", "c", "d" }) robots.Set(Item(id));
        Step(robots, day.AddHours(1)); Require(stand.Begun.Count == 3, "three at once");
        robots.Turned(stand.Begun[0].Terminal, "done", "好了"); Step(robots, day.AddHours(1).AddMinutes(5)); Require(stand.Begun.Count == 4, "the fourth when one is done");

        // kept on disk, unreadable to others; a run cut by the end of this program is said to be
        stand = new Stand(); robots = Made(file, stand); Require(robots.All().Length == 1 && robots.History(a).Length == 3, "robots and their runs are read anew");
        robots.RunNow(a); string cut = stand.Begun[0].Terminal;
        Require(!File.ReadAllText(file).Contains("检查昨天的提交"), "its words are not kept in the clear");
        var again = new Stand(); again.States[cut] = "idle"; robots = Made(file, again); Step(robots, day);
        Require((string)Last(robots, "a")["state"] == "failed" && ((string)Last(robots, "a")["note"]).Contains("中断"), "cut by a restart");
        robots.Remove(a); Require(again.Closed.Contains(cut) && new Robots(file, again.Hands()).All().Length == 0, "removed for good, with what it left open");
        Console.WriteLine("robots: " + checks + " checks passed");
        return 0;
    }
}
