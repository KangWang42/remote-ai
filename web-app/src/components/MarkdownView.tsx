import { memo } from 'preact/compat';
import { useMemo } from 'preact/hooks';
import { renderMarkdown } from '../runtime/markdown';
import { HtmlArtifactFrame, extractRenderableHtmlBlock } from './HtmlArtifactFrame';

interface Props {
  text: string;
}

export const MarkdownView = memo(function MarkdownView({ text }: Props) {
  const html = useMemo(() => ({ __html: renderMarkdown(text) }), [text]);
  const htmlArtifact = useMemo(() => extractRenderableHtmlBlock(text), [text]);

  const handleClick = (e: MouseEvent) => {
    const target = e.target as HTMLElement | null;
    if (!target || !target.dataset.copy) return;
    const pre = target.closest('pre');
    const code = pre?.querySelector('code')?.textContent || '';
    if (!code) return;
    navigator.clipboard?.writeText(code).then(() => {
      const orig = target.textContent;
      target.textContent = '已复制';
      window.setTimeout(() => {
        target.textContent = orig || '复制';
      }, 1200);
    });
  };

  return (
    <>
      <div class="md-root" onClick={handleClick} dangerouslySetInnerHTML={html} />
      {htmlArtifact && <HtmlArtifactFrame html={htmlArtifact} />}
    </>
  );
});
