import { useEffect, useState } from 'preact/hooks';
import { fetchTeamModels, opId, workAction } from '../runtime/api';
import { isChatTool, type Thread } from '../runtime/threads';
import { formatExactTime, formatRelativeTime } from '../runtime/time';
import { formatNextDue, formatTimingRule, timingItem, type Timing } from '../runtime/timing';
import { autoProjectLabel, autoRobotProjects, projectsOf, robotWords, toolBadgeStyle, toolLabel, toolMeta, toolPolicy, type DeviceInfo, type RobotDraft, type RobotEntry, type RobotRun, type ToolModelOption } from '../runtime/types';
import { Dialog } from './Dialog';
import { MarkdownView } from './MarkdownView';
import { AutonomyPicker, ProjectPicker, ProjectTags } from './NewThread';
import { PagedGrid } from './PagedGrid';
import { SelectPopover } from './SelectPopover';
import { TimingFields, beginTiming, timingProblem } from './TimingFields';

export const atWork = (r: RobotEntry) => r.state !== 'idle';

const draftOf = (r: RobotDraft, v2: boolean): RobotDraft => ({
  id: r.id, name: r.name, tool: r.tool, model: r.model, effort: r.effort, text: r.text, read: r.read, quiet: r.quiet, keep: r.keep, crew: r.crew,
  // what the computer has found by itself is not a choice of its owner's
  ...(r.auto_dir ? { dir: '', auto_dir: true } : { dir: r.dir, ...(r.dirs?.length ? { dirs: r.dirs } : {}) }),
  ...(v2 ? { check: r.read ? '' : r.check?.trim(), failover: r.failover, autonomy: r.autonomy } : {}),
});
// Where `dirs` is left out the computer keeps the earlier projects, so going back to one is told there too.
const itemOf = (r: RobotDraft, timing: Timing, features: string[]) => {
  const { dir, dirs, auto_dir, ...rest } = draftOf(r, features.includes('robots-v2'));
  return {
    ...rest, ...(auto_dir ? { auto_dir } : { dir, ...(dirs ? { dirs } : {}), ...(autoRobotProjects(features) ? { auto_dir: false } : {}) }),
    name: r.name.trim() || robotWords.title(r.text), text: r.text.trim(), crew: r.read ? [] : r.crew.filter((tool) => tool !== r.tool), ...timingItem(timing),
  };
};
/** `robots-v2` alone is also said by computers that keep one project only and would drop the others. */
export const manyProjects = (features: string[]) => features.includes('robots-v2') && features.includes('teams-multi-dir');
const chatTools = (device: DeviceInfo | null) =>
  (device?.tools || []).filter((tool) => isChatTool(tool, device?.features || []) && toolPolicy.visible(device, tool));

interface Props {
  robots: RobotEntry[];
  device: DeviceInfo | null;
  threads: Thread[];
  online: boolean;
  loading: boolean;
  failed: boolean;
  now: number;
  count: number | string;
  reload: () => Promise<void>;
  onOpen: (t: Thread) => void;
  onToast?: (text: string, bad?: boolean) => void;
  onChanged?: () => void;
}

/** 自动任务: standing work one AI does by itself at its time, in conversations it begins (docs/PROTOCOL.md, `robots`). */
export function Robots({ robots, device, threads, online, loading, failed, now, count, reload, onOpen, onToast, onChanged }: Props) {
  const [editing, setEditing] = useState<{ robot: RobotEntry | null } | null>(null);
  const [reading, setReading] = useState<RobotEntry | null>(null);
  const [busy, setBusy] = useState('');
  const ready = chatTools(device).length > 0 && (device?.workspaces || []).length > 0;
  const working = robots.some(atWork);
  const v2 = !!device?.features?.includes('robots-v2');

  // while one is at work, how it goes is asked for often enough to be told when it is done
  useEffect(() => {
    if (!online || !working) return;
    const timer = window.setInterval(() => void reload(), 5000);
    return () => window.clearInterval(timer);
  }, [online, working, reload]);

  const change = async (r: RobotEntry, action: string, payload: Record<string, unknown>, done: string) => {
    if (busy) return;
    setBusy(r.id);
    try {
      await workAction(action, payload);
      await reload();
      onChanged?.();
      onToast?.(done);
    } catch (err: any) {
      onToast?.(err?.message || '操作失败', true);
    } finally {
      setBusy('');
    }
  };
  const flip = (r: RobotEntry) =>
    !r.on && r.kind === 'once' && !((r.at || 0) > Date.now())
      ? setEditing({ robot: r })
      : void change(r, 'robot_set', { item: itemOf(r, { ...r, on: !r.on }, device?.features || []) }, r.on ? '已停用自动任务' : '已启用自动任务');
  const threadOf = (run: RobotRun | null) =>
    run ? threads.find((t) => (run.terminal && t.terminal?.id === run.terminal) || (run.session && t.session === run.session)) : undefined;

  const card = (r: RobotEntry) => {
    const meta = toolMeta(r.tool);
    const run = r.last;
    const thread = threadOf(run);
    const state = r.state === 'confirm' ? ['st-bad', '等你确认'] : atWork(r) ? ['st-busy', '执行中'] : r.on && r.next ? ['st-open', `下次 ${formatNextDue(r.next, now)}`] : ['st-idle', '已停用'];
    return (
      <div key={r.id} class={`auto-card${r.on || atWork(r) ? '' : ' is-muted'}${r.state === 'confirm' ? ' acc-confirm' : ''}`}>
        <div class="hc-head">
          <span class="tool-mark hc-mark" style={toolBadgeStyle(r.tool)} title={meta.label}>{meta.mono}</span>
          <span class="hc-title" title={r.name}>{r.name}</span>
          {v2 && !r.read && r.check && <span class="check-tag">带预检</span>}
          <span class={`hc-status ${state[0]}`}>
            <span class={`hc-dot${atWork(r) ? ' pulse' : ''}`} aria-hidden="true" />
            {online ? state[1] : '待同步'}
          </span>
        </div>
        <p class="hc-body" title={r.text}>{r.text}</p>
        <div class="hc-foot">
          <span class="hc-where">
            <ProjectTags dirs={projectsOf(r)} auto={r.auto_dir} />
            <span>{formatTimingRule(r)}</span>
            {r.crew.length > 0 && (
              <span class="team-tools-inline" title={`可指挥 ${r.crew.map(toolLabel).join('、')}`}>
                {r.crew.map((tool) => <span key={tool} class="tool-mark tiny" style={toolBadgeStyle(tool)}>{toolMeta(tool).mono}</span>)}
              </span>
            )}
            {run && run.state !== 'running' && (
              <>
                <span class="hc-sep">·</span>
                <span class={run.state === 'failed' ? 'auto-bad' : run.state === 'done' ? 'auto-ok' : ''} title={robotWords.line(run)}>
                  {robotWords.states[run.state]} ({formatRelativeTime(run.ended || run.at, now)})
                </span>
              </>
            )}
          </span>
          <span class="auto-card-acts">
            {atWork(r) ? (
              <button type="button" class="link-btn danger-link" disabled={!online || !!busy} onClick={() => change(r, 'robot_stop', { robot: r.id }, '已停止')}>停止</button>
            ) : (
              <button type="button" class="link-btn" disabled={!online || !!busy} onClick={() => change(r, 'robot_run', { robot: r.id }, '已开始执行')}>立即执行</button>
            )}
            {thread && <button type="button" class="link-btn" onClick={() => onOpen(thread)}>打开对话</button>}
            <button type="button" class="link-btn" disabled={!online} onClick={() => setReading(r)}>记录</button>
            <button type="button" class="link-btn" disabled={!online || !!busy} onClick={() => flip(r)}>{r.on ? '停用' : '启用'}</button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => setEditing({ robot: r })}>编辑</button>
          </span>
        </div>
      </div>
    );
  };

  return (
    <section class="home-sec">
      <div class="home-sec-head">
        <h2>自动任务</h2>
        <span class="sec-count">{count}</span>
        <button type="button" class="link-btn sec-act" disabled={!online || loading} onClick={() => void reload()}>{loading ? '刷新中…' : '刷新'}</button>
        <button type="button" class="btn quiet small" disabled={!online || !ready} onClick={() => setEditing({ robot: null })}>新建自动任务</button>
      </div>
      {robots.length > 0 ? (
        <PagedGrid key="robots" className="auto-grid" items={robots} render={card} />
      ) : !online || failed || loading ? null : (
        <div class="home-empty-card">
          <span>还没有自动任务。定好时间，AI 自动做事，还能指挥其他 AI。</span>
          <button type="button" class="link-btn" disabled={!ready} onClick={() => setEditing({ robot: null })}>新建第一个自动任务</button>
        </div>
      )}
      {editing && (
        <RobotDialog
          device={device}
          editing={editing.robot}
          onClose={() => setEditing(null)}
          onSaved={(done) => {
            setEditing(null);
            void reload();
            onToast?.(done);
          }}
        />
      )}
      {reading && (
        <RunsDialog robot={robots.find((r) => r.id === reading.id) || reading} threadOf={threadOf} onOpen={onOpen} onClose={() => setReading(null)} />
      )}
    </section>
  );
}

/** What came of a robot's runs, each with its whole answer. */
function RunsDialog({ robot, threadOf, onOpen, onClose }: { robot: RobotEntry; threadOf: (run: RobotRun) => Thread | undefined; onOpen: (t: Thread) => void; onClose: () => void }) {
  const [runs, setRuns] = useState<RobotRun[] | null>(null);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    let alive = true;
    workAction<{ runs: RobotRun[] }>('robot_runs', { robot: robot.id })
      .then((got) => { if (alive) { setRuns(got.runs || []); setProblem(''); } })
      .catch((err) => { if (alive) setProblem(err?.message || '读取失败'); });
    return () => { alive = false; };
  }, [robot.id, robot.runs, robot.state]);

  return (
    <Dialog title={`${robot.name} · 执行记录`} wide onClose={onClose} foot={<button type="button" class="btn quiet" onClick={onClose}>关闭</button>}>
      {problem && <div class="banner bad">{problem}</div>}
      {!runs && !problem && <div class="banner">正在读取…</div>}
      {runs?.length === 0 && <div class="banner">还没有执行过。</div>}
      <div class="robot-runs">
        {(runs || []).map((run, index) => {
          const thread = threadOf(run);
          return (
            <details key={run.at} class="robot-run" open={index === 0 && !!run.result}>
              <summary>
                <span class={run.state === 'failed' ? 'auto-bad' : run.state === 'done' ? 'auto-ok' : ''}>{robotWords.states[run.state]}</span>
                <span class="robot-run-note">{run.state === 'quiet' || run.state === 'stopped' || run.state === 'running' ? '' : run.note}</span>
                <span class="robot-run-at">
                  {formatExactTime(run.at)}{run.trigger === 'hand' ? ' · 手动' : ''}{run.times > 1 ? ` · 共 ${run.times} 次` : ''}
                </span>
              </summary>
              {run.result && <MarkdownView text={run.result} />}
              {thread && <button type="button" class="link-btn" onClick={() => onOpen(thread)}>打开对话</button>}
            </details>
          );
        })}
      </div>
    </Dialog>
  );
}

/** To make a robot or change one. */
export function RobotDialog({ device, editing, initial, onSaved, onClose }: {
  device: DeviceInfo | null;
  editing: RobotEntry | null;
  initial?: Partial<Pick<RobotDraft, 'dir' | 'dirs' | 'auto_dir' | 'text' | 'autonomy'>>;
  onSaved: (done: string) => void;
  onClose: () => void;
}) {
  const features = device?.features || [];
  const v2 = features.includes('robots-v2');
  const multi = manyProjects(features);
  const canAuto = autoRobotProjects(features);
  const workspaces = device?.workspaces || [];
  const offered = chatTools(device);
  const tools = editing && !offered.includes(editing.tool) ? [editing.tool, ...offered] : offered;
  const [robot, setRobot] = useState<RobotDraft>(() =>
    editing ? draftOf(editing, v2) : {
      id: opId(), name: '', tool: offered[0] || '', model: '', effort: '',
      ...(canAuto && !initial?.dir ? { dir: '', auto_dir: true } : { dir: initial?.dir || workspaces[0] || '', dirs: multi ? initial?.dirs || [initial?.dir || workspaces[0] || ''] : undefined }), text: initial?.text || '',
      read: false, quiet: false, keep: false, crew: [],
      ...(v2 ? { failover: true, autonomy: initial?.autonomy || 'auto' } : {}),
    },
  );
  const [timing, setTiming] = useState<Timing>(() => beginTiming(editing));
  const [catalog, setCatalog] = useState<Record<string, ToolModelOption[]>>({});
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [moreExamples, setMoreExamples] = useState(false);
  const [problem, setProblem] = useState('');

  const change = (part: Partial<RobotDraft>) => setRobot((r) => ({
    ...r, ...part, ...(part.read ? { crew: [], check: '' } : {}),
  }));

  useEffect(() => {
    if (!features.includes('teams-models') || !robot.tool) return;
    let alive = true;
    fetchTeamModels(false, toolPolicy.selected(device, robot.tool)).then((next) => { if (alive) setCatalog((old) => ({ ...old, ...next })); }).catch(() => {});
    return () => { alive = false; };
  }, [robot.tool]);

  const others = tools.filter((tool) => tool !== robot.tool);
  const examples = robotWords.examples.filter((one) => (!one.crew || others.length > 0) && (!one.precheck || v2));
  const models = catalog[robot.tool] || [];
  const model = models.find((m) => (robot.model ? m.id === robot.model : m.isDefault));
  const efforts = [...new Set([...(model?.efforts || []), ...(robot.effort ? [robot.effort] : [])])];
  const modelOptions = [{ value: '', label: '工具默认' }, ...models.map((m) => ({ value: m.id, label: m.label || m.id }))];
  if (robot.model && !models.some((m) => m.id === robot.model)) modelOptions.push({ value: robot.model, label: robot.model });
  const dirs = projectsOf(robot);

  const send = async (action: string, payload: Record<string, unknown>, done: string) => {
    setBusy(true);
    setProblem('');
    try {
      await workAction(action, payload);
      onSaved(done);
    } catch (err: any) {
      setProblem(err?.message || '没有完成，请重试');
      setBusy(false);
    }
  };
  const save = () => {
    const wrong = !robot.text.trim() ? '请写下要做的事' : !robot.dir && !robot.auto_dir ? '请选择项目' : timingProblem(timing);
    if (wrong) return setProblem(wrong);
    void send('robot_set', { item: itemOf(robot, timing, features) }, '自动任务已保存');
  };
  const remove = () => (confirming ? void send('robot_remove', { robot: robot.id }, '已删除自动任务') : setConfirming(true));

  return (
    <Dialog
      title={editing ? '编辑自动任务' : '新建自动任务'}
      wide
      onClose={onClose}
      foot={
        <>
          <p class="robot-whole" role="status">{robotWords.sentence({ ...draftOf(robot, v2), dir: robot.auto_dir ? '自动匹配的项目' : dirs.join('、') }, formatTimingRule(timing), toolLabel)}</p>
          {editing && (
            <button type="button" class="btn quiet danger-link" disabled={busy} onClick={remove}>{confirming ? '确认删除' : '删除'}</button>
          )}
          <button type="button" class="btn quiet" onClick={onClose}>取消</button>
          <button type="button" class="btn primary" disabled={busy} onClick={save}>{busy ? '正在保存…' : '保存'}</button>
        </>
      }
    >
      <div class="auto-form">
        {!editing && (
          <div class="robot-examples">
            {(moreExamples ? examples : examples.slice(0, 4)).map((one) => (
              <button key={one.name} type="button" class={`robot-example${robot.text === one.text ? ' on' : ''}`} aria-pressed={robot.text === one.text} onClick={() => change(robotWords.begin(robot, one, others))}>
                <strong>{one.name}</strong>
                <span>{one.hint}</span>
              </button>
            ))}
            {examples.length > 4 && (
              <button type="button" class="link-btn" aria-expanded={moreExamples} onClick={() => setMoreExamples(!moreExamples)}>
                {moreExamples ? '收起模板' : '更多模板'}
              </button>
            )}
          </div>
        )}
        <label class="field">
          <span>要做的事</span>
          <textarea rows={4} maxLength={4000} placeholder="例如：检查昨天的改动，把问题列出来" value={robot.text} onInput={(e) => change({ text: (e.target as HTMLTextAreaElement).value })} />
        </label>
        <div class="field">
          <span>谁来做</span>
          <div class="day-chips">
            {tools.map((tool) => (
              <button key={tool} type="button" class={`chip${tool === robot.tool ? ' on' : ''}`} aria-pressed={tool === robot.tool} title={toolPolicy.summary(device, tool) || undefined} onClick={() => setRobot((r) => robotWords.chosen(r, tool))}>
                {toolLabel(tool)}
              </button>
            ))}
          </div>
        </div>
        <div class="new-line">
          <div class="new-field">
            <span>项目</span>
            <ProjectPicker multi={multi} auto={canAuto ? autoProjectLabel(robot.text, workspaces) : undefined} value={dirs} projects={workspaces}
              onChange={(next) => change({ dir: next[0] || '', dirs: multi ? next : undefined, auto_dir: canAuto && !next.length })} />
          </div>
          {models.length > 0 && (
            <div class="new-field">
              <span>模型</span>
              <SelectPopover label="模型" value={robot.model} options={modelOptions} onChange={(id) => change({ model: id, effort: '' })} />
            </div>
          )}
          {efforts.length > 0 && (
            <div class="new-field">
              <span>思考深度</span>
              <SelectPopover label="思考深度" value={robot.effort} options={[{ value: '', label: '工具默认' }, ...efforts.map((e) => ({ value: e, label: `思考 ${e}` }))]} onChange={(effort) => change({ effort })} />
            </div>
          )}
        </div>
        {others.length > 0 && !robot.read && (
          <div class="field">
            <span>可以指挥</span>
            <div class="day-chips">
              {others.map((tool) => {
                const chosen = robot.crew.includes(tool);
                return (
                  <button key={tool} type="button" class={`chip${chosen ? ' on' : ''}`} aria-pressed={chosen} onClick={() => change({ crew: chosen ? robot.crew.filter((one) => one !== tool) : [...robot.crew, tool] })}>
                    {toolLabel(tool)}
                  </button>
                );
              })}
            </div>
          </div>
        )}
        <TimingFields timing={timing} days={features.includes('schedule-days')} onChange={setTiming} />
        {v2 && (
          <>
            <label class="field">
              <span>条件预检命令（选填）{robot.read && ' · 只读任务不执行命令'}</span>
              <input type="text" maxLength={400} disabled={robot.read} value={robot.check || ''}
                placeholder="例如：git diff --quiet && exit 1 || exit 0（返回 0 才唤醒 AI）"
                onInput={(e) => change({ check: e.currentTarget.value })} />
            </label>
            <div class="new-field">
              <span>自治档位</span>
              <AutonomyPicker value={robot.autonomy || 'auto'} onChange={(autonomy) => change({ autonomy })} />
            </div>
          </>
        )}
        <div class="robot-ways">
          {v2 && <label class="check"><input type="checkbox" checked={robot.failover !== false} onChange={(e) => change({ failover: e.currentTarget.checked })} /><span>额度用尽自动换 AI</span></label>}
          <label class="check"><input type="checkbox" checked={robot.read} onChange={(e) => change({ read: e.currentTarget.checked })} /><span>只看，不改文件</span></label>
          <label class="check"><input type="checkbox" checked={robot.quiet} onChange={() => change({ quiet: !robot.quiet })} /><span>有新情况才提醒我</span></label>
          <label class="check"><input type="checkbox" checked={robot.keep} onChange={() => change({ keep: !robot.keep })} /><span>每次接着同一段对话</span></label>
          <label class="check"><input type="checkbox" checked={timing.on} onChange={() => setTiming((t) => ({ ...t, on: !t.on }))} /><span>启用</span></label>
        </div>
        <label class="field">
          <span>名称</span>
          <input type="text" maxLength={40} placeholder={robotWords.title(robot.text)} value={robot.name} onInput={(e) => change({ name: (e.target as HTMLInputElement).value })} />
        </label>
        {problem && <div class="banner bad" role="alert">{problem}</div>}
      </div>
    </Dialog>
  );
}
