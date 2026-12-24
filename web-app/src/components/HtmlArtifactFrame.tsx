import { useEffect, useMemo, useRef, useState } from 'preact/hooks';

const heightCache = new Map<string, number>();

function quickHash(input: string): string {
  let h = 2166136261;
  for (let i = 0; i < input.length; i++) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

/**
 * Extracts renderable standalone HTML fenced blocks (` ```html ... ``` `) when the assistant
 * outputs an interactive mockup/chart artifact.
 */
export function extractRenderableHtmlBlock(markdown: string): string | null {
  const match = markdown.match(/```html\s*\n([\s\S]*?)```/i);
  if (!match) return null;
  const code = match[1].trim();
  if (code.length < 48 || !/<[a-z][\s\S]*>/i.test(code)) return null;
  return code;
}

export function wrapSandboxedHtml(rawHtml: string, token: string): string {
  const csp =
    "default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:;";
  const cspMeta = `<meta http-equiv="Content-Security-Policy" content="${csp}">`;
  const resizeScript = `<script>
(function(){
  var report = function(){
    var h = Math.min(720, Math.max(120, document.documentElement.scrollHeight || document.body.scrollHeight || 220));
    try { parent.postMessage({ type: 'rcli-html-height', token: '${token}', height: h }, '*'); } catch(e) {}
  };
  window.addEventListener('load', report);
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(report).observe(document.documentElement);
  setTimeout(report, 60);
})();
</script>`;
  if (/<html[\s>]/i.test(rawHtml)) {
    const withCsp = /<head[\s>]/i.test(rawHtml)
      ? rawHtml.replace(/<head[^>]*>/i, (m) => `${m}${cspMeta}`)
      : rawHtml.replace(/<html[^>]*>/i, (m) => `${m}<head>${cspMeta}</head>`);
    return withCsp + resizeScript;
  }
  return `<!doctype html><html><head><meta charset="utf-8">${cspMeta}<style>body{margin:12px;font-family:system-ui,-apple-system,sans-serif;color:#1f2328;background:#fff;}</style></head><body>${rawHtml}${resizeScript}</body></html>`;
}

/**
 * Sandboxed HTML Render Frame (Orca HTML Renders pattern):
 * Renders HTML artifacts inside an opaque-origin `sandbox="allow-scripts"` iframe with
 * strict offline CSP (zero cookies, zero parent DOM access, zero network exfiltration)
 * and content-hashed height caching.
 */
export function HtmlArtifactFrame({ html }: { html: string }) {
  const hash = useMemo(() => quickHash(html), [html]);
  const [open, setOpen] = useState(false);
  const [height, setHeight] = useState(() => heightCache.get(hash) || 260);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const srcDoc = useMemo(() => (open ? wrapSandboxedHtml(html, hash) : ''), [open, html, hash]);

  useEffect(() => {
    if (!open) return;
    const onMessage = (e: MessageEvent) => {
      if (e.source !== iframeRef.current?.contentWindow) return;
      const d = e.data;
      if (d && d.type === 'rcli-html-height' && d.token === hash && typeof d.height === 'number') {
        const clamped = Math.max(120, Math.min(720, Math.round(d.height)));
        heightCache.set(hash, clamped);
        setHeight(clamped);
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [open, hash]);

  return (
    <div class="html-render-box">
      <div class="html-render-bar">
        <span>检测到 HTML 片段</span>
        <button type="button" class="btn quiet small" onClick={() => setOpen((v) => !v)}>
          {open ? '收起沙箱预览' : '沙箱预览 HTML'}
        </button>
      </div>
      {open && (
        <iframe
          ref={iframeRef}
          class="html-render-frame"
          title="HTML 沙箱预览"
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          srcDoc={srcDoc}
          style={{ height: `${height}px` }}
        />
      )}
    </div>
  );
}
