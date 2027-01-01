using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;

namespace RemoteCli {
/// What the owner of a collaboration allowed to be done online (agent-linux/live_grant.py, the same rules and words).
///
/// The grant is read from the owner's own words only: the goal, what they add to the task, and a short yes to a leader
/// that asked. It says where it holds (`Projects`, `Services`; no services: those the task is about), what may be done
/// (`Actions`) and the words it rests on (`Quote`). It is kept with the team (Teams.cs), so that it outlives a restart
/// and a new leader, and is passed on to the members in its projects (Delegations.cs). It never widens what a
/// conversation may do on this computer: read-only stays read-only, and money, deleting data and other projects still
/// need the owner.
///
/// `tests/live_grant_cases.json` holds the sentences both programs have to read alike. An instance never changes.
public sealed class LiveGrant {
    public static readonly string[] AllActions = { "backup", "modify", "restart", "verify", "release" };
    static readonly string[] Standard = { "backup", "modify", "restart", "verify" };
    static readonly Dictionary<string, string> Labels = new Dictionary<string, string> {
        { "backup", "备份" }, { "modify", "修改线上文件" }, { "restart", "重启受影响的服务" }, { "verify", "真实验证" }, { "release", "发布版本（含流程所需的推送）" } };
    const int QuoteChars = 160, MostServices = 12, MostFiles = 60;

    public string Quote = "";
    public string[] Projects = new string[0], Services = new string[0], Actions = new string[0];
    public long At;

    // ---- the owner's words
    // what follows the word makes it a thing that is talked about ("发布说明", "上线后的问题"), not something to do
    const string Thing = @"(?!\s*(?:之?前|以前|之?后的|以后|后[^，]{0,8}(?:问题|报错|失败|异常|反馈)|时|的|说明|日志|流程|脚本|授权|权限|失败|问题|页|记录|按钮|状态|方案|计划|文档"
        + @"|指南|工具|功能|包|清单|检查|准备|配置|命令|链接|证书|任务|历史|通知|提示|规则|局|小红书|笔记|文章|帖|公告|语义|确认))";
    const string Deploy = "(?:上线|部署|发布|发版)" + Thing;
    const string Online = @"(?:(?:改|修改|更新|替换|覆盖|动|操作|调试|重启|联调|测试|验证)(?:一下|到|好)?\s*(?:线上|生产环境|生产服|服务器|正式环境)"
        + "|(?:线上|生产环境|真实环境|正式环境|服务器上?)(?:进行|做|直接)?(?:联调|测试|验证|修改|改|操作|更新|重启|调试)|真实联调)";
    const string Ops = "(?:" + Deploy + "|" + Online + ")";
    const string Allow = "(?:可以|允许|授权|同意|批准|准许|许可|放心|直接|就行|即可|没问题)";
    const RegexOptions Loose = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
    static readonly Regex SpokenOf = new Regex("```[\\s\\S]*?```|`[^`\\n]*`|“[^”]*”|「[^」]*」|『[^』]*』|\"[^\"\\n]{1,200}\"|^\\s*>.*$", RegexOptions.Multiline);
    static readonly Regex Others = new Regex("用户|成员|领队|客户");
    static readonly Regex Question = new Regex(@"吗|是否|能否|可否|能不能|可不可以|行不行|要不要|为什么|为何|怎么|如何|什么时候|哪些|[呢么]\s*\z");
    static readonly Regex AskFirst = new Regex(@"(?:先|等|待|需要?|让|找|由|经过?)\s*我.{0,4}(?:确认|同意|批准|点头|看)|问我|前.{0,8}(?:告诉|通知)我");
    static readonly Regex NoNeed = new Regex("(?:不用|无需|不必|不需要?|别|不要).{0,4}(?:问|确认|经过?我|等我)");
    static readonly Regex Reported = new Regex("(?:说|提示|回复|认为|觉得|显示).{0,8}(?:不能|不可|没有|未)");
    static readonly Regex IfNot = new Regex("(?:没|未|不)(?:有)?(?:通过|核查|检查|测试|验证|确认|备份|跑完|修好|改好)|(?:通过|核查|检查|测试|验证|备份|修复|修好|完成|确认)[^，]{0,6}(?:之前|以前|前)"
        + "|(?:失败|有问题|不一致|报错)|不(?:上线|部署|发布|发版)[^，]*(?:就|没法|无法)");
    static readonly Regex Deny = new Regex("(?:不要|不能|不可以?|不得|不许|不准|不允许|别|勿|禁止|停止|取消|撤回|撤销|收回|暂停|暂缓|暂不|先不|无需|不用|不必)[^，]{0,10}?"
        + "(?:上线|部署|发布|发版|推送|线上|服务器|生产环境|重启|授权|联调)|不再?(?:上线|部署|发布|发版|推送)"
        + @"|\b(?:do not|don['’]t|never)\b.{0,20}\b(?:deploy|release|publish|ship|push|production)\b", Loose);
    static readonly Regex Feature = new Regex("(?:支持|实现|设计|做个?|提供|加上?|增加|新增|添加)(?:了)?(?!完|好|后)[^，]{0,8}(?:直接|一键|自动|可以|允许)[^，]{0,6}(?:上线|部署|发布|发版)");
    static readonly Regex AboutGrant = new Regex("(?:未|没有?|缺少|不)(?:得到|经过?|获得?|被)?(?:允许|授权|同意|批准|许可)");
    static readonly Regex NounGrant = new Regex(@"授权(?!\s*(?:你们?|这次|本次|本任务|给|代理|AI|进行|执行|直接|上线|部署|发布|发版|改|修改|重启|线上|真实))");
    static readonly Regex May = new Regex(Allow + "[^，]{0,24}?" + Ops + "|" + Ops + "[^，]{0,8}?(?:就行|即可|就可以|可以|没问题)");
    static readonly Regex Then = new Regex("(?:通过|无误|没问题|(?:改|修|做|测|弄|修复|核查|检查|验证|测试|更新|优化|处理|完)(?:好|完)了?|完|好了|后|然后|再|最后|并且?|就|即|直接|一并|一起|马上|立即|请|帮我|给我)"
        + @"\s*(?:再|就|直接|自动|一起|一并|可以|去)*\s*" + Deploy);
    static readonly Regex First = new Regex(@"\A\s*(?:上线|发版|部署到|发布(?:上线|正式版|新版|版本|\s*v?\d))" + Thing);
    static readonly Regex English = new Regex(@"\b(?:you (?:can|may)|go ahead and|feel free to|then|and|please)\s+(?:deploy|release|publish|go live|ship)\b(?!\s+(?:script|button|guide|notes?|page|key|process)s?\b)"
        + @"|\b(?:deploy|release|publish|go live|ship)\b.{0,24}\b(?:if|once|when|after)\b.{0,40}\b(?:pass(?:es|ed)?|ok|green|good|done)\b", Loose);
    static readonly Regex Releasing = new Regex("发布|发版|新版本|推送|release|publish|push", Loose);
    static readonly Regex Only = new Regex(@"(?:(?:只|仅限?|只限)(?:允许|可以?|能|许|准)?(?:上线|部署|发布|重启|(?:改|动|更新|操作)线上的?)|仅限|只限)\s*([^，。；！!;,\n]{2,40})");
    static readonly Regex Generic = new Regex(@"\A(?:线上|文件|代码|配置|服务器?|这次|本次|改动|的|修改|更新)*\z");
    static readonly Regex LookOnly = new Regex("只看|只读|参考|不动|别动|不要动|不碰|别碰");
    static readonly Regex Also = new Regex(@"([^，。；！!;,\n]{2,20}?)也(?:可以|能|一起|一并)?(?:直接)?(?:上线|部署|发布|重启)");
    static readonly Regex Yes = new Regex(@"\A(?:同意|确认|批准|可以|继续|允许|好|好的|行|按计划|按原计划|yes|ok)(?:的|了|吧)?(?:上线|发布|部署|发送|发出|执行|继续|跟进)?[。！!.\s]*\z", Loose);
    static readonly Regex AskedToGo = new Regex(@"(?:确认|同意|授权|批准|是否|可以|允许|回复)[^。\n]{0,40}(?:上线|部署|发布|发版|线上)|(?:上线|部署|发布|发版|线上)[^。\n]{0,30}(?:确认|同意|授权|批准|吗|[?？])");

    /// What the owner's words say of working online: `Yes` where they allow it, `No` where they forbid it or take it
    /// back, neither where they say nothing of it.
    internal sealed class Heard {
        public bool Yes, No, Every;
        public string Quote = "";
        public string[] Services = new string[0], Actions = new string[0], Also = new string[0];
        public List<string> Clauses = new List<string>(), KeptOut = new List<string>();
        /// Words that forbid it for the projects they name alone, and what is not to be done anywhere: these narrow a grant.
        public List<string> Apart = new List<string>();
        public HashSet<string> Denied = new HashSet<string>();
    }
    /// `relayed`: another AI wrote the words down and the owner allowed that very text, so that "用户已授权" in it is
    /// the owner's own. `names(words)`: whether they name a project.
    internal static Heard Hear(string text, bool relayed = false, Func<string, bool> names = null) {
        text = SpokenOf.Replace((text ?? "").Replace("\r\n", "\n"), " ");
        if (relayed) text = Regex.Replace(text, "用户(?:已经?|刚刚?|刚才)?(?:明确)?(?=授权|允许|同意|批准|确认)", "");
        text = Regex.Replace(text, "(但是?|不过|只是)", "，$1");
        var heard = new Heard();
        var actions = new HashSet<string>(); var denied = heard.Denied;
        Action<bool> drop = no => { heard.Yes = false; heard.Quote = ""; heard.Clauses.Clear(); heard.No |= no; };
        foreach (Match one in Regex.Matches(text, @"[^。！!；;？?\n]+[。！!；;？?\n]?")) {
            string sentence = one.Value;
            bool asks = sentence.EndsWith("?", StringComparison.Ordinal) || sentence.EndsWith("？", StringComparison.Ordinal);
            foreach (string clause in sentence.Trim('。', '！', '!', '；', ';', '？', '?', '\n').Split('，', ',')) {
                if (String.IsNullOrWhiteSpace(clause)) continue;
                if (LookOnly.IsMatch(clause)) heard.KeptOut.Add(clause);
                if (asks || Question.IsMatch(clause) || Others.IsMatch(clause) || Reported.IsMatch(clause)) continue;
                if (AskFirst.IsMatch(clause) && !NoNeed.IsMatch(clause)) { drop(Regex.IsMatch(text, "上线|部署|发布|发版|线上")); continue; }
                var deny = Deny.Match(clause);
                if (deny.Success) {
                    if (IfNot.IsMatch(clause)) continue;
                    if (deny.Value.Contains("重启")) denied.Add("restart");
                    else if (Regex.IsMatch(deny.Value, "推送|发版|push", Loose) || Regex.IsMatch(clause, @"发布[^，]{0,4}(?:版|[vV]?\d)")
                        || heard.Yes && Regex.IsMatch(deny.Value, "发布|release", Loose)) denied.Add("release");
                    else if (names != null && names(clause)) { heard.KeptOut.Add(clause); heard.Apart.Add(clause); }
                    else drop(true);
                    continue;
                }
                if (Feature.IsMatch(clause) || AboutGrant.IsMatch(clause)) continue;
                string plain = NounGrant.Replace(clause, " ");
                if (!May.IsMatch(plain) && !Then.IsMatch(plain) && !First.IsMatch(plain) && !English.IsMatch(plain)) continue;
                actions.UnionWith(Standard);
                if (Releasing.IsMatch(clause)) actions.Add("release");
                heard.Yes = true; heard.No = false;
                heard.Clauses.Add(clause);
                heard.Quote = Short(sentence, QuoteChars);
            }
        }
        if (!heard.Yes) return heard;
        var only = Only.Match(text);
        heard.Services = only.Success ? Names(only.Groups[1].Value) : new string[0];
        heard.Actions = AllActions.Where(a => actions.Contains(a) && !denied.Contains(a)).ToArray();
        heard.Also = Also.Matches(text).Cast<Match>().SelectMany(m => Names(m.Groups[1].Value)).ToArray();
        heard.Every = Regex.IsMatch(heard.Quote, "全部|所有");
        return heard;
    }
    static string[] Names(string text) {
        text = Regex.Replace(text.Trim(), @"(?:就行|即可|就可以|的线上文件|这[两三几]?个|服务)\s*\z", "");
        return Regex.Split(text, "[、/]|以及|和|及|与|跟").Select(one => Regex.Replace(one.Trim(), @"\A(?:这次|本次|线上的?|的)|(?:服务|就行|即可)\z", "").Trim())
            .Where(one => one.Length > 1 && !Generic.IsMatch(one)).Distinct().Take(MostServices).ToArray();
    }
    static string Short(string text, int most) { return ProcessText.TruncateSafe(Regex.Replace((text ?? "").Trim(), @"\s+", " "), most, "…"); }

    /// Whether `text` is a plain yes to a leader whose words (`asked`) ask to go online.
    internal static bool SaidYes(string text, string asked) {
        return Yes.IsMatch((text ?? "").Trim())
            && Regex.Split(asked ?? "", "[。；\\n]").Any(line => AskedToGo.IsMatch(line) && !Regex.IsMatch(line, "未|没有|尚"));
    }

    /// The grant after the owner's words: a new one, null where it was taken back, or `had` itself where they say
    /// nothing of it. `projects`: those the task is at work in; `allowed`: those it may go to; `named(words)`: the
    /// projects words name; `asked`: what the leader waits to hear about.
    public static LiveGrant Update(LiveGrant had, string text, string[] projects, string[] allowed, Func<string, string[]> named, string asked = "", bool relayed = false) {
        var heard = Hear(text, relayed, words => named(words).Length > 0);
        if (!heard.Yes && !heard.No && asked.Length > 0 && SaidYes(text, asked)) {
            heard = new Heard { Yes = true, Quote = Short(text, 40) + "（答复领队的上线请求）", Actions = Releasing.IsMatch(asked) ? AllActions : Standard };
            heard.Clauses.Add(asked);
        }
        if (heard.No) return null;
        if (had != null) had = had.Without(heard.Apart.SelectMany(named).ToArray(), heard.Denied);
        if (!heard.Yes) return had;
        var kept = new HashSet<string>(heard.KeptOut.SelectMany(named));
        var told = heard.Clauses.SelectMany(named).Distinct().Where(p => !kept.Contains(p)).ToArray();
        if (told.Length > 0 && !told.Intersect(allowed).Any()) return had;
        var where = (told.Length > 0 ? told : projects).Where(p => allowed.Contains(p) && !kept.Contains(p)).ToArray();
        if (where.Length == 0 && (projects.Length > 0 || told.Length > 0)) return had;
        var services = heard.Services; var actions = heard.Actions;
        if (had != null) {
            where = had.Projects.Union(where).ToArray();
            if (services.Length == 0 && had.Services.Length > 0 && !heard.Every) services = had.Services.Union(heard.Also).Take(MostServices).ToArray();
            actions = AllActions.Where(a => heard.Actions.Contains(a) || had.Actions.Contains(a)).ToArray();
        }
        return new LiveGrant { Projects = where, Services = services, Actions = actions, Quote = heard.Quote, At = Now() };
    }
    /// The grant less some projects and actions: itself where it has none of them, null where nothing is left.
    LiveGrant Without(string[] projects, ICollection<string> actions) {
        if (!Projects.Intersect(projects).Any() && !Actions.Intersect(actions).Any()) return this;
        var less = new LiveGrant { Projects = Projects.Except(projects).ToArray(), Services = Services, Actions = Actions.Except(actions).ToArray(), Quote = Quote, At = Now() };
        return less.Actions.Length == 0 || less.Projects.Length == 0 && Projects.Length > 0 ? null : less;
    }
    static long Now() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalMilliseconds; }
    /// The grant for the project its task was to make, now that it is there.
    internal LiveGrant For(string project) {
        return new LiveGrant { Projects = new[] { project }, Services = Services, Actions = Actions, Quote = Quote, At = At };
    }

    /// As it is kept and as the phone is shown it.
    public Dictionary<string, object> Shown() {
        return new Dictionary<string, object> { { "projects", Projects }, { "services", Services }, { "actions", Actions }, { "quote", Quote }, { "at", At } };
    }
    /// A grant as it was kept; null for anything that is not one.
    public static LiveGrant Read(object kept) {
        var map = kept as Dictionary<string, object>;
        object quote, at; long when;
        if (map == null || !map.TryGetValue("quote", out quote) || !(quote is string) || ((string)quote).Length == 0) return null;
        Func<string, string[]> many = key => { object raw; map.TryGetValue(key, out raw); return raw is IList ? ((IList)raw).OfType<string>().Where(s => s.Length > 0).ToArray() : new string[0]; };
        var actions = AllActions.Intersect(many("actions")).ToArray();
        if (actions.Length == 0 || !map.TryGetValue("at", out at) || !(at is int || at is long) || !Int64.TryParse(Convert.ToString(at, CultureInfo.InvariantCulture), out when)) return null;
        return new LiveGrant { Projects = many("projects"), Services = many("services").Take(MostServices).ToArray(), Actions = actions, Quote = Short((string)quote, QuoteChars + 40), At = when };
    }

    // ---- what may be done
    /// What a task is to do online, as its giver said it.
    public sealed class Work {
        public string Service = ""; public string[] Actions = new string[0];
        /// How its last check stood (`Check`): checked, done, refused, failed; "" before one. And why it was refused.
        public string State = "", Reason = "";
        public Dictionary<string, object> Shown() {
            var shown = new Dictionary<string, object> { { "service", Service }, { "actions", Actions } };
            if (State.Length > 0) shown["state"] = State;
            if (Reason.Length > 0) shown["reason"] = Reason;
            return shown;
        }
    }
    /// The `live` of a task as the AI wrote it; null, and `wrong`, where it is none.
    public static Work Asked(object raw, out string wrong) {
        var map = raw as IDictionary<string, object>;
        object service = null, actions = null;
        wrong = "";
        if (map != null) { map.TryGetValue("service", out service); map.TryGetValue("actions", out actions); }
        if (map == null || map.Keys.Except(new[] { "service", "actions" }).Any() || service != null && !(service is string)) { wrong = "live 需写明 service 和 actions"; return null; }
        var list = actions as IList;
        if (actions != null && (list == null || list.Cast<object>().Any(a => !(a is string)))) { wrong = "live.actions 需为数组，可填 " + String.Join("、", AllActions); return null; }
        return new Work { Service = Short((string)service, 80), Actions = list == null || list.Count == 0 ? Standard : list.Cast<string>().Distinct().Take(10).ToArray() };
    }
    /// A kept card's `live`, for a task that is registered again; null for none.
    internal static Work Kept(object raw) {
        var map = raw as Dictionary<string, object>;
        string wrong;
        return map == null ? null : Asked(map.Where(p => p.Key == "service" || p.Key == "actions").ToDictionary(p => p.Key, p => p.Value), out wrong);
    }
    static string WordsOf(IEnumerable<string> actions) { return String.Join("、", actions.Select(a => Labels.ContainsKey(a) ? Labels[a] : a)); }

    /// Why this may not be done online, naming what is missing; "" where it may.
    public static string Refusal(LiveGrant grant, string project, string service, string[] actions, bool readOnly = false) {
        if (readOnly) return "缺少授权：这项工作是只读的，不能做线上操作，请由派工方或非只读的成员执行。";
        if (grant == null)
            return "缺少授权：用户还没有授权「" + (String.IsNullOrEmpty(project) ? "本任务" : project) + "」的线上操作。本地修改和检查照常做，需要上线时写明项目、服务和操作，请用户回复“可以上线”。";
        if (String.IsNullOrEmpty(project) || grant.Projects.Length == 0) return "缺少授权：任务还没有确定项目，授权无法对应到线上服务。请先确定项目。";
        if (!grant.Projects.Contains(project)) return "缺少授权：用户只授权了「" + String.Join("、", grant.Projects) + "」的线上操作，不含「" + project + "」。";
        if (String.IsNullOrEmpty(service)) return "缺少目标服务：请在 service 写明要操作的线上服务。";
        if (grant.Services.Length > 0 && !grant.Services.Any(one => Same(service, one)))
            return "缺少授权：用户把线上操作限定在「" + String.Join("、", grant.Services) + "」，不含「" + service + "」。";
        foreach (string one in actions) {
            if (!AllActions.Contains(one)) return "缺少授权：「" + Short(one, 40) + "」不在上线授权的范围内，须由用户单独确认。";
            if (!grant.Actions.Contains(one)) return "缺少授权：用户没有授权「" + Labels[one] + "」，已授权的是" + WordsOf(grant.Actions) + "。";
        }
        return "";
    }
    static bool Same(string a, string b) {
        a = Regex.Replace(a, @"\s", ""); b = Regex.Replace(b, @"\s", "");
        return a.IndexOf(b, StringComparison.OrdinalIgnoreCase) >= 0 || b.IndexOf(a, StringComparison.OrdinalIgnoreCase) >= 0;
    }

    public sealed class Verdict { public bool Allowed; public string Words = "", State = ""; public Work Work; }
    static readonly Regex Sha = new Regex(@"\A(?:[0-9a-f]{64}|absent)\z");
    /// One look at a change online, before it (`stage` "before") and after ("after"). What was found is told by the AI;
    /// whether it suffices is decided here.
    public static Verdict Check(LiveGrant grant, string project, IDictionary<string, object> args, bool readOnly = false) {
        Func<string, string> word = key => { object value; return args.TryGetValue(key, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture).Trim() : ""; };
        string stage = word("stage"), note = Short(word("note"), 300), wrong;
        if (stage != "before" && stage != "after") return new Verdict { Words = "stage 只能是 before（改动前）或 after（改动后）" };
        var work = Asked(args.Where(p => (p.Key == "service" || p.Key == "actions") && p.Value != null).ToDictionary(p => p.Key, p => p.Value), out wrong);
        if (work == null) return new Verdict { Words = wrong.Replace("live.", "").Replace("live ", "") };
        Func<string, string, Verdict> no = (words, state) => new Verdict { Words = words, State = state, Work = work };
        if (stage == "after") {
            // (also where the grant was taken back meanwhile: what was changed still has to be seen to)
            if (word("health") == "passed") return new Verdict { Allowed = true, State = "done", Work = work, Words = "已记录「" + work.Service + "」的健康检查通过。请在结果里写明真实验证的证据和回滚点。" };
            if (word("health") == "failed") return no("健康检查失败：" + (note.Length > 0 ? note : "没有写明哪一项") + "。请立即按回滚点恢复「" + work.Service + "」并复查，不要继续改动其他服务。", "failed");
            return no("缺少健康检查结果：请先检查受影响的服务，再填 health=passed 或 failed。", "");
        }
        string why = Refusal(grant, project, work.Service, work.Actions, readOnly);
        if (why.Length > 0) return no(why, "refused");
        if (word("preflight") != "passed")
            return no(word("preflight") == "failed" ? "预检未通过：" + (note.Length > 0 ? note : "没有写明哪一项") + "。修好后重新预检。"
                : "缺少预检结果：请先完成项目 runbook 要求的核查，再填 preflight=passed 或 failed。", "refused");
        if (work.Actions.Contains("modify")) {
            if (word("backup").Length == 0 || word("rollback").Length == 0)
                return no("缺少" + (word("backup").Length == 0 ? "备份" : "回滚办法") + "：修改线上文件前先做唯一备份并写明回滚办法。", "refused");
            object raw; args.TryGetValue("files", out raw);
            var files = raw as IList;
            if (files == null || files.Count == 0 || files.Count > MostFiles)
                return no("缺少哈希核对：请在 files 列出要改的线上文件（1 至 " + MostFiles + " 个），每个写明 path、expected_sha256（改前基线）和 actual_sha256（线上现状）。", "refused");
            foreach (object one in files) {
                var file = one as IDictionary<string, object>;
                Func<string, string> part = key => { object value; return file != null && file.TryGetValue(key, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture).Trim() : ""; };
                string path = Short(part("path"), 120), expected = part("expected_sha256").ToLowerInvariant(), actual = part("actual_sha256").ToLowerInvariant();
                if (path.Length == 0 || !Sha.IsMatch(expected) || !Sha.IsMatch(actual))
                    return no("哈希无效：「" + (path.Length > 0 ? path : "未写路径") + "」需要完整的 64 位 SHA-256，线上还没有的文件填 absent。", "refused");
                if (expected != actual)
                    return no("哈希不一致：「" + path + "」改前基线为 " + expected.Substring(0, Math.Min(12, expected.Length)) + "，线上为 " + actual.Substring(0, Math.Min(12, actual.Length)) + "。线上文件与基线不同，请先比对差异，不要覆盖。", "refused");
            }
        }
        return new Verdict { Allowed = true, State = "checked", Work = work, Words = "可以执行：「" + project + "」的「" + work.Service + "」，" + WordsOf(work.Actions)
            + "。在这个范围内直接做，不用再请用户确认。完成后用 stage=after 交回健康检查结果。" };
    }

    // ---- what the AIs are told (the same words as agent-linux/live_grant.py)
    static string Scope(LiveGrant g, string[] projects) {
        return "项目：" + (projects.Length > 0 ? String.Join("、", projects) : "待新建的项目") + "；服务：" + (g.Services.Length > 0 ? String.Join("、", g.Services) : "本任务涉及的服务") + "；可执行：" + WordsOf(g.Actions);
    }
    /// The line the task's record keeps of it.
    public string Record() { return "线上授权：" + Scope(this, Projects) + "（依据：" + Quote + "）"; }
    const string Runbook = "\n- 按项目 runbook 执行：先备份并核对线上文件与改前基线的哈希，只重启受影响的服务，完成后做健康检查和真实验证，失败按回滚点恢复。";
    const string Checks = "改动前后各用一次 live_check（stage=before、after）。";
    const string Limits = "\n- 仍须用户单独确认：其他项目或服务、删除或覆盖数据、花钱。凭据只通过项目既定的工具读取，不回显。"
        + "\n- 不能执行时写明具体原因：缺少授权、预检未通过、哈希不一致或健康检查失败，并附上对应的项目、文件或输出。";
    /// For the AI that leads a task or writes alone (`leads` false: it gives no work out and has no live_check), with its
    /// first words and whenever the grant changed.
    public static string Guide(LiveGrant g, bool leads = true) {
        if (g == null) return "\n\n【线上授权】用户还没有授权线上操作。本地修改、测试和只读核对照常做。需要修改线上文件、重启线上服务或发布时先停下，"
            + "写明项目、服务和操作，请用户回复“可以上线”。推送只在用户写明时做。" + (leads ? "派工时也要传达这一条。" : "");
        return "\n\n【线上授权】用户已授权本次协作做线上操作，原话：" + g.Quote + "\n- " + Scope(g, g.Projects) + "。"
            + "\n- 核查通过就直接执行，不再请用户确认发布。" + (leads ? "成员继承这份授权，派线上工作时在 live 写明服务和操作。" : "") + Runbook + (leads ? Checks : "") + Limits;
    }
    public const string Withdrawn = "\n\n【线上授权】用户已收回线上授权。不要再开始新的线上操作；正在进行的先恢复到可用状态，再说明停在哪一步。";
    /// For a member that may change files: what it may do online.
    public static string Member(LiveGrant g, string project, Work asked) {
        if (g == null || !g.Projects.Contains(project))
            return "\n\n【线上授权】这项子任务不含线上操作。本地修改、测试和只读核对照常做。确实需要上线时不要自行操作，在结果里写“缺少授权：”和项目、服务、操作。";
        return "\n\n【线上授权】用户已授权所在协作做线上操作，你继承这份授权。用户原话：" + g.Quote + "\n- " + Scope(g, new[] { project }) + "。\n- "
            + (asked != null ? "这项子任务负责「" + asked.Service + "」：" + WordsOf(asked.Actions) + "，核查通过就直接执行，不再请求确认。"
                : "派工方要求上线或真实联调时，在此范围内直接执行，不再请求确认；没有要求时不要自行上线。") + Runbook + Checks + Limits;
    }
}
}
