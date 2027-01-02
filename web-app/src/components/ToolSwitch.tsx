import { useEffect, useRef, useState } from 'preact/hooks';
import { createPortal } from 'preact/compat';
import { Dialog } from './Dialog';
import * as act from '../runtime/actions';
import { fetchTeamModels } from '../runtime/api';
import { remainingLabel, summarizeToolQuota } from '../runtime/quota';
import { isChatTool, type Thread } from '../runtime/threads';
import { toolPolicy, toolBadgeStyle, toolLabel, toolMeta, toolShort, type DeviceInfo, type ToolModelOption } from '../runtime/types';

// The models each tool offers, kept for instant rendering and refreshed whenever the switcher opens.
let lastCatalog: Record<string, ToolModelOption[]> | null = null;
let catalogAsked: Promise<Record<string, ToolModelOption[]>> | null = null;
const loadCatalog = (refresh = false) => {
  if (!refresh && catalogAsked) return catalogAsked;
  const req = fetchTeamModels(refresh)
    .then((found) => {
      lastCatalog = { ...lastCatalog, ...found };
      return lastCatalog;
    })
    .finally(() => {
      if (catalogAsked === req) catalogAsked = null;
    });
  catalogAsked = req;
  return req;
};

export interface PendingSwitch {
  tool: string;
  model: string;
  effort: string;
}

interface Props {
  thread: Thread;
  device: DeviceInfo | null;
  /** True while a turn, a question or messages waiting to go keep the model or AI from being changed. */
  blocked: boolean;
  /** Staged in-place AI switch for the next message, or null. */
  pending: PendingSwitch | null;
  limitPanel?: number;
  onLimitSwitch?: (tool: string, model: string, effort: string) => Promise<void>;
  onStageSwitch: (next: PendingSwitch | null) => void;
  onChanged: (replacement?: string) => void;
  /** Opens the collaboration member hand-off dialog when switching AI inside a team task. */
  onHandOff: () => void;
}

/** The button at the end of the composer: a row of available AIs across the top of the popover,
 *  and only the selected AI's models listed below. */
export function ToolSwitch({ thread, device, blocked, pending, limitPanel, onLimitSwitch, onStageSwitch, onChanged, onHandOff }: Props) {
  const [open, setOpen] = useState(false);
  const [allModels, setAllModels] = useState<Record<string, ToolModelOption[]> | null>(() => lastCatalog);
  const [viewTool, setViewTool] = useState(pending?.tool || thread.tool);
  const [going, setGoing] = useState('');
  const [problem, setProblem] = useState('');
  const [question, setQuestion] = useState<{ text: string; answer: (ok: boolean) => void } | null>(null);
  const confirm = (text: string) => new Promise<boolean>(resolve => {
    setQuestion({ text, answer: ok => { setQuestion(null); resolve(ok); } });
  });
  const host = useRef<HTMLDivElement | null>(null);
  const modelInput = useRef<HTMLInputElement | null>(null);
  const effortInput = useRef<HTMLInputElement | null>(null);
  const features = device?.features || [];
  const current = thread.terminal?.model || '';

  useEffect(() => {
    if (limitPanel && onLimitSwitch) {
      setProblem('');
      setViewTool(thread.tool);
      setOpen(true);
    }
  }, [limitPanel]);
  const wanted = open || ((!!current || !!pending?.model) && features.includes('teams-models'));
  useEffect(() => {
    if (!wanted || !features.includes('teams-models')) return;
    if (!open && allModels) return;
    let active = true;
    loadCatalog(open && !!lastCatalog)
      .then((found) => active && setAllModels((old) => ({ ...old, ...found })))
      .catch(() => active && open && !allModels && setAllModels({}));
    return () => { active = false; };
  }, [wanted, open]);

  useEffect(() => {
    if (!open || question) return;
    const outside = (e: MouseEvent) => host.current && !host.current.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('mousedown', outside);
    window.addEventListener('keydown', key);
    return () => {
      window.removeEventListener('mousedown', outside);
      window.removeEventListener('keydown', key);
    };
  }, [open, question]);

  if (!isChatTool(thread.tool)) return null;
  const canModel = ['chat', 'idle'].includes(thread.runtime);
  const modern = features.includes('chat-empty');
  const empty = thread.runtime === 'chat' && thread.terminal?.empty === true && !thread.team;
  const supported = (modern && empty) || (features.includes('teams-models') && (thread.runtime === 'idle' || !!thread.team || features.includes('chat-model')));
  const modelReason = !canModel ? '请在运行这段对话的窗口切换模型' : !supported ? '请更新电脑端和中转后再选择模型' :
    blocked ? '这一轮结束、待发送消息处理完后再切换' : '';

  const canSwitchAi = Boolean(thread.project && features.includes('chat') && (thread.runtime === 'chat' || features.includes('handover') || thread.team));
  const availableTools = canSwitchAi
    ? (device?.tools || []).filter((tool) => toolPolicy.visible(device, tool) && (tool === thread.tool || isChatTool(tool, features)))
    : toolPolicy.visible(device, thread.tool) ? [thread.tool] : [];
  const activeTool = availableTools.includes(viewTool) ? viewTool : availableTools[0];
  if (!activeTool || (!isChatTool(thread.tool, features) && activeTool === thread.tool)) return null;
  const readModels = (tool: string, refresh = false) => {
    const target = toolPolicy.selected(device, tool);
    if ((!target && !refresh) || !features.includes('teams-models')) return;
    fetchTeamModels(refresh, target).then((found) => {
      lastCatalog = { ...lastCatalog, ...found };
      setAllModels((old) => ({ ...old, ...found }));
    }).catch(() => setProblem('未读到模型，请检查连接并更新电脑端和中转'));
  };
  const isCurrentTool = activeTool === thread.tool;
  const list = !features.includes('teams-models') ? [] : allModels ? (allModels[activeTool] || []) : null;

  const labelOf = (tool: string, id: string) => (id ? allModels?.[tool]?.find((m) => m.id === id)?.label || id : '工具默认');
  const left = (tool: string) => {
    const q = (device?.quotas || []).find((one) => one.tool === tool);
    if (!q) return '';
    const s = summarizeToolQuota(q);
    if (!s) return '';
    if (s.awaitingReset) return [s.resetText, s.shortReset].filter(Boolean).join(' · ');
    if (!s.hasWindows) return s.billingText || s.why || '';
    const pct = s.level === 'exhausted' ? '额度已用完' : `剩余${remainingLabel(s.remaining)}`;
    return s.shortReset ? `${pct} · ${s.shortReset}` : pct;
  };

  const run = async (key: string, work: () => Promise<void>) => {
    if (going) return;
    setGoing(key);
    setProblem('');
    try {
      await work();
      setOpen(false);
    } catch (err: any) {
      setProblem(err?.message || '没有完成');
    } finally {
      setGoing('');
    }
  };

  const pickSameTool = (id: string, level?: string) => {
    if (id === current && (level === undefined || level === (thread.terminal?.effort || ''))) {
      if (pending) onStageSwitch(null);
      return setOpen(false);
    }
    if (modelReason) return setProblem(modelReason);
    if (onLimitSwitch && (!id || id === current)) return setProblem('请选择其他 AI 或模型');
    const effort = thread.terminal?.effort || '';
    run(`m:${id}`, async () => {
      if (pending) onStageSwitch(null);
      const target = level ?? (list?.find((m) => m.id === id)?.efforts?.includes(effort) ? effort : '');
      if (onLimitSwitch) return onLimitSwitch(thread.tool, id, target);
      const replacement = await act.replaceDraft(thread, thread.tool, id, target, modern, confirm) || await act.changeModel(thread, id, target);
      onChanged(replacement);
    });
  };

  const pickOtherTool = (id: string, effort = '') => {
    if (thread.team) {
      setOpen(false);
      onHandOff();
      return;
    }
    if (blocked) return setProblem('这一轮结束、待发送消息处理完后再换 AI');
    run(`m:${id}`, async () => {
      if (onLimitSwitch) return onLimitSwitch(activeTool, id, effort);
      const replacement = await act.replaceDraft(thread, activeTool, id, effort, modern, confirm);
      if (replacement) return onChanged(replacement);
      if (!features.includes('handover') || !thread.session) throw new Error('请更新电脑端和中转后再交接对话');
      onStageSwitch({ tool: activeTool, model: id, effort });
    });
  };

  const models = [{ id: '', label: '工具默认' } as ToolModelOption, ...(list || []).filter((m) => m.id)];
  if (isCurrentTool && current && list && !list.some((m) => m.id === current)) {
    models.push({ id: current, label: current } as ToolModelOption);
  }

  const shownTool = pending?.tool || thread.tool;
  const shownModel = pending ? pending.model : current;
  const meta = toolMeta(shownTool);
  const btnText = pending
    ? `${shownModel ? labelOf(shownTool, shownModel) : toolLabel(shownTool)} · 接续`
    : (current ? labelOf(thread.tool, current) : toolLabel(thread.tool));
  const quotaText = left(activeTool);

  return (
    <div class={`tool-switch${open ? ' is-open' : ''}`} ref={host}>
      {question && createPortal(
        <Dialog title="切换 AI" onClose={() => question.answer(false)} foot={<>
          <button type="button" class="btn quiet" onClick={() => question.answer(false)}>取消</button>
          <button type="button" class="btn primary switch-confirm" onClick={() => question.answer(true)}>切换</button>
        </>}>{question.text}</Dialog>, document.body)}
      <button
        type="button"
        class={`tool-switch-btn${pending ? ' is-staged' : ''}`}
        aria-haspopup="menu"
        aria-expanded={open}
        title={`${toolLabel(shownTool)} · ${shownModel ? labelOf(shownTool, shownModel) : '工具默认'}`}
        onClick={() =>
          setOpen((v) => {
            const next = !v;
            if (next) {
              const preferred = pending?.tool || thread.tool;
              const selected = availableTools.includes(preferred) ? preferred : availableTools[0];
              setViewTool(selected);
              readModels(selected);
              setProblem('');
            }
            return next;
          })
        }
      >
        <span class="tool-mark" style={toolBadgeStyle(shownTool)}>{meta.mono}</span>
        <span class="tool-switch-label">{btnText}</span>
        <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true">
          <path d="M5.5 7.5 10 12l4.5-4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
      {open && (
        <div class="tool-switch-pop" role="menu">
          {availableTools.length > 1 && (
            <div class="tsp-tools" role="tablist" aria-label="选择 AI">
              {availableTools.map((tool) => {
                const tm = toolMeta(tool);
                const on = tool === activeTool;
                return (
                  <button
                    key={tool}
                    type="button"
                    role="tab"
                    aria-selected={on}
                    data-tool={tool}
                    class={`tsp-tool-tab${on ? ' on' : ''}`}
                    disabled={!!going}
                    onClick={() => { setViewTool(tool); setProblem(''); readModels(tool); }}
                  >
                    <span class="tool-mark" style={toolBadgeStyle(tool)}>{tm.mono}</span>
                    <span>{[toolShort(tool), toolPolicy.summary(device, tool)].filter(Boolean).join(' · ')}</span>
                  </button>
                );
              })}
            </div>
          )}
          <div class="tsp-head">
            <span>{availableTools.length > 1 ? toolLabel(activeTool) : [toolLabel(activeTool), toolPolicy.summary(device, activeTool)].filter(Boolean).join(' · ')}</span>
            {features.includes('teams-models') && <button type="button" class="btn quiet small" onClick={() => readModels(activeTool, true)}>刷新</button>}
            {quotaText && <span class="tsp-quota">{quotaText}</span>}
          </div>
          {!isCurrentTool && thread.team ? (
            <button type="button" role="menuitem" class="tsp-row" onClick={() => pickOtherTool('')}>
              <span class="tool-mark" style={toolBadgeStyle(activeTool)}>{toolMeta(activeTool).mono}</span>
              <span class="tsp-label">在 Agent 中交给 {toolLabel(activeTool)}</span>
            </button>
          ) : list === null ? (
            <div class="tsp-note">正在读取可选模型…</div>
          ) : (
            models.map((m) => {
              const checked = isCurrentTool
                ? !pending && m.id === current
                : pending?.tool === activeTool && pending.model === m.id;
              return (
                <button
                  key={`${activeTool}:${m.id || 'default'}`}
                  type="button"
                  role="menuitemradio"
                  aria-checked={checked}
                  class={`tsp-row${checked ? ' on' : ''}`}
                  data-model={m.id}
                  disabled={!!going}
                  onClick={() => (isCurrentTool ? pickSameTool(m.id) : pickOtherTool(m.id))}
                >
                  <span class="tsp-label">{m.label || m.id}</span>
                  <span class="tsp-end">{going === `m:${m.id}` ? '正在切换…' : checked ? '✓' : ''}</span>
                </button>
              );
            })
          )}
          {isCurrentTool && modelReason && list !== null && <div class="tsp-note">{modelReason}</div>}
          {modern && empty && !features.includes('teams-models') && (
            <div key={activeTool} onKeyDown={e => { if (e.key === 'Enter') e.preventDefault(); }}>
              <label class="tsp-head">模型<input ref={modelInput} maxLength={80} defaultValue={isCurrentTool ? current : ''} placeholder="工具默认" /></label>
              <label class="tsp-head">思考深度<input ref={effortInput} maxLength={32} defaultValue={isCurrentTool ? thread.terminal?.effort : ''} placeholder="工具默认" /></label>
              <button type="button" class="tsp-row" disabled={!!going || blocked} onClick={() => {
                const model = modelInput.current!.value.trim();
                const effort = effortInput.current!.value.trim();
                if (isCurrentTool) pickSameTool(model, effort);
                else pickOtherTool(model, effort);
              }}>应用参数</button>
            </div>
          )}
          {isCurrentTool && empty && !!list?.find(m => m.id === current)?.efforts?.length && (
            <label class="tsp-head">思考深度
              <select disabled={!!going || !!modelReason} value={thread.terminal?.effort || ''}
                onChange={e => pickSameTool(current, e.currentTarget.value)}>
                <option value="">工具默认</option>
                {list.find(m => m.id === current)?.efforts?.map(level => <option key={level} value={level}>{level}</option>)}
              </select>
            </label>
          )}
          {!onLimitSwitch && !isCurrentTool && !thread.team && list !== null && (
            <div class="tsp-note">
              {empty
                ? '切换后会保留草稿和附件'
                : blocked
                  ? '这一轮结束、待发送消息处理完后再换 AI'
                  : features.includes('handover')
                    ? `选择模型后，下一条消息由 ${toolLabel(activeTool)} 在当前对话继续`
                    : '请更新电脑端后再切换 AI'}
            </div>
          )}
          {problem && <div class="tsp-note bad">{problem}</div>}
        </div>
      )}
    </div>
  );
}
