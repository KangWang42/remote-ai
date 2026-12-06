import type { ComponentChildren } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';

interface Props {
  /** Logical pane identifier kept mounted while in the retained LRU window. */
  paneId: string;
  active: boolean;
  /** Optional CSS anchor token when browser supports CSS Anchor Positioning. */
  anchorName?: string;
  children: ComponentChildren;
}

const SUPPORTS_CSS_ANCHOR =
  typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('anchor-name', '--rcli-test');

/**
 * Orca-style Retained Pane Host:
 * Keeps heavy surfaces (terminal iframes / embedded viewers) mounted across tab and layout
 * toggles without remounting WebSockets or losing scrollback. Uses CSS Anchor Positioning
 * when supported, with automatic ResizeObserver fallback tracking viewport size cleanly.
 */
export function RetainedPaneHost({ paneId, active, anchorName, children }: Props) {
  const slotRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });

  useEffect(() => {
    const el = slotRef.current;
    if (!el || SUPPORTS_CSS_ANCHOR || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect && rect.width > 0 && rect.height > 0) {
        setSize({ w: Math.round(rect.width), h: Math.round(rect.height) });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [paneId]);

  const anchorStyle: Record<string, string | number | undefined> = {
    display: active ? 'block' : 'none',
    width: '100%',
    height: '100%',
  };
  if (SUPPORTS_CSS_ANCHOR && anchorName) {
    anchorStyle.anchorName = anchorName;
  }

  return (
    <div
      ref={slotRef}
      class={`retained-pane${active ? ' is-active' : ' is-parked'}`}
      data-pane-id={paneId}
      data-pane-size={size.w > 0 ? `${size.w}x${size.h}` : undefined}
      style={anchorStyle as any}
      aria-hidden={!active}
    >
      {children}
    </div>
  );
}
