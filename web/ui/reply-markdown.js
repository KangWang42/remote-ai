// Reply views load Marked either with the page or when the reader first opens.
window.RemoteReplyMarkdown = (() => {
  let parser;
  // Match math before Markdown consumes TeX backslashes or treats subscripts as emphasis.
  // Marked consumes code spans and fenced code as separate tokens.
  const inlineMath = {
    name: 'replyMath',
    level: 'inline',
    start(text) {
      const at = text.search(/\$|\\\(/);
      return at < 0 ? undefined : at;
    },
    tokenizer(text) {
      const match = /^\$(?![\s$])((?:\\[^\n]|[^\\$\n])+?)(?<!\s)\$(?![\d$])/.exec(text)
        || /^\\\(((?:\\[^\n]|[^\\\n])+?)\\\)/.exec(text);
      if (match) return { type: 'replyMath', raw: match[0], text: match[1] };
    },
    renderer(token) {
      const raw = token.raw.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      return `<span class="reply-math">${raw}</span>`;
    }
  };
  const katexSrc = document.currentScript ? new URL('../files/vendor/katex.min.js', document.currentScript.src).href : '';
  let katexLoading = null;
  function loadKatex() {
    if (window.katex) return Promise.resolve(true);
    if (!katexSrc) return Promise.resolve(false);
    if (!katexLoading) {
      katexLoading = new Promise(done => {
        const s = document.createElement('script');
        s.src = katexSrc;
        s.onload = () => done(!!window.katex);
        s.onerror = () => { katexLoading = null; done(false); };
        document.head.append(s);
      });
    }
    return katexLoading;
  }
  function renderMath(nodes) {
    for (const node of nodes) {
      if (!node.isConnected) continue;
      const raw = node.textContent;
      const tex = raw.startsWith('\\(') ? raw.slice(2, -2) : raw.slice(1, -1);
      try {
        katex.render(tex, node, { output: 'mathml', trust: false, maxSize: 20, strict: 'ignore' });
      } catch (error) {
        if (!(error instanceof katex.ParseError)) throw error;
        node.textContent = raw;
      }
    }
  }
  function typeset(root) {
    const nodes = Array.from(root.querySelectorAll('span.reply-math'));
    if (!nodes.length) return;
    if (window.katex) { renderMath(nodes); return; }
    loadKatex().then(ok => { if (ok) renderMath(nodes); });
  }
  function parse(source, options) {
    if (!parser) {
      parser = new marked.Marked({ extensions: [inlineMath], tokenizer: {
        emStrong(text, masked, previous) {
          // Chinese prose often places a quoted bold phrase directly after a character.
          // Let Marked tokenize the phrase and its inline children as at a word boundary.
          if (text.startsWith('**')) {
            const quotedStart = /\p{Script=Han}/u.test(previous) && /^\*\*[“‘（【《「『]/.test(text);
            // Only the delimiter scan sees this boundary. Offsets and the original text stay intact.
            const scan = masked.replace(/[”’）】》」』](?=\*\*\p{Script=Han})/gu, 'x');
            if (quotedStart || scan !== masked) {
              return marked.Tokenizer.prototype.emStrong.call(this, text, scan, quotedStart ? ' ' : previous) || false;
            }
          }
          return false;
        }
      } });
    }
    return parser.parse(source, { gfm: true, breaks: true, ...options });
  }
  // Over each block of code its language and a button that copies it (copy.js). Both words are drawn by the style
  // sheet, so that they are no part of the text that is searched, selected or copied.
  function codeHeads(root) {
    for (const code of root.querySelectorAll('pre > code')) {
      const head = document.createElement('div'), language = document.createElement('span'), copy = document.createElement('button');
      head.className = 'md-pre-head';
      language.dataset.lang = /language-([\w+#.-]+)/.exec(code.className)?.[1] || 'text';
      copy.type = 'button'; copy.className = 'md-copy'; copy.dataset.copy = '复制';
      copy.setAttribute('aria-label', '复制代码');
      head.append(language, copy);
      code.parentElement.classList.add('md-pre');
      code.before(head);
    }
  }
  return { parse, typeset, codeHeads };
})();
