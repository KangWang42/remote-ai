import { useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { opId, terminalOp, workAction } from '../runtime/api';
import { say } from '../runtime/actions';
import { followAddress, followUp } from '../runtime/followUp';
import { canSay, isChatTool, teamToolsFor, type ThreadModel } from '../runtime/threads';
import { autoProjectLabel, autoProjects, autoRobotProjects, autonomyLabels, projectFields, projectsOf, toolPolicy, toolLabel,
  type Autonomy, type DeviceInfo, type TeamCardEntry } from '../runtime/types';
import { Dialog } from './Dialog';
import { leadPlan, PROJECT_UNAVAILABLE, ProjectPicker, supplement, useTeamStart, type NewThreadDraft } from './NewThread';
import { manyProjects, RobotDialog, robotItem } from './Robots';
import { TimingFields, beginTiming, timingProblem } from './TimingFields';
import { useWork } from './WorkProvider';

const templates = [
  { name: '全局跟进', mode: 'lead', autonomy: 'auto', prefix: '查看本机所有正在进行的对话和任务进展，汇总卡点并帮我接着推进。重点：' },
  { name: '多项目并行', mode: 'lead', autonomy: 'auto', prefix: '同时跟进多个项目，按项目拆分推进并分别汇总结果：\n' },
  { name: '多线开发', mode: 'lead', autonomy: 'auto', prefix: '请并行开发以下功能，补齐测试并汇总改动、证据、回滚点和未验证项。\n' },
  { name: '文档审查', mode: 'lead', autonomy: 'semi', prefix: '请分别审查内容、证据和表述，列出原文位置与修改建议，等我确认后再改。\n' },
  { name: '好价巡检', mode: 'robot', autonomy: 'auto', prefix: '请定时巡检以下目标，发现好价或状态变化时附来源和时间提醒我。\n' },
] as const;

/** Keep failed drafts and uncertain operation ids between openings. */
export function QuickDispatch({ device, model, online, dialog, onOpenTeam, onStarted, onSaved, onMore }: {
  dialog: { open: boolean; project?: string; fallback?: string; close: () => void };
  onMore: (seed: Partial<NewThreadDraft>) => void;
  device: DeviceInfo;
  model: ThreadModel;
  online: boolean;
  onOpenTeam: (card: TeamCardEntry) => void;
  onStarted: (terminal: string) => void;
  onSaved: (message: string) => void;
}) {
  const { reload, candidates } = useWork();
  const [picked, setPicked] = useState<string[]>();
  const [pinned, setPinned] = useState('');
  const [selected, setSelected] = useState('');
  const [leader, setLeader] = useState('');
  const chatAttempt = useRef<{ payload: string; id: string }>();
  const robotId = useRef('');
  const [timing, setTiming] = useState(() => beginTiming());
  const [scheduled, setScheduled] = useState(false);
  const [alone, setAlone] = useState(false);
  const [autonomy, setAutonomy] = useState<Autonomy>('auto');
  const [text, setText] = useState('');
  const { startTeam, duplicate, setDuplicate } = useTeamStart(text, device);
  const [busy, setBusy] = useState(false);
  const [aboutChoice, setAboutChoice] = useState<string>();
  const [problem, setProblem] = useState('');
  const [scheduling, setScheduling] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  const features = device.features || [];
  const chats = (device.tools || []).filter((t) => isChatTool(t, features) && toolPolicy.visible(device, t));
  const available = teamToolsFor(device);
  const chosenLeader = available.includes(leader) ? leader : '';
  const teamTools = [
    ...(chosenLeader ? [chosenLeader] : []),
    ...available.filter((t) => t !== chosenLeader && toolPolicy.automatic(device, t)),
  ];
  const canLead = features.includes('teams') && teamTools.length >= (features.includes('teams-roster') ? 1 : 2);
  const canSchedule = features.includes('robots') && chats.length > 0;
  const single = !scheduled && (alone || !canLead);
  const showAutonomy = !single && features.includes(scheduled ? 'robots-v2' : 'teams-autonomy');
  const tool = chats.includes(selected) ? selected : chats.find((t) => toolPolicy.automatic(device, t)) || '';

  const projects = device.workspaces || [];
  const preferred = dialog.project || dialog.fallback || '';
  const fallback = projects.includes(preferred) ? preferred : projects[0] || '';
  const multi = !single && (scheduled ? manyProjects(features) : features.includes('teams-multi-dir'));
  const canAuto = !single && (scheduled ? autoRobotProjects(features) : autoProjects(features));
  const auto = canAuto && !picked?.length;
  const standing = pinned || fallback;
  const chosen = auto ? [] : picked ?? (standing ? [standing] : []);
  const dirs = multi ? chosen : chosen.slice(0, 1);
  const projectMissing = dirs.some((dir) => !projects.includes(dir));
  const address = !scheduled ? followAddress(text) : null;
  const goal = text.trim();
  const match = useMemo(() => !scheduled && !address && goal && !duplicate ? RemoteWork.about(goal, candidates.filter(item => {
    const projects = item.team ? projectsOf(item.team) : [item.project];
    return !dirs.length || !projects.length || projects.some(d => !d || dirs.includes(d));
  })) : null, [scheduled, !!address, goal, candidates, duplicate, dirs.join('\n')]);
  const matched = match?.items?.[0];
  const matchItem = match?.kind === 'same' ? matched : match?.kind === 'follow' ? match.items.find(i => i.key === aboutChoice) : undefined;
  const existing = duplicate || matchItem;
  const idle = !online || (!projects.length && !dirs.length);
  const blocked = !online ? '电脑离线' : address ? '' : idle ? '请先添加项目文件夹' : !dirs.length && !auto ? '请选择项目'
    : single && !chats.length ? '没有可用的对话工具' : scheduled && !canSchedule ? '当前电脑不支持自动任务' : '';
  const needsFollowChoice = !!match && match.kind === 'follow' && !matchItem && aboutChoice !== 'new';
  const disabled = busy || !!blocked || needsFollowChoice || (!goal && !single) || (!address && (projectMissing || (single && !tool)));
  const error = !address && projectMissing ? PROJECT_UNAVAILABLE : problem;
  useLayoutEffect(() => {
    if (!dialog.open) return;
    if (dialog.project) setPicked([dialog.project]);
    else if (!goal) { setPicked(undefined); setPinned(''); }
    setProblem('');
  }, [dialog.open, dialog.project]);
  useLayoutEffect(() => { setDuplicate(undefined); setAboutChoice(undefined); }, [scheduled, alone, leader, dirs.join('\n')]);
  useLayoutEffect(() => {
    if (!auto && !picked && !pinned && fallback && text) setPinned(fallback);
    if (projectMissing && scheduling) setScheduling(false);
  }, [text, auto, picked, pinned, fallback, projectMissing, scheduling]);
  useLayoutEffect(() => {
    if (dialog.open && !scheduling) input.current?.focus();
  }, [dialog.open, scheduling]);
  if (!dialog.open) return text ? <span hidden data-console-idle={busy ? 'busy' : 'keep'} /> : null;

  const finish = () => {
    setText('');
    setAboutChoice(undefined);
    setSelected('');
    chatAttempt.current = undefined;
    setPicked(undefined);
    setPinned('');
    setLeader('');
    setAlone(false);
    setScheduled(false);
    setScheduling(false);
    setAutonomy('auto');
    setTiming(beginTiming());
    robotId.current = '';
    dialog.close();
  };
  const robot = () => ({ id: robotId.current ||= opId(), name: '', dir: '', ...projectFields(dirs, auto), text: goal,
    tool: chosenLeader || tool, model: '', effort: '', read: false, quiet: false, keep: false, crew: [],
    ...(showAutonomy ? { autonomy, failover: true } : {}) });
  const submit = async (separate = false, target = matchItem) => {
    if (disabled || scheduling) return;
    setProblem('');
    setBusy(true);
    try {
      if (scheduled) {
        const wrong = timingProblem(timing);
        if (wrong) throw new Error(wrong);
        await workAction('robot_set', { item: robotItem(robot(), timing, features) });
        finish();
        void reload();
        onSaved('自动任务已保存');
      } else if (address || ((duplicate || target) && !separate)) {
        if (address) await followUp(address, model, device);
        else if (duplicate) await supplement(duplicate.id, goal);
        else if (target?.thread) {
          const ability = canSay(target.thread);
          if (!ability.ok || (target.thread.runtime === 'idle' && !target.thread.session)) throw new Error(ability.why || '请打开原对话');
          await say(target.thread, goal);
        } else if (target?.team) await supplement(target.team.id, goal);
        finish();
        void reload();
        onSaved('已送达');
      } else if (single) {
        const payload = JSON.stringify([dirs[0], tool, goal]);
        if (chatAttempt.current?.payload !== payload) chatAttempt.current = { payload, id: opId() };
        const { terminal } = await terminalOp({ id: chatAttempt.current.id, action: 'start', history: false, form: 'chat', dir: dirs[0], tool, text: goal });
        finish();
        onStarted(terminal);
      } else {
        const team = await startTeam({ mode: 'lead', goal, ...projectFields(dirs, auto), ...leadPlan(features, teamTools.slice(0, 4), true, autonomy) }, separate);
        if (!team) return;
        finish();
        onOpenTeam(team);
      }
    } catch (err: any) {
      setProblem(err?.message || '没有派出，请重试');
    } finally {
      setBusy(false);
    }
  };
  const fill = (template: (typeof templates)[number]) => {
    const old = templates.find((item) => text.startsWith(item.prefix));
    const next = template.prefix + text.slice(old?.prefix.length || 0);
    if (next.length > 4000) return setProblem('添加模板后超过 4000 字，请精简任务内容');
    setProblem('');
    setText(next);
    setScheduled(scheduled || template.mode === 'robot');
    setAutonomy(template.autonomy);
    input.current?.focus();
  };

  if (scheduling && !projectMissing) return <RobotDialog device={device} editing={null} initial={robot()} initialTiming={timing}
    onClose={() => setScheduling(false)} onSaved={(message) => { finish(); void reload(); onSaved(message); }} />;
  const more = () => {
    onMore({ ...(text && { text, together: !single, leader: chosenLeader, autonomy, ...(single && { tool }) }),
      ...(picked?.length && { dirs, dir: dirs[0], autoDir: false }) });
    finish();
  };
  return <Dialog title="新任务" wide onClose={dialog.close}>
    <section class="quick-dispatch" aria-label="新任务" data-console-idle={busy ? 'busy' : text ? 'keep' : undefined}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
          e.preventDefault();
          void submit();
        }
      }}>
      <div class="dispatch-card">
        <textarea ref={input} rows={4} maxLength={4000} aria-label="任务内容" disabled={busy || idle}
          placeholder="一句话说清要做什么" value={text} onInput={(e) => {
            setText(e.currentTarget.value);
            setAboutChoice(undefined);
            setProblem('');
          }} />
        {match?.kind === 'follow' ? <div class="work-match work-match-options" role="group" aria-label="补充到原任务">
          <span>这是说哪一件？</span>
          {match.items.map(item => <button type="button" class="btn quiet" key={item.key} aria-pressed={aboutChoice === item.key}
            onClick={() => setAboutChoice(item.key)}>{[item.title, item.project || '自动选项目', item.status && RemoteWork.label(item.status)].filter(Boolean).join(' · ')}</button>)}
          <button type="button" class="btn quiet" aria-pressed={aboutChoice === 'new'} onClick={() => setAboutChoice('new')}>新建任务</button>
        </div> : (matched || duplicate) && <div class="work-match" role="status">
          好像在说「{duplicate?.title || matched?.title}」{(duplicate?.status || matched?.status) && `（${RemoteWork.label((duplicate?.status || matched?.status)!)}）`}
          {match?.kind === 'like' && <button type="button" class="link-btn" disabled={disabled} onClick={() => void submit(false, matched)}>补充到原任务</button>}
        </div>}
        {scheduled && <div class="auto-form"><TimingFields timing={timing} days={features.includes('schedule-days')} onChange={setTiming} /></div>}
        <fieldset class="dispatch-options" disabled={busy || idle}>
          <ProjectPicker multi={multi} auto={canAuto ? autoProjectLabel(text, projects) : undefined} value={dirs} projects={projects} disabled={busy || idle}
            onChange={(next) => { setPicked(canAuto && !next.length ? undefined : next); setProblem(''); }} />
          <select class="tool-select" aria-label="执行方式" value={single ? 'single' : chosenLeader} onChange={e => {
            setAlone(e.currentTarget.value === 'single');
            setLeader(e.currentTarget.value === 'single' ? '' : e.currentTarget.value);
          }}>
            <option value="" disabled={!scheduled && !canLead}>自动安排</option>
            <optgroup label="指定领队">{(scheduled ? chats : available).map(t => <option key={t} value={t}>{toolLabel(t)} 领队</option>)}</optgroup>
            {!scheduled && <option value="single">只开一个对话</option>}
          </select>
          {showAutonomy && (
            <select class="tool-select" aria-label="自治档位" value={autonomy} onChange={(e) => setAutonomy(e.currentTarget.value as Autonomy)}>
              {Object.entries(autonomyLabels).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
            </select>
          )}
          {single && (
            <select class="tool-select" aria-label="AI 工具" value={tool} onChange={(e) => setSelected(e.currentTarget.value)}>
              {!tool && <option value="">选择 AI</option>}
              {chats.map((t) => <option value={t} key={t}>{toolLabel(t)}</option>)}
            </select>
          )}
          {canSchedule && <select class="tool-select" aria-label="执行时间" value={scheduled ? 'later' : 'now'} onChange={e => setScheduled(e.currentTarget.value === 'later')}>
            <option value="now">现在</option><option value="later">定时</option>
          </select>}
          {(duplicate || match?.kind === 'same') && <button class="link-btn" disabled={disabled} onClick={() => void submit(true)}>仍然新建</button>}
          <button type="button" class="btn primary" title="Ctrl+Enter" disabled={disabled} onClick={() => void submit()}>
            {busy ? '发送中…' : existing ? '补充到原任务' : address ? '发送到原目标' : scheduled ? '保存' : '开始'}
          </button>
        </fieldset>
      </div>
      {error ? <span class="dispatch-note auto-bad" role="alert">{error}</span> : address ?
        <span class="dispatch-note" role="status">{address.kind === 'invalid' ? '请核对目标编号或标题引号' : `跟进「${address.value}」，沿用原项目和执行方式`}</span> : blocked ?
        <span class="dispatch-note" role="status">{blocked}</span> : null}
      <div class="dispatch-footer">
        <button type="button" class="link-btn dispatch-more" disabled={busy} onClick={more}>更多选项 ›</button>
        {scheduled && <button class="link-btn" disabled={busy || !!blocked || projectMissing} onClick={() => setScheduling(true)}>自动任务设置</button>}
        {(!goal || scheduled) && <div class="dispatch-templates" role="group" aria-label="常用模板">
          {templates.filter((t) => t.name !== '多项目并行' || features.includes('teams-multi-dir') || autoProjects(features)).map((t) => (
            <button type="button" class="dispatch-template" key={t.name} disabled={busy || idle || (t.mode === 'robot' && !canSchedule)}
              onClick={() => fill(t)}>{t.name}</button>
          ))}
        </div>}
      </div>
    </section>
  </Dialog>;
}
