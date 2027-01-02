import { useRef, useState } from 'preact/hooks';
import '../../../web/ui/promotion.js';
import { opId, terminalOp, workAction } from '../runtime/api';
import { chatOutbox } from '../runtime/chatOutbox';
import { promotionBlock, teamToolsFor, type Thread } from '../runtime/threads';
import { toolPolicy, toolLabel, type DeviceInfo } from '../runtime/types';
import { consoleDraftStore } from '../runtime/uiPrimitives';
import { Dialog } from './Dialog';
import { ToolChips } from './NewThread';

declare global {
  interface Window {
    RemotePromotion: {
      goals: Record<string, string>;
      resume(start: typeof terminalOp, source: { session: string; tool: string; dir: string }): Promise<string>;
    };
  }
}

const modes = { panel: '会审', review: '写审', lead: '分工' };
type Mode = keyof typeof modes;

interface Props {
  from: Thread;
  device: DeviceInfo | null;
  onClose(): void;
  onStarted(id: string): void;
}

export function PromoteDialog({ from, device, onClose, onStarted }: Props) {
  const { goals, resume } = window.RemotePromotion;
  const tools = teamToolsFor(device);
  const others = tools.filter(t => t !== from.tool);
  const automatic = others.filter(t => toolPolicy.automatic(device, t));
  const panel = device?.features?.includes('teams-panel');
  const [mode, setMode] = useState<Mode>(panel ? 'panel' : 'review');
  const [reviewers, setReviewers] = useState([...others, from.tool].filter(t => toolPolicy.automatic(device, t)).slice(0, 2));
  const [reviewer, setReviewer] = useState(automatic[0] || '');
  const [members, setMembers] = useState(automatic.slice(0, 2));
  const [rounds, setRounds] = useState(3);
  const [goal, setGoal] = useState(goals['接着完善']);
  const [draft] = useState(() => consoleDraftStore.get(`rcli-draft:${from.key}`)?.trim());
  const [taskId] = useState(opId);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const terminal = useRef(from.runtime === 'chat' ? from.terminal?.id : '');
  const selected = mode === 'panel' ? reviewers : mode === 'review' ? [reviewer] : members;
  const block = promotionBlock(from, device) ||
    (from.needs === 'confirm' ? '请先回到原对话处理确认请求' :
      from.busy || (from.terminal && chatOutbox.hasWaiting(from.terminal.id)) ? '可先设置 Agent，等本轮和排队消息完成后再开始' :
      mode === 'panel' && !panel ? '当前电脑不支持会审' :
      mode === 'review' && !reviewer ? '请选择审查工具' :
      selected.some(t => !tools.includes(t)) ? '所选工具已不可用，请重新选择' :
      mode === 'panel' && reviewers.length < 2 ? '请选择 2 至 3 个审查工具' :
      mode === 'lead' && !members.length ? '请选择至少一个执行成员' : '');

  const pick = (tool: string) => {
    if (mode === 'review') return setReviewer(tool);
    const next = selected.includes(tool) ? selected.filter(t => t !== tool) : [...selected, tool];
    if (next.length > 3) return setProblem('最多选择 3 个工具，请先取消一项');
    setProblem('');
    if (mode === 'panel') setReviewers(next);
    else setMembers(next);
  };
  const start = async () => {
    if (busy || block || !goal.trim()) return;
    setBusy(true);
    setProblem('');
    try {
      // Only resume on confirmation. If team creation fails, retry on that same live chat.
      if (!terminal.current) {
        terminal.current = from.runtime === 'chat' ? from.terminal?.id :
          await resume(terminalOp, { session: from.session, tool: from.tool, dir: from.project });
      }
      if (!terminal.current) throw new Error('未找到原对话，请重新打开');
      const item = {
        id: taskId, mode, goal: goal.trim(), dir: from.project, from_terminal: terminal.current,
        tools: [from.tool, ...selected], ...(mode === 'lead' ? {} : { rounds }),
      };
      const result = await workAction<{ team: { id: string } }>('team_start', { item });
      onStarted(result.team.id);
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  };

  return <Dialog title="转为 Agent" wide onClose={() => { if (!busy) onClose(); }} foot={<>
    <span class="grow" />
    <button type="button" class="btn quiet" disabled={busy} onClick={onClose}>取消</button>
    <button type="button" class="btn primary" disabled={busy || !!block || !goal.trim()} onClick={start}>
      {busy ? '正在启动…' : `开始${modes[mode]}`}
    </button>
  </>}>
    <div class="promote-source"><strong>{from.title}</strong>
      <span>{from.project} · {toolLabel(from.tool)} {from.runtime === 'idle' ? '将恢复原对话并' : '保留原对话，继续'}
        担任{mode === 'lead' ? '领队' : '主笔'}</span>
    </div>
    <fieldset class="team-plan promote-plan" disabled={busy}>
      <div class="seg" aria-label="Agent 方式">
        {(Object.keys(modes) as Mode[]).filter(m => m !== 'panel' || panel).map(m =>
          <button type="button" class={mode === m ? 'on' : ''} aria-pressed={mode === m}
            onClick={() => { setMode(m); setProblem(''); }}>{modes[m]}</button>)}
      </div>
      <span class="team-mode-hint">{mode === 'panel'
        ? '各自只读审查同一份材料，主笔汇总并按授权修改，改后自动复审。同名工具会另开审查对话。'
        : mode === 'review' ? '原对话先写，另一位 AI 只读审查，再交回原对话修改。' : '原对话拆分任务，分派给成员并汇总成果。'}</span>
      <div class="team-row">
        <span class="team-k">{mode === 'lead' ? '执行成员' : '只读审查'}</span>
        <ToolChips device={device} tools={mode === 'panel' ? tools : others} on={selected} pick={pick} />
        {mode !== 'lead' && <>
          <span class="team-k">最多轮数</span>
          <div class="seg">{[1, 2, 3, 5, 10].map(n =>
            <button type="button" class={rounds === n ? 'on' : ''} aria-pressed={rounds === n} onClick={() => setRounds(n)}>{n} 轮</button>)}</div>
        </>}
      </div>
    </fieldset>
    <div class="promote-goals">
      {Object.entries(goals).map(([label, text]) => <button type="button" class="btn quiet small" disabled={busy}
        aria-pressed={goal === text} onClick={() => setGoal(text)}>{label}</button>)}
      {draft && draft.length <= 4000 && <button type="button" class="link-btn" disabled={busy} onClick={() => setGoal(draft)}>使用输入框草稿</button>}
    </div>
    <label class="field">共同要求
      <textarea class="promote-goal" rows={5} maxLength={4000} value={goal} disabled={busy}
        onInput={e => setGoal(e.currentTarget.value)} />
    </label>
    <span class="team-mode-hint">电脑会从可读取的对话记录提取背景摘要。可在要求中写明稿件路径和本轮重点。每个成员单独消耗额度。</span>
    {(block || problem) && <div class="banner" role="alert">{block || problem}</div>}
  </Dialog>;
}
