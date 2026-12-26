using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Web.Script.Serialization;
using RemoteCli;

public static class FollowupCheck {
    public static int Main(string[] args) {
        try { return Check(args); }
        catch (Exception e) { Console.Error.WriteLine(e.Message); return 1; }
    }
    static int Check(string[] args) {
        var lines = new List<Dictionary<string, object>>();
        var json = new JavaScriptSerializer();
        Func<string, bool> echoed = op => {
            lock (lines) return lines.Any(e => e.ContainsKey("op") && ((string)e["op"] == op ||
                e.ContainsKey("ops") && ((System.Collections.IList)e["ops"]).Contains(op)));
        };
        Func<string, string> file = name => Path.Combine(args[2], name);
        using (var chat = Chat.Open(args[0], args[1], args[2], "", false, "full", line => {
            lock (lines) lines.Add(json.Deserialize<Dictionary<string, object>>(line));
        })) {
            chat.Say("original", "a");
            if (args[0] == "claude") {
                if (!SpinWait.SpinUntil(() => chat.WorkingMode == "compacting", 5000) || echoed("a"))
                    throw new Exception("missing compression state before receipt");
                File.WriteAllText(file("compacted"), "");
            }
            if (!SpinWait.SpinUntil(() => echoed("a"), 5000)) throw new Exception("no initial echo");
            if (chat.WorkingMode != "") throw new Exception("compression still active after boundary");
            chat.Say("steer", "b");
            if (!SpinWait.SpinUntil(() => echoed("b"), 5000)) throw new Exception("no busy echo");
            if (chat.WorkingMode != "") throw new Exception("compression still active after status reset");
            chat.Stop();
            chat.Say("first", "c");
            chat.Stop();
            chat.Say("second", "d");
            File.WriteAllText(file("finish"), "");
            if (args[0] == "codex") {
                if (!SpinWait.SpinUntil(() => File.Exists(file("start-2")), 5000)) throw new Exception("missing next turn");
                chat.Say("during start", "e");
                File.WriteAllText(file("start-reply"), "");
                if (!SpinWait.SpinUntil(() => echoed("e"), 5000)) throw new Exception("missing follow-up during start");
            }
            SpinWait.SpinUntil(() => echoed("d"), 2000);
            lock (lines) {
                if (!echoed("c") || !echoed("d") || lines.Count(e => e.ContainsKey("text") && (string)e["text"] == "first\n\nsecond") != 1)
                    throw new Exception("interrupt batch lost text or operation IDs");
                if (lines.Any(e => e.ContainsKey("state") && (string)e["state"] == "idle" && lines.IndexOf(e) > lines.FindIndex(x => x.ContainsKey("op")))
                    || chat.Status != "busy" || File.Exists(file("start-3"))) throw new Exception("incorrect turn transition");
            }
            if (args[0] == "codex") {
                chat.Say("raced completion", "closing");
                if (!SpinWait.SpinUntil(() => File.Exists(file("start-3")), 5000)) throw new Exception("lost rejected steer");
                chat.Stop();
                chat.Say("interrupt while starting", "next");
                File.WriteAllText(file("late-start"), "");
                if (!SpinWait.SpinUntil(() => echoed("next"), 5000) || !echoed("closing") || !File.Exists(file("start-4")))
                    throw new Exception("stop while waiting for a turn ID");
            }
            Console.WriteLine(args[0] + ": busy follow-up and stopped batch delivered with every operation ID");
        }
        return 0;
    }
}
