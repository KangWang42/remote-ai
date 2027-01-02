import { useMemo, useState } from 'preact/hooks';
import { workAction } from '../runtime/api';
import { formatExactTime, formatRelativeTime } from '../runtime/time';
import { formatNextDue, formatTimingRule, timingItem } from '../runtime/timing';
import type { Thread, ThreadModel } from '../runtime/threads';
import { type ChainEntry, type ScheduleEntry, toolBadgeStyle, toolLabel, toolMeta } from '../runtime/types';
import { ChainDialog, ScheduleDialog, automatableThreads } from './AutomationModals';
import { PagedGrid } from './PagedGrid';
import { useWork } from './WorkProvider';

export function LegacyRules({ features, online, model, onOpen, onToast, now }: {
  features: string[]; online: boolean; model: ThreadModel; onOpen: (t: Thread) => void;
  onToast: (text: string, bad?: boolean) => void; now: number;
}) {
  const { schedules, chains, loading: autoLoading, errors, reload: loadAutomations } = useWork();
  const [scheduleModal, setScheduleModal] = useState<{ open: boolean; editing: ScheduleEntry | null }>({
    open: false,
    editing: null,
  });
  const [chainModal, setChainModal] = useState<{ open: boolean; editing: ChainEntry | null }>({
    open: false,
    editing: null,
  });

  const hasWork = features.includes('work');
  const hasChains = features.includes('chains');
  const automatableCount = useMemo(() => hasWork || hasChains ? automatableThreads(model.all).length : 0, [model.all, hasWork, hasChains]);
  const toggleScheduleOn = async (s: ScheduleEntry) => {
    const nextOn = !s.on;
    const postponedOnce = nextOn && s.kind === 'once' && !((s.at || 0) > Date.now());
    const at = (s.at || 0) > Date.now() ? s.at : Date.now() + 30 * 60 * 1000;
    const item = { id: s.id, session: s.session, text: s.text, ...timingItem({ ...s, at, on: nextOn }) };
    try {
      await workAction('schedule_set', { item });
      await loadAutomations();
      onToast?.(
        postponedOnce
          ? '已重新启用定时提问（原时间已过，已顺延至 30 分钟后）'
          : nextOn
            ? '已启用定时提问'
            : '已暂停定时提问',
      );
    } catch (err: any) {
      onToast?.(err?.message || '更新定时提问失败', true);
    }
  };

  const removeSchedule = async (s: ScheduleEntry) => {
    if (!window.confirm('删除这个定时提问？')) return;
    try {
      await workAction('schedule_remove', { schedule: s.id });
      await loadAutomations();
      onToast?.('已删除定时提问');
    } catch (err: any) {
      onToast?.(err?.message || '删除定时提问失败', true);
    }
  };

  const removeChain = async (c: ChainEntry) => {
    if (!window.confirm('删除这条对话接力规则？')) return;
    try {
      await workAction('chain_remove', { chain: c.id });
      await loadAutomations();
      onToast?.('已删除对话接力');
    } catch (err: any) {
      onToast?.(err?.message || '删除对话接力失败', true);
    }
  };

  const openSessionThread = (tool: string, session: string) => {
    const found = model.byKey.get(`${tool}:${session}`) || model.all.find((t) => t.session === session);
    if (found) onOpen(found);
    else onToast?.('在当前列表中未找到该对话，可能已被归档', true);
  };

  const scheduleCard = (s: ScheduleEntry) => {
    const meta = toolMeta(s.tool);
    return (
      <div key={s.id} class={`auto-card${s.on ? '' : ' is-muted'}`}>
        <div class="hc-head">
          <span class="tool-mark hc-mark" style={toolBadgeStyle(s.tool)} title={meta.label}>
            {meta.mono}
          </span>
          <span class="hc-title" title={s.title || s.session}>
            {s.title || `${toolLabel(s.tool)} 对话`}
          </span>
          <span class={`hc-status ${s.on ? 'st-open' : 'st-idle'}`}>
            <span class="hc-dot" aria-hidden="true" />
            {!online ? '待同步' : s.on ? formatNextDue(s.next, now) : '已停用'}
          </span>
        </div>

        <p class="hc-body" title={s.text}>
          {s.text}
        </p>

        <div class="hc-foot">
          <span class="hc-where">
            <span class="hc-proj">{formatTimingRule(s)}</span>
            {s.runs ? (
              <>
                <span class="hc-sep">·</span>
                <span>已执行 {s.runs} 次</span>
              </>
            ) : null}
            {s.last ? (
              <>
                <span class="hc-sep">·</span>
                <span class={s.last.ok ? 'auto-ok' : 'auto-bad'} title={s.last.at ? formatExactTime(s.last.at) : undefined}>
                  {s.last.ok ? '上次成功' : s.last.note || '上次失败'}
                  {s.last.at ? ` (${formatRelativeTime(s.last.at, now)})` : ''}
                </span>
              </>
            ) : null}
          </span>
          <span class="auto-card-acts">
            <button type="button" class="link-btn" onClick={() => openSessionThread(s.tool, s.session)}>
              打开对话
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => toggleScheduleOn(s)}>
              {s.on ? '停用' : '启用'}
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => setScheduleModal({ open: true, editing: s })}>
              编辑
            </button>
            <button type="button" class="link-btn danger-link" disabled={!online} onClick={() => removeSchedule(s)}>
              删除
            </button>
          </span>
        </div>
      </div>
    );
  };

  const chainCard = (c: ChainEntry) => {
    const active = c.left > 0;
    return (
      <div key={c.id} class={`auto-card${active ? '' : ' is-muted'}`}>
        <div class="hc-head">
          <span class="tool-mark tiny" style={toolBadgeStyle(c.from_tool)} title={toolLabel(c.from_tool)}>
            {toolMeta(c.from_tool).mono}
          </span>
          <span class="hc-title chain-flow" title={`${c.from_title || c.from} → ${c.to_title || c.to}`}>
            {c.from_title || '起点对话'} <span class="chain-arrow">→</span> {c.to_title || '目标对话'}
          </span>
          <span class={`hc-status ${active ? 'st-open' : 'st-idle'}`}>
            <span class="hc-dot" aria-hidden="true" />
            {active ? `剩 ${c.left}/${c.rounds} 轮` : '已完成'}
          </span>
        </div>

        <p class="hc-body" title={c.text}>
          {c.text}
        </p>

        <div class="hc-foot">
          <span class="hc-where">
            <span class="hc-proj">
              {toolLabel(c.from_tool)} → {toolLabel(c.to_tool)}
            </span>
            {c.runs ? (
              <>
                <span class="hc-sep">·</span>
                <span>已触发 {c.runs} 次</span>
              </>
            ) : null}
            {c.last ? (
              <>
                <span class="hc-sep">·</span>
                <span class={c.last.ok ? 'auto-ok' : 'auto-bad'} title={c.last.at ? formatExactTime(c.last.at) : undefined}>
                  {c.last.ok ? '上次成功' : c.last.note || '上次失败'}
                  {c.last.at ? ` (${formatRelativeTime(c.last.at, now)})` : ''}
                </span>
              </>
            ) : null}
          </span>
          <span class="auto-card-acts">
            <button type="button" class="link-btn" onClick={() => openSessionThread(c.from_tool, c.from)}>
              看起点
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => setChainModal({ open: true, editing: c })}>
              编辑
            </button>
            <button type="button" class="link-btn danger-link" disabled={!online} onClick={() => removeChain(c)}>
              删除
            </button>
          </span>
        </div>
      </div>
    );
  };

  const legacyCount = (hasWork ? schedules.length : 0) + (hasChains ? chains.length : 0);
  const legacyName = hasWork && hasChains ? '定时提问与接力' : hasWork ? '定时提问' : '对话接力';
  const status = (label: string, count: number) => !online ? '待同步' : errors.includes(label) ? '读取失败' : autoLoading && !count ? '读取中…' : count;
  return <>
    {(hasWork || hasChains) && (
      <details class="legacy-rules">
        <summary>旧版{legacyName}{legacyCount > 0 ? ` (${legacyCount})` : ''}</summary>
        {hasWork && (
          <section class="home-sec legacy-schedules">
            <div class="home-sec-head">
              <h2>定时提问任务</h2>
              <span class="sec-count">{status('定时提问', schedules.length)}</span>
              <button
                type="button"
                class="link-btn sec-act"
                disabled={!online || autoLoading}
                onClick={() => loadAutomations()}
              >
                {autoLoading ? '刷新中…' : '刷新'}
              </button>
              <button
                type="button"
                class="btn primary small"
                disabled={!online || automatableCount === 0}
                onClick={() => setScheduleModal({ open: true, editing: null })}
              >
                新建定时
              </button>
            </div>
            {schedules.length > 0 ? (
              <PagedGrid key="schedules" className="auto-grid" items={schedules} render={scheduleCard} />
            ) : !online || errors.includes('定时提问') || autoLoading ? null : (
              <div class="home-empty-card">
                <span>还没有定时提问，可按天、按星期、固定间隔或单次定时向对话发消息。</span>
                <button
                  type="button"
                  class="link-btn"
                  disabled={automatableCount === 0}
                  onClick={() => setScheduleModal({ open: true, editing: null })}
                >
                  新建第一个定时提问
                </button>
              </div>
            )}
          </section>
        )}
        {hasChains && (
          <section class="home-sec legacy-chains">
            <div class="home-sec-head">
              <h2>对话接力规则</h2>
              <span class="sec-count">{status('对话接力', chains.length)}</span>
              <button
                type="button"
                class="link-btn sec-act"
                disabled={!online || autoLoading}
                onClick={() => loadAutomations()}
              >
                {autoLoading ? '刷新中…' : '刷新'}
              </button>
              <button
                type="button"
                class="btn primary small"
                disabled={!online || automatableCount < 2}
                onClick={() => setChainModal({ open: true, editing: null })}
              >
                新建接力
              </button>
            </div>
            {chains.length > 0 ? (
              <PagedGrid key="chains" className="auto-grid" items={chains} render={chainCard} />
            ) : !online || errors.includes('对话接力') || autoLoading ? null : (
              <div class="home-empty-card">
                <span>还没有对话接力，可设置某段对话完成一轮后自动把回复交给另一段对话继续处理。</span>
                <button
                  type="button"
                  class="link-btn"
                  disabled={automatableCount < 2}
                  onClick={() => setChainModal({ open: true, editing: null })}
                >
                  新建第一条接力
                </button>
              </div>
            )}
          </section>
        )}
      </details>
    )}
      {hasWork && scheduleModal.open && (
        <ScheduleDialog
          threads={model.all}
          features={features}
          editing={scheduleModal.editing}
          onClose={() => setScheduleModal({ open: false, editing: null })}
          onSaved={() => {
            setScheduleModal({ open: false, editing: null });
            loadAutomations();
            onToast?.('定时提问已保存');
          }}
        />
      )}

      {hasChains && chainModal.open && (
        <ChainDialog
          threads={model.all}
          editing={chainModal.editing}
          onClose={() => setChainModal({ open: false, editing: null })}
          onSaved={() => {
            setChainModal({ open: false, editing: null });
            loadAutomations();
            onToast?.('对话接力已保存');
          }}
        />
      )}
  </>;
}
