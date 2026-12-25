import { useMemo, useRef, useState } from 'preact/hooks';
import * as act from '../runtime/actions';
import { canSteer, chatOutbox, usePending } from '../runtime/chatOutbox';
import { formatRelativeTime, normalizeMs } from '../runtime/time';
import { canSay, canStop, runtimeLabel, type Thread, type ThreadModel } from '../runtime/threads';
import { useConversation } from '../runtime/useConversation';
import { toolBadgeStyle, toolLabel, toolMeta } from '../runtime/types';
import { useVisibleAnimation } from '../runtime/uiPrimitives';
import { RunStatus } from './RunStatus';
import { MarkdownView } from './MarkdownView';

type BoardScope = 'active' | 'attention' | 'running' | 'open';

interface Props {
  model: ThreadModel;
  onOpen: (t: Thread) => void;
  onNew: (dir?: string) => void;
  onChanged: () => void;
  onToast?: (text: string, bad?: boolean) => void;
}

/**
 * Multi-conversation live board ("并行看板"): watch multiple active AI threads side-by-side,
 * approve permission prompts inline, stop busy turns, manage queued follow-ups, or send immediately.
 */
export function BoardView({ model, onOpen, onNew, onChanged, onToast }: Props) {
  const [scope, setScope] = useState<BoardScope>('active');
  const [cols, setCols] = useState<2 | 3>(() => (window.innerWidth >= 1520 ? 3 : 2));
  const [pinnedKeys, setPinnedKeys] = useState<string[]>([]);
  const [pickingMore, setPickingMore] = useState(false);

  const activeThreads = useMemo(
    () => [...model.urgent, ...model.running, ...model.done, ...model.open],
    [model.urgent, model.running, model.done, model.open],
  );

  const extraPinned = useMemo(() => {
    const activeKeys = new Set(activeThreads.map((t) => t.key));
    return pinnedKeys
      .map((k) => model.byKey.get(k))
      .filter((t): t is Thread => Boolean(t && !activeKeys.has(t.key)));
  }, [activeThreads, pinnedKeys, model.byKey]);

  const visible = useMemo(() => {
    if (scope === 'attention') return model.attention;
    if (scope === 'running') return model.running;
    if (scope === 'open') return model.open;
    return [...activeThreads, ...extraPinned];
  }, [scope, activeThreads, extraPinned, model.attention, model.running, model.open]);

  const totalBoardCount = activeThreads.length + extraPinned.length;

  const sections = useMemo(() => {
    if (scope !== 'active') return null;
    const urgent = visible.filter((t) => t.needs === 'confirm' || t.needs === 'failed');
    const running = visible.filter((t) => !(t.needs === 'confirm' || t.needs === 'failed') && t.busy);
    const ready = visible.filter((t) => !(t.needs === 'confirm' || t.needs === 'failed') && !t.busy);
    const groups = [
      { key: 'urgent', title: '需要你处理', tone: 'bad', items: urgent },
      { key: 'running', title: '正在运行', tone: 'busy', items: running },
      { key: 'ready', title: '已完成与已打开', tone: 'open', items: ready },
    ].filter((g) => g.items.length > 0);
    return groups.length >= 2 ? groups : null;
  }, [scope, visible]);

  const recentSaved = useMemo(
    () => model.saved.filter((t) => !pinnedKeys.includes(t.key)).slice(0, 6),
    [model.saved, pinnedKeys],
  );

  const addToBoard = (key: string) => {
    setPinnedKeys((prev) => (prev.includes(key) ? prev : [...prev, key]));
  };
  const removeFromBoard = (key: string) => {
    setPinnedKeys((prev) => prev.filter((k) => k !== key));
  };

  const renderTile = (t: Thread) => (
    <BoardTile
      key={t.key}
      thread={t}
      removable={pinnedKeys.includes(t.key)}
      onOpen={() => onOpen(t)}
      onRemove={() => removeFromBoard(t.key)}
      onChanged={onChanged}
      onToast={onToast}
    />
  );

  return (
    <main class="board-page">
      <header class="board-head">
        <div class="board-head-text">
          <h1>并行看板</h1>
          <div class="board-glance" aria-label="当前活跃状态总览">
            {model.urgent.length > 0 && (
              <button type="button" class="glance-pill is-bad" onClick={() => setScope('attention')}>
                <span class="hc-dot" aria-hidden="true" />
                待确认 / 出错 {model.urgent.length}
              </button>
            )}
            {model.running.length > 0 && (
              <button type="button" class="glance-pill is-busy" onClick={() => setScope('running')}>
                <span class="hc-dot" aria-hidden="true" />
                运行中 {model.running.length}
              </button>
            )}
            {model.done.length > 0 && (
              <button type="button" class="glance-pill is-good" onClick={() => setScope('attention')}>
                <span class="hc-dot" aria-hidden="true" />
                刚完成 {model.done.length}
              </button>
            )}
            {model.open.length > 0 && (
              <button type="button" class="glance-pill is-open" onClick={() => setScope('open')}>
                <span class="hc-dot" aria-hidden="true" />
                已打开 {model.open.length}
              </button>
            )}
            {activeThreads.length === 0 && (
              <span class="home-sub">同屏监控多段活跃对话，直接审批确认、停止或派发指令</span>
            )}
          </div>
        </div>
        <div class="board-head-acts">
          <div class="seg" role="tablist" aria-label="看板范围">
            <button
              type="button"
              role="tab"
              aria-selected={scope === 'active'}
              class={scope === 'active' ? 'on' : ''}
              onClick={() => setScope('active')}
            >
              全部活跃 ({totalBoardCount})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === 'attention'}
              class={scope === 'attention' ? 'on' : ''}
              onClick={() => setScope('attention')}
            >
              待处理 ({model.attention.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === 'running'}
              class={scope === 'running' ? 'on' : ''}
              onClick={() => setScope('running')}
            >
              运行中 ({model.running.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === 'open'}
              class={scope === 'open' ? 'on' : ''}
              onClick={() => setScope('open')}
            >
              已打开 ({model.open.length})
            </button>
          </div>
          <div class="seg small board-cols" role="group" aria-label="列数">
            <button type="button" class={cols === 2 ? 'on' : ''} onClick={() => setCols(2)}>
              2 列
            </button>
            <button type="button" class={cols === 3 ? 'on' : ''} onClick={() => setCols(3)}>
              3 列
            </button>
          </div>
          {recentSaved.length > 0 && visible.length > 0 && (
            <button
              type="button"
              class={`btn quiet small${pickingMore ? ' is-on' : ''}`}
              onClick={() => setPickingMore((v) => !v)}
            >
              {pickingMore ? '收起列表' : '+ 加入对话'}
            </button>
          )}
          <button type="button" class="btn primary small" onClick={() => onNew()}>
            新建对话
          </button>
        </div>
      </header>

      <div class="board-scroll">
        {visible.length === 0 ? (
          <div class="board-empty">
            <div class="board-empty-card">
              <h2>
                当前没有
                {scope === 'attention' ? '待处理的' : scope === 'running' ? '正在运行的' : scope === 'open' ? '已打开的' : '活跃的'}
                对话
              </h2>
              <p>
                启动多个 AI 对话后，这里会自动按状态分组展示，方便半秒分辨谁在跑、谁卡在确认、谁已就绪。
              </p>
              <div class="row-btns center">
                <button type="button" class="btn primary" onClick={() => onNew()}>
                  新建对话
                </button>
                {scope !== 'active' && activeThreads.length > 0 && (
                  <button type="button" class="btn quiet" onClick={() => setScope('active')}>
                    查看全部活跃 ({activeThreads.length})
                  </button>
                )}
              </div>
            </div>

            {recentSaved.length > 0 && (
              <section class="board-recent">
                <div class="home-sec-head">
                  <h2>从最近对话加入看板</h2>
                  <span class="sec-count">{recentSaved.length}</span>
                </div>
                <div class="home-list-card">
                  {recentSaved.map((t) => {
                    const meta = toolMeta(t.tool);
                    return (
                      <div key={t.key} class="home-list-row">
                        <span class="tool-mark" style={toolBadgeStyle(t.tool)} title={meta.label}>
                          {meta.mono}
                        </span>
                        <span class="hl-main">
                          <span class="hl-title">{t.title}</span>
                          {t.preview && <span class="hl-preview">{t.preview}</span>}
                        </span>
                        <span class="hl-proj">{t.project || '未归项目'}</span>
                        <button type="button" class="btn quiet small" onClick={() => addToBoard(t.key)}>
                          加入看板
                        </button>
                        <button type="button" class="link-btn" onClick={() => onOpen(t)}>
                          打开
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>
            )}
          </div>
        ) : (
          <>
            {pickingMore && recentSaved.length > 0 && (
              <div class="board-picker">
                <span class="board-picker-label">点击加入看板：</span>
                {recentSaved.map((t) => (
                  <button
                    key={t.key}
                    type="button"
                    class="chip"
                    onClick={() => {
                      addToBoard(t.key);
                      if (recentSaved.length <= 1) setPickingMore(false);
                    }}
                  >
                    <span class="tool-mark tiny" style={toolBadgeStyle(t.tool)}>
                      {toolMeta(t.tool).mono}
                    </span>
                    {t.title}
                  </button>
                ))}
              </div>
            )}
            {sections ? (
              <div class="board-sections">
                {sections.map((sec) => (
                  <section key={sec.key} class="board-section">
                    <div class="board-sec-head">
                      <h2>{sec.title}</h2>
                      <span class={`sec-count is-${sec.tone}`}>{sec.items.length}</span>
                    </div>
                    <div class={`board-grid cols-${cols}`}>{sec.items.map(renderTile)}</div>
                  </section>
                ))}
              </div>
            ) : (
              <div class={`board-grid cols-${cols}`}>{visible.map(renderTile)}</div>
            )}
          </>
        )}
      </div>
    </main>
  );
}

function BoardTile({
  thread: t,
  removable,
  onOpen,
  onRemove,
  onChanged,
  onToast,
}: {
  thread: Thread;
  removable: boolean;
  onOpen: () => void;
  onRemove: () => void;
  onChanged: () => void;
  onToast?: (text: string, bad?: boolean) => void;
}) {
  const tileRef = useRef<HTMLElement | null>(null);
  const inView = useVisibleAnimation(tileRef, false);
  // Defer live stream subscription for offscreen tiles to keep board network & CPU lean.
  const shouldLoadStream = inView || t.needs === 'confirm';
  const conv = useConversation(shouldLoadStream ? t : null);
  const pending = usePending(t.terminal?.id || '', conv.messages);
  const waitingPending = pending.filter((m) => m.state === 'waiting');
  const pausedPending = pending.filter((m) => m.state === 'paused');

  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [answering, setAnswering] = useState(false);

  const meta = toolMeta(t.tool);
  const livePhase = t.runtime === 'chat' ? conv.phase : null;
  const overviewConfirm =
    t.needs === 'confirm' || Boolean(t.terminal?.ask?.trim()) || Boolean(t.record?.ask);
  const phase =
    t.runtime === 'idle'
      ? t.needs === 'failed'
        ? 'failed'
        : 'ended'
      : overviewConfirm
        ? 'confirm'
        : livePhase?.state ||
          (t.terminal?.state === 'starting' ? 'starting' : t.busy ? 'busy' : 'idle');
  const since = normalizeMs(t.runtime === 'elsewhere' ? conv.asked : livePhase?.at || t.terminal?.phase_at);
  const working = phase === 'busy' || phase === 'starting';
  const stop = canStop(t);
  const say = canSay(t);
  const place = runtimeLabel(t);

  const activeAsk = useMemo(() => {
    for (let i = conv.messages.length - 1; i >= 0; i--) {
      const m = conv.messages[i];
      if (m.role === 'ask') {
        return {
          id: m.askId || m.id,
          title: m.title || '等待确认',
          text: m.text || t.preview,
          options:
            m.options && m.options.length > 0
              ? m.options
              : [
                  { id: 'allow', label: '允许' },
                  { id: 'deny', label: '拒绝' },
                ],
        };
      }
    }
    const sa = t.runtime === 'elsewhere' ? t.record?.ask || null : null;
    if (sa) {
      return {
        id: sa.id,
        title: '等待确认',
        text: sa.text || t.preview,
        options:
          sa.options && sa.options.length > 0
            ? sa.options
            : [
                { id: 'allow', label: '允许' },
                { id: 'deny', label: '拒绝' },
              ],
      };
    }
    const termAsk = (t.terminal?.ask || '').trim() || (t.terminal?.asks || []).join('\n').trim();
    if (phase === 'confirm' && termAsk) {
      return {
        id: '',
        title: '等待你的确认',
        text: termAsk,
        pendingDetail: t.runtime === 'chat',
        options:
          t.runtime === 'chat'
            ? []
            : [
                { id: 'allow', label: '允许一次' },
                { id: 'deny', label: '拒绝' },
              ],
      };
    }
    return null;
  }, [conv.messages, t.runtime, t.record?.ask, t.terminal?.ask, t.terminal?.asks, t.terminal?.id, t.key, t.preview, phase]);

  const recentItems = useMemo(() => {
    return conv.messages
      .filter((m) => m.role === 'user' || m.role === 'assistant' || m.role === 'tool' || m.role === 'error')
      .slice(-3);
  }, [conv.messages]);

  const statusInfo =
    phase === 'confirm'
      ? { label: '等你确认', cls: 'st-bad', tone: 'is-alert', pulse: false }
      : working
        ? { label: '运行中', cls: 'st-busy', tone: 'is-busy', pulse: true }
        : phase === 'failed'
          ? { label: '出错', cls: 'st-bad', tone: 'is-alert', pulse: false }
          : t.needs === 'done'
            ? { label: '已完成', cls: 'st-good', tone: 'is-done', pulse: false }
            : t.runtime !== 'idle'
              ? { label: place ? `空闲 · ${place}` : '已打开', cls: 'st-open', tone: 'is-open', pulse: false }
              : { label: '已保存', cls: 'st-idle', tone: '', pulse: false };

  const canQueue = t.runtime === 'chat' && Boolean(t.terminal) && working;
  const isQueueAction = canQueue && (phase === 'starting' || !canSteer(t));
  const stopping = chatOutbox.isStopping(t.terminal?.id || '');

  const submitQuick = async (e: Event, queue = isQueueAction) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || sending || stopping || !say.ok || phase === 'confirm') return;
    setSending(true);
    try {
      if (queue && t.terminal) {
        chatOutbox.enqueue(t, text, []);
        onToast?.(`已加入“${t.title}”的待发队列，本轮结束后发出`);
      } else if (t.runtime === 'chat' && t.terminal) {
        await chatOutbox.sendNow(t, text, []);
        onChanged();
      } else {
        await act.say(t, text, []);
        onChanged();
      }
      setDraft('');
    } catch (err: any) {
      onToast?.(err?.message || '发送失败', true);
    } finally {
      setSending(false);
    }
  };

  const stopAndSendQuick = async () => {
    const text = draft.trim();
    if (!text || sending || !t.terminal || !stop.ok) return;
    setSending(true);
    try {
      await chatOutbox.interrupt(t, { text, pictures: [] });
      setDraft('');
      onChanged();
    } catch (err: any) {
      onToast?.(err?.message || '停止并发送失败', true);
    } finally {
      setSending(false);
    }
  };

  const flushWaitingNow = async () => {
    if (!t.terminal || sending) return;
    setSending(true);
    try {
      const group = waitingPending.length > 0 ? 'waiting' : 'paused';
      if (working) await chatOutbox.interrupt(t, 'batch', group);
      else await chatOutbox.flush(t, [group]);
      onChanged();
    } catch (err: any) {
      onToast?.(err?.message || '发送待发队列失败', true);
    } finally {
      setSending(false);
    }
  };

  const handleStop = async () => {
    try {
      if (t.runtime === 'chat' && t.terminal) await chatOutbox.interrupt(t);
      else await act.stop(t);
      onToast?.(`已请求停止“${t.title}”`);
      onChanged();
    } catch (err: any) {
      onToast?.(err?.message || '停止失败', true);
    }
  };

  const handleAnswer = async (decision: string) => {
    if (!activeAsk || answering) return;
    setAnswering(true);
    try {
      await act.answer(t, activeAsk.id, decision);
      onChanged();
    } catch (err: any) {
      onToast?.(err?.message || '提交确认失败', true);
    } finally {
      setAnswering(false);
    }
  };

  return (
    <article ref={tileRef} class={`board-tile ${statusInfo.tone}`}>
      <div class="board-tile-head">
        <button type="button" class="board-tile-title" onClick={onOpen} title={`打开完整对话：${t.title}`}>
          <span class="tool-mark" style={toolBadgeStyle(t.tool)} title={meta.label} aria-hidden="true">
            {meta.mono}
          </span>
          <span class="bt-meta">
            <strong>{t.title}</strong>
            <span>
              {t.project || '未归项目'} · {toolLabel(t.tool)} · {formatRelativeTime(t.at)}
            </span>
          </span>
        </button>
        <div class="board-tile-right">
          <span class={`hc-status ${statusInfo.cls}${statusInfo.pulse ? ' is-pulse' : ''}`}>
            <span class="hc-dot" aria-hidden="true" />
            {statusInfo.label}
          </span>
        </div>
      </div>

      <div class="board-tile-status">
        <RunStatus
          key={t.terminal?.id || t.key}
          phase={phase}
          since={since}
          workingMode={livePhase ? livePhase.workingMode : t.terminal?.working_mode}
        />
        <span class="board-tile-acts">
          {stop.ok && (
            <button type="button" class="link-btn danger-link" disabled={sending || stopping} onClick={handleStop}>
              停止
            </button>
          )}
          <button type="button" class="link-btn" onClick={onOpen}>
            打开
          </button>
          {removable && (
            <button type="button" class="link-btn muted-link" onClick={onRemove} title="从看板移出">
              移出
            </button>
          )}
        </span>
      </div>

      <div class="board-tile-body">
        {t.runtime === 'screen' ? (
          <div class="board-screen-note">
            <span>正在终端界面中运行</span>
            <button type="button" class="btn quiet small" onClick={onOpen}>
              打开终端查看
            </button>
          </div>
        ) : activeAsk ? (
          <div class="board-ask">
            <div class="board-ask-title">{activeAsk.title || '需要你的确认'}</div>
            <pre class="board-ask-text">{activeAsk.text || t.preview}</pre>
            <div class="board-ask-acts">
              {activeAsk.options.length > 0 ? (
                activeAsk.options.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    class={`btn ${opt.id === 'deny' ? 'quiet' : 'primary'} small`}
                    disabled={answering}
                    onClick={() => handleAnswer(opt.id)}
                  >
                    {opt.label}
                  </button>
                ))
              ) : (
                <button type="button" class="btn primary small" onClick={onOpen}>
                  前往对话页确认
                </button>
              )}
            </div>
          </div>
        ) : !shouldLoadStream ? (
          <div class="board-placeholder">{t.preview || '滚动至视口后加载最新内容…'}</div>
        ) : conv.loading && recentItems.length === 0 ? (
          <div class="board-placeholder">{t.preview || '正在读取最新进度…'}</div>
        ) : recentItems.length === 0 ? (
          <div class="board-placeholder">{t.preview || '等待开始对话…'}</div>
        ) : (
          <div class="board-feed">
            {recentItems.map((m, idx) => (
              <div key={m.id || idx} class={`bf-item role-${m.role}`}>
                <span class="bf-tag">
                  {m.role === 'user' ? '我' : m.role === 'tool' ? m.title || '步骤' : m.role === 'error' ? '错误' : meta.short}
                </span>
                <div class="bf-text">
                  {m.role === 'assistant' && m.text ? (
                    <MarkdownView text={m.text} />
                  ) : (
                    (m.text || m.output || m.title || '').trim() || '…'
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {(waitingPending.length > 0 || pausedPending.length > 0) && t.terminal && (
        <div class="board-pending-strip" role="status" aria-live="polite">
          <span class="bps-text">
            {waitingPending.length > 0
              ? `待发 ${waitingPending.length} 条（本轮结束后发出）`
              : `已暂停待发 ${pausedPending.length} 条`}
          </span>
          <span class="bps-acts">
            <button type="button" class="link-btn" disabled={sending || stopping || !say.ok || t.runtime !== 'chat' || phase === 'confirm' || phase === 'starting'} onClick={flushWaitingNow}>
              {working ? '停并发' : '立即发'}
            </button>
            <button
              type="button"
              class="link-btn muted-link"
              disabled={sending}
              onClick={() => chatOutbox.clearDrafts(t.terminal!.id)}
            >
              清空
            </button>
          </span>
        </div>
      )}

      {t.runtime !== 'screen' && phase !== 'confirm' && (
        <form class="board-reply" onSubmit={submitQuick}>
          <input
            type="text"
            aria-label={isQueueAction ? `为“${t.title}”加入待发指令` : `向“${t.title}”发送指令`}
            value={draft}
            disabled={!say.ok || sending || phase === 'confirm'}
            placeholder={
              phase === 'confirm'
                ? '请先在上方处理确认请求'
                : !say.ok
                  ? say.why || '当前不可直接发送'
                  : isQueueAction
                    ? '补充下一轮指令（将排队待发）…'
                    : '输入后立即发送…'
            }
            onInput={(e) => setDraft((e.target as HTMLInputElement).value)}
          />
          {canQueue && !isQueueAction && (
            <button type="button" class="btn queue-btn small" disabled={!draft.trim() || sending || stopping || !say.ok}
              title="本轮结束后合并发送" onClick={(e) => submitQuick(e, true)}>+ 待发</button>
          )}
          {canQueue && stop.ok && draft.trim() && (
            <button
              type="button"
              class="btn stop-send-mini small"
              disabled={sending || stopping}
              title="停止当前这一轮并立即执行这条新指令"
              onClick={stopAndSendQuick}
            >
              停并发
            </button>
          )}
          <button
            type="submit"
            class={`btn ${isQueueAction ? 'queue-btn' : 'primary'} small`}
            title={isQueueAction ? '加入待发队列，等本轮结束后自动合并发送' : '立即发送给该对话'}
            disabled={!draft.trim() || sending || stopping || !say.ok || phase === 'confirm'}
          >
            {isQueueAction ? '+ 待发' : '发送'}
          </button>
        </form>
      )}
    </article>
  );
}
