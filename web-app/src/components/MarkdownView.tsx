import { memo } from 'preact/compat';
import { useMemo, useRef } from 'preact/hooks';
import { useSelectionHold } from '../runtime/useSelectionHold';
import { renderMarkdown } from '../runtime/markdown';
import { HtmlArtifactFrame, extractRenderableHtmlBlock } from './HtmlArtifactFrame';

interface Props {
  text: string;
}

export const MarkdownView = memo(function MarkdownView({ text: latest }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const text = useSelectionHold(root, latest);
  const html = useMemo(() => ({ __html: renderMarkdown(text) }), [text]);
  const htmlArtifact = useMemo(() => extractRenderableHtmlBlock(text), [text]);

  return (
    <>
      <div ref={root} class="md-root" dangerouslySetInnerHTML={html} />
      {htmlArtifact && <HtmlArtifactFrame html={htmlArtifact} />}
    </>
  );
});
