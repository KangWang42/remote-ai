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

export function workingLabel(mode?: string, children?: string): string {
  if (mode === 'compacting') return '正在压缩上下文';
  if (mode === 'monitoring') return (children ? '等待 ' + children : '等待后台任务');
  return '';
}

function formatElapsed(startMs: number): string {
  const seconds = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** Keep the clock local to a visible row, without re-rendering the conversation. */
export function Elapsed({ since }: { since: number }) {
  const ref = useRef<HTMLSpanElement | null>(null);
  const visible = useVisibleAnimation(ref);
  const observed = useRef(Date.now());
  const start = since || observed.current;
  useEffect(() => {
    if (!visible) return;
    const paint = () => { if (ref.current) ref.current.textContent = formatElapsed(start); };
    paint();
    const timer = window.setInterval(paint, 1000);
    return () => window.clearInterval(timer);
  }, [start, visible]);
  return <span ref={ref} role="timer">{formatElapsed(start)}</span>;
}

export function RunStatus({
  phase,
  since,
  workingMode,
  taskLabel,
  stale,
}: {
  phase: string;
  since: number;
  workingMode?: string;
  taskLabel?: string;
  stale?: boolean;
}) {
  const hostRef = useRef<HTMLSpanElement | null>(null);
  const visible = useVisibleAnimation(hostRef);

  const label = phase === 'busy'
    ? workingLabel(workingMode, taskLabel) || labels.busy
    : phase === 'idle' && taskLabel ? '等待 ' + taskLabel
    : stale && phase === 'idle' ? '久未更新' : labels[phase] || labels.idle;

  return (
    <span ref={hostRef} class="run-status" data-anim-visible={visible ? '1' : '0'}>
      <span role="status">{label}</span>
      {phase === 'busy' && <Elapsed since={since} />}
    </span>
  );
}
