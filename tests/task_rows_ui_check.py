"""Exercise the built desktop and phone lists with no live parent terminal."""
import json
from console_new_check import run_browser
from console_ux_check import FIXTURE

SCRIPT = FIXTURE + r"""
projects.splice(0, projects.length, '文档');
terminals.length = sessions.length = 0;
const owner = {id:'00000000-0000-4000-8000-000000000001', tool:'claude', title:'核对发布说明', dir:'文档', updated:now};
const worker = {...owner, id:'00000000-0000-4000-8000-000000000002', tool:'codex', title:'比对数字', kind:'子任务',
  child:{task_id:'c0ffee01', parent_tool:owner.tool, parent_session:owner.id, title:'比对数字', state:'completed', said:'三处数字一致。'}};
const lost = {...worker, id:'00000000-0000-4000-8000-000000000003', title:'早期核对', child:{state:'history', task_id:'00000001'}};
sessions.push(owner,worker,lost);
if (location.search.includes('confirm-worker')) {
  terminals.push({ ...worker, id:'b'.repeat(32), session:worker.id, state:'running', phase:'confirm',
    form:'chat', task:'c0ffee01', status:'confirm', ask:'确认继续吗？', created:now, phase_at:now });
}
const baseFetch = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href);
  if (url.pathname === '/api/conversation') {
    const task = JSON.parse(init.body).session !== owner.id;
    return Response.json({messages:task ? [{role:'user',text:'逐条比对数字'},{role:'assistant',text:'三处数字一致。已核对表格与正文。'}] :
      [{role:'user',text:'请核对发布说明。'},{role:'user',text:'【子任务结果】以下是你派出的子任务的结果。\n\n## 子任务 c0ffee01（Codex · 比对数字）已完成\n三处数字一致。已核对表格与正文。'},
       {role:'assistant',text:'核对完毕。'}], stamp:'test'});
  }
  if (url.pathname === '/api/terminal') {
    const r = await (await baseFetch(input,init)).json();
    r.device.features.push('task-links', 'peek');
    return Response.json(r);
  }
  return baseFetch(input,init);
};
"""


def check(b, origin, out):
    v, wait = b.value, b.until
    for phone in (False, True):
        tag = 'phone' if phone else 'console'
        path = '/' if phone else '/console/'
        group, row, search, card, body, jump = ('#orphan-tasks','#recent-list .open','#query','.task','.task-details','.task-jump') if phone else (
            '.orphan-tasks','.th-row','.side-search','.task-card','.relayed-body','.relayed-body .link-btn')
        def picture(name):
            assert v('!__ux.errors.length && document.documentElement.scrollWidth <= innerWidth'), v('__ux.errors')
            b.picture(out / (tag + '-' + name + '.png'))
        def find(text):
            v(f"(e=>{{e.value={json.dumps(text)};e.dispatchEvent(new Event('input',{{bubbles:true}}))}})(document.querySelector('{search}'))")
        def click(selector):
            v(f"document.querySelector('{selector}').click()")
        def open_page():
            b.open(origin + path, f"document.querySelector('{group}')?.innerText.includes('历史子任务') && !!document.querySelector('{row}')", tag,
                   width=390 if phone else 1280,height=844,deviceScaleFactor=1,mobile=phone)
        open_page()
        assert v(f"!document.querySelector('{group}').open && !document.body.innerText.includes('比对数字')")
        picture('folded')
        click(group+' summary')
        wait("document.body.innerText.includes('早期核对')", 'orphan')
        picture('orphans')
        find('三处数字')
        wait("document.body.innerText.includes('属于：核对发布说明')", tag+' search')
        picture('search')
        find('')
        wait(f"!!document.querySelector('{row}')", 'owner visible')
        click(row)
        wait(f"!!document.querySelector('{card}')", tag+' history card')
        wait("document.body.innerText.includes('核对完毕')", 'history read')
        assert v(f"document.querySelectorAll('{card}').length===1 && !document.querySelector('.relayed,.relayed-card')")
        picture('card')
        click(card)
        wait(f"document.querySelector('{body}')?.innerText.includes('已核对表格')", tag+' details')
        picture('expanded')
        click(jump)
        wait("document.body.innerText.includes('返回主对话') && document.body.innerText.includes('逐条比对数字')", tag+' worker')
        picture('worker')
        click('.task-parent' if phone else '.banner .link-btn')
        wait(f"!!document.querySelector('{card}') && document.body.innerText.includes('核对完毕')", 'return')
        open_page()
        assert v("!document.body.innerText.includes('比对数字')")
        picture('reload')
        b.open(origin + path + '?confirm-worker', "document.body.innerText.includes('子任务等待确认')", tag + ' confirmation',
               width=390 if phone else 1280,height=844,deviceScaleFactor=1,mobile=phone)
        assert v("!document.body.innerText.includes('比对数字')")
        picture('confirm')
        click('#needs-list .open' if phone else '.th-row')
        wait("location.search.includes('b'.repeat(32))" if phone else "document.body.innerText.includes('返回主对话')", 'worker confirmation')
        print(tag, 'main only, orphan group, ownership, merged result, details, source and return, reload passed')


if __name__ == '__main__':
    run_browser(SCRIPT, check)
