"""What the owner of a collaboration allowed to be done online (agent-windows/LiveGrant.cs, the same rules and words).

The grant is read from the owner's own words only: the goal, what they add to the task, and a short yes to a leader
that asked. It says where it holds (`projects`, `services`; no services: those the task is about), what may be done
(`actions`) and the words it rests on (`quote`). It is kept with the team, so that it outlives a restart and a new
leader, and is passed on to the members in its projects. It never widens what a conversation may do on this computer:
read-only stays read-only, and money, deleting data and other projects still need the owner.

`tests/live_grant_cases.json` holds the sentences both programs have to read alike."""
import re
import time

ACTIONS = ("backup", "modify", "restart", "verify", "release")
LABELS = {"backup": "备份", "modify": "修改线上文件", "restart": "重启受影响的服务", "verify": "真实验证", "release": "发布版本（含流程所需的推送）"}
STANDARD = ("backup", "modify", "restart", "verify")
QUOTE_CHARS, MOST_SERVICES, MOST_FILES = 160, 12, 60

# ---- the owner's words
# what follows the word makes it a thing that is talked about ("发布说明", "上线后的问题"), not something to do
_THING = (r"(?!\s*(?:之?前|以前|之?后的|以后|后[^，]{0,8}(?:问题|报错|失败|异常|反馈)|时|的|说明|日志|流程|脚本|授权|权限|失败|问题|页|记录|按钮|状态|方案|计划|文档"
          r"|指南|工具|功能|包|清单|检查|准备|配置|命令|链接|证书|任务|历史|通知|提示|规则|局|小红书|笔记|文章|帖|公告|语义|确认))")
_DEPLOY = r"(?:上线|部署|发布|发版)" + _THING
_ONLINE = (r"(?:(?:改|修改|更新|替换|覆盖|动|操作|调试|重启|联调|测试|验证)(?:一下|到|好)?\s*(?:线上|生产环境|生产服|服务器|正式环境)"
           r"|(?:线上|生产环境|真实环境|正式环境|服务器上?)(?:进行|做|直接)?(?:联调|测试|验证|修改|改|操作|更新|重启|调试)|真实联调)")
_OPS = r"(?:" + _DEPLOY + "|" + _ONLINE + ")"
_ALLOW = r"(?:可以|允许|授权|同意|批准|准许|许可|放心|直接|就行|即可|没问题)"
_I = re.IGNORECASE
_SPOKEN_OF = re.compile(r"```[\s\S]*?```|`[^`\n]*`|“[^”]*”|「[^」]*」|『[^』]*』|\"[^\"\n]{1,200}\"|^\s*>.*$", re.MULTILINE)
_OTHERS = re.compile(r"用户|成员|领队|客户")
_QUESTION = re.compile(r"吗|是否|能否|可否|能不能|可不可以|行不行|要不要|为什么|为何|怎么|如何|什么时候|哪些|[呢么]\s*\Z")
_ASK_FIRST = re.compile(r"(?:先|等|待|需要?|让|找|由|经过?)\s*我.{0,4}(?:确认|同意|批准|点头|看)|问我|前.{0,8}(?:告诉|通知)我")
_NO_NEED = re.compile(r"(?:不用|无需|不必|不需要?|别|不要).{0,4}(?:问|确认|经过?我|等我)")
_REPORTED = re.compile(r"(?:说|提示|回复|认为|觉得|显示).{0,8}(?:不能|不可|没有|未)")
_IF_NOT = re.compile(r"(?:没|未|不)(?:有)?(?:通过|核查|检查|测试|验证|确认|备份|跑完|修好|改好)|(?:通过|核查|检查|测试|验证|备份|修复|修好|完成|确认)[^，]{0,6}(?:之前|以前|前)"
                     r"|(?:失败|有问题|不一致|报错)|不(?:上线|部署|发布|发版)[^，]*(?:就|没法|无法)")
_DENY = re.compile(r"(?:不要|不能|不可以?|不得|不许|不准|不允许|别|勿|禁止|停止|取消|撤回|撤销|收回|暂停|暂缓|暂不|先不|无需|不用|不必)[^，]{0,10}?"
                   r"(?:上线|部署|发布|发版|推送|线上|服务器|生产环境|重启|授权|联调)|不再?(?:上线|部署|发布|发版|推送)"
                   r"|\b(?:do not|don['’]t|never)\b.{0,20}\b(?:deploy|release|publish|ship|push|production)\b", _I)
_FEATURE = re.compile(r"(?:支持|实现|设计|做个?|提供|加上?|增加|新增|添加)(?:了)?(?!完|好|后)[^，]{0,8}(?:直接|一键|自动|可以|允许)[^，]{0,6}(?:上线|部署|发布|发版)")
_ABOUT_GRANT = re.compile(r"(?:未|没有?|缺少|不)(?:得到|经过?|获得?|被)?(?:允许|授权|同意|批准|许可)")
_NOUN_GRANT = re.compile(r"授权(?!\s*(?:你们?|这次|本次|本任务|给|代理|AI|进行|执行|直接|上线|部署|发布|发版|改|修改|重启|线上|真实))")
_MAY = re.compile(_ALLOW + r"[^，]{0,24}?" + _OPS + "|" + _OPS + r"[^，]{0,8}?(?:就行|即可|就可以|可以|没问题)")
_THEN = re.compile(r"(?:通过|无误|没问题|(?:改|修|做|测|弄|修复|核查|检查|验证|测试|更新|优化|处理|完)(?:好|完)了?|完|好了|后|然后|再|最后|并且?|就|即|直接|一并|一起|马上|立即|请|帮我|给我)"
                   r"\s*(?:再|就|直接|自动|一起|一并|可以|去)*\s*" + _DEPLOY)
_FIRST = re.compile(r"\A\s*(?:上线|发版|部署到|发布(?:上线|正式版|新版|版本|\s*v?\d))" + _THING)
_ENGLISH = re.compile(r"\b(?:you (?:can|may)|go ahead and|feel free to|then|and|please)\s+(?:deploy|release|publish|go live|ship)\b(?!\s+(?:script|button|guide|notes?|page|key|process)s?\b)"
                      r"|\b(?:deploy|release|publish|go live|ship)\b.{0,24}\b(?:if|once|when|after)\b.{0,40}\b(?:pass(?:es|ed)?|ok|green|good|done)\b", _I)
_RELEASE = re.compile(r"发布|发版|新版本|推送|release|publish|push", _I)
_ONLY = re.compile(r"(?:(?:只|仅限?|只限)(?:允许|可以?|能|许|准)?(?:上线|部署|发布|重启|(?:改|动|更新|操作)线上的?)|仅限|只限)\s*([^，。；！!;,\n]{2,40})")
_GENERIC = re.compile(r"\A(?:线上|文件|代码|配置|服务器?|这次|本次|改动|的|修改|更新)*\Z")
_LOOK_ONLY = re.compile(r"只看|只读|参考|不动|别动|不要动|不碰|别碰")
_ALSO = re.compile(r"([^，。；！!;,\n]{2,20}?)也(?:可以|能|一起|一并)?(?:直接)?(?:上线|部署|发布|重启)")
_YES = re.compile(r"\A(?:同意|确认|批准|可以|继续|允许|好|好的|行|按计划|按原计划|yes|ok)(?:的|了|吧)?(?:上线|发布|部署|发送|发出|执行|继续|跟进)?[。！!.\s]*\Z", _I)
_ASKED = re.compile(r"(?:确认|同意|授权|批准|是否|可以|允许|回复)[^。\n]{0,40}(?:上线|部署|发布|发版|线上)|(?:上线|部署|发布|发版|线上)[^。\n]{0,30}(?:确认|同意|授权|批准|吗|[?？])")


def hear(text, relayed=False):
    """What the owner's words say of working online: {"quote", "services", "actions", "clauses"} where they allow it,
    False where they forbid it or take it back, None where they say nothing of it."""
    return _listen(text, relayed)[0]


def _listen(text, relayed=False, names=None):
    """(what `hear` returns, the words that forbid it for the projects they name alone, the actions not to be done
    anywhere): the last two narrow a grant. `relayed`: another AI wrote the words down and the owner allowed that very
    text, so that "用户已授权" in it is the owner's own. `names(words)`: whether they name a project."""
    text = _SPOKEN_OF.sub(" ", text or "")
    if relayed:
        text = re.sub(r"用户(?:已经?|刚刚?|刚才)?(?:明确)?(?=授权|允许|同意|批准|确认)", "", text)
    text = re.sub(r"(但是?|不过|只是)", r"，\1", text)
    found, forbidden, actions, denied, kept_out, apart = None, False, set(), set(), [], []
    for sentence in re.findall(r"[^。！!；;？?\n]+[。！!；;？?\n]?", text):
        asks = sentence[-1:] in "?？"
        for clause in re.split(r"[，,]", sentence.strip("。！!；;？?\n")):
            if not clause.strip():
                continue
            if _LOOK_ONLY.search(clause):
                kept_out.append(clause)
            if asks or _QUESTION.search(clause) or _OTHERS.search(clause) or _REPORTED.search(clause):
                continue
            if _ASK_FIRST.search(clause) and not _NO_NEED.search(clause):
                found, forbidden = None, forbidden or bool(re.search("上线|部署|发布|发版|线上", text))
                continue
            no = _DENY.search(clause)
            if no:
                if _IF_NOT.search(clause):
                    continue
                said = no.group()
                if "重启" in said:
                    denied.add("restart")
                elif re.search("推送|发版|push", said, _I) or re.search("发布[^，]{0,4}(?:版|[vV]?\\d)", clause) or found and re.search("发布|release", said, _I):
                    denied.add("release")
                elif names and names(clause):
                    kept_out.append(clause)
                    apart.append(clause)
                else:
                    found, forbidden = None, True
                continue
            if _FEATURE.search(clause) or _ABOUT_GRANT.search(clause):
                continue
            plain = _NOUN_GRANT.sub(" ", clause)
            if not (_MAY.search(plain) or _THEN.search(plain) or _FIRST.search(plain) or _ENGLISH.search(plain)):
                continue
            actions |= set(STANDARD) | ({"release"} if _RELEASE.search(clause) else set())
            found = found or {"quote": "", "clauses": []}
            forbidden = False
            found["clauses"].append(clause)
            found["quote"] = _short(sentence.strip(), QUOTE_CHARS)
    if found is None:
        return False if forbidden else None, apart, denied
    only = _ONLY.search(text)
    services = _names(only.group(1)) if only else []
    found.update(services=services, actions=[one for one in ACTIONS if one in actions - denied], kept_out=kept_out,
                 also=[one for found_ in _ALSO.finditer(text) for one in _names(found_.group(1))], every=bool(re.search("全部|所有", found["quote"])))
    return found, apart, denied


def _names(text):
    text = re.sub(r"(?:就行|即可|就可以|的线上文件|这[两三几]?个|服务)\s*\Z", "", text.strip())
    parts = [re.sub(r"\A(?:这次|本次|线上的?|的)|(?:服务|就行|即可)\Z", "", one.strip()).strip() for one in re.split(r"[、/]|以及|和|及|与|跟", text)]
    return [one for one in dict.fromkeys(parts) if len(one) > 1 and not _GENERIC.match(one)][:MOST_SERVICES]


def _short(text, most):
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1] + "…"


def said_yes(text, asked):
    """Whether `text` is a plain yes to a leader whose words (`asked`) ask to go online."""
    return bool(_YES.match((text or "").strip())) and any(
        _ASKED.search(line) and not re.search("未|没有|尚", line) for line in re.split(r"[。；\n]", asked or ""))


def update(had, text, projects, allowed=None, named=None, asked="", relayed=False):
    """The grant after the owner's words: a new one, None where it was taken back, or `had` itself where they say
    nothing of it. `projects`: those the task is at work in; `allowed`: those it may go to (the same where not given);
    `named(words)`: the projects words name."""
    named, allowed = named or (lambda words: []), list(projects if allowed is None else allowed)
    heard, apart, denied = _listen(text, relayed, named)
    if heard is None and asked and said_yes(text, asked):
        heard = {"quote": _short(text.strip(), 40) + "（答复领队的上线请求）", "clauses": [asked], "services": [], "actions": list(STANDARD) + (["release"] if _RELEASE.search(asked) else []),
                 "kept_out": [], "also": [], "every": False}
    if heard is False:
        return None
    had = _without(had, {one for words in apart for one in named(words)}, denied)
    if heard is None:
        return had
    out = {one for words in heard["kept_out"] for one in named(words)}
    told = [one for one in dict.fromkeys(one for words in heard["clauses"] for one in named(words)) if one not in out]
    if told and not set(told) & set(allowed):
        return had
    where = [one for one in (told or projects) if one in allowed and one not in out]
    if not where and (projects or told):
        return had
    services, actions = heard["services"], heard["actions"]
    if had:
        where = list(dict.fromkeys(had["projects"] + where))
        if not services and had["services"] and not heard["every"]:
            services = list(dict.fromkeys(had["services"] + heard["also"]))[:MOST_SERVICES]
        actions = [one for one in ACTIONS if one in actions or one in had["actions"]]
    return {"projects": where, "services": services, "actions": actions, "quote": heard["quote"], "at": int(time.time() * 1000)}


def _without(had, projects, actions):
    """A grant less some projects and actions: itself where it has none of them, None where nothing is left."""
    if not had or not (projects & set(had["projects"]) or actions & set(had["actions"])):
        return had
    less = dict(had, projects=[one for one in had["projects"] if one not in projects], actions=[one for one in had["actions"] if one not in actions], at=int(time.time() * 1000))
    return less if less["actions"] and (less["projects"] or not had["projects"]) else None


def read(kept):
    """A grant as it was kept; None for anything that is not one."""
    if not isinstance(kept, dict) or not isinstance(kept.get("quote"), str) or not kept["quote"]:
        return None
    many = lambda key: [one for one in kept.get(key) or [] if isinstance(one, str) and one] if isinstance(kept.get(key), list) else []
    actions = [one for one in ACTIONS if one in many("actions")]
    if not actions or type(kept.get("at")) is not int:
        return None
    return {"projects": many("projects"), "services": many("services")[:MOST_SERVICES], "actions": actions, "quote": kept["quote"][:QUOTE_CHARS + 40], "at": kept["at"]}


# ---- what may be done
def words_of(actions):
    return "、".join(LABELS.get(one, one) for one in actions)


def refusal(grant, project, service, actions, read_only=False):
    """Why this may not be done online, naming what is missing; "" where it may."""
    if read_only:
        return "缺少授权：这项工作是只读的，不能做线上操作，请由派工方或非只读的成员执行。"
    if not grant:
        return "缺少授权：用户还没有授权「%s」的线上操作。本地修改和检查照常做，需要上线时写明项目、服务和操作，请用户回复“可以上线”。" % (project or "本任务")
    if not project or not grant["projects"]:
        return "缺少授权：任务还没有确定项目，授权无法对应到线上服务。请先确定项目。"
    if project not in grant["projects"]:
        return "缺少授权：用户只授权了「%s」的线上操作，不含「%s」。" % ("、".join(grant["projects"]), project)
    if not service:
        return "缺少目标服务：请在 service 写明要操作的线上服务。"
    if grant["services"] and not any(_same(service, one) for one in grant["services"]):
        return "缺少授权：用户把线上操作限定在「%s」，不含「%s」。" % ("、".join(grant["services"]), service)
    for one in actions:
        if one not in ACTIONS:
            return "缺少授权：「%s」不在上线授权的范围内，须由用户单独确认。" % _short(one, 40)
        if one not in grant["actions"]:
            return "缺少授权：用户没有授权「%s」，已授权的是%s。" % (LABELS[one], words_of(grant["actions"]))
    return ""


def _same(a, b):
    a, b = (re.sub(r"\s", "", one).lower() for one in (a, b))
    return a in b or b in a


def asked_for(raw):
    """The `live` of a task as the AI wrote it: ({"service", "actions"}, "") or (None, why not)."""
    if not isinstance(raw, dict) or set(raw) - {"service", "actions"} or not isinstance(raw.get("service", ""), str):
        return None, "live 需写明 service 和 actions"
    actions = raw.get("actions")
    if actions is not None and (not isinstance(actions, list) or not all(isinstance(one, str) for one in actions)):
        return None, "live.actions 需为数组，可填 " + "、".join(ACTIONS)
    return {"service": _short(raw.get("service", ""), 80), "actions": list(dict.fromkeys(actions or STANDARD))[:10]}, ""


def kept(card):
    """A kept card's `live`, for a task that is registered again; None for none."""
    return asked_for({key: card[key] for key in ("service", "actions") if key in card})[0] if isinstance(card, dict) else None


_SHA = re.compile(r"\A[0-9a-f]{64}\Z")


def check(grant, project, args, read_only=False):
    """One look at a change online, before it (`stage` "before") and after ("after"): (whether it may go on, the words
    for the AI, how it stands for the card). What was found is told by the AI; whether it suffices is decided here."""
    word = lambda key: str(args.get(key) or "").strip()
    stage, service, note = word("stage"), _short(word("service"), 80), _short(word("note"), 300)
    if stage not in ("before", "after"):
        return False, "stage 只能是 before（改动前）或 after（改动后）", ""
    asked, wrong = asked_for({key: args[key] for key in ("service", "actions") if args.get(key) is not None})
    if wrong:
        return False, wrong.replace("live.", "").replace("live ", ""), ""
    if stage == "after":
        # (also where the grant was taken back meanwhile: what was changed still has to be seen to)
        if word("health") == "passed":
            return True, "已记录「%s」的健康检查通过。请在结果里写明真实验证的证据和回滚点。" % service, "done"
        if word("health") == "failed":
            return False, "健康检查失败：%s。请立即按回滚点恢复「%s」并复查，不要继续改动其他服务。" % (note or "没有写明哪一项", service), "failed"
        return False, "缺少健康检查结果：请先检查受影响的服务，再填 health=passed 或 failed。", ""
    why = refusal(grant, project, service, asked["actions"], read_only)
    if why:
        return False, why, "refused"
    if word("preflight") != "passed":
        return False, ("预检未通过：%s。修好后重新预检。" % (note or "没有写明哪一项") if word("preflight") == "failed" else
                       "缺少预检结果：请先完成项目 runbook 要求的核查，再填 preflight=passed 或 failed。"), "refused"
    if "modify" in asked["actions"]:
        if not word("backup") or not word("rollback"):
            return False, "缺少%s：修改线上文件前先做唯一备份并写明回滚办法。" % ("备份" if not word("backup") else "回滚办法"), "refused"
        files = args.get("files")
        if not isinstance(files, list) or not files or len(files) > MOST_FILES:
            return False, "缺少哈希核对：请在 files 列出要改的线上文件（1 至 %d 个），每个写明 path、expected_sha256（改前基线）和 actual_sha256（线上现状）。" % MOST_FILES, "refused"
        for one in files:
            path, expected, actual = (str(one.get(key) or "").strip() if isinstance(one, dict) else "" for key in ("path", "expected_sha256", "actual_sha256"))
            expected, actual = expected.lower(), actual.lower()
            if not path or not all(_SHA.match(sha) or sha == "absent" for sha in (expected, actual)):
                return False, "哈希无效：「%s」需要完整的 64 位 SHA-256，线上还没有的文件填 absent。" % (_short(path, 120) or "未写路径"), "refused"
            if expected != actual:
                return False, "哈希不一致：「%s」改前基线为 %s，线上为 %s。线上文件与基线不同，请先比对差异，不要覆盖。" % (_short(path, 120), expected[:12], actual[:12]), "refused"
    return True, "可以执行：「%s」的「%s」，%s。在这个范围内直接做，不用再请用户确认。完成后用 stage=after 交回健康检查结果。" % (
        project, service, words_of(asked["actions"])), "checked"


# ---- what the AIs are told (the same words as agent-windows/LiveGrant.cs)
def scope(grant):
    return "项目：%s；服务：%s；可执行：%s" % ("、".join(grant["projects"]) or "待新建的项目", "、".join(grant["services"]) or "本任务涉及的服务", words_of(grant["actions"]))


def record(grant):
    """The line the task's record keeps of it."""
    return "线上授权：" + scope(grant) + "（依据：" + grant["quote"] + "）"


_RUNBOOK = ("\n- 按项目 runbook 执行：先备份并核对线上文件与改前基线的哈希，只重启受影响的服务，完成后做健康检查和真实验证，失败按回滚点恢复。")
_CHECKS = "改动前后各用一次 live_check（stage=before、after）。"
_LIMITS = ("\n- 仍须用户单独确认：其他项目或服务、删除或覆盖数据、花钱。凭据只通过项目既定的工具读取，不回显。"
           "\n- 不能执行时写明具体原因：缺少授权、预检未通过、哈希不一致或健康检查失败，并附上对应的项目、文件或输出。")


def guide(grant, leads=True):
    """For the AI that leads a task or writes alone (`leads` False: it gives no work out and has no live_check), with
    its first words and whenever the grant changed."""
    if not grant:
        return ("\n\n【线上授权】用户还没有授权线上操作。本地修改、测试和只读核对照常做。需要修改线上文件、重启线上服务或发布时先停下，"
                "写明项目、服务和操作，请用户回复“可以上线”。推送只在用户写明时做。" + ("派工时也要传达这一条。" if leads else ""))
    return ("\n\n【线上授权】用户已授权本次协作做线上操作，原话：" + grant["quote"] + "\n- " + scope(grant) + "。"
            "\n- 核查通过就直接执行，不再请用户确认发布。" + ("成员继承这份授权，派线上工作时在 live 写明服务和操作。" if leads else "")
            + _RUNBOOK + (_CHECKS if leads else "") + _LIMITS)


WITHDRAWN = ("\n\n【线上授权】用户已收回线上授权。不要再开始新的线上操作；正在进行的先恢复到可用状态，再说明停在哪一步。")


def member(grant, project, asked=None):
    """For a member that may change files: what it may do online."""
    if not grant or project not in grant["projects"]:
        return "\n\n【线上授权】这项子任务不含线上操作。本地修改、测试和只读核对照常做。确实需要上线时不要自行操作，在结果里写“缺少授权：”和项目、服务、操作。"
    work = "这项子任务负责「%s」：%s，核查通过就直接执行，不再请求确认。" % (asked["service"], words_of(asked["actions"])) if asked else \
        "派工方要求上线或真实联调时，在此范围内直接执行，不再请求确认；没有要求时不要自行上线。"
    return ("\n\n【线上授权】用户已授权所在协作做线上操作，你继承这份授权。用户原话：" + grant["quote"] + "\n- " + scope(dict(grant, projects=[project])) + "。\n- " + work + _RUNBOOK + _CHECKS + _LIMITS)
