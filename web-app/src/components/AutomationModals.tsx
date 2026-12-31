import { useState } from 'preact/hooks';
import { opId, workAction } from '../runtime/api';
import type { Thread } from '../runtime/threads';
import { timingItem, type Timing } from '../runtime/timing';
import { toolBadgeStyle, toolLabel, toolMeta, type ChainEntry, type ScheduleEntry } from '../runtime/types';
import { Dialog } from './Dialog';
import { SelectPopover } from './SelectPopover';
import { TimingFields, beginTiming, timingProblem } from './TimingFields';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Threads that support scheduled prompts and automated relay chains (Claude Code & Codex with UUID sessions). */
export function automatableThreads(threads: Thread[]): Thread[] {
  return threads.filter((t) => (t.tool === 'claude' || t.tool === 'codex') && UUID_RE.test(t.session || ''));
}

interface ScheduleDialogProps {
  threads: Thread[];
  features: string[];
  editing?: ScheduleEntry | null;
  onSaved: () => void;
  onClose: () => void;
}

/** Modal to create or edit a scheduled prompt (`work_schedule_set`) for a Claude Code or Codex conversation. */
export function ScheduleDialog({ threads, features, editing, onSaved, onClose }: ScheduleDialogProps) {
  const candidates = automatableThreads(threads);
  const supportsDays = features.includes('schedule-days');
  const [session, setSession] = useState(editing?.session || candidates[0]?.session || '');
  const [timing, setTiming] = useState<Timing>(() => beginTiming(editing));
  const [text, setText] = useState(editing?.text || '');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');

  const options = candidates.map((t) => ({
    value: t.session,
    label: t.title,
    sub: `${toolLabel(t.tool)}${t.project ? ` · ${t.project}` : ''}`,
    badge: toolMeta(t.tool).mono,
    badgeStyle: toolBadgeStyle(t.tool),
  }));
  if (editing?.session && !options.some((o) => o.value === editing.session)) {
    options.unshift({
      value: editing.session,
      label: editing.title || `${toolLabel(editing.tool)} 对话`,
      sub: `${toolLabel(editing.tool)} · 历史会话`,
      badge: toolMeta(editing.tool).mono,
      badgeStyle: toolBadgeStyle(editing.tool),
    });
  }

  const save = async () => {
    if (busy) return;
    const words = text.trim();
    if (!session) {
      setProblem('请先选择要提问的对话');
      return;
    }
    if (!words) {
      setProblem('请输入到点自动发送的提问内容');
      return;
    }
    const wrong = timingProblem(timing);
    if (wrong) {
      setProblem(wrong);
      return;
    }

    setBusy(true);
    setProblem('');
    try {
      await workAction('schedule_set', { item: { id: editing?.id || opId(), session, text: words, ...timingItem(timing) } });
      onSaved();
    } catch (err: any) {
      setProblem(err?.message || '保存定时提问失败');
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={editing ? '编辑定时提问' : '新建定时提问'}
      wide
      onClose={onClose}
      foot={
        <>
          <button type="button" class="btn quiet" onClick={onClose}>
            取消
          </button>
          <button type="button" class="btn primary" disabled={busy || options.length === 0} onClick={save}>
            {busy ? '正在保存…' : '保存'}
          </button>
        </>
      }
    >
      {options.length === 0 ? (
        <div class="banner">暂无可定时的 Claude Code 或 Codex 对话，请先发起一段对话后再创建定时提问。</div>
      ) : (
        <div class="auto-form">
          <div class="field">
            <span>目标对话</span>
            <SelectPopover label="目标对话" value={session} options={options} onChange={setSession} />
          </div>

          <TimingFields timing={timing} days={supportsDays} onChange={setTiming} />

          <label class="field">
            <span>到点发送的内容</span>
            <textarea
              rows={4}
              placeholder="例如：检查今天的新增改动并生成简明日报"
              value={text}
              onInput={(e) => setText((e.target as HTMLTextAreaElement).value)}
            />
          </label>

          <label class="check">
            <input type="checkbox" checked={timing.on} onChange={() => setTiming((t) => ({ ...t, on: !t.on }))} />
            <span>保存后立即启用</span>
          </label>

          {problem && <div class="banner bad">{problem}</div>}
        </div>
      )}
    </Dialog>
  );
}

interface ChainDialogProps {
  threads: Thread[];
  editing?: ChainEntry | null;
  onSaved: () => void;
  onClose: () => void;
}

/** Modal to create or edit a conversation handoff chain (`work_chain_set`). */
export function ChainDialog({ threads, editing, onSaved, onClose }: ChainDialogProps) {
  const candidates = automatableThreads(threads);
  const [from, setFrom] = useState(editing?.from || candidates[0]?.session || '');
  const [to, setTo] = useState(editing?.to || candidates[1]?.session || candidates[0]?.session || '');
  const [rounds, setRounds] = useState(String(editing?.rounds || 3));
  const [text, setText] = useState(editing?.text || '');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');

  const options = candidates.map((t) => ({
    value: t.session,
    label: t.title,
    sub: `${toolLabel(t.tool)}${t.project ? ` · ${t.project}` : ''}`,
    badge: toolMeta(t.tool).mono,
    badgeStyle: toolBadgeStyle(t.tool),
  }));
  if (editing?.from && !options.some((o) => o.value === editing.from)) {
    options.unshift({
      value: editing.from,
      label: editing.from_title || `${toolLabel(editing.from_tool)} 起点对话`,
      sub: `${toolLabel(editing.from_tool)} · 历史会话`,
      badge: toolMeta(editing.from_tool).mono,
      badgeStyle: toolBadgeStyle(editing.from_tool),
    });
  }
  if (editing?.to && !options.some((o) => o.value === editing.to)) {
    options.unshift({
      value: editing.to,
      label: editing.to_title || `${toolLabel(editing.to_tool)} 接收对话`,
      sub: `${toolLabel(editing.to_tool)} · 历史会话`,
      badge: toolMeta(editing.to_tool).mono,
      badgeStyle: toolBadgeStyle(editing.to_tool),
    });
  }

  const save = async () => {
    if (busy) return;
    const words = text.trim();
    if (!from || !to) {
      setProblem('请选择起点对话与接收对话');
      return;
    }
    if (from === to) {
      setProblem('不能接力给同一段对话');
      return;
    }
    if (!words) {
      setProblem('请输入交给下一段对话时的附带指令');
      return;
    }
    const r = Number.parseInt(rounds, 10);
    if (!Number.isFinite(r) || r < 1 || r > 10) {
      setProblem('最多触发次数需在 1 到 10 之间');
      return;
    }
    setBusy(true);
    setProblem('');
    try {
      await workAction('chain_set', {
        item: { id: editing?.id || opId(), from, to, text: words, rounds: r },
      });
      onSaved();
    } catch (err: any) {
      setProblem(err?.message || '保存对话接力失败');
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={editing ? '编辑对话接力' : '新建对话接力'}
      wide
      onClose={onClose}
      foot={
        <>
          <button type="button" class="btn quiet" onClick={onClose}>
            取消
          </button>
          <button type="button" class="btn primary" disabled={busy || options.length < 2} onClick={save}>
            {busy ? '正在保存…' : '保存'}
          </button>
        </>
      }
    >
      {options.length < 2 ? (
        <div class="banner">至少需要两段 Claude Code 或 Codex 对话才能建立接力规则。</div>
      ) : (
        <div class="auto-form">
          <div class="field">
            <span>当这段对话完成一轮后</span>
            <SelectPopover label="起点对话" value={from} options={options} onChange={setFrom} />
          </div>

          <div class="field">
            <span>自动把结果交给</span>
            <SelectPopover label="接收对话" value={to} options={options} onChange={setTo} />
          </div>

          <label class="field">
            <span>附带指令</span>
            <textarea
              rows={4}
              placeholder="例如：请审查上面的实现，指出边界条件或潜在缺陷"
              value={text}
              onInput={(e) => setText((e.target as HTMLTextAreaElement).value)}
            />
          </label>

          <label class="field">
            <span>最多自动触发轮数（1 – 10）</span>
            <input
              type="number"
              min={1}
              max={10}
              value={rounds}
              onInput={(e) => setRounds((e.target as HTMLInputElement).value)}
            />
          </label>

          {problem && <div class="banner bad">{problem}</div>}
        </div>
      )}
    </Dialog>
  );
}
