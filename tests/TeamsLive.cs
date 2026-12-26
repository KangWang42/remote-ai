using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using RemoteCli;

/// A task written by one tool and reviewed by another, on the real tools (Teams.cs, the members run as the phone runs
/// them, Chats.cs), in a small git repository made for it: what the members are told is tried with the models that
/// read it.
///     TeamsLive.exe review <empty folder> <writer> <reviewer>
/// With TEAMS_MODELS=<tool>=<model>,... those tools' members are begun with those models (names as `team_models`
/// lists them). Every prompt and every answer is written beside the folder as `<folder>.transcript.md`.
/// A task divided by a leader needs the task tools of the whole program: `tests/delegations_live.py … lead`.
/// Costs a few turns of each tool's account; not in CI.
public static class TeamsLive {
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }
    static string Git(string folder, string args) {
        var info = new ProcessStartInfo("git", "-C \"" + folder + "\" " + args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = new UTF8Encoding(false) };
        using (var p = Process.Start(info)) { string said = p.StandardOutput.ReadToEnd(); p.StandardError.ReadToEnd(); p.WaitForExit(); return said; }
    }
    public static int Main(string[] args) {
        Require(args.Length == 4 && args[0] == "review" || args.Length == 5 && args[0] == "panel",
            "TeamsLive.exe review|panel <empty folder> <writer> <reviewer> [<reviewer>]");
        string mode = args[0], folder = Path.GetFullPath(args[1]);
        var tools = args.Skip(2).ToArray();
        Directory.CreateDirectory(folder);
        Require(!Directory.EnumerateFileSystemEntries(folder).Any(), "expected an empty folder");
        File.WriteAllText(Path.Combine(folder, "add.py"), "def add(a, b):\n    return a - b\n", new UTF8Encoding(false));
        File.WriteAllText(Path.Combine(folder, "README.md"), "# demo\n", new UTF8Encoding(false));
        Git(folder, "init -q"); Git(folder, "add -A"); Git(folder, "-c user.name=t -c user.email=t@t commit -q -m start");
        foreach (string key in new[] { "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_CHILD_SESSION" }) Environment.SetEnvironmentVariable(key, null);
        var chats = new Dictionary<string, Chat>();
        var transcript = new StringBuilder();
        Action<string, string> note = (head, text) => { lock (transcript) transcript.Append("\n## " + head + " · " + DateTime.Now.ToString("HH:mm:ss") + "\n\n" + text + "\n"); };
        Teams teams = null;
        var hands = new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, TerminalAgent.FindTool)) {
            Begin = one => {
                string id = Guid.NewGuid().ToString("N").Substring(0, 8), tool = one.Tool, words = one.Words; bool read = one.Read;
                var chat = Chat.Open(tool, TerminalAgent.FindTool(tool), folder, "", false, read ? "read" : "full", text => { }, null, null, one.Model, one.Effort);
                chat.Turned += (how, said) => {
                    note("回答 " + id + " (" + tool + ", " + how + ")", said);
                    Console.WriteLine("[" + tool + "] " + how + ": " + said.Replace("\n", " ").Substring(0, Math.Min(200, said.Length)));
                    teams.Turned(id, how, said);
                };
                lock (chats) chats[id] = chat;
                note("开始 " + id + " (" + tool + (read ? ", 只读" : "") + (one.Model.Length > 0 ? ", " + one.Model : "") + ")", words);
                chat.Say(words, null, one.Attachments);
                Console.WriteLine("[begin " + tool + (read ? " read" : "") + (one.Model.Length > 0 ? " " + one.Model : "") + "]");
                return id;
            },
            Say = (terminal, words) => {
                Chat chat; lock (chats) chat = chats[terminal];
                note("告诉 " + terminal + " (" + chat.Tool + ")", words);
                chat.Say(words, null);
                Console.WriteLine("[told " + chat.Tool + "] " + words.Replace("\n", " ").Substring(0, Math.Min(120, words.Length)));
            },
            SayWithAttachments = (terminal, words, attachments) => {
                Chat chat; lock (chats) chat = chats[terminal];
                string shown = Attachments.WithText(words, attachments);
                note("告诉 " + terminal + " (" + chat.Tool + ")", shown);
                chat.Say(words, null, attachments);
                Console.WriteLine("[told " + chat.Tool + "] " + shown.Replace("\n", " ").Substring(0, Math.Min(120, shown.Length)));
            },
            Stop = terminal => { },
            Changes = dir => { string files = Git(folder, "status --porcelain --untracked-files=all"); return files.Trim().Length == 0 ? "" : "文件：\n" + files + "\n" + Git(folder, "-c core.quotepath=false diff HEAD --no-color"); } };
        teams = new Teams(null, hands);
        string goal = "修复 add.py 里 add 函数的错误（它应该返回两数之和），并新建 test_add.py，用 assert 写两个简单的测试。不要改动其它文件。";
        var models = (Environment.GetEnvironmentVariable("TEAMS_MODELS") ?? "").Split(',').Select(x => x.Split('=')).Where(x => x.Length == 2)
            .ToDictionary(x => x[0].Trim(), x => (object)x[1].Trim());
        var given = new Dictionary<string, object> { { "id", Guid.NewGuid().ToString("N") }, { "mode", mode }, { "dir", "demo" }, { "goal", goal }, { "tools", tools }, { "rounds", 3 }, { "models", models } };
        var team = teams.Start(given);
        var deadline = DateTime.UtcNow.AddMinutes(20);
        while (DateTime.UtcNow < deadline) {
            team = teams.All().Single(t => t.Id == team.Id);
            if (team.State != "running") break;
            Thread.Sleep(2000);
        }
        foreach (var step in team.Log) Console.WriteLine("  log " + step.Who + ": " + step.Text.Replace("\n", " ").Substring(0, Math.Min(160, step.Text.Length)));
        lock (chats) foreach (var chat in chats.Values) chat.Dispose();
        string roles = String.Join("\n", team.Members.Select(p => "- " + p.Key + " → " + p.Value + (team.Roster.Any(r => r.Role == p.Key) ? " (" + team.Roster.First(r => r.Role == p.Key).Tool + ")" : "")));
        string ending = "state " + team.State + " · " + team.Note + " · round " + team.Round;
        note("结束", ending + "\n\n角色与对话：\n" + roles + "\n\n文件夹改动：\n" + Git(folder, "status --porcelain --untracked-files=all"));
        File.WriteAllText(folder.TrimEnd('\\', '/') + ".transcript.md", "# 协作实测记录\n\n目标：" + goal + "\n" + transcript, new UTF8Encoding(false));
        Console.WriteLine(ending);
        Require(team.State == "done", "it ended: " + team.State + " " + team.Note);
        string added = File.ReadAllText(Path.Combine(folder, "add.py"));
        Require(added.Contains("a + b"), "the work was done: " + added);
        if (mode == "panel") Require(team.Round >= 2 && team.Note == "会审一致通过", "the revision was independently checked");
        Console.WriteLine("teams on the real tools: " + mode + " with " + String.Join(", ", tools) + " went to its end");
        return 0;
    }
}
