import { useEffect, useMemo, useState } from 'preact/hooks';
import { runtimeLabel, type Thread } from '../runtime/threads';
import { toolBadgeStyle, toolMeta } from '../runtime/types';
import { Dialog } from './Dialog';

interface Props {
  title: string;
  threads: Thread[];
  skipped?: number;
  busy?: boolean;
  onClose: () => void;
  onConfirm: (targets: Thread[]) => void;
}

function isActiveThread(t: Thread): boolean {
  return t.busy || t.needs === 'confirm';
}

/** Confirmation dialog for closing one or more running/open conversations, with per-item toggles and safe idle-only option. */
export function EndThreadsDialog({ title, threads, skipped = 0, busy = false, onClose, onConfirm }: Props) {
  const [checked, setChecked] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(threads.map((t) => [t.key, true])),
  );

  useEffect(() => {
    setChecked(Object.fromEntries(threads.map((t) => [t.key, true])));
  }, [threads]);

  const selected = useMemo(() => threads.filter((t) => checked[t.key]), [threads, checked]);
  const selectedActive = useMemo(() => selected.filter(isActiveThread), [selected]);
  const selectedIdle = useMemo(() => selected.filter((t) => !isActiveThread(t)), [selected]);
  const allIdle = useMemo(() => threads.filter((t) => !isActiveThread(t)), [threads]);
  const allChecked = selected.length === threads.length && threads.length > 0;

  const toggle = (key: string) => {
    if (busy) return;
    setChecked((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const selectAll = () => {
    if (busy) return;
    setChecked(Object.fromEntries(threads.map((t) => [t.key, !allChecked])));
  };

  const selectIdleOnly = () => {
    if (busy) return;
    setChecked(Object.fromEntries(threads.map((t) => [t.key, !isActiveThread(t)])));
  };

  const allSelectedAreIdle = selected.length > 0 && selectedActive.length === 0;
  const confirmLabel = busy
    ? '正在关闭…'
    : allSelectedAreIdle
      ? `关闭 ${selected.length} 个对话`
      : `结束 ${selected.length} 个对话`;

  return (
    <Dialog
      title={title}
      onClose={() => {
        if (!busy) onClose();
      }}
      foot={
        <>
          <button type="button" class="btn quiet" disabled={busy} onClick={onClose}>
            取消
          </button>
          <span class="grow" />
          {selectedActive.length > 0 && selectedIdle.length > 0 && (
            <button
              type="button"
              class="btn quiet"
              disabled={busy}
              onClick={() => onConfirm(selectedIdle)}
              title="保留正在运行或等待确认的对话，仅关闭空闲已打开的对话"
            >
              仅关闭空闲 ({selectedIdle.length})
            </button>
          )}
          <button
            type="button"
            class={`btn ${allSelectedAreIdle ? 'primary' : 'danger'}`}
            disabled={busy || selected.length === 0}
            onClick={() => onConfirm(selected)}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      <div class="end-dlg">
        <p class="end-dlg-note">
          {selectedActive.length > 0 && selectedIdle.length > 0
            ? `已选 ${selected.length} 个对话：其中 ${selectedActive.length} 个正在执行或待确认，${selectedIdle.length} 个处于空闲待命。关闭后所有对话记录都会保留，之后可随时接着聊。`
            : selectedActive.length > 0
              ? `已选 ${selected.length} 个正在执行或待确认的对话。结束会中断当前这一轮，但对话记录会完整保留，之后可随时继续。`
              : `已选 ${selected.length} 个空闲已打开的对话。关闭后对话记录会完整保留，之后发消息即可继续。`}
        </p>
        {skipped > 0 && <div class="end-dlg-skip">已自动跳过 {skipped} 个未运行或由其它应用管理的对话。</div>}

        {threads.length > 1 && (
          <div class="end-dlg-bar">
            <span class="end-dlg-count">
              保留不需要关闭的对话可取消勾选（已选 {selected.length}/{threads.length}）
            </span>
            <span class="end-dlg-bar-acts">
              {allIdle.length > 0 && allIdle.length < threads.length && (
                <button type="button" class="link-btn" disabled={busy} onClick={selectIdleOnly}>
                  仅选空闲 ({allIdle.length})
                </button>
              )}
              <button type="button" class="link-btn" disabled={busy} onClick={selectAll}>
                {allChecked ? '全不选' : '全选'}
              </button>
            </span>
          </div>
        )}

        <div class="end-dlg-list" role="list">
          {threads.map((t) => {
            const meta = toolMeta(t.tool);
            const on = !!checked[t.key];
            const active = isActiveThread(t);
            const place = runtimeLabel(t);
            const stText = t.needs === 'confirm' ? '等你确认' : t.busy ? '运行中' : place ? `已打开 · ${place}` : '已打开';
            const stCls = t.needs === 'confirm' ? 'need-confirm' : t.busy ? 'st-busy' : 'st-open';
            return (
              <label key={t.key} class={`end-dlg-row${on ? ' is-on' : ''}${active ? ' is-active' : ''}`} role="listitem">
                <input type="checkbox" checked={on} disabled={busy} onChange={() => toggle(t.key)} />
                <span class="tool-mark tiny" style={toolBadgeStyle(t.tool)} title={meta.label}>
                  {meta.mono}
                </span>
                <span class="end-dlg-main">
                  <span class="end-dlg-title">{t.title}</span>
                  {t.project && <span class="end-dlg-proj">{t.project}</span>}
                </span>
                <span class={`th-state ${stCls}`}>{stText}</span>
              </label>
            );
          })}
        </div>
      </div>
    </Dialog>
  );
}
