"""Exercise the built console's retry receipts, pending editors and quota details in Chrome."""
from console_followup_check import SCRIPT, enter, open_thread, snapshot
from console_new_check import run_browser


DEVICE = SCRIPT + r"""
quotas[0].windows[0].used = 99.99;
quotas[1] = {tool:'codex', at:now-60000, windows:[{name:'five_hour', used:100, resets:now-1000}]};
if (location.search.includes('files')) {
  localStorage.setItem('rcli-drafts-v2', JSON.stringify({
    [`rcli-draft:t:${target.id}:attachments`]: JSON.stringify(['.remote-ai/attachments/20261227-123456-abcdef-test.txt'])
  }));
}
const connectedFetch = window.fetch;
window.fetch = async (input, init) => {
  if (window.offline && init?.method === 'POST' && JSON.parse(init.body).action === 'say') {
    window.original = JSON.parse(init.body);
    throw new TypeError('Failed to fetch');
  }
  return connectedFetch(input, init);
};
window.write = text => {
  const el = document.querySelector('.composer textarea');
  el.value = text;
  el.dispatchEvent(new Event('input', {bubbles:true}));
};
"""


def check(b, origin, out):
    open_thread(b, origin + '/console/')
    value, until = b.value, b.until
    failures = []

    def verify(label, ok, details):
        print(label, 'PASS' if ok else 'FAIL', details)
        if not ok:
            failures.append(label)

    value("document.querySelector('.tool-switch-btn').click()")
    until("!!document.querySelector('.tsp-quota')", 'quota')
    past = value("document.querySelector('.tsp-quota').textContent")
    value("document.querySelector('.tsp-tool-tab[data-tool=claude]').click()")
    until("document.querySelector('.tsp-tool-tab.on').dataset.tool==='claude'", 'Claude')
    low = value("document.querySelector('.tsp-quota').textContent")
    b.picture(out / 'quota-switch.png')
    value("document.querySelector('.tool-switch-btn').click();document.querySelector('.foot-btn').click()")
    until("document.querySelectorAll('.quota').length >= 2", 'settings')
    settings = value("[...document.querySelectorAll('.quota')].map(n=>n.textContent)")
    verify('UI-10', '不足 1%' in low and '不足 1%' in settings[0], [low, settings[0]])
    verify('UI-11', all('等待' in s and '采集' in s and '100%' not in s for s in [past, settings[1]]),
           [past, settings[1]])
    b.picture(out / 'quota-settings.png')
    b.ask('Input.dispatchKeyEvent', type='keyDown', key='Escape', code='Escape')
    until("!document.querySelector('.quota')", 'close settings')

    for group in ('waiting', 'paused'):
        if group == 'waiting':
            enter(b, '第一条', '.queue-next')
            enter(b, '第二条', '.queue-next')
        else:
            value("document.querySelector('.composer .stop').click()")
            until("!!document.querySelector('.is-paused')", 'paused')
        for action in ('取消', '保存', 'Escape', 'Enter'):
            edit = "document.querySelectorAll('.pending-list li')[1].querySelector('.link-btn')"
            keyboard = action in ('Escape', 'Enter')
            if keyboard:
                value(edit + '.focus()')
                b.ask('Input.dispatchKeyEvent', type='keyDown', key='Enter', code='Enter',
                      windowsVirtualKeyCode=13, text='\r', unmodifiedText='\r')
                b.ask('Input.dispatchKeyEvent', type='keyUp', key='Enter', code='Enter', windowsVirtualKeyCode=13)
            else:
                value(edit + '.click()')
            until("!!document.querySelector('.pending-edit-slot textarea')", 'editing')
            focus, label = value("""(el=>[el===document.activeElement,el.ariaLabel||''])
                                  (document.querySelector('.pending-edit-slot textarea'))""")
            b.picture(out / f'{group}-{action}.png')
            if keyboard:
                for kind in ('keyDown', 'keyUp'):
                    b.ask('Input.dispatchKeyEvent', type=kind, key=action, code=action,
                          windowsVirtualKeyCode=27 if action == 'Escape' else 13)
            else:
                value(f"[...document.querySelectorAll('.pending-edit-slot button')].find(b=>b.innerText==='{action}').click()")
            until("!document.querySelector('.pending-edit-slot')", 'finished editing')
            restored = value(edit + '===document.activeElement')
            verify('UI-14 ' + group + action, focus and '2' in label and restored, [focus, label, restored])
    value("emit({t:'state',state:'idle',at:Date.now()})")
    until("!document.querySelector('.composer .stop')", 'idle')
    for i, changed in enumerate(['', '新草稿', '原文', '', '原文']):
        if i >= 3:
            open_thread(b, origin + f'/console/?files={i}')
            until("!!document.querySelector('.pic-chip')", 'restored attachment')
        value("offline=true;write('原文')")
        until("!!document.querySelector('.composer .send.ready')", 'can send')
        value("document.querySelector('.composer .send').click()")
        until("document.querySelector('.composer-note')?.innerText.includes('未知')", 'unknown')
        if i == 4:
            value("document.querySelector('.pic-chip button').click()")
        elif changed:
            value("write('新草稿')")
            if changed == '原文':
                value("write('原文')")
        value("offline=false;holdSay=true;[...document.querySelectorAll('.pending-list button')].find(b=>b.innerText==='安全重试').click()")
        until("ops.at(-1).id===original.id", 'original op')
        if i >= 3:
            assert value("ops.at(-1).attachments[0]===original.attachments[0]")
        if i % 2 == 0:
            value("releaseSay()")
            until("!document.querySelector('.composer-note')?.innerText.includes('未知') || !!document.querySelector('.pending-list strong')?.innerText.includes('已提交')", 'retry receipt')
        value("emit({t:'item',id:'echo'+ops.length,kind:'user',op:original.id,text:original.text})")
        until("!document.querySelector('.pending-list strong')", 'echo')
        if i % 2:
            value("releaseSay()")
        if i >= 3:
            assert not value("!!document.querySelector('.pic-chip')")
        draft, note = value("[document.querySelector('.composer textarea').value,document.querySelector('.composer-note')?.textContent||'']")
        verify(f'UI-02 case {i}', draft == changed and not note, [draft, note])
        if i == 0:
            snapshot(b, out, 390)
            if not draft:
                assert value("document.querySelector('.composer .send').disabled")
    assert failures == [], failures


if __name__ == '__main__':
    run_browser(DEVICE, check)
