using System;
using System.Collections.Generic;
using System.Linq;
using RemoteCli;

// What the phone can do to a conversation and by which way (agent-windows/Ways.cs), for each tool and each place a
// conversation runs in, as it stands: one table, so that Claude Code and Codex are seen side by side.
public static class WaysCheck {
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }
    static TerminalAgent.SessionInfo In(string tool, string origin, bool wakes, bool ends, string reason = "") {
        return new TerminalAgent.SessionInfo { Id = Guid.NewGuid().ToString(), Tool = tool, Dir = "demo", Title = "t", Origin = origin, Live = true, Now = true, Wakes = wakes, CanTakeover = ends, TakeoverReason = reason, Status = "idle" };
    }
    static TerminalAgent.SessionInfo Outside(string tool, string origin, bool wakes) {
        return new TerminalAgent.SessionInfo { Id = Guid.NewGuid().ToString(), Tool = tool, Dir = "", Folder = @"C:\outside", ControlFolder = @"C:\outside", Title = "t", Origin = origin, Live = true, Now = false, Wakes = wakes, Status = "idle" };
    }
    static Reach.Open Hooked(string status, bool steps = false, bool held = false, bool answerable = true) { return new Reach.Open { Status = status, Steps = steps, Held = held, Answerable = answerable }; }
    static CodexDesktopSessions.State Channel(bool ready, bool busy, string turn, bool takes = false) { return new CodexDesktopSessions.State { Folder = "x", Ready = ready, Busy = busy, Takes = takes, Turn = turn, At = DateTime.UtcNow }; }
    static void Is(string what, Ways ways, string say, string stop, string answer, string end, string status, string reach, string transport) {
        string got = String.Join(" ", ways.Say, ways.Stop, ways.Answer, ways.End, ways.Status, ways.Reach == null ? "null" : String.Join(",", ways.Reach), ways.Transport);
        string wanted = String.Join(" ", say, stop, answer, end, status, reach, transport);
        Require(got == wanted, what + ": [" + got + "], expected [" + wanted + "]");
        // whatever cannot be done says why, and nothing that can be done does
        foreach (var thing in Ways.Things) {
            bool can = Convert.ToString(ways.Named[thing]).Length > 0;
            Require(can != ways.Why.ContainsKey(thing) && (can || ways.Why[thing].Length > 0), what + ": a reason for exactly what cannot be done (" + thing + ")");
        }
    }
    public static void Main() {
        const string A = Ways.App, H = Ways.Hook, W = Ways.Wake, P = Ways.Process, D = Ways.CodexDesktop;
        const string agyApp = Ways.AgyApp;
        var appSession = In("agy", Ways.AgyDesktop, false, false);
        var appState = new AntigravityDesktopClient.State();
        var idle = Ways.Of(appSession, null, null, appState);
        Is("agy desktop idle", idle, agyApp, "", "", "", "idle", "say", agyApp);
        Require(!idle.Now, "idle desktop is outside the active count");
        appState.Busy = true;
        Is("agy desktop busy", Ways.Of(appSession, null, null, appState), agyApp, agyApp, "", "", "busy", "say,stop", agyApp);
        appState.Waiting = true; appState.Busy = false; appState.AskId = "1234abcd";
        var asking = Ways.Of(appSession, null, null, appState);
        Is("agy desktop question", asking, "", "", agyApp, "", "confirm", "answer", agyApp);
        Require(asking.Now && Ways.InApplication(Ways.AgyDesktop), "desktop question is active");

        // ---- Claude Code, wherever it runs (its desktop app, an editor, a command line): the same ways
        foreach (string origin in new[] { "Claude 桌面版", "Positron", "" }) {
            bool cli = origin.Length == 0;
            string end = cli ? P : "";
            Is("claude at work, heard before its steps", Ways.Of(In("claude", origin, true, cli), Hooked("busy", steps: true), null), H, H, "", end, "busy", "say,stop", H);
            Is("claude at work, opened before the hook for its steps", Ways.Of(In("claude", origin, true, cli), Hooked("busy"), null), H, "", "", end, "busy", "say", "");
            Is("claude asking", Ways.Of(In("claude", origin, true, cli), Hooked("confirm"), null), H, "", H, end, "confirm", "say,answer", "");
            Is("claude asking, to be answered at the computer only", Ways.Of(In("claude", origin, true, cli), Hooked("confirm", answerable: false), null), H, "", "", end, "confirm", "say", "");
            Is("claude idle", Ways.Of(In("claude", origin, true, cli), Hooked("idle"), null), W, "", "", end, "idle", "say", "");
            Is("claude stopped, its hook kept for the phone", Ways.Of(In("claude", origin, true, cli), Hooked("waiting", held: true), null), H, "", "", end, "waiting", "say", "");
            Is("claude stopped, nothing kept", Ways.Of(In("claude", origin, true, cli), Hooked("waiting"), null), W, "", "", end, "waiting", "say", "");
            Is("claude that tells nothing, with an address", Ways.Of(In("claude", origin, true, cli), null, null), W, "", "", end, "idle", "say", "");
            Is("claude that tells nothing and has no address", Ways.Of(In("claude", origin, false, cli), null, null), "", "", "", end, "idle", "null", "");
        }
        var old = Ways.Of(In("claude", "", true, true), Hooked("busy"), null);
        Require(old.Why["stop"].Contains("重新打开"), "why a conversation opened before the hook cannot be stopped: " + old.Why["stop"]);

        // ---- Codex's desktop app with its own channel: the channel first, its hooks while it works
        Is("codex app ready", Ways.Of(In("codex", D, true, false), Hooked("idle"), Channel(true, false, "")), A, "", "", "", "waiting", "say", A);
        // (at work it takes a message into the turn that runs; not while it waits for an answer to a question of its own)
        Is("codex app at work, taking messages", Ways.Of(In("codex", D, true, false), Hooked("busy"), Channel(false, true, "turn-1", takes: true)), A, A, "", "", "busy", "say,stop", A);
        Is("codex app at work, taking messages, its hooks silent", Ways.Of(In("codex", D, true, false), null, Channel(false, true, "turn-1", takes: true)), A, A, "", "", "busy", "say,stop", A);
        Is("codex app at work, heard by its hooks", Ways.Of(In("codex", D, true, false), Hooked("busy"), Channel(false, true, "turn-1")), H, A, "", "", "busy", "say,stop", A);
        Is("codex app at work, its hooks silent", Ways.Of(In("codex", D, true, false), null, Channel(false, true, "turn-1")), "", A, "", "", "busy", "stop", A);
        Is("codex app at work on a goal", Ways.Of(In("codex", D, true, false), Hooked("busy"), Channel(false, true, "")), H, "", "", "", "busy", "say", A);
        Is("codex app asking", Ways.Of(In("codex", D, true, false), Hooked("confirm"), Channel(false, true, "turn-1")), H, A, H, "", "confirm", "say,stop,answer", A);
        Is("codex app neither ready nor at work", Ways.Of(In("codex", D, true, false), null, Channel(false, false, "")), "", "", "", "", "confirm", "", A);
        Require(Ways.Of(In("codex", D, true, false), Hooked("busy"), Channel(false, true, "")).Why["stop"].Contains("目标"), "why a goal cannot be stopped from here");

        // ---- The ordinary CLI route is insufficient. A verified desktop wake opens only a send path.
        Is("codex app without channel, at work", Ways.Of(In("codex", D, true, false), Hooked("busy"), null), H, "", "", "", "busy", "say", "");
        Is("codex app without channel, idle", Ways.Of(In("codex", D, true, false), Hooked("idle"), null), "", "", "", "", "idle", "", "");
        Is("codex app without channel, untold", Ways.Of(In("codex", D, true, false), null, null), "", "", "", "", "idle", "null", "");
        Require(Ways.Of(In("codex", D, true, false), Hooked("idle"), null).Why["say"].Contains("无需先添加项目") && !Ways.Of(In("codex", D, true, false), Hooked("idle"), null).Woken, "an installed CLI alone cannot wake the desktop app");
        var modern = Outside("codex", D, false);
        modern.DesktopQueue = true;
        var queued = Ways.Of(modern, null, null);
        Is("verified desktop wake without project or CLI", queued, A, "", "", "", "idle", "say", A);
        Require(queued.QueueInDesktop && !queued.Woken, "desktop wake uses a durable receipt");
        Require(Ways.Of(modern, Hooked("waiting"), null).QueueInDesktop, "unheld stop can wake");
        Is("held stop first", Ways.Of(modern, Hooked("waiting", held: true), null), H, "", "", "", "waiting", "say", "");
        Is("busy hook first", Ways.Of(modern, Hooked("busy"), null), H, "", "", "", "busy", "say", "");
        Is("approval stays on hook", Ways.Of(modern, Hooked("confirm"), null), H, "", H, "", "confirm", "say,answer", "");
        Require(!Ways.Of(modern, null, Channel(true, false, "")).QueueInDesktop, "direct channel first");
        Require(Ways.Of(modern, null, Channel(false, false, "")).Say == "", "queue cannot override a blocked channel");
        modern.Live = false;
        Require(Ways.Of(modern, null, null).Say == "", "no wake after close");
        Is("codex app outside a project, native channel ready", Ways.Of(Outside("codex", D, false), null, Channel(true, false, "")), A, "", "", "", "waiting", "say", A);
        Is("claude app outside a project, idle message wake", Ways.Of(Outside("claude", "Claude 桌面版", true), null, null), W, "", "", "", "idle", "say", "");

        // ---- Codex's command line: hooks while it works, its queue while it sits idle; it cannot be stopped, it can be ended
        Is("codex cli at work", Ways.Of(In("codex", "", true, true), Hooked("busy"), null), H, "", "", P, "busy", "say", "");
        Is("codex cli asking", Ways.Of(In("codex", "", true, true), Hooked("confirm"), null), H, "", H, P, "confirm", "say,answer", "");
        Is("codex cli idle", Ways.Of(In("codex", "", true, true), Hooked("idle"), null), W, "", "", P, "idle", "say", "");
        Is("codex cli idle, no queue", Ways.Of(In("codex", "", false, true), Hooked("idle"), null), "", "", "", P, "idle", "", "");
        Require(Ways.Of(In("codex", "", true, true), Hooked("busy"), null).Why["stop"].Contains("Codex 命令行"), "why Codex's command line cannot be stopped");

        // ---- ending: only where the program is known for certain, with the computer's own reason where it is not
        Require(Ways.Of(In("claude", "", true, false, "其它远程终端正在使用这段对话"), Hooked("idle"), null).Why["end"] == "其它远程终端正在使用这段对话", "the computer's reason for not ending");
        Require(Ways.Of(In("claude", "Claude 桌面版", true, false), Hooked("idle"), null).Why["end"].Contains("应用"), "an application's conversation is closed there");

        // ---- one that no program has open: nothing, each with a reason
        var saved = In("claude", "", true, true); saved.Live = false;
        var none = Ways.Of(saved, null, null);
        Require(none.Reach == null && none.Named.Values.All(way => Convert.ToString(way).Length == 0) && Ways.Things.All(none.Why.ContainsKey), "a saved conversation has no way in");
        // ---- Antigravity CLI, in an editor's terminal or a console of its own: by its hooks, once they have told of it
        foreach (string origin in new[] { "Positron", "" }) {
            Is("agy at work, heard by its hooks", Ways.Of(In("agy", origin, false, true), Hooked("busy", steps: true), null), H, H, "", P, "busy", "say,stop", H);
            Is("agy stopped, its hook kept for the phone", Ways.Of(In("agy", origin, false, true), Hooked("waiting", held: true), null), H, "", "", P, "waiting", "say", "");
            Is("agy idle", Ways.Of(In("agy", origin, false, true), Hooked("idle"), null), "", "", "", P, "idle", "", "");
            Is("agy opened before its hooks", Ways.Of(In("agy", origin, false, true), null, null), "", "", "", P, "idle", "null", "");
        }
        var before = Ways.Of(In("agy", "Positron", false, true), null, null);
        Require(before.Why["say"].Contains("重新打开") && Ways.Of(In("agy", "", false, true), Hooked("idle"), null).Why["say"].Contains("电脑上输入"), "why agy cannot be told something: " + before.Why["say"]);

        Console.WriteLine("ways: Claude Code, Codex and Antigravity CLI, in an application, an editor and a command line, by how each stands");
    }
}
