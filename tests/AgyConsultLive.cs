using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using RemoteCli;

/// The real Antigravity CLI, run as the phone runs it, asks another AI something that takes longer than the 180 seconds
/// after which it ends an MCP call. It has to come back for the answer by what `ask_ai` told it alone.
///     AgyConsultLive.exe <agy.exe> <claude launcher> <workspace> <data folder> <question> <what only the whole answer says>
public static class AgyConsultLive {
    static readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
    static string Word(Dictionary<string, object> e, string key) { object v; return e.TryGetValue(key, out v) ? Convert.ToString(v) : ""; }

    public static int Main(string[] args) {
        if (args.Length == 3 && args[0] == Peers.Flag) return Peers.Bridge(args[1], args[2]);
        Console.OutputEncoding = new UTF8Encoding(false);
        string agy = args[0], claude = args[1], workspace = args[2], data = args[3], question = args[4], proof = args[5];
        var begun = DateTime.UtcNow;
        var texts = new Dictionary<string, StringBuilder>(); string last = "", how = "";
        int fetches = 0, pending = 0; bool failed = false;
        var over = new ManualResetEventSlim(false);
        Action<string> heard = lines => {
            foreach (string line in lines.Split('\n').Where(l => l.Trim().Length > 0)) {
                var e = json.Deserialize<Dictionary<string, object>>(line);
                string t = Word(e, "t"), id = Word(e, "id"), at = ((int)(DateTime.UtcNow - begun).TotalSeconds) + " s  ";
                if (t == "item" && Word(e, "kind") == "text") { texts[id] = new StringBuilder(Word(e, "text")); last = id; }
                else if (t == "more" && texts.ContainsKey(id)) texts[id].Append(Word(e, "text"));
                else if (t == "item" && Word(e, "kind") == "step") { Console.WriteLine(at + "step: " + Word(e, "text").Split('\n')[0]); if (Word(e, "text").StartsWith("等待 Claude Code")) fetches++; }
                else if (t == "done") {
                    string result = Word(e, "result");
                    if (result.StartsWith("【对方仍在工作")) pending++;
                    if (!true.Equals(e["ok"])) failed = true;
                    Console.WriteLine(at + "done ok=" + Word(e, "ok") + ": " + ProcessText.TruncateSafe(result.Replace('\n', ' '), 300));
                } else if (t == "turn") { how = Word(e, "end"); Console.WriteLine(at + "turn " + line); over.Set(); }
            }
        };
        using (var peers = new Peers(Peers.PipeName(data), new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => t == "claude" ? claude : null), null, Path.Combine(data, "mcp"), System.Reflection.Assembly.GetEntryAssembly().Location, models: new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null)))
        using (var chat = Chat.Open("agy", agy, workspace, "", false, "full", heard, null, peers.Offer("agy", workspace))) {
            chat.Say("请用 ask_ai 请教 claude，问题原文照抄下面这一行，不要改动：\n" + question + "\n拿到对方的回答后，把其中的结论转述给我，并原样引用对方回答的第一行。你自己不要查看文件。", "c1");
            if (!over.Wait(TimeSpan.FromMinutes(14))) { Console.WriteLine("FAIL: no end of the turn"); return 1; }
            Thread.Sleep(300);
        }
        string said = String.Join("\n", texts.Values.Select(t => t.ToString()));
        Console.WriteLine("--- said\n" + said);
        bool ok = how == "done" && pending > 0 && fetches > 0 && !failed && said.Contains(proof);
        Console.WriteLine((ok ? "ok" : "FAIL") + ": told still at work " + pending + " time(s), fetched " + fetches + " time(s), a call failed: " + failed);
        return ok ? 0 : 1;
    }
}
