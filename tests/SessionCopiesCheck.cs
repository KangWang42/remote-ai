using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using RemoteCli;

/// One conversation is listed once, however many files its tool keeps of it.
public static class SessionCopiesCheck {
    static void Require(bool condition, string message) { if (!condition) { Console.Error.WriteLine(message); throw new Exception(message); } }
    static TerminalAgent.SessionInfo Saved(string id, string tool, string same, long updated, bool live = false) {
        return new TerminalAgent.SessionInfo { Id = id, Tool = tool, Dir = "demo", Title = same, Same = same, Updated = updated, Live = live };
    }
    static string Write(string folder, string name, params string[] lines) {
        string path = Path.Combine(folder, name);
        File.WriteAllText(path, String.Join("\n", lines) + "\n", new UTF8Encoding(false));
        return path;
    }
    static void Index(TaskLinks links) {
        var done = new System.Threading.ManualResetEvent(false);
        links.Backfill(() => done.Set());
        Require(done.WaitOne(5000), "background index");
    }
    static void CheckExec(string folder) {
        var history = new Handovers(Path.Combine(folder, "handovers.json"));
        const string a = "00000000-0000-4000-8000-000000000001", b = "00000000-0000-4000-8000-000000000002";
        const string call = "{\"timestamp\":\"2026-12-28T09:23:25Z\",\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"tool_use\",\"name\":\"Bash\",\"id\":\"run\",\"input\":{\"command\":\"launch(){ ( codex exec -C $d & ); }\\nlaunch garden\\nlaunch mail\"}}]}}";
        const string output = "{\"timestamp\":\"2026-12-28T09:23:55Z\",\"type\":\"user\",\"message\":{\"content\":[{\"type\":\"tool_result\",\"tool_use_id\":\"run\",\"content\":\"session id: " + a + "\\n{\\\"type\\\":\\\"thread.started\\\",\\\"thread_id\\\":\\\"" + b + "\\\"}\"}]}}";
        const string meta = "{\"timestamp\":\"2026-12-28T09:23:32Z\",\"type\":\"session_meta\",\"payload\":{\"timestamp\":\"2026-12-28T09:23:29Z\",\"source\":\"exec\",\"originator\":\"codex_exec\",\"cwd\":\"E:/项目/garden\",\"id\":\"" + a + "\"}}";
        string first = Write(folder, "a.jsonl", meta);
        string second = Write(folder, "b.jsonl", meta.Replace(a, b).Replace("garden","mail"),
            "{\"timestamp\":\"2026-12-28T09:24:00Z\",\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\"}}");
        string owner = Write(folder, "parent.jsonl", call, output.Replace("\"run\"", "\"other\""));
        var links = new TaskLinks(folder, history);
        links.Inspect("claude", "owner", owner);
        links.Inspect("codex", a, first);
        links.Inspect("codex", b, second);
        Index(links);
        Require(links.Of("codex", a) == null, "ignore unrelated tool output");
        File.AppendAllText(owner, output + "\n" + call.Replace("23:25","23:39") + "\n" + output + "\n");
        links = new TaskLinks(folder, history);
        links.Inspect("claude", "owner", owner);
        Index(links);
        links = new TaskLinks(folder, history);
        var worker = links.Of("codex", a, true);
        Require(worker.parent_session == "owner" && worker.title == "garden" && worker.state == "running" &&
            links.Of("codex", a).state == "history", "live only while held");
        worker = links.Of("codex", b);
        Require(worker.parent_session == "owner" && worker.title == "mail" && worker.state == "completed" &&
            worker.ended - worker.started == 31000, "parallel exec with JSON receipt");
        string fake = Write(folder, "fake.jsonl", call.Replace("codex exec","echo codex exec"), output);
        links.Inspect("claude", "fake", fake);
        links.Inspect("claude", "late", Write(folder, "late.jsonl", call.Replace("23:25","23:30"), output));
        Index(links);
        Require(links.Of("codex", a).parent_session == "owner", "ignore quoted or stale receipts");
        links.Inspect("claude", "duplicate", owner);
        Index(links);
        Require(links.Of("codex", a) == null, "ambiguous exec stays independent");
        var redirected = Directory.CreateDirectory(Path.Combine(folder, "redirect")).FullName;
        links = new TaskLinks(redirected, history);
        var json = new System.Web.Script.Serialization.JavaScriptSerializer();
        string command = "for t in A B; do (codex exec -C \"E:/项目/garden\" \"执行 TASK_$t.md\" < /dev/null > codex_$t.log 2>&1 &) ; done";
        string launch = json.Serialize(new { type = "assistant", timestamp = "2026-12-28T09:23:25Z",
            message = new { content = new[] { new { type = "tool_use", id = "run", name = "Bash", input = new { command } } } } });
        string result = output.Substring(0, output.IndexOf("session id:")) + "\"}]}}";
        string request = json.Serialize(new { type = "response_item", payload = new { type = "message", role = "user",
            content = new[] { new { type = "input_text", text = "执行 TASK_A.md" } } } });
        owner = Write(redirected, "parent.jsonl", launch);
        links.Inspect("claude", "owner", owner);
        links.Inspect("codex", a, Write(redirected, "a.jsonl", meta, request));
        links.Inspect("codex", b, Write(redirected, "b.jsonl", meta.Replace(a,b), request.Replace("TASK_A", "TASK_B")));
        Index(links);
        Require(links.Of("codex", a) == null, "wait for successful launch");
        File.AppendAllText(owner, result + "\n");
        links = new TaskLinks(redirected, history);
        links.Inspect("claude", "owner", owner);
        Index(links);
        links = new TaskLinks(redirected, history);
        Require(links.Of("codex", a, true).title == "TASK_A.md" && links.Of("codex", b).title == "TASK_B.md",
            "same folder, different requests, reload before and after shell result");
        Require(!File.ReadAllText(Path.Combine(redirected,"task-links.json")).Contains("codex_$t.log"), "no command stored");
        const string other = "00000000-0000-4000-8000-000000000003";
        links.Inspect("codex", other, Write(redirected, "other.jsonl", meta.Replace(a,other), request));
        Index(links);
        Require(links.Of("codex", a) == null && links.Of("codex", other) == null && links.Of("codex", b) != null,
            "two workers with the same request stay independent");
        Console.WriteLine("Codex exec: paired shell receipts, parallel sessions, timestamps, restart, ambiguity OK");
    }
    static void CheckAgyExec(string folder) {
        var history = new Handovers(Path.Combine(folder, "handovers.json"));
        var links = new TaskLinks(folder, history);
        var json = new System.Web.Script.Serialization.JavaScriptSerializer();
        string command = "cd /e/项目; cd artwork; (timeout 100 agy --print \"核对页面\" --sandbox > run.log 2>&1 &)";
        string launch = json.Serialize(new { type = "assistant", timestamp = "2026-12-29T01:53:14.498Z", cwd = "E:/elsewhere",
            message = new { content = new[] { new { type = "tool_use", id = "start", name = "Bash", input = new { command } } } } });
        string result = json.Serialize(new { type = "user", timestamp = "2026-12-29T01:53:15Z",
            message = new { content = new[] { new { type = "tool_result", tool_use_id = "start", content = "running in background" } } } });
        string first = json.Serialize(new { type = "USER_INPUT", step_index = 0, source = "USER_EXPLICIT",
            content = "<USER_REQUEST>核对页面</USER_REQUEST>", created_at = "2026-12-29T01:53:19Z" });
        string work = json.Serialize(new { type = "PLANNER_RESPONSE", status = "DONE", content = "核对中",
            created_at = "2026-12-29T01:53:29Z", tool_calls = new[] { new { name = "view_file" } } });
        string done = json.Serialize(new { type = "PLANNER_RESPONSE", status = "DONE", content = "核对完成", created_at = "2026-12-29T01:53:49Z" });
        string source = Write(folder, "agy.jsonl", first, work);
        string owner = Write(folder, "cc.jsonl", launch, result);
        const string cwd = @"E:\项目\artwork";
        links.Inspect("claude", "parent", owner);
        links.Inspect("claude", "failed", Write(folder, "failed.jsonl", launch, result.Replace("\"content\":\"running", "\"is_error\":true,\"content\":\"running")));
        links.Inspect("claude", "quoted", Write(folder, "quoted.jsonl", launch.Replace("timeout 100 agy", "echo agy"), result));
        links.Inspect("agy", "one", source);
        links.Inspect("agy", "two", source, workspace: "E:/elsewhere");
        links.Inspect("agy", "late", Write(folder, "late.jsonl", first.Replace("53:19","54:19")), workspace: cwd);
        Index(links);
        Require(links.Of("agy","one") == null && links.Of("agy","two") == null && links.Of("agy","late") == null, "missing or wrong AGY workspace or time");
        links = new TaskLinks(folder, history);
        links.Inspect("agy", "one", source, workspace: cwd);
        Index(links);
        var card = links.Of("agy", "one", true);
        Require(card != null && card.parent_session == "parent" && card.task_id == "one" && card.state == "running"
            && links.Of("agy", "one").state == "history", "delayed AGY summary, tool step is not completion");
        File.AppendAllText(source, done + "\n");
        links = new TaskLinks(folder, history);
        links.Inspect("agy", "one", source, workspace: cwd);
        Index(links);
        card = new TaskLinks(folder, history).Of("agy", "one");
        Require(card.state == "completed" && card.said == "核对完成" && card.ended - card.started == 30000, "AGY completion and restart");
        string codex = json.Serialize(new { type = "response_item", timestamp = "2026-12-29T01:53:14Z",
            payload = new { type = "function_call", name = "exec_command", call_id = "a",
                arguments = json.Serialize(new { cmd = "agy -p '核对页面'", workdir = "E:/elsewhere" }) } });
        string received = json.Serialize(new { type = "response_item", timestamp = "2026-12-29T01:53:16Z",
            payload = new { type = "function_call_output", call_id = "a", output = "Process running with session ID 123\n" } });
        links.Inspect("codex", "giver", Write(folder, "cx.jsonl", codex, received), exec:false);
        Index(links);
        card = links.Of("agy", "two", true);
        Require(card != null && card.parent_tool == "codex" && card.parent_session == "giver", "Codex can launch AGY");
        links.Inspect("claude", "another", owner);
        Index(links);
        Require(links.Of("agy","one") == null, "conflicting AGY parents stay unlinked");
        Console.WriteLine("AGY exec: Claude and Codex, delayed workspace, failures, ambiguity, progress, restart OK");
    }
    static void CheckLinks(string folder) {
        var history = new Handovers(Path.Combine(folder, "handovers.json"));
        var links = new TaskLinks(folder, history);
        const string prompt = "【子任务】Claude Code 在另一段对话里把这项工作派给你。你看不到那段对话，下面就是全部要求：\\n\\n核对";
        string worker = Write(folder, "worker.jsonl", "{\"type\":\"USER_INPUT\",\"content\":\"" + prompt + "\"}",
            "{\"type\":\"PLANNER_RESPONSE\",\"content\":\"结果一致。\"}");
        string owner = Write(folder, "owner.jsonl", "{\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"tool_use\",\"name\":\"delegate_task\",\"id\":\"act\",\"input\":{\"task\":\"核对\"}}]}}",
            "{\"type\":\"user\",\"message\":{\"content\":[{\"type\":\"tool_result\",\"tool_use_id\":\"act\",\"content\":\"已派出子任务 abcd1234（Agy · 核对）。\"}]}}");
        links.Inspect("claude", "owner", owner);
        links.Inspect("agy", "worker", worker);
        Require(links.Of("agy", "worker") != null, "hidden before indexing");
        Index(links);
        var link = new TaskLinks(folder, history).Of("agy", "worker");
        Require(link.parent_session == "owner" && link.task_id == "abcd1234" && link.said == "结果一致。", "recover actual task and result");
        links.Inspect("claude", "other", owner);
        Index(links);
        Require(links.Of("agy", "worker").parent_session == "", "ambiguous parents");
        var card = new Dictionary<string, object> { {"terminal", "t"}, {"task_id", "11111111"}, {"title", "核对"}, {"state", "running"} };
        links.Card("giver", card);
        links.Bind("t", "agy", "", id => "claude:owner");
        links.Bind("t", "agy", "worker", id => "claude:owner");
        card["state"] = "completed"; card["said"] = "已核对";
        card["references"] = new[] { "refs/首页.png" };
        links.Card("giver", card);
        links.Bind("t", "agy", "worker", id => "");
        history.Add("codex", "next", "claude", "owner", "【子任务结果】内部消息");
        link = new TaskLinks(folder, history).Of("agy", "worker");
        Require(link.parent_session == "next" && link.said == "已核对" && link.state == "completed" && history.Title("codex", "next") == "", "restart and handover");
        Require(link.references.Single() == "refs/首页.png", "reference survives restart and handover");
        Write(folder, "task-links.json", "{");
        Require(new TaskLinks(folder, history).Of("agy", "worker") == null, "damaged index");
        Require(File.ReadAllText(Path.Combine(folder, "task-links.json.bad")).Trim() == "{", "keep corrupt file");
        var data = Path.Combine(folder, "task-links.json");
        Write(folder, "task-links.json", "{\"agy:test\":{\"Child\":{\"title\":null,\"said\":null,\"task_id\":\"abcd1234\"}}}");
        link = new TaskLinks(folder, history).Of("agy", "test");
        Require(link.title.Length > 0 && link.said.Length == 0, "null strings");
        foreach (var bad in new[] { "null", "[]", "42" }) {
            Write(folder, "task-links.json", "{\"agy:test\":{\"Recorded\":true,\"Child\":" + bad + "}}");
            Require(new TaskLinks(folder, history).Of("agy", "test") == null && File.ReadAllText(data+".bad") == File.ReadAllText(data), "invalid child " + bad);
        }
        links = new TaskLinks(folder, history);
        links.Inspect("agy", "old", worker);
        for (int i=0; i<2001; i++) links.Inspect("agy", "task"+i, "", prompt);
        Index(links);
        Require(links.Of("agy", "old") != null, "eviction during snapshot");
        links = new TaskLinks(folder, history);
        Require(links.Of("agy", "old") == null, "persist at most 2000");
        links.Inspect("agy", "old", worker);
        Require(links.Of("agy", "old") != null, "evicted task before backfill");
        File.Delete(data);
        string large = Path.Combine(folder, "large.jsonl");
        using (var stream = new StreamWriter(large, false, new UTF8Encoding(false))) {
            string row = new string('a', 1022);
            for (int i = 0; i < 20480; i++) stream.WriteLine(row);
        }
        links = new TaskLinks(folder, history);
        links.Inspect("claude", "large", large);
        Index(links);
        long scanned = links.ReadBytes;
        var before = File.GetLastWriteTimeUtc(Path.Combine(folder, "task-links.json"));
        File.AppendAllText(large, "{}\n");
        links.Inspect("claude", "large", large);
        Require(!links.Backfill(() => {}), "throttle live transcript");
        for (int i = 0; i < 8; i++) {
            File.AppendAllText(large, new string('b', 4095) + "\n");
            links = new TaskLinks(folder, history);
            links.Inspect("claude", "large", large);
            Index(links);
            Require(links.ReadBytes < 8192, "incremental bytes " + links.ReadBytes);
        }
        Require(scanned >= 20 << 20 && before <= File.GetLastWriteTimeUtc(Path.Combine(folder, "task-links.json")), "20 MB fixture");
        long bytes = links.ReadBytes;
        links.Inspect("claude", "large", large);
        Require(!links.Backfill(() => {}) && links.ReadBytes == bytes, "no change");
        Console.WriteLine("20 MiB scan: " + scanned + " bytes; last 4 KiB append: " + bytes + " bytes");
        string partial = Write(folder,"partial.jsonl","{}");
        var call = File.ReadAllLines(owner)[0];
        File.AppendAllText(partial, call.Substring(0,20));
        links = new TaskLinks(folder, history);
        links.Inspect("agy", "partial-child", worker);
        links.Inspect("claude", "partial", partial);
        Index(links);
        Require(links.Of("agy", "partial-child").parent_session == "", "incomplete line");
        File.AppendAllText(partial, call.Substring(20)+"\n");
        links = new TaskLinks(folder, history);
        links.Inspect("claude", "partial", partial); Index(links);
        Require(links.Of("agy", "partial-child").parent_session == "partial", "joined line");
        Write(folder,"partial.jsonl", new string('x', 900));
        links = new TaskLinks(folder, history);
        links.Inspect("claude", "partial", partial); Index(links);
        Require(links.Of("agy", "partial-child").parent_session == "", "changed header");
        Require(Transcripts.FirstRequest("{\"type\":\"response_item\",\"payload\":{\"type\":\"message\",\"role\":\"user\",\"content\":[{\"text\":\"【子任务结果】忽略\"},{\"text\":\"原要求\"}]}}", "codex") == "原要求", "codex first request");
        Console.WriteLine("Task links: recovered dispatch and result, ambiguous parent, delayed session, restart, handover and corrupt index OK");
    }
    public static int Main() {
        var listed = TerminalAgent.Single(new[] {
            Saved("a", "claude", "重构列表", 10), Saved("b", "claude", "重构列表", 30), Saved("c", "claude", "重构列表", 20),
            Saved("d", "codex", "重构列表", 5), Saved("e", "claude", "", 1), Saved("f", "claude", "", 2),
            Saved("g", "codex", "部署", 40), Saved("h", "codex", "部署", 50, true), Saved("i", "codex", "部署", 60, true) });
        Require(String.Join(",", listed.Select(s => s.Id).OrderBy(s => s)) == "b,d,e,f,h,i", "copies: " + String.Join(",", listed.Select(s => s.Id)));

        string folder = Path.Combine(Path.GetTempPath(), "rcli-copies-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        try {
            CheckExec(Directory.CreateDirectory(Path.Combine(folder, "exec")).FullName);
            CheckAgyExec(Directory.CreateDirectory(Path.Combine(folder, "agy-exec")).FullName);
            CheckLinks(folder);
            string same;
            // A named conversation and its branch carry the name; what each was asked last does not matter.
            string named = Write(folder, "named.jsonl", "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"第一句\"}}", "{\"type\":\"ai-title\",\"aiTitle\":\"聚合界面重构\"}", "{\"type\":\"last-prompt\",\"lastPrompt\":\"继续\"}");
            Require(TerminalAgent.ClaudeTitleOf(named, out same) == "聚合界面重构" && same == "聚合界面重构", "named: " + same);
            // Without a name the first request distinguishes unrelated conversations sharing a follow-up.
            string one = Write(folder, "one.jsonl", "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"检查中转\"}}", "{\"type\":\"last-prompt\",\"lastPrompt\":\"继续\"}");
            string two = Write(folder, "two.jsonl", "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"写测试\"}}", "{\"type\":\"last-prompt\",\"lastPrompt\":\"继续\"}");
            string again = Write(folder, "again.jsonl", "{\"type\":\"queue-operation\",\"operation\":\"enqueue\",\"content\":\"检查中转\"}", "{\"type\":\"last-prompt\",\"lastPrompt\":\"检查中转\"}");
            string sameOne, sameTwo, sameAgain;
            string titleOne = TerminalAgent.ClaudeTitleOf(one, out sameOne), titleTwo = TerminalAgent.ClaudeTitleOf(two, out sameTwo);
            string result = Write(folder, "result.jsonl", "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":\"【子任务提问】请确认\"}}",
                "{\"type\":\"user\",\"message\":{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"整理报告\"}]}}",
                "{\"type\":\"last-prompt\",\"lastPrompt\":\"【子任务结果】检查通过\"}");
            Require(TerminalAgent.ClaudeTitleOf(result) == "整理报告", "task delivery replaced title");
            Require(titleOne == "检查中转" && titleTwo == "写测试", "titles by first request");
            Require(sameOne != sameTwo && sameOne.Length > 0, "unrelated conversations must stay apart: " + sameOne + " / " + sameTwo);
            TerminalAgent.ClaudeTitleOf(again, out sameAgain);
            Require(sameAgain == sameOne, "a second run of one request is a copy: " + sameAgain);
            Require(TerminalAgent.ClaudeTitleOf(named) == "聚合界面重构", "title alone");
        } finally { Directory.Delete(folder, true); }
        Console.WriteLine("Session copies: one entry per conversation, open copies kept, unrelated conversations apart");
        return 0;
    }
}
