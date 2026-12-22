import { useEffect, useRef, useState } from 'preact/hooks';

interface Props {
  text: string;
  label: string;
}

/** Copies a message or a command's output, and says in its own place how that went. */
export function CopyButton({ text, label }: Props) {
  const [done, setDone] = useState<boolean | null>(null);
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return (
    <button
      type="button"
      class={`msg-act${done === null ? '' : done ? ' is-done' : ' is-bad'}`}
      aria-label={label}
      title={label}
      onClick={async () => {
        setDone(await window.RemoteCopy(text));
        window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => setDone(null), 1400);
      }}
    >
      {done === null ? (
        <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
          <rect x="7" y="7" width="9.5" height="9.5" rx="2" fill="none" stroke="currentColor" stroke-width="1.5" />
          <path d="M13 7V5.500a2 2 0 0 0-2-2H5.500a2 2 0 0 0-2 2V11a2 2 0 0 0 2 2H7" fill="none" stroke="currentColor" stroke-width="1.5" />
        </svg>
      ) : (
        <span role="status">{done ? '已复制' : '没能复制'}</span>
      )}
    </button>
  );
}
