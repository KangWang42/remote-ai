import { useEffect, useRef, useState } from 'preact/hooks';

interface TooltipState {
  text: string;
  x: number;
  y: number;
  visible: boolean;
}

/**
 * Single app-wide shared tooltip controller (Orca pattern):
 * - 600ms initial hover delay
 * - 400ms warm-switch window (0ms jump when gliding between adjacent toolbar buttons)
 * - 100ms exit grace
 * Avoids mounting hundreds of per-button tooltip portals.
 */
export function SharedTooltipHost() {
  const [tip, setTip] = useState<TooltipState>({ text: '', x: 0, y: 0, visible: false });
  const openTimer = useRef<number | null>(null);
  const closeTimer = useRef<number | null>(null);
  const warmUntil = useRef(0);
  const activeEl = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const clearTimers = () => {
      if (openTimer.current !== null) {
        window.clearTimeout(openTimer.current);
        openTimer.current = null;
      }
      if (closeTimer.current !== null) {
        window.clearTimeout(closeTimer.current);
        closeTimer.current = null;
      }
    };

    const showFor = (el: HTMLElement) => {
      const text = el.getAttribute('data-tip') || '';
      if (!text) return;
      const rect = el.getBoundingClientRect();
      const x = Math.max(12, Math.min(window.innerWidth - 12, rect.left + rect.width / 2));
      const y = rect.bottom + 8 > window.innerHeight - 36 ? rect.top - 8 : rect.bottom + 8;
      setTip({ text, x, y, visible: true });
      warmUntil.current = Date.now() + 400;
    };

    const onPointerOver = (e: PointerEvent) => {
      const target = (e.target as HTMLElement | null)?.closest?.('[data-tip]') as HTMLElement | null;
      if (!target || target === activeEl.current) return;
      clearTimers();
      activeEl.current = target;
      const delay = Date.now() < warmUntil.current ? 0 : 600;
      if (delay === 0) showFor(target);
      else openTimer.current = window.setTimeout(() => showFor(target), delay);
    };

    const onPointerOut = (e: PointerEvent) => {
      if (!activeEl.current) return;
      const related = e.relatedTarget as HTMLElement | null;
      if (related && activeEl.current.contains(related)) return;
      clearTimers();
      activeEl.current = null;
      warmUntil.current = Date.now() + 400;
      closeTimer.current = window.setTimeout(() => {
        setTip((prev) => (prev.visible ? { ...prev, visible: false } : prev));
      }, 100);
    };

    const hideNow = () => {
      clearTimers();
      activeEl.current = null;
      setTip((prev) => (prev.visible ? { ...prev, visible: false } : prev));
    };

    document.addEventListener('pointerover', onPointerOver, true);
    document.addEventListener('pointerout', onPointerOut, true);
    document.addEventListener('pointerdown', hideNow, true);
    window.addEventListener('scroll', hideNow, true);
    return () => {
      clearTimers();
      document.removeEventListener('pointerover', onPointerOver, true);
      document.removeEventListener('pointerout', onPointerOut, true);
      document.removeEventListener('pointerdown', hideNow, true);
      window.removeEventListener('scroll', hideNow, true);
    };
  }, []);

  if (!tip.visible || !tip.text) return null;
  return (
    <div
      class="shared-tooltip"
      role="tooltip"
      style={{ left: `${tip.x}px`, top: `${tip.y}px` }}
    >
      {tip.text}
    </div>
  );
}
