import type { ComponentChildren } from 'preact';
import { useLayoutEffect, useRef, useState } from 'preact/hooks';
import type { Thread } from '../runtime/threads';

interface Props {
  items: Thread[];
  renderRow: (thread: Thread) => ComponentChildren;
  onReturn: () => void;
}

const ROW_HEIGHT = 60;
const OVERSCAN = 4;

/** Scroll only the visible two-line rows. Selection and search still use every result. */
export function SearchResults({ items, renderRow, onReturn }: Props) {
  const list = useRef<HTMLDivElement>(null);
  const [first, setFirst] = useState(0);
  const [page, setPage] = useState(12);
  const [focus, setFocus] = useState<number | null>(null);
  const top = Math.min(first, Math.max(0, items.length - page));
  const start = Math.max(0, top - OVERSCAN);
  const end = Math.min(items.length, top + page + OVERSCAN + 1);

  useLayoutEffect(() => {
    const el = list.current!;
    const measure = () => setPage(Math.max(1, Math.ceil(el.clientHeight / ROW_HEIGHT)));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (focus === null) return;
    const row = list.current?.querySelector<HTMLElement>(`[data-index="${focus}"] .th-row`);
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: 'nearest' });
    setFocus(null);
  }, [focus]);

  return (
    <div class="side-scroll side-results">
      <div class="side-label" role="status">搜索结果 · {items.length}</div>
      <div
        ref={list}
        class="search-scroll"
        role="list"
        aria-label="匹配的对话"
        onScroll={(e) => setFirst(Math.floor(e.currentTarget.scrollTop / ROW_HEIGHT))}
        onKeyDown={(e) => {
          if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
          const item = (e.target as HTMLElement).closest<HTMLElement>('[data-index]');
          if (!item) return;
          const index = Number(item.dataset.index);
          const targets: Record<string, number> = {
            ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: items.length - 1,
            PageDown: index + page, PageUp: index - page,
          };
          if (e.key === 'Escape' || (e.key === 'ArrowUp' && index === 0)) {
            e.preventDefault();
            onReturn();
          } else if (typeof targets[e.key] === 'number') {
            e.preventDefault();
            const next = Math.max(0, Math.min(items.length - 1, targets[e.key]));
            if (next < top || next >= top + page) {
              const nextTop = next < top ? next : next - page + 1;
              e.currentTarget.scrollTop = nextTop * ROW_HEIGHT;
              setFirst(nextTop);
            }
            setFocus(next);
          }
        }}
      >
        {items.length === 0 && <div class="side-empty">没有匹配的对话。试试项目名、工具名或消息中的关键词。</div>}
        <div role="presentation" style={{ height: items.length * ROW_HEIGHT, paddingTop: start * ROW_HEIGHT }}>
          {items.slice(start, end).map((t, offset) => (
            <div
              key={t.key}
              role="listitem"
              data-index={start + offset}
              aria-posinset={start + offset + 1}
              aria-setsize={items.length}
              style={{ height: ROW_HEIGHT }}
            >
              {renderRow(t)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
