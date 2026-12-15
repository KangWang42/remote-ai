import { useEffect, useRef } from 'preact/hooks';
import { useVisibleAnimation } from '../runtime/uiPrimitives';

const labels: Record<string, string> = {
  starting: '正在启动',
  busy: '正在执行',
  confirm: '等待确认',
  idle: '等待消息',
  ended: '已结束',
  failed: '执行失败',
};

export function workingLabel(mode?: string): string {
  if (mode === 'compacting') return '正在压缩上下文';
  if (mode === 'monitoring') return '等待后台任务';
  return '';
}

function formatElapsed(startMs: number): string {
  const seconds = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/**
 * Direct-DOM elapsed timer (Orca `WorkingTimer` pattern):
 * updates `timerRef.current.textContent` once per second with zero Preact re-renders
 * and pauses CSS pulse animations automatically when scrolled offscreen.
 */
export function RunStatus({
  phase,
  since,
  workingMode,
  stale,
}: {
  phase: string;
  since: number;
  workingMode?: string;
  stale?: boolean;
}) {
  const hostRef = useRef<HTMLSpanElement | null>(null);
  const timerRef = useRef<HTMLSpanElement | null>(null);
  const observedRef = useRef(Date.now());
  const visible = useVisibleAnimation(hostRef);

  useEffect(() => {
    if (phase !== 'busy') return;
    observedRef.current = since || Date.now();
    const paint = () => {
      if (timerRef.current) {
        timerRef.current.textContent = formatElapsed(since || observedRef.current);
      }
    };
    paint();
    if (!visible) return;
    const timer = window.setInterval(paint, 1000);
    return () => window.clearInterval(timer);
  }, [phase, since, visible]);

  const label = phase === 'busy'
    ? workingLabel(workingMode) || labels.busy
    : stale && phase === 'idle' ? '久未更新' : labels[phase] || labels.idle;

  return (
    <span ref={hostRef} class="run-status" data-anim-visible={visible ? '1' : '0'}>
      <span role="status">{label}</span>
      {phase === 'busy' && (
        <span ref={timerRef} role="timer">
          {formatElapsed(since || observedRef.current)}
        </span>
      )}
    </span>
  );
}
