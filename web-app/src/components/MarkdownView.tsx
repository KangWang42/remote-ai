import { memo } from 'preact/compat';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { useSelectionHold } from '../runtime/useSelectionHold';
import { renderMarkdown } from '../runtime/markdown';
import { HtmlArtifactFrame, extractRenderableHtmlBlock } from './HtmlArtifactFrame';

interface Props {
  text: string;
  /** When true, coalesces rapid token updates (~60ms cadence) to keep streaming silky and low-CPU. */
  streaming?: boolean;
}

const STREAM_CADENCE_MS = 60;

export const MarkdownView = memo(function MarkdownView({ text: latest, streaming = false }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const [renderedText, setRenderedText] = useState(latest);
  const lastPaintRef = useRef(0);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!streaming) {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      lastPaintRef.current = performance.now();
      setRenderedText(latest);
      return;
    }
    const elapsed = performance.now() - lastPaintRef.current;
    if (elapsed >= STREAM_CADENCE_MS) {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      lastPaintRef.current = performance.now();
      setRenderedText(latest);
      return;
    }
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      lastPaintRef.current = performance.now();
      setRenderedText(latest);
    }, Math.max(16, STREAM_CADENCE_MS - elapsed));
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [latest, streaming]);

  const text = useSelectionHold(root, renderedText);
  const html = useMemo(() => ({ __html: renderMarkdown(text) }), [text]);
  const htmlArtifact = useMemo(() => {
    if (streaming) return null;
    if (!text.includes('```html') && !text.includes('```htm') && !text.includes('```HTML')) return null;
    return extractRenderableHtmlBlock(text);
  }, [text, streaming]);

  return (
    <>
      <div ref={root} class="md-root" dangerouslySetInnerHTML={html} />
      {htmlArtifact && <HtmlArtifactFrame html={htmlArtifact} />}
    </>
  );
});
