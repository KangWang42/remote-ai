using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using RemoteCli;

/// Work several AIs do together (agent-windows/Teams.cs), with its members played: what each is told and when, how
/// what they say is read, and what is kept when the program starts again. 分工协作 has a check of its own (LeadCheck.cs).
public static class TeamsCheck {
    static void Require(bool yes, string why) { if (!yes) throw new Exception(why); }
    static readonly List<string[]> told = new List<string[]>();         // [terminal, tool or "", words]
    static readonly Dictionary<string, string> tools = new Dictionary<string, string>();
    static readonly List<string> stopped = new List<string>();
    static readonly List<string> closed = new List<string>();
    static string changes = "";
    static int made;
    static Teams.Hands Hands() {
        return new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
            // what a member is begun as: "<tool>[:read][@folder][#model][~effort]"
            Begin = one => { string t = "t" + (++made); tools[t] = one.Tool + (one.Read ? ":read" : "") + (one.Folder.Length > 0 ? "@" + one.Folder : "") + (one.Model.Length > 0 ? "#" + one.Model : "") + (one.Effort.Length > 0 ? "~" + one.Effort : ""); told.Add(new[] { t, one.Tool, one.Words }); return t; },
            Say = (terminal, words) => { if (terminal == "gone") throw new InvalidOperationException("这个成员的对话已经结束"); told.Add(new[] { terminal, "", words }); },
            Stop = terminal => stopped.Add(terminal),
            Close = terminal => closed.Add(terminal),
            Changes = dir => changes };
    }
    static string Last(string terminal) { return told.Last(x => x[0] == terminal)[2]; }
    static Teams.Team Team(Teams teams, string id) { return teams.All().Single(t => t.Id == id); }
    static void Choosing(string file) {
        Require(Models.Valid("gpt-5.1-codex") && Models.Valid("sonnet[1m]") && Models.Valid("models/gemini-3-pro") && Models.Valid("claude-opus-4-1-20250805"), "the tools' names");
        Require(!Models.Valid("") && !Models.Valid("-x") && !Models.Valid("a b") && !Models.Valid("x\"y") && !Models.Valid("x;rm") && !Models.Valid("x&y") && !Models.Valid(new string('a', 81)), "nothing a command line could take otherwise");
        Require(Models.ValidEffort("low") && Models.ValidEffort("xhigh") && Models.ValidEffort("ultra") && !Models.ValidEffort("") && !Models.ValidEffort("HIGH") && !Models.ValidEffort("a b") && !Models.ValidEffort("x;y"), "effort validation");
        var clean = Models.Clean(new[] {
            new Models.Choice { Id = "gpt-5", Label = "GPT-5", Efforts = new[] { "low", "HIGH", "bad value", "low", "ultra" }, DefaultEffort = "medium", IsDefault = true },
            new Models.Choice { Id = "gpt-5", Label = "again" },
            new Models.Choice { Id = "bad id" },
            new Models.Choice { Id = "o3", Efforts = new[] { "medium", "high" }, DefaultEffort = "high", IsDefault = true }
        });
        Require(clean.Length == 2 && clean[0].Label == "GPT-5" && clean[0].IsDefault && clean[0].Efforts.SequenceEqual(new[] { "low", "high", "ultra" }) && clean[0].DefaultEffort == "" && clean[1].Label == "o3" && !clean[1].IsDefault && clean[1].DefaultEffort == "high", "each once, safe names and efforts only, named by its id where it has no name");

        int asked = 0;
        var listing = new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, tool => (tool == "codex" || tool == "claude") ? "C:\\" + tool + ".exe" : null), (tool, launcher, ms) => {
            asked++;
            return tool == "codex" ? new[] { new Models.Choice { Id = "gpt-5.1-codex", Label = "GPT-5.1 Codex", Efforts = new[] { "low", "medium", "high" }, DefaultEffort = "medium", IsDefault = true }, new Models.Choice { Id = "x y" } } : null;
        });
        var listed = (Dictionary<string, object>)listing.Listed()["models"];
        var codexModels = (Dictionary<string, object>[])listed["codex"];
        Require(listed.Count == 2 && !listed.ContainsKey("agy") && codexModels.Length == 1 && (string)codexModels[0]["id"] == "gpt-5.1-codex" && (string)codexModels[0]["label"] == "GPT-5.1 Codex"
            && ((string[])codexModels[0]["efforts"]).SequenceEqual(new[] { "low", "medium", "high" }) && (string)codexModels[0]["default_effort"] == "medium" && (bool)codexModels[0]["is_default"]
            && ((Dictionary<string, object>[])listed["claude"]).Length == 0 && asked == 2, "installed tools only, as each lists them with efforts; one that says nothing offers its default only");
        listing.Listed();
        Require(asked == 2, "a list is kept a while");

        // Config/catalog fingerprint change and explicit force refresh invalidate the model cache immediately
        string codexStamp = "v1";
        string codexModel = "gpt-6.2-sol";
        int stampedAsked = 0;
        var stamped = new Models(
            new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, tool => tool == "codex" ? "C:\\codex.exe" : null),
            (tool, launcher, ms) => {
                stampedAsked++;
                return new[] { new Models.Choice { Id = codexModel, Label = codexModel, IsDefault = true } };
            },
            tool => tool == "codex" ? codexStamp : "");
        var firstStamped = (Dictionary<string, object>[])((Dictionary<string, object>)stamped.Listed()["models"])["codex"];
        Require(stampedAsked == 1 && (string)firstStamped[0]["id"] == "gpt-6.2-sol", "initial stamped read");
        stamped.Listed();
        Require(stampedAsked == 1, "same stamp reuses cache");
        codexStamp = "v2";
        codexModel = "minimax-m3";
        var afterChange = (Dictionary<string, object>[])((Dictionary<string, object>)stamped.Listed()["models"])["codex"];
        Require(stampedAsked == 2 && (string)afterChange[0]["id"] == "minimax-m3", "changed config stamp invalidates cache immediately");
        codexModel = "deepseek-v4";
        var afterForce = (Dictionary<string, object>[])((Dictionary<string, object>)stamped.Listed(force: true)["models"])["codex"];
        Require(stampedAsked == 3 && (string)afterForce[0]["id"] == "deepseek-v4", "force refresh re-queries even with same stamp");

        // CodexModels.ConfigFingerprint tracks config.toml and referenced model_catalog_json
        string codexDir = Path.Combine(Path.GetDirectoryName(file), "codex-home-fp");
        Directory.CreateDirectory(codexDir);
        string catalogJson = Path.Combine(codexDir, "custom-catalog.json");
        File.WriteAllText(catalogJson, "{\"models\":[]}");
        string configToml = Path.Combine(codexDir, "config.toml");
        File.WriteAllText(configToml, "model = \"gpt-5.6-luna\"\nmodel_catalog_json = \"" + catalogJson.Replace("\\", "\\\\") + "\"\n");
        string fp1 = CodexModels.ConfigFingerprint(codexDir, _ => null);
        File.WriteAllText(catalogJson, "{\"models\":[{\"id\":\"minimax-m3\"}]}");
        string fp2 = CodexModels.ConfigFingerprint(codexDir, _ => null);
        Require(fp1 != fp2, "catalog json edit changes codex fingerprint");

        // CodexModels.Resolve: custom API provider without catalog override queries /models and sets configured model default
        var builtIn = new[] {
            new Models.Choice { Id = "gpt-6.3-astra", Label = "GPT-6.3-Astra", IsDefault = true, Efforts = new[] { "low", "high" } },
            new Models.Choice { Id = "gpt-5.4", Label = "GPT-5.4", Efforts = new[] { "low", "medium", "high" }, DefaultEffort = "medium" }
        };
        var customConfig = new Dictionary<string, object> {
            { "model", "deepseek-v4" },
            { "model_reasoning_effort", "high" },
            { "model_provider", "myapi" },
            { "model_providers", new Dictionary<string, object> {
                { "myapi", new Dictionary<string, object> {
                    { "base_url", "https://api.example.invalid/v1" },
                    { "env_key", "MY_API_KEY" }
                } }
            } }
        };
        bool endpointQueried = false;
        var apiResolved = CodexModels.Resolve(builtIn, customConfig, ep => {
            endpointQueried = true;
            Require(ep.BaseUrl.AbsoluteUri == "https://api.example.invalid/v1" && ep.BearerKey == "tok-123", "endpoint carries base_url and bearer key");
            return CodexModels.ParseOpenAiModels("{\"data\":[{\"id\":\"deepseek-v4\",\"display_name\":\"DeepSeek V4\"},{\"id\":\"gpt-5.4\"},{\"id\":\"bad id\"}]}");
        }, k => k == "MY_API_KEY" ? "tok-123" : null, codexDir);
        Require(endpointQueried && apiResolved.Length == 2
            && apiResolved[0].Id == "deepseek-v4" && apiResolved[0].Label == "DeepSeek V4" && apiResolved[0].IsDefault && apiResolved[0].DefaultEffort == "high"
            && apiResolved[1].Id == "gpt-5.4" && apiResolved[1].Label == "GPT-5.4" && apiResolved[1].Efforts.SequenceEqual(new[] { "low", "medium", "high" }) && !apiResolved[1].IsDefault,
            "custom API /models replaces built-in list, merges metadata and marks configured model default");

        // Custom API where /models fails still puts configured model first as default
        var fallbackResolved = CodexModels.Resolve(builtIn, customConfig, _ => null, _ => null, codexDir);
        Require(fallbackResolved[0].Id == "deepseek-v4" && fallbackResolved[0].IsDefault && fallbackResolved.Count(c => c.IsDefault) == 1,
            "configured model is prepended as default even if /models fails");

        // Custom API with model_catalog_json keeps Codex's model/list without calling /models
        var catalogConfig = new Dictionary<string, object>(customConfig);
        catalogConfig["model"] = "gpt-5.6-luna";
        catalogConfig["model_catalog_json"] = catalogJson;
        bool shouldNotQuery = false;
        var catalogResolved = CodexModels.Resolve(
            new[] {
                new Models.Choice { Id = "gpt-5.6-luna", Label = "MiniMax-M3", Efforts = new[] { "low", "high" }, DefaultEffort = "low" },
                new Models.Choice { Id = "glm-5.4", Label = "glm-5.4", IsDefault = true }
            },
            catalogConfig,
            _ => { shouldNotQuery = true; return null; },
            _ => null, codexDir);
        Require(!shouldNotQuery && catalogResolved.Length == 2
            && catalogResolved[0].Id == "gpt-5.6-luna" && catalogResolved[0].Label == "MiniMax-M3" && catalogResolved[0].IsDefault && catalogResolved[0].DefaultEffort == "high"
            && !catalogResolved[1].IsDefault,
            "catalog override skips /models and aligns default with config.model");

        var teams = new Teams(Path.Combine(Path.GetDirectoryName(file), "choosing.dat"), Hands());
        foreach (var bad in new object[] { new Dictionary<string, object> { { "codex", "gpt 5" } }, new Dictionary<string, object> { { "agy", "gemini-3-pro" } }, "gpt-5" }) {
            bool refused = false;
            try { teams.Start(new Dictionary<string, object> { { "id", "3131313131313131" }, { "mode", "review" }, { "dir", "p" }, { "goal", "g" }, { "tools", new object[] { "claude", "codex" } }, { "models", bad } }); } catch (ArgumentException) { refused = true; }
            Require(refused, "refused models: " + bad);
        }
        string chosen = "3232323232323232";
        var started = teams.Start(new Dictionary<string, object> { { "id", chosen }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "加优惠券" }, { "tools", new object[] { "claude", "codex" } },
            { "models", new Dictionary<string, object> { { "claude", "sonnet" }, { "codex", "" } } } });
        Require(started.Models.Count == 1 && started.Models["claude"] == "sonnet" && tools[started.Members["writer"]] == "claude#sonnet" && Teams.Shown(started)["models"] is Dictionary<string, string>, "the writer is begun with its model; an empty one is the default");
        teams.Turned(started.Members["writer"], "done", "加好了");
        Require(tools[Team(teams, chosen).Members["reviewer"]] == "codex:read", "the reviewer with its tool's default");
        var swapped = teams.Swap(chosen, "reviewer", "agy", "", "gemini-3-pro");
        Require(swapped.Models["agy"] == "gemini-3-pro" && tools[swapped.Members["reviewer"]] == "agy:read#gemini-3-pro" && swapped.Log.Any(s => s.Who == "切换" && s.Text.Contains("模型 gemini-3-pro")), "a swap may choose the model of the one that takes over");
        bool badSwap = false;
        try { teams.Swap(chosen, "writer", "codex", "", "a;b"); } catch (ArgumentException) { badSwap = true; }
        Require(badSwap, "a swap with an unsafe name is refused");
        // A replacement reviewer keeps its own session, model and read-only mode after restart.
        teams.Learn(swapped.Members["reviewer"], "agy", "review-session");
        var again = new Teams(Path.Combine(Path.GetDirectoryName(file), "choosing.dat"), new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) { Begin = Hands().Begin, Say = (terminal, words) => { throw new InvalidOperationException("gone"); }, Stop = t => { }, Changes = d => "" });
        Require(again.All().Single(t => t.Id == chosen).Models["agy"] == "gemini-3-pro", "kept");
        again.Say(chosen, "顺便看看金额格式", "reviewer");
        var resumed = Team(again, chosen);
        Require(resumed.Members["reviewer"] != swapped.Members["reviewer"] && resumed.Sessions["reviewer"].Id == "review-session" &&
            tools[resumed.Members["reviewer"]] == "agy:read#gemini-3-pro", "resumed with its model");
    }

    /// Only 分工协作 goes without a number of rounds; the other ways have theirs, three where none is given.
    static void Rounds() {
        var teams = new Teams(null, Hands());
        foreach (string mode in new[] { "review", "compare" }) {
            bool refused = false;
            try { teams.Start(new Dictionary<string, object> { { "id", "5a5a5a5a5a5a5a5a" }, { "mode", mode }, { "dir", "web-shop" }, { "goal", "改" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 0 } }); }
            catch (ArgumentException) { refused = true; }
            Require(refused, "no rounds are refused for " + mode);
        }
        Require(teams.Start(new Dictionary<string, object> { { "id", "5b5b5b5b5b5b5b5b" }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "改" }, { "tools", new object[] { "claude", "codex" } } }).Rounds == 3, "rounds not given: three");
    }

    /// A team's members' conversations: known by the terminals that run them, kept when they are replaced, listed
    /// under the task until it is removed, when every terminal it began is closed; the tasks in short for the lists.
    static void Grouping(string file) {
        string kept = Path.Combine(Path.GetDirectoryName(file), "grouping.dat");
        var teams = new Teams(kept, Hands());
        string id = "4141414141414141", first = "11111111-2222-3333-4444-555555555555", second = "66666666-7777-8888-9999-000000000000";
        teams.Start(new Dictionary<string, object> { { "id", id }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "改主题" }, { "tools", new object[] { "claude", "codex" } } });
        string writer = Team(teams, id).Members["writer"];
        teams.Learn(writer, "claude", first);
        teams.Learn("t-unknown", "claude", "aaaaaaaa-2222-3333-4444-555555555555");
        var team = Team(teams, id);
        Require(team.Sessions["writer"].Id == first && team.Sessions["writer"].Tool == "claude" && team.Past.Count == 1, "a member's conversation is known by its terminal; others' are not taken");
        Require(teams.TeamOf(writer, "claude", first) == id && teams.TeamOf("claude", first) == id && teams.TeamOf("t-x", "claude", "") == "", "listed under the task by terminal and by conversation");
        var shown = (Dictionary<string, object>)Teams.Shown(team)["member_sessions"];
        var seat = (Dictionary<string, object>)shown["writer"];
        Require((string)seat["id"] == first && (string)seat["tool"] == "claude" && ((Dictionary<string, string>)Teams.Shown(team)["members"])["writer"] == writer, "the detail: role -> terminal, and role -> conversation");
        var swapped = teams.Swap(id, "writer", "agy");
        teams.Learn(swapped.Members["writer"], "agy", second);
        team = Team(teams, id);
        Require(team.Sessions["writer"].Id == second && team.Past.Count == 2 && teams.TeamOf("claude", first) == id && teams.TeamOf(writer, "claude", first) == id, "a replaced member's conversation stays under the task");
        // the cards: newest first, in seconds, with whether a member it waits for asks for a confirmation
        var cards = teams.Cards(terminal => terminal == swapped.Members["writer"]);
        var card = cards.Single(c => (string)c["id"] == id);
        long now = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
        Require(new[] { "id", "dir", "goal", "mode", "state", "phase", "note", "updated", "awaited", "tools", "models", "confirm" }.All(card.ContainsKey) && Math.Abs((long)card["updated"] - now) < 60
            && (bool)card["confirm"] && (string)card["goal"] == "改主题", "a card says what the lists need, its time in seconds");
        Require(!teams.Cards(terminal => false).Single(c => (string)c["id"] == id).ContainsKey("confirm"), "confirm only where one asks");
        string other = "4242424242424242";
        teams.Start(new Dictionary<string, object> { { "id", other }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "别的任务" }, { "tools", new object[] { "codex", "claude" } } });
        string otherWriter = Team(teams, other).Members["writer"];
        // kept, and gone with the task: the conversations are history of their own again
        var reread = new Teams(kept, Hands());
        Require(reread.TeamOf("claude", first) == id && reread.All().Single(t => t.Id == id).Sessions["writer"].Id == second, "kept across a restart");
        reread.Stop(id);
        closed.Clear();
        Require(reread.Remove(id) && reread.TeamOf("claude", first) == "" && reread.TeamOf("agy", second) == "" && reread.Cards(t => false).All(c => (string)c["id"] != id), "after the task is removed its conversations are listed by themselves");
        Require(closed.Count == 2 && closed.Contains(writer) && closed.Contains(swapped.Members["writer"]), "its terminals are closed, the replaced one too, across a restart");
        Require(!closed.Contains(otherWriter) && Team(reread, other).State == "paused" && Team(reread, other).Members["writer"] == otherWriter, "another task's terminal is left open");
        closed.Clear();
        reread.Stop(other);
        Require(reread.Remove(other) && closed.SequenceEqual(new[] { otherWriter }), "removing the other task closes only its own terminal");
    }

    static void CollaborationAttachments(string folder) {
        string relative = ".remote-ai/attachments/20261121-123456-a1b2c3.png";
        string absolute = Path.Combine(folder, relative.Replace('/', Path.DirectorySeparatorChar));
        Directory.CreateDirectory(Path.GetDirectoryName(absolute));
        File.WriteAllBytes(absolute, new byte[] { 0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a });
        var attachments = Attachments.Read(folder, new object[] { relative });
        string line = "\u9644\u56fe\uff1a" + Path.GetFullPath(absolute);
        var deliveredImages = new Dictionary<string, string[]>();
        var hands = new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
            Begin = one => {
                string terminal = "attach-" + (++made);
                tools[terminal] = one.Tool;
                deliveredImages[terminal] = (one.Attachments ?? new Attachment[0]).Select(image => image.RelativePath).ToArray();
                told.Add(new[] { terminal, one.Tool, one.Words });
                return terminal;
            },
            Say = (terminal, words) => {
                if (terminal == "gone") throw new InvalidOperationException("member is gone");
                told.Add(new[] { terminal, "", words });
            },
            SayWithAttachments = (terminal, words, images) => {
                deliveredImages[terminal] = (images ?? new Attachment[0]).Select(image => image.RelativePath).ToArray();
                told.Add(new[] { terminal, "", Attachments.WithText(words, images) });
            },
            Stop = terminal => { },
            Changes = dir => ""
        };

        var teams = new Teams(Path.Combine(folder, "attachments.dat"), hands);
        string paused = "c3c3c3c3c3c3c3c3";
        teams.Start(new Dictionary<string, object> {
            { "id", paused }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "resume with screenshot" },
            { "tools", new object[] { "claude", "codex" } }, { "rounds", 1 }
        });
        string writer = Team(teams, paused).Members["writer"];
        teams.Turned(writer, "done", "initial draft");
        string reviewer = Team(teams, paused).Members["reviewer"];
        teams.Turned(reviewer, "done", "REVIEW: CHANGES\nplease continue");
        Require(Team(teams, paused).State == "paused" && Team(teams, paused).Spent, "review task pauses with its round spent");
        teams.Say(paused, "continue with the screenshot", "", attachments);
        Require(Team(teams, paused).State == "running" && Last(writer).Contains("continue with the screenshot") && Last(writer).Contains(line),
            "a paused team_say resumes the kept work with the attachment path");
        Require(deliveredImages[writer].SequenceEqual(new[] { relative }), "paused team_say resumes the member with an attachment");
    }

    /// A conversation of the user's turned into 写审: it is the writer, and what was agreed in it reaches the reviewer.
    static void Promoting(string folder) {
        var dead = new HashSet<string>();
        var openedSessions = new List<string>();
        var hands = new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
            Begin = one => {
                if (one.Session == "unresumable-session-id") throw new InvalidOperationException("resume failed");
                string t = "pro-" + (++made);
                tools[t] = one.Tool + (one.Read ? ":read" : "") + (one.Model.Length > 0 ? "#" + one.Model : "") + (one.Effort.Length > 0 ? "~" + one.Effort : "");
                openedSessions.Add(t + ":" + one.Session);
                told.Add(new[] { t, one.Tool, one.Words });
                return t;
            },
            Say = (terminal, words) => {
                if (dead.Contains(terminal)) throw new InvalidOperationException("这个成员的对话已经结束");
                told.Add(new[] { terminal, "", words });
            },
            Stop = terminal => stopped.Add(terminal),
            Close = terminal => closed.Add(terminal),
            Changes = dir => changes,
            Available = () => new[] { "codex", "claude", "agy" }
        };
        string file = Path.Combine(folder, "promote.dat");
        var teams = new Teams(file, hands);

        // UI idle promotion into review mode: immediately delivers writer kickoff prompt, and reviewer gets Context
        string revId = "9393939393939393";
        var revReq = new Dictionary<string, object> {
            { "id", revId }, { "mode", "review" }, { "dir", "web-shop" },
            { "goal", "完成退款接口重构" },
            { "tools", new object[] { "claude", "codex" } },
            { "rounds", 2 }
        };
        var revSrc = new Teams.SourceChat {
            Terminal = "live-chat-2", Tool = "claude", Dir = "web-shop",
            Session = "22222222-2222-4222-8222-222222222222",
            Context = "最近结论：已约定退款接口保持幂等键 idempotency_key 不变。",
            InTurn = false
        };
        string revPrompt;
        teams.Promote(revReq, revSrc, out revPrompt);
        Require(Last("live-chat-2").Contains("对话已转为协作任务 · 写审") && Last("live-chat-2").Contains("完成退款接口重构"),
            "UI idle promotion delivers kickoff prompt directly to existing writer terminal");
        changes = "M RefundApi.cs";
        teams.Turned("live-chat-2", "done", "已完成退款接口重构并跑过单测");
        string reviewer = Team(teams, revId).Members["reviewer"];
        Require(Last(reviewer).Contains("idempotency_key") && Last(reviewer).Contains("RefundApi.cs"),
            "review mode reviewer receives pre-collaboration Context alongside diff: " + Last(reviewer));
    }

    static void Panel(string folder) {
        string file = Path.Combine(folder, "panel.dat"), id = "abcdefabcdefabcd";
        var input = new Dictionary<string, object> { { "id", id }, { "mode", "panel" }, { "dir", "paper" },
            { "goal", "检查当前稿件并按授权修订" }, { "context", "当前文件 draft.docx" }, { "rules", "保留原始数据" },
            { "tools", new[] { "claude", "codex", "agy" } }, { "rounds", 2 } };
        var teams = new Teams(file, Hands());
        var t = teams.Start(input);
        string a = t.Members["codex"], b = t.Members["agy"];
        Require(tools[a] == "codex:read" && tools[b] == "agy:read" && Last(a) == Last(b) &&
            Last(a).Contains("draft.docx") && Last(a).Contains("保留原始数据") && !t.Members.ContainsKey("writer"), "same independent brief before editing");
        teams.Turned(b, "done", "REVIEW: CHANGES\n表注不全");
        teams.Turned(b, "done", "重复消息");
        teams = new Teams(file, Hands());
        Require(Team(teams, id).State == "paused" && Team(teams, id).Awaited.SequenceEqual(new[] { "codex" }), "keep only missing reviewer on restart");
        int count = told.Count;
        teams.Resume(id);
        Require(told.Count == count + 1 && Last(a) == Last(b), "only missing review restarted with the same brief");
        teams.Turned(a, "done", "REVIEW: CHANGES\n敏感性分析漏报");
        t = Team(teams, id);
        string w = t.Members["writer"];
        Require(tools[w] == "claude" && Last(w).Contains("表注不全") && Last(w).Contains("敏感性分析漏报")
            && Last(w).IndexOf("敏感性") < Last(w).IndexOf("表注") && !Last(w).Contains("重复消息"), "single editor sees every review in roster order");
        teams.Turned(w, "done", "**PANEL: WAIT**\n1. 表注 2. 结论 3. 回复");
        teams = new Teams(file, Hands());
        bool refused = false;
        try { teams.Resume(id); } catch (InvalidOperationException) { refused = true; }
        Require(refused && Team(teams, id).Phase == "decision", "cannot silently approve pending choices");
        teams.Say(id, "只改第 1、3 条");
        Require(Last(w).Contains("只改第 1、3 条") && Last(w).Contains("2. 结论"), "decision returned to original editor");
        teams.Turned(w, "done", "PANEL: REVISED\n已同步回复");
        Require(Team(teams, id).Round == 2 && Last(a) == Last(b) && Last(a).Contains("只改第 1、3 条") && !Last(a).Contains("敏感性分析漏报"), "same independent recheck and owner constraints");
        teams.Turned(a, "failed", "额度用尽");
        count = told.Count;
        teams.Resume(id);
        Require(told.Count == count + 1 && told.Last()[0] == a, "no resubmission to a reviewer still running");
        teams.Turned(b, "done", "REVIEW: PASS");
        teams.Turned(a, "done", "REVIEW: CHANGES\n另有一处错误");
        teams.Say(id, "核对表注");
        teams.Turned(w, "done", "PANEL: REVISED");
        Require(Team(teams, id).Spent && Team(teams, id).Note.Contains("尚未复审"), "no automatic approval at the limit");
        teams.Resume(id);
        Require(Team(teams, id).Round == 3 && Team(teams, id).Awaited.Count == 2 && Last(a).Contains("核对表注"), "extend rechecks revised files with new guidance");
        count = told.Count;
        System.Threading.Tasks.Parallel.Invoke(() => teams.Turned(a, "done", "REVIEW: PASS\n甲"), () => teams.Turned(b, "done", "REVIEW: PASS\n乙"));
        Require(told.Count == count + 1 && Last(w).Contains("甲") && Last(w).Contains("乙"), "concurrent replies start a single editor");
        teams.Say(id, "再检查摘要");
        teams.Turned(w, "done", "PANEL: DONE");
        Require(Team(teams, id).State == "running" && Last(w).Contains("再检查摘要"), "no dropped guidance during editing");
        teams.Turned(w, "done", "PANEL: DONE");
        Require(Team(teams, id).Note == "会审一致通过", "verified completion");
        teams.Say(id, "继续检查");
        teams.Stop(id);
        count = told.Count;
        teams.Turned(a, "done", "迟到回答");
        Require(Team(teams, id).State == "stopped" && told.Count == count, "stop is terminal until asked");

        var promoted = new Teams(null, Hands());
        input["tools"] = new[] { "claude", "claude", "codex" };
        string intro;
        t = promoted.Promote(input, new Teams.SourceChat { Terminal = "source", Dir = "paper", Tool = "claude", InTurn = true }, out intro);
        Require(intro.Contains("结束当前回合") && t.Phase == "brief" && t.Members.Count == 1, "let the current turn finish first");
        promoted.Turned("source", "done", "开始");
        t = Team(promoted, id);
        Require(tools[t.Members["claude"]] == "claude:read" && t.Members["writer"] == "source", "same tool in a separate read-only conversation");
        promoted.Turned(t.Members["claude"], "done", "不确定");
        promoted.Turned(t.Members["codex"], "done", "REVIEW: PASS");
        Require(Last("source").Contains("不确定"), "original chat receives opinions");
        promoted.Turned("source", "done", "已结束");
        Require(Team(promoted, id).State == "paused", "missing editor status does not pass");
        promoted.Resume(id);
        promoted.Turned("source", "done", "PANEL: DONE");
        Require(Team(promoted, id).Note.Contains("未核实"), "missing verdict never equals unanimous approval");
    }

    /// The members' conversations of a task that is done are closed; those of one that waits, was stopped or has open
    /// points stay, and one that does not close is said in the record.
    static void Closing() {
        var states = new Dictionary<string, string>(); var refused = new HashSet<string>(); int shut = 0;
        var hands = Hands(); var begin = hands.Begin; var say = hands.Say;
        hands.Begin = one => { string t = begin(one); states[t] = "busy"; return t; };
        hands.Say = (t, words) => { if (states[t] == "") throw new InvalidOperationException("ended"); states[t] = "busy"; say(t, words); };
        hands.Close = t => { shut++; if (refused.Contains(t)) throw new InvalidOperationException("拒绝访问"); states[t] = ""; };
        hands.Changes = dir => "";
        var teams = new Teams(null, hands); teams.Closer.RetryMs = 0; Func<string, string> of = t => states.ContainsKey(t) ? states[t] : "";
        Action<string, string, string> end = (t, how, said) => { states[t] = "idle"; teams.Turned(t, how, said); for (int i = 0; i < 3; i++) teams.Sweep(of); };
        int numbers = 0;
        Func<string, string, Teams.Team> start = (id, mode) => {
            var t = teams.Start(new Dictionary<string, object> { { "id", id }, { "mode", mode }, { "dir", "web-shop" }, { "goal", "加优惠券" }, { "rounds", 1 }, { "tools", mode == "panel" ? new object[] { "claude", "codex", "agy" } : new object[] { "claude", "codex" } } });
            return t; };
        Action<string> learn = id => { foreach (var m in Team(teams, id).Members) teams.Learn(m.Value, m.Key == "writer" ? "claude" : "codex", "12345678-1111-4111-8111-" + (++numbers).ToString("000000000000")); };

        string a = "a1a1a1a1a1a1a1a1"; start(a, "review"); string writer = Team(teams, a).Members["writer"];
        end(writer, "done", "写好了"); learn(a); string reviewer = Team(teams, a).Members["reviewer"]; Require(shut == 0, "under review: the writer stays");
        end(reviewer, "done", "REVIEW: PASS\n可以");
        Require(Team(teams, a).State == "done" && shut == 2 && of(writer) == "" && of(reviewer) == "", "passed: both conversations are closed");
        teams.Say(a, "再加一项"); string reopened = Team(teams, a).Members["writer"];
        Require(reopened != writer && of(reopened) == "busy" && Team(teams, a).State == "running", "and can be gone on with");
        teams.Stop(a); states[reopened] = "idle"; for (int i = 0; i < 3; i++) teams.Sweep(of); Require(shut == 2, "stopped: nothing is closed"); teams.Remove(a);

        string b = "b2b2b2b2b2b2b2b2"; shut = 0; start(b, "review"); writer = Team(teams, b).Members["writer"]; end(writer, "done", "写好了"); learn(b); reviewer = Team(teams, b).Members["reviewer"];
        end(reviewer, "done", "REVIEW: CHANGES\n1. 漏了边界"); Require(Team(teams, b).State == "paused" && shut == 0, "rounds spent, findings open: both stay");
        teams.Resume(b); end(Team(teams, b).Members["writer"], "done", "改了"); refused.Add(reviewer); teams.OwnerSpoke("nobody");
        states[reviewer] = "idle"; teams.Turned(reviewer, "done", "REVIEW: PASS"); teams.OwnerSpoke(writer); teams.Sweep(of);
        Require(of(writer) == "idle" && of(reviewer) == "idle" && shut == 1, "one its owner wrote into stays; the other does not close");
        for (int i = 0; i < 6; i++) teams.Sweep(of);
        var log = Team(teams, b).Log.Where(s => s.Text.Contains("未能关闭")).ToArray();
        Require(shut == Closer.MostTries && log.Length == 1 && log[0].Text.Contains("拒绝访问"), "tried again, and said once in the record");
    }

    static void Goals(string cases, string folder) {
        var json = new JavaScriptSerializer();
        var rows = json.Deserialize<Dictionary<string, object[][]>>(File.ReadAllText(cases, Encoding.UTF8));
        foreach (var row in rows["title"]) Require(TaskGoals.Title((string)row[0]) == (string)row[1], "title " + row[0]);
        foreach (var row in rows["same"]) Require(TaskGoals.Same((string)row[0], (string)row[1]) == (bool)row[2], "same " + row[0]);
        string point = Char.ConvertFromUtf32(0x20000);
        Require(TaskGoals.Title(String.Concat(Enumerable.Repeat(point, 25))) == String.Concat(Enumerable.Repeat(point, 19)) + "…", "40 half-width units");
        Require(!TaskGoals.Same(String.Concat(Enumerable.Repeat(point, 10)) + "a", String.Concat(Enumerable.Repeat(point, 10)) + "b"), "minimum length counts code points");
        var hands = Hands(); hands.Workspaces = () => new[] { "web-shop" };
        var teams = new Teams(null, hands);
        Func<int, Dictionary<string, object>> item = i => new Dictionary<string, object> {
            { "id", i.ToString("x16") }, { "dir", "web-shop" }, { "goal", "检查 web-shop 结算" }, { "mode", "lead" }, { "tools", new[] { "codex", "claude" } } };
        var phone = item(1); phone.Remove("dir"); phone.Add("auto_dir", true);
        var desktop = item(2);
        var barrier = new System.Threading.Barrier(2);
        int before = made;
        var both = new[] { phone, desktop }.Select(x => Task.Run(() => { barrier.SignalAndWait(); return teams.Start(x); })).ToArray();
        Task.WaitAll(both);
        string id = both[0].Result.Id; bool duplicate;
        Require(id == both[1].Result.Id && made == before + 1 && teams.All().Length == 1, "phone and console share a single launch");
        var ask = item(3); ask["goal"] = "检查WEB-SHOP结算！"; ask["duplicate"] = "ask";
        Require(teams.Start(ask, out duplicate).Id == id && duplicate, "ask compares normalized goals");
        var from = new Dictionary<string, object>(ask) { { "from_terminal", "source" } };
        string prompt;
        var source = new Teams.SourceChat { Terminal = "source", Tool = "codex", Dir = "web-shop" };
        Require(teams.Promote(from, source, out prompt, out duplicate).Id == id && duplicate && prompt == "" && teams.All().Length == 1,
            "team_start from an existing conversation checks before promoting it");
        var separate = item(4); separate["duplicate"] = "separate";
        var other = teams.Start(separate, out duplicate);
        Require(!duplicate && other.Id != id && teams.Start(separate).Id == other.Id && teams.All().Length == 2, "separate remains idempotent");
        bool refused = false;
        try { teams.Archive(id, true); } catch (InvalidOperationException) { refused = true; }
        Require(refused, "no archive during a run");
        teams.Stop(id); teams.Stop(other.Id);
        Require(teams.Start(ask, out duplicate) != null && duplicate, "recently stopped tasks still match ask");
        var third = teams.Start(item(5)); Require(third.Id == 5.ToString("x16"), "legacy client after completion starts a new task");
        long now = teams.Seconds(); teams.Seconds = () => now + 86400;
        teams.Sweep(t => "");
        Require(teams.All().Count(t => t.Archived) == 2, "one day after stop");
        teams.Say(id, "继续");
        Require(!Team(teams, id).Archived, "follow-up unarchives");
        teams.Archive(other.Id, false);
        Require(!Team(teams, other.Id).Archived, "manual unarchive");

        string file = Path.Combine(folder, "legacy.dat");
        var old = Enumerable.Range(1, 4).Select(i => {
            var x = item(i); x["state"] = i <= 2 ? "running" : "paused";
            x["created"] = now * 1000 + i; x["members"] = new { leader = "member-" + i };
            x["log"] = Enumerable.Range(0, 200).Select(j => new { at = now * 1000 + i, who = "leader", text = j == 0 ? "原记录" + i : "进展" + j }).ToArray();
            return x;
        }).ToArray();
        File.WriteAllBytes(file, ProtectedData.Protect(Encoding.UTF8.GetBytes(json.Serialize(old)), null, DataProtectionScope.CurrentUser));
        for (int pass = 0; pass < 2; pass++) {
            teams = new Teams(file, hands);
            Require(teams.All().Length == 4 && teams.All().All(t => t.Log.First().Text == "原记录" + Convert.ToInt32(t.Id, 16)), "merge preserves originals");
            Require(Team(teams, 2.ToString("x16")).Merged.Count == 2 && teams.All().Count(t => t.Archived) == 2 &&
                Team(teams, 1.ToString("x16")).Log.Any(s => s.Who == "待处理"), "merge once, preserve both interrupted runs");
        }
        teams = new Teams(null, hands);
        for (int i = 1; i <= 60; i++) { var t = teams.Start(item(i)); teams.Stop(t.Id); }
        refused = false;
        try { teams.Start(item(61)); } catch (InvalidOperationException) { refused = true; }
        Require(refused && teams.All().Length == 60, "capacity never drops visible tasks");
        teams.Archive(3.ToString("x16"), true); teams.Seconds = () => now + 10;
        teams.Archive(2.ToString("x16"), true); teams.Start(item(61));
        Require(teams.All().Length == 60 && !teams.All().Any(t => t.Id == 3.ToString("x16")), "only oldest archive is evicted");
        Console.WriteLine("goals: " + rows["title"].Length + " titles, " + rows["same"].Length + " comparisons, concurrent start, migration and retention ok");
    }
    public static int Main(string[] args) {
        string folder = Path.Combine(Path.GetTempPath(), "remote-ai-teams-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        string file = Path.Combine(folder, "teams.dat");
        try {
            // ---- what is read of what the members say
            Require(Teams.Verdict("REVIEW: PASS\n没有问题") == true && Teams.Verdict("**REVIEW: CHANGES**\n1. …") == false && Teams.Verdict("\n\n  review：pass") == true && Teams.Verdict("看起来不错") == null, "the verdict, in the first lines");
            var teams = new Teams(file, Hands());
            // ---- refused
            foreach (var bad in new[] {
                new Dictionary<string, object> { { "id", "x" }, { "mode", "review" }, { "dir", "p" }, { "goal", "g" }, { "tools", new object[] { "claude", "codex" } } },
                new Dictionary<string, object> { { "id", "a1a1a1a1a1a1a1a1" }, { "mode", "vote" }, { "dir", "p" }, { "goal", "g" }, { "tools", new object[] { "claude", "codex" } } },
                new Dictionary<string, object> { { "id", "a1a1a1a1a1a1a1a1" }, { "mode", "review" }, { "dir", "p" }, { "goal", " " }, { "tools", new object[] { "claude", "codex" } } },
                new Dictionary<string, object> { { "id", "a1a1a1a1a1a1a1a1" }, { "mode", "review" }, { "dir", "p" }, { "goal", "g" }, { "tools", new object[] { "claude" } } },
                new Dictionary<string, object> { { "id", "a1a1a1a1a1a1a1a1" }, { "mode", "lead" }, { "dir", "p" }, { "goal", "g" }, { "tools", new object[] { "claude", "claude" } } } }) {
                bool refused = false; try { teams.Start(bad); } catch (ArgumentException) { refused = true; }
                Require(refused, "refused: " + string.Join(",", bad.Select(p => p.Key + "=" + p.Value)));
            }

            // ---- 写审: the writer works, the reviewer reads what changed, its findings go back, until it passes
            string review = "b2b2b2b2b2b2b2b2";
            var started = teams.Start(new Dictionary<string, object> { { "id", review }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "给结算页加上优惠券" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 3 } });
            Require(started.State == "running" && started.Members["writer"] == "t1" && tools["t1"] == "claude" && Last("t1").Contains("给结算页加上优惠券") && Last("t1").Contains("Codex") && started.Awaited.SequenceEqual(new[] { "writer" }), "the writer begins with the goal");
            Require(teams.Start(new Dictionary<string, object> { { "id", review }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "给结算页加上优惠券" }, { "tools", new object[] { "claude", "codex" } } }).Id == review && made == 1, "asked again under the same number: once");
            changes = "文件：\n M checkout.js\n\n+ coupon()";
            teams.Turned("t1", "done", "加好了 coupon()");
            var team = Team(teams, review);
            Require(team.Members["reviewer"] == "t2" && tools["t2"] == "codex:read" && Last("t2").Contains("加好了 coupon()") && Last("t2").Contains("+ coupon()") && Last("t2").Contains("REVIEW: PASS") && team.Awaited.SequenceEqual(new[] { "reviewer" }), "the reviewer, read only, sees the account and the changes");
            teams.Turned("t1", "done", "a turn of the owner's own");
            Require(Team(teams, review).Awaited.SequenceEqual(new[] { "reviewer" }), "a turn nobody awaited changes nothing");
            teams.Turned("t2", "done", "REVIEW: CHANGES\n1. 金额要四舍五入");
            team = Team(teams, review);
            Require(team.Round == 2 && Last("t1").Contains("金额要四舍五入") && Last("t1").Contains("第 2 轮") && team.Awaited.SequenceEqual(new[] { "writer" }), "the findings go back to the writer");
            teams.Turned("t1", "done", "改好了");
            teams.Turned("t2", "done", "**REVIEW: PASS**\n可以了");
            team = Team(teams, review);
            Require(team.State == "done" && team.Note.Contains("审查通过") && team.Awaited.Count == 0 && made == 2, "it passes: done");
            Require(team.Log.Any(s => s.Who == "reviewer" && s.Text.Contains("可以了")), "what each said is in its log");

            // ---- the rounds are spent
            string spent = "c3c3c3c3c3c3c3c3";
            teams.Start(new Dictionary<string, object> { { "id", spent }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "重写" }, { "tools", new object[] { "agy", "claude" } }, { "rounds", 1 } });
            string writer = Team(teams, spent).Members["writer"];
            teams.Turned(writer, "done", "写好了");
            teams.Turned(Team(teams, spent).Members["reviewer"], "done", "REVIEW: CHANGES\n还不行");
            Require(Team(teams, spent).State == "paused" && Team(teams, spent).Note.Contains("已到 1 轮") && Team(teams, spent).Note.Contains("未通过") && Team(teams, spent).Held["writer"].Contains("还不行"),
                "no more rounds than were set, and that is no pass: the findings wait for another round");
            teams.Resume(spent);
            Require(Team(teams, spent).State == "running" && Team(teams, spent).Round == 2 && Last(writer).Contains("还不行") && Last(writer).Contains("第 2 轮"), "继续: the writer gets the findings in a round added");
            teams.Stop(spent);

            // ---- stopped by its owner: what is at work is stopped, and nothing more is passed on
            string halted = "e5e5e5e5e5e5e5e5";
            teams.Start(new Dictionary<string, object> { { "id", halted }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "整理代码" }, { "tools", new object[] { "codex", "claude" } } });
            string busy = Team(teams, halted).Members["writer"];
            teams.Stop(halted);
            Require(stopped.Contains(busy) && Team(teams, halted).State == "stopped", "stopped");
            int before = told.Count;
            teams.Turned(busy, "done", "做完了");
            Require(told.Count == before, "a stopped team passes nothing on");
            bool refusedRemove = false;
            string open = "f6f6f6f6f6f6f6f6";
            teams.Start(new Dictionary<string, object> { { "id", open }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "还在做" }, { "tools", new object[] { "codex", "claude" } } });
            try { teams.Remove(open); } catch (InvalidOperationException) { refusedRemove = true; }
            Require(refusedRemove && teams.Remove(halted), "one at work is not removed; one that stopped is");

            // ---- the program starts again: the tasks are there; one whose members were at work waits to go on
            var again = new Teams(file, Hands());
            var kept = again.All();
            Require(kept.Any(t => t.Id == review && t.State == "done") && kept.Single(t => t.Id == open).State == "paused" && kept.Single(t => t.Id == open).Note.Contains("重新启动"), "kept, and paused where it was at work");
            Require(!File.ReadAllText(file).Contains("还在做"), "kept encrypted");
            // A missing session cannot turn a resume into a new conversation.
            var restarted = kept.Single(t => t.Id == open);
            Require(restarted.Members["writer"].Length > 0, "its member is known");
            int had = made;
            // (the member's terminal of before no longer answers)
            var gone = new Teams(file, new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) { Begin = Hands().Begin, Say = (terminal, words) => { throw new InvalidOperationException("这个成员的对话已经结束"); }, Stop = t => { }, Changes = d => "" });
            gone.Resume(open);
            Require(made == had && Team(gone, open).State == "paused" && Team(gone, open).Members["writer"] == restarted.Members["writer"]
                && Team(gone, open).Note.Contains("原会话编号"), "no launch when the original session is missing");
            bool restartRefused = false;
            try { gone.Restart(open, "writer"); } catch (InvalidOperationException e) { restartRefused = e.Message.Contains("原会话编号"); }
            Require(restartRefused && made == had && Team(gone, open).State == "paused", "same-tool restart also refuses a missing session");
            var attempts = new List<string>();
            var restore = Hands();
            restore.Say = (terminal, words) => { throw new InvalidOperationException("gone"); };
            restore.Begin = one => { attempts.Add(one.Session); throw new InvalidOperationException("resume failed"); };
            gone.Learn(restarted.Members["writer"], "codex", "writer-session");
            var rejected = new Teams(file, restore);
            var pausedTeam = rejected.Say(open, "继续核对");
            Require(attempts.SequenceEqual(new[] { "writer-session" }) && pausedTeam.State == "paused" && pausedTeam.Note.Contains("resume failed")
                && pausedTeam.Members["writer"] == restarted.Members["writer"] && pausedTeam.Sessions["writer"].Id == "writer-session"
                && pausedTeam.Awaited.Contains("writer"), "failed resume keeps member, session and pending role without a second Begin");
            restore.Begin = one => { attempts.Add(one.Session); return Hands().Begin(one); };
            rejected.Resume(open);
            Require(attempts.SequenceEqual(new[] { "writer-session", "writer-session" }) && Team(rejected, open).State == "running", "retry reuses the same session");

            // A resumed reviewer uses its original instructions and read-only mode.
            string revLost = "0707070707070707";
            teams.Start(new Dictionary<string, object> { { "id", revLost }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "修缓存" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 2 } });
            teams.Turned(Team(teams, revLost).Members["writer"], "done", "修好了缓存");
            teams.Learn(Team(teams, revLost).Members["reviewer"], "codex", "review-session");
            changes = "文件：\n M cache.js\n\n+ ttl()";
            var revAgain = new Teams(file, new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) { Begin = Hands().Begin, Say = (terminal, words) => { throw new InvalidOperationException("这个成员的对话已经结束"); }, Stop = t => { }, Changes = d => changes });
            revAgain.Resume(revLost);
            string revTerminal = revAgain.All().Single(t => t.Id == revLost).Members["reviewer"];
            Require(tools[revTerminal] == "codex:read" && Last(revTerminal) == "继续完成上面的任务。" && Team(revAgain, revLost).Sessions["reviewer"].Id == "review-session", "a restarted reviewer keeps read-only mode and original session");

            Require(Teams.Room(new[] { new Quotas.Window { Name = "seven_day", Used = 79.4 } }) == "额度：本周已用 79%" && Teams.Room(new[] { new Quotas.Window { Name = "300m", Used = 79.6 } }) == "额度：300m已用 80%，紧张" && Teams.Room(new[] { new Quotas.Window { Name = "five_hour", Used = 100 } }) == "额度：5 小时窗口已用 100%，已用尽（不可派工）" && Teams.Room(null) == "额度未知", "limits in words, tight from 80% used and exhausted at 100%");
            Require(Teams.IsQuotaError("You've hit your limit · resets 5pm") && Teams.IsQuotaError("HTTP 429 rate_limit_exceeded") && !Teams.IsQuotaError("syntax error on line 3"), "quota error detection");

            // ---- a writer whose account runs out gives way to another AI; the owner may swap one too
            var failHands = new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
                Begin = Hands().Begin, Say = Hands().Say, Stop = Hands().Stop, Changes = d => changes,
                Available = () => new[] { "claude", "codex", "agy" }
            };
            var failTeams = new Teams(null, failHands);

            // Review mode: writer (claude) hits quota -> automatically switches writer to agy with handoff context and continues
            string rf = "1616161616161616";
            changes = "文件：\n M export.js\n\n+ fixExport()";
            failTeams.Start(new Dictionary<string, object> { { "id", rf }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "修复导出乱码" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 3 } });
            string rfClaude = Team(failTeams, rf).Members["writer"];
            failTeams.Turned(rfClaude, "failed", "rate limit reached");
            var rft = Team(failTeams, rf);
            Require(rft.State == "running" && rft.Tools[0] == "agy" && rft.Awaited.SequenceEqual(new[] { "writer" }) && tools[rft.Members["writer"]] == "agy" && Last(rft.Members["writer"]).Contains("fixExport()") && Last(rft.Members["writer"]).Contains("额度已用尽"), "review writer auto-switches to agy with diff context");
            failTeams.Turned(rft.Members["writer"], "done", "已修好导出乱码");
            failTeams.Turned(Team(failTeams, rf).Members["reviewer"], "done", "REVIEW: PASS\n没问题");
            Require(Team(failTeams, rf).State == "done", "review passes after automatic writer failover");

            // Manual swap mid-run: user reassigns active writer from claude to agy with custom note
            string sw = "1717171717171717";
            failTeams.Start(new Dictionary<string, object> { { "id", sw }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "改主题色" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 3 } });
            string swOld = Team(failTeams, sw).Members["writer"];
            var swapped = failTeams.Swap(sw, "writer", "agy", "顺便把暗色模式也调一下");
            Require(stopped.Contains(swOld) && swapped.State == "running" && swapped.Tools[0] == "agy" && Last(swapped.Members["writer"]).Contains("暗色模式也调一下") && swapped.Log.Any(s => s.Who == "切换"), "manual swap stops old terminal and launches chosen AI with note");

            // ---- user interjects mid-run (`Say`), resumes paused with guidance, and continues after `done`
            string follow = "0909090909090909";
            teams.Start(new Dictionary<string, object> { { "id", follow }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "做商品筛选" }, { "tools", new object[] { "claude", "codex" } }, { "rounds", 1 } });
            string fw = Team(teams, follow).Members["writer"];
            teams.Say(follow, "筛选条件还要支持按价格排序", "");
            Require(Last(fw).Contains("【用户插话】") && Last(fw).Contains("按价格排序"), "interject delivered to active writer");
            Require(Team(teams, follow).Log.Any(s => s.Who == "user" && s.Text.Contains("按价格排序")), "interject logged as user");
            teams.Turned(fw, "done", "已加上筛选和价格排序");
            string fr = Team(teams, follow).Members["reviewer"];
            teams.Turned(fr, "done", "REVIEW: PASS\n没问题");
            Require(Team(teams, follow).State == "done", "initial review done");
            // Continue after done: adds round budget and sends follow-up to writer
            var continued = teams.Say(follow, "再加一个库存仅看有货开关", "");
            Require(continued.State == "running" && continued.Round == 2 && continued.Rounds >= 2 && Last(fw).Contains("库存仅看有货开关"), "continued after done into next round");
            teams.Turned(fw, "done", "加上了仅看有货开关");
            teams.Turned(fr, "done", "REVIEW: PASS\n通过");
            Require(Team(teams, follow).State == "done" && Team(teams, follow).Note.Contains("第 2 轮"), "follow-up round completed");

            // ---- 先议后写: both say how they would do it, reading only, then the writer begins with what was said
            string disc = "1010101010101010";
            teams.Start(new Dictionary<string, object> { { "id", disc }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "重构购物车" }, { "tools", new object[] { "codex", "claude" } }, { "discuss", true } });
            var dt = Team(teams, disc);
            Require(dt.Phase == "discuss" && dt.Awaited.OrderBy(x => x).SequenceEqual(new[] { "discuss:claude", "discuss:codex" }), "both are heard first");
            string dClaude = dt.Members["discuss:claude"], dCodex = dt.Members["discuss:codex"];
            Require(tools[dClaude] == "claude:read" && tools[dCodex] == "codex:read" && Last(dClaude).Contains("方案讨论（只读）"), "reading only");
            teams.Turned(dClaude, "done", "建议拆出 CartStore 模块");
            Require(Team(teams, disc).Phase == "discuss", "still discussing while the other works");
            teams.Turned(dCodex, "done", "建议保留快速结算按钮");
            dt = Team(teams, disc);
            Require(dt.Phase == "" && Last(dt.Members["writer"]).Contains("CartStore") && Last(dt.Members["writer"]).Contains("快速结算按钮"), "the writer begins with both proposals");
            teams.Stop(disc);

            // ---- a member restarted keeps its conversation and goes on; gone on with on the phone, it is the member again
            string rs = "2020202020202020"; var restarts = new List<string>();
            var rsHands = Hands(); rsHands.Restart = (terminal, model, effort) => { restarts.Add(terminal + "|" + model); return true; };
            var rsTeams = new Teams(null, rsHands);
            string rsWriter = rsTeams.Start(new Dictionary<string, object> { { "id", rs }, { "mode", "review" }, { "dir", "web-shop" }, { "goal", "改" }, { "tools", new object[] { "claude", "codex" } } }).Members["writer"];
            rsTeams.Learn(rsWriter, "claude", "12345678-1111-4111-8111-123456789abc");
            rsTeams.Turned(rsWriter, "stopped", "");
            Require(Team(rsTeams, rs).State == "paused" && Team(rsTeams, rs).Note.Contains("停止"), "a member stopped on the phone: the task waits");
            rsTeams.Restart(rs, "writer", "opus");
            Require(restarts.Single() == rsWriter + "|opus" && Team(rsTeams, rs).State == "running" && Last(rsWriter) == "继续完成上面的任务。", "restarted with the model, it goes on");
            rsTeams.Closed(rsWriter);
            Require(Team(rsTeams, rs).State == "paused", "its chat closed: the task waits");
            rsTeams.Rejoin("t-rejoined", "claude", "12345678-1111-4111-8111-123456789abc", false);
            Require(Team(rsTeams, rs).State == "running" && Team(rsTeams, rs).Members["writer"] == "t-rejoined" && Last("t-rejoined") == "继续完成上面的任务。", "opened again on the phone, it is the member and goes on");

            // ---- parallel compare in isolated worktrees + refine (`Say`) + pick/discard (`Pick`)
            var wtDirs = new Dictionary<string, string>();
            var appliedTo = new List<string>();
            var cleaned = new List<string>();
            var cmpHands = new Teams.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
                Begin = Hands().Begin,
                Say = Hands().Say, Stop = Hands().Stop, Changes = d => "",
                MakeWorktree = (dir, tid, tool) => { string p = "/wt/" + tid + "/" + tool; wtDirs[tid + ":" + tool] = p; return new Worktrees.Created { Path = p, BaseCommit = "abc1234" }; },
                WorktreeDiff = (p, b) => "diff for " + p,
                WorktreeStat = (p, b) => "1 个文件改动：" + Path.GetFileName(p),
                ApplyWorktree = (dir, p, b) => { appliedTo.Add(p); return "1 个文件改动"; },
                CleanWorktrees = (dir, tid) => cleaned.Add(tid)
            };
            var cmpTeams = new Teams(null, cmpHands);
            string cmpId = "1212121212121212";
            cmpTeams.Start(new Dictionary<string, object> { { "id", cmpId }, { "mode", "compare" }, { "dir", "web-shop" }, { "goal", "优化商品卡片布局" }, { "tools", new object[] { "claude", "codex", "agy" } } });
            var ct = Team(cmpTeams, cmpId);
            Require(ct.State == "running" && ct.Awaited.OrderBy(x => x).SequenceEqual(new[] { "agy", "claude", "codex" }), "compare launches all 3 candidates in parallel");
            Require(tools[ct.Members["claude"]].EndsWith("@/wt/" + cmpId + "/claude") && tools[ct.Members["codex"]].EndsWith("@/wt/" + cmpId + "/codex"), "each candidate runs in its own worktree folder");
            cmpTeams.Turned(ct.Members["claude"], "done", "Claude 方案：紧凑网格");
            cmpTeams.Turned(ct.Members["codex"], "done", "Codex 方案：分层卡片");
            Require(Team(cmpTeams, cmpId).State == "running", "still running while agy works");
            cmpTeams.Turned(ct.Members["agy"], "done", "Agy 方案：留白卡片");
            ct = Team(cmpTeams, cmpId);
            Require(ct.State == "choose" && ct.Diffs["codex"] == "diff for /wt/" + cmpId + "/codex" && ct.Summaries["agy"].Contains("留白卡片"), "all done -> choose with diffs and summaries");
            // User refines one candidate before picking
            cmpTeams.Say(cmpId, "把圆角改小一点", "agy");
            Require(Team(cmpTeams, cmpId).State == "running" && Last(ct.Members["agy"]).Contains("圆角改小一点"), "refine targeted candidate");
            cmpTeams.Turned(ct.Members["agy"], "done", "已改小圆角");
            Require(Team(cmpTeams, cmpId).State == "choose", "back to choose after refinement");
            // User picks codex -> applies worktree & cleans all worktrees
            var picked = cmpTeams.Pick(cmpId, "codex");
            Require(picked.State == "done" && picked.Picked == "codex" && appliedTo.Contains("/wt/" + cmpId + "/codex") && cleaned.Contains(cmpId), "pick applies chosen worktree and cleans up");
            bool refusedAfterPick = false;
            try { cmpTeams.Say(cmpId, "再来一次", ""); } catch (InvalidOperationException) { refusedAfterPick = true; }
            Require(refusedAfterPick, "cannot continue compare after worktrees cleaned");
            // Discard all candidates cleans up without applying
            string discCmp = "1313131313131313";
            cmpTeams.Start(new Dictionary<string, object> { { "id", discCmp }, { "mode", "compare" }, { "dir", "web-shop" }, { "goal", "实验布局" }, { "tools", new object[] { "claude", "codex" } } });
            var dc = Team(cmpTeams, discCmp);
            cmpTeams.Turned(dc.Members["claude"], "done", "方案 A");
            cmpTeams.Turned(dc.Members["codex"], "done", "方案 B");
            int appliedBefore = appliedTo.Count;
            var discarded = cmpTeams.Pick(discCmp, "");
            Require(discarded.State == "done" && discarded.Picked == "" && appliedTo.Count == appliedBefore && cleaned.Contains(discCmp), "discard cleans worktrees without applying");

            Choosing(file);
            Grouping(file);
            Rounds();
            CollaborationAttachments(folder);
            Promoting(folder);
            Panel(folder);
            Closing();
            Goals(args[0], folder);
        } catch (Exception problem) {
            Console.Error.WriteLine("teams check failed: " + problem.Message + "\n" + problem.StackTrace);
            return 1;
        } finally { try { Directory.Delete(folder, true); } catch { } }
        Console.WriteLine("teams: review, rounds, discuss-first, parallel compare/pick, interject/continue, failover, swap, restart/rejoin, models, member sessions, cards, stop/resume and persistence ok");
        return 0;
    }
}
