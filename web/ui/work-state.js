// The one place that says how a piece of work stands and how many there are (docs/TASK_FLOW.md).
// Shared by the embedded phone pages and the console; WorkState.java follows the same cases (tests/work_state_cases.json).
globalThis.RemoteWork = (() => {
  const STATES = ['waiting', 'running', 'paused', 'failed', 'done'];
  const LABELS = { waiting: '等我拍板', running: '运行中', paused: '暂停', failed: '失败', done: '已完成', scheduled: '已安排' };

  const FRESH_MS = 24 * 3600000;

  function team(card) {
    if (card.confirm || card.waiting_question || card.task_counts?.waiting || card.state === 'choose') return 'waiting';
    if (STATES.includes(card.status)) return card.status;
    if (card.state === 'paused') return card.phase === 'decision' ? 'waiting' : 'paused';
    if (card.state === 'running' || card.state === 'failed') return card.state;
    return 'done';
  }
  function robot(item) {
    if (item.state === 'confirm') return 'waiting';
    if (item.state === 'running' || item.last?.state === 'running') return 'running';
    if (item.last?.state === 'failed') return 'failed';
    return item.on ? 'scheduled' : 'paused';
  }
  /** `needs`: confirm / failed / done / null, as the lists of conversations say it; `limit`: what the computer does about a
      quota that ran out (paused / waiting / switching / failed); `open`: it is open here and its turn is over, which is
      finished work: only a question waits for the owner. Null: nothing to tell of it. */
  function chat(item) {
    if (item.needs === 'confirm') return 'waiting';
    if (item.busy || item.activeTasks) return 'running';
    const limit = (item.limit || item.terminal?.limit)?.state;
    if (limit === 'switching') return 'running';
    if (limit === 'waiting' || limit === 'paused') return 'paused';
    if (limit === 'failed' || item.needs === 'failed') return 'failed';
    return item.open || item.needs === 'done' ? 'done' : null;
  }
  /** Finished within a day and not looked at since: it stands by itself under 刚完成 until it is. In milliseconds. */
  const fresh = (status, at, seen, now) => status === 'done' && at > (seen || 0) && now - at < FRESH_MS;
  /** What an AI said, for a line of a list: without the marks of its Markdown. */
  const said = text => (text || '').replace(/^[ \t]*(?:[-*•>]+|#{1,6})[ \t]+/gm, '').replace(/`+|\*\*/g, '').trim();
  const label = (status, card) => status === 'done' && card?.state === 'stopped' ? '已停止' : LABELS[status] || '';

  const plain = text => (text || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
  const PREFIX = /^(?:【[^】]{0,20}】|目标\s*[:：]|任务\s*[:：]|请你?|麻烦|帮我|帮忙|我想要?|现在|目前|看一?下|看看)\s*/;
  const LISTING = /\s*(?:存在|有)(?:着)?(?:以下|如下|下面|这些|一些|几个|很多)(?:的)?(?:几个)?(问题|需求|情况).*$/u;       // "… 存在以下的问题 1 …"
  const ASIDE = /\s+(?=(?:比如|例如|为什么|就是|然后|还有|另外|顺便|\d{1,2}\s*[.、．)）]?\s*[^\d\s.%a-z])).*$/iu;     // what follows the point itself
  /** A name for a goal written at length: as wide as 20 Chinese characters, two Latin letters counting as one. */
  function title(goal) {
    let text = (goal || '').replace(/```[\s\S]*?```/g, ' ').replace(/https?:\/\/\S+/g, ' ').replace(/\s+/g, ' ').trim();
    for (let next; (next = text.replace(PREFIX, '')) !== text && next;) text = next;
    for (const rest of [LISTING, ASIDE]) { const next = text.replace(rest, (_, kept) => typeof kept === 'string' ? kept : ''); if (plain(next).length >= 4) text = next; }
    const clause = text.split(/[。！？!?；;\n]|[，,:：](?=.{6})/).map(part => part.trim()).find(part => plain(part).length >= 4) || text;
    const signs = [...clause], wide = sign => sign.codePointAt(0) < 0x250 ? 1 : 2;
    let room = 40, end = 0;
    while (end < signs.length && (room -= wide(signs[end])) >= 0) end++;
    return end < signs.length ? signs.slice(0, end - 1).join('').trimEnd() + '…' : clause || '未命名任务';
  }

  function pairs(text) {
    const signs = [...plain(text)], found = new Map();
    for (let i = 0; i + 1 < signs.length; i++) { const pair = signs[i] + signs[i + 1]; found.set(pair, (found.get(pair) || 0) + 1); }
    return { found, size: Math.max(0, signs.length - 1) };
  }
  function shared(a, b) { let n = 0; for (const [pair, times] of a.found) n += Math.min(times, b.found.get(pair) || 0); return n; }
  /** Whether two goals are the same work: the rule of `team_start` on the computer. */
  function sameGoal(one, other) {
    const a = plain(one), b = plain(other);
    if (!a || !b) return false;
    if (a === b) return true;
    if ([...a].length < 12 || [...b].length < 12) return false;
    const x = pairs(one), y = pairs(other);
    return 2 * shared(x, y) / (x.size + y.size) >= 0.8;
  }
  const REFERS = /刚才|刚刚|上一个|上个(?:任务|对话|协作)|上次|之前(?:的|那)|原来(?:的|那)|那个|这个(?:任务|对话|协作)|^(?:继续|接着|补充|停掉|停止|换成?\s*(?:ai|claude|codex|agy|cc))/iu;
  const REFERRING = /刚才|刚刚|上一个|上个|上次|之前|原来|那个|这个|继续|接着|补充|停掉|停止|任务|对话|协作|一下/gu;
  const OPENS = /^[\s，,。「“]*(?:(?:把|给|那|就|再|嗯|好)\s*)?(?:刚才|刚刚|上一个|上个|上次|之前|原来|那个|这个|继续|接着|补充|停掉|停止)/u;     // a remark that begins by pointing back
  /** What a new brief may be about, `items` [{title, goal?}] newest first -> null or {kind, items}:
   *  `same` the goal of that work again, adding to it is the main action;
   *  `follow` the words point at earlier work, the user picks which (or new work) before anything is sent;
   *  `like` only the name is similar, a hint beside starting new work. */
  function about(text, items) {
    const same = items.find(item => item.goal && sameGoal(text, item.goal));
    if (same) return { kind: 'same', items: [same] };
    const brief = (text || '').trim();
    if (REFERS.test(brief)) {
      const rest = plain(brief.replace(REFERRING, ' '));
      if ([...rest].length < 2) return items.length ? { kind: 'follow', items: items.slice(0, 3) } : null;
      const words = pairs(rest);
      const near = items.map(item => ({ item, score: 2 * shared(pairs(item.title), words) + shared(pairs(item.goal), words) }))
        .filter(found => found.score >= 2).sort((a, b) => b.score - a.score).slice(0, 3);
      if (near.length) return { kind: 'follow', items: near.map(found => found.item) };
      return OPENS.test(brief) && items.length ? { kind: 'follow', items: items.slice(0, 3) } : null;
    }
    const words = pairs(brief);
    const near = items.map(item => { const name = pairs(item.title); return { item, score: name.size < 3 ? 0 : shared(name, words) / name.size }; })
      .filter(found => found.score >= 0.7).sort((a, b) => b.score - a.score);
    return near.length ? { kind: 'like', items: [near[0].item] } : null;
  }

  /** Put away, unless something in it is at work or asks: that is always shown. */
  /** Finished more than `days` ago (the computer's `auto_archive`; 0: never by itself). `at` and `now` in milliseconds. */
  const aged = (status, at, days, now) => status === 'done' && days > 0 && at > 0 && now - at >= days * 86400000;
  const shelved = item => !!item.archived && item.status !== 'waiting' && item.status !== 'running';
  /** What the two buttons under a leader's question say to it: `team_say` hears the first as the owner's approval. */
  const ANSWERS = [['同意', '同意'], ['先不做', '先不做这一步。请先完成不受影响的部分，并给出其他做法。']];
  /** The leader's words without the line meant for the program. */
  const asked = text => said((text || '').replace(/^[\s*_`#>]*TEAM\s*[:：]\s*(?:WAIT|CONTINUE)[ \t*_`]*\r?\n/i, ''));

  /** `items`: [{status, archived}] -> how many stand how. Every badge and heading reads this. */
  function counts(items) {
    const n = { waiting: 0, running: 0, paused: 0, failed: 0, done: 0, scheduled: 0, archived: 0 };
    for (const item of items) { if (shelved(item)) n.archived++; else if (item.status in n) n[item.status]++; }
    return n;
  }
  return { STATES, LABELS, ANSWERS, asked, said, team, robot, chat, fresh, label, title, sameGoal, about, aged, shelved, counts };
})();
