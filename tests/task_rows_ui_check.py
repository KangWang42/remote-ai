"""Exercise the built desktop and phone lists with no live parent terminal."""
import json
from console_new_check import run_browser
from console_ux_check import FIXTURE

SCRIPT = FIXTURE + r"""
projects.splice(0, projects.length, '文档');
terminals.length = sessions.length = 0;
const owner = {id:'00000000-0000-4000-8000-000000000001', tool:'claude', title:'核对发布说明', dir:'文档', updated:now};
const worker = {...owner, id:'00000000-0000-4000-8000-000000000002', tool:'codex', title:'比对数字', kind:'子任务',
  child:{task_id:'c0ffee01', parent_tool:owner.tool, parent_session:owner.id, title:'比对数字', state:'completed', said:'三处数字一致。',
    references:['refs/首页.png','refs/page.html']}};
const lost = {...worker, id:'00000000-0000-4000-8000-000000000003', title:'早期核对', child:{state:'history', task_id:'00000001'}};
sessions.push(owner,worker,lost);
const execCase = location.search.includes('exec-worker');
const monitoring = location.search.includes('monitor-workers');
if (monitoring) {
  const parent = {...owner, id:'d'.repeat(32), session:owner.id, state:'running', phase:'busy',
    form:'chat', status:'busy', working_mode:'monitoring', created:now, phase_at:now};
  terminals.push(parent);
  chatChunks[2].data = JSON.stringify({ t:'state', state:'busy', working_mode:'monitoring', at:now }) + '\n';
  worker.live = true;
  worker.status = 'busy';
  Object.assign(worker.child, {state:'running', task_id:worker.id, started:now-10000, said:'正在核对'});
  sessions.push({...worker, id:'00000000-0000-4000-8000-000000000004', title:'检查图表', child:{...worker.child,title:'检查图表',task_id:'00000004'}});
  if (location.search.includes('mixed')) sessions[sessions.length-1].tool = 'agy';
  window.finishOne = () => {
    worker.live = false;
    worker.status = '';
    Object.assign(worker.child, {state:'completed', ended:now, said:'三处数字一致。'});
    const realNow = Date.now;
    Date.now = () => realNow() + 16000;
  };
}
if (execCase) {
  worker.title = 'garden';
  worker.dir = '';
  worker.folder = 'E:/work/garden';
  worker.live = true;
  worker.status = 'busy';
  Object.assign(worker.child, {state:'running', task_id:worker.id, started:now-10000, said:''});
  window.finishWorker = () => {
    worker.live = false;
    worker.status = '';
    worker.updated += 1000;
    Object.assign(worker.child, {state:'completed', ended:now, said:'页面已更新'});
    const realNow = Date.now;
    Date.now = () => realNow() + 16000; // expire the cached overview
  };
}
if (location.search.includes('busy-worker')) {
  terminals.push({ ...worker, id:'c'.repeat(32), session:worker.id, state:'running', phase:'busy',
    form:'chat', task:'c0ffee01', status:'busy', created:now, phase_at:now });
}
if (location.search.includes('confirm-worker')) {
  terminals.push({ ...worker, id:'b'.repeat(32), session:worker.id, state:'running', phase:'confirm',
    form:'chat', task:'c0ffee01', status:'confirm', ask:'确认继续吗？', created:now, phase_at:now });
}
const many = location.search.includes('many-tasks');
if (many) {
  sessions.splice(1, sessions.length-1, ...Array.from({length:10}, (_,i) => ({...worker,
    id: '00000000-0000-4000-8000-00000000001'+i, title:'任务'+i, child:{...worker.child,task_id:'a000000'+i,said:''}})));
}
const baseFetch = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href);
  if (monitoring && url.pathname === '/api/terminal/stream') {
    const frame = {chunks:chatChunks, after:3, first_seq:1, terminal:terminals[0]};
    return new Response(new ReadableStream({start(stream) {
      stream.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(frame) + '\n\n'));
    }}), {headers:{'Content-Type':'text/event-stream'}});
  }
  if (monitoring && url.pathname === '/api/terminal' && url.searchParams.has('terminal')) {
    const r = await (await baseFetch(input,init)).json();
    return Response.json({...r,terminal:terminals[0]});
  }
  if (url.pathname === '/api/conversation') {
    const task = JSON.parse(init.body).session !== owner.id;
    if (execCase) return Response.json({messages:[{role:'assistant',text:task ? '页面已更新' : '已启动命令行任务'}]});
    if (many && !task) {
      const result = (id, line) => ({role:'user',text:`【子任务结果】\n## 子任务 a000000${id}（Codex · 任务${id}）已完成\n${line}`});
      return Response.json({more:true, messages:[result(0,'旧答复'),{role:'assistant',text:'中间内容'},
        {role:'tool',text:'派给 Codex',result:'已派出子任务 a0000001（Codex）'},result(0,'更新答复'),{role:'assistant',text:'最后答复'}]});
    }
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
        group, row, search, card, body, jump = ('#orphan-tasks','#orphan-list .work-row','#query','.task','.task-details','.task-jump') if phone else (
            '.orphan-tasks','.th-row','.side-search','.task-card','.relayed-body','.relayed-body .link-btn')
        shown = lambda: v('document.body.innerText.slice(0,1500)')
        def picture(name):
            assert v('!__ux.errors.length && document.documentElement.scrollWidth <= innerWidth'), (v('__ux.errors'), shown())
            b.picture(out / (tag + '-' + name + '.png'))
        def find(text):
            v(f"(e=>{{e.value={json.dumps(text)};e.dispatchEvent(new Event('input',{{bubbles:true}}))}})(document.querySelector('{search}'))")
        def click(selector):
            v(f"document.querySelector('{selector}').click()")
        def open_page():
            ready = f"document.querySelector('{group}')?.innerText.includes('历史子任务') && !!document.querySelector('{row}')" if phone else "!!document.querySelector('.th-row')"
            b.open(origin + path, ready, tag,
                   width=390 if phone else 1280,height=844,deviceScaleFactor=1,mobile=phone)
        open_page()
        if phone:
            assert v(f"!document.querySelector('{group}').open && [...document.querySelectorAll('.work-row .row-title')].every(e=>!e.innerText.includes('比对数字'))"), shown()
        else:
            assert v("[...document.querySelectorAll('.th-row')].every(e=>!e.innerText.includes('比对数字'))"), shown()
        picture('folded')
        if phone:
            click(group+' summary')
            wait("document.body.innerText.includes('早期核对')", 'orphan')
            picture('orphans')
        find('三处数字')
        wait(("document.querySelectorAll('.work-row').length > 0" if phone else "document.body.innerText.includes('核对发布说明') && document.querySelectorAll('.th-row').length > 0"),
             tag+' search')
        picture('search')
        find('')
        wait(f"!!document.querySelector('{row}')", 'owner visible')
        if phone:
            assert v("document.querySelectorAll('.work-row').length > 0"), shown()
        else:
            click(row)
            wait(f"!!document.querySelector('{card}')", tag+' history card')
            wait("document.body.innerText.includes('核对完毕')", 'history read')
            assert v(f"document.querySelectorAll('{card}').length===1 && !document.querySelector('.relayed,.relayed-card')"), shown()
            assert v(f"!!(document.querySelector('{card}').compareDocumentPosition(Array.from(document.querySelectorAll('*')).find(n=>n.children.length===0 && n.textContent.includes('核对完毕'))) & Node.DOCUMENT_POSITION_FOLLOWING)"), shown()
            picture('card')
            click(card)
            wait(f"document.querySelector('{body}')?.innerText.includes('已核对表格')", tag+' details')
            assert v(f"document.querySelector('{body}').innerText.includes('只读参考文件：refs/首页.png、refs/page.html')"), shown()
            picture('expanded')
            click(jump)
            wait("document.querySelector('#parent-bar, .parent-back')?.innerText.startsWith('返回') && document.body.innerText.includes('逐条比对数字')", tag+' worker')
            picture('worker')
        if not phone:
            click('.parent-back')
            wait(f"!!document.querySelector('{card}') && document.body.innerText.includes('核对完毕')", 'return')
            open_page()
            assert v("[...document.querySelectorAll('.th-row, .work-row .row-title')].every(e=>!e.innerText.includes('比对数字'))"), shown()
            picture('reload')
        if phone:
            b.open(origin + '/chat/?id=' + 'd'*32 + '&monitor-workers',
                   "document.querySelector('#standing')?.innerText.includes('等待 2 个 Codex 子任务')", 'phone monitoring count',
                   width=390,height=844,deviceScaleFactor=1,mobile=True)
            assert v("!document.body.innerText.includes('读取失败') && document.querySelector('.task').innerText.includes('正在核对')"), shown()
            picture('monitoring')
            v('finishOne()')
            wait("document.querySelector('#standing').innerText.includes('等待 1 个 Codex 子任务')", 'one worker left')
        else:
            b.open(origin + path + '?monitor-workers', "!!document.querySelector('.th-row')", 'console monitoring',
                   width=1280,height=844,deviceScaleFactor=1,mobile=False)
            click('.th-row')
            wait("document.body.innerText.includes('等待 2 个 Codex 子任务')", 'console monitoring count')
            assert v("document.querySelector('.task-card').innerText.includes('正在核对')"), shown()
            picture('monitoring')
        if phone:
            b.open(origin + '/chat/?id=' + 'd'*32 + '&monitor-workers&mixed',
                   "document.querySelector('#standing')?.innerText.includes('等待 2 个子任务')", 'phone mixed workers',
                   width=390,height=844,deviceScaleFactor=1,mobile=True)
            v('finishOne()')
            wait("document.querySelector('#standing').innerText.includes('等待 1 个 AGY 子任务')", 'only AGY left')
            assert v("document.body.innerText.includes('三处数字一致。')"), shown()
        else:
            b.open(origin + path + '?monitor-workers&mixed', "!!document.querySelector('.th-row')", 'console mixed workers',
                   width=1280,height=844,deviceScaleFactor=1,mobile=False)
            click('.th-row')
            wait("document.body.innerText.includes('等待 2 个子任务')", 'mixed worker count')
            click('.subtask-bar-toggle')
            wait("document.querySelector('.subtask-bar-list')?.innerText.includes('检查图表')", 'both workers listed')
        assert v("document.body.innerText.includes('检查图表') && /AGY|Antigravity/i.test(document.body.innerText) && document.body.innerText.includes('Codex')"), shown()
        picture('mixed')
        b.open(origin + path + '?confirm-worker',
               "document.querySelector('#status-bar:not([hidden])') && document.querySelectorAll('.work-row').length > 0" if phone else "document.querySelector('.th-row')",
               tag + ' confirmation',
               width=390 if phone else 1280,height=844,deviceScaleFactor=1,mobile=phone)
        assert v("[...document.querySelectorAll('.th-row, .work-row .row-title')].every(e=>!e.innerText.includes('比对数字'))"), shown()
        picture('confirm')
        if phone:
            assert v("Object.fromEntries(['waiting','running','paused'].map(st=>[st,document.querySelector(`[data-status=\"${st}\"] .sf-n`).textContent]))") == {'waiting':'1','running':'0','paused':'0'}, shown()
        else:
            assert v("((document.querySelector('.th-row')?.innerText || '').includes('等待确认') || document.body.innerText.includes('等我拍板'))"), shown()
        if not phone:
            click('.th-row')
            wait("document.querySelector('#parent-bar, .parent-back')?.innerText.startsWith('返回')", 'worker confirmation')
        b.open(origin + path + '?busy-worker',
               "document.querySelector('#status-bar:not([hidden])') && document.querySelectorAll('.work-row').length > 0" if phone
               else "!!document.querySelector('.th-row')",
               tag+' worker busy',
               width=390 if phone else 1280,height=844,deviceScaleFactor=1,mobile=phone)
        if phone:
            assert v("Object.fromEntries(['waiting','running','paused'].map(st=>[st,document.querySelector(`[data-status=\"${st}\"] .sf-n`).textContent]))") == {'waiting':'0','running':'1','paused':'0'}, shown()
        else:
            click('.th-row')
            wait("!!document.querySelector('.task-card, .thread-view, .task-details')", 'one active parent detail')
        if phone:
            b.open(origin + '/chat/?session=00000000-0000-4000-8000-000000000001&dir=文档&tool=claude&many-tasks',
                   "!!document.querySelector('.past-tasks')", 'partial history',width=390,height=844,deviceScaleFactor=1,mobile=True)
            assert v("document.querySelectorAll('.task').length===10 && document.querySelectorAll('.past-tasks .task').length===8"), shown()
            assert v("document.body.innerText.indexOf('更新答复') < document.body.innerText.indexOf('中间内容') && !document.body.innerText.includes('旧答复')"), shown()
            assert v("document.body.innerText.lastIndexOf('任务1') < document.body.innerText.indexOf('最后答复') && document.body.innerText.includes('任务1')"), shown()
            picture('many')
            b.open(origin + '/chat/?session=00000000-0000-4000-8000-000000000001&dir=文档&tool=claude&exec-worker',
                   "document.querySelector('.task')?.innerText.includes('进行中')", 'exec running',
                   width=390,height=844,deviceScaleFactor=1,mobile=True)
            assert v("innerWidth===390 && document.documentElement.clientWidth===390 && document.body.scrollWidth<=390"), shown()
            picture('exec-running')
            v('window.finishWorker()')
            wait("document.querySelector('.task')?.innerText.includes('页面已更新')", 'exec completion without reload')
            assert v("document.querySelectorAll('.task').length===1 && document.querySelector('.task').innerText.includes('已完成')"), shown()
            picture('exec-completed')
        print(tag, 'main only, orphan group, ownership, merged result, details, source and return, reload passed')


if __name__ == '__main__':
    run_browser(SCRIPT, check)
