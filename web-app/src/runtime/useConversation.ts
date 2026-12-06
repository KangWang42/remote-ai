import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { API_BASE, fetchTerminalChunks, fetchThreadHistoryWindow, readConversation } from './api';
import { ChatTimelineReducer, parseTranscriptMessages } from './chatParser';
import { getConsoleRpcHub } from './rpcTransport';
import { ThreadCache } from './threadCache';
import type { Thread } from './threads';
import type { ChatChunk, ChatMessageItem } from './types';
import { consoleStreamStore } from './uiPrimitives';

const cache = new ThreadCache(16);

/** Where a conversation's words are read from now: a chat's events, or the computer's record of it. */
export function sourceOf(t: Thread | null): string {
  if (!t) return '';
  if (t.runtime === 'chat' && t.terminal) return `chat:${t.terminal.id}`;
  if (t.runtime === 'screen') return '';
  return t.session ? `rec:${t.tool}:${t.session}` : '';
}

export interface Conversation {
  source: string;
  messages: ChatMessageItem[];
  phase: ChatTimelineReducer['phase'];
  asked: number;
  loading: boolean;
  /** True when the live thread has earlier chunks before the active tail window (detach gap). */
  hasOlderHistory: boolean;
  loadingOlder: boolean;
  loadOlderHistory: () => Promise<void>;
  /** Why it cannot be read, where it cannot. */
  problem: string;
  scroll: { top: number; stick: boolean };
  saveScroll: (top: number, stick: boolean) => void;
}

/**
 * The messages of a conversation, kept up to date:
 * - For live chat threads, uses multiplexed WS RPC v2 (`thread.subscribe`, 50ms coalesced pushes)
 *   with automatic transparent fallback to HTTP long-poll (`/api/terminal?wait=15`).
 * - Mirrors streaming tail updates into `consoleStreamStore` (Tier 3 leaf) and tracks detached history gaps.
 * - Keeps per-source state cached so switching threads renders immediately at the saved scroll position.
 */
export function useConversation(t: Thread | null): Conversation {
  const source = sourceOf(t);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState('');
  const [phase, setPhase] = useState<ChatTimelineReducer['phase']>(null);
  const [asked, setAsked] = useState(0);
  const [hasOlderHistory, setHasOlderHistory] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const oldestSeqRef = useRef(0);
  const thread = useRef(t);
  thread.current = t;

  const mirrorTailToLeafStore = (src: string, list: ChatMessageItem[]) => {
    if (list.length === 0) return;
    const tail = list[list.length - 1];
    if (tail && (tail.role === 'assistant' || tail.role === 'thought')) {
      consoleStreamStore.setItemText(src, tail.id, tail.text);
    }
  };

  useEffect(() => {
    setProblem('');
    setAsked(0);
    setHasOlderHistory(false);
    setLoadingOlder(false);
    oldestSeqRef.current = 0;
    setPhase(cache.get(source)?.reducer.phase || null);
    if (!source) {
      setMessages([]);
      setLoading(false);
      return;
    }
    const kept = cache.get(source);
    setMessages(kept?.messages || []);
    setLoading(!kept || kept.messages.length === 0);
    let alive = true;
    const stop = new AbortController();

    if (source.startsWith('chat:')) {
      const terminal = source.slice(5);
      const reducer = kept?.reducer || new ChatTimelineReducer();
      let after = kept?.after || 0;
      let deferred: ChatMessageItem[] | null = null;
      let unsubscribeRpc: (() => void) | null = null;

      const applyReply = (reply: { chunks?: ChatChunk[]; after?: number; reset?: boolean; terminal?: any }) => {
        if (!alive) return false;
        const chunks = reply.chunks || [];
        if (chunks.length > 0 && oldestSeqRef.current === 0) {
          oldestSeqRef.current = chunks[0].seq;
        }
        const next = reply.reset
          ? reducer.reset(chunks)
          : chunks.length
            ? reducer.append(chunks)
            : reducer.snapshot();
        after = reply.after || after;
        cache.upsert(source, { after, reducer, messages: next });
        mirrorTailToLeafStore(source, next);
        const urgent =
          reply.reset ||
          reply.terminal?.state === 'closed' ||
          reducer.phase?.state === 'confirm' ||
          reducer.phase?.state === 'ended' ||
          reducer.phase?.state === 'failed';
        if (document.hidden && !urgent) {
          deferred = next;
          setPhase(reducer.phase);
        } else {
          deferred = null;
          setPhase(reducer.phase);
          setMessages(next);
          setLoading(false);
        }
        return reply.terminal?.state === 'closed';
      };

      const flushVisible = () => {
        if (!alive || document.hidden || !deferred) return;
        const snap = deferred;
        deferred = null;
        setPhase(reducer.phase);
        setMessages(snap);
        setLoading(false);
      };
      document.addEventListener('visibilitychange', flushVisible);

      (async () => {
        // Attempt multiplexed WS RPC v2 push stream first; fall back seamlessly to HTTP long-poll.
        const hub = getConsoleRpcHub(API_BASE);
        const sub = await hub.subscribeThread(terminal, after, (push) => {
          applyReply(push);
        });
        if (!alive) {
          sub?.unsubscribe();
          return;
        }
        if (sub) {
          unsubscribeRpc = sub.unsubscribe;
          const closed = applyReply(sub.initial || {});
          if (oldestSeqRef.current > 1) {
            setHasOlderHistory(true);
          }
          if (closed) {
            sub.unsubscribe();
            unsubscribeRpc = null;
          }
          return;
        }

        // Fallback: HTTP long-poll compatible with v1 relays.
        while (alive) {
          try {
            const reply = await fetchTerminalChunks(terminal, after, after === 0 ? 0 : 15, stop.signal);
            if (!alive) return;
            const closed = applyReply(reply);
            if (closed) return;
          } catch (err: any) {
            if (!alive || err?.name === 'AbortError') return;
            setLoading(false);
            await new Promise((r) => window.setTimeout(r, 1500));
          }
        }
      })();

      return () => {
        alive = false;
        stop.abort();
        unsubscribeRpc?.();
        document.removeEventListener('visibilitychange', flushVisible);
      };
    } else {
      const read = async () => {
        const now = thread.current;
        if (!now || !now.session) return;
        try {
          const reply = await readConversation(now.tool, now.session, now.project, now.folder);
          if (!alive) return;
          if (reply?.unsupported) {
            setProblem('这个工具的记录不能在这里阅读');
            setMessages([]);
          } else {
            const next = parseTranscriptMessages(reply);
            setAsked(Number(reply.asked) || 0);
            cache.upsert(source, { messages: next });
            setMessages(next);
          }
        } catch (err: any) {
          if (alive) setProblem(err?.message || '读不到这段对话');
        } finally {
          if (alive) setLoading(false);
        }
      };
      read();
      const timer = window.setInterval(read, 4000);
      return () => {
        alive = false;
        window.clearInterval(timer);
      };
    }
  }, [source]);

  const loadOlderHistory = useCallback(async () => {
    if (!source.startsWith('chat:') || loadingOlder || oldestSeqRef.current <= 1) return;
    setLoadingOlder(true);
    try {
      const terminal = source.slice(5);
      const page = await fetchThreadHistoryWindow(terminal, 60, oldestSeqRef.current);
      if (!page || page.chunks.length === 0) {
        setHasOlderHistory(false);
        return;
      }
      oldestSeqRef.current = page.oldestSeq || Math.min(oldestSeqRef.current, page.chunks[0].seq);
      setHasOlderHistory(page.hasMoreBefore);
      const olderReducer = new ChatTimelineReducer();
      const olderItems = olderReducer.reset(page.chunks);
      if (olderItems.length > 0) {
        setMessages((prev) => {
          const seenIds = new Set(prev.map((m) => m.id));
          const uniqueOlder = olderItems.filter((m) => !seenIds.has(m.id));
          return uniqueOlder.length ? [...uniqueOlder, ...prev] : prev;
        });
      }
    } finally {
      setLoadingOlder(false);
    }
  }, [source, loadingOlder]);

  const kept = cache.get(source);
  return {
    source,
    messages,
    phase,
    asked,
    loading,
    hasOlderHistory,
    loadingOlder,
    loadOlderHistory,
    problem,
    scroll: { top: kept?.scrollTop || 0, stick: kept?.stickBottom ?? true },
    saveScroll: (top, stick) => cache.saveScroll(source, top, stick),
  };
}
