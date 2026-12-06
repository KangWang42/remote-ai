import { memo } from 'preact/compat';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { API_BASE } from '../runtime/api';
import { approvalDetailPreview } from '../runtime/composerHelpers';
import { getConsoleRpcHub } from '../runtime/rpcTransport';
import type { ChatMessageItem, SessionAsk } from '../runtime/types';
import { toolBadgeStyle, toolMeta } from '../runtime/types';
import { consoleTypingGuard } from '../runtime/uiPrimitives';
import { MarkdownView } from './MarkdownView';
import { ThoughtBlock } from './ThoughtBlock';

const VIRTUAL_THRESHOLD = 45;
const OVERSCAN_PX = 720;

interface RowProps {
  threadKey: string;
  item: ChatMessageItem;
  index: number;
  streaming: boolean;
  expanded: boolean;
  thoughtExpanded: boolean | undefined;
  highlighted: boolean;
  onToggleTool: (id: string) => void;
  onToggleThought: (id: string, next: boolean) => void;
  onAnswer: (askId: string, decision: string) => void;
  onOpenTask?: (terminal: string) => void;
  onMeasure?: (id: string, height: number) => void;
}

const TASK_STATES: Record<string, string> = {
  running: '进行中',
  waiting: '等回答',
  completed: '已完成',
  failed: '未完成',
  cancelled: '已停止',
};

function tookOf(started?: number, ended?: number): string {
  if (!started || !ended) return '';
  const s = Math.max(0, Math.round((ended - started) / 1000));
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
}

/** On-demand streamed command output view subscribing to `CommandOutputHub` only while expanded. */
function ExpandedToolOutput({ threadKey, item }: { threadKey: string; item: ChatMessageItem }) {
  const [liveText, setLiveText] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);

  useEffect(() => {
    if (!threadKey.startsWith('chat:')) return;
    const terminalId = threadKey.slice(5);
    let alive = true;
    let unsub: (() => void) | null = null;
    getConsoleRpcHub(API_BASE)
      .subscribeCommandOutput(terminalId, item.id, (frame) => {
        if (!alive) return;
        setTruncated(Boolean(frame.truncated));
        if (frame.mode === 'replace') {
          setLiveText(frame.text);
        } else {
          setLiveText((prev) => (prev ?? '') + frame.text);
        }
      })
      .then((res) => {
        if (!alive) res?.unsubscribe();
        else if (res) unsub = res.unsubscribe;
      })
      .catch(() => {});
    return () => {
      alive = false;
      unsub?.();
    };
  }, [threadKey, item.id]);

  const shown = liveText && liveText.length > (item.output || '').length ? liveText : item.output || liveText || '';
  if (!shown) return null;
  return (
    <div class="tool-card-out-wrap">
      {truncated && <div class="tool-card-trunc">输出较长，仅保留最新尾部内容</div>}
      <pre class="tool-card-out">{shown}</pre>
    </div>
  );
}

const TimelineRow = memo(function TimelineRow({
  threadKey,
  item,
  index,
  streaming,
  expanded,
  thoughtExpanded,
  highlighted,
  onToggleTool,
  onToggleThought,
  onAnswer,
  onOpenTask,
  onMeasure,
}: RowProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    const el = hostRef.current;
    if (!el || !onMeasure) return;
    onMeasure(item.id, el.offsetHeight);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (hostRef.current) onMeasure(item.id, hostRef.current.offsetHeight);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [item.id, expanded, thoughtExpanded, highlighted, onMeasure]);

  let content: any;
  if (item.role === 'user') {
    content = (
      <div class="msg msg-user">
        <div class="msg-bubble">{item.text}</div>
      </div>
    );
  } else if (item.role === 'tool') {
    content = (
      <div class={`tool-card status-${item.status || 'done'}`}>
        <button type="button" class="tool-card-head" onClick={() => onToggleTool(item.id)}>
          <span class="tool-step-icon" aria-hidden="true">
            {item.status === 'error' ? '!' : item.status === 'running' ? '…' : '✓'}
          </span>
          <span class="tool-card-title">{item.title || '工具调用'}</span>
          <span class="tool-card-summary">{item.text}</span>
          <span class="caret">{expanded ? '▾' : '▸'}</span>
        </button>
        {expanded && <ExpandedToolOutput threadKey={threadKey} item={item} />}
      </div>
    );
  } else if (item.role === 'ask') {
    const highRisk = item.risk === 'high';
    const preview = item.preview || approvalDetailPreview(item.text || '');
    const hasMore = Boolean(preview && preview !== item.text);
    const bodyText = hasMore && !expanded ? preview : item.text;
    const opts = item.options || [];
    content = (
      <div class={`ask-card security-surface${highRisk ? ' is-risk' : ''}`} data-security-surface="1">
        <div class="ask-head">
          <div class="ask-title">{item.title || '等待确认'}</div>
          {highRisk && <span class="ask-risk-badge">高风险命令</span>}
        </div>
        {highRisk && item.riskReason && <div class="ask-risk-note">{item.riskReason}</div>}
        {bodyText && <pre class="ask-body">{bodyText}</pre>}
        {hasMore && (
          <button type="button" class="link-btn ask-more-btn" onClick={() => onToggleTool(item.id)}>
            {expanded ? '收起完整内容' : '展开完整内容'}
          </button>
        )}
        <div class="ask-actions">
          {opts.map((opt, optIdx) => {
            const kbd = opt.id === 'deny' ? 'Esc' : optIdx + 1 <= 9 ? String(optIdx + 1) : '';
            return (
              <button
                key={opt.id}
                type="button"
                class={opt.id === 'deny' ? 'danger-btn compact' : 'primary-btn compact'}
                data-kbd={kbd || undefined}
                title={kbd ? `${opt.label}（快捷键 ${kbd}）` : opt.label}
                onClick={() => onAnswer(item.askId || item.id, opt.id)}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </div>
    );
  } else if (item.role === 'task' && item.task) {
    const c = item.task;
    const m = toolMeta(c.tool);
    const took = tookOf(c.started, c.ended);
    const line =
      c.state === 'completed'
        ? c.said || '已交回结果'
        : c.state === 'waiting'
          ? `在等回答：${c.question || ''}`
          : c.state === 'running'
            ? c.worktree
              ? '在独立工作树里进行'
              : '正在进行'
            : c.error || '';
    content = (
      <button type="button" class={`task-card state-${c.state}`} onClick={() => c.terminal && onOpenTask?.(c.terminal)}>
        <span class="tool-mark" style={toolBadgeStyle(c.tool)}>
          {m.mono}
        </span>
        <span class="task-card-body">
          <b>
            {m.label} · {c.title || '子任务'}
          </b>
          <span class="task-card-line">{line}</span>
        </span>
        <span class="task-card-state">{(TASK_STATES[c.state] || c.state) + (took ? ` · ${took}` : '')}</span>
        <span class="caret">▸</span>
      </button>
    );
  } else if (item.role === 'relayed') {
    content = (
      <div class="tool-card relayed-card status-done">
        <button type="button" class="tool-card-head" onClick={() => onToggleTool(item.id)}>
          <span class="tool-step-icon" aria-hidden="true">
            ↩
          </span>
          <span class="tool-card-title">{item.text.startsWith('【子任务提问】') ? '子任务在等回答' : '子任务的结果已送回'}</span>
          <span class="caret">{expanded ? '▾' : '▸'}</span>
        </button>
        {expanded && (
          <div class="relayed-body">
            <MarkdownView text={item.text} />
          </div>
        )}
      </div>
    );
  } else if (item.role === 'switch') {
    const sm = toolMeta(item.tool || '');
    content = (
      <div class="timeline-switch">
        <span class="tool-mark" style={toolBadgeStyle(item.tool || '')}>
          {sm.mono}
        </span>
        <span>以下由 {item.text || sm.label} 继续</span>
      </div>
    );
  } else if (item.role === 'note' || item.role === 'error') {
    content = <div class={`timeline-note${item.role === 'error' ? ' is-error' : ''}`}>{item.text}</div>;
  } else if (item.role === 'thought') {
    content = (
      <ThoughtBlock
        text={item.text}
        streaming={streaming}
        expanded={thoughtExpanded}
        highlighted={highlighted}
        onToggle={(next) => onToggleThought(item.id, next)}
      />
    );
  } else {
    content = (
      <div class="msg msg-assistant">
        <MarkdownView text={item.text} />
      </div>
    );
  }

  return (
    <div ref={hostRef} data-msg-idx={index} class={`tl-item${highlighted ? ' is-search-hit' : ''}`}>
      {content}
    </div>
  );
});

/** Role & length bucket estimator so unmeasured items avoid scroll jumping in 500+ turn chats. */
function estimateHeight(item: ChatMessageItem, expanded: boolean, thoughtExpanded?: boolean): number {
  if (item.role === 'note' || item.role === 'error' || item.role === 'switch') return 42;
  if (item.role === 'task') return 60;
  if (item.role === 'relayed') return expanded ? 320 : 46;
  if (item.role === 'tool') return expanded && item.output ? 240 : 62;
  if (item.role === 'ask') return 180;
  if (item.role === 'thought') {
    if (thoughtExpanded !== true) return 52;
    const newlines = (item.text.match(/\n/g) || []).length;
    const estimatedLines = Math.max(newlines + 1, Math.ceil(item.text.length / 64));
    return Math.min(2400, Math.max(88, 52 + estimatedLines * 21));
  }
  const len = item.text.length;
  if (item.role === 'user') return Math.min(320, 56 + Math.ceil(len / 44) * 24);
  const newlines = (item.text.match(/\n/g) || []).length;
  const estimatedLines = Math.max(newlines + 1, Math.ceil(len / 56));
  return Math.min(1200, Math.max(54, 24 + estimatedLines * 24));
}

interface Props {
  threadKey: string;
  messages: ChatMessageItem[];
  loading: boolean;
  isBusy: boolean;
  sessionAsk?: SessionAsk | null;
  hasOlderHistory?: boolean;
  loadingOlder?: boolean;
  onLoadOlderHistory?: () => void;
  initialScrollTop?: number;
  initialStickBottom?: boolean;
  highlightIndex?: number | null;
  jumpRequest?: { index: number; nonce: number } | null;
  onScrollStateChange?: (scrollTop: number, stickBottom: boolean) => void;
  onAnswer: (askId: string, decision: string) => void;
  /** Opens the conversation of a task this one gave out (its card). */
  onOpenTask?: (terminal: string) => void;
}

/**
 * High-performance virtualized conversation timeline with:
 * - Measured height cache + role/length bucket estimation
 * - Selection-pinning + TimelineMinimap `passThrough` during text selection drag
 * - SecuritySurface host-locked approval cards + 1500ms ComposerTypingGuard shortcut protection
 * - On-demand `CommandOutputHub` subscription on expanded tool steps + detached history gap paging
 */
export function VirtualTimeline({
  threadKey,
  messages,
  loading,
  isBusy,
  sessionAsk,
  hasOlderHistory = false,
  loadingOlder = false,
  onLoadOlderHistory,
  initialScrollTop = 0,
  initialStickBottom = true,
  highlightIndex = null,
  jumpRequest = null,
  onScrollStateChange,
  onAnswer,
  onOpenTask,
}: Props) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const heightsRef = useRef<Map<string, number>>(new Map());
  const stickBottomRef = useRef(initialStickBottom);
  const prevLenRef = useRef(messages.length);

  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});
  const [expandedThoughts, setExpandedThoughts] = useState<Record<string, boolean>>({});
  const [scrollTop, setScrollTop] = useState(initialScrollTop);
  const [viewportH, setViewportH] = useState(640);
  const [measureVer, setMeasureVer] = useState(0);
  const [pinnedRange, setPinnedRange] = useState<[number, number] | null>(null);
  const [draggingSelection, setDraggingSelection] = useState(false);
  const [showJumpBottom, setShowJumpBottom] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);

  // Reset per-thread state & restore cached scroll position when switching threads
  useEffect(() => {
    heightsRef.current.clear();
    setExpandedTools({});
    setExpandedThoughts({});
    setPinnedRange(null);
    setUnreadCount(0);
    stickBottomRef.current = initialStickBottom;
    prevLenRef.current = messages.length;
    setShowJumpBottom(!initialStickBottom);
    const el = scrollRef.current;
    if (el) {
      window.requestAnimationFrame(() => {
        if (!scrollRef.current) return;
        if (initialStickBottom) {
          scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        } else {
          scrollRef.current.scrollTop = initialScrollTop;
        }
        setScrollTop(scrollRef.current.scrollTop);
        setViewportH(scrollRef.current.clientHeight || 640);
      });
    }
  }, [threadKey]);

  // Track viewport resize
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    setViewportH(el.clientHeight || 640);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (scrollRef.current) setViewportH(scrollRef.current.clientHeight || 640);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Selection-pinning: keep selected message nodes mounted even while scrolling a virtualized thread
  useEffect(() => {
    const onSelectionChange = () => {
      const root = scrollRef.current;
      const sel = window.getSelection();
      if (!root || !sel || sel.isCollapsed || sel.rangeCount === 0) {
        setPinnedRange(null);
        return;
      }
      const findIdx = (node: Node | null): number | null => {
        let cur: Node | null = node;
        while (cur && cur !== root) {
          if (cur instanceof HTMLElement && cur.dataset.msgIdx !== undefined) {
            return Number(cur.dataset.msgIdx);
          }
          cur = cur.parentNode;
        }
        return null;
      };
      const a = findIdx(sel.anchorNode);
      const b = findIdx(sel.focusNode);
      if (a === null || b === null) {
        setPinnedRange(null);
        return;
      }
      setPinnedRange([Math.min(a, b), Math.max(a, b)]);
    };
    const onMouseUp = () => setDraggingSelection(false);
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, []);

  // Keyboard shortcuts (`1`-`9` & `Esc`) for the latest active unanswered ask card, guarded by 1500ms ComposerTypingGuard.
  useEffect(() => {
    const activeAsk = [...messages].reverse().find((m) => m.role === 'ask' && (m.options || []).length > 0);
    if (!activeAsk && !sessionAsk) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (consoleTypingGuard.isRecentlyTyping(1500)) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (activeAsk) {
        const opts = activeAsk.options || [];
        if (e.key === 'Escape') {
          const deny = opts.find((o) => o.id === 'deny');
          if (deny) {
            e.preventDefault();
            onAnswer(activeAsk.askId || activeAsk.id, deny.id);
          }
          return;
        }
        if (/^[1-9]$/.test(e.key)) {
          const idx = Number(e.key) - 1;
          if (idx < opts.length) {
            e.preventDefault();
            onAnswer(activeAsk.askId || activeAsk.id, opts[idx].id);
          }
        }
      } else if (sessionAsk) {
        if (e.key === '1') {
          e.preventDefault();
          onAnswer(sessionAsk.id, 'allow');
        } else if (e.key === 'Escape' || e.key === '2') {
          e.preventDefault();
          onAnswer(sessionAsk.id, 'deny');
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [messages, sessionAsk, onAnswer]);

  const handleMeasure = useCallback((id: string, h: number) => {
    if (h <= 0) return;
    const prev = heightsRef.current.get(id);
    if (prev !== undefined && Math.abs(prev - h) < 2) return;
    heightsRef.current.set(id, h);
    setMeasureVer((v) => v + 1);
  }, []);

  const handleToggleTool = useCallback((id: string) => {
    setExpandedTools((prev) => ({ ...prev, [id]: !prev[id] }));
  }, []);

  const handleToggleThought = useCallback((id: string, next: boolean) => {
    setExpandedThoughts((prev) => ({ ...prev, [id]: next }));
  }, []);

  const layout = useMemo(() => {
    const count = messages.length;
    const offsets = new Float64Array(count + 1);
    let acc = 0;
    for (let i = 0; i < count; i++) {
      offsets[i] = acc;
      const m = messages[i];
      const h = heightsRef.current.get(m.id) ?? estimateHeight(m, !!expandedTools[m.id], expandedThoughts[m.id]);
      acc += h;
    }
    offsets[count] = acc;
    return { offsets, totalHeight: acc };
  }, [messages, expandedTools, expandedThoughts, measureVer]);

  // Stick to bottom when streaming or new messages arrive (if user hasn't scrolled up)
  const lastTextLen = messages.length > 0 ? messages[messages.length - 1].text.length : 0;
  useEffect(() => {
    const added = messages.length - prevLenRef.current;
    prevLenRef.current = messages.length;
    if (stickBottomRef.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      setScrollTop(scrollRef.current.scrollTop);
    } else if (added > 0) {
      setUnreadCount((c) => c + added);
    }
  }, [messages.length, lastTextLen]);

  const scrollToIndex = useCallback(
    (index: number) => {
      if (!scrollRef.current || messages.length === 0) return;
      const idx = Math.max(0, Math.min(messages.length - 1, index));
      const targetTop = Math.max(0, (layout.offsets[idx] || 0) - 96);
      stickBottomRef.current = false;
      setShowJumpBottom(true);
      scrollRef.current.scrollTo({ top: targetTop, behavior: 'smooth' });
    },
    [layout, messages.length],
  );

  // Jump to explicit search match index
  useEffect(() => {
    if (!jumpRequest) return;
    scrollToIndex(jumpRequest.index);
  }, [jumpRequest?.nonce]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const st = el.scrollTop;
    const nearBottom = el.scrollHeight - st - el.clientHeight < 96;
    stickBottomRef.current = nearBottom;
    setShowJumpBottom(!nearBottom);
    if (nearBottom) setUnreadCount(0);
    setScrollTop(st);
    onScrollStateChange?.(st, nearBottom);
  };

  const jumpToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    stickBottomRef.current = true;
    setShowJumpBottom(false);
    setUnreadCount(0);
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  };

  // Timeline minimap ticks (user prompts & approval/error landmarks)
  const minimapTicks = useMemo(() => {
    const out: Array<{ idx: number; kind: 'user' | 'ask' | 'error'; label: string }> = [];
    for (let i = 0; i < messages.length; i++) {
      const m = messages[i];
      if (m.role === 'user') {
        out.push({ idx: i, kind: 'user', label: m.text.slice(0, 40) || '提问' });
      } else if (m.role === 'ask' || m.role === 'error') {
        out.push({ idx: i, kind: m.role, label: m.title || m.text.slice(0, 40) });
      }
    }
    return out.length >= 3 ? out.slice(-40) : [];
  }, [messages]);

  // Compute rendered range (direct below threshold, windowed + selection-pinned above threshold)
  const useVirtual = messages.length >= VIRTUAL_THRESHOLD;
  let startIdx = 0;
  let endIdx = messages.length - 1;
  if (useVirtual && messages.length > 0) {
    const minY = Math.max(0, scrollTop - OVERSCAN_PX);
    const maxY = scrollTop + viewportH + OVERSCAN_PX;
    let lo = 0;
    let hi = messages.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (layout.offsets[mid + 1] < minY) lo = mid + 1;
      else hi = mid;
    }
    startIdx = lo;
    endIdx = startIdx;
    while (endIdx < messages.length - 1 && layout.offsets[endIdx] < maxY) {
      endIdx++;
    }
    if (pinnedRange) {
      startIdx = Math.min(startIdx, Math.max(0, pinnedRange[0]));
      endIdx = Math.max(endIdx, Math.min(messages.length - 1, pinnedRange[1]));
    }
    if (highlightIndex !== null && highlightIndex >= 0 && highlightIndex < messages.length) {
      startIdx = Math.min(startIdx, highlightIndex);
      endIdx = Math.max(endIdx, highlightIndex);
    }
  }

  const topPad = useVirtual && startIdx > 0 ? layout.offsets[startIdx] : 0;
  const bottomPad = useVirtual && endIdx < messages.length - 1 ? Math.max(0, layout.totalHeight - layout.offsets[endIdx + 1]) : 0;

  return (
    <div class="timeline-wrap">
      <div
        class="timeline"
        ref={scrollRef}
        onScroll={onScroll}
        onMouseDown={() => setDraggingSelection(true)}
      >
        {hasOlderHistory && onLoadOlderHistory && (
          <div class="tl-history-gap">
            <button type="button" class="btn quiet small" disabled={loadingOlder} onClick={onLoadOlderHistory}>
              {loadingOlder ? '正在加载更早记录…' : '加载更早的对话记录'}
            </button>
          </div>
        )}
        {loading && messages.length === 0 ? (
          <div class="timeline-note">正在加载对话…</div>
        ) : messages.length === 0 ? (
          <div class="timeline-note">还没有消息，在下方输入开始对话。</div>
        ) : (
          <div class="tl-inner">
            {topPad > 0 && <div style={{ height: `${topPad}px`, flex: 'none' }} aria-hidden="true" />}
            {messages.slice(startIdx, endIdx + 1).map((m, relIdx) => {
              const absIdx = startIdx + relIdx;
              const isLast = absIdx === messages.length - 1;
              return (
                <TimelineRow
                  key={m.id}
                  threadKey={threadKey}
                  item={m}
                  index={absIdx}
                  streaming={isBusy && isLast}
                  expanded={!!expandedTools[m.id]}
                  thoughtExpanded={expandedThoughts[m.id]}
                  highlighted={highlightIndex === absIdx}
                  onToggleTool={handleToggleTool}
                  onToggleThought={handleToggleThought}
                  onAnswer={onAnswer}
                  onOpenTask={onOpenTask}
                  onMeasure={useVirtual ? handleMeasure : undefined}
                />
              );
            })}
            {bottomPad > 0 && <div style={{ height: `${bottomPad}px`, flex: 'none' }} aria-hidden="true" />}
          </div>
        )}

        {sessionAsk && (
          <div class="ask-card security-surface" data-security-surface="1">
            <div class="ask-title">电脑上的对话等待确认</div>
            <pre class="ask-body">{sessionAsk.text}</pre>
            <div class="ask-actions">
              <button type="button" class="primary-btn compact" onClick={() => onAnswer(sessionAsk.id, 'allow')}>
                允许一次
              </button>
              <button type="button" class="danger-btn compact" onClick={() => onAnswer(sessionAsk.id, 'deny')}>
                拒绝
              </button>
            </div>
          </div>
        )}
      </div>

      {minimapTicks.length > 0 && (
        <nav
          class={`tl-minimap${draggingSelection || pinnedRange ? ' is-passthrough' : ''}`}
          aria-label="对话导航刻度"
        >
          {minimapTicks.map((tick) => (
            <button
              key={tick.idx}
              type="button"
              class={`tl-tick is-${tick.kind}`}
              title={tick.label}
              aria-label={`跳转到：${tick.label}`}
              onClick={() => scrollToIndex(tick.idx)}
            />
          ))}
        </nav>
      )}

      {showJumpBottom && messages.length > 0 && (
        <button type="button" class="jump-bottom-pill" onClick={jumpToBottom}>
          ↓ {unreadCount > 0 ? `${unreadCount} 条新消息` : '回到底部'}
        </button>
      )}
    </div>
  );
}
