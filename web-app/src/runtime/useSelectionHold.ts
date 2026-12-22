import { useEffect, useRef, useState } from 'preact/hooks';

function selectedIn(el: HTMLElement | null): boolean {
  const selection = window.getSelection();
  return !!el && !!selection && !selection.isCollapsed && selection.rangeCount > 0 && selection.getRangeAt(0).intersectsNode(el);
}

/**
 * The value to draw in `ref`: the last one, except while text in it is selected. A reply being written
 * replaces its nodes with every piece, which would drop the selection before it can be copied.
 */
export function useSelectionHold<T>(ref: { current: HTMLElement | null }, latest: T): T {
  const shown = useRef(latest);
  const [, redraw] = useState(0);
  const held = shown.current !== latest && selectedIn(ref.current);
  if (!held) shown.current = latest;
  useEffect(() => {
    if (!held) return;
    const release = () => {
      if (!selectedIn(ref.current)) redraw((n) => n + 1);
    };
    document.addEventListener('selectionchange', release);
    return () => document.removeEventListener('selectionchange', release);
  }, [held]);
  return shown.current;
}
