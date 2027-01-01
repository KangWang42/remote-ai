using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;

namespace RemoteCli {
public sealed partial class Teams {
    const string PanelIntro = "会审已启动。请只告知用户即将独立审查并结束当前回合，不改文件、不另派任务。电脑端会自动收齐意见并送回本对话。";

    // The editor can also be selected as a reviewer. Its read-only chat is a separate seat.
    static string PanelGoal(Team t) {
        return t.Goal + ContextBlock(t) + ExtraRules(t)
            + (t.Guidance.Length == 0 ? "" : "\n\n【用户补充，后来的要求优先】\n" + t.Guidance);
    }
    static string PanelReview(Team t) {
        return "【协作任务 · 独立会审 · 第 " + t.Round + " 轮】\n" + PanelGoal(t)
            + "\n\n请独立只读审查项目里的最新版，每轮重新读取相关材料和依据，不要修改文件。"
            + "逐条写明位置、证据、影响和建议，区分必须修改、可选建议与需要用户确认的事项。不要为凑数提出改动。"
            + "首行写 REVIEW: PASS（无需实质修改）或 REVIEW: CHANGES（有问题或无法核实），随后说明依据。";
    }
    static string PanelEdit(Team t) {
        return "【协作任务 · 会审主笔 · 第 " + t.Round + " 轮】\n" + PanelGoal(t)
            + "\n\n以下为独立意见，仅作核验线索。请对照原件和证据合并重复项，说明分歧、采纳与否及理由，不按票数决定。"
            + "只有你负责修改。只做用户授权且依据充分的修改，并核对关联文件。仅要求审查时只汇总。"
            + "涉及范围、数据、方法或结论的未决选择先编号询问，不擅自决定。不要另派任务。"
            + "\n首行只写以下一种标记，之后给出汇总及核验结果：\n"
            + "PANEL: WAIT 需要用户决定，列出问题并等待。\n"
            + "PANEL: REVISED 已修改文件，电脑端将安排复审。\n"
            + "PANEL: DONE 本轮未修改且可以结束，明确仍有哪些限制。\n\n"
            + String.Join("\n\n", t.Tools.Skip(1).Select(tool => "## " + Label(tool) + "\n" + t.Answers[tool]));
    }

    void StartPanel(Team t) {
        lock (gate) {
            if (t.State != "running") return;
            PrepareReviews(t);
            Save();
        }
        DispatchPanel(t);
    }
    // Reserve the entire batch before starting any chat. Completion callbacks can arrive in any order.
    static void PrepareReviews(Team t) {
        t.Phase = "inspect";
        t.QueuedGuidance = "";
        t.Answers.Clear();
        t.Awaited = t.Tools.Skip(1).ToList();
        string words = PanelReview(t);
        t.Pending.Clear();
        foreach (string role in t.Awaited) t.Pending[role] = words;
    }
    void DispatchPanel(Team t) {
        string[] roles;
        lock (gate) roles = t.Awaited.ToArray();
        foreach (string role in roles) {
            string words;
            lock (gate) {
                if (t.State != "running" || !t.Awaited.Contains(role) || !t.Reviewing.Add(role)) continue;
                words = t.Pending[role];
            }
            Ask(t, role, ToolOf(t, role), words, role != "writer");
        }
    }

    void PanelTurn(Team t, string role, string how, string said) {
        bool dispatch = false;
        string outcome = "";
        lock (gate) {
            if ((t.State != "running" && t.State != "paused") || !t.Awaited.Contains(role) || t.Spent || t.Phase == "decision") return;
            t.Reviewing.Remove(role);
            if (how != "done" || String.IsNullOrWhiteSpace(said)) {
                t.Failed[role] = how == "stopped" ? "已中断" : FailureReason(said);
                t.State = "paused";
                outcome = t.Note = Label(ToolOf(t, role)) + " 未完成（" + t.Failed[role] + "），继续时保留已收意见";
            } else if (t.Phase == "inspect") {
                t.Answers[role] = Fold(said, 8000);
                t.Awaited.Remove(role);
                if (t.Awaited.Count == 0) {
                    t.State = "running"; t.Note = ""; t.Phase = "edit";
                    t.Awaited.Add("writer");
                    t.Pending.Clear();
                    t.Pending["writer"] = PanelEdit(t);
                    dispatch = true;
                }
            } else if (t.Phase == "brief") {
                t.State = "running"; t.Note = "";
                PrepareReviews(t);
                dispatch = true;
            } else {
                string marker = Regex.Replace(said.Trim().Split('\n')[0], @"[*_`#>\s]", "").Replace('：', ':').ToUpperInvariant();
                t.Awaited.Clear();
                if (t.QueuedGuidance.Length > 0 && marker != "PANEL:REVISED") {
                    t.Awaited.Add("writer");
                    t.Pending["writer"] = PanelEdit(t) + "\n\n上一条答复：\n" + Fold(said, 6000)
                        + "\n\n请处理工作期间收到的补充要求，如本轮已改文件仍需复审：\n" + t.QueuedGuidance;
                    t.QueuedGuidance = "";
                    dispatch = true;
                } else if (marker == "PANEL:WAIT") {
                    t.State = "paused"; t.Phase = "decision";
                    t.Pending["writer"] = PanelEdit(t) + "\n\n【待决定事项】\n" + Fold(said, 6000);
                    outcome = t.Note = "请回复主笔的问题，确认后继续";
                } else if (marker == "PANEL:REVISED") {
                    if (t.Round >= t.Rounds) {
                        t.Spent = t.Round < MaxTotalRounds;
                        t.State = t.Spent ? "paused" : "stopped";
                        outcome = t.Note = "第 " + t.Round + " 轮已修改，尚未复审" + (t.Spent ? "，继续可追加一轮" : "，已达到轮数上限");
                    } else {
                        t.Round++;
                        PrepareReviews(t);
                        dispatch = true;
                    }
                } else if (marker == "PANEL:DONE") {
                    t.State = "done";
                    bool agreed = t.Answers.Values.All(a => Verdict(a) == true);
                    if (!agreed) t.Ours.Clear();        // (what is left open can be looked into: nothing is closed)
                    outcome = t.Note = agreed ? "会审一致通过" : "会审已汇总，存在保留意见或未核实项";
                } else {
                    t.State = "paused"; t.Awaited.Add("writer");
                    t.Pending["writer"] = PanelEdit(t) + "\n\n上次答复：\n" + Fold(said, 6000)
                        + "\n请只按上述首行格式说明上次处理状态，不重复修改。";
                    outcome = t.Note = "主笔未标明处理状态，继续可让主笔确认";
                }
            }
            Save();
        }
        Log(t, role, Regex.Replace(said, @"(?i)^\s*[*_`#> ]*(?:PANEL[:：] *(?:WAIT|REVISED|DONE)|REVIEW[:：] *(?:PASS|CHANGES))[*_` ]*\r?\n", ""));
        if (outcome.Length > 0) Log(t, "结果", outcome);
        if (dispatch) DispatchPanel(t);
    }

    void ContinuePanel(Team t, string text, IList<Attachment> attachments) {
        string added = Attachments.WithText(text, attachments), online = HearLive(t, text);
        bool dispatch;
        lock (gate) {
            if (t.State == "failed") throw new InvalidOperationException("请重新发起会审");
            if (added.Length == 0 && (t.State != "paused" || t.Phase == "decision"))
                throw new InvalidOperationException("请先回复主笔的问题");
            bool another = t.Spent || t.State == "done" || t.State == "stopped";
            if (another && t.Round >= MaxTotalRounds) throw new InvalidOperationException("已达轮数上限，请新建会审");
            if (added.Length > 0) t.Guidance = Fold((t.Guidance + "\n" + added).Trim(), 12000);
            dispatch = t.State != "running";
            if (another) {
                t.Round++; t.Rounds = Math.Max(t.Round, t.Rounds); t.Spent = false;
                PrepareReviews(t);
            } else if (t.Phase == "decision") {
                t.Phase = "edit"; t.Awaited.Add("writer");
                t.Pending["writer"] += "\n\n【用户决定】\n" + added + online;
            } else if (dispatch) {
                foreach (var r in t.Awaited)
                    if (added.Length > 0) t.Pending[r] += "\n\n【用户补充】\n" + added;
            } else if (t.Phase == "edit") {
                t.QueuedGuidance = Fold((t.QueuedGuidance + "\n" + added).Trim(), 12000);
            }
            t.State = "running"; t.Note = ""; ClearFailures(t);
            Save();
        }
        if (added.Length > 0) Log(t, "user", added);
        if (dispatch) DispatchPanel(t);
        else Tell();
    }
}
}
