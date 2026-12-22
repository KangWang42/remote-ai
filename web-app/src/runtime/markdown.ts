// These are the same offline libraries used by web/chat and the file reader.
interface MarkdownRenderer {
  html: (source: string) => string;
  image: (href: string, title: string | null, alt: string) => string;
}

declare global {
  interface Window {
    marked: {
      Renderer: new () => MarkdownRenderer;
    };
    RemoteReplyMarkdown: {
      parse(text: string, options: { renderer: MarkdownRenderer }): string;
      typeset(root: HTMLElement): void;
      codeHeads(root: HTMLElement): void;
    };
    /** web/ui/copy.js: whether the text reached the clipboard. */
    RemoteCopy(text: string): Promise<boolean>;
    DOMPurify: {
      sanitize(html: string, options: {
        RETURN_DOM_FRAGMENT: true; ALLOWED_TAGS: string[]; ALLOWED_ATTR: string[];
      }): DocumentFragment;
    };
  }
}

function literal(source: string): string {
  return source.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

export function renderMarkdown(text: string): string {
  const renderer = new window.marked.Renderer();
  renderer.html = literal;
  renderer.image = (_href, _title, alt) => literal(alt);
  const html = window.RemoteReplyMarkdown.parse(text, { renderer });
  const body = document.createElement('div');
  body.append(window.DOMPurify.sanitize(html, {
    RETURN_DOM_FRAGMENT: true,
    ALLOWED_TAGS: ['span', 'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'ul', 'ol', 'li',
      'strong', 'em', 'del', 'code', 'pre', 'a', 'table', 'thead', 'tbody', 'tr', 'th', 'td'],
    ALLOWED_ATTR: ['href', 'start', 'class'],
  }));
  window.RemoteReplyMarkdown.typeset(body);
  for (const link of body.querySelectorAll('a')) {
    if (!/^https?:\/\//i.test(link.getAttribute('href') || '')) {
      link.replaceWith(...link.childNodes);
      continue;
    }
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
  }
  for (const table of body.querySelectorAll('table')) {
    const wrap = document.createElement('div');
    wrap.className = 'md-table-wrap';
    table.className = 'md-table';
    table.replaceWith(wrap);
    wrap.append(table);
  }
  window.RemoteReplyMarkdown.codeHeads(body);
  return body.innerHTML;
}
