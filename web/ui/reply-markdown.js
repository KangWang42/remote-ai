// Reply views load Marked either with the page or when the reader first opens.
window.RemoteReplyMarkdown = (() => {
  let parser;
  function parse(source, options) {
    if (!parser) {
      parser = new marked.Marked({ tokenizer: {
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
  return { parse };
})();
