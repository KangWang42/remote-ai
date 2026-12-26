"""Click each tool's label with touch or mouse in the console and phone chat."""
import json
import time

from console_new_check import run_browser
from console_ux_check import FIXTURE

TOOLS = 'claude codex agy gemini opencode cursor cline kiro copilot pi omp'.split()
SCREENS = [(360, 780, 1), (390, 844, 1), (1280, 800, 1), (1097, 617, 1.75)]
SCRIPT = FIXTURE + r"""
const tools = %s.slice(0, Number(new URLSearchParams(location.search).get('count')));
const base = fetch;
window.fetch = async (input, init) => {
  const u = new URL(input, location.href);
  if (u.pathname === '/api/terminal/stream') return new Response('', {status:404});
  const res = await base(input, init);
  if (u.pathname !== '/api/terminal') return res;
  const data = await res.json();
  if (u.searchParams.has('terminal')) {
    data.terminal = terminals[1];
    data.device = {online:true, enabled:true};
  } else {
    data.device.tools = tools;
    data.device.features.push(...tools.slice(2).map(t=>'chat-'+t));
  }
  return Response.json(data);
};
""" % json.dumps(TOOLS)

CENTER = """(async button => {
  button.scrollIntoView({block:'nearest', behavior:'instant'});
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const label = button.querySelector('.rs-agent-name') || button.lastElementChild;
  const l = label.getBoundingClientRect(), b = button.getBoundingClientRect();
  const x = l.x+l.width/2, y = l.y+l.height/2;
  return [x, y, document.elementFromPoint(x,y)?.closest('button')?.dataset.tool,
          label.scrollWidth <= label.clientWidth && l.left >= b.left && l.right <= b.right && l.width > 0];
})"""


def press_label(browser, selector, tool, touch):
    button = f'''document.querySelector('{selector}[data-tool="{tool}"]')'''
    x, y, hit, fits = browser.value(f'{CENTER}({button})')
    assert fits and hit == tool, (selector, tool, hit, fits, x, y)
    if touch:
        browser.ask('Input.dispatchTouchEvent', type='touchStart', touchPoints=[dict(x=x, y=y)])
        browser.ask('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
    else:
        for event in ('mousePressed', 'mouseReleased'):
            browser.ask('Input.dispatchMouseEvent', type=event, x=x, y=y, button='left', clickCount=1)
    browser.until(button + "?.getAttribute('aria-selected')==='true'", tool)


def check(browser, origin, out):
    for page, selector in [('console', '.tsp-tool-tab'), ('chat', '.rs-agent-tab')]:
        for count in (4, 6, 11):
            url = f'{origin}/{page}/?count={count}'
            browser.ask('Emulation.setTouchEmulationEnabled', enabled=False)
            if page == 'console':
                browser.open(url, "!!document.querySelector('.th-row')", page,
                             width=1280, height=800, deviceScaleFactor=1, mobile=False)
                browser.value("[...document.querySelectorAll('.th-row')].find(e=>e.innerText.includes('并行构建')).click()")
                browser.until("!!document.querySelector('.tool-switch-btn')", 'tool menu')
                browser.value("document.querySelector('.tool-switch-btn').click()")
            else:
                browser.open(url + '&id=' + 'a'*30 + '02', "!!document.querySelector('#params-btn:not([hidden])')", page)
                browser.value("document.querySelector('#params-btn').click()")
            browser.until(f"document.querySelectorAll('{selector}').length==={count}", 'tab count')
            for width, height, scale in SCREENS:
                touch = width < 600
                browser.ask('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=scale, mobile=touch)
                browser.ask('Emulation.setTouchEmulationEnabled', enabled=touch)
                time.sleep(0.35)  # let the sheet and viewport finish moving
                for tool in TOOLS[:count]:
                    press_label(browser, selector, tool, touch)
                browser.picture(out / f'{page}-{count}-{width}.png')
                print(page, count, width, scale, 'all labels passed', flush=True)


if __name__ == '__main__':
    run_browser(SCRIPT, check)
