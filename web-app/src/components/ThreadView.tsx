import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import * as act from '../runtime/actions';
import { terminalEmbedUrl, terminalOp } from '../runtime/api';
import { canSteer, chatOutbox, usePending } from '../runtime/chatOutbox';
import { buildConversationOutline } from '../runtime/composerHelpers';
import { isQuotaErrorText, pickHealthyPeerTool, remainingLabel, summarizeToolQuota } from '../runtime/quota';
import { normalizeMs } from '../runtime/time';
import { taskMessages } from '../runtime/taskMessages';
import { canAutoTakeOver, canReopen, canRestart, canSay, canStop, canTakeOver, type Thread } from '../runtime/threads';
import { useConversation } from '../runtime/useConversation';
import { modalOpen } from '../runtime/useModal';
import { useStableCallback } from '../runtime/uiPrimitives';
import { toolPolicy, toolBadgeStyle, toolLabel, toolMeta, type ChatMessageItem, type DeviceInfo } from '../runtime/types';
import { BranchMenu } from './BranchMenu';
import { Composer } from './Composer';
import { PagedGrid } from './PagedGrid';
import { Dots } from './Sidebar';
import { VirtualTimeline } from './VirtualTimeline';
import { ToolSwitch, type PendingSwitch } from './ToolSwitch';
import { Elapsed, RunStatus, workingLabel } from './RunStatus';

export type ActivityLevel = 'all' | 'key' | 'compact' | 'zen';

const ACTIVITY_LEVEL_LABEL: Record<ActivityLevel, string> = {
  all: '全部',
  key: '关键',
  compact: '精简',
  zen: '仅对话',
};

function filterByActivity(messages: ChatMessageItem[], level: ActivityLevel): ChatMessageItem[] {
  if (level === 'all') return messages;
  return messages.filter((m) => {
    if (m.role === 'user' || m.role === 'assistant' || m.role === 'ask' || m.role === 'error' || m.role === 'switch') {
      return true;
    }
    if (level === 'zen') return false;
    if (level === 'compact') return m.role === 'task';
    // 'key': keep tasks, running/error tools, and relayed subagent notes; hide quiet done thoughts/notes.
    if (m.role === 'thought') return false;
    if (m.role === 'tool') return m.status === 'running' || m.status === 'error';
    return true;
  });
}

interface Props {
  thread: Thread;
  /** Child subagent threads spawned by this conversation (`terminal.parent === thread.terminal.id`). */
  childTasks?: Thread[];
  features: string[];
  device: DeviceInfo | null;
  inspectorOpen: boolean;
  terminalOpen: boolean;
  insert?: { nonce: number; text: string; mode?: 'cite' | 'return' } | null;
  split?: boolean;
  onBackToList?: () => void;
  onDraftDirtyChange?: (dirty: boolean) => void;
  onTurnSettled?: () => void;
  onMenu: (e: MouseEvent) => void;
  onCollaborate?: () => void;
  onReopen: (to: 'chat' | 'screen') => Promise<void>;
  onRestart?: () => Promise<void>;
  onTakeOver: (text?: string) => Promise<void>;
  /** True when another open conversation can receive a forwarded summary from this thread. */
  canForward?: boolean;
  onHandOff: () => void;
  /** The conversation was handed over in-place to another AI (from the composer switcher): its new terminal. */
  onHandedTo: (terminal: string) => void;
  /** Opens the conversation of a task this one gave out. */
  onOpenTerminal: (terminal: string) => void;
  onOpenFiles: () => void;
  onToggleInspector: () => void;
  onToggleTerminal: () => void;
  onCloseSplit?: () => void;
  onChanged: () => void;
  onModelReplacement: (terminal: string) => void;
}

/** One conversation: what was said and done in it, and saying more, however it runs now. */
export function ThreadView(p: Props) {
  const t = p.thread;
  const conv = useConversation(t);
  const pending = usePending(t.terminal?.id || '', conv.messages);
  const queued = t.record?.queued || [];
  const livePhase = t.runtime === 'chat' ? conv.phase : null;
  const hasPendingAsk =
    t.needs === 'confirm' ||
    Boolean(t.terminal?.ask?.trim()) ||
    Boolean(t.record?.ask) ||
    conv.messages.some((m) => m.role === 'ask' && m.status !== 'done');
  const phase =
    t.runtime === 'idle'
      ? t.needs === 'failed'
        ? 'failed'
        : 'ended'
      : hasPendingAsk
        ? 'confirm'
        : livePhase?.state ||
          (t.terminal?.state === 'starting' ? 'starting' : t.busy ? 'busy' : 'idle');
  const since = normalizeMs(t.runtime === 'elsewhere' ? conv.asked : livePhase?.at || t.terminal?.phase_at);
  const working = phase === 'busy';

  const [toolsOpen, setToolsOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [activityLevel, setActivityLevel] = useState<ActivityLevel>('all');
  const [query, setQuery] = useState('');
  const [cursor, setCursor] = useState(0);
  const [jump, setJump] = useState<{ index: number; nonce: number } | null>(null);
  const [limitPanel, setLimitPanel] = useState(0);
  const [limitBusy, setLimitBusy] = useState(false);
  const [switching, setSwitching] = useState('');
  const [restarting, setRestarting] = useState(false);
  const [problem, setProblem] = useState('');
  const stoppingNow = chatOutbox.isStopping(t.terminal?.id || '');
  const [flushingNow, setFlushingNow] = useState(false);
  const [recallInsert, setRecallInsert] = useState<{ nonce: number; text: string; mode?: 'cite' | 'return' } | null>(null);
  const [editingPending, setEditingPending] = useState<{ id: string; text: string; pictures: string[] } | null>(null);
  const [pendingSwitch, setPendingSwitch] = useState<PendingSwitch | null>(null);
  const [workerDockOpen, setWorkerDockOpen] = useState(false);
  const owner = useRef<HTMLElement>(null);
  const searchBox = useRef<HTMLInputElement | null>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const outlineButton = useRef<HTMLButtonElement>(null);
  const prevPhaseRef = useRef(phase);

  const waitingPending = pending.filter((m) => m.state === 'waiting');
  const pausedPending = pending.filter((m) => m.state === 'paused');
  const inflightPending = pending.filter((m) => m.state === 'sending' || m.state === 'sent' || m.state === 'unknown');
  const composerInsert = useMemo(() => {
    if (!p.insert) return recallInsert;
    if (!recallInsert) return p.insert;
    return recallInsert.nonce > p.insert.nonce ? recallInsert : p.insert;
  }, [p.insert, recallInsert]);

  useEffect(() => {
    setSearching(false);
    setOutlineOpen(false);
    setActivityLevel('all');
    setQuery('');
    setProblem('');
    setRecallInsert(null);
    setEditingPending(null);
    setPendingSwitch(null);
    setWorkerDockOpen(false);
  }, [t.key]);

  // Notify parent (e.g. ChangesPanel auto-refresh) when a live turn finishes.
  useEffect(() => {
    const prev = prevPhaseRef.current;
    prevPhaseRef.current = phase;
    if ((prev === 'busy' || prev === 'starting') && (phase === 'idle' || phase === 'ended')) {
      p.onTurnSettled?.();
    }
  }, [phase]);

  // Rescue isolated pending-item edit into the composer if the item starts/disappears mid-edit!
  useEffect(() => {
    if (!editingPending) return;
    const stillExists = pending.some((m) => m.id === editingPending.id);
    if (!stillExists) {
      if (editingPending.text.trim()) {
        setRecallInsert({ nonce: Date.now(), text: editingPending.text, mode: 'return' });
        setProblem('正在编辑的待发消息已被触发或移除，编辑内容已为你保存到输入框');
      }
      setEditingPending(null);
    }
  }, [pending, editingPending]);

  useLayoutEffect(() => {
    if (editingPending && t.terminal) return chatOutbox.edit(t.terminal.id);
  }, [t.terminal?.id, editingPending?.id]);

  const quote = useStableCallback((text: string) =>
    setRecallInsert({ nonce: Date.now(), text: text.trim().replace(/^/gm, '> ') + '\n\n', mode: 'return' }),
  );

  const closeSearch = () => {
    setSearching(false);
    setQuery('');
    setCursor(0);
    searchButton.current?.focus();
  };
  useLayoutEffect(() => {
    if (searching) searchBox.current?.focus();
  }, [searching]);

  useEffect(() => {
    if (t.runtime === 'screen' || p.split) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.altKey || e.shiftKey) return;
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'f') return;
      if (!owner.current?.getClientRects().length || modalOpen()) return;
      e.preventDefault();
      setOutlineOpen(false);
      setSearching(true);
      searchBox.current?.select();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [t.key, t.runtime, p.split]);

  useEffect(() => {
    if (!outlineOpen) return;
    const away = (e: PointerEvent) => {
      if (!outlineButton.current?.parentElement?.contains(e.target as Node)) setOutlineOpen(false);
    };
    const dismiss = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.key !== 'Escape' || modalOpen()) return;
      e.preventDefault();
      setOutlineOpen(false);
      outlineButton.current?.focus();
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', dismiss);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', dismiss);
    };
  }, [outlineOpen]);

  const displayLevel = searching && query.trim() ? 'all' : activityLevel;
  const displayedMessages = useMemo(
    () => filterByActivity(taskMessages(conv.messages, p.childTasks || []), displayLevel),
    [conv.messages, displayLevel, p.childTasks],
  );
  const hasFilterableSteps = useMemo(
    () => conv.messages.some((m) => m.role === 'tool' || m.role === 'thought' || m.role === 'note'),
    [conv.messages],
  );

  // Formatting every reply on each streamed token is only useful while the outline is open.
  const turnCount = useMemo(() => displayedMessages.reduce(
    (count, m) => count + Number(m.role === 'user' && !!m.text.trim()), 0,
  ), [displayedMessages]);
  const outline = useMemo(() => outlineOpen ? buildConversationOutline(displayedMessages) : [], [outlineOpen, displayedMessages]);

  const hits = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [] as number[];
    const out: number[] = [];
    displayedMessages.forEach((m, i) => {
      if (m.text.toLowerCase().includes(q) || m.title?.toLowerCase().includes(q) || m.output?.toLowerCase().includes(q)) out.push(i);
    });
    return out;
  }, [displayedMessages, query]);

  useEffect(() => {
    if (hits.length === 0) return;
    const at = Math.min(cursor, hits.length - 1);
    setCursor(at);
    setJump({ index: hits[at], nonce: Date.now() });
  }, [query, hits.length]);

  const step = (d: number) => {
    if (hits.length === 0) return;
    const next = (cursor + d + hits.length) % hits.length;
    setCursor(next);
    setJump({ index: hits[next], nonce: Date.now() });
  };

  const reopen = canReopen(t, p.features);
  const restartAbility = canRestart(t, p.features);
  const say = canSay(t);
  const stop = canStop(t);
  const takeOver = canTakeOver(t);
  const autoTakeOver = canAutoTakeOver(t, p.features);
  const meta = toolMeta(t.tool);

  const handleRestart = async () => {
    if (!p.onRestart || restarting || !restartAbility.ok) return;
    setRestarting(true);
    setProblem('');
    try {
      await p.onRestart();
    } catch (err: any) {
      setProblem(err?.message || '重启对话失败');
    } finally {
      setRestarting(false);
    }
  };

  const childTasks = p.childTasks || [];
  const waitingChildConfirm = childTasks.find((c) => c.needs === 'confirm') || null;
  const activeChildren = childTasks.filter((c) => c.busy || c.needs === 'confirm' || ['queued', 'running', 'waiting'].includes(c.child?.state || ''));
  const activeChildCount = activeChildren.length;
  const oneTool = activeChildCount && activeChildren.every(c => c.tool === activeChildren[0].tool) ? activeChildren[0].tool : '';
  const member = oneTool === 'agy' ? 'AGY' : oneTool ? toolMeta(oneTool).short : '';
  const taskLabel = activeChildCount ? `${activeChildCount} 个${member ? ` ${member} ` : ''}子任务` : '';

  const latestError = useMemo(() => {
    for (let i = conv.messages.length - 1; i >= 0; i--) {
      const m = conv.messages[i];
      if (m.role === 'user') return null;
      if (m.role === 'error') return m;
    }
    return null;
  }, [conv.messages]);
  const modernLimit = p.features.includes('limit-handover');
  const individual = t.runtime === 'chat' && t.project && !t.team && !t.terminal?.parent && !t.terminal?.task;
  const limit = modernLimit && individual ? t.terminal?.limit : undefined;
  const limitDisabled = limitBusy || !p.device?.online;
  const limitAction = async (choice: string, tool = '', model = '', effort = '') => {
    if (!limit || limitDisabled) return;
    setLimitBusy(true);
    setProblem('');
    try {
      await terminalOp(choice === 'stop' ? { action: 'stop', run: limit.run, terminal: t.terminal!.id }
        : { action: 'limit', run: limit.run, terminal: t.terminal!.id, choice,
        ...(choice === 'switch' ? { tool, model, effort } : {}) });
      setPendingSwitch(null);
      p.onChanged();
    } catch (err: any) {
      setProblem(err?.message || '没有完成，请重试');
    } finally {
      setLimitBusy(false);
    }
  };
  const quotaHit = useMemo(() => {
    if (!latestError || !isQuotaErrorText(latestError.text, latestError.failureKind)) return null;
    const raw = (p.device?.quotas || []).find((q) => q.tool === t.tool);
    const summary = raw ? summarizeToolQuota(raw) : null;
    const peer = pickHealthyPeerTool(t.tool, p.device);
    return { summary, peer };
  }, [latestError, p.device, t.tool]);

  const switchTo = async (to: 'chat' | 'screen') => {
    if (switching) return;
    setSwitching(to);
    setProblem('');
    try {
      await p.onReopen(to);
    } catch (err: any) {
      setProblem(err?.message || '切换失败');
    } finally {
      setSwitching('');
    }
  };

  const viewSwitch =
    t.runtime === 'elsewhere' ? (
      <span class="chip soft" title="这段对话开在电脑的其它窗口里">
        {t.place}
      </span>
    ) : ['claude', 'codex'].includes(t.tool) ? (
      <div class="seg" role="tablist" aria-label="显示方式">
        {(['chat', 'screen'] as const).map((v) => {
          const on = t.runtime === v || (t.runtime === 'idle' && v === 'chat');
          const allowed = !on && (t.runtime === 'idle' ? v === 'screen' : reopen.ok && reopen.to === v);
          return (
            <button
              key={v}
              type="button"
              role="tab"
              aria-selected={on}
              class={on ? 'on' : ''}
              disabled={Boolean(switching) || (!on && !allowed)}
              title={on ? undefined : allowed ? (v === 'chat' ? '以对话方式继续这段对话' : `在 ${meta.label} 自己的终端界面里继续`) : reopen.why}
              onClick={() => !on && allowed && switchTo(v)}
            >
              {switching === v ? '切换中…' : v === 'chat' ? '对话' : '终端'}
            </button>
          );
        })}
      </div>
    ) : null;

  const composerDisabled = limit?.state === 'switching' ? '正在转交，请稍候' : !say.ok && !autoTakeOver ? say.why : '';
  const canStopChat = stop.ok || t.runtime === 'chat';
  const queueMode = t.runtime === 'chat' && (phase === 'starting' || (working && !canSteer(t)));

  const stopAndFlushWaiting = async () => {
    if (!t.terminal || flushingNow || waitingPending.length === 0) return;
    setFlushingNow(true);
    setProblem('');
    try {
      if (working) await chatOutbox.interrupt(t, 'batch');
      else await chatOutbox.flush(t);
      p.onChanged();
    } catch (err: any) {
      setProblem(err?.message || '停止并发送失败');
    } finally {
      setFlushingNow(false);
    }
  };

  const flushPaused = async () => {
    if (!t.terminal || flushingNow || pausedPending.length === 0) return;
    setFlushingNow(true);
    setProblem('');
    try {
      await chatOutbox.flush(t, ['paused']);
      p.onChanged();
    } catch (err: any) {
      setProblem(err?.message || '合并发送失败');
    } finally {
      setFlushingNow(false);
    }
  };

  const manageQueued = async (message?: string) => {
    setFlushingNow(true);
    setProblem('');
    try {
      await act.manageQueued(t, message);
      p.onChanged();
    } catch (err: any) {
      setProblem(err?.message || '未能更新电脑端的待发消息');
    } finally {
      setFlushingNow(false);
    }
  };

  const pendingEditor = useRef<HTMLTextAreaElement>(null);
  const editedId = useRef('');
  useLayoutEffect(() => {
    if (editingPending) pendingEditor.current?.focus();
    else if (editedId.current) {
      const buttons = owner.current?.querySelectorAll<HTMLButtonElement>('[data-edit-id]');
      Array.from(buttons || []).find(button => button.dataset.editId === editedId.current)?.focus();
    }
    editedId.current = editingPending?.id || '';
  }, [editingPending?.id]);

  const commitEditPending = () => {
    if (!editingPending || !t.terminal) return;
    const nextText = editingPending.text.trim();
    if (nextText || editingPending.pictures.length > 0) {
      chatOutbox.update(editingPending.id, nextText);
    } else chatOutbox.remove(new Set([editingPending.id]));
    setEditingPending(null);
  };

  const pendingList = (items: typeof pending, group: 'waiting' | 'paused') => (
    <ul class="pending-list">
      {items.map((m, idx) => (
        <li key={m.id}>
          <span class="pending-idx">{idx + 1}</span>
          {editingPending?.id === m.id ? (
            <span class="pending-edit-slot">
              <textarea
                ref={pendingEditor}
                aria-label={`编辑第 ${idx + 1} 条${group === 'waiting' ? '待发送' : '已暂停'}消息`}
                rows={2}
                value={editingPending.text}
                onInput={(e) => setEditingPending((prev) => (prev ? { ...prev, text: (e.target as HTMLTextAreaElement).value } : null))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                    e.preventDefault();
                    commitEditPending();
                  } else if (e.key === 'Escape' && !e.isComposing) {
                    e.stopPropagation();
                    setEditingPending(null);
                  }
                }}
              />
              <button type="button" class="link-btn" onClick={commitEditPending}>保存</button>
              <button type="button" class="link-btn" onClick={() => setEditingPending(null)}>取消</button>
            </span>
          ) : (
            <>
              <span class="pending-text">
                {[m.text, ...m.pictures.map((path) => path.split('/').pop())].filter(Boolean).join(' · ')}
              </span>
              <button type="button" class="link-btn" data-edit-id={m.id}
                onClick={() => setEditingPending({ id: m.id, text: m.text, pictures: m.pictures })}>
                编辑
              </button>
              <button
                type="button"
                class="pending-del"
                title="移除这条待发送消息"
                aria-label="移除"
                onClick={() => chatOutbox.remove(new Set([m.id]))}
              >
                ×
              </button>
            </>
          )}
        </li>
      ))}
    </ul>
  );

  const workingMode = livePhase ? livePhase.workingMode : t.terminal?.working_mode;
  const isStale = Boolean(t.terminal?.stale);
  const headState =
    phase === 'confirm'
      ? { label: '等你确认', cls: 'st-bad' }
      : phase === 'busy' || phase === 'starting'
        ? { label: (working && workingLabel(workingMode, taskLabel)) || '运行中', cls: 'st-busy', pulse: true }
        : phase === 'failed'
          ? { label: '出错', cls: 'st-bad' }
          : isStale
            ? { label: '久未更新', cls: 'st-idle' }
            : t.runtime !== 'idle'
              ? { label: '已打开', cls: 'st-open' }
              : { label: '已保存', cls: 'st-idle' };

  const cycleActivityLevel = () => {
    const order: ActivityLevel[] = ['all', 'key', 'compact', 'zen'];
    setActivityLevel((prev) => order[(order.indexOf(prev) + 1) % order.length]);
  };

  return (
    <main ref={owner} class="thread" data-focus-region="thread"
      data-console-idle={switching || restarting || stoppingNow || flushingNow ? 'busy'
        : editingPending || pendingSwitch || searching || outlineOpen || activityLevel !== 'all' || workerDockOpen ? 'keep' : undefined}>
      <header class={`thread-head${toolsOpen ? ' tools-open' : ' tools-closed'}`}>
        <div class="head-main">
          {p.onBackToList && (
            <button type="button" class="back-to-list" onClick={p.onBackToList} aria-label="返回对话列表">
              <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
                <path d="M12.5 4 6.5 10l6 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
          )}
          <span class="tool-mark" style={toolBadgeStyle(t.tool)} title={meta.label}>
            {meta.mono}
          </span>
          <h1 class="head-title" title={t.title}>
            {t.title}
          </h1>
          <span class={`head-state ${headState.cls}${headState.pulse ? ' is-pulse' : ''}`}>
            <span class="hc-dot" aria-hidden="true" />
            {headState.label}
          </span>
          <button type="button" class="tools-toggle" aria-expanded={toolsOpen}
            onClick={() => setToolsOpen(!toolsOpen)}>
            {toolsOpen ? '收起' : '工具'}
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
              <path d="M3 6l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.6" />
            </svg>
          </button>
        </div>
        {viewSwitch}
        <div class="head-meta">
          {(t.project || t.folder) && (
            <button type="button" class="chip" onClick={p.onOpenFiles} title={`打开项目文件：${t.folder || t.project}`}>
              {t.project || t.folder.split(/[\\/]/).pop()}
            </button>
          )}
          {t.project && <BranchMenu project={t.project} worktree={t.worktree} known={t.branch} />}
          {t.terminal?.mode === 'read' && <span class="chip soft">只读</span>}
        </div>
        <div class="head-actions">
          {p.split && p.onCloseSplit ? (
            <button type="button" class="btn quiet small" onClick={p.onCloseSplit}>
              关闭分屏
            </button>
          ) : (
            <>
              {t.runtime !== 'screen' && hasFilterableSteps && (
                <button
                  type="button"
                  class={`btn quiet small${activityLevel !== 'all' ? ' on' : ''}`}
                  onClick={cycleActivityLevel}
                  title="切换活动过程显示密度：全部 / 关键 / 精简 / 仅对话（搜索时自动展开全部）"
                >
                  <span class="view-label">视图：</span>{ACTIVITY_LEVEL_LABEL[displayLevel]}
                </button>
              )}
              {t.runtime !== 'screen' && turnCount >= 2 && (
                <div class="outline-wrap">
                  <button
                    ref={outlineButton}
                    type="button"
                    aria-expanded={outlineOpen}
                    class={`btn quiet small${outlineOpen ? ' on' : ''}`}
                    onClick={() => setOutlineOpen((v) => !v)}
                    title={`对话大纲（共 ${turnCount} 轮提问）`}
                  >
                    大纲<span class="outline-count"> {turnCount}</span>
                  </button>
                  {outlineOpen && (
                    <div class="outline-pop" role="region" aria-label="对话大纲">
                      <div class="outline-pop-head">
                        <span>对话大纲 · {outline.length} 轮</span>
                        <button type="button" class="link-btn" onClick={() => { setOutlineOpen(false); outlineButton.current?.focus(); }}>
                          关闭
                        </button>
                      </div>
                      <PagedGrid items={outline} className="outline-pop-list" scrollSection={false} render={(entry, idx) => (
                          <button
                            key={entry.id}
                            type="button"
                            class="outline-item"
                            onClick={() => {
                              setJump({ index: entry.index, nonce: Date.now() });
                              setOutlineOpen(false);
                              outlineButton.current?.focus();
                            }}
                          >
                            <span class="outline-idx">{idx + 1}</span>
                            <span class="outline-body">
                              <span class="outline-q">{entry.preview}</span>
                              {entry.reply && <span class="outline-a">{entry.reply}</span>}
                            </span>
                          </button>
                      )} />
                    </div>
                  )}
                </div>
              )}
              {t.runtime !== 'screen' && (
                <button
                  ref={searchButton}
                  type="button"
                  class={`icon-btn${searching ? ' on' : ''}`}
                  aria-expanded={searching}
                  onClick={() => searching ? closeSearch() : setSearching(true)}
                  title="在对话里查找 (Ctrl+F)"
                  aria-label="在对话里查找"
                >
                  <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
                    <circle cx="8.8" cy="8.8" r="4.8" fill="none" stroke="currentColor" stroke-width="1.5" />
                    <path d="m12.6 12.6 3.5 3.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
                  </svg>
                </button>
              )}
              {p.onCollaborate && (
                <button type="button" class="btn quiet small head-secondary promote-btn" onClick={p.onCollaborate}
                  title={t.team ? '打开所属协作任务' : '保留当前对话，邀请其他 AI 会审、写审或分工'}>
                  {t.team ? '查看协作' : '转为协作'}
                </button>
              )}
              {p.onRestart && (t.runtime === 'chat' || t.runtime === 'screen') && (
                <button
                  type="button"
                  class="btn quiet small head-secondary"
                  disabled={restarting || !restartAbility.ok}
                  onClick={handleRestart}
                  title={restartAbility.ok ? '重启对话进程以生效新修改的 MCP、Skills、规则或环境变量（保留当前上下文）' : restartAbility.why}
                >
                  {restarting ? '重启中…' : '重启'}
                </button>
              )}
              {p.canForward && (
                <button type="button" class="btn quiet small head-secondary" onClick={p.onHandOff} title="把当前进展摘要发给另一段开着的对话">
                  转发
                </button>
              )}
              <button
                type="button"
                class={`icon-btn head-tool-btn${p.terminalOpen ? ' on' : ''}`}
                onClick={p.onToggleTerminal}
                aria-label="项目终端"
                aria-pressed={p.terminalOpen}
                title="项目终端 (Ctrl+J)"
              >
                <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
                  <rect x="2.5" y="3.5" width="15" height="13" rx="2" fill="none" stroke="currentColor" stroke-width="1.5" />
                  <path d="m6 8 2.5 2L6 12M10.5 12.5h3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <span class="head-tool-label">终端</span>
              </button>
              <button
                type="button"
                class={`icon-btn head-tool-btn${p.inspectorOpen ? ' on' : ''}`}
                onClick={p.onToggleInspector}
                aria-label="变更与文件"
                aria-expanded={p.inspectorOpen}
                title="变更与文件 (Ctrl+B)"
              >
                <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
                  <rect x="2.5" y="3.5" width="15" height="13" rx="2" fill="none" stroke="currentColor" stroke-width="1.5" />
                  <path d="M12.5 3.5v13" stroke="currentColor" stroke-width="1.5" />
                </svg>
                <span class="head-tool-label">文件</span>
              </button>
            </>
          )}
          <button type="button" class="icon-btn" title="更多操作" onClick={(e) => p.onMenu(e as unknown as MouseEvent)}>
            <Dots />
          </button>
        </div>
      </header>

      {t.child && <div class="banner">
        <span>{t.parentThread ? `属于：${t.parentThread.title}` : '历史子任务'}</span>
        {t.parentThread && <button type="button" class="link-btn" onClick={() => p.onOpenTerminal(t.parentThread!.key)}>返回主对话</button>}
      </div>}
      {waitingChildConfirm && (
        <div class="banner bad security-surface" data-security-surface="1">
          <span>子任务“{waitingChildConfirm.title}”正在等待确认</span>
          <button
            type="button"
            class="primary-btn compact"
            onClick={() => p.onOpenTerminal(waitingChildConfirm.key)}
          >
            前往确认
          </button>
        </div>
      )}

      {problem && (
        <div class="banner bad">
          <span>{problem}</span>
          <button type="button" class="link-btn" onClick={() => setProblem('')}>
            知道了
          </button>
        </div>
      )}

      {searching && t.runtime !== 'screen' && (
        <div class="find-bar">
          <input
            ref={searchBox}
            type="search"
            autoComplete="off"
            autocapitalize="off"
            spellcheck={false}
            placeholder="在这段对话里查找"
            value={query}
            aria-label="在这段对话里查找"
            onInput={(e) => {
              setQuery(e.currentTarget.value);
              setCursor(0);
            }}
            onKeyDown={(e) => {
              if (e.isComposing || e.keyCode === 229) return;
              if (e.key === 'Enter') {
                e.preventDefault();
                step(e.shiftKey ? -1 : 1);
              } else if (e.key === 'Escape') {
                e.preventDefault();
                closeSearch();
              }
            }}
          />
          <span class="find-count" role="status">{query.trim() ? (hits.length ? `${cursor + 1} / ${hits.length}` : '没有找到') : ''}</span>
          <button type="button" class="icon-btn" disabled={!hits.length} onClick={() => step(-1)} title="上一个">
            ↑
          </button>
          <button type="button" class="icon-btn" disabled={!hits.length} onClick={() => step(1)} title="下一个">
            ↓
          </button>
          <button
            type="button"
            class="icon-btn"
            onClick={closeSearch}
            title="关闭"
          >
            ×
          </button>
        </div>
      )}

      {t.runtime === 'screen' && t.terminal ? (
        <div class="screen-host">
          <iframe key={t.terminal.id} src={terminalEmbedUrl(t.terminal.id)} title={t.title} class="screen-frame" />
        </div>
      ) : (
        <>
          {conv.problem && <div class="banner">{conv.problem}</div>}
          <VirtualTimeline
            threadKey={conv.source || t.key}
            messages={displayedMessages}
            displayLevel={displayLevel}
            loading={conv.loading}
            isBusy={working}
            sessionAsk={t.runtime === 'elsewhere' ? t.record?.ask : null}
            hasOlderHistory={conv.hasOlderHistory}
            loadingOlder={conv.loadingOlder}
            onLoadOlderHistory={conv.loadOlderHistory}
            initialScrollTop={conv.scroll.top}
            initialStickBottom={conv.scroll.stick}
            highlightIndex={hits.length ? hits[cursor] : null}
            jumpRequest={jump}
            onScrollStateChange={conv.saveScroll}
            onOpenTask={p.onOpenTerminal}
            onQuote={quote}
            onAnswer={async (ask, decision) => {
              try {
                await act.answer(t, ask, decision);
                p.onChanged();
              } catch (err: any) {
                setProblem(err?.message || '没有提交');
              }
            }}
          />
          {t.runtime === 'elsewhere' && !say.ok && takeOver.ok && !autoTakeOver && (
            <div class="banner">
              <span>{say.why}</span>
              <button type="button" class="btn quiet small" onClick={() => p.onTakeOver().catch((e) => setProblem(e?.message || '接管失败'))}>
                接管到这里
              </button>
            </div>
          )}
          {childTasks.length > 0 && (
            <div class="worker-dock">
              <button
                type="button"
                class={`worker-dock-pill${waitingChildConfirm ? ' is-alert' : ''}`}
                aria-expanded={workerDockOpen}
                onClick={() => setWorkerDockOpen((v) => !v)}
              >
                <span>子任务 {childTasks.length}</span>
                {activeChildCount > 0 && <span class="wd-live">进行中 {activeChildCount}</span>}
                <span>{workerDockOpen ? '▾' : '▸'}</span>
              </button>
              {workerDockOpen && (
                <div class="worker-dock-list">
                  {childTasks.map((ct) => (
                    <button
                      key={ct.key}
                      type="button"
                      class="worker-dock-item"
                      onClick={() => p.onOpenTerminal(ct.key)}
                    >
                      <span class="tool-mark tiny" style={toolBadgeStyle(ct.tool)}>
                        {toolMeta(ct.tool).mono}
                      </span>
                      <span class="wd-title">{ct.title}</span>
                      <span class={`wd-state${ct.needs === 'confirm' ? ' is-bad' : ''}`}>
                        {ct.needs === 'confirm' ? '待确认' : ct.busy ? <>运行中 <Elapsed since={normalizeMs(ct.terminal?.phase_at || ct.terminal?.created)} /></>
                          : ct.terminal?.outcome === 'failed' ? '未完成' : ct.terminal?.outcome === 'stopped' ? '已停止'
                          : ct.terminal?.outcome === 'done' ? '已完成' : '已结束'}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {limit && <div class="quota-recovery-banner limit-notice" data-limit={limit.state} role="status">
            <strong>{toolPolicy.limitText(limit, toolLabel)}</strong>
            <div class="limit-actions">
            {limit.state === 'switching' ? <button class="btn quiet small" data-choice="stop" disabled={limitDisabled}
              onClick={() => limitAction('stop')}>停止转交</button> : limit.state === 'waiting' ? <button class="btn quiet small" data-choice="cancel" disabled={limitDisabled}
              onClick={() => limitAction('cancel')}>取消</button> : <>
              {limit.suggest && toolPolicy.automatic(p.device, limit.suggest) && <button class="btn primary small" data-choice="switch"
                disabled={limitDisabled || working} onClick={() => limitAction('switch', limit.suggest)}>
                交给 {toolLabel(limit.suggest)}（剩 {remainingLabel(limit.remaining)}）</button>}
              <button class="btn quiet small" data-choice="other" disabled={limitDisabled || working}
                onClick={() => setLimitPanel(n => n + 1)}>选其他 AI 或模型</button>
              {limit.resets * 1000 > Date.now() && <button class="btn quiet small" data-choice="wait" disabled={limitDisabled || working}
                onClick={() => limitAction('wait')}>重置后继续</button>}
            </>}
            </div>
          </div>}
          {!modernLimit && !t.team && t.project && !t.terminal?.parent && !t.terminal?.task && quotaHit && !pendingSwitch && (
            <div class="quota-recovery-banner" role="status">
              <span class="qrb-text">
                <strong>{toolLabel(t.tool)} 额度受限</strong>
                <span>
                  {quotaHit.summary?.resetText ? ` · ${quotaHit.summary.resetText}` : ''}
                  {quotaHit.peer
                    ? ` · 可无缝换用 ${quotaHit.peer.label}${quotaHit.peer.remaining !== null ? `（剩余${remainingLabel(quotaHit.peer.remaining)}）` : ''}继续`
                    : ''}
                </span>
              </span>
              {quotaHit.peer && t.session && !t.terminal?.empty && p.features.includes('handover') && !working && (
                <button
                  type="button"
                  class="btn primary small"
                  onClick={() => setPendingSwitch({ tool: quotaHit.peer!.tool, model: '', effort: '' })}
                >
                  换用 {quotaHit.peer.label}
                </button>
              )}
            </div>
          )}
          <div class="thread-feedback">
            <RunStatus key={t.terminal?.id || t.key} phase={phase} since={since} workingMode={workingMode} taskLabel={taskLabel} stale={isStale} />
            {(pending.length > 0 || queued.length > 0) && (
              <div class="pending-panel" aria-label="待发送消息" aria-live="polite">
                {waitingPending.length > 0 && (
                  <div class="pending-group">
                    <div class="pending-head">
                      <span class="pending-title">
                        <strong>待发送 · {waitingPending.length} 条</strong>
                        <span>{waitingPending.length > 1 ? '本轮结束后合并一次发出' : '本轮结束后发出'}</span>
                      </span>
                      <span class="pending-acts">
                        {working && canStopChat && (
                          <button type="button" class="pending-act primary" disabled={flushingNow || stoppingNow || !!editingPending} onClick={stopAndFlushWaiting}>
                            {flushingNow ? '正在发送…' : waitingPending.length > 1 ? '停止并合并发送' : '停止并立即发送'}
                          </button>
                        )}
                        {!working && phase === 'idle' && (
                          <button type="button" class="pending-act primary" disabled={flushingNow || stoppingNow || !!editingPending} onClick={stopAndFlushWaiting}>
                            {waitingPending.length > 1 ? '立即合并发送' : '立即发出'}
                          </button>
                        )}
                        <button
                          type="button"
                          class="pending-act"
                          disabled={flushingNow}
                          onClick={() => t.terminal && chatOutbox.clearDrafts(t.terminal.id, ['waiting'])}
                        >
                          清空
                        </button>
                      </span>
                    </div>
                    {pendingList(waitingPending, 'waiting')}
                  </div>
                )}

                {pausedPending.length > 0 && (
                  <div class="pending-group is-paused">
                    <div class="pending-head">
                      <span class="pending-title">
                        <strong>已暂停待发 · {pausedPending.length} 条</strong>
                        <span>可先输入新指令，或随时合并发出</span>
                      </span>
                      <span class="pending-acts">
                        <button
                          type="button"
                          class="pending-act primary"
                          disabled={flushingNow || stoppingNow || !!editingPending || t.runtime !== 'chat' || phase !== 'idle'}
                          onClick={flushPaused}
                        >
                          {pausedPending.length > 1 ? '合并发送' : '立即发送'}
                        </button>
                        <button
                          type="button"
                          class="pending-act"
                          disabled={flushingNow}
                          onClick={() => t.terminal && chatOutbox.clearDrafts(t.terminal.id, ['paused'])}
                        >
                          清空
                        </button>
                      </span>
                    </div>
                    {pendingList(pausedPending, 'paused')}
                  </div>
                )}

                {(queued.length > 0 || inflightPending.length > 0) && (
                  <ul class="pending-list">
                    {queued.map((m) => (
                      <li key={m.id}>
                        <strong>{m.state === 'queued' && !t.record?.live ? '等待原会话重新打开' :
                          ({ queued: '等待原工具接收', paused: '已暂停发送', sending: '发送中' })[m.state]}</strong>
                        <span class="pending-text">{m.text}</span>
                        {m.state !== 'sending' && p.features.includes('outbox') && (
                          <button type="button" class="link-btn" disabled={flushingNow} onClick={() => manageQueued(m.id)}>撤回</button>
                        )}
                      </li>
                    ))}
                    {queued.some(m => m.state === 'paused') && t.record?.live && p.features.includes('outbox') && (
                      <li><button type="button" class="link-btn" disabled={flushingNow} onClick={() => manageQueued()}>继续发送已暂停的消息</button></li>
                    )}
                    {inflightPending.map((m) => {
                      const unknown = m.state === 'unknown' || t.runtime !== 'chat';
                      return (
                        <li key={m.id}>
                          <strong>{unknown ? '送达结果未知' : m.state === 'sending' ? '正在提交'
                            : workingMode === 'compacting' ? '已提交，等待压缩完成' : '已提交，等待回执'}
                            {!unknown && <> · <Elapsed since={m.createdAt || 0} /></>}
                          </strong>
                          <span class="pending-text">
                            {[m.text, ...m.pictures.map((path) => path.split('/').pop())].filter(Boolean).join(' · ')}
                          </span>
                          {unknown && t.runtime === 'chat' && t.terminal && (
                            <button
                              type="button"
                              class="link-btn"
                              disabled={flushingNow}
                              onClick={async () => {
                                setFlushingNow(true);
                                setProblem('');
                                try {
                                  await chatOutbox.retryUnknown(t, m.id);
                                  p.onChanged();
                                } catch (err: any) {
                                  setProblem(err?.message || '重试发送失败');
                                } finally {
                                  setFlushingNow(false);
                                }
                              }}
                            >
                              安全重试
                            </button>
                          )}
                          {unknown && (
                            <button type="button" class="link-btn" onClick={() => chatOutbox.remove(new Set([m.id]))}>
                              已核对
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            )}
          </div>
          {pendingSwitch && (
            <div class="switch-banner">
              <span class="tool-mark" style={toolBadgeStyle(pendingSwitch.tool)}>
                {toolMeta(pendingSwitch.tool).mono}
              </span>
              <span class="switch-banner-text">
                下一条消息将由 {toolLabel(pendingSwitch.tool)}
                {pendingSwitch.model ? `（${pendingSwitch.model}）` : ''} 在当前对话里继续
              </span>
              <button type="button" class="link-btn" onClick={() => setPendingSwitch(null)}>
                取消
              </button>
            </div>
          )}
          <Composer
            draftKey={`rcli-draft:${t.key}`}
            terminalDraftKey={t.terminal ? `rcli-draft:t:${t.terminal.id}` : undefined}
            project={t.project}
            placeholder={
              pendingSwitch
                ? `输入消息，发送后由 ${toolLabel(pendingSwitch.tool)} 继续`
                : autoTakeOver
                  ? `直接输入并发送，将自动接管电脑上的空闲 ${toolLabel(t.tool)} 会话继续`
                  : t.runtime === 'idle'
                    ? `接着这段对话说点什么，${toolLabel(t.tool)} 会在这里继续`
                    : stoppingNow
                      ? '正在停止当前轮…'
                      : working
                        ? queueMode ? '输入下一轮要求，本轮结束后合并发送' : '直接发送补充要求，或选择“加入待发”留到下一轮'
                        : '说点什么'
            }
            key={t.key}
            allowFiles={p.features.includes('file-attachments')}
            attachmentDir={p.features.includes('attachments') && t.runtime === 'chat' && t.project && !pendingSwitch ? t.project : ''}
            onDraftDirtyChange={p.onDraftDirtyChange}
            delivered={id => pending.some(m => m.id === id && m.state === 'sent') ||
              conv.messages.some(m => m.role === 'user' && (m.op === id || m.ops?.includes(id)))}
            tail={(sending) => (
              <ToolSwitch
                thread={t}
                device={p.device}
                limitPanel={limitPanel}
                onLimitSwitch={limit && limit.state !== 'switching' ? (tool, model, effort) => limitAction('switch', tool, model, effort) : undefined}
                blocked={limit?.state === 'switching' || sending || working || phase === 'confirm' || (phase === 'starting' && t.terminal?.empty === false) || pending.length > 0 || queued.length > 0}
                pending={pendingSwitch}
                onStageSwitch={setPendingSwitch}
                onChanged={replacement => replacement ? p.onModelReplacement(replacement) : p.onChanged()}
                onHandOff={p.onHandOff}
              />
            )}
            busy={working}
            canStop={canStopChat}
            queueMode={queueMode && !pendingSwitch}
            stopping={stoppingNow}
            disabled={stoppingNow ? '正在停止当前轮…' : phase === 'confirm' ? '先回答它的确认请求' : composerDisabled}
            insert={composerInsert}
            onSend={async (text, pictures, queue) => {
              if (pendingSwitch) {
                if (pictures.length > 0) throw new Error('换 AI 的第一条消息暂不支持附件，请先发送文字');
                if (working || phase === 'confirm' || phase === 'starting') throw new Error('请等这一轮结束后再切换 AI');
                const nextTerm = await act.handover(t, pendingSwitch.tool, text, pendingSwitch.model, pendingSwitch.effort);
                setPendingSwitch(null);
                p.onHandedTo(nextTerm);
                return;
              }
              if (autoTakeOver) {
                if (pictures.length > 0) throw new Error('首次接管发送暂不支持附件，请先发文字');
                await p.onTakeOver(text);
                p.onChanged();
                return;
              }
              if (t.runtime === 'chat' && t.terminal) {
                if (queue) {
                  chatOutbox.enqueue(t, text, pictures);
                  return;
                }
                await chatOutbox.sendNow(t, text, pictures);
              } else {
                await act.say(t, text, pictures);
              }
              p.onChanged();
            }}
            onStop={async () => {
              if (t.runtime === 'chat' && t.terminal) await chatOutbox.interrupt(t);
              else await act.stop(t);
              p.onChanged();
            }}
            onStopAndSend={
              t.runtime === 'chat' && canStopChat
                ? async (text, pictures) => {
                    await chatOutbox.interrupt(t, { text, pictures });
                    p.onChanged();
                  }
                : undefined
            }
          />
        </>
      )}
    </main>
  );
}
