/* When something the computer does by itself is due: once at a time, every day or on chosen days at an hour, or at an
   interval (docs/PROTOCOL.md, `schedules` and `robots`). How that is said in words, and the part of a form it is
   chosen in. Used by the scheduled questions (ui/work.js) and the robots (robots.js).

   A timing is { kind: once|daily|every, at, time, days, minutes, on }, in an object that may hold more. */
(() => {
  'use strict';
  const { ui } = window.RemoteSheet, { el } = ui;
  const two = n => String(n).padStart(2, '0');
  const WEEK = ['一', '二', '三', '四', '五', '六', '日'];       // 1 Monday … 7 Sunday, as the computer counts them
  const EVERY = [[15, '15 分钟'], [30, '30 分钟'], [60, '1 小时'], [120, '2 小时'], [240, '4 小时'], [480, '8 小时'], [1440, '1 天']];

  function when(ms) {
    const at = new Date(ms), now = new Date(), day = date => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
    const apart = Math.round((day(at) - day(now)) / 86400000), time = two(at.getHours()) + ':' + two(at.getMinutes());
    return (apart === 0 ? '今天 ' : apart === 1 ? '明天 ' : apart === 2 ? '后天 ' : apart === -1 ? '昨天 ' : (at.getMonth() + 1) + '月' + at.getDate() + '日 ') + time;
  }
  const ago = ms => { const s = Math.max(0, (Date.now() - ms) / 1000); return s < 90 ? '刚刚' : s < 3600 ? Math.round(s / 60) + ' 分钟前' : s < 86400 ? Math.round(s / 3600) + ' 小时前' : Math.round(s / 86400) + ' 天前'; };
  const every = minutes => (EVERY.find(one => one[0] === minutes) || [0, minutes % 1440 === 0 ? minutes / 1440 + ' 天' : minutes % 60 ? minutes + ' 分钟' : minutes / 60 + ' 小时'])[1];
  const stamped = ms => { const at = new Date(ms); return at.getFullYear() + '-' + two(at.getMonth() + 1) + '-' + two(at.getDate()) + 'T' + two(at.getHours()) + ':' + two(at.getMinutes()); };
  // the days of a daily one in words: 每天, 工作日, 周末, 周一、三、五
  function daysSaid(days) {
    const list = (days || []).slice().sort();
    if (!list.length || list.length === 7) return '每天';
    if (list.join() === '1,2,3,4,5') return '工作日';
    if (list.join() === '6,7') return '周末';
    return '周' + list.map(day => WEEK[day - 1]).join('、');
  }
  // how often, in words: 每天 09:00, 工作日 09:00, 每隔 1 小时, 一次
  const howOften = s => s.kind === 'daily' ? daysSaid(s.days) + ' ' + s.time : s.kind === 'every' ? '每隔 ' + every(s.minutes) : '一次';
  // when one would be asked next, by this phone's clock (the computer's may differ by its time zone)
  function nextOf(s, now = Date.now()) {
    if (s.kind === 'once') return s.at > now ? s.at : 0;
    if (s.kind === 'every') return now + s.minutes * 60000;
    if (!/^\d\d:\d\d$/.test(s.time || '')) return 0;
    const [hour, minute] = s.time.split(':').map(Number), at = new Date(now);
    at.setHours(hour, minute, 0, 0);
    if (at.getTime() <= now) at.setDate(at.getDate() + 1);
    const days = s.days && s.days.length ? s.days : null;
    for (let n = 0; days && n < 8 && !days.includes(at.getDay() || 7); n++) at.setDate(at.getDate() + 1);
    return at.getTime();
  }

  /* The timing a form begins with: that of `known`, or every day at nine; each kind has something to show when it is
     chosen, so that going from one to another loses nothing. */
  function begin(known) {
    const given = known || { kind: 'daily', on: true };
    return { kind: given.kind, on: given.on, time: given.time || '09:00', days: (given.days || []).slice(), minutes: given.minutes || 60,
      at: given.at > Date.now() ? given.at : Date.now() + 3600000 };
  }
  // what the computer is given of one: the fields of its kind
  function given(s) {
    const item = { kind: s.kind, on: s.on !== false };
    if (s.kind === 'once') item.at = s.at;
    if (s.kind === 'daily') { item.time = s.time; if (s.days && s.days.length && s.days.length < 7) item.days = s.days.slice().sort(); }
    if (s.kind === 'every') item.minutes = s.minutes;
    return item;
  }
  // before it is saved: a single one lies ahead, and one done once is on again under its new time
  function check(s, known) {
    if (s.kind !== 'once') return;
    if (!(s.at > Date.now())) throw new Error('请选择现在之后的时间');
    if (known && known.kind === 'once' && !known.on) s.on = true;
  }
  /* The part of a form that chooses it, for a page `p` of a sheet; `s` is changed as things are pressed.
       id     begins the names of its fields;  next   how the line under it says when ("下次提问")
       days   whether the days of the week may be chosen;  toast(text)
       title  the heading over it;  changed()  told after each change */
  function fields(p, s, { id, next: label, days: chosenDays, toast, title = '时间', changed = () => {} }) {
    const hourOn = (days, hour) => { const at = new Date(); at.setDate(at.getDate() + days); at.setHours(hour, 0, 0, 0); return at.getTime(); };
    const summary = el('div');
    const sayWhen = () => {
      const next = nextOf(s);
      changed();
      summary.replaceChildren(s.kind === 'once' && !(s.at > Date.now()) ? ui.summary('这个时间已经过去', 'bad') : ui.summary(next ? label + '：' + when(next) + (s.kind === 'every' ? '（保存后开始计时）' : '') : '请选择时间', next ? '' : 'bad'));
    };
    const timing = [ui.seg([['once', '一次'], ['daily', '每天'], ['every', '间隔']], s.kind, kind => { s.kind = kind; p.refresh(); }, { label: '重复', full: true })];
    if (s.kind === 'once') {
      const at = el('input', { type: 'datetime-local', id: id + '-at', value: stamped(s.at), ariaLabel: '日期和时间' });
      at.addEventListener('change', () => { const ms = new Date(at.value).getTime(); if (Number.isFinite(ms)) { s.at = ms; quick.pick(''); sayWhen(); } });
      const tonight = new Date().getHours() < 21 ? hourOn(0, 21) : hourOn(1, 21);
      const quick = ui.chips([[30, '30 分钟后'], [60, '1 小时后'], [180, '3 小时后'], ['tonight', '今晚 21:00'], ['morning', '明早 09:00']], { chosen: '' }, value => {
        s.at = value === 'tonight' ? tonight : value === 'morning' ? hourOn(1, 9) : Math.ceil((Date.now() + value * 60000) / 60000) * 60000;
        at.value = stamped(s.at); sayWhen();
      });
      timing.push(quick, ui.group(ui.row({ label: '日期时间', end: at })));
    } else if (s.kind === 'daily') {
      const time = el('input', { type: 'time', id: id + '-time', value: s.time, ariaLabel: '时间' });
      time.addEventListener('change', () => { if (/^\d\d:\d\d$/.test(time.value)) { s.time = time.value; sayWhen(); } });
      timing.push(ui.group(ui.row({ label: '时间', end: time })));
      if (chosenDays) {
        const all = [1, 2, 3, 4, 5, 6, 7];
        const presets = ui.chips([['all', '每天'], ['work', '工作日'], ['rest', '周末']], { chosen: daysSaid(s.days) === '每天' ? 'all' : daysSaid(s.days) === '工作日' ? 'work' : daysSaid(s.days) === '周末' ? 'rest' : '' }, value => {
          s.days = value === 'all' ? [] : value === 'work' ? [1, 2, 3, 4, 5] : [6, 7];
          days.pick(s.days.length ? s.days : all); sayWhen();
        });
        const days = ui.chips(all.map(day => [day, WEEK[day - 1]]), { chosen: s.days.length ? s.days : all, multi: true, days: true, label: '星期' }, picked => {
          if (!picked.length) { days.pick(s.days.length ? s.days : all); return toast('至少选一天'); }
          s.days = picked.length === 7 ? [] : picked.sort();
          const said = daysSaid(s.days);
          presets.pick(said === '每天' ? 'all' : said === '工作日' ? 'work' : said === '周末' ? 'rest' : '');
          sayWhen();
        });
        timing.push(presets, days);
      }
    } else {
      const options = EVERY.some(one => one[0] === s.minutes) ? EVERY : EVERY.concat([[s.minutes, every(s.minutes)]]);
      timing.push(ui.chips(options.map(([minutes, label]) => [minutes, label]), { chosen: s.minutes }, minutes => { s.minutes = minutes; sayWhen(); }));
    }
    sayWhen();
    return [ui.section(title, timing), summary];
  }

  window.RemoteTiming = { when, ago, howOften, daysSaid, nextOf, begin, given, check, fields };
})();
