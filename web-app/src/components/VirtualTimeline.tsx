import '../../../web/ui/trouble.js';
import { firstLine, taskText } from '../runtime/taskMessages';
import { memo } from 'preact/compat';
import type { TaskCard } from '../runtime/types';
import { readConversation } from '../runtime/api';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { API_BASE } from '../runtime/api';
import { approvalDetailPreview } from '../runtime/composerHelpers';
import { getConsoleRpcHub } from '../runtime/rpcTransport';
import type { ChatMessageItem, SessionAsk } from '../runtime/types';
import { toolBadgeStyle, toolMeta } from '../runtime/types';
import { consoleTypingGuard } from '../runtime/uiPrimitives';
import { isEditing, modalOpen } from '../runtime/useModal';
import { CopyButton } from './CopyButton';
import { MarkdownView } from './MarkdownView';
import { ThoughtBlock } from './ThoughtBlock';
import { Elapsed } from './RunStatus';

declare global { var RemoteTrouble: (text: string) => string; }

const VIRTUAL_THRESHOLD = 45;
const OVERSCAN_PX = 720;
/** Left above a message jumped to: room for a short question before it, with what can be done with that. */
const JUMP_ROOM = 92;

function rowAt(offsets: Float64Array, y: number) {
  let lo = 0;
  let hi = offsets.length - 2;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (offsets[mid + 1] <= y) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

interface RowProps {
  threadKey: string;
  item: ChatMessageItem;
  index: number;
  streaming: boolean;
  expanded: boolean;
  thoughtExpanded: boolean | undefined;
  highlighted: boolean;
  onToggleTool: (id: string, expanded: boolean) => void;
  onToggleThought: (id: string, next: boolean) => void;
  onAnswer: (askId: string, decision: string) => void;
  onOpenTask?: (terminal: string) => void;
  onQuote?: (text: string) => void;
  onMeasure?: (id: string, height: number) => void;
}

/** What is selected within one message, if anything. */
function selectedText(row: HTMLElement | null): string {
  const selection = window.getSelection();
  if (!row || !selection || !row.contains(selection.anchorNode) || !row.contains(selection.focusNode)) return '';
  return selection.toString().trim();
}

function TaskResult({ card }: { card: TaskCard }) {
  const [text, setText] = useState('');
  useEffect(() => {
    const r = card.record;
    if (!r?.session || (card.result && !card.result.includes('task_status'))) return;
    const stop = new AbortController();
    readConversation(card.tool, r.session, r.project, r.folder, '', stop.signal).then((reply) => {
      const last = reply.messages?.slice().reverse().find((m: any) => m.role === 'assistant' && m.text);
      if (!stop.signal.aborted) setText(last?.text || card.result || card.said || '暂无结果');
    }, () => { if (!stop.signal.aborted) setText(card.result || card.said || '暂时读不到结果'); });
    return () => stop.abort();
  }, [card.result, card.record?.session, card.ended]);
  return <MarkdownView text={text || card.result || (card.record?.session ? '正在读取…' : card.said || card.error || '暂无结果')} />;
}

const TASK_STATES: Record<string, string> = {
  history: '历史记录', interrupted: '已中断', queued: '排队',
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
function toolAction(item: ChatMessageItem) {
  const name = item.title || '';
  if (/^(bash|powershell|pwsh)$/i.test(name)) return item.description || '运行命令';
  if (/edit|write|patch|修改|写入|编辑/i.test(name)) {
    const files = new Set(Array.from(item.text.matchAll(/^\*\*\* (?:Update|Add|Delete) File: (.+)$/gm), m => m[1]));
    const count = files.size || name.match(/(\d+)\s*(?:个文件|files?)/i)?.[1];
    return count ? `修改 ${count} 个文件` : '修改文件';
  }
  if (/read|读取|查看文件/i.test(name)) return '读取文件';
  if (/search|grep|glob|查找|搜索/i.test(name)) return '搜索';
  if (/bash|exec|shell|command|终端|命令/i.test(name)) return '运行命令';
  if (/派给|派出子任务|delegate_task/i.test(name)) return '派出子任务';
  return '调用工具';
}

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
  return (
    <>
      {item.text && (
        <div class="tool-card-part">
          <CopyButton text={item.text} label="复制命令" />
          <pre class="tool-card-out is-command">{item.text}</pre>
        </div>
      )}
      {shown && (
        <div class="tool-card-part">
          <CopyButton text={shown} label="复制输出" />
          {truncated && <div class="tool-card-trunc">输出较长，仅保留最新尾部内容</div>}
          <pre class="tool-card-out">{shown}</pre>
        </div>
      )}
    </>
  );
}

interface HeadingAnchor {
  level: number;
  text: string;
  ordinal: number;
}

const LONG_TOC_MIN_CHARS = 1100;

/** Extracts markdown ATX headings outside fenced code blocks for quick in-message navigation. */
function extractHeadings(markdown: string): HeadingAnchor[] {
  if (!markdown || markdown.length < LONG_TOC_MIN_CHARS || !markdown.includes('#')) return [];
  const lines = markdown.split(/\r?\n/);
  const out: HeadingAnchor[] = [];
  let inFence = false;
  let ordinal = 0;
  for (const raw of lines) {
    const t = raw.trim();
    if (/^(?:`{3,}|~{3,})/.test(t)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const m = /^(#{1,4})\s+(.+?)\s*#*$/.exec(t);
    if (!m) continue;
    const clean = m[2].replace(/\*\*|__|`/g, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').trim();
    if (clean) {
      out.push({ level: m[1].length, text: clean, ordinal });
      ordinal += 1;
      if (out.length >= 24) break;
    }
  }
  return out.length >= 2 ? out : [];
}

function LongReplyToc({
  headings,
  hostRef,
}: {
  headings: HeadingAnchor[];
  hostRef: { current: HTMLDivElement | null };
}) {
  const [open, setOpen] = useState(false);

  const jumpToHeading = (ordinal: number) => {
    const root = hostRef.current;
    if (!root) return;
    const nodes = root.querySelectorAll<HTMLElement>('.md-root h1, .md-root h2, .md-root h3, .md-root h4');
    const target = nodes[ordinal];
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    target.classList.remove('md-heading-flash');
    void target.offsetWidth;
    target.classList.add('md-heading-flash');
    setOpen(false);
  };

  return (
    <div class={`msg-toc${open ? ' is-open' : ''}`}>
      <button
        type="button"
        class="msg-toc-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span class="msg-toc-icon" aria-hidden="true">☰</span>
        <span>本条目录 · {headings.length} 节</span>
        <span class="caret" aria-hidden="true">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <div class="msg-toc-list" role="navigation" aria-label="本条输出章节">
          {headings.map((h) => (
            <button
              key={h.ordinal}
              type="button"
              class={`msg-toc-item lv-${h.level}`}
              onClick={() => jumpToHeading(h.ordinal)}
            >
              {h.text}
            </button>
          ))}
        </div>
      )}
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
  onQuote,
  onMeasure,
}: RowProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    const el = hostRef.current;
    if (!el || !onMeasure) return;
    // Preserve fractional line heights so the errors do not add up above a reading anchor.
    onMeasure(item.id, el.getBoundingClientRect().height);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (hostRef.current) onMeasure(item.id, hostRef.current.getBoundingClientRect().height);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [item.id, expanded, thoughtExpanded, highlighted, onMeasure]);

  let content: any;
  let actions = false;
  if (item.role === 'user') {
    content = (
      <div class="msg msg-user">
        <div class="msg-bubble">{item.text}</div>
      </div>
    );
    actions = true;
  } else if (item.role === 'tool') {
    content = (
      <div class={`tool-card status-${item.status || 'done'}`}>
        <button type="button" class="tool-card-head" aria-expanded={expanded} onClick={() => onToggleTool(item.id, !expanded)}>
          <span class="tool-step-icon" aria-hidden="true">
            {item.status === 'error' ? '!' : item.status === 'running' ? '…' : '✓'}
          </span>
          <span class="tool-card-title">{toolAction(item)}</span>
          <span class="tool-card-summary">{item.status === 'error' ? '失败' : item.status === 'running' ? '运行中' : '已完成'}</span>
          <span class="caret">{expanded ? '▾' : '▸'}</span>
        </button>
        {expanded && <>
          {item.title && <div class="tool-card-part">{item.title}</div>}
          <ExpandedToolOutput threadKey={threadKey} item={item} />
        </>}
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
          <button type="button" class="link-btn ask-more-btn" onClick={() => onToggleTool(item.id, !expanded)}>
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
    const consult = c.kind === 'consult';
    const ticking = !c.ended && c.started && ['running', 'waiting', 'queued'].includes(c.state);
    const line = taskText(c) || (c.state === 'running' ? '正在进行' : TASK_STATES[c.state]);
    content = (
      <><button type="button" class={`task-card state-${c.state}`} aria-expanded={!!expanded}
        onClick={() => onToggleTool(item.id, !expanded)}>
        <span class="tool-mark" style={toolBadgeStyle(c.tool)}>
          {m.mono}
        </span>
        <span class="task-card-body">
          <b>
            {c.tool === 'agy' ? 'AGY' : m.label} · {firstLine(c.title) || '子任务'}
          </b>
          <span class="task-card-line">{firstLine(line)}</span>
          {consult && expanded && <span class="consult-detail">{c.question}{'\n\n'}{line}</span>}
        </span>
        <span class="task-card-state">{(TASK_STATES[c.state] || c.state) + (took ? ` · ${took}` : '')}
          {ticking ? <> · <Elapsed since={c.started!} /></> : null}</span>
        <span class="caret">{expanded ? '▾' : '▸'}</span>
      </button>
      {!consult && expanded && <div class="relayed-body">
        {Array.isArray(c.references) && c.references.length > 0 &&
          <div style={{ overflowWrap: 'anywhere' }}>只读参考文件：{c.references.join('、')}</div>}
        <TaskResult card={c} />
        {(c.record || c.terminal) && <button class="link-btn" type="button" onClick={() => onOpenTask?.(c.record?.key || c.terminal)}>打开子任务记录</button>}
      </div>}</>
    );
  } else if (item.role === 'relayed') {
    content = (
      <div class="tool-card relayed-card status-done">
        <button type="button" class="tool-card-head" aria-expanded={expanded} onClick={() => onToggleTool(item.id, !expanded)}>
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
  } else if (item.role === 'error') {
    const words = RemoteTrouble(item.text), raw = item.detail || (words !== item.text.trim() ? item.text : '');
    content = <div class="timeline-note is-error">{words}{raw && <details><summary>原始信息</summary>{raw}</details>}</div>;
  } else if (item.role === 'note') {
    content = <div class="timeline-note">{item.text}</div>;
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
    const headings = !streaming ? extractHeadings(item.text) : [];
    content = (
      <div class="msg msg-assistant">
        {headings.length > 0 && <LongReplyToc headings={headings} hostRef={hostRef} />}
        <MarkdownView text={item.text} streaming={streaming} />
      </div>
    );
    actions = !streaming;
  }

  return (
    <div ref={hostRef} data-msg-idx={index} class={`tl-item${actions ? ' has-acts' : ''}${highlighted ? ' is-search-hit' : ''}`}>
      {content}
      {actions && item.text && (
        <div class={`msg-acts${item.role === 'user' ? ' is-mine' : ''}`}>
          <CopyButton text={item.text} label="复制消息" />
          {onQuote && (
            <button type="button" class="msg-act" aria-label="引用到输入框" title="引用到输入框（选中文字时只引用选中的部分）"
              onMouseDown={(e) => e.preventDefault()} onClick={() => onQuote(selectedText(hostRef.current) || item.text)}>
              <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
                <path d="M8 5 3.500 9.500 8 14M4 9.500h7.500a5 5 0 0 1 5 5v1" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
          )}
        </div>
      )}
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
  if (item.role === 'user') return Math.min(330, 66 + Math.ceil(len / 44) * 24);
  const newlines = (item.text.match(/\n/g) || []).length;
  const estimatedLines = Math.max(newlines + 1, Math.ceil(len / 56));
  return Math.min(1210, Math.max(64, 34 + estimatedLines * 24));
}

interface Props {
  threadKey: string;
  messages: ChatMessageItem[];
  displayLevel: string;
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
  /** Puts words of a message into the message box, as a quotation. */
  onQuote?: (text: string) => void;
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
  displayLevel,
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
  onQuote,
}: Props) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const heightsRef = useRef<Map<string, number>>(new Map());
  const stickBottomRef = useRef(initialStickBottom);
  const jumpTarget = useRef<number | null>(null);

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
    jumpTarget.current = null;
    setShowJumpBottom(!initialStickBottom);
    const el = scrollRef.current;
    if (el) {
      const frame = window.requestAnimationFrame(() => {
        if (!scrollRef.current) return;
        if (initialStickBottom) {
          scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        } else {
          scrollRef.current.scrollTop = initialScrollTop;
        }
        setScrollTop(scrollRef.current.scrollTop);
        setViewportH(scrollRef.current.clientHeight || 640);
      });
      return () => window.cancelAnimationFrame(frame);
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
      if (!root || !sel || sel.isCollapsed || !root.contains(sel.anchorNode) || !root.contains(sel.focusNode)) {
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
    let activeAsk: ChatMessageItem | undefined;
    for (let i = messages.length - 1; i >= 0; i--) {
      const item = messages[i];
      if (item.role === 'ask' && item.options?.length) {
        activeAsk = item;
        break;
      }
    }
    if (!activeAsk && !sessionAsk) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (e.key !== 'Escape' && !/^[1-9]$/.test(e.key)) return;
      if (isEditing(e.target) || isEditing(document.activeElement) || consoleTypingGuard.isRecentlyTyping(1500)) return;
      const owner = scrollRef.current?.closest('.thread');
      if (!owner?.getClientRects().length || document.hidden || modalOpen()) return;
      if (document.querySelector('[role="menu"], .cselect.is-open, .home-batch-bar, .side-batch')) return;
      if (owner.closest('.split') && !owner.contains(document.activeElement)) return;
      if (document.activeElement !== document.body && !owner.contains(document.activeElement)) return;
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
    if (prev === h) return;
    heightsRef.current.set(id, h);
    setMeasureVer((v) => v + 1);
  }, []);

  const handleToggleTool = useCallback((id: string, expanded: boolean) => {
    setExpandedTools((prev) => ({ ...prev, [id]: expanded }));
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

  // Reuse the same visible message as heights settle, activity filters change or history arrives.
  const previous = useRef({ threadKey, messages, displayLevel, layout, gap: 0 });
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const prev = previous.current;
    const gap = hasOlderHistory ? el.querySelector<HTMLElement>('.tl-history-gap')?.offsetHeight || 0 : 0;
    previous.current = { threadKey, messages, displayLevel, layout, gap };
    if (prev.threadKey !== threadKey) return;
    // (text being selected at the end stays under the pointer)
    if (stickBottomRef.current && !pinnedRange) {
      el.scrollTop = el.scrollHeight;
      setScrollTop(el.scrollTop);
      return;
    }
    if (!prev.messages.length || !messages.length) return;
    const filtered = prev.displayLevel !== displayLevel;
    const added = messages.length - prev.messages.length;
    const prepended = !filtered && added > 0 && messages[added].id === prev.messages[0].id;
    if (!filtered && !prepended && added > 0 && messages[prev.messages.length - 1].id === prev.messages[prev.messages.length - 1].id) {
      setUnreadCount((c) => c + added);
    }
    if (jumpTarget.current !== null) return;
    const top = scrollTop - prev.gap;
    let anchor = rowAt(prev.layout.offsets, top);
    // A page inserted above the reader can leave part of an unmeasured row at the
    // top. Anchor its visible neighbour until that row has its real height.
    if (prev.layout.offsets[anchor] < top && anchor + 1 < prev.messages.length &&
        prev.layout.offsets[anchor + 1] < top + viewportH) anchor++;
    let next = prepended ? anchor + added : anchor;
    if (filtered) {
      const indices = new Map(messages.map((m, i) => [m.id, i]));
      while (anchor > 0 && !indices.has(prev.messages[anchor].id)) anchor--;
      next = indices.get(prev.messages[anchor].id) ?? -1;
    }
    if (next >= 0 && messages[next]?.id === prev.messages[anchor].id) {
      const delta = layout.offsets[next] - prev.layout.offsets[anchor] + gap - prev.gap;
      if (delta) {
        el.scrollTop = scrollTop + delta;
        setScrollTop(el.scrollTop);
      }
    }
  }, [threadKey, messages, displayLevel, layout, viewportH, hasOlderHistory]);

  const scrollToIndex = useCallback(
    (index: number) => {
      if (!scrollRef.current || messages.length === 0) return;
      const idx = Math.max(0, Math.min(messages.length - 1, index));
      const el = scrollRef.current;
      const targetTop = Math.max(0, layout.offsets[idx] - JUMP_ROOM);
      stickBottomRef.current = false;
      setShowJumpBottom(true);
      // A long animated scroll would mount every intervening viewport.
      jumpTarget.current = idx;
      el.scrollTop = targetTop;
      setScrollTop(el.scrollTop);
    },
    [layout, messages.length],
  );

  // Jump to explicit search match index
  useLayoutEffect(() => {
    if (!jumpRequest) return;
    scrollToIndex(jumpRequest.index);
  }, [jumpRequest?.nonce]);

  useLayoutEffect(() => {
    const idx = jumpTarget.current;
    const el = scrollRef.current;
    if (idx === null || !el) return;
    const row = el.querySelector<HTMLElement>(`[data-msg-idx="${idx}"]`);
    if (!row) return;
    jumpTarget.current = null;
    const delta = row.getBoundingClientRect().top - el.getBoundingClientRect().top - JUMP_ROOM;
    el.scrollTop += delta;
    setScrollTop(el.scrollTop);
  });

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
    const animate = el.scrollHeight - el.scrollTop < 3 * el.clientHeight && !matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.scrollTo({ top: el.scrollHeight, behavior: animate ? 'smooth' : 'auto' });
    if (!animate) setScrollTop(el.scrollTop);
  };

  // Timeline minimap ticks (user prompts & approval/error landmarks)
  const minimapTicks = useMemo(() => {
    const out: Array<{ idx: number; kind: 'user' | 'ask' | 'error'; label: string; turnNum?: number }> = [];
    let turnNum = 0;
    const allTicks: Array<{ idx: number; kind: 'user' | 'ask' | 'error'; label: string; turnNum?: number }> = [];
    for (let i = 0; i < messages.length; i++) {
      const m = messages[i];
      if (m.role === 'user') {
        turnNum += 1;
        allTicks.push({ idx: i, kind: 'user', turnNum, label: `第 ${turnNum} 轮：${m.text.slice(0, 40) || '提问'}` });
      } else if (m.role === 'ask' || m.role === 'error') {
        allTicks.push({ idx: i, kind: m.role, label: m.title || m.text.slice(0, 40) });
      }
    }
    const tail = allTicks.length > 40 ? allTicks.slice(-40) : allTicks;
    out.push(...tail);
    return out.length >= 3 ? out : [];
  }, [messages]);

  // Turn indices for reading progress indicator & quick turn-to-turn jumping (`Alt+Up` / `Alt+Down`).
  const turnIndices = useMemo(() => {
    const indices: number[] = [];
    for (let i = 0; i < messages.length; i++) {
      if (messages[i].role === 'user') indices.push(i);
    }
    return indices;
  }, [messages]);

  const topVisibleIdx = messages.length > 0 ? rowAt(layout.offsets, scrollTop + 28) : 0;
  const currentTurnPos = useMemo(() => {
    if (turnIndices.length === 0) return -1;
    let pos = 0;
    for (let i = 0; i < turnIndices.length; i++) {
      if (turnIndices[i] <= topVisibleIdx) pos = i;
      else break;
    }
    return pos;
  }, [turnIndices, topVisibleIdx]);

  const stepTurn = useCallback(
    (delta: number) => {
      if (turnIndices.length === 0) return;
      const base = currentTurnPos < 0 ? 0 : currentTurnPos;
      const next = Math.max(0, Math.min(turnIndices.length - 1, base + delta));
      scrollToIndex(turnIndices[next]);
    },
    [turnIndices, currentTurnPos, scrollToIndex],
  );

  useEffect(() => {
    if (turnIndices.length < 2) return;
    const onTurnKey = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.isComposing || e.defaultPrevented) return;
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      if (modalOpen()) return;
      const owner = scrollRef.current?.closest('.thread');
      if (!owner?.getClientRects().length || document.hidden) return;
      if (owner.closest('.split') && !owner.contains(document.activeElement)) return;
      e.preventDefault();
      stepTurn(e.key === 'ArrowUp' ? -1 : 1);
    };
    window.addEventListener('keydown', onTurnKey);
    return () => window.removeEventListener('keydown', onTurnKey);
  }, [turnIndices.length, stepTurn]);

  // Compute rendered range (direct below threshold, windowed + selection-pinned above threshold)
  const useVirtual = messages.length >= VIRTUAL_THRESHOLD;
  let startIdx = 0;
  let endIdx = messages.length - 1;
  if (useVirtual && messages.length > 0) {
    const minY = Math.max(0, scrollTop - OVERSCAN_PX);
    const maxY = scrollTop + viewportH + OVERSCAN_PX;
    startIdx = rowAt(layout.offsets, minY);
    endIdx = startIdx;
    while (endIdx < messages.length - 1 && layout.offsets[endIdx] < maxY) {
      endIdx++;
    }
  }

  // Keep selected text mounted, without mounting the entire gap to a distant viewport.
  const ranges = [[startIdx, endIdx]];
  if (useVirtual && pinnedRange && pinnedRange[0] < messages.length) {
    const [a, b] = pinnedRange;
    if (b < startIdx - 1) ranges.unshift([a, b]);
    else if (a > endIdx + 1) ranges.push([a, Math.min(b, messages.length - 1)]);
    else ranges[0] = [Math.min(a, startIdx), Math.min(messages.length - 1, Math.max(b, endIdx))];
  }
  const rows = [];
  let cursor = 0;
  const padTo = (index: number) => {
    const height = layout.offsets[index] - layout.offsets[cursor];
    if (height > 0) rows.push(<div key={`pad:${index}`} style={{ height: `${height}px`, flex: 'none' }} aria-hidden="true" />);
  };
  for (const [start, end] of ranges) {
    padTo(start);
    for (let i = start; i <= end; i++) {
      const m = messages[i];
      rows.push(
        <TimelineRow
          key={m.id}
          threadKey={threadKey}
          item={m}
          index={i}
          streaming={isBusy && i === messages.length - 1}
          expanded={expandedTools[m.id] ?? (highlightIndex === i && (m.role === 'tool' || m.role === 'relayed'))}
          thoughtExpanded={expandedThoughts[m.id]}
          highlighted={highlightIndex === i}
          onToggleTool={handleToggleTool}
          onToggleThought={handleToggleThought}
          onAnswer={onAnswer}
          onOpenTask={onOpenTask}
          onQuote={onQuote}
          onMeasure={useVirtual ? handleMeasure : undefined}
        />,
      );
    }
    cursor = end + 1;
  }
  padTo(messages.length);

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
          <div class="tl-inner">{rows}</div>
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
          {minimapTicks.map((tick, tIdx) => {
            const nextTickIdx = tIdx + 1 < minimapTicks.length ? minimapTicks[tIdx + 1].idx : messages.length;
            const isCurrent = topVisibleIdx >= tick.idx && topVisibleIdx < nextTickIdx;
            return (
              <button
                key={tick.idx}
                type="button"
                class={`tl-tick is-${tick.kind}${isCurrent ? ' is-current' : ''}`}
                title={tick.label}
                aria-label={`跳转到：${tick.label}`}
                aria-current={isCurrent ? 'location' : undefined}
                onClick={() => scrollToIndex(tick.idx)}
              />
            );
          })}
        </nav>
      )}

      {showJumpBottom && messages.length > 0 && (
        <div class="tl-float-nav" role="navigation" aria-label="长输出快速定位">
          {turnIndices.length >= 2 && (
            <div class="tl-turn-stepper">
              <button
                type="button"
                class="tl-step-btn"
                disabled={currentTurnPos <= 0}
                title="跳到上一轮提问 (Alt+↑)"
                aria-label="上一轮"
                onClick={() => stepTurn(-1)}
              >
                ↑
              </button>
              <span class="tl-turn-pos" title="当前阅读进度">
                {Math.max(1, currentTurnPos + 1)}/{turnIndices.length} 轮
              </span>
              <button
                type="button"
                class="tl-step-btn"
                disabled={currentTurnPos >= turnIndices.length - 1}
                title="跳到下一轮提问 (Alt+↓)"
                aria-label="下一轮"
                onClick={() => stepTurn(1)}
              >
                ↓
              </button>
            </div>
          )}
          <button type="button" class="jump-bottom-pill" onClick={jumpToBottom}>
            ↓ {unreadCount > 0 ? `${unreadCount} 条新消息` : '回到底部'}
          </button>
        </div>
      )}
    </div>
  );
}
