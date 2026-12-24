import { useLayoutEffect, useState } from 'preact/hooks';
import type { Thread, ThreadModel } from '../runtime/threads';
import { useModal } from '../runtime/useModal';
import { toolBadgeStyle, toolMeta } from '../runtime/types';

export interface Command {
  label: string;
  keys?: string;
  run: () => void;
}

interface Props {
  model: ThreadModel;
  commands: Command[];
  onOpen: (t: Thread) => void;
  onClose: () => void;
}

interface PaletteRow {
  key: string;
  kind: 'cmd' | 'thread';
  label: string;
  sub: string;
  tool?: string;
  state?: string;
  run: () => void;
}

/** Ctrl+K: go to a conversation or do something, by typing a few letters of it. */
export function CommandPalette({ model, commands, onOpen, onClose }: Props) {
  const [query, setQuery] = useState('');
  const [at, setAt] = useState(0);
  const panel = useModal(onClose);

  const q = query.trim().toLowerCase();
  const cmdRows: PaletteRow[] = commands
    .filter((c) => !q || c.label.toLowerCase().includes(q))
    .map((c) => ({ key: `c:${c.label}`, kind: 'cmd', label: c.label, sub: c.keys || '', run: c.run }));
  const threadRows: PaletteRow[] = model.search(q, 30)
    .map((t) => ({
      key: t.key,
      kind: 'thread',
      label: t.title,
      sub: t.project || t.folder,
      tool: t.tool,
      state: t.needs || (t.busy ? 'busy' : t.runtime !== 'idle' ? 'open' : 'idle'),
      run: () => onOpen(t),
    }));
  const rows = [...cmdRows, ...threadRows];
  const chosen = Math.max(0, Math.min(at, rows.length - 1));
  useLayoutEffect(() => {
    panel.current?.querySelector('.palette-row.on')?.scrollIntoView({ block: 'nearest' });
  }, [query, chosen]);

  const option = (i: number) => ({
    id: `command-${i}`, role: 'option' as const, tabIndex: -1, 'aria-selected': i === chosen,
    class: `palette-row${i === chosen ? ' on' : ''}`,
    onMouseMove: () => setAt(i), onClick: () => go(i),
  });

  const go = (i: number) => {
    const row = rows[i];
    if (!row) return;
    onClose();
    row.run();
  };

  return (
    <div class="dlg-back top" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={panel} class="palette" role="dialog" aria-modal="true" aria-label="快速跳转" tabIndex={-1}>
        <input
          type="search"
          role="combobox"
          autoComplete="off"
          spellcheck={false}
          aria-label="搜索对话、项目或快捷命令"
          aria-expanded="true"
          aria-autocomplete="list"
          aria-controls="palette-results"
          aria-activedescendant={rows.length ? `command-${chosen}` : undefined}
          placeholder="搜索对话、项目或快捷命令…"
          value={query}
          onInput={(e) => {
            setQuery((e.target as HTMLInputElement).value);
            setAt(0);
          }}
          onKeyDown={(e) => {
            if (e.isComposing) return;
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
              e.preventDefault();
              onClose();
            } else if (e.key === 'ArrowDown' || e.key === 'PageDown') {
              e.preventDefault();
              setAt(Math.max(0, Math.min(rows.length - 1, chosen + (e.key === 'PageDown' ? 8 : 1))));
            } else if (e.key === 'ArrowUp' || e.key === 'PageUp') {
              e.preventDefault();
              setAt(Math.max(0, chosen - (e.key === 'PageUp' ? 8 : 1)));
            } else if (e.key === 'Home') {
              e.preventDefault();
              setAt(0);
            } else if (e.key === 'End') {
              e.preventDefault();
              setAt(Math.max(0, rows.length - 1));
            } else if (e.key === 'Enter') {
              e.preventDefault();
              go(chosen);
            }
          }}
        />
        <div class="palette-list" id="palette-results" role="listbox" aria-label="匹配结果">
          {rows.length === 0 && <div class="pane-empty">没有找到匹配的对话或命令</div>}
          {cmdRows.length > 0 && <div class="palette-sec">快捷操作</div>}
          {cmdRows.map((r, i) => (
            <button key={r.key} type="button" {...option(i)}>
              <span class="tool-mark tiny cmd">›</span>
              <span class="palette-label">{r.label}</span>
              {r.sub && <kbd class="palette-kbd">{r.sub}</kbd>}
            </button>
          ))}
          {threadRows.length > 0 && <div class="palette-sec">对话</div>}
          {threadRows.map((r, idx) => {
            const i = cmdRows.length + idx;
            return (
              <button key={r.key} type="button" {...option(i)}>
                <span class={`th-dot st-${r.state || 'idle'}`} aria-hidden="true" />
                {r.tool && (
                  <span class="tool-mark tiny" style={toolBadgeStyle(r.tool)}>
                    {toolMeta(r.tool).mono}
                  </span>
                )}
                <span class="palette-label">{r.label}</span>
                <span class="palette-sub">{r.sub}</span>
              </button>
            );
          })}
        </div>
        <div class="palette-foot">
          <span>↑↓ 选择</span>
          <span>Enter 打开</span>
          <span>Esc 关闭</span>
        </div>
      </div>
    </div>
  );
}
