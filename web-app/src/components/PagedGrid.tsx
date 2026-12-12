import type { ComponentChildren } from 'preact';
import { useLayoutEffect, useRef, useState } from 'preact/hooks';

interface Props<T> {
  items: T[];
  render: (item: T, index: number) => ComponentChildren;
  pageSize?: number;
  className?: string;
  scrollSection?: boolean;
}

/** Keep the number of mounted rows independent of the size of a project's history. */
export function PagedGrid<T>({ items, render, pageSize = 12, className = 'home-grid', scrollSection = true }: Props<T>) {
  const [page, setPage] = useState(0);
  const grid = useRef<HTMLDivElement>(null);
  const last = Math.max(0, Math.ceil(items.length / pageSize) - 1);
  const current = Math.min(last, page);
  const start = current * pageSize;
  useLayoutEffect(() => {
    if (page !== current) setPage(current);
  }, [current, page]);
  const change = (next: number) => {
    setPage(next);
    const el = grid.current;
    if (!el) return;
    el.scrollTop = 0;
    if (scrollSection) (el.closest('.status-shelf, .th-team, section') || el).scrollIntoView({ block: 'start' });
    el.focus({ preventScroll: true });
  };
  const move = (label: string, icon: string, target: number, disabled: boolean) => (
    <button type="button" class="link-btn" aria-label={label} title={label} disabled={disabled} onClick={() => change(target)}>
      <span class="pager-label">{label}</span>
      <span class="pager-icon" aria-hidden="true">{icon}</span>
    </button>
  );
  return (
    <>
      <div ref={grid} class={className} tabIndex={-1}>
        {items.slice(start, start + pageSize).map((item, i) => render(item, start + i))}
      </div>
      {last > 0 && (
        <nav class="grid-pager" aria-label="翻页">
          {move('首页', '«', 0, !current)}
          {move('上一页', '‹', current - 1, !current)}
          <span role="status">
            <span class="pager-range">{start + 1}–{Math.min(start + pageSize, items.length)} / {items.length}</span>
            <span class="pager-pages">第 {current + 1}/{last + 1} 页</span>
          </span>
          {move('下一页', '›', current + 1, current === last)}
          {move('末页', '»', last, current === last)}
        </nav>
      )}
    </>
  );
}
