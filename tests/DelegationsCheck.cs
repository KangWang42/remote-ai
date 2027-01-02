using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using RemoteCli;

/// Verifies the tasks a conversation gives out (Delegations.cs) with stand-in conversations: the task's first words,
/// results told at once to a waiting conversation and after the turn of a busy one (several in one message, long ones
/// left to `task_status`), questions with choices told and answered by number or words, stop and end of the giver
/// stopping its tasks, a task's conversation that ends by itself, who is chosen for a kind of work, what waits for what,
/// going on with a task that is over, the bounds on tasks, and the cards shown.
public static class DelegationsCheck {
    static int checks;
    static void Require(bool yes, string why) { checks++; if (!yes) throw new Exception(why); }

    sealed class Stand {
        public readonly Dictionary<string, string> States = new Dictionary<string, string>();
        public readonly List<string[]> Said = new List<string[]>(), Opened = new List<string[]>();
        public readonly List<string> Stopped = new List<string>(), Closed = new List<string>(), Answered = new List<string>();
        public readonly List<Dictionary<string, object>> Cards = new List<Dictionary<string, object>>();
        /// Conversations that stay when they are closed, and those whose closing fails.
        public readonly HashSet<string> Stuck = new HashSet<string>(), Jammed = new HashSet<string>();
        public bool NoTerminalSlot;
        public Delegations.Opening Last;
        int next;
        public Delegations.Hands Hands() {
            return new Delegations.Hands(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => "fake")) {
                Begin = one => {
                    if (one.Tool == "nope") throw new ArgumentException("电脑上没有安装 nope");
                    Last = one;
                    string id = "child-" + (++next);
                    States[id] = "busy";
                    Opened.Add(new[] { id, one.Tool, one.Words });
                    return new Delegations.Began { Terminal = id, Worktree = one.Worktree ? "C:/wt/" + id : "", Branch = one.Worktree ? "remote-ai/" + id : "" };
                },
                HasTerminalSlot = () => !NoTerminalSlot,
                StateOf = t => States.ContainsKey(t) ? States[t] : "",
                Say = (t, words) => { if (!States.ContainsKey(t) || States[t] == "") throw new InvalidOperationException("ended"); Said.Add(new[] { t, words }); },
                Stop = t => Stopped.Add(t),
                Close = t => { Closed.Add(t); if (Stuck.Contains(t)) return; if (Jammed.Contains(t)) throw new InvalidOperationException("拒绝访问"); States[t] = ""; },
                SessionOf = t => "session-" + t,
                Answer = (t, ask, decision) => { Answered.Add(t + " " + ask + " " + decision); return States.ContainsKey(t) && States[t] == "confirm"; },
                // (a task whose turn ended is heard once its conversation rests)
                Card = (t, card) => { Cards.Add(card); string child = (string)card["terminal"], now; if ("completed failed cancelled".Contains((string)card["state"]) && States.TryGetValue(child, out now) && now == "busy") States[child] = "idle"; } };
        }
    }
    static Dictionary<string, object> Args(params string[] pairs) {
        var args = new Dictionary<string, object>();
        for (int i = 0; i + 1 < pairs.Length; i += 2) args[pairs[i]] = pairs[i + 1];
        return args;
    }
    static string Id(Dictionary<string, object> back) { Require(true.Equals(back["ok"]), "ok: " + (back.ContainsKey("error") ? back["error"] : "")); return (string)back["task_id"]; }

    static void ModelSelection() {
        var models = new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null);
        models.RecordLive("codex", new[] {
            new Models.Choice { Id = "gpt-6.1-sol", IsDefault = true, Efforts = new[] { "medium" } },
            new Models.Choice { Id = "gpt-6-astra" },
            new Models.Choice { Id = "gpt-6.2-astra", Label = "GPT-6.2 Astra", Efforts = new[] { "low", "high" } },
            new Models.Choice { Id = "gpt-image-1" }
        });
        models.RecordLive("claude", new[] { new Models.Choice { Id = "claude-opus-5" }, new Models.Choice { Id = "opus", Label = "Opus 5.5" }, new Models.Choice { Id = "claude-fable-5-1" }, new Models.Choice { Id = "claude-fable-5" }, new Models.Choice { Id = "claude-fable-4-8-20251001" } });
        string id, label, error;
        foreach (string name in new[] { "GPT-6.2-ASTRA", "gpt-6.2 astra", "astra" })
            Require(models.Resolve("codex", name, out id, out label, out error) && id == "gpt-6.2-astra" && label == "GPT-6.2 Astra", name);
        Require(models.Resolve("claude", "Opus", out id, out label, out error) && id == "opus", "exact ID wins over family");
        Require(models.Resolve("claude", "fable", out id, out label, out error) && id == "claude-fable-5-1", "hyphenated version family selects newest");
        Require(!models.Resolve("codex", "gpt", out id, out label, out error) && error.Contains("多个系列") && error.Contains("gpt-6.1-sol") && !error.Contains("image"), "ambiguous family");
        Require(!models.Resolve("codex", "image", out id, out label, out error) && error.Contains("可用模型"), "media excluded from aliases");
        Require(!models.Summary("codex").Contains("image"), "media excluded from summary");
        Require(models.Resolve("agy", "models/gemini", out id, out label, out error) && id == "models/gemini", "empty catalogue passes valid ID");
        Require(!models.Resolve("agy", "bad id", out id, out label, out error), "empty catalogue validates ID");
        Require(models.ResolveEffort("codex", "gpt-6.2-astra", "high", out id, out error) && id == "high", "supported effort");
        Require(!models.ResolveEffort("codex", "gpt-6.2-astra", "max", out id, out error) && error.Contains("low、high"), "unsupported effort lists tiers");
        Require(!models.ResolveEffort("codex", "", "high", out id, out error) && error.Contains("medium"), "default model effort");
        var stand = new Stand();
        stand.States["parent"] = "idle";
        var hands = stand.Hands();
        hands.Models = models;
        var tasks = new Delegations(hands);
        var args = Args("tool", "codex", "task", "审查", "model", "unknown");
        Require(((string)tasks.Start("parent", "claude", args)["error"]).Contains("gpt-6.1-sol") && stand.Last == null, "unknown model refused before launch");
        args["model"] = "astra";
        args["effort"] = "high";
        var back = tasks.Start("parent", "claude", args);
        Id(back);
        Require(stand.Last.Model == "gpt-6.2-astra" && stand.Last.Effort == "high", "resolved opening");
        foreach (var shown in new[] { back, stand.Cards.Last() })
            Require(shown["model"].Equals("gpt-6.2-astra") && shown["effort"].Equals("high"), "resolved card/status fields");
        tasks.Turned("child-1", "done", "完成");
        foreach (var text in new[] { Delegations.Said(Peers.DelegateToolName, back), (string)stand.Cards.Last()["title"], stand.Said.Last()[1] })
            Require(text.Contains("gpt-6.2-astra") && text.Contains("high"), "selection visible: " + text);
    }

    static Models.Choice One(string id, string label, bool isDefault = false) { return new Models.Choice { Id = id, Label = label, IsDefault = isDefault, Efforts = new[] { "low", "high" } }; }
    static Models Catalogue(params Models.Choice[] claude) {
        var models = new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null);
        models.RecordLive("claude", claude);
        models.RecordLive("codex", new[] { One("gpt-6.2-astra", "GPT-6.2 Astra"), One("gpt-6.2-sol", "GPT-6.2 Sol", true) });
        models.RecordLive("agy", new[] { One("gemini-4-carbon", "Carbon"), One("gemini-4-neon", "Neon", true) });
        return models;
    }
    static Delegations With(Stand stand, Models models) {
        var hands = stand.Hands(); hands.Models = models; hands.SessionOf = t => "session-" + t; stand.States["parent"] = "idle";
        return new Delegations(hands);
    }

    /// Where nobody names a model Claude Code works with Opus, though its own default is another; a named one is kept, the
    /// other tools keep their default, and a task that goes on keeps what it was begun with.
    static void DefaultModels() {
        var models = Catalogue(One("sonnet", "Sonnet 5.6", true), One("opus[1m]", "Opus 5.6 (1M)"), One("claude-opus-5-5", "Opus 5.5"), One("claude-opus-5-6", "Opus 5.6"), One("haiku", "Haiku 4.5"));
        Require(models.Default("claude") == "claude-opus-5-6" && models.Default("codex") == "" && models.Default("agy") == "", "the newest Opus without a variant mark; others keep their own");
        Require(models.Cached("claude").Single(c => c.IsDefault).Id == "claude-opus-5-6" && models.Cached("codex").Single(c => c.IsDefault).Id == "gpt-6.2-sol"
            && models.Cached("agy").Single(c => c.IsDefault).Id == "gemini-4-neon" && models.Summary("claude").Contains("默认模型 claude-opus-5-6"), "the list marks what is begun by default");
        Require(Catalogue(One("claude-opus-5-6", "Opus 5.6"), One("opus", "Opus 5.5"), One("sonnet", "Sonnet", true)).Default("claude") == "opus", "the tool's own alias comes first");
        Require(Catalogue(One("sonnet", "Sonnet", true), One("opus[1m]", "Opus")).Default("claude") == "opus[1m]", "a variant where there is no other");
        Require(new Models(new ToolPolicy(System.AppDomain.CurrentDomain.BaseDirectory, t => null), null).Default("claude") == "opus", "the alias before a list is known");

        var stand = new Stand(); var tasks = With(stand, models);
        var back = tasks.Start("parent", "codex", Args("tool", "claude", "task", "改接口", "effort", "high")); string id = Id(back);
        Require(stand.Last.Model == "claude-opus-5-6" && stand.Last.Effort == "high" && back["model"].Equals("claude-opus-5-6") && stand.Cards.Last()["model"].Equals("claude-opus-5-6")
            && !back.ContainsKey("model_note"), "delegate_task without a model");
        foreach (string named in new[] { "sonnet", "haiku" }) {
            string other = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "小改", "model", named)));
            Require(stand.Last.Model == named, "asked for: " + named);
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == other).Child, "done", "好了");
            Require(true.Equals(tasks.Send("parent", other, "再看一处")["ok"]) && stand.Last.Model == named && stand.Last.Session.Length > 0, "task_send keeps " + named);
            tasks.Cancel("parent", other, "");
        }
        foreach (string tool in new[] { "codex", "agy" }) {
            string other = Id(tasks.Start("parent", "claude", Args("tool", tool, "task", "核对")));
            Require(stand.Last.Model == "" && stand.Cards.Last()["default_model"].Equals(tool == "codex" ? "gpt-6.2-sol" : "gemini-4-neon"), tool + " keeps its own default");
            tasks.Cancel("parent", other, "");
        }
        tasks.Turned(tasks.Given("parent").Single(t => t.Id == id).Child, "done", "好了");
        // the list changes meanwhile: a task that goes on does not
        models.RecordLive("claude", new[] { One("opus", "Opus 6"), One("sonnet", "Sonnet 6", true) });
        Require(true.Equals(tasks.Send("parent", id, "补一处")["ok"]) && stand.Last.Model == "claude-opus-5-6" && stand.Last.Effort == "high" && stand.Last.Session.Length > 0, "task_send keeps the model");
        tasks.Turned(tasks.Given("parent").Single(t => t.Id == id).Child, "done", "好了");
        Require(true.Equals(tasks.Start("parent", "codex", Args("task_id", id, "task", "再补一处"))["ok"]) && stand.Last.Model == "claude-opus-5-6" && stand.Last.Session.Length > 0, "delegate_task with task_id too");

        // on the phone: another AI, the same one again, and the tool's own default where it is asked for
        string moved = Id(tasks.Start("parent", "claude", Args("tool", "codex", "task", "转交")));
        Require(true.Equals(tasks.Swap("parent", moved, "claude", null, null, "")["ok"]) && stand.Last.Model == "opus", "handed to Claude Code without a model");
        Require(true.Equals(tasks.Swap("parent", moved, "claude", "sonnet", null, "")["ok"]) && stand.Last.Model == "sonnet", "with one");
        Require(true.Equals(tasks.Swap("parent", moved, "claude", null, null, "")["ok"]) && stand.Last.Model == "sonnet", "begun anew it keeps it");
        Require(true.Equals(tasks.Swap("parent", moved, "claude", "", null, "")["ok"]) && stand.Last.Model == "", "the tool's own default is asked for");
        Require(true.Equals(tasks.Swap("parent", moved, "codex", null, null, "")["ok"]) && stand.Last.Model == "", "Codex keeps its own");
    }

    /// Opus cannot be used: the task goes on with the tool's own default, and that is said with its result.
    static void DefaultModelRefused() {
        var models = Catalogue(One("sonnet", "Sonnet", true), One("haiku", "Haiku"));
        var stand = new Stand(); var tasks = With(stand, models);
        var back = tasks.Start("parent", "codex", Args("tool", "claude", "task", "改接口")); Id(back);
        Require(stand.Last.Model == "" && back["default_model"].Equals("sonnet") && Delegations.Said(Peers.DelegateToolName, back).Contains("没有提供 Opus"), "no Opus in the list: " + Delegations.Said(Peers.DelegateToolName, back));
        tasks.Turned(stand.Last.Terminal, "done", "好了");
        // (the stand-in names the conversations itself)
        tasks.Turned(tasks.Given("parent")[0].Child, "done", "好了");
        Require(stand.Said.Last()[0] == "parent" && stand.Said.Last()[1].Contains("没有提供 Opus"), "told with the result");

        models = Catalogue(One("opus", "Opus"), One("sonnet", "Sonnet", true));
        Func<Delegations, string, Delegations.Task> at = (d, task) => d.Given("parent").Single(t => t.Id == task);
        foreach (string refused in new[] { "You've hit your Opus limit · resets 3pm", "There's an issue with the selected model (opus). It may not exist or you may not have access to it." }) {
            stand = new Stand(); tasks = With(stand, models);
            string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写导出"))), first = at(tasks, id).Child;
            tasks.Turned(first, refused.Contains("limit") ? "done" : "failed", refused);
            Require(at(tasks, id).State == "running" && at(tasks, id).Child != first && stand.Last.Tool == "claude" && stand.Last.Model == "" && stand.Last.Words.Contains("写导出") && stand.Said.Count == 0, "the same tool goes on: " + refused);
            tasks.Turned(at(tasks, id).Child, "done", "导出写好了");
            Require(stand.Said.Last()[1].Contains("默认模型 opus 不可用或额度已用完") && stand.Said.Last()[1].Contains("导出写好了") && stand.Cards.Last().ContainsKey("model_note"), "told with the result: " + stand.Said.Last()[1]);
            tasks.Send("parent", id, "再补一处");
            Require(stand.Last.Model == "" && stand.Last.Session.Length > 0, "and goes on with what it ended with");
        }
        // after a result, the conversation itself goes on with the other model
        stand = new Stand(); tasks = With(stand, models);
        string again = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写导出")));
        tasks.Turned(at(tasks, again).Child, "done", "好了"); tasks.Send("parent", again, "改表头"); string session = stand.Last.Session;
        tasks.Turned(at(tasks, again).Child, "failed", "You've reached your Opus limit");
        Require(stand.Last.Model == "" && stand.Last.Session == "session-child-2" && session == "session-child-1" && stand.Last.Words.StartsWith("【继续】"), "resumed: " + stand.Last.Session);

        // one that was asked for is not replaced, nor is the whole account's limit taken for the model's
        stand = new Stand(); tasks = With(stand, models);
        string named = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写", "model", "opus"))), whole = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写")));
        tasks.Turned(at(tasks, named).Child, "failed", "You've hit your Opus limit"); tasks.Turned(at(tasks, whole).Child, "failed", "You've hit your usage limit.");
        Require(at(tasks, named).State == "failed" && at(tasks, whole).State == "failed" && stand.Opened.Count == 2, "told as failed");
    }

    /// A turn that ended with a note of progress is no result: the task is sent back, twice at most.
    static void Progress() {
        string historical = "I'm generating the icon assets and preview sheets now; I'll inspect the renders as soon as the script finishes.";
        Require(Delegations.Progress(historical), "historical progress note must be recognized as in-progress");
        Require(Delegations.Progress("Unit tests passed. " + historical), "earlier passed step does not mask trailing progress note");
        Require(Delegations.Progress("Running the test suite now; I'll report back as soon as it finishes."), "English in-progress variant recognized");
        // a whole reply that only says what is being checked now (a member's real reply, taken for its result once)
        Require(Delegations.Progress("Checking the updated organizer UI, workbench guards, and Android aggregate checks now."), "a bare 'Checking … now.' is progress");
        Require(Delegations.Progress("Now verifying the relay endpoint and the phone page."), "'Now verifying …' is progress");
        Require(Delegations.Progress("I'm checking the Android aggregate now."), "'I'm checking … now' is progress");
        Require(Delegations.Progress("正在检查整理页和安卓聚合测试。"), "正在检查 is progress");
        Require(!Delegations.Progress("Checked the updated organizer UI, workbench guards, and Android aggregate checks: python tests/organize_ui_check.py and tests/android_aggregate_check.py passed."), "the same checks reported done are a result");
        Require(!Delegations.Progress("Checking the updated organizer UI, workbench guards, and Android aggregate checks now.\n\nResults: organize_ui_check.py passed, Android aggregate check passed, no changes needed."), "the opening line followed by the results is a result");
        Require(!Delegations.Progress("Checking the organizer UI now showed one overlap, which I fixed; organize_ui_check.py passed afterwards."), "a check that already ran and passed is a result");
        Require(!Delegations.Progress("已检查整理页和安卓聚合测试，全部通过。"), "已检查 … 通过 is a result");

        // Contrast 1: completed reports (plain Chinese, plain English reusing the same nouns, and explicit DONE)
        Require(!Delegations.Progress("已完成图标资源生成与预览检查，更新了 remote-ai.ico 和 Android 图标，python tests/icon_assets_check.py 全部通过。"), "plain Chinese completion is not progress");
        Require(!Delegations.Progress("Finished generating the icon assets and preview sheets; inspected the 16px and 32px renders and icon_assets_check.py passed."), "plain English completion reusing nouns is not progress");
        Require(!Delegations.Progress("图标资源和预览图已生成并核对完成。\nDONE: 已更新图标并通过 icon_assets_check.py"), "DONE completion is not progress");

        // Contrast 2: explicitly blocked reports (even when mentioning waiting/continuing)
        Require(!Delegations.Progress("阻塞：缺少发布签名密钥目录，正在等用户确认路径，无法继续打包。"), "Chinese explicit blocker is not progress");
        Require(!Delegations.Progress("Blocked: Chrome is missing on this machine; waiting for environment setup before running browser checks."), "English explicit blocker is not progress");
        Require(!Delegations.Progress("- **受阻：** 目标目录权限不足，无法写入测试产物，需领队决定是否改用临时目录。"), "formatted blocker is not progress");

        // Contrast 3: completion reports retrospectively referencing earlier waiting
        Require(!Delegations.Progress("先运行脚本生成图标，当时脚本仍在运行，等待结果返回后继续检查。\n\n结果：脚本已跑完，核对了 16px/32px 渲染图，python tests/icon_assets_check.py 全部通过。"),
            "earlier-paragraph waiting in multi-paragraph completion report is not progress");
        Require(!Delegations.Progress("此前测试仍在运行，等待脚本跑完后我核对了全部渲染图并确认通过。\nDONE: 图标资源与预览图均已通过检查"),
            "retrospective waiting with DONE is not progress");
        Require(!Delegations.Progress("After waiting for the script to finish, I inspected the 16px and 32px renders and confirmed icon_assets_check.py passed."),
            "single-paragraph English completion retrospectively referencing waiting is not progress");
        Require(!Delegations.Progress("Tests were still running earlier, and the build was in progress, but all checks are green now."),
            "past-tense retrospective waiting is not progress");
        Require(!Delegations.Progress("等脚本跑完后我核对了 16px/32px 渲染图，改动已保存且 python tests/icon_assets_check.py 全部通过。"),
            "single-paragraph Chinese completion retrospectively referencing waiting is not progress");

        var stand = new Stand(); var tasks = new Delegations(stand.Hands()); stand.States["parent"] = "idle";
        string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "跑测试"))), child = tasks.Given("parent")[0].Child;
        for (int i = 0; i < 2; i++) { tasks.Turned(child, "done", "还在跑测试，稍后回报。"); Require(stand.Said.Last()[0] == child && stand.Said.Last()[1] == Delegations.KeepAtIt, "sent back"); }
        tasks.Turned(child, "done", "还在跑测试，稍后回报。");
        Require((string)tasks.Status("parent", id)["state"] == "completed" && stand.Said.Last()[0] == "parent", "the third time it is handed in as it is");
    }

    /// Who does it where no tool is named: by the kind of work, the account and the load; another one takes over where
    /// the account runs out. A named member may be replaced only in fully managed work.
    static void Picking() {
        var used = new Dictionary<string, double>(); var stand = new Stand(); var hands = stand.Hands();
        hands.Available = () => new[] { "agy", "claude", "codex" };
        hands.Limits = tool => used.ContainsKey(tool) ? new[] { new Quotas.Window { Name = "five_hour", Used = used[tool] } } : null;
        Func<Delegations, string, string> pick = (d, kind) => { var back = d.Start("parent", "codex", Args("kind", kind, "task", "做")); Id(back); return (string)back["tool"]; };
        Func<Delegations> fresh = () => { stand.States["parent"] = "idle"; return new Delegations(hands); };
        Require(pick(fresh(), "build") == "codex" && pick(fresh(), "ui") == "claude" && pick(fresh(), "research") == "agy" && stand.Last.Read, "each kind to the one good at it");
        Require(pick(fresh(), "review") == "claude" && stand.Last.Read, "a review by another than the giver, reading only");
        var busy = fresh(); var three = new[] { pick(busy, "build"), pick(busy, "build"), pick(busy, "build") };
        Require(three.Distinct().Count() >= 2, "work given out together is spread: " + String.Join(",", three));
        used["codex"] = 90;
        Require(pick(fresh(), "build") == "codex", "known headroom before unknown");
        used["claude"] = 10; Require(pick(fresh(), "build") == "claude", "an account nearly used up gives way");
        used["claude"] = 100; used["agy"] = 100; Require(pick(fresh(), "ui") == "codex", "one used up is not chosen");
        used["codex"] = 100; Require(((string)fresh().Start("parent", "codex", Args("task", "做"))["error"]).Contains("当前 AI"), "none left: stay with current AI");
        used.Clear();
        Require(((string)fresh().Start("parent", "codex", Args("task", "做", "kind", "魔法"))["error"]).Contains("kind"), "kinds are checked");
        // it runs out in the middle: the next one takes over, with what was asked and a word to look at what is there
        var tasks = fresh(); string id = Id(tasks.Start("parent", "claude", Args("kind", "build", "task", "写导出"))), child = tasks.Given("parent")[0].Child;
        int said = stand.Said.Count;
        tasks.Turned(child, "done", "You've hit your usage limit.");
        var now = tasks.Given("parent")[0];
        Require(now.State == "running" && now.Tool == "claude" && now.Child != child && stand.Closed.Contains(child) && stand.Last.Words.Contains("写导出") && stand.Last.Words.Contains("git diff") && stand.Said.Count == said, "another AI takes it over: " + stand.Last.Words);
        Require(pick(tasks, "debug") != "codex", "the one that ran out is passed over for now");
        tasks.Turned(now.Child, "failed", "quota exceeded"); tasks.Turned(tasks.Given("parent").First(t => t.Id == id).Child, "failed", "quota exceeded");
        Require((string)tasks.Status("parent", id)["state"] == "failed" && stand.Said.Last()[0] == "parent", "after all were tried it fails, and that is told");
        tasks = fresh(); id = Id(tasks.Start("parent", "claude", Args("tool", "codex", "task", "写")));
        tasks.Turned(tasks.Given("parent")[0].Child, "failed", "usage limit reached");
        Require((string)tasks.Status("parent", id)["state"] == "failed", "independent chat keeps a named tool");
        hands.AutoTeam = p => true;
        hands.Available = () => new[] { "codex" };
        tasks = fresh(); long tick = tasks.Seconds(); tasks.Seconds = () => tick;
        id = Id(tasks.Start("parent", "claude", Args("tool", "codex", "task", "写")));
        child = tasks.Given("parent")[0].Child;
        stand.States[child] = "idle";
        tasks.Turned(child, "failed", "quota exceeded");
        Require(tasks.Given("parent")[0].State == "queued" && tasks.Given("parent")[0].RetryAt == tick + 1800, "queue instead of failing");
        int opened = stand.Opened.Count;
        tasks.Sweep(); Require(stand.Opened.Count == opened, "queued member waits");
        tick += 1800; tasks.Sweep(); tasks.Sweep();
        Require(stand.Opened.Count == opened + 1 && stand.Last.Session == "session-" + child && tasks.Given("parent")[0].Id == id, "member retries once in original session");
    }

    static void AutoProjects() {
        var stand = new Stand(); var hands = stand.Hands();
        var names = Enumerable.Range(1, 12).Select(i => "项目" + i).ToList();
        hands.Workspaces = () => names;
        hands.AutoDirOf = t => t == "leader" ? "项目11" : null;
        hands.DirsOf = t => t == "manual" ? new[] { "项目1" } : null;
        var tasks = new Delegations(hands);
        var args = Args("task", "检查", "dir", "项目12", "tool", "claude");
        args["files"] = new[] { "main.cs" };
        Require(true.Equals(tasks.Start("manual", "codex", args)["ok"]) && tasks.DirsOf("manual")[0] == "项目1", "work goes to any project here, its own first");
        Require(tasks.DirsOf("leader").Length == 12 && tasks.DirsOf("leader")[0] == "项目11", "automatic grant puts actual working directory first");
        Id(tasks.Start("leader", "codex", args));
        args["dir"] = "项目11";
        Require((string)tasks.Start("leader", "codex", args)["state"] == "running", "same file in another project runs");
        args.Remove("dir");
        Require((string)tasks.Start("leader", "codex", args)["state"] == "queued", "implicit and selected working directory collide");
        args["dir"] = "新增";
        Require(!true.Equals(tasks.Start("leader", "codex", args)["ok"]), "unknown project");
        names.Add("新增");
        Id(tasks.Start("leader", "codex", args));
        names.Remove("新增");
        Require(!true.Equals(tasks.Start("leader", "codex", args)["ok"]), "removed project is gone at once");
        names.Remove("项目11");
        args["dir"] = names[0];
        Require((string)tasks.Start("leader", "codex", args)["state"] == "running", "removing the initial folder does not merge file queues");
    }

    static void Projects() {
        var stand = new Stand(); var hands = stand.Hands();
        hands.DirsOf = t => t == "lead" ? new[] { "shop" } : null;
        hands.Workspaces = () => new[] { "论文", "shop" };
        var tasks = new Delegations(hands);
        stand.States["lead"] = "busy";
        var args = Args("tool", "claude", "task", "改说明", "files", "README.md", "dir", "shop");
        foreach (var bad in new object[] { "other", "../shop", "", null, 1 }) {
            args["dir"] = bad;
            Require(((string)tasks.Start("lead", "codex", args)["error"]).Contains("这台电脑上没有项目"), "only projects of this computer");
        }
        Require(stand.Opened.Count == 0, "no rejected task reached the launcher");
        args["dir"] = "shop";
        var shop = tasks.Start("lead", "codex", args);
        Require((string)shop["state"] == "running" && stand.Last.Dir == "shop", "the first project starts");
        args["dir"] = "论文";
        var paper = tasks.Start("lead", "codex", args);
        Require((string)paper["state"] == "running" && stand.Last.Dir == "论文" && stand.Opened.Count == 2, "same path in another project starts immediately");
        Require(!stand.Last.Words.Contains("同时在做的工作"), "no warning about unrelated projects");
        Require((string)paper["dir"] == "论文" && (string)stand.Cards.Last()["dir"] == "论文", "card and tool result name the project");
        var parent = new TerminalAgent.LiveTerminal { Dir = "shop", Folder = "shop-folder", WorktreeId = "shop-tree", WorktreePath = "shop-path", Branch = "shop-branch" };
        var folders = new Dictionary<string, string> { { "论文", AppDomain.CurrentDomain.BaseDirectory } };
        var live = TerminalAgent.TaskTerminal(stand.Last, parent, folders, "edit");
        Require(live.Dir == "论文" && live.Folder == folders["论文"] && live.WorktreeId == "" && live.WorktreePath == "" && live.Branch == "", "a different project never inherits the parent worktree");
        folders.Clear();
        bool refused = false;
        try { TerminalAgent.TaskTerminal(stand.Last, parent, folders, "edit"); } catch (ArgumentException) { refused = true; }
        Require(refused, "a workspace removed before launch is refused");
        args["files"] = "./readme.MD";
        var second = tasks.Start("lead", "codex", args);
        Require((string)second["state"] == "queued" && (string)second["dir"] == "论文", "same project waits");
        args.Remove("dir");
        var implicitShop = tasks.Start("lead", "codex", args);
        Require((string)implicitShop["state"] == "queued" && !implicitShop.ContainsKey("dir"), "implicit project and explicit first project collide");
        tasks.Turned((string)paper["terminal"], "done", "已改");
        Require(stand.Opened.Count == 3 && stand.Last.Dir == "论文", "only the other paper task is released");
        tasks.Turned((string)shop["terminal"], "done", "已改");
        Require(stand.Opened.Count == 4 && stand.Last.Dir == "", "default project inherits the parent folder");
        live = TerminalAgent.TaskTerminal(stand.Last, parent, folders, "edit");
        Require(live.Dir == parent.Dir && live.Folder == parent.Folder && live.WorktreePath == parent.WorktreePath, "an implicit project keeps the parent worktree");
    }

    /// What waits: for another task (whose result it is given), for files another one is changing.
    static void Ordering() {
        var stand = new Stand(); var tasks = new Delegations(stand.Hands()); stand.States["parent"] = "busy";
        Func<string, Delegations.Task> of = id => tasks.Given("parent").Single(t => t.Id == id);
        string api = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写接口", "title", "接口", "files", "src/api")));
        var started = tasks.Start("parent", "codex", Args("tool", "agy", "task", "接页面", "title", "页面", "after", api)); string page = Id(started);
        Require((string)started["state"] == "queued" && Delegations.Said(Peers.DelegateToolName, started).Contains("排队") && Delegations.Said(Peers.DelegateToolName, started).Contains("接口") && stand.Opened.Count == 1, "waits for the one before it");
        string same = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "改路由", "files", "./src\\api/route.js")));
        Require(of(same).State == "queued" && of(same).Note.Contains("同样的文件"), "two do not change the same files at once");
        string apart = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "改路由", "files", "src/api", "isolation", "worktree"))), read = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "看", "files", "src/api", "kind", "review"))), other = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "改样式", "files", "src/apiary.css")));
        Require(of(apart).State == "running" && of(read).State == "running" && of(other).State == "running" && stand.Last.Words.Contains("同时在做的工作") && stand.Last.Words.Contains("接口（src/api）"), "a worktree, reading, and other files do not clash; each knows of the others");
        tasks.Send("parent", page, "按钮用主色");
        tasks.Turned(of(api).Child, "done", "GET /cart 返回 items");
        Require(of(page).State == "running" && of(same).State == "running", "both begin");
        string words = stand.Opened.First(o => o[0] == of(page).Child)[2];
        Require(words.Contains("前置工作的结果：接口") && words.Contains("GET /cart 返回 items") && words.Contains("按钮用主色"), "with the result it needs and what was added while it waited: " + words);
        string last = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "验收", "after", page)));
        tasks.Turned(of(page).Child, "failed", "编译不过");
        Require(of(last).State == "failed" && of(last).Error.Contains("前置子任务"), "what needed a task that failed is not begun");
        Require(((string)tasks.Start("parent", "codex", Args("tool", "agy", "task", "x", "after", page))["error"]).Contains("没有完成") && ((string)tasks.Start("parent", "codex", Args("tool", "agy", "task", "x", "after", "nope"))["error"]).Contains("没有找到"), "nothing waits for what will not come");
        Require(tasks.Pending("parent"), "results are owed to the giver");
    }

    static void ReferencePaths() {
        var stand = new Stand(); var tasks = new Delegations(stand.Hands()); stand.States["parent"] = "busy";
        var args = Args("tool", "claude", "task", "按参考页面样式完成");
        args["references"] = new object[] { "./.agents/skills/remote-ai-ui/references/station/reference.json", "docs/ui-reference.html" };
        var back = tasks.Start("parent", "codex", args);
        string id = Id(back);
        var task = tasks.Given("parent").Single(t => t.Id == id);
        Require(task.References.SequenceEqual(new[] { ".agents/skills/remote-ai-ui/references/station/reference.json", "docs/ui-reference.html" }), "reference paths normalized");
        Require(stand.Last.Words.Contains("只读参考文件") && stand.Last.Words.Contains("docs/ui-reference.html"), "reference paths reach member prompt");
        Require(((string)Delegations.Said(Peers.DelegateToolName, back)).Contains("只读参考文件"), "reference paths shown in tool result");
        foreach (object bad in new[] {
            (object)new[] { "../outside.html" }, new[] { ".env.example" }, new[] { "secrets/auth.json" },
            new[] { "references/no-extension" }, new[] { "references/a?.png" }
        }) {
            var rejected = Args("tool", "claude", "task", "x");
            rejected["references"] = bad;
            Require(!true.Equals(tasks.Start("parent", "codex", rejected)["ok"]), "unsafe reference path refused");
        }
    }

    /// More for a task: at work it hears it, over it goes on in the same conversation; given to another AI; taken over
    /// with the conversation that gave it out.
    static void Continuing() {
        var unknown = new Stand();
        var nameless = unknown.Hands(); nameless.SessionOf = null;
        var lost = new Delegations(nameless);
        string lostId = Id(lost.Start("parent", "codex", Args("task", "检查", "tool", "claude")));
        lost.Turned(lost.Given("parent").Single().Child, "done", "已检查");
        var refused = lost.Send("parent", lostId, "继续检查");
        Require(false.Equals(refused["ok"]) && ((string)refused["error"]).Contains("会话编号") &&
            unknown.Opened.Count == 1 && lost.Given("parent").Single().State == "completed", "no silent fresh start when original session is unavailable");
        var stand = new Stand(); var hands = stand.Hands(); hands.SessionOf = t => "session-" + t; var tasks = new Delegations(hands); stand.States["parent"] = "idle";
        string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "写接口"))), child = tasks.Given("parent")[0].Child;
        var follow = tasks.Start("parent", "codex", Args("task", "改接口", "session", "session-" + child));
        Require(Id(follow) == id && stand.Said.Last()[0] == child && Delegations.Said(Peers.DelegateToolName, follow).Contains("已转告"), "address a live child by session");
        foreach (string key in new[] { "task_id", "session", "team_id" }) {
            Require(!true.Equals(tasks.Start("parent", "codex", Args("task", "继续", key, "missing"))["ok"]), "no implicit new work on unknown " + key);
        }
        Require(!true.Equals(tasks.Start("other", "codex", Args("task", "继续", "task_id", id))["ok"]) && stand.Opened.Count == 1, "another parent cannot resume or clone");
        var back = tasks.Send("parent", id, "用 REST");
        Require((string)back["how"] == "told" && stand.Said.Last()[0] == child && stand.Said.Last()[1].Contains("用 REST"), "at work, it hears it");
        tasks.Turned(child, "done", "写好了");
        back = tasks.Send("parent", id, "补测试");
        Require((string)back["how"] == "reopened" && stand.Last.Session == "session-" + child && stand.Last.Words.Contains("补测试") && !stand.Last.Words.Contains("【子任务】") && Delegations.Said(Peers.SendToolName, back).Contains("接着做"), "over, it goes on in the same conversation");
        string again = tasks.Given("parent")[0].Child; int said = stand.Said.Count;
        tasks.Turned(again, "done", "补好了");
        Require(stand.Said.Count == said + 1 && stand.Said.Last()[1].Contains("补好了"), "and reports again");
        Require(Id(tasks.Start("parent", "codex", Args("task", "继续", "task_id", id))) == id && stand.Last.Session == "session-" + again, "completed task id reused");
        string cancelled = tasks.Given("parent")[0].Child;
        tasks.Cancel("parent", id, "暂停");
        Require(Id(tasks.Send("parent", id, "接着做")) == id && stand.Last.Session == "session-" + cancelled && tasks.Given("parent").Length == 1, "cancel preserves the last session");
        Require(!true.Equals(tasks.Send("parent", id, " ")["ok"]) && !true.Equals(tasks.Send("other", id, "x")["ok"]), "empty words, and another's task");
        tasks.Swap("parent", id, "agy", "", "", "换个思路");
        Require(stand.Last.Tool == "agy" && stand.Last.Session == "" && stand.Last.Words.Contains("写接口") && stand.Last.Words.Contains("换个思路"), "another AI begins with the whole task");
        // the giver is replaced: its tasks go on and what they hand in is kept for the next
        tasks.Adopt("parent", Delegations.Absent + "1", "");
        stand.States["parent"] = ""; said = stand.Said.Count;
        tasks.Turned(tasks.Given(Delegations.Absent + "1")[0].Child, "done", "换了做法，完成");
        tasks.Sweep();
        Require(stand.Said.Count == said && tasks.Pending(Delegations.Absent + "1"), "kept while nobody is there");
        stand.States["next"] = "idle"; tasks.Adopt(Delegations.Absent + "1", "next", "claude");
        Require(stand.Said.Last()[0] == "next" && stand.Said.Last()[1].Contains("换了做法") && !tasks.Pending("next"), "told to the one that takes over");
    }

    static void Watchdog() {
        foreach (var parentState in new[] { "busy", "idle" }) {
            var stand = new Stand(); stand.States["parent"] = parentState;
            var tasks = new Delegations(stand.Hands());
            Require(tasks.StallAfterMs == 600000, "ten minutes by default");
            tasks.StallAfterMs = 60000;
            string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "修复")));
            var task = tasks.Given("parent").Single();
            Require(task.LastActivity > 0, "launch starts the silence timer");
            task.LastActivity = 0; tasks.Printed(task.Child); tasks.Sweep();
            Require(stand.Said.Count == 0 && task.LastActivity > 0, "output within a turn counts as activity");
            task.LastActivity = 0; tasks.Sweep(); tasks.Sweep();
            Require(task.StallNudges == 1 && task.Note == "长时间无进展，已自动跟进" && stand.Cards.Last()["note"].Equals(task.Note)
                && stand.Said.Single()[0] == task.Child && stand.Said[0][1].StartsWith("【自动跟进】"), "one gentle follow-up");
            task.LastActivity = 0; tasks.Sweep();
            Require(task.StallNudges == 2 && task.Note == "持续无进展，已通知领队介入" && !task.Delivered, "escalation is not a result");
            if (parentState == "busy") {
                Require(stand.Said.Count == 1, "wait for a busy leader");
                tasks.Turned("parent", "done", "已派出");
            }
            task.LastActivity = 0; tasks.Sweep();
            Require(stand.Said.Count == 2 && stand.Said.Last()[0] == "parent" && stand.Said.Last()[1].Contains(id)
                && stand.Said.Last()[1].Contains("纠偏、取消或换人"), "one alert, no repeated alerts");
            Id(tasks.Send("parent", id, "先查接口"));
            Require(task.StallNudges == 0 && task.LastActivity > 0 && task.Note == "", "new guidance resets watchdog");
            stand.States[task.Child] = "confirm";
            tasks.Asked(task.Child, "ask", "question", "方式", "", new[] { "甲", "乙" });
            task.LastActivity = 0; tasks.Sweep();
            Require(task.StallNudges == 0 && task.State == "waiting", "no nudging a question");
            Id(tasks.Answer("parent", id, "乙"));
            Require(task.LastActivity > 0, "answer restarts timer");
            tasks.Turned(task.Child, "done", "最终报告");
            if (parentState == "busy") tasks.Turned("parent", "done", "收到");
            Require(stand.Said.Last()[1].Contains("最终报告") && task.Delivered, "actual result still delivered");
        }
    }

    static void RetriedAlerts() {
        var stand = new Stand(); stand.States["parent"] = "idle";
        var hands = stand.Hands(); var send = hands.Say;
        bool refuse = true;
        hands.Say = (t, words) => { if (refuse) throw new InvalidOperationException("busy"); send(t, words); };
        var tasks = new Delegations(hands);
        Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "重试")));
        var task = tasks.Given("parent").Single();
        task.LastActivity = 0; tasks.Sweep();
        Require(task.StallNudges == 0 && task.Note.Contains("重试") && stand.Said.Count == 0, "failed child nudge is retryable");
        refuse = false; task.LastActivity = 0; tasks.Sweep();
        Require(task.StallNudges == 1 && stand.Said.Single()[0] == task.Child, "child nudge retried");
        refuse = true; task.LastActivity = 0; tasks.Sweep();
        Require(task.StallNudges == 1 && task.Note.Contains("重试") && stand.Said.Count == 1, "failed escalation is retryable");
        refuse = false; task.LastActivity = 0; tasks.Sweep();
        Require(task.StallNudges == 2 && stand.Said.Count == 2 && stand.Said.Last()[0] == "parent", "escalation retried");
    }

    /// Failed result/question delivery retries cleanly on idle Sweep: once-only success, backoff and cap, busy/confirm
    /// deferral, stopped/waiting-confirmation guard (`CanRetryDelivery` / `StopAll`), stale question pruning, in-flight
    /// `Pending` protection without blocking the next turn, and no lock inversion under concurrent Sweep.
    static void DeliveryRetry() {
        // 1. First failure -> backoff -> idle Sweep delivers once and only once
        {
            long now = 10000;
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            int attempts = 0;
            hands.Say = (t, words) => { attempts++; if (attempts == 1) throw new InvalidOperationException("folder busy"); send(t, words); };
            var tasks = new Delegations(hands) { Clock = () => now };
            string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "核查接口")));
            var task = tasks.Given("parent").Single();
            tasks.Turned(task.Child, "done", "接口核查完成");
            Require(attempts == 1 && stand.Said.Count == 0 && !task.Delivered && tasks.Pending("parent"), "first delivery failure keeps result queued and pending");
            tasks.Sweep();
            now += tasks.DeliveryRetryMs - 1;
            tasks.Sweep();
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Pending("parent"), "backoff prevents immediate retry spam");
            now += 1;
            tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1 && stand.Said[0][0] == "parent" && stand.Said[0][1].Contains("接口核查完成")
                && task.Delivered && !tasks.Pending("parent"), "idle Sweep retries and delivers once");
            now += 60000;
            tasks.Sweep(); tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1, "delivered result is never sent twice");
            Require((string)tasks.Status("parent", id)["state"] == "completed", "status still readable");
        }

        // 2. Busy and confirm parent defer retry without burning retry budget; idle recovers once
        {
            long now = 20000;
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            bool fail = true; int attempts = 0;
            hands.Say = (t, words) => { attempts++; if (fail) throw new InvalidOperationException("transient"); send(t, words); };
            var tasks = new Delegations(hands) { Clock = () => now };
            Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "修样式")));
            tasks.Turned(tasks.Given("parent").Single().Child, "done", "样式已修");
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Pending("parent"), "initial delivery failed");
            fail = false;
            stand.States["parent"] = "busy";
            for (int i = 0; i < tasks.MaxDeliveryRetries + 4; i++) { now += 60000; tasks.Sweep(); }
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Pending("parent"), "busy parent is not woken and does not burn retry budget");
            stand.States["parent"] = "confirm";
            for (int i = 0; i < tasks.MaxDeliveryRetries + 4; i++) { now += 60000; tasks.Sweep(); }
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Pending("parent"), "confirming parent is not woken and does not burn retry budget");
            stand.States["parent"] = "idle";
            tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1 && stand.Said[0][1].Contains("样式已修") && !tasks.Pending("parent"), "delivers once after parent becomes idle");
            now += 60000; tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1, "no duplicate delivery after recovery");
        }

        // 3. Stopped / waiting-confirmation guard (`CanRetryDelivery`, `Turned(stopped)`, `StopAll`) & stale cleanup
        {
            long now = 30000;
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            bool fail = true, canRetry = true; int attempts = 0;
            hands.CanRetryDelivery = p => canRetry;
            hands.Say = (t, words) => { attempts++; if (fail) throw new InvalidOperationException("transient"); send(t, words); };
            var tasks = new Delegations(hands) { Clock = () => now };
            Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "分析一")));
            tasks.Turned(tasks.Given("parent").Single().Child, "done", "分析一完成");
            Require(attempts == 1 && stand.Said.Count == 0, "first failure queued");
            fail = false; canRetry = false;
            // Waiting for user confirmation or stopped leader: Sweep and new completions must not wake it
            for (int i = 0; i < tasks.MaxDeliveryRetries + 3; i++) { now += 60000; tasks.Sweep(); }
            string secondId = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "分析二")));
            var second = tasks.Given("parent").Single(t => t.Id == secondId);
            tasks.Turned(second.Child, "done", "分析二完成");
            now += 60000; tasks.Sweep();
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Pending("parent"), "CanRetryDelivery=false keeps results without waking paused/stopped leader");
            canRetry = true;
            tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1 && stand.Said[0][1].Contains("分析一完成") && stand.Said[0][1].Contains("分析二完成") && !tasks.Pending("parent"), "resumed leader receives queued results together once");
            now += 60000; tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1, "no repeat after resume delivery");

            // Parent stopped via Turned("parent", "stopped", "") after failed delivery: never wakes on stop or Sweep
            fail = true;
            string stopId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "将被停止")));
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == stopId).Child, "done", "停前结果");
            Require(attempts == 3 && tasks.Pending("parent"), "queued before parent stop");
            fail = false;
            tasks.Turned("parent", "stopped", "");
            Require(attempts == 3 && stand.Said.Count == 1 && !tasks.Pending("parent"), "Turned(stopped) does not wake parent and clears pending");
            now += 60000; tasks.Sweep();
            Require(attempts == 3 && stand.Said.Count == 1, "Sweep never delivers after parent stopped");

            // StopAll clears failed queued results and cancels in-flight re-queue
            fail = true;
            string saId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "停协作")));
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == saId).Child, "done", "协作停前结果");
            Require(attempts == 4 && tasks.Pending("parent"), "queued before StopAll");
            fail = false;
            tasks.StopAll("parent", "协作任务被停止");
            Require(!tasks.Pending("parent"), "StopAll clears pending");
            now += 60000; tasks.Sweep();
            Require(attempts == 4 && stand.Said.Count == 1, "Sweep never delivers after StopAll");

            // Status read clears stale queued result
            fail = true;
            string stId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "状态已读")));
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == stId).Child, "done", "已读结果");
            Require(attempts == 5 && tasks.Pending("parent"), "queued before Status");
            fail = false;
            Require(((string)tasks.Status("parent", stId)["result"]).Contains("已读结果") && !tasks.Pending("parent"), "Status marks result delivered");
            now += 60000; tasks.Sweep();
            Require(attempts == 5 && stand.Said.Count == 1, "Sweep does not deliver result already read via Status");

            // Ended parent drops queued result without attempting delivery
            fail = true;
            string endId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "父结束")));
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == endId).Child, "done", "父结束前结果");
            Require(attempts == 6 && tasks.Pending("parent"), "queued before parent ended");
            fail = false;
            stand.States["parent"] = "";
            now += 60000; tasks.Sweep();
            Require(attempts == 6 && stand.Said.Count == 1 && tasks.Given("parent").Length == 0 && !tasks.Pending("parent"), "ended parent drops queued results");
        }

        // 4. Question (`asked`) retry recovery + stale answered / cancelled question suppression
        {
            long now = 40000;
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            bool fail = true, canRetry = true; int attempts = 0;
            hands.CanRetryDelivery = p => canRetry;
            hands.Say = (t, words) => { attempts++; if (fail) throw new InvalidOperationException("transient"); send(t, words); };
            var tasks = new Delegations(hands) { Clock = () => now };
            string qId = Id(tasks.Start("parent", "codex", Args("tool", "codex", "task", "提问恢复")));
            string qChild = tasks.Given("parent").Single(t => t.Id == qId).Child;
            stand.States[qChild] = "confirm";
            tasks.Asked(qChild, "ask-retry", "question", "选哪套方案？", "", new[] { "方案A", "方案B" });
            Require(attempts == 1 && stand.Said.Count == 0 && tasks.Given("parent").Single().State == "waiting", "failed question delivery stays queued");
            fail = false; stand.States["parent"] = "busy";
            now += tasks.DeliveryRetryMs; tasks.Sweep();
            Require(attempts == 1 && stand.Said.Count == 0, "question waits while parent is busy");
            stand.States["parent"] = "idle"; canRetry = false;
            tasks.Sweep();
            Require(attempts == 1 && stand.Said.Count == 0, "question waits while CanRetryDelivery is false");
            canRetry = true;
            tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1 && stand.Said[0][1].StartsWith("【子任务提问】")
                && stand.Said[0][1].Contains("1. 方案A；2. 方案B"), "question retried and delivered once");
            now += 60000; tasks.Sweep();
            Require(attempts == 2 && stand.Said.Count == 1, "question not re-delivered");
            Require(true.Equals(tasks.Answer("parent", qId, "1", "ask-retry")["ok"]), "retried question still answerable");

            // Question answered on phone before retry -> stale question never delivered
            fail = true;
            stand.States[qChild] = "confirm";
            tasks.Asked(qChild, "ask-stale", "question", "会过期的问题？", "", new[] { "甲", "乙" });
            Require(attempts == 3 && stand.Said.Count == 1, "second question failed initially");
            fail = false;
            stand.States[qChild] = "busy"; // answered on phone
            now += tasks.DeliveryRetryMs; tasks.Sweep();
            Require(attempts == 3 && stand.Said.Count == 1 && tasks.Given("parent").Single().State == "running", "answered question pruned before retry");

            // Question cancelled before retry -> never delivered
            fail = true;
            stand.States[qChild] = "confirm";
            tasks.Asked(qChild, "ask-cancel", "question", "将被取消的问题？", "", new[] { "是", "否" });
            Require(attempts == 4 && stand.Said.Count == 1, "third question failed initially");
            fail = false;
            tasks.Cancel("parent", qId, "不再需要");
            now += tasks.DeliveryRetryMs; tasks.Sweep();
            Require(attempts == 4 && stand.Said.Count == 1 && !tasks.Pending("parent"), "cancelled question never delivered");
        }

        // 5. Exponential backoff, retry cap (`DeliveryBlocked`, no livelock), and recovery on new turn
        {
            long now = 50000;
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            bool fail = true; int attempts = 0;
            bool blockedDuringSay = true;
            Delegations tasks = null;
            hands.Say = (t, words) => {
                attempts++;
                if (t == "parent") blockedDuringSay = tasks.DeliveryBlocked("parent");
                if (fail) throw new InvalidOperationException("down");
                send(t, words);
            };
            tasks = new Delegations(hands) { Clock = () => now };
            Require(!tasks.DeliveryBlocked("parent") && !tasks.DeliveryBlocked(""), "not blocked initially");
            Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "退避上限")));
            tasks.Turned(tasks.Given("parent").Single().Child, "done", "持久故障后恢复");
            Require(attempts == 1 && !tasks.DeliveryBlocked("parent"), "initial attempt below cap");
            long[] expected = { 2000, 4000, 8000, 16000, 30000 };
            for (int i = 0; i < expected.Length; i++) {
                now += expected[i] - 1;
                tasks.Sweep();
                Require(attempts == i + 1 && !tasks.DeliveryBlocked("parent"), "backoff step " + i + " waits full interval");
                now += 1;
                tasks.Sweep();
                Require(attempts == i + 2, "backoff step " + i + " retries when due");
            }
            Require(attempts == tasks.MaxDeliveryRetries && tasks.DeliveryBlocked("parent"), "reached MaxDeliveryRetries cap and reports DeliveryBlocked");
            for (int i = 0; i < 5; i++) { now += 120000; tasks.Sweep(); }
            Require(attempts == tasks.MaxDeliveryRetries && stand.Said.Count == 0 && tasks.DeliveryBlocked("parent"), "capped retries stop auto-sweep livelock");
            fail = false;
            tasks.Turned("parent", "done", "新回合结束");
            Require(!blockedDuringSay && attempts == tasks.MaxDeliveryRetries + 1 && stand.Said.Count == 1
                && stand.Said[0][1].Contains("持久故障后恢复") && !tasks.Pending("parent") && !tasks.DeliveryBlocked("parent"),
                "not blocked while in-flight, and recovers cleanly when parent finishes a turn");

            // Question hitting cap also reports DeliveryBlocked, and clears once delivered or cancelled
            fail = true; attempts = 0;
            string qId = Id(tasks.Start("parent", "codex", Args("tool", "codex", "task", "问题上限")));
            string qChild = tasks.Given("parent").Single(t => t.Id == qId).Child;
            stand.States[qChild] = "confirm";
            tasks.Asked(qChild, "ask-cap", "question", "选哪个？", "", new[] { "甲", "乙" });
            for (int i = 0; i < tasks.MaxDeliveryRetries; i++) { now += 60000; tasks.Sweep(); }
            Require(attempts == tasks.MaxDeliveryRetries && tasks.DeliveryBlocked("parent"), "capped question reports DeliveryBlocked");
            fail = false;
            tasks.Turned("parent", "done", "用户继续后回合结束");
            Require(!blockedDuringSay && !tasks.DeliveryBlocked("parent") && stand.Said.Last()[1].Contains("选哪个？"), "capped question recovers on parent turn end");
            tasks.Cancel("parent", qId, "结束");

            // Reading via Status clears DeliveryBlocked when nothing deliverable remains
            fail = true; attempts = 0;
            string sId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "状态清阻塞")));
            tasks.Turned(tasks.Given("parent").Single(t => t.Id == sId).Child, "done", "已读清阻塞");
            for (int i = 0; i < tasks.MaxDeliveryRetries; i++) { now += 60000; tasks.Sweep(); }
            Require(tasks.DeliveryBlocked("parent"), "blocked at cap before Status");
            tasks.Status("parent", sId);
            Require(!tasks.DeliveryBlocked("parent"), "Status clears DeliveryBlocked");

            // Hit cap -> parent continues but first delivery still fails -> fresh backoff restarts (not re-blocked) -> next Sweep succeeds with both result & question preserved
            fail = true; attempts = 0;
            int saidBefore = stand.Said.Count;
            string doneId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "继续后重退避结果")));
            string askId = Id(tasks.Start("parent", "codex", Args("tool", "codex", "task", "继续后重退避问题")));
            var doneTask = tasks.Given("parent").Single(t => t.Id == doneId);
            var askTask = tasks.Given("parent").Single(t => t.Id == askId);
            stand.States["parent"] = "busy";
            tasks.Turned(doneTask.Child, "done", "保底结果正文");
            stand.States[askTask.Child] = "confirm";
            tasks.Asked(askTask.Child, "ask-restart-backoff", "question", "继续后的问题？", "", new[] { "选项一", "选项二" });
            stand.States["parent"] = "idle";
            for (int i = 0; i < tasks.MaxDeliveryRetries; i++) { now += 60000; tasks.Sweep(); }
            Require(attempts == tasks.MaxDeliveryRetries && tasks.DeliveryBlocked("parent"), "hit cap with both result and question queued");
            for (int i = 0; i < 3; i++) { now += 60000; tasks.Sweep(); }
            Require(attempts == tasks.MaxDeliveryRetries && tasks.DeliveryBlocked("parent"), "ordinary Sweep does not reset retry cap");
            // User resumes leader; turn ends, but first delivery still throws transiently
            tasks.Turned("parent", "done", "用户继续第一轮");
            Require(attempts == tasks.MaxDeliveryRetries + 1 && stand.Said.Count == saidBefore
                && !tasks.DeliveryBlocked("parent") && tasks.Pending("parent") && !doneTask.Delivered && askTask.State == "waiting",
                "parent turn end restarts backoff instead of immediately re-blocking");
            // Fresh base backoff interval (DeliveryRetryMs), not max backoff
            fail = false;
            now += tasks.DeliveryRetryMs - 1;
            tasks.Sweep();
            Require(attempts == tasks.MaxDeliveryRetries + 1 && stand.Said.Count == saidBefore, "fresh backoff waits DeliveryRetryMs before retrying");
            now += 1;
            tasks.Sweep();
            string recovered = stand.Said.Last()[1];
            Require(attempts == tasks.MaxDeliveryRetries + 2 && stand.Said.Count == saidBefore + 1
                && recovered.Contains("保底结果正文") && recovered.Contains("继续后的问题？") && recovered.Contains("1. 选项一；2. 选项二")
                && doneTask.Delivered && !tasks.DeliveryBlocked("parent"),
                "next Sweep delivers both preserved result and question once");
            now += 60000; tasks.Sweep();
            Require(attempts == tasks.MaxDeliveryRetries + 2 && stand.Said.Count == saidBefore + 1, "no duplicate delivery after fresh-backoff recovery");
            Require(true.Equals(tasks.Answer("parent", askId, "2", "ask-restart-backoff")["ok"]), "preserved question remains answerable");
            tasks.Cancel("parent", askId, "清理");
        }

        // 6. Pending protected while Deliver is in-flight, concurrent dedup, no lock inversion, next turn unblocked, reopen & StopAll safe
        {
            long now = 60000;
            var work = new object();
            var stand = new Stand(); stand.States["parent"] = "idle";
            var hands = stand.Hands(); var send = hands.Say;
            hands.SessionOf = t => "session-" + t;
            hands.StateOf = t => { lock (work) return stand.States.ContainsKey(t) ? stand.States[t] : ""; };
            hands.CanRetryDelivery = p => { lock (work) return true; };
            var entered = new ManualResetEventSlim(false);
            var release = new ManualResetEventSlim(false);
            int inSay = 0, maxConcurrent = 0, sayCount = 0;
            bool pendingDuringSay = false, blockOnce = true;
            Delegations tasks = null;
            hands.Say = (t, words) => {
                if (t == "parent") {
                    int nowIn = Interlocked.Increment(ref inSay);
                    if (nowIn > maxConcurrent) maxConcurrent = nowIn;
                    Interlocked.Increment(ref sayCount);
                    try {
                        if (blockOnce) {
                            blockOnce = false;
                            pendingDuringSay = tasks.Pending("parent");
                            entered.Set();
                            Require(release.Wait(5000), "release in-flight delivery");
                        }
                        lock (work) send(t, words);
                    } finally { Interlocked.Decrement(ref inSay); }
                } else {
                    lock (work) send(t, words);
                }
            };
            tasks = new Delegations(hands) { Clock = () => now };
            string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "并发保护")));
            string child = tasks.Given("parent").Single().Child;
            Exception workerError = null;
            var worker = new Thread(() => { try { tasks.Turned(child, "done", "第一轮结果"); } catch (Exception ex) { workerError = ex; } });
            worker.Start();
            Require(entered.Wait(5000), "entered hands.Say");
            Require(pendingDuringSay && tasks.Pending("parent"), "Pending stays true while delivery is in-flight");
            // Concurrent Sweep under agent work lock must neither deadlock (no lock inversion) nor duplicate Say
            var sweeper = new Thread(() => {
                lock (work) {
                    tasks.Sweep();
                    Require(tasks.Pending("parent"), "Pending stays true under work lock while in-flight");
                }
            });
            sweeper.Start();
            Require(sweeper.Join(5000), "Sweep under work lock completed without deadlock");
            Require(sayCount == 1 && maxConcurrent == 1, "no concurrent duplicate delivery");
            release.Set();
            Require(worker.Join(5000) && workerError == null, "in-flight delivery completed cleanly");
            Require(!tasks.Pending("parent") && tasks.Given("parent").Single().Delivered && stand.Said.Count == 1, "Pending clears immediately after delivery so next turn is never blocked");

            // Reopening a task via Send while its previous delivery is in-flight must not mark the reopened turn delivered
            entered.Reset(); release.Reset(); blockOnce = true;
            string reopenId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "续派竞态")));
            string firstChild = tasks.Given("parent").Single(t => t.Id == reopenId).Child;
            worker = new Thread(() => { try { tasks.Turned(firstChild, "done", "旧轮结果"); } catch (Exception ex) { workerError = ex; } });
            worker.Start();
            Require(entered.Wait(5000), "entered hands.Say for reopen test");
            var reopened = tasks.Send("parent", reopenId, "补充修改");
            Require(true.Equals(reopened["ok"]) && tasks.Pending("parent"), "reopened task during in-flight delivery");
            release.Set();
            Require(worker.Join(5000) && workerError == null, "first delivery finished after reopen");
            var reopenedTask = tasks.Given("parent").Single(t => t.Id == reopenId);
            Require(!reopenedTask.Delivered && reopenedTask.State == "running" && tasks.Pending("parent"), "finished old delivery does not mark reopened turn delivered");
            tasks.Turned(reopenedTask.Child, "done", "新轮结果");
            Require(stand.Said.Last()[1].Contains("新轮结果") && reopenedTask.Delivered && !tasks.Pending("parent"), "reopened turn delivers normally");

            // StopAll while delivery is in-flight and Say fails must clear Pending and never re-enqueue
            entered.Reset(); release.Reset();
            int beforeStopAttempts = sayCount;
            bool failThis = true;
            hands.Say = (t, words) => {
                if (t == "parent") {
                    Interlocked.Increment(ref sayCount);
                    if (failThis) {
                        failThis = false;
                        entered.Set();
                        Require(release.Wait(5000), "release failing in-flight delivery");
                        throw new InvalidOperationException("stopped mid-flight");
                    }
                }
                lock (work) send(t, words);
            };
            string flightStopId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "中途停止")));
            string flightStopChild = tasks.Given("parent").Single(t => t.Id == flightStopId).Child;
            worker = new Thread(() => { try { tasks.Turned(flightStopChild, "done", "中途停前结果"); } catch (Exception ex) { workerError = ex; } });
            worker.Start();
            Require(entered.Wait(5000), "entered failing hands.Say");
            tasks.StopAll("parent", "协作任务被停止");
            Require(!tasks.Pending("parent"), "StopAll clears Pending even while delivery is in-flight");
            release.Set();
            Require(worker.Join(5000) && workerError == null, "failing in-flight delivery unwound cleanly");
            now += 60000; tasks.Sweep();
            Require(sayCount == beforeStopAttempts + 1 && !tasks.Pending("parent"), "failed in-flight delivery after StopAll is not re-queued or retried");

            // Child 2 arriving during a failing in-flight delivery for Child 1: no concurrent Say, then both delivered in order once
            entered.Reset(); release.Reset();
            int beforeOrderAttempts = sayCount;
            bool failFirst = true;
            hands.Say = (t, words) => {
                if (t == "parent") {
                    Interlocked.Increment(ref sayCount);
                    if (failFirst) {
                        failFirst = false;
                        entered.Set();
                        Require(release.Wait(5000), "release failing first delivery");
                        throw new InvalidOperationException("transient mid-flight");
                    }
                }
                lock (work) send(t, words);
            };
            string firstId = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "先后一")));
            string secondId = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "先后二")));
            string c1 = tasks.Given("parent").Single(t => t.Id == firstId).Child;
            string c2 = tasks.Given("parent").Single(t => t.Id == secondId).Child;
            worker = new Thread(() => { try { tasks.Turned(c1, "done", "结果一"); } catch (Exception ex) { workerError = ex; } });
            worker.Start();
            Require(entered.Wait(5000), "entered failing delivery for child 1");
            tasks.Turned(c2, "done", "结果二");
            Require(sayCount == beforeOrderAttempts + 1, "child 2 did not concurrently invoke Say while child 1 is in-flight");
            release.Set();
            Require(worker.Join(5000) && workerError == null, "failing child 1 delivery unwound");
            Require(tasks.Pending("parent"), "both results remain pending after failure");
            now += tasks.DeliveryRetryMs; tasks.Sweep();
            string merged = stand.Said.Last()[1];
            Require(sayCount == beforeOrderAttempts + 2 && merged.Contains("结果一") && merged.Contains("结果二")
                && merged.IndexOf("结果一", StringComparison.Ordinal) < merged.IndexOf("结果二", StringComparison.Ordinal)
                && !tasks.Pending("parent"), "retry delivers failed first item ahead of newly arrived item once");
        }
    }

    static void ParentExcerpt() {
        Func<string, string, Dictionary<string, object>> line = (role, text) =>
            new Dictionary<string, object> { { "role", role }, { "text", text } };
        var history = new[] {
            line("user", "# AGENTS.md instructions\n<INSTRUCTIONS>header</INSTRUCTIONS>\n<environment_context>setup</environment_context>\n查 App.cs"),
            line("tool", "tool-output"), line("thought", "noise"), line("assistant", "找到了"),
            line("user", "<system-reminder>header</system-reminder>\n继续"), line("assistant", "已改好")
        };
        var json = new System.Web.Script.Serialization.JavaScriptSerializer();
        var recent = Transcripts.Excerpt(new Dictionary<string, object>(), history, 1, "", false);
        Require(recent["total_messages"].Equals(4) && recent["returned"].Equals(2) && recent["truncated"].Equals(true)
            && json.Serialize(recent).Contains("已改好") && !json.Serialize(recent).Contains("App.cs"), "last turn excludes previous requests");
        var match = Transcripts.Excerpt(new Dictionary<string, object>(), history, 6, "APP.CS", false);
        var found = ((IEnumerable<Dictionary<string, object>>)match["messages"]).ToArray();
        Require(found.Length == 2 && found[0]["text"].Equals("查 App.cs") && found[1]["text"].Equals("找到了")
            && found[1]["index"].Equals(2), "system headers, tool output and thoughts excluded, turn retained");
        var huge = new[] { line("user", new string('甲', 9000) + "Needle"), line("assistant", new string('"', 10000)) };
        var clipped = Transcripts.Excerpt(new Dictionary<string, object>(), huge, 20, "needle", false);
        Require(clipped["truncated"].Equals(true) && json.Serialize(clipped).Length <= 8000 && json.Serialize(clipped).Contains("Needle"),
            "long reply cannot crowd out the hit or exceed the serialized budget");
        Require(Transcripts.Excerpt(new Dictionary<string, object>(), history, 6, "noise", false)["returned"].Equals(0), "no thought matches");
    }

    static void References() {
        var stand = new Stand();
        var tasks = new Delegations(stand.Hands());
        var args = Args("tool", "claude", "task", "比对首页", "kind", "review");
        foreach (var bad in new[] { "../outside.png", @"C:\outside.png", "/outside.png", "refs/a\nb.html", "https://example.org/a.png", "auth.json" }) {
            args["references"] = new[] { bad };
            var refused = tasks.Start("parent", "codex", args);
            Require(false.Equals(refused["ok"]) && !refused["error"].ToString().Contains(bad) && stand.Opened.Count == 0, "reject unsafe references without echo");
        }
        args["references"] = new[] { @".\refs\首页.png", "refs/page.html", "refs/首页.png" };
        var started = tasks.Start("parent", "codex", args);
        var status = tasks.Status("parent", Id(started));
        Require(TaskLinks.Assignment(stand.Last.Words) == "比对首页", "references do not change assignment matching");
        Require(true.Equals(status["read"]) && !status.ContainsKey("files") && stand.Last.Words.Contains("只读参考文件")
            && stand.Last.Words.Contains("- refs/首页.png\n- refs/page.html"), "reviewer receives normalized references in first prompt");
        Require(((string[])stand.Cards.Last()["references"]).Length == 2 && Delegations.Said(Peers.StatusToolName, status).Contains("refs/page.html"), "references visible in card and status");
        args.Remove("kind");
        foreach (var file in new[] { "a.css", "b.css" }) {
            args["files"] = new[] { file };
            Require(tasks.Start("parent", "codex", args)["state"].Equals("running"), "shared references do not block separate edits");
        }
    }

    /// When a task's conversation is closed, and when it stays.
    static void Closing() {
        foreach (string said in new[] { "结果如下。\n\n需要用户决定：导出用 CSV 还是 Excel", "TEAM: WAIT\n请确认方案", "阻塞：缺少登录凭据", "改好了。要不要也改手机页？", "已改完，待用户确认后再删除旧文件。" })
            Require(Delegations.Undecided(said), "left to somebody: " + said);
        foreach (string said in new[] { "全部通过。\n改动文件：a.cs", "已完成，无需用户确认。", "没有需要用户决定的事。", "需要用户决定的事：无。", "## 需要用户决定\n无", "阻塞：无。已完成", "未验证：真实手机" })
            Require(!Delegations.Undecided(said), "nothing left: " + said);

        var stand = new Stand(); var tasks = new Delegations(stand.Hands()); tasks.Closer.RetryMs = 0; stand.States["parent"] = "idle";
        Func<string, Delegations.Task> of = one => tasks.Given("parent").Single(t => t.Id == one);
        Func<string, string> give = words => Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", words)));
        Action<string, string, string> end = (one, how, said) => { string t = of(one).Child; stand.States[t] = "idle"; tasks.Turned(t, how, said); tasks.Sweep(); stand.States["parent"] = "idle"; };

        // completed and told: closed once, and gone on with in the same conversation of the tool
        string a = give("甲"), first = of(a).Child; end(a, "done", "做好了");
        Require(stand.Closed.SequenceEqual(new[] { first }) && of(a).Closed && of(a).Session == "session-" + first, "closed, and known by its number");
        tasks.Status("parent", a); tasks.Sweep(); tasks.Turned(first, "done", "又说一遍");
        Require(stand.Closed.Count == 1 && stand.Said.Count == 1, "asked about or heard again: nothing is closed or told twice");
        Require(true.Equals(tasks.Send("parent", a, "再补一处")["ok"]) && stand.Last.Session == "session-" + first && of(a).State == "running" && !of(a).Closed, "gone on with");
        tasks.Sweep(); Require(stand.Closed.Count == 1 && stand.States[of(a).Child] == "busy", "a task at work again is not closed");
        end(a, "done", "补好了"); Require(stand.Closed.Count == 2 && of(a).Closed, "and closed when that is told");

        // what failed, was stopped on the phone, or leaves a decision stays; so does one its owner wrote into
        string b = give("乙"), c = give("丙"), d = give("丁"), e = give("戊");
        stand.States["parent"] = "busy"; string mine = of(e).Child; stand.States[mine] = "idle"; tasks.Turned(mine, "done", "好了");
        tasks.OwnerSpoke(mine);
        stand.States["parent"] = "idle"; tasks.Sweep(); stand.States["parent"] = "idle";
        end(b, "failed", "构建失败"); end(c, "stopped", ""); end(d, "done", "需要用户决定：保留哪一版");
        for (int i = 0; i < 4; i++) tasks.Sweep();
        Require(stand.Closed.Count == 2 && new[] { b, c, d, e }.All(one => stand.States[of(one).Child] == "idle" && of(one).CloseError == ""), "failed, stopped, undecided and the owner's stay open");
        // a question or an approval under way is no end at all
        string q = give("己"); stand.States[of(q).Child] = "confirm"; tasks.Asked(of(q).Child, "ask", "question", "", "用哪个", new[] { "甲", "乙" }); tasks.Sweep();
        Require(of(q).State == "waiting" && !stand.Closed.Contains(of(q).Child), "waiting for an answer"); tasks.Cancel("parent", q, "");

        // one that is still open is closed before its conversation goes on elsewhere; in use it is left alone
        string open = of(b).Child; stand.States[open] = "busy";
        Require(((string)tasks.Send("parent", b, "再试")["error"]).Contains("正在使用") && of(b).State == "failed" && !stand.Closed.Contains(open), "in use: nothing changes");
        stand.States[open] = "idle";
        Require(true.Equals(tasks.Send("parent", b, "再试")["ok"]) && stand.Closed.Last() == open && stand.Last.Session == "session-" + open && of(b).Child != open, "one program for one conversation");
        tasks.Cancel("parent", b, "不做了"); Require(of(b).Closed && of(b).Session.Length > 0 && true.Equals(tasks.Send("parent", b, "还是做")["ok"]), "cancelled: closed, and can be gone on with");
        tasks.Cancel("parent", b, "");

        // it does not close: tried again, then told, never called closed; ended by hand it is
        string f = give("庚"), stuck = of(f).Child; stand.Jammed.Add(stuck); int before = stand.Closed.Count; end(f, "done", "好了");
        for (int i = 0; i < 6; i++) tasks.Sweep();
        Require(stand.Closed.Count == before + Closer.MostTries && !of(f).Closed && of(f).CloseError.Contains("未能关闭：拒绝访问")
            && stand.Cards.Last()["close_error"].Equals(of(f).CloseError) && !stand.Cards.Last().ContainsKey("closed") && stand.Cards.Last()["state"].Equals("completed"), "why it is open is kept and shown");
        Require(Delegations.Said(Peers.StatusToolName, tasks.Status("parent", f)).Contains("未能关闭"), "and said");
        tasks.CloseWaitMs = 0; int opened = stand.Opened.Count;
        Require(((string)tasks.Send("parent", f, "再来")["error"]).Contains("没有关闭") && stand.Opened.Count == opened, "nor is it opened a second time");
        stand.States[stuck] = ""; tasks.Sweep(); Require(of(f).Closed && of(f).CloseError == "" && stand.Cards.Last()["closed"].Equals(true), "ended by hand");
        string g = give("辛"), quiet = of(g).Child; stand.Stuck.Add(quiet); end(g, "done", "好了"); for (int i = 0; i < 6; i++) tasks.Sweep();
        Require(of(g).CloseError.Contains("程序没有退出"), "one that stays without a word");

        // without a number it could not be opened again: it stays until that is known; an untold result keeps it too
        stand = new Stand(); var hands = stand.Hands(); string number = ""; hands.SessionOf = t => number; bool deaf = true; var say = hands.Say;
        hands.Say = (t, words) => { if (deaf && t == "parent") throw new InvalidOperationException("busy"); say(t, words); };
        tasks = new Delegations(hands); tasks.DeliveryRetryMs = 0; stand.States["parent"] = "idle";
        string h = give("壬"); end(h, "done", "好了"); Require(stand.Closed.Count == 0 && !of(h).Delivered && of(h).CloseError == "", "not told yet");
        deaf = false; tasks.Sweep(); stand.States["parent"] = "idle"; tasks.Sweep();
        Require(of(h).Delivered && stand.Closed.Count == 0 && of(h).CloseError.Contains("会话编号") && stand.Cards.Last()["close_error"] != null, "told, but it could not be opened again");
        number = "known"; tasks.Sweep(); Require(stand.Closed.Count == 1 && of(h).Closed && of(h).Session == "known" && of(h).CloseError == "", "its number is known");
        // the giver was stopped before it was told: the result is only there
        string j = give("癸"); stand.States["parent"] = "busy"; stand.States[of(j).Child] = "idle"; tasks.Turned(of(j).Child, "done", "好了"); tasks.Turned("parent", "stopped", "");
        tasks.Sweep(); Require(stand.Closed.Count == 1 && stand.States[of(j).Child] == "idle", "a result nobody was told stays to be read");
    }
    /// The giver is told, and the conversation closed, on another thread while the card of its end is still on its way:
    /// the card that says it is closed is the last one all the same.
    static void CardsInOrder() {
        var stand = new Stand(); var hands = stand.Hands(); var card = hands.Card; Delegations tasks = null; bool raced = false;
        hands.Card = (t, shown) => {
            if (!raced && shown["state"].Equals("completed")) {
                raced = true;
                var other = new System.Threading.Thread(() => tasks.Turned("parent", "done", "")); other.Start();
                Require(other.Join(10000), "the other thread is not held up");
            }
            card(t, shown);
        };
        tasks = new Delegations(hands); stand.States["parent"] = "idle";
        string id = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "做"))), child = tasks.Given("parent").Single().Child;
        stand.States[child] = "idle"; tasks.Turned(child, "done", "好了");
        Require(raced && stand.Closed.SequenceEqual(new[] { child }) && tasks.Given("parent").Single(t => t.Id == id).Closed, "told and closed meanwhile");
        Require(stand.Cards.Count(c => c["state"].Equals("completed")) == 2 && stand.Cards.Last().ContainsKey("closed"), "an older card does not come after a newer one");
    }

    static void TerminalCapacity() {
        var stand = new Stand(); stand.NoTerminalSlot = true;
        var tasks = With(stand, Catalogue(One("opus", "Opus", true)));
        var back = tasks.Start("parent", "codex", Args("tool", "claude", "task", "绛夌粓绔┖闂?"));
        string id = Id(back);
        var queued = tasks.Given("parent").Single(t => t.Id == id);
        Require(queued.State == "queued" && queued.Note == "等空闲终端" && stand.Opened.Count == 0, "terminal capacity keeps a new task queued");
        stand.NoTerminalSlot = false; tasks.Sweep();
        Require(tasks.Given("parent").Single(t => t.Id == id).State == "running" && stand.Opened.Count == 1, "queued task starts after a terminal is free");
    }

    static void ManagedChild() {
        var stand = new Stand(); var h = stand.Hands(); Teams teams = null;
        var tasks = new Delegations(h);
        h.Workspaces = () => new[] { "home", "project" };
        h.AutoDirOf = t => teams.AutoDirOf(t);
        h.Card = (t, card) => teams.Board(t, card);
        var begin = h.Begin;
        h.Begin = one => {
            var opened = begin(one);
            opened.Project = one.Dir.Length > 0 ? one.Dir : "home";
            opened.Root = opened.Folder = "root-" + opened.Project;
            opened.Mode = "full";
            return opened;
        };
        string folder = System.IO.Path.Combine(System.AppDomain.CurrentDomain.BaseDirectory, "archive-check");
        System.IO.Directory.CreateDirectory(folder);
        var archive = new AutoArchive(folder);
        teams = new Teams(null, new Teams.Hands(h.Policy) {
            AutoArchiveDays = () => archive.Days,
            Begin = one => { stand.States[one.Terminal] = "busy"; return one.Terminal; },
            Available = () => new[] { "codex", "claude" }, Tasks = tasks, Workspaces = h.Workspaces,
            StateOf = h.StateOf, Say = h.Say, Close = h.Close, Stop = h.Stop, Changes = name => "" });
        string id = "abc0123456789012";
        var request = Args("id", id, "goal", "新建一个记账项目", "mode", "lead");
        request["tools"] = new[] { "codex", "claude" }; request["auto_dir"] = true;
        string leader = teams.Start(request).Members["leader"];
        bool refused = false;
        try { teams.Say(id, "  \t"); } catch (ArgumentException) { refused = true; }
        Require(refused && stand.Said.Count == 0 && stand.Opened.Count == 0, "blank member speech rejected");
        stand.NoTerminalSlot = true;
        string key = Id(tasks.Start(leader, "codex", Args("tool", "claude", "task", "核对接口", "dir", "project")));
        Require(teams.Of(id).Dirs.Length == 0, "a queued assignment is not a project yet");
        stand.NoTerminalSlot = false; tasks.Sweep();
        Require(teams.Of(id).Dirs.SequenceEqual(new[] { "project" }), "actual project excludes starting folder");
        h.SessionOf = t => "";
        stand.States["child-1"] = "idle";
        tasks.Turned("child-1", "failed", "构建失败");
        refused = false;
        try { teams.Say(id, "再试", key); } catch (InvalidOperationException) { refused = true; }
        Require(refused, "team_say needs a verified session");
        teams.Swap(id, key, "claude");
        Require(stand.Opened.Count == 2 && stand.Last.Words.Contains("核对接口") && stand.Last.Session == "", "team_swap restarts the same tool");
        h.SessionOf = t => "session-" + t;
        stand.States["child-2"] = "idle";
        tasks.Turned("child-2", "failed", "构建失败");
        teams.Say(id, "补测试", key);
        Require(stand.Last.Session == "session-child-2" && stand.Last.Words.Contains("补测试"), "team_say reuses failed session");
        Id(tasks.Start(leader, "codex", Args("tool", "claude", "task", "检查起步目录")));
        Require(((string[])teams.Cards(null).Single()["dirs"]).SequenceEqual(new[] { "project", "home" }), "deduplicated actual projects include home only after launch");
        tasks.Turned(leader, "stopped", "");
        teams.Say(id, "继续");
        Require(stand.Said.Last()[1].Contains("task_id=" + key), "leader hears interrupted tasks");
        teams.Say(id, "下一条");
        Require(!stand.Said.Last()[1].Contains(key), "leader hears the list only once");
        teams.Stop(id);
        long finished = teams.Seconds(); teams.Seconds = () => finished + 4 * 86400;
        Require(archive.Days == 1, "default archive policy");
        foreach (string value in new[] { "0", "7", "3", "1" }) {
            archive.Set(value); teams.ApplyArchivePolicy();
            Require(teams.Of(id).Archived == (value == "3" || value == "1"), "immediate archive policy " + value);
            Require(new AutoArchive(folder).Days == Int32.Parse(value), "archive policy survives a restart");
        }
    }

    static void InterruptedTurns() {
        foreach (string action in new[] { "sweep", "closed", "stop" }) {
            var pc = new Stand(); pc.States["parent"] = "idle";
            var hands = pc.Hands(); var tasks = new Delegations(hands);
            Require(!true.Equals(tasks.Start("parent", "codex", Args("task", " \t\n ", "tool", "claude"))["ok"]) && pc.Opened.Count == 0, "empty dispatch");
            string id = Id(tasks.Start("parent", "codex", Args("task", "写接口", "tool", "claude")));
            tasks.Turned("child-1", "failed", "构建失败");
            Require(!true.Equals(tasks.Send("parent", id, "  \t")["ok"]) && pc.Opened.Count == 1, "empty follow-up");
            var close = hands.Close;
            hands.Close = child => {
                close(child);
                if (action == "stop") tasks.Cancel("parent", id, "停止");
                else tasks.Sweep();
            };
            if (action == "closed") {
                pc.States["child-1"] = "";
                hands.HasTerminalSlot = () => { tasks.Sweep(); return true; };
            }
            var sent = tasks.Send("parent", id, "补个测试");
            var task = tasks.Given("parent").Single();
            if (action == "stop") Require(task.State == "cancelled" && pc.Opened.Count == 1 && false.Equals(sent["ok"]), "cancel during launch");
            else Require(task.State == "running" && pc.Opened.Count == 2 && pc.Last.Words.Contains("补个测试") && pc.Last.Session == "session-child-1", "sweep during " + action);
        }
        var stand = new Stand(); stand.States["parent"] = "idle";
        var h = stand.Hands(); h.SessionOf = t => "";
        var work = new Delegations(h);
        string original = Id(work.Start("parent", "codex", Args("task", "保留原要求", "tool", "claude")));
        string model = stand.Last.Model;
        stand.States["child-1"] = "idle";
        work.Turned("child-1", "failed", "Empty prompt");
        Require(stand.Opened.Count == 2 && stand.Last.Session == "" && stand.Last.Words.Contains("保留原要求") && stand.Last.Words.Contains("先看已有改动"), "new conversation on empty prompt");
        work.Turned("child-2", "failed", "permission denied");
        Require(stand.Opened.Count == 2 && !true.Equals(work.Send("parent", original, "再试")["ok"]), "no permission retry or unverified continuation");
        Require(true.Equals(work.Swap("parent", original, "claude", null, null, "")["ok"]) && stand.Opened.Count == 3 && stand.Last.Model == model && stand.Last.Words.Contains("保留原要求"), "same tool can restart without session");
        work.RememberSession("child-3", "last-session");
        stand.States["child-3"] = ""; work.Sweep();
        Require(stand.Last.Session == "last-session" && stand.Last.Words.Contains("保留原要求"), "session retained after terminal removal");
        var chat = new ClaudeChat(Environment.GetEnvironmentVariable("REMOTECLI_DATA"), line => {});
        bool refused = false;
        try { chat.Say(" \n\t", "test"); } catch (ArgumentException ex) { refused = ex.Message.Contains("空"); }
        Require(refused && chat.RequestNumber == 0, "blank chat submission makes no turn");
        foreach (string raw in new[] { "Empty prompt", "connection lost", "process exited", "timeout", "temporarily unavailable" })
            Require(TurnFailures.Interrupted(raw) && !TurnFailures.FormatTurnError(raw).Contains(raw), "localized transient error: " + raw);
        foreach (string raw in new[] { "permission denied", "unauthorized", "model not found", "quota exceeded", "session not found", "unknown failure" })
            Require(!TurnFailures.Interrupted(raw), "permanent failure: " + raw);
        Require(TurnFailures.FormatTurnError("unknown failure") == "工具出错，没有完成这一轮", "localized fallback");
    }

    public static int Main() {
        try {
            ManagedChild(); InterruptedTurns(); References(); TerminalCapacity();
            ModelSelection(); DefaultModels(); DefaultModelRefused(); Progress(); Picking(); Projects(); AutoProjects(); Ordering(); ReferencePaths(); Continuing(); Watchdog(); RetriedAlerts(); DeliveryRetry(); ParentExcerpt(); Closing(); CardsInOrder();
            var stand = new Stand();
            var tasks = new Delegations(stand.Hands());
            stand.States["parent"] = "busy";

            // refused: no task, bad isolation, a tool not there; nothing begun
            Require(!true.Equals(tasks.Start("parent", "codex", Args("tool", "claude"))["ok"]), "a task without words is refused");
            Require(((string)tasks.Start("parent", "codex", Args("tool", "claude", "task", "x", "isolation", "copy"))["error"]).Contains("isolation"), "isolation checked");
            Require(((string)tasks.Start("parent", "codex", Args("tool", "nope", "task", "x"))["error"]).Contains("未安装"), "unknown tool refused before launch");
            Require(stand.Opened.Count == 0, "nothing begun for refused tasks");

            // a task: its first words say whose it is and how to report; the answer tells not to wait
            var started = tasks.Start("parent", "codex", Args("tool", "claude", "task", "核对 docs/a.md 的条文\n第二行", "title", "核证公开法条"));
            string a = Id(started);
            Require(stand.Last.Words.StartsWith("【子任务】Codex") && stand.Last.Words.Contains("核对 docs/a.md") && stand.Last.Words.Contains("不要再派出子任务"), "first words: " + stand.Last.Words);
            Require(stand.Last.Words.Contains("read_parent_context") && !stand.Last.Words.Contains("你看不到那段对话"), "on-demand parent context in child prompt");
            Require(Delegations.Said(Peers.DelegateToolName, started).Contains("已派出子任务 " + a) && Delegations.Said(Peers.DelegateToolName, started).Contains("不要查询或等待"), "start said");
            Require(stand.Cards.Last()["state"].Equals("running") && stand.Cards.Last()["id"].Equals("task-" + a) && stand.Cards.Last()["title"].Equals("核证公开法条 · opus"), "running card");
            string b = Id(tasks.Start("parent", "codex", Args("tool", "agy", "task", "复核界面文字", "isolation", "worktree")));
            Require(stand.Last.Worktree && tasks.Of("child-2").Id == b && tasks.Of("parent") == null, "worktree asked; task found by its conversation");

            // results while the giver is busy wait for its turn to end, and go together in one message
            tasks.Turned("child-1", "done", "结论：条文一致。\n改动文件：无");
            Require(stand.Said.Count == 0 && !stand.Closed.Contains("child-1"), "busy giver not told yet: the conversation stays until it is");
            Require(stand.Cards.Last()["state"].Equals("completed") && ((string)stand.Cards.Last()["said"]).StartsWith("结论"), "completed card");
            tasks.Turned("child-2", "failed", "构建失败：缺少依赖");
            stand.States["parent"] = "idle";
            tasks.Turned("parent", "done", "我先等结果");
            Require(stand.Said.Count == 1 && stand.Said[0][0] == "parent", "told once after the giver's turn");
            string told = stand.Said[0][1];
            Require(told.StartsWith("【子任务结果】") && told.Contains("不是用户的新要求") && told.Contains("## 子任务 " + a + "（Claude Code · 核证公开法条 · opus）已完成") && told.Contains("结论：条文一致")
                && told.Contains("## 子任务 " + b) && told.Contains("失败：构建失败") && told.Contains("独立工作树 C:/wt/child-2") && !told.Contains("还有"), "results told: " + told);
            Require(stand.Closed.SequenceEqual(new[] { "child-1" }) && stand.Cards.Last()["id"].Equals("task-" + a) && stand.Cards.Last()["closed"].Equals(true), "told: the one that completed is closed, the one that failed stays open");
            Require(((string)tasks.Status("parent", a)["state"]) == "completed" && ((string)tasks.Status("parent", a)["result"]).Contains("条文一致"), "status gives the result");
            Require(!true.Equals(tasks.Status("other", a)["ok"]), "another conversation cannot read it");

            // a long result is folded where it is alone, and pointed to where another came first
            string c = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "短")));
            string d = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "长")));
            string e = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "还在做")));
            stand.States["parent"] = "busy";
            tasks.Turned(tasks.Given("parent").First(t => t.Id == c).Child, "done", "短结果");
            tasks.Turned(tasks.Given("parent").First(t => t.Id == d).Child, "done", new string('长', Delegations.ResultChars));
            stand.States["parent"] = "idle";
            tasks.Turned("parent", "done", "");
            told = stand.Said.Last()[1];
            Require(told.Contains("短结果") && told.Contains("用 task_status 读取（task_id: " + d + "）") && told.Contains("还有 1 个子任务没有结束"), "long result pointed to: " + told.Substring(0, Math.Min(told.Length, 600)));

            // a result while the giver waits is told at once
            int before = stand.Said.Count;
            tasks.Turned(tasks.Given("parent").First(t => t.Id == e).Child, "done", "做完了");
            Require(stand.Said.Count == before + 1 && stand.Said.Last()[1].Contains("做完了"), "idle giver told at once");

            // a question with choices is told and answered by number or words; a decision is not told
            string q = Id(tasks.Start("parent", "codex", Args("tool", "codex", "task", "选方案")));
            string qChild = tasks.Given("parent").First(t => t.Id == q).Child;
            stand.States[qChild] = "confirm";
            before = stand.Said.Count;
            tasks.Asked(qChild, "ask-1", "tool", "运行命令", "rm x", new string[0]);
            Require(stand.Said.Count == before, "an approval is the user's, not told to the giver");
            tasks.Asked(qChild, "ask-2", "question", "用哪种格式？", "", new[] { "CSV", "Excel" });
            Require(stand.Said.Count == before + 1 && stand.Said.Last()[1].StartsWith("【子任务提问】") && stand.Said.Last()[1].Contains("1. CSV；2. Excel") && stand.Said.Last()[1].Contains("task_answer"), "question told: " + stand.Said.Last()[1]);
            Require(((string)tasks.Answer("parent", q, "3")["error"]).Contains("1 至 2"), "answer out of range refused");
            Require(stand.Cards.Last()["ask_id"].Equals("ask-2") && tasks.Answer("parent", q, "1", "ask-1")["error"].Equals("这个问题已过期或已被处理，请刷新")
                && stand.Answered.Count == 0, "stale question cannot answer a replacement");
            var selected = tasks.Answer("parent", q, "excel", "ask-2");
            Require(true.Equals(selected["ok"]) && selected["chosen_text"].Equals("Excel") && stand.Answered.Last() == qChild + " ask-2 choice:1", "answered by words: " + stand.Answered.Last());
            Require(!true.Equals(tasks.Answer("parent", q, "1")["ok"]), "nothing to answer now");

            // the giver stopped: its open tasks stop; ended: the rest stop and are forgotten
            string s = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "会被停")));
            string sChild = tasks.Given("parent").First(t => t.Id == s).Child;
            tasks.Turned("parent", "stopped", "");
            Require(stand.Stopped.Contains(sChild) && stand.Closed.Contains(sChild) && stand.Stopped.Contains(qChild), "stopping the giver stops its tasks");
            Require(((string)tasks.Status("parent", s)["state"]) == "cancelled", "stopped task cancelled");

            // cancel by the giver; a task's conversation that ends by itself fails and is told
            string x = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "取消我")));
            Require(((string)tasks.Cancel("parent", x, "不需要了")["state"]) == "cancelled", "cancelled");
            string notice = tasks.InterruptedNotice("parent");
            Require(notice.Contains(s) && notice.Contains("会被停") && notice.Contains("用 task_send 续派原任务") && !notice.Contains(x), "only tasks stopped with parent");
            Require(Delegations.WithoutNotice("继续" + notice) == "继续" && tasks.InterruptedNotice("parent") == "", "hidden once");
            string y = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "会意外结束")));
            stand.States[tasks.Given("parent").First(t => t.Id == y).Child] = "";
            before = stand.Said.Count;
            for (int attempt = 1; attempt <= 2; attempt++) {
                tasks.Sweep();
                var retried = tasks.Given("parent").Single(t => t.Id == y);
                Require(retried.State == "running" && stand.Said.Count == before && stand.Last.Words.Contains("【自动续接】") && stand.Last.Words.Contains("会意外结束") && stand.Last.Session.Length > 0, "silent retry " + attempt);
                stand.States[retried.Child] = "";
            }
            tasks.Sweep();
            Require(((string)tasks.Status("parent", y)["state"]) == "failed" && stand.Said.Count == before + 1 && stand.Said.Last()[1].Contains("子任务的对话已经结束"), "ended task failed and told");

            // at most MostRunning at once: more wait for a place, up to MostOpen
            for (int i = 0; i < Delegations.MostRunning; i++) Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "并行 " + i)));
            string late = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "多一个")));
            Require(((string)tasks.Status("parent", late)["state"]) == "queued", "waits for a place");
            tasks.Turned(tasks.Given("parent").First(t => t.State == "running").Child, "done", "好了");
            Require(((string)tasks.Status("parent", late)["state"]) == "running", "begins when there is one");
            for (int i = tasks.Given("parent").Count(t => t.State == "running" || t.State == "queued"); i < Delegations.MostOpen; i++) Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "排队 " + i)));
            Require(((string)tasks.Start("parent", "codex", Args("tool", "claude", "task", "太多"))["error"]).Contains("task_cancel"), "bound on open tasks");

            // the giver ends: its tasks stop, then all of it is forgotten
            stand.States["parent"] = "";
            tasks.Sweep();
            Require(tasks.Given("parent").All(t => t.State == "cancelled" || t.State == "completed" || t.State == "failed"), "tasks of an ended conversation stopped");
            tasks.Sweep();
            Require(tasks.Given("parent").Length == 0, "forgotten once over");
            Console.WriteLine("delegations: " + checks + " checks passed (including watchdog and quota handover)");
            return 0;
        } catch (Exception ex) { Console.WriteLine("FAIL: " + ex.Message + "\n" + ex.StackTrace); return 1; }
    }
}
