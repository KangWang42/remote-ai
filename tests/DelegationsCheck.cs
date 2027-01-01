using System;
using System.Collections.Generic;
using System.Linq;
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
                StateOf = t => States.ContainsKey(t) ? States[t] : "",
                Say = (t, words) => { if (!States.ContainsKey(t) || States[t] == "") throw new InvalidOperationException("ended"); Said.Add(new[] { t, words }); },
                Stop = t => Stopped.Add(t),
                Close = t => { Closed.Add(t); States[t] = ""; },
                Answer = (t, ask, decision) => { Answered.Add(t + " " + ask + " " + decision); return States.ContainsKey(t) && States[t] == "confirm"; },
                Card = (t, card) => Cards.Add(card) };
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
    /// the account runs out, but not from a tool that was asked for by name.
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
        Require((string)tasks.Status("parent", id)["state"] == "failed", "a tool asked for by name is not replaced");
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
        Require(!true.Equals(tasks.Start("manual", "codex", args)["ok"]), "manual grant still restrictive");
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
        Require(!true.Equals(tasks.Start("leader", "codex", args)["ok"]), "removed project immediately loses authorization");
        names.Remove("项目11");
        args["dir"] = names[0];
        Require((string)tasks.Start("leader", "codex", args)["state"] == "running", "removing the initial folder does not merge file queues");
    }

    static void Projects() {
        var stand = new Stand(); var hands = stand.Hands();
        hands.DirsOf = t => t == "lead" ? new[] { "shop", "论文" } : null;
        var tasks = new Delegations(hands);
        stand.States["lead"] = "busy";
        var args = Args("tool", "claude", "task", "改说明", "files", "README.md", "dir", "shop");
        Require(((string)tasks.Start("chat", "codex", args)["error"]).Contains("授权"), "ordinary chats cannot name a project");
        foreach (var bad in new object[] { "other", "../shop", "", null, 1 }) {
            args["dir"] = bad;
            Require(((string)tasks.Start("lead", "codex", args)["error"]).Contains("授权"), "only named authorized projects");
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
        var lost = new Delegations(unknown.Hands());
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

    public static int Main() {
        try {
            References();
            ModelSelection(); DefaultModels(); DefaultModelRefused(); Progress(); Picking(); Projects(); AutoProjects(); Ordering(); ReferencePaths(); Continuing(); Watchdog(); RetriedAlerts(); ParentExcerpt();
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
            Require(stand.Said.Count == 0 && stand.Closed.Contains("child-1"), "busy giver not told yet; task's conversation closed");
            Require(stand.Cards.Last()["state"].Equals("completed") && ((string)stand.Cards.Last()["said"]).StartsWith("结论"), "completed card");
            tasks.Turned("child-2", "failed", "构建失败：缺少依赖");
            stand.States["parent"] = "idle";
            tasks.Turned("parent", "done", "我先等结果");
            Require(stand.Said.Count == 1 && stand.Said[0][0] == "parent", "told once after the giver's turn");
            string told = stand.Said[0][1];
            Require(told.StartsWith("【子任务结果】") && told.Contains("不是用户的新要求") && told.Contains("## 子任务 " + a + "（Claude Code · 核证公开法条 · opus）已完成") && told.Contains("结论：条文一致")
                && told.Contains("## 子任务 " + b) && told.Contains("失败：构建失败") && told.Contains("独立工作树 C:/wt/child-2") && !told.Contains("还有"), "results told: " + told);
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
            string y = Id(tasks.Start("parent", "codex", Args("tool", "claude", "task", "会意外结束")));
            stand.States[tasks.Given("parent").First(t => t.Id == y).Child] = "";
            before = stand.Said.Count;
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
