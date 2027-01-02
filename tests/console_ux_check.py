"""Regression checks for console search banner, combobox a11y, parallel board accuracy,
queue vs send semantics, quota/reset visibility, long-output navigation, and diagnostics."""
import functools
import http.server
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from readme_pictures import Browser


class QuietStatic(http.server.SimpleHTTPRequestHandler):
    def handle_one_request(self):
        try:
            super().handle_one_request()
        except ConnectionResetError:
            # Closing Chromium for the cold-start test can drop a speculative socket before its first GET.
            if hasattr(self, "raw_requestline"):
                raise
            self.close_connection = True

    def log_message(self, *args):
        pass


FIXTURE = r"""
window.__ux = { termCalls: 0, errors: [] };
addEventListener('error', e => __ux.errors.push(e.message));
addEventListener('unhandledrejection', e => __ux.errors.push(String(e.reason)));

const now = Date.now();
const projects = Array.from({length: 10}, (_, i) => `proj-${String(i + 1).padStart(2, '0')}`);
const terminals = [
  {
    id: 'a'.repeat(30) + '01', tool: 'claude', dir: 'proj-01', folder: 'E:/Work/proj-01',
    title: '价签插件：权限审批测试', state: 'running', phase: 'confirm', status: 'confirm', form: 'chat',
    session: '00000000-0000-4000-8000-000000000001', seq: 10, created: now - 60000, phase_at: now - 10000,
    ask: '允许执行 npm test 吗？', said: '准备运行测试',
  },
  {
    id: 'a'.repeat(30) + '02', tool: 'codex', dir: 'proj-02', folder: 'E:/Work/proj-02',
    title: '并行构建：运行中任务', state: 'running', phase: 'busy', status: 'busy', form: 'chat',
    session: '00000000-0000-4000-8000-000000000002', seq: 12, created: now - 50000, phase_at: now - 8000,
    said: '正在分析渲染耗时…',
  },
  {
    id: 'a'.repeat(30) + '03', tool: 'agy', dir: 'proj-03', folder: 'E:/Work/proj-03',
    title: '文档检查：已打开空闲', state: 'running', phase: 'idle', status: 'idle', form: 'chat',
    session: '00000000-0000-4000-8000-000000000003', seq: 8, created: now - 40000, phase_at: now - 5000,
    said: '等待下一条消息',
  },
];
const sessions = [
  {
    id: '10000000-0000-4000-8000-000000000001', title: '数据分析周报汇总', tool: 'claude',
    dir: 'proj-01', folder: 'E:/Work/proj-01', last: '包含多节长输出', updated: now - 90000, live: false,
  },
];
const longMd = '# 总体结论\n' + '核心摘要内容。'.repeat(70) + '\n\n## 第一节 性能数据\n' + '详细指标说明。'.repeat(75) + '\n\n## 第二节 优化建议\n' + '分批实施方案。'.repeat(75);
const longMessages = [
  { id: 'u1', role: 'user', text: '第一轮：请输出完整性能分析' },
  { id: 'a1', role: 'assistant', text: longMd },
  { id: 'u2', role: 'user', text: '第二轮：给出优先级排序' },
  { id: 'a2', role: 'assistant', text: '已按最高收益排定 4 个批次。' },
  { id: 'u3', role: 'user', text: '第三轮：补齐验证脚本' },
  { id: 'a3', role: 'assistant', text: longMd },
];
const chatChunks = [
  { seq: 1, data: JSON.stringify({ t: 'item', id: 'u1', kind: 'user', text: '检查进度' }) + '\n' },
  { seq: 2, data: JSON.stringify({ t: 'item', id: 'a1', kind: 'text', text: '正在执行分析' }) + '\n' },
  { seq: 3, data: JSON.stringify({ t: 'state', state: 'busy', at: now - 8000 }) + '\n' },
];
const quotas = [
  { tool: 'claude', at: now, windows: [{ name: 'five_hour', used: 95.0, resets: Math.floor((now + 35 * 60000) / 1000) }] },
  { tool: 'codex', at: now, windows: [], billing: { type: 'api', balance: '12.5', unit: 'USD' } },
  { tool: 'agy', at: now, windows: [], why: '未登录账号' },
];

const origFetch = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), p = url.pathname;
  if (!p.startsWith('/api/')) return origFetch(input, init);
  if (p === '/api/session') return Response.json({ signed_in: true, version: '2.4.4' });
  if (p === '/api/terminal' && url.searchParams.has('terminal')) {
    __ux.termCalls++;
    const after = Number(url.searchParams.get('after') || 0);
    if (after > 0) {
      return new Promise((resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('abort', 'AbortError')), { once: true });
      });
    }
    return Response.json({ chunks: chatChunks, after: 3, first_seq: 1, terminal: { state: 'running' } });
  }
  if (p === '/api/terminal') {
    if (url.searchParams.has('rev')) {
      return new Promise((resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('abort', 'AbortError')), { once: true });
      });
    }
    return Response.json({
      rev: 1,
      device: {
        online: true, enabled: true, version: '2.4.4', environment_id: 'ux-check',
        workspaces: projects,
        projects: projects.map(n => ({ name: n, path: `E:/Work/${n}` })),
        tools: ['claude', 'codex', 'agy', 'shell'],
        features: ['chat', 'chat-agy', 'chat-params', 'chat-model', 'handover', 'reopen', 'teams', 'teams-models', 'work', 'chains'],
        quotas, team_cards: [],
      },
      terminals, sessions,
    });
  }
  if (p === '/api/conversation') return Response.json({ messages: longMessages, stamp: 's1' });
  if (p === '/api/work') return Response.json({ schedules: [], chains: [], models: {} });
  return Response.json({});
};
"""


# Shared console scenario. The overview includes the same task twice and only carries a summary.
FLOW = r"""
mock.fails=false;
mock.projects=['05-探针','10-remote-cli','论文','音乐库'];
mock.features=['chat','chat-agy','teams','teams-roster','teams-answer','teams-v2','teams-autonomy','robots','robots-v2','schedule-days','teams-auto-dir','teams-status','teams-multi-dir'];
const now=Date.now(), reset=new Date().setHours(3,30,0,0)/1000;
const team=(id,title,dir,state,note,tool='claude')=>({id,title,dir,state,goal:title,mode:'lead',note,tools:[tool],updated:now});
const question={task_id:'a1',ask_id:'v',title:'线路测试',tool:'codex',question:'是否执行 git push origin main？',choices:['执行 git push origin main','先不执行']};
const one={...team('a','观影线路优化','05-探针','running','等待确认'),goal:'优化观影线路，切换时不断流，逐条核对可用性，整理测试结果和回滚办法。',autonomy:'auto',waiting_question:question,task_counts:{total:3,waiting:1,done:2,running:0},leader:{tool:'claude',session:'lead'},former:[{tool:'codex',session:'old'}],merged:[{id:'old-job',title:'优化观影线路',state:'stopped'}],members:{leader:'live'},member_sessions:{leader:{id:'lead',tool:'claude'}},tasks:[{task_id:'a2',state:'completed',title:'检查播放连续性',tool:'claude',session:'a2',said:'切换时播放正常'},{task_id:'a3',state:'completed',title:'核对备用线路',tool:'codex',session:'a3',said:'备用线路可用'},{...question,state:'waiting',session:'a1'}],log:[{who:'leader',text:'已核对播放连续性和备用线路。',at:now}]};
const running={...team('b','授权流程发版','10-remote-cli','running','正在构建安装包','codex'),task_counts:{total:4,done:2,running:2},tasks:['核对签名','检查授权','构建安装包','测试登录'].map((title,i)=>({title,tool:i%2?'claude':'codex',task_id:'b'+i,session:'b'+i,state:i<2?'completed':'running',said:['签名匹配','授权已生效','正在编译电脑端','正在核对返回值'][i]}))};
const agy={id:'agy-parent',tool:'agy',title:'核对发版材料',dir:'10-remote-cli',updated:now-100,live:true,status:'busy',now:true,last:'正在整理结果',reach:['say']};
const saved=[{id:'lead',tool:'claude',title:'现任领队',dir:one.dir,updated:now},{id:'old',tool:'codex',title:'前任领队',dir:one.dir,updated:now}, ...one.tasks.concat(running.tasks).map(t=>({id:t.session,tool:t.tool,title:t.title,dir:'10-remote-cli',updated:now,child:{...t,parent_tool:t.session==='a2'?'codex':'claude',parent_session:t.session==='a2'?'old':'lead'}}))];
for(const t of saved.filter(x=>x.id.startsWith('b'))) { t.child.parent_session='build';t.child.parent_tool='codex'; }
running.leader={tool:'codex',session:'build'};
const workers=['检查配置','生成报告'].map((title,i)=>({id:'worker'+i,tool:i?'codex':'claude',title,dir:agy.dir,updated:now,child:{title,task_id:'cccc000'+i,parent_tool:'agy',parent_session:agy.id,state:i?'completed':'running',said:i?'报告已经生成':'正在读取配置',result:i?'报告已经生成\n第二行结果':''}}));
mock.talks=[...saved,agy,...workers];
mock.teams=[one,running,{...team('p','论文表格核对','论文','paused','等待额度恢复','codex'),retry_at:reset},team('f','检查线路播放记录','05-探针','failed','无法读取播放记录'),team('d','整理测试结果','10-remote-cli','done','3 项检查均已通过。'),{...team('x','历史巡检','05-探针','done',''),archived:true}];
mock.robots=[{id:'r',name:'每晚检查站点状态',tool:'codex',dir:'05-探针',text:'检查站点',crew:[],on:true,kind:'daily',time:'09:30',state:'idle',last:null}];
const paused={id:'7'.repeat(32),tool:'claude',session:'quota',form:'chat',state:'running',phase:'idle',seq:0,dir:'论文',title:'核对 Teams.cs 的 HandleFailure()',limit:{state:'waiting',resets:reset,auto:true}};
mock.terminals=[paused];
const requests=['git push origin main','python C:/work/scripts/test.py --path D:/docs','git status'].map((command,i)=>({t:'ask',id:'q'+i,command,options:i===2?[]:[{id:'allow',label:'批准'},{id:'deny',label:'拒绝'}],risk:'high',risk_reason:i?'':'即将推送到 origin/main'}));
window.answers=[];window.approvals=()=>{mock.terminals=requests.map((r,i)=>({...paused,id:String(i+1).repeat(32),session:'q'+i,title:'审批 '+i,phase:'confirm',ask:r.command,seq:1,limit:null}));RemoteAiConsoleRefresh()};
const previous=window.fetch;
window.fetch=async(input,init)=>{
 const url=new URL(input,location.href),op=init?.body && JSON.parse(init.body),term=url.searchParams.get('terminal');
 if(op?.action==='answer'){answers.push(op);mock.terminals=mock.terminals.filter(t=>t.id!==op.terminal);return Response.json({state:'done'})}
 if(op?.action==='team_answer') {one.waiting_question=null;one.task_counts.waiting=0;one.tasks.at(-1).state='running';one.task_counts.running=1;saved.find(t=>t.id==='a1').child.state='running';}
 if(op?.action==='team_start'&&mock.duplicate&&op.item.duplicate==='ask'){mock.starts.push(op.item);return Response.json({duplicate:{id:'b',title:running.title,status:'running'}})}
 if(url.pathname==='/api/terminal'&&term){const ask=requests[Number(term[0])-1];return Response.json({chunks:[{seq:1,data:JSON.stringify(ask)+'\n'}],after:1,terminal:{state:'running'}})}
 if(op?.action==='read') return Response.json({messages:[{role:'user',text:'请检查配置并生成报告。'},{role:'assistant',text:'已派出两项检查。'}]});
 const result=await previous(input,init);
 if(url.pathname==='/api/terminal'&&!op&&!url.searchParams.has('rev')){
  const data=await result.json();data.sessions=mock.talks;data.device.team_cards=[...mock.teams,mock.teams[0]].map(({tasks,log,...card})=>card);return Response.json(data);
 }
 return result;
};
"""


def work_flow(b, url, out):
    from console_scale_check import FIXTURE as boundary
    run, wait = b.value, b.until
    b.ask('Page.addScriptToEvaluateOnNewDocument', source=boundary + FLOW)

    def check(expr):
        assert run(expr), (expr, run('[errors,document.body.innerText.slice(-950)]'))

    def click(selector):
        run(f'$({selector!r}).click(); settled()')

    def shot(name):
        run('settled()')
        check("!errors.length && document.documentElement.scrollWidth<=innerWidth && $$('.home-inner,.work-card,.dlg,.dlg-body,.team-body,.thread-head,.quick-dispatch,.subtask-bar').every(e=>e.scrollWidth<=e.clientWidth+1)")
        check("$$('button,summary,select').filter(e=>e.offsetWidth&&e.closest('.home,.sidebar,.team-detail,.dlg,.subtask-bar')).every(e=>e.offsetWidth>=44&&e.offsetHeight>=44)")
        if out:
            b.picture(out / f'{name}-{width}.png')

    def write(words):
        run(f"enterText('.quick-dispatch textarea',{words!r});settled()")

    enter = "$('.quick-dispatch textarea').focus();key('Enter',{ctrlKey:true});settled()"
    home = "key('0',{ctrlKey:true});settled()"
    counts = """$$('.kpi-cell').every(k=>{const g=$(`[data-group=${k.dataset.status}]`);if(!g)return Number(k.querySelector('.kpi-val').textContent)===0;return Number(k.innerText.match(/\\d+/)[0])===Number(g.querySelector('.sec-count').textContent)&&Number(g.querySelector('.sec-count').textContent)===g.querySelectorAll('.work-card').length}) && Number($('.nav-badge')?.textContent||0)===Number($('.kpi-val').textContent)"""
    for width in (1440, 390):
        b.open(url, "!!$('.login input')", 'login', width=width,height=900 if width>400 else 844,deviceScaleFactor=1,mobile=width<400)
        run("RemoteCliPaint('pixel');enterText('.login input','test');settled()")
        run("$('.login').requestSubmit();settled()")
        run('mock.unlock()')
        wait("!!$('.work-card') && !!$('.work-subtasks-more')", 'all task rows')
        click('.nav-item')
        run('document.fonts.ready.then(()=>true)')
        for mode in ('list','board'):
            if mode=='board': click('.home-head button:last-child')
            check(counts)
            check("$$('[data-group=waiting] .work-card').length===1 && $('.nav-badge').textContent==='1' && $('[data-status=paused] .kpi-val').textContent==='2'")
            check("$('[data-group=paused]').innerText.includes('Teams.cs') && $$('[data-group=paused] .work-progress').every(e=>e.innerText.includes('03:30 自动继续'))")
            check("$('.work-progress').innerText.includes('2/3') && $('.work-toggle[aria-label=\"成员与子任务 3\"]').textContent==='›3' && ($('.work-card .work-toggle')?.textContent || '›')==='›'")
            check("$$('.work-card:first-child')[0].querySelectorAll('[data-state=completed]').length===2 && $('.work-subtasks button').dataset.state==='waiting' && $('.work-actions').innerText.includes(question.question) && $('.work-actions .btn').innerText===question.choices[0]")
            check("$('[data-group=running] .work-progress').innerText.includes('2/4') && $$('[data-group=running] .work-card:first-child [data-state]').length===3")
            shot(mode)
        click('.home-head button:first-child')
        run('paused.limit.auto=false;RemoteAiConsoleRefresh();settled()')
        check("$$('[data-group=paused] .work-progress').every(e=>e.innerText.includes('03:30 自动继续'))")
        for state in ('running','paused','done'):
            click(f'[data-status={state}]')
            if state=='done': check("$('.work-card').innerText.includes('3 项检查均已通过')")
            shot(state)
            click(f'[data-status={state}]')
        click('.work-subtasks-more')
        check("$$('[data-group=running] .work-card:first-child [data-state]').length===4")
        click('.work-card .work-open')
        wait("!!$('.team-detail h1')",'team detail')
        check("$$('.task-member').length===3 && $('.task-member').innerText.includes('等回答') && $('.team-decision').innerText.includes(question.question) && !$('.team-body .banner,.inspector')")
        shot('detail')
        click('.team-detail .head-actions button')
        check("document.activeElement===$('.composer textarea')")
        run(home)
        run("$$('.work-open').find(e=>e.innerText.includes('核对发版材料')).click();settled()")
        wait("!!$('.subtask-bar')", 'subtask bar')
        check("((r)=>r.top>=0 && r.bottom<=innerHeight && r.width>0 && r.height>=44 && $('.subtask-bar-toggle').contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))($('.subtask-bar-toggle').getBoundingClientRect())")
        check("/子任务 2.*运行中 1.*已完成 1/s.test($('.subtask-bar').innerText) && !$('.worker-dock')")
        shot('subtask-collapsed')
        click('.subtask-bar-toggle')
        check("$$('.subtask-row').length===2 && ['检查配置','生成报告','运行中','已完成','正在读取配置','报告已经生成'].every(t=>$('.subtask-bar').innerText.includes(t))")
        shot('subtask-expanded')
        click('.subtask-result-toggle')
        check("$('.subtask-result').innerText.includes('第二行结果')")
        click('.subtask-open')
        wait("!!$('.parent-back')",'return to parent')
        click('.parent-back')
        run("Object.assign(workers[0].child,{state:'completed',said:'配置正确'});agy.live=false;RemoteAiConsoleRefresh()")
        wait("$('.subtask-bar')?.innerText.includes('已完成 2')",'both completed and closed')
        run(home)
        run("$$('.sidebar .th-row').find(e=>e.textContent.includes('核对发版材料')).click();settled()")
        check("$('.subtask-bar').innerText.includes('已完成 2')")
        click('.subtask-bar-toggle')
        check("$$('.subtask-row').length===2 && $('.subtask-bar').innerText.includes('配置正确')")
        run(home)
        run("key('n',{ctrlKey:true});settled()")
        shot('new')
        check("$$('.dispatch-template').length===5 && new Set($$('.dispatch-template').map(b=>b.offsetTop)).size===1")
        click('.dispatch-template')
        check("$('.quick-dispatch textarea').value==='查看本机所有正在进行的对话和任务进展，汇总卡点并帮我接着推进。重点：' && !$('.dispatch-template') && $('[aria-label=执行方式]').value==='' && $('[aria-label=自治档位]').value==='auto'")
        write('每晚检查站点状态')
        run("choose('[aria-label=执行时间]','later');settled()")
        shot('scheduled')
        run("choose('[aria-label=执行时间]','now');settled()")
        write('授权流程发版')
        check("$('.quick-dispatch .primary').textContent==='补充到原任务' && $('.quick-dispatch').innerText.includes('仍然新建')")
        shot('duplicate')
        run(enter)
        check("mock.followUps.length===1 && !mock.starts.length && $('.toast').innerText.includes('已送达')")
        click('.new-btn')
        write('刚才那个')
        run(enter)
        check("$('.quick-dispatch .primary').disabled && $$('.work-match-options button').length===4 && mock.followUps.length===1 && !mock.starts.length")
        click('.work-match-options button')
        write('刚才那个任务')
        check("$('.quick-dispatch .primary').disabled")
        click('.work-match-options button')
        run(enter)
        check("mock.followUps.length===2 && !mock.starts.length")
        click('.new-btn')
        write('授权流程发版需要进一步检查')
        check("$('.work-match button').textContent==='补充到原任务' && $('.quick-dispatch .primary').textContent==='开始'")
        click('.work-match button')
        check("mock.followUps.length===3 && !mock.starts.length")
        click('.new-btn')
        write('授权流程发版需要进一步检查')
        run('mock.duplicate=true;'+enter)
        check("mock.starts[0].duplicate==='ask' && $('.quick-dispatch .primary').textContent==='补充到原任务'")
        click('.dispatch-options .link-btn')
        wait("!!$('.team-detail') && mock.starts[1].duplicate==='separate'",'separate work opened')
        run(home)
        click('.new-btn')
        write('刚才那个')
        click('.work-match-options button:last-child')
        check("!$('.quick-dispatch .primary').disabled && $('.quick-dispatch .primary').innerText==='开始'")
        run('mock.duplicate=false;'+enter)
        wait("!!$('.team-detail') && mock.starts.length===3", 'explicit new task after follow')
        run(home)
        run('one.archived=true;RemoteAiConsoleRefresh();settled()')
        check(counts)
        check("$('.nav-badge').textContent==='1' && !!$('.work-actions .btn')")
        click('[data-group=waiting] .work-actions .link-btn')
        run("enterText('.work-reply input','再确认一下备用线路');settled()")
        click(".work-reply .primary")
        wait("mock.followUps.at(-1)?.team==='a' && mock.followUps.at(-1)?.text==='再确认一下备用线路' && !$('.work-reply')", 'a supplement is not a numbered answer')
        click('[data-group=waiting] .work-actions .btn')
        wait("!$('.nav-badge') && $('.kpi-val').textContent==='0'",'approval immediately leaves queue')
        check(counts)
        run('approvals()')
        wait("$$('.security-surface .btn').length===2",'command approvals')
        check("requests.every(a=>$$('.security-surface').some(e=>e.innerText.includes(a.command))) && $$('[data-group=waiting] .security-surface').every(e=>e.innerText.includes('高风险'))")
        check("$$('.security-surface')[2].querySelectorAll('button').length===1 && $$('.security-surface')[2].innerText.includes('打开查看')")
        check("$('.security-surface').innerText.includes(requests[0].risk_reason)")
        for index in (0,1):
            check("['批准','拒绝'].every(t=>[...$('.security-surface').querySelectorAll('button')].some(e=>e.innerText===t&&!e.disabled))")
            decision = ('allow','deny')[(index+int(width==390))%2]
            click('.security-surface '+('.btn' if decision=='allow' else '.danger-link'))
            wait(f"answers.at(-1)?.decision==='{decision}' && $('.nav-badge')?.textContent==='{2-index}'",'approval receipt')
            check(counts)
        # A conversation owned by a team, a robot run and a child with a prompt never stand alone.
        run("""busyComputer('10-remote-cli','b');mock.teams=[running];
          Object.assign(mock.talks[1],{robot:'r'});mock.robots[0].last={state:'running',tool:'claude',session:'talk-robot'};
          mock.robots[0].state='running';RemoteAiConsoleRefresh();settled()""")
        wait("$$('[data-group=waiting] .work-card').length===2 && !!$('[data-work=\"team:b\"]')",'child request moved to its owner')
        click('[data-group=running] [data-work^=team] .work-open')
        wait("!!$('.team-detail')",'the original team')
        run(home)
        wait("!!$('[data-group=running] [data-work^=robot]')", 'running robot')
        check(counts)
        check("$$('[data-group=running] .work-card').length===4 && $$('[data-group=waiting] .work-title strong').map(e=>e.textContent).sort().join()==='升级依赖,整理发布流程'")
        check("['重构登录页','补文档','授权流程发版','每晚检查站点状态'].every(t=>$$('[data-group=running] .work-title strong').some(e=>e.textContent===t)) && !$('.home').innerText.includes('成员的对话') && !$('.home').innerText.includes('巡检的对话')")
        check("$$('[data-group=waiting] .security-surface').length===2 && $$('[data-group=waiting] [data-state=waiting]').length===1")
        check('!errors.length')
        print(width, 'work queue, subtask persistence, original commands, duplicate choices and approval receipts passed')


def main():
    chrome = sys.argv[1]
    handler = functools.partial(QuietStatic, directory=str(ROOT / "web"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/console/"
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            b = Browser(chrome, tmp)
            try:
                b.ask("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
                b.open(url, "!!document.querySelector('.home-quota-strip')", "home quota strip",
                       width=1440, height=900, deviceScaleFactor=1, mobile=False)

                # 1. Quota strip with reset countdown, API billing & why + sidebar/home open count consistency
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('重置')"), "missing quota reset"
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('API 余额 12.5 USD')"), "missing API billing display"
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('额度未知')"), "failed quota reading must be unknown"
                assert not b.value("document.querySelector('.home-quota-strip').innerText.includes('未登录账号')")
                assert b.value("document.querySelector('.home-quota-strip').innerText.includes('Codex')"), "missing peer suggestion"
                assert b.value("""(() => {
                  const vals = [...document.querySelectorAll('.home-kpi-strip .kpi-cell .kpi-val')].map(e => e.textContent.trim());
                  return vals.length === 5 && [...document.querySelectorAll('.kpi-cell')].every((k, i) =>
                    (document.querySelector(`[data-group=${k.dataset.status}] .sec-count`)?.textContent || '0')===vals[i]);
                })()"""), "task counts diverged between status bar and groups"

                # 2. Search autocomplete=off + active filter banner + one-click reset
                assert b.value("document.querySelector('.side-search').getAttribute('autocomplete') === 'off'")
                b.value("""(() => {
                  const i = document.querySelector('.side-search');
                  i.focus(); i.value = '数据分析'; i.dispatchEvent(new Event('input', {bubbles:true}));
                })()""")
                b.until("!!document.querySelector('.side-filter-banner')", "search filter banner")
                assert b.value("document.querySelector('.side-filter-banner').innerText.includes('数据分析')")
                b.value("document.querySelector('.sfb-reset').click()")
                b.until("!document.querySelector('.side-filter-banner') && document.querySelector('.side-search').value === ''", "banner reset")

                # 3. Board confirm accuracy (no stale busy override) + pending queue clarity + dedupe
                b.value("document.querySelector('.home-head button:last-child').click()")
                b.until("!!document.querySelector('.work-board')", "task board")
                assert b.value("document.querySelectorAll('.work-board .work-card').length > 0"), "board has no task cards"
                assert b.value("""(() => {
                  const vals = [...document.querySelectorAll('.home-kpi-strip .kpi-val')].map(e => e.textContent.trim());
                  return vals.length === 5 && [...document.querySelectorAll('.kpi-cell')].every((k, i) =>
                    document.querySelector(`.work-board [data-group=${k.dataset.status}] .sec-count`).textContent===vals[i]);
                })()"""), "board counts diverged"

                # 4. SelectPopover combobox a11y + search filter
                b.value("document.querySelector('.new-btn').click()")
                b.until("!!document.querySelector('.quick-dispatch')", "new task")
                b.value("document.querySelector('.dispatch-more').click()")
                b.until("!!document.querySelector('.new-page')", "full new thread")
                assert b.value("""(() => {
                  const trs = Array.from(document.querySelectorAll('.cselect-trigger'));
                  return trs.length >= 2 &&
                    trs[0].getAttribute('role') === 'combobox' &&
                    trs[0].getAttribute('aria-label') === '项目：proj-01' &&
                    trs[1].getAttribute('aria-label') === 'AI 工具：Claude Code';
                })()"""), "SelectPopover combobox a11y mismatch"
                b.value("document.querySelector('.cselect-trigger').click()")
                b.until("!!document.querySelector('.cselect-search')", "SelectPopover search box")
                b.value("""(() => {
                  const s = document.querySelector('.cselect-search');
                  s.value = 'proj-08'; s.dispatchEvent(new Event('input', {bubbles:true}));
                })()""")
                b.until("document.querySelectorAll('.cselect-item').length === 1", "SelectPopover filtered to 1")
                b.value("document.querySelector('.cselect-item').click()")
                assert b.value("document.querySelector('.cselect-trigger').getAttribute('data-selected-value') === 'proj-08'")

                # 5. Long output TOC & turn stepper
                b.value("Array.from(document.querySelectorAll('.th-row')).find(e => e.textContent.includes('数据分析')).click()")
                b.until("document.querySelectorAll('.msg-toc').length >= 1", "long message TOC")
                b.value("(() => { const tl = document.querySelector('.timeline'); tl.scrollTop = 10; tl.dispatchEvent(new Event('scroll')); })()")
                b.until("!!document.querySelector('.tl-turn-stepper')", "turn stepper")

                # 6. Settings diagnostics, quota reset & API billing
                b.value("document.querySelector('.foot-btn').click()")
                b.until("document.querySelectorAll('.diag-cell').length === 4 && document.querySelectorAll('.quota-reset').length >= 1 && document.querySelectorAll('.quota-extra').length >= 2", "settings diag, reset & billing")

                # 7. Mobile 390px & 320px zero horizontal overflow
                for w in (390, 320):
                    b.ask("Emulation.setDeviceMetricsOverride", width=w, height=844, deviceScaleFactor=2, mobile=True)
                    b.value("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                    assert not b.value("document.documentElement.scrollWidth > window.innerWidth"), f"overflow at {w}px"

                errs = b.value("__ux.errors")
                assert not errs, f"console errors: {errs}"
                print("console_ux_check: all 7 UX, a11y, quota, board, queue, long-output & mobile assertions passed")
            finally:
                b.close()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            b = Browser(chrome, tmp)
            try:
                out = Path(sys.argv[2]) if len(sys.argv)>2 else None
                if out: out.mkdir(parents=True, exist_ok=True)
                work_flow(b,url,out)
            finally:
                b.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
