"""Exercise large histories, keyboard navigation and compact layouts against the built console.

    python tests/console_scale_check.py <chrome.exe> [<folder for the pictures>] [phone|console]

The phone's page and the console run in parallel by default. Name one to run it alone.
"""
import functools
import http.server
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from readme_pictures import Browser


class Static(http.server.SimpleHTTPRequestHandler):
    def handle_one_request(self):
        try:
            super().handle_one_request()
        except ConnectionResetError:
            # Chrome may drop an unused speculative connection on navigation.
            if hasattr(self, "raw_requestline"):
                raise
            self.close_connection = True

    def log_message(self, *args):
        pass


# Only the computer's network boundary is simulated. Keep these fixtures deterministic
# across midnight and let the app build its own ordering, search index and virtual rows.
FIXTURE = r"""
if (location.search === '?upgrade') localStorage.setItem('rcli-skin', 'night');
window.$ = s => document.querySelector(s);
window.$$ = s => Array.from(document.querySelectorAll(s));
window.enterText = (s, value) => {
  const input = $(s);
  input.focus();
  input.value = value;
  input.dispatchEvent(new Event('input', {bubbles: true}));
};
window.key = (key, opts = {}) => document.activeElement.dispatchEvent(
  new KeyboardEvent('keydown', {key, bubbles:true, cancelable:true, ...opts}));
window.hit = (s, opts = {}) => $(s).dispatchEvent(
  new MouseEvent('click', {bubbles:true, cancelable:true, ...opts}));
window.settled = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))));
window.inside = (selector, container) => {
  const box = $(selector)?.getBoundingClientRect(), area = $(container)?.getBoundingClientRect();
  return !!box && !!area && box.height > 0 && box.top >= area.top-1 && box.bottom <= area.bottom+1;
};
window.choose = (s, value) => {
  const select = $(s);
  select.value = value;
  select.dispatchEvent(new Event('change', {bubbles:true}));
};
window.projectShown = scope => $(scope + ' .project-label')?.textContent;
window.pickProject = async (scope, ...dirs) => {
  $(scope + ' .project-trigger').click();
  await settled();
  for (const dir of dirs) { $(`${scope} .project-option[data-value="${dir}"]`).click(); await settled(); }
  return true;
};
// What else goes on at the computer: a conversation at work and one that asks, beside a member of a task, the
// conversation a robot at work holds, and a subtask whose question belongs to the conversation that gave it out.
window.busyComputer = (dir, team) => {
  const now = Date.now(), folder = 'C:/Work/' + dir;
  mock.talks = [
    {id:'talk-busy',title:'重构登录页',tool:'claude',dir,folder,live:true,now:true,status:'busy',reach:['say'],origin:'命令行',updated:now,last:'正在改 login.ts'},
    {id:'talk-robot',title:'巡检的对话',tool:'claude',dir,folder,live:true,now:true,status:'busy',reach:['say'],updated:now},
    {id:'talk-owner',title:'整理发布流程',tool:'codex',dir,folder,live:true,now:true,status:'busy',reach:['say'],updated:now}];
  const terminal = (id, title, phase, more) => ({id:id.repeat(32),title,tool:'codex',form:'chat',state:'running',phase,dir,folder,created:now,phase_at:now,...more});
  mock.terminals = [
    terminal('a','升级依赖','confirm',{ask:'允许运行 npm test？'}),
    terminal('b','成员的对话','busy',{team}),
    terminal('c','子任务','confirm',{ask:'覆盖 CHANGELOG 吗？',child:{task_id:'s1',state:'running',parent_tool:'codex',parent_session:'talk-owner'}}),
    terminal('d','补文档','starting',{tool:'claude',state:'starting'})];
};
window.quietComputer = () => { mock.talks = []; mock.terminals = []; };
window.errors = [];
addEventListener('error', e => errors.push(e.message));
addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
window.mock = {teams:[], robots:[], starts:[], actions:[], login:0, revision:0, reads:0, fails:true, online:true, features:['chat','work','chains']};
const projects = Array.from({length:20}, (_, i) => `project-${i}`);
const start = new Date().setHours(0,0,0,0);
const sessions = Array.from({length:5000}, (_, i) => ({
  id:`id${i}`, title:`检索任务 ${i} · 消息同步与性能验证` + (i === 0 ? '长标题'.repeat(20) : ''),
  tool:i%2?'claude':'codex', dir:projects[i%20], folder:`C:/Work/${projects[i%20]}`,
  last:`第 ${i} 段模拟消息 Preview-${i}`, updated:i === 0 ? start-86400000 : start+5000-i, pinned:i===0
}));
const messages = Array.from({length:3000}, (_, i) => ({
  id:`m${i}`, role:['user','tool','assistant'][i%3],
  text:`记录 #${i}# ` + (i%3===2 ? '这是带有 **重点** 的多行回答。\n\n'.repeat(1+i%7) : '检验上下文'),
  detail:`步骤 ${i}`, result:`输出 #${i}#`
}));
const original = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input, location.href), path = url.pathname;
  if (!path.startsWith('/api/')) return original(input, init);
  const action = init?.body ? JSON.parse(init.body).action : '';
  if (path === '/api/session') return Response.json({signed_in:!location.pathname.startsWith('/console/')});
  if (path === '/api/login') {
    mock.login++;
    return new Promise(resolve => {mock.unlock = () => resolve(Response.json({ok:true}))});
  }
  if (path === '/api/terminal' && action === 'start') {
    mock.chat = JSON.parse(init.body);
    return Response.json({terminal:'new-terminal'});
  }
  if (path === '/api/terminal') {
    if (url.searchParams.has('rev')) return new Promise((resolve, reject) => {
      init.signal?.addEventListener('abort', () => reject(new DOMException('cancel','AbortError')), {once:true});
    });
    return Response.json({rev:++mock.revision, device:{online:mock.online, enabled:true, tools:['claude','codex'],
      team_cards:mock.teams, workspaces:mock.projects ?? projects, features:mock.features, environment_id:mock.env || 'test'}, terminals:mock.terminals || [], sessions:(mock.talks || []).concat(sessions)});
  }
  if (path === '/api/work' && action === 'robots') return Response.json({robots:mock.robots});
  if (path === '/api/work' && action === 'robot_set') {
    const {item} = JSON.parse(init.body);
    (mock.sets ||= []).push(item);
    if (mock.failStart) return Response.json({error:'连接中断'}, {status:503});
    const kept = {...item, ...(item.auto_dir ? {dir:'',dirs:[]} : {}), state:'idle',last:null}, at = mock.robots.findIndex(r => r.id === item.id);
    if (at < 0) mock.robots.push(kept); else mock.robots[at] = kept;
    return Response.json({robot:item});
  }
  if (path === '/api/work' && action === 'teams') return Response.json({teams:mock.teams});
  if (path === '/api/work' && action === 'team_say') {
    const op = JSON.parse(init.body);
    (mock.followUps ||= []).push(op);
    if (mock.rejectFollow) return Response.json({error:'原成员已不可用'}, {status:409});
    const team = mock.teams.find(t=>t.id===op.team);
    return Response.json({team: mock.pauseFollow ? {...team,state:'paused',note:'未能恢复原对话'} : team});
  }
  if (path === '/api/work' && action === 'team_start') {
    const {item} = JSON.parse(init.body);
    mock.starts.push(item);
    if (mock.failStart) return Response.json({error:'连接中断'}, {status:503});
    // as the computer lists it: where it begins, and no project of the task until one is found
    if (mock.openProject) return Response.json({error:mock.openProject}, {status:409});
    const team = {...item, ...(item.auto_dir ? {dir:(mock.projects ?? projects)[0],dirs:[]} : {}), state:'running'};
    mock.teams.push(team);
    return Response.json({team});
  }
  if (path === '/api/work' && ['team_answer','team_resume','robot_run'].includes(action)) {
    mock.actions.push(JSON.parse(init.body));
    return Response.json({});
  }
  if (path === '/api/work' && action === 'schedules') {
    if (mock.hold) return new Promise(resolve => {
      mock.release = () => resolve(Response.json({schedules:[]}));
    });
    if (mock.fails) return Response.json({error:'网络中断'}, {status:503});
    return Response.json({schedules:[{id:'demo',session:'id0',title:'每小时检查',tool:'codex',
      on:true,kind:'every',minutes:60,text:'运行自动检查',next:Date.now()+600000}]});
  }
  if (path === '/api/work' && action === 'chains') return Response.json({chains:[]});
  if (path === '/api/git' && action === 'git_branches') {
    const current = 'feature/'+'long-branch-'.repeat(10);
    return Response.json({current, branches:[{name:current, current:true, head:'main'}, {name:'main'}]});
  }
  if (path === '/api/conversation') {
    mock.reads++;
    return Response.json({messages});
  }
  return Response.json({});
};
"""


def exercise(browser, output):
    run, wait = browser.value, browser.until

    def verify(condition):
        assert run(condition), (condition, run("[errors, document.activeElement?.className, document.body.innerText.slice(0,400)]"))

    def capture(name):
        run("settled()")
        verify("Math.max(document.body.scrollWidth, document.documentElement.scrollWidth) <= innerWidth")
        if run("!!$('main.home,main.new-page')"):
            verify("$$('main').length===1 && $$('main h1').length===1")
        if output:
            browser.picture(output / (name + ".png"))

    def resize(width, height):
        browser.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 720)
        run("settled()")

    def tap(selector):
        point = run(f"""(() => {{
            const target = $({selector!r}), box = target.getBoundingClientRect();
            const x = box.left + box.width/2, y = box.top + box.height/2;
            return target.contains(document.elementFromPoint(x,y)) && {{x,y}};
        }})()""")
        assert point, f"unreachable touch target {selector}"
        browser.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
        browser.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        run("settled()")

    def check_missing_project(scope, goal, project):
        before = run("mock.starts.length")
        run("mock.projects=['project-0']; RemoteAiConsoleRefresh()")
        wait(f"$('{scope} [role=alert]')?.textContent==='原项目已不可用，请重新选择项目'", "unavailable project warning")
        verify(f"$('{scope} textarea').value==={goal!r} && $('{scope} .primary').disabled")
        verify(project)
        run(f"$('{scope} .primary').click(); $('{scope} textarea').focus(); key('Enter',{{ctrlKey:true}}); settled()")
        verify(f"mock.starts.length==={before} && !errors.length")

    def several_projects():
        """One goal over several folders, only where the computer says it can take them."""
        resize(1360, 900)
        run("delete mock.projects; mock.failStart=false; mock.features.push('teams-multi-dir'); RemoteAiConsoleRefresh()")
        run("$('.team-btn').click(); settled()")
        wait("$$('.quick-dispatch .dispatch-template')[1].textContent==='多项目并行'", "several projects offered")
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        verify("$('.project-options').ariaMultiSelectable==='true' && $$('.project-option.on').length===1")
        run("$$('.project-menu-head button')[1].click(); settled()")
        verify("projectShown('.quick-dispatch')==='选择项目' && $('.quick-dispatch .primary').disabled")
        run("$$('.project-menu-head button')[0].click(); settled()")
        verify("projectShown('.quick-dispatch')==='8 个项目' && $('.project-option[data-value=project-9]').disabled")
        run("$$('.project-menu-head button')[1].click(); settled()")
        for index in (3, 1, 2):
            run(f"$('.project-option[data-value=project-{index}]').click(); settled()")
        verify("projectShown('.quick-dispatch')==='3 个项目' && $('.project-menu-head [role=status]').textContent==='已选 3 个'")
        for skin in ('paper', 'night', 'pixel'):
            run(f"RemoteCliPaint('{skin}'); settled()")
            for width in (1360, 390):
                resize(width, 900 if width == 1360 else 844)
                verify("(b=>b.left>=0 && b.right<=innerWidth && b.top>=0 && b.bottom<=innerHeight)($('.project-menu').getBoundingClientRect())")
                verify("(e=>e.scrollWidth<=e.clientWidth)($('.project-options'))")
                capture(f"projects-{skin}-{width}")
        resize(1360, 900)
        run("RemoteCliPaint('paper'); key('Escape'); settled()")
        run("enterText('.quick-dispatch textarea','夜间推进三个项目'); settled()")
        before = run("mock.starts.length")
        run("key('Enter',{ctrlKey:true}); settled()")
        wait(f"mock.starts.length==={before + 1} && $('.team-detail h1')?.textContent==='夜间推进三个项目'", "work over several projects")
        verify("mock.starts.at(-1).dir==='project-3' && mock.starts.at(-1).dirs.join(',')==='project-3,project-1,project-2'")
        run("""mock.teams.at(-1).tasks=[
            {task_id:'s1',seq:1,title:'第一段',tool:'codex',state:'running',dir:'project-3'},
            {task_id:'s2',seq:2,title:'第二段',tool:'claude',state:'running',dir:'project-2'}];
            RemoteAiConsoleRefresh()""")
        wait("$$('.task-member .proj-tag').length===2", "a subtask names its project")
        verify("$$('.task-member .proj-tag').map(e=>e.textContent).join(',')==='project-3,project-2'")
        verify("$$('.head-meta .proj-tag').map(e=>e.textContent).join(',')==='project-3,project-1,project-2'")
        for width in (1360, 390):
            resize(width, 900 if width == 1360 else 844)
            capture(f"team-projects-{width}")
        run("$('.nav-item').click(); settled()")
        verify("$$('.work-row').some(e=>e.innerText.includes('夜间推进三个项目') && e.innerText.includes('project-3'))")
        run("$('.team-btn').click(); settled()")
        # one project keeps the plain form older computers know
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        run("$$('.project-menu-head button')[1].click(); settled()")
        run("$('.project-option[data-value=project-2]').click(); settled()")
        run("key('Escape'); enterText('.quick-dispatch textarea','只推进一个项目'); settled()")
        run("key('Enter',{ctrlKey:true}); settled()")
        wait(f"mock.starts.length==={before + 2}", "work in one project")
        verify("mock.starts.at(-1).dir==='project-2' && !('dirs' in mock.starts.at(-1))")
        run("$('.team-btn').click(); settled()")
        run("$$('.quick-dispatch .dispatch-template').at(-1).click(); settled()")
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        run("$$('.project-menu-head button')[1].click(); settled()")
        for index in (4, 5):
            run(f"$('.project-option[data-value=project-{index}]').click(); settled()")
        run("key('Escape'); settled()")
        verify("projectShown('.quick-dispatch')==='2 个项目' && !!$('.auto-form')")
        run("$('.quick-dispatch .primary').click(); settled()")
        wait("!$('.dlg') && mock.robots.at(-1).dirs?.join(',')==='project-4,project-5'", "a schedule over several projects")
        run("mock.features=mock.features.filter(f=>f!=='teams-multi-dir'); RemoteAiConsoleRefresh()")
        run("$('.team-btn').click(); settled()")
        wait("$$('.quick-dispatch .dispatch-template').length===4", "an older computer")
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        verify("$('.project-options').ariaMultiSelectable==='false' && !$('.project-menu-head')")
        run("$('.project-option[data-value=project-6]').click(); settled()")
        verify("!$('.project-menu') && projectShown('.quick-dispatch')==='project-6'")
        verify("!document.body.innerText.includes('转为协作') && !document.body.innerText.includes('托管中心') && !errors.length")
        run("key('Escape'); settled()")
        print('Several projects: choose, clear, limit, dir and dirs sent, tags, schedule and single-choice fallback passed', flush=True)

    def automatic_projects():
        """The computer finds the projects from the words; one or several can still be chosen at any time."""
        shown = "projectShown('.quick-dispatch')"
        resize(1360, 900)
        run("RemoteCliPaint('paper'); mock.failStart=false; mock.features.push('teams-v2','teams-multi-dir','teams-auto-dir'); RemoteAiConsoleRefresh()")
        run("$('.side-nav button').click(); settled()")
        run("$('.team-btn').click(); settled()")
        wait(f"{shown}==='自动选项目'", "nothing to choose at first")
        run("""mock.teams.push({id:'existing-team',goal:'原有协作',mode:'lead',state:'running',dir:'project-1',
          tasks:[{task_id:'original-task',title:'补回归',state:'completed'}]}); mock.chat=null; settled()""")
        before = run("mock.starts.length")
        send_follow = "$('.quick-dispatch textarea').focus(); key('Enter',{ctrlKey:true}); settled()"
        for i, address in enumerate(('继续协作「原有协作」', 'team_id=existing-team', 'task_id=original-task', '跟进子任务“补回归”')):
            run(f"enterText('.quick-dispatch textarea','{address}，继续检查'); settled()")
            verify("$('.quick-dispatch .primary').textContent==='发送到原目标'")
            run(send_follow)
            wait(f"mock.followUps?.length==={i+1} && !$('.quick-dispatch')", "continued the original team")
            run("$('.team-btn').click(); settled()")
            verify("mock.followUps.at(-1).team==='existing-team' && mock.followUps.at(-1).text==='继续检查'")
            verify("mock.followUps.at(-1).target==='original-task'" if i >= 2 else "!mock.followUps.at(-1).target")
        run("enterText('.quick-dispatch textarea','session=id1 继续上次检查'); settled()")
        run(send_follow)
        wait("mock.chat?.session==='id1' && !$('.quick-dispatch')", "continued the saved session")
        run("$('.team-btn').click(); settled()")
        verify("mock.chat.tool==='claude' && mock.chat.dir==='project-1' && mock.chat.text==='继续上次检查' && !mock.chat.fork")
        run("mock.teams.push({...mock.teams.at(-1),id:'duplicate'}); enterText('.quick-dispatch textarea','继续协作“原有协作”，补测试'); settled()")
        run(send_follow)
        wait("$('.quick-dispatch [role=alert]')?.innerText.includes('多个同名')", "ambiguous follow-up stays a draft")
        verify(f"mock.starts.length==={before} && mock.followUps.length===4 && !!$('.quick-dispatch textarea').value")
        for draft, hint in [('task_id=unknown 继续', '未找到'), ('team_id=  ', '格式'), ('team_id=existing-team 继续', '确认')]:
            run(f"mock.teams.at(-2).phase='decision'; enterText('.quick-dispatch textarea','{draft}'); settled()")
            run(send_follow)
            wait(f"$('.quick-dispatch [role=alert]')?.innerText.includes('{hint}')", "unsafe follow-up stays a draft")
            verify(f"mock.starts.length==={before} && mock.followUps.length===4 && !!$('.quick-dispatch textarea').value")
        run("mock.teams.splice(-2); mock.chat=null; enterText('.quick-dispatch textarea',''); settled()")
        verify("$$('.quick-dispatch .dispatch-template').map(b=>b.textContent).join()==='全局跟进,多项目并行,多线开发,文档审查,好价巡检' && !$('.quick-dispatch').innerText.includes('夜间')")
        for words, label in (("整理一下发布说明", "由电脑匹配项目"), ("修好 PROJECT-12 的测试", "自动 · project-12"), ("project-12 和 Project-3 都要改", "需要选择 · project-12、project-3")):
            run(f"enterText('.quick-dispatch textarea','{words}'); settled()")
            verify(f"{shown}==='{label}' && !$('.quick-dispatch .primary').disabled")
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        verify("$('.project-menu .project-option').classList.contains('project-auto') && $('.project-auto').ariaPressed==='true' && $('.project-auto').innerText.includes('电脑结合项目名、目录和对话标题匹配，不明确时再选择')")
        verify("$('.project-menu-note').textContent==='可单选或多选（最多 8 个）' && $$('.project-options .project-option').length===20 && !$('.project-options .on')")
        for skin in ('paper', 'night'):
            run(f"RemoteCliPaint('{skin}'); settled()")
            for width in (1360, 390):
                resize(width, 900 if width == 1360 else 844)
                verify("(b=>b.left>=0 && b.right<=innerWidth && b.top>=0 && b.bottom<=innerHeight)($('.project-menu').getBoundingClientRect())")
                verify("$$('.project-menu,.project-options,.quick-dispatch,.dispatch-options').every(e=>e.scrollWidth<=e.clientWidth) && $('.project-options').clientHeight>=84")
                capture(f"auto-projects-{skin}-{width}")
        resize(1360, 900)
        run("RemoteCliPaint('paper'); settled()")

        # an uncertain delivery keeps the ID; choosing projects, or going back to automatic, makes another request of it
        run("mock.starts=[]; mock.failStart=true; key('Escape'); settled()")
        send = "$('.quick-dispatch textarea').focus(); key('Enter',{ctrlKey:true}); settled()"
        for count in (1, 2):
            run(send)
            wait(f"mock.starts.length==={count} && !!$('.quick-dispatch [role=alert]') && !$('.quick-dispatch .primary').disabled", "automatic request failed")
        verify("mock.starts.every(s=>s.auto_dir===true && s.mode==='lead' && !('dir' in s) && !('dirs' in s)) && !!mock.starts[0].id && mock.starts[0].id===mock.starts[1].id")
        run("pickProject('.quick-dispatch','project-5','project-6')")
        verify(f"{shown}==='2 个项目' && $('.project-auto').ariaPressed==='false'")
        run("key('Escape'); settled()")
        run(send)
        wait("mock.starts.length===3 && !!$('.quick-dispatch [role=alert]')", "chosen projects failed")
        verify("mock.starts[2].dirs.join()==='project-5,project-6' && !('auto_dir' in mock.starts[2]) && mock.starts[2].id!==mock.starts[0].id")
        run("$('.quick-dispatch .project-trigger').click(); settled()")
        run("$('.project-auto').click(); settled()")
        verify(f"!$('.project-menu') && {shown}==='需要选择 · project-12、project-3' && document.activeElement===$('.quick-dispatch .project-trigger')")

        # a goal that leaves its project open: the computer's reason is shown, and the words stay to choose one
        why = "可能属于多个项目：project-12（写到“project-12”）、project-3（写到“project-3”）。请选择项目后再派"
        run(f"mock.failStart=false; mock.openProject='{why}'; settled()")
        run(send)
        wait(f"mock.starts.length===4 && $('.quick-dispatch [role=alert]')?.textContent==='{why}'", "the candidates and the reason")
        verify("$('.quick-dispatch textarea').value.includes('project-12') && !$('.team-detail') && !$('.quick-dispatch .primary').disabled")
        capture("auto-open-1360")
        run("mock.starts.pop(); mock.openProject=''; settled()")
        run(send)
        wait("mock.starts.length===4 && !!$('.team-detail')", "automatic request delivered")
        verify("mock.starts[3].auto_dir===true && $$('.head-meta .proj-tag').map(e=>e.textContent).join()==='项目待定'")
        run("$('.nav-item').click(); settled()")
        run("$('.team-btn').click(); settled()")
        verify(f"{shown}==='自动选项目' && $$('.work-row').some(e=>e.innerText.includes('project-12 和 Project-3'))")
        run("Object.assign(mock.teams.at(-1),{dir:'project-12',dirs:['project-12','project-3']}); RemoteAiConsoleRefresh()")
        wait("$$('.work-where').some(e=>e.textContent.includes('project-12'))", 'the projects it found')
        # standing work: automatic, then two projects, then automatic again; switching it off keeps it automatic
        run("mock.sets=[]; $$('.quick-dispatch .dispatch-template').at(-1).click(); settled()")
        run("$$('.dispatch-footer button').find(b=>b.textContent==='自动任务设置').click(); settled()")
        verify("projectShown('.dlg')==='由电脑匹配项目' && $('.robot-whole').textContent.includes('在 自动匹配的项目 里做')")
        run("enterText('.auto-form textarea','巡检 project-7 的价格'); settled()")
        verify("projectShown('.dlg')==='自动 · project-7'")
        capture("auto-robot-1360")
        run("mock.failStart=true; $('.dlg-foot .primary').click(); settled()")
        wait("mock.sets.length===1 && !!$('.dlg [role=alert]')", "a failed save")
        run("mock.failStart=false; $('.dlg-foot .primary').click(); settled()")
        wait("mock.sets.length===2 && !$('.dlg')", "saved")
        verify("mock.sets.every(s=>s.auto_dir===true && !('dir' in s) && !('dirs' in s)) && mock.sets[0].id===mock.sets[1].id")
        key = run("mock.robots.at(-1).id")
        card = f"$('[data-work=\"robot:{key}\"]')"
        press = lambda label: run(f"[...{card}.querySelectorAll('button')].find(b=>b.textContent==='{label}').click(); settled()")
        run("$('[data-group=scheduled] .fold-head button').click(); settled()")
        wait(f"!!{card}", 'scheduled card')
        run("Object.assign(mock.robots.at(-1),{dir:'project-7',dirs:['project-7']}); $$('.sidebar .th-row').find(e=>e.innerText.includes('检索任务')).click(); settled()")
        run("$('.nav-item').click(); settled()")
        run("$('[data-group=scheduled] .fold-head button').click(); settled()")
        wait(f"{card}?.querySelector('.work-where')?.textContent.includes('project-7')", 'project found')
        run(f"{card}.querySelector('.work-open').click(); settled()")
        press('停用')
        wait("mock.sets.length===3", 'switched off')
        wait(f"!!{card}?.closest('[data-group=paused]')", 'disabled robot')
        run(f"{card}.querySelector('.work-open')?.click(); settled()")
        verify("mock.sets[2].on===false && mock.sets[2].auto_dir===true && !('dir' in mock.sets[2]) && !('dirs' in mock.sets[2])")
        wait(f"[...({card}?.querySelectorAll('button') || [])].some(b=>b.textContent==='编辑' && !b.disabled)", "can be edited")
        press('编辑')
        verify("projectShown('.dlg')==='自动 · project-7'")
        run("pickProject('.dlg','project-2','project-4')")
        run("key('Escape'); $('.dlg-foot .primary').click(); settled()")
        wait("mock.sets.length===4 && !$('.dlg')", "two projects saved")
        verify("mock.sets[3].auto_dir===false && mock.sets[3].dir==='project-2' && mock.sets[3].dirs.join()==='project-2,project-4'")

        # opened over a conversation it still asks for no project
        run("$('.side-nav button').click(); settled()")
        run("$$('.sidebar .th-row').find(e=>e.innerText.includes('检索任务')).click()")
        wait("!!$('.timeline')", "a conversation")
        browser.ask("Input.dispatchKeyEvent", type="rawKeyDown", key="N", code="KeyN", modifiers=10, windowsVirtualKeyCode=78)
        browser.ask("Input.dispatchKeyEvent", type="keyUp", key="N", code="KeyN", windowsVirtualKeyCode=78)
        wait("projectShown('.dlg')==='自动选项目'", "Ctrl+Shift+N")
        capture("auto-dialog-1360")
        run("key('Escape'); settled()")

        # the whole form: automatic only where a leader shares the work out
        run("$('.team-btn').click(); settled()")
        run("$('.dispatch-more').click(); settled()")
        run("enterText('.new-box textarea','把 project-9 的文档补全'); settled()")
        # the project chosen for this draft earlier is still its choice
        verify("projectShown('.new-page')==='project-0'")
        run("$('.new-page .project-trigger').click(); settled()")
        run("$('.project-auto').click(); settled()")
        verify("projectShown('.new-page')==='自动 · project-9' && !$('.new-foot .primary').disabled")
        for width in (1360, 390):
            resize(width, 900 if width == 1360 else 844)
            verify("$('.new-page').scrollWidth<=$('.new-page').clientWidth")
            capture(f"auto-new-{width}")
        resize(1360, 900)
        run("if (!$('.team-mode-bar')) $('.team-advanced').click(); settled()")
        for mode in (1, 2, 3):
            run(f"$$('.team-mode-bar button')[{mode}].click(); settled()")
            verify("!$('.new-page .project-trigger') && projects.includes($('.new-field .cselect-val').textContent)")
        run("$('.team-mode-bar button').click(); settled()")
        verify("projectShown('.new-page')==='自动 · project-9'")
        before = run("mock.starts.length")
        run("$('.new-foot .primary').click(); settled()")
        wait(f"mock.starts.length==={before + 1} && !!$('.team-detail')", "the form delivered")
        verify("mock.starts.at(-1).auto_dir===true && mock.starts.at(-1).mode==='lead' && !('dir' in mock.starts.at(-1)) && !('dirs' in mock.starts.at(-1))")

        # robots need `robots-v2` as well; a computer without either asks for a project as before
        run("mock.features=mock.features.filter(f=>f!=='robots-v2'); RemoteAiConsoleRefresh()")
        run("$('.team-btn').click(); settled()")
        run("choose('.quick-dispatch [aria-label=执行时间]','later'); settled()")
        wait(f"{shown}==='project-0'", "a robot of an older computer")
        run("choose('.quick-dispatch [aria-label=执行时间]','now'); settled()")
        verify(f"{shown}==='自动选项目'")
        run("mock.features=mock.features.filter(f=>f!=='teams-auto-dir'); RemoteAiConsoleRefresh()")
        wait(f"{shown}==='project-0'", "an older computer")
        run("enterText('.quick-dispatch textarea','旧电脑端任务'); settled()")
        run(send)
        wait(f"mock.starts.length==={before + 2}", "older request")
        verify("mock.starts.at(-1).dir==='project-0' && !('auto_dir' in mock.starts.at(-1)) && !errors.length")
        print('Automatic projects: default, hints, one-press return, retry ID, single AI, robots, dialog, form and older computers passed', flush=True)
    run("enterText('.login input','test'); settled()")
    run("$('.login').requestSubmit(); $('.login').requestSubmit(); settled()")
    verify("mock.login === 1 && $('.login button').disabled && $('.login input').readOnly")
    run("mock.unlock()")
    wait("!!$('.home-error')", "the failed schedule must not hide the other tasks")
    verify("$$('.side-nav .nav-label').map(b=>b.textContent).join(',')==='任务'")
    verify("!$('.hub-summary,.resume-thread') && !$('.home .quick-dispatch')")
    verify("$$('.state-strip button span').map(b=>b.textContent).join(',')==='等我拍板,运行中,暂停,失败,已完成' && $$('.state-strip button b').every(e=>e.textContent==='0')")
    run("mock.fails=false; $('.home-error button').click()")
    wait("!$('.home-error') && $('.legacy-rules summary')?.innerText.includes('(1)')", "retry updates only the current view")
    capture("overview")
    verify("!$('link[href*=\"themes/pixel.css\"]')")
    run("$('.side-foot button').click(); settled()")
    run("$('.skin[data-choice=pixel]').click(); settled()")
    wait("getComputedStyle($('.nav-item'),'::before').backgroundImage.includes('station-icons')", "pixel navigation")
    verify("localStorage.getItem('rcli-skin')==='pixel' && $('.skin.on').dataset.choice==='pixel'")
    run("document.fonts.ready.then(()=>true)")
    capture("pixel-settings")
    run("$('.dlg-head button').click(); settled()")
    for width in (320, 390, 430, 1440):
        resize(width, 900 if width == 1440 else 844)
        verify("$('.home-inner').getBoundingClientRect().width > 0")
        verify(f"innerWidth==={width} && document.documentElement.clientWidth===innerWidth")
        verify("$('.home-inner').scrollWidth <= $('.home-inner').clientWidth")
        verify("$('.state-strip').scrollWidth <= $('.state-strip').clientWidth")
        capture(f"pixel-overview-{width}")
    verify("document.fonts.check('18px Valley') && getComputedStyle($('.home h1')).fontFamily.includes('Valley')")
    positions = run("$$('.nav-item').map(b=>getComputedStyle(b,'::before').backgroundPosition.replaceAll('0px','0%'))")
    assert positions == ['25% 0%'], positions
    verify("$('.home h1').innerText==='任务' && !$('.legacy-rules').open")
    verify("$('.legacy-rules summary').innerText==='旧版定时提问与接力 (1)' && !$('.legacy-schedules').checkVisibility()")
    run("$('.legacy-rules summary').click(); settled()")
    verify("$('.legacy-rules').open && $('.legacy-chains').offsetHeight>0 && $('.legacy-schedules').offsetHeight>0")
    wait("$('.auto-card')?.innerText.includes('每小时检查')", "loaded schedule")
    run("mock.online=false; RemoteAiConsoleRefresh()")
    wait("!!$('.home-offline')", "offline state")
    verify("$('.auto-card').innerText.includes('待同步') && $$('.auto-card-acts button:disabled').length===3")
    run("mock.online=true; mock.fails=true; RemoteAiConsoleRefresh()")
    wait("!!$('.home-error')", "failed reconnect")
    verify("$('.home-error').innerText.includes('上次') && !!$('.auto-card')")
    run("mock.hold=true; $('.home-error button').click()")
    wait("!!mock.release", "pending request")
    run("mock.hold=false; mock.fails=false; mock.features=['chat','chains']; RemoteAiConsoleRefresh()")
    wait("!$('.legacy-rules')", "removed feature")
    run("mock.features.push('work'); RemoteAiConsoleRefresh()")
    wait("!!$('.legacy-schedules') && !!$('.legacy-chains')", "work restored")
    run("$('.legacy-rules summary').click(); settled()")
    wait("$('.legacy-schedules .auto-card')?.innerText.includes('每小时检查')", "updated schedule")
    run("mock.release(); settled()")
    verify("$('.legacy-schedules .auto-card').innerText.includes('每小时检查') && !$('.home-error')")
    run("mock.features=['chat']; RemoteAiConsoleRefresh()")
    wait("!$('.legacy-rules') && !!$('.state-strip') && !$('.home-error')", "no legacy capabilities")
    run("mock.features.push('work','chains'); RemoteAiConsoleRefresh()")
    wait("$('.legacy-rules summary')?.innerText==='旧版定时提问与接力 (1)' && !$('.legacy-rules').open", "restored rules collapsed")
    run("$('.side-nav button').click(); settled()")
    print("Login, pinned dates, partial failure, retry, recovery and stale responses passed", flush=True)

    run("enterText('.side-search','检索任务'); settled()")
    verify("$('.side-results').innerText.includes('5000') && $$('.search-scroll .th-row').length < 30")
    run("key('Enter',{isComposing:true}); key('ArrowDown'); settled()")
    verify("!!$('.home') && document.activeElement.closest('[data-index]')?.dataset.index==='0'")
    run("key('End'); settled()")
    wait("document.activeElement.closest('[data-index]')?.dataset.index==='4999'", "jump to final search result")
    verify("inside('[data-index=\"4999\"] .th-row','.search-scroll')")
    run("key('Escape'); settled()")
    verify("document.activeElement === $('.side-search')")
    run("$('.search-scroll').scrollTop=2500*$('[data-index]').offsetHeight; settled()")
    wait("!!$('[data-index=\"2500\"]')", "virtual list tracks a pointer scroll")
    run("enterText('.side-search','project-19 CLAUDE Preview-4999'); settled()")
    verify("$$('.search-scroll .th-row').length===1 && $('.search-scroll .th-sub').innerText.includes('project-19')")
    run("enterText('.side-search','not-a-match'); settled()")
    verify("!!$('.side-empty') && !$('.search-scroll .th-row')")
    run("key('Escape'); key('k',{ctrlKey:true,isComposing:true}); settled()")
    verify("!$('.palette') && !!$('.proj')")
    run("key('k',{ctrlKey:true}); settled()")
    verify("document.activeElement === $('.palette input')")
    run("enterText('.palette input','检索任务'); settled()")
    run("key('PageDown'); settled()")
    verify("$$('.palette [role=option]').length===30 && $('.palette input').getAttribute('aria-activedescendant')==='command-8'")
    run("key('Tab'); key('Enter',{isComposing:true}); settled()")
    verify("document.activeElement === $('.palette input')")
    run("key('Escape'); settled()")
    verify("document.activeElement === $('.side-search')")
    print("Virtual search, 5,000-item range, IME and keyboard focus passed", flush=True)

    verify("$$('.proj')[0].querySelectorAll('.th-row').length===5 && $('.th-more').innerText==='更早的 245 个'")
    run("$('.proj .th-more').click(); settled()")
    verify("$('.proj').querySelectorAll('.th-row').length===25 && $('.th-more').innerText==='更早的 225 个'")
    run("$('[data-group=quiet] .fold-head button').click(); settled()")
    verify("$$('[data-group=quiet] .work-row').length===20")
    verify("$('[data-group=quiet] .work-row').dataset.work==='codex:id0'")
    run("$('[data-group=quiet] [aria-label=末页]').click(); settled()")
    verify("$$('[data-group=quiet] .work-row').at(-1).dataset.work==='claude:id4999'")
    capture('history')
    print('Full history, project expansion and task pagination passed', flush=True)

    run("$('.proj .th-row').click()")
    wait("!!$('[data-msg-idx=\"2999\"]') && !!$('.branch')", "end of long transcript")
    verify("$$('.tl-item').length<70 && $$('.tl-tick').length===40")
    run("window.openChat=$('.timeline'); $('.team-btn').click(); settled()")
    verify("!!$('.dlg textarea') && $('.timeline')===openChat")
    run("key('Escape'); settled()")
    run("$('.new-btn').click(); settled()")
    verify("$('.dlg .quick-dispatch').getAttribute('aria-label')==='新建对话' && $('.timeline')===openChat")
    run("enterText('.dlg textarea','只检查这个项目'); settled()")
    run("const ai=$('.dlg [aria-label=\"AI 工具\"]'); ai.value='codex'; ai.dispatchEvent(new Event('change',{bubbles:true})); settled()")
    run("$('.dlg .dispatch-options .primary').click(); settled()")
    wait("mock.chat?.tool==='codex' && mock.chat.text==='只检查这个项目' && !!mock.chat.id", "a conversation with one AI")
    wait("!$('.dlg') && !!$('.proj .th-row')", 'dialog closed after starting')
    run("$('.proj .th-row').click(); settled()")
    wait("!!$('[data-msg-idx=\"2999\"]')", 'return to original transcript')
    run("key('f',{ctrlKey:true}); settled()")
    verify("document.activeElement === $('.find-bar input')")
    run("enterText('.find-bar input','#1500#')")
    wait("inside('.is-search-hit','.timeline')", "visible search hit in the middle")
    verify("$('.is-search-hit').dataset.msgIdx==='1500' && $$('.tl-item').length<70")
    capture("middle")
    run("enterText('.find-bar input','#0#')")
    wait("inside('.is-search-hit','.timeline') && $('.is-search-hit').dataset.msgIdx==='0'", "first search hit")
    run("key('Escape'); settled()")
    verify("!$('.find-bar') && !!$('.jump-bottom-pill')")
    run("$('.head-actions [title^=切换活动]').click(); settled()")
    verify("!$('.tool-card')")
    run("key('f',{ctrlKey:true}); settled()")
    run("enterText('.find-bar input','输出 #1501#')")
    wait("inside('.is-search-hit','.timeline')", "search across hidden tools")
    verify("$('.is-search-hit .tool-card-out:not(.is-command)')?.innerText==='输出 #1501#'")
    verify("!$('.jump-bottom-pill')?.innerText.includes('新消息')")
    run("key('Escape'); settled()")
    verify("!$('.tool-card') && inside('[data-msg-idx=\"1000\"]','.timeline')")
    run("$('.jump-bottom-pill').click()")
    wait("!!$('.timeline') && $('.timeline').scrollHeight-$('.timeline').scrollTop-$('.timeline').clientHeight < 2", "jump to bottom")
    run("$('.outline-wrap > button').click(); settled()")
    verify("$$('.outline-item').length===12")
    run("$('.outline-pop [aria-label=末页]').click(); settled()")
    verify("$$('.outline-idx').at(-1).innerText==='1000'")
    run("$('.outline-item').click(); settled()")
    verify("!$('.outline-pop') && document.activeElement === $('.outline-wrap > button')")
    print("3,000-message timeline, filtered search, minimap and outline passed", flush=True)

    run("""const selection = getSelection();
    const selected = $('[data-msg-idx="1992"] .msg-bubble');
    selection.selectAllChildren(selected); window.selectedText = selection.toString(); settled()""")
    verify("!!selectedText && !!$('.tl-minimap.is-passthrough')")
    run("$('.timeline').scrollTop=0; settled()")
    wait("!!$('[data-msg-idx=\"0\"]')", "scroll to top with selection")
    retained = run("[getSelection().toString() === selectedText, $$('.tl-item').length]")
    assert retained[0] and retained[1] < 70, retained
    run("getSelection().removeAllRanges(); settled()")
    verify("!$('[data-msg-idx=\"1992\"]')")
    print("Selection retained without rendering intervening messages", flush=True)

    browser.ask("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    for width in (1024, 720, 430, 390, 320):
        resize(width, 740)
        verify("$('.thread').getClientRects().length>0 && $('.timeline').clientHeight>220")
        verify("$$('.head-actions button').filter(b=>b.offsetWidth).every(b=>b.getBoundingClientRect().right<=innerWidth+1)")
        capture(f"thread-{width}")
        if width <= 430:
            verify("$('.tools-toggle').getAttribute('aria-expanded')==='false' && !$('.head-actions').offsetHeight && $('.thread-head').offsetHeight<=60")
            tap(".tools-toggle")
            verify("$('.head-actions').offsetHeight && $('.tools-toggle').getAttribute('aria-expanded')==='true'")
            verify("$$('.head-actions button').filter(b=>b.offsetWidth).every(b=>b.getBoundingClientRect().right<=innerWidth+1)")
        run("$('.head-actions [aria-label=变更与文件]').focus(); document.activeElement.click(); settled()")
        verify("$('.as-drawer')?.contains(document.activeElement)")
        run("key('f',{ctrlKey:true}); key('k',{ctrlKey:true}); settled()")
        verify("!$('.find-bar') && !$('.palette')")
        if width == 390:
            capture("files")
        run("key('Escape'); settled()")
        verify("!$('.as-drawer') && document.activeElement === $('.head-actions [aria-label=变更与文件]')")
        if 320 < width <= 430:
            tap(".tools-toggle")
    verify("$('.head-meta > button').offsetWidth>=56 && $('.thread-head').offsetHeight<=134")
    run("RemoteCliPaint('night'); settled()")
    verify("getComputedStyle($('.nav-item'),'::before').backgroundImage==='none'")
    verify("document.documentElement.dataset.theme==='dark' && !$('.tl-minimap').offsetHeight")
    tap(".branch .chip")
    wait("!!$('.branch-pop .pop-item')", "branch selector on touch")
    verify("$('.branch-pop').getBoundingClientRect().right<=innerWidth && $('.branch-pop .on').title.length>100")
    capture("branch-night")
    tap(".outline-wrap > button")
    verify("!$('.branch-pop') && inside('.outline-pop','.thread')")
    tap(".outline-pop [aria-label=末页]")
    verify("$$('.outline-idx').at(-1).innerText==='1000'")
    capture("outline-night")
    tap(".outline-item")
    verify("!$('.outline-pop')")
    resize(390, 400)
    verify("$('.thread').getClientRects().length>0")
    capture("short-night")
    run("RemoteCliPaint('paper'); settled()")
    resize(320, 740)
    tap(".back-to-list")
    capture("list-320")
    verify("$('.side-scroll').scrollWidth <= $('.side-scroll').clientWidth && $('.side-nav').scrollWidth <= innerWidth")
    resize(390, 400)
    verify("$('.side-scroll').clientHeight >= 90")
    resize(320, 740)
    run("$('.side-nav button').click(); settled()")
    verify("$('main.home h1')?.innerText.trim()==='任务' && $('main.home h1').getClientRects().length>0")
    capture("home-320")
    verify("$('.state-strip').scrollWidth <= $('.state-strip').clientWidth")
    verify("!errors.length")
    print("Compact desktop, 720, 430, 390, 320 px, modal shortcuts, dark theme and touch navigation passed")
    run("""mock.features.push('teams','teams-roster','teams-autonomy','teams-panel','teams-answer','robots','robots-v2');
    mock.teams = [
      {id:'old',goal:'已完成的任务',mode:'lead',state:'done',dir:'project-0'},
      {id:'busy',goal:'正在完成的任务',mode:'lead',state:'running',dir:'project-1'},
      {id:'question',goal:'审查变更',mode:'lead',state:'running',dir:'project-1',waiting_question:{
       task_id:'t1',ask_id:'ask2',title:'选择方案',tool:'codex',question:'采用哪种方式？',choices:['第一种','第二种']}}
    ];
    mock.robots = [false,true].map(on=>({id:on?'active':'inactive',name:on?'自动巡检':'停用巡检',dir:'project-1',
      text:'检查站点状态',on,kind:'every',minutes:60,tool:'claude',crew:[],state:'idle',next:Date.now()+3600000,
      last:on?{state:'failed',note:'连接失败',ended:Date.now()}:null}));
    RemoteAiConsoleRefresh()""")
    wait("$('.nav-badge')?.textContent==='1' && $('.state-strip [data-status=paused] b').innerText==='1'", 'only questions in badge')
    run("key('k',{ctrlKey:true}); settled()")
    run("enterText('.palette input','发起 Agent'); settled()")
    run("key('Enter'); settled()")
    wait("!!$('.quick-dispatch')",'command palette')
    verify("$$('.dispatch-template').map(b=>b.textContent).join(',')==='全局跟进,多线开发,文档审查,好价巡检'")
    run("key('Escape'); settled()")
    for skin in ('paper','night','pixel'):
        run(f"RemoteCliPaint('{skin}'); settled()")
        for width in (1360,390):
            resize(width, 844)
            verify("$$('.home,.home-inner,.work-row').every(el=>el.scrollWidth<=el.clientWidth)")
            capture(f'tasks-{skin}-{width}')
            tap('.team-btn' if width==1360 else '.compact-actions .btn')
            verify("$('.dlg').ariaLabel==='Agent' && document.activeElement===$('.dlg textarea')")
            verify("$('.dlg .primary').textContent==='开始' && $$('.dlg .btn.primary').length===1")
            verify("$$('.dlg,.dlg-body,.dlg .quick-dispatch,.dlg .dispatch-options').every(el=>el.scrollWidth<=el.clientWidth)")
            capture(f'dispatch-{skin}-{width}')
            run("key('Escape'); settled()")
            verify("!$('.dlg') && !!$('.home')")
    resize(1360,900)
    run("$$('[data-group=waiting] .work-actions button')[1].click(); settled()")
    verify("mock.actions[0].action==='team_answer' && mock.actions[0].answer==='2' && mock.actions[0].ask_id==='ask2' && mock.actions[0].task==='t1'")
    run("$('[data-group=failed] .work-open').click(); settled()")
    run("$('[data-group=failed] .work-actions button').click(); settled()")
    wait("mock.actions[1]?.action==='robot_run' && mock.actions[1].robot==='active'", "retry")
    run("mock.teams[2]={...mock.teams[2],state:'paused',waiting_question:null}; RemoteAiConsoleRefresh()")
    wait("!!$('[data-group=paused] [data-work^=team]')", 'paused team')
    run("$('[data-group=paused] [data-work^=team] .row-more').click(); settled()")
    run("$$('.ctx-label').find(b=>b.textContent==='继续').click(); settled()")
    verify("mock.actions[2].action==='team_resume' && mock.actions[2].team==='question'")
    run("mock.teams.pop(); RemoteAiConsoleRefresh()")
    wait("!$('.nav-badge')", 'running and failed are never counted as waiting')
    run("$('.team-btn').click(); settled()")
    run("$('.dispatch-more').click(); settled()")
    for width in (1360, 390):
        resize(width, 844)
        verify("!$('.team-mode-bar') && $('.team-advanced').ariaExpanded==='false' && $('.new-page [aria-label=自治档位] .on').innerText==='全托管'")
        verify("$('.new-page').scrollWidth<=$('.new-page').clientWidth && $('.new-inner').scrollWidth<=$('.new-inner').clientWidth")
        capture(f'new-team-{width}')
        run("$('.team-advanced').click(); settled()")
        verify("$$('.team-mode-bar button').map(b=>b.textContent.trim()).join(',')==='分工,写审,会审,比稿'")
        verify("$('.new-page').scrollWidth<=$('.new-page').clientWidth && !!$('.team-rules input')")
        capture(f'advanced-{width}')
        run("$('.crew-options input').click(); settled()")
        verify("!!$('.crew-options .chip')")
        run("$('.crew-options input').click(); $$('.team-mode-bar button')[2].click(); settled()")
        verify("$$('.team-plan .team-row .seg button').length===5 && $('.team-plan').innerText.includes('只读审查')")
        run("$('.team-mode-bar button').click(); settled()")
        run("$('.team-advanced').click(); settled()")
    run("mock.features=mock.features.filter(f=>f!=='teams-roster'); RemoteAiConsoleRefresh()")
    wait("!!$('.team-mode-bar') && !!$('.crew-options .chip') && !$('.team-advanced')", "legacy fixed members")
    run("mock.features.push('teams-roster'); RemoteAiConsoleRefresh()")
    wait("!$('.team-mode-bar') && !!$('.team-advanced')", "roster restored")
    print('One-based answer with ask_id, retry, resume, automatic roster, advanced modes and legacy host passed', flush=True)
    resize(1360, 900)
    run("enterText('.new-box textarea','未提交的草稿'); settled()")
    browser.ask("Input.dispatchKeyEvent", type="rawKeyDown", key="N", code="KeyN", modifiers=10, windowsVirtualKeyCode=78)
    browser.ask("Input.dispatchKeyEvent", type="keyUp", key="N", code="KeyN", windowsVirtualKeyCode=78)
    run("settled()")
    verify("document.activeElement===$('.dlg textarea')")
    run("pickProject('.dlg','project-1')")
    run("choose('.dlg [aria-label=执行方式]', 'codex'); enterText('.dlg textarea','并行检查变更'); mock.failStart=true; settled()")
    run("key('Enter',{ctrlKey:true})")
    wait("!!$('.dlg [role=alert]') && mock.starts.length===1", "uncertain submission")
    run("key('Escape'); settled()")
    run("$('.team-btn').click(); settled()")
    verify("$('.dlg textarea').value==='并行检查变更' && $('.new-box textarea').value==='未提交的草稿'")
    check_missing_project('.dlg', '并行检查变更', "projectShown('.dlg')==='project-1（不可用）'")
    capture('dispatch-project-missing')
    run("delete mock.projects; RemoteAiConsoleRefresh()")
    wait("!$('.dlg .primary').disabled && projectShown('.dlg')==='project-1'", "original dialog project restored")
    run("mock.failStart=false; key('Enter',{ctrlKey:true})")
    wait("!$('.dlg') && !!$('.team-detail') && mock.starts.length===2", "successful retry")
    verify("mock.starts[0].id===mock.starts[1].id && !!mock.starts[0].id && mock.starts[1].auto_roster && mock.starts[1].tools.join(',')==='codex'")
    verify("mock.starts[0].dir==='project-1' && mock.starts[1].dir==='project-1'")
    print('Ctrl+Shift+N, Ctrl+Enter, draft retention, selected leader and same-ID retry passed', flush=True)

    wait("$('.team-detail h1')?.textContent==='并行检查变更'", "open the created team")
    resize(390, 844)
    tap('.compact-actions .btn')
    run("$$('.dlg .dispatch-template').at(-1).click(); settled()")
    verify("$('.dlg [aria-label=执行时间]').value==='later' && $('.dlg textarea').value.includes('巡检')")
    verify("!!$('.auto-form') && $('.quick-dispatch .primary').textContent==='保存'")
    capture('schedule-390')
    verify("$$('.dlg,.dlg-body,.auto-form').every(el=>el.scrollWidth<=el.clientWidth)")
    tap('.quick-dispatch .primary')
    wait("!$('.dlg') && !$('.nav-badge') && mock.sets.length===1",'scheduled without extra badge')
    verify("!!$('.team-detail') && !errors.length")
    print('Opened the created team, scheduled template, 390 px scheduling and live badge outside Home passed', flush=True)
    resize(1360, 900)
    run("$('.team-btn').click(); settled()")
    run("$('.dispatch-more').click(); settled()")
    verify("$('.new-box textarea').value==='未提交的草稿' && !$('.team-mode-bar')")
    run("$('.new-foot .primary').click(); settled()")
    wait("$('.team-detail h1')?.textContent==='未提交的草稿'", "minimal team form starts collaboration")
    verify("mock.starts[2].mode==='lead' && mock.starts[2].autonomy==='auto' && mock.starts[2].auto_roster && mock.starts[2].roster.length===1 && !errors.length")
    print('Single AI keeps the current conversation, manual members, panel rounds and minimal team start passed', flush=True)

    # Fail at the network boundary so the same draft can be retried after a workspace refresh.
    revision = run("mock.revision")
    run("mock.failStart=true; mock.projects=['project-1','project-0']; RemoteAiConsoleRefresh()")
    wait(f"mock.revision>{revision}", "updated workspace order")
    run("$('.team-btn').click(); settled()")
    wait("projectShown('.quick-dispatch')==='project-1'", "implicit project selected")
    run("enterText('.quick-dispatch textarea','检查原项目'); settled()")
    run("key('Enter',{ctrlKey:true}); settled()")
    wait("mock.starts.length===4 && !!$('.quick-dispatch [role=alert]')", "inline dispatch failed")
    check_missing_project('.quick-dispatch', '检查原项目', "projectShown('.quick-dispatch')==='project-1（不可用）'")
    run("pickProject('.quick-dispatch','project-0')")
    verify("!$('.quick-dispatch [role=alert]') && !$('.quick-dispatch .primary').disabled")
    run("$('.quick-dispatch .primary').click(); settled()")
    wait("mock.starts.length===5 && !!$('.quick-dispatch [role=alert]')", "manual project switch")
    verify("mock.starts[3].dir==='project-1' && mock.starts[4].dir==='project-0' && mock.starts[3].id!==mock.starts[4].id")
    print('Missing projects block click and Ctrl+Enter in the dialog and full form. Restore keeps ID, explicit project change creates a new ID.', flush=True)

    run("delete mock.projects; RemoteAiConsoleRefresh()")
    run("$('.quick-dispatch .project-trigger').click(); settled()")
    wait("$$('.quick-dispatch .project-option:enabled').length===20", "all projects restored")
    run("key('Escape'); settled()")
    verify("!$('.project-menu') && document.activeElement===$('.quick-dispatch .project-trigger')")
    run("$('.dispatch-more').click(); settled()")
    run("$('.new-field .cselect-trigger').click(); settled()")
    run("$('.cselect-item[data-value=project-1]').click(); $('.team-advanced').click(); settled()")
    run("$$('.team-mode-bar button')[3].click(); enterText('.new-box textarea','保留比稿隔离'); settled()")
    run("$('.team-advanced').click(); settled()")
    verify("!$('.team-mode-bar') && $('.team-advanced').textContent.includes('已选：并行比稿 · 2 个 AI') && $('.team-reset').textContent==='恢复自动分工'")
    for width in (1360, 390):
        resize(width, 844)
        verify("$$('.new-page,.new-inner,.team-advanced-row').every(el=>el.scrollWidth<=el.clientWidth)")
        capture(f'compare-collapsed-{width}')
    run("$('.new-foot .primary').click(); settled()")
    wait("mock.starts.length===6 && !!$('.new-box [role=alert]')", "compare request")
    verify("mock.starts[5].mode==='compare' && mock.starts[5].dir==='project-1' && mock.starts[5].tools.length===2 && !('auto_roster' in mock.starts[5])")
    check_missing_project('.new-box', '保留比稿隔离', "$('.new-field .cselect-val').textContent==='project-1（不可用）'")
    capture('new-project-missing-390')
    run("delete mock.projects; RemoteAiConsoleRefresh()")
    wait("!$('.new-foot .primary').disabled && $('.new-field .cselect-val').textContent==='project-1'", "original new team project restored")
    run("$('.team-advanced').click(); settled()")
    verify("$('.team-mode-bar .on').textContent==='比稿'")
    run("$('.new-box textarea').focus(); key('Enter',{ctrlKey:true}); settled()")
    wait("mock.starts.length===7 && !!$('.new-box [role=alert]')", "compare retry")
    verify("!!mock.starts[5].id && JSON.stringify(mock.starts[5])===JSON.stringify(mock.starts[6])")
    print('Collapsed compare submitted two AIs, missing project blocked both paths, restored retry kept identical payload and ID.', flush=True)

    check_missing_project('.new-box', '保留比稿隔离', "$('.new-field .cselect-val').textContent==='project-1（不可用）'")
    run("$('.new-field .cselect-trigger').click(); settled()")
    run("$('.cselect-item[data-value=project-0]').click(); settled()")
    verify("!$('.new-box [role=alert]') && !$('.new-foot .primary').disabled")
    run("$('.new-foot .primary').click(); settled()")
    verify("mock.starts.length===8 && mock.starts[7].mode==='compare' && mock.starts[7].dir==='project-0' && mock.starts[7].id!==mock.starts[6].id")
    run("$$('.team-mode-bar button')[1].click(); settled()")
    run("$('.team-advanced').click(); settled()")
    verify("$('.team-advanced').innerText.includes('写审') && $('.team-advanced').innerText.includes('3 轮')")
    run("$('.new-foot .primary').click(); settled()")
    verify("mock.starts.at(-1).mode==='review' && mock.starts.at(-1).rounds===3 && mock.starts.at(-1).tools.join(',')==='claude,codex'")
    run("$('.team-advanced').click(); settled()")
    run("$$('.team-mode-bar button')[2].click(); settled()")
    run("$$('.team-row .seg button')[3].click(); $('.team-advanced').click(); settled()")
    verify("$('.team-advanced').innerText.includes('会审') && $('.team-advanced').innerText.includes('5 轮')")
    run("$('.new-foot .primary').click(); settled()")
    verify("mock.starts.at(-1).mode==='panel' && mock.starts.at(-1).rounds===5")
    run("$('.team-advanced').click(); settled()")
    run("$('.team-mode-bar button').click(); settled()")
    run("$$('.team-row .chips .chip')[1].click(); $('.crew-options input').click(); enterText('.team-rules input','附测试结果'); settled()")
    run("$('.team-advanced').click(); settled()")
    verify("$('.team-advanced').innerText.includes('手动分工') && $('.team-advanced').innerText.includes('已设分工偏好')")
    run("$('.new-foot .primary').click(); settled()")
    verify("mock.starts.at(-1).mode==='lead' && mock.starts.at(-1).auto_roster===false && mock.starts.at(-1).tools.join(',')==='codex,claude' && mock.starts.at(-1).rules==='附测试结果'")
    run("$('.team-reset').click(); settled()")
    verify("!$('.team-reset,.team-mode-bar') && $('.new-box textarea').value==='保留比稿隔离' && $('.new-field .cselect-val').textContent==='project-0'")
    run("$('.new-foot .primary').click(); settled()")
    verify("mock.starts.at(-1).auto_roster===true && mock.starts.at(-1).tools.join(',')==='claude' && !mock.starts.at(-1).rules && !errors.length")
    several_projects()
    automatic_projects()
    print('Advanced plans, retry IDs, multi-project and automatic selection passed', flush=True)

def phone_automatic(browser, origin, verify, capture, closed):
    """The phone asks for no project either where the computer can find it."""
    run, wait = browser.value, browser.until
    pause = lambda: run("new Promise(r=>setTimeout(()=>r(true),350))")
    shown = "$('#new-project').innerText.replace('▾','').trim()"
    for skin in ("night", "paper"):
        browser.open(f"{origin}/?tab=together&skin={skin}&auto", "!!window.RemoteTeams && !!$('#new-dispatch')", "phone page, automatic projects",
                     width=390, height=844, deviceScaleFactor=2, mobile=True)
        run("""mock.features.push('teams','teams-v2','teams-roster','teams-autonomy','robots','robots-v2','teams-multi-dir','teams-auto-dir','claude-team','codex-team');
            mock.projects=['C:/Work/探针','Remote AI','论文','网站']; mock.fails=false; RemoteCliPage.refresh()""")
        wait(f"{shown}==='自动选项目'", "nothing to choose at first")
        for words, label in (("修好 remote ai 的登录", "自动 · Remote AI"), ("探针和网站都更新", "自动 · 2 个项目"), ("写一个新的小工具", "自动选项目")):
            run(f"enterText('#new-goal','{words}')")
            verify(f"{shown}==='{label}'")
        run("$('#new-project').click()")
        wait("$('#projects-auto')?.ariaChecked==='true' && $$('dialog.rs[open] [role=checkbox]').length===4", "automatic stands first")
        verify("$('.projects-head small').textContent==='可单选或多选（最多 8 个）' && !!($('#projects-auto').compareDocumentPosition($('.projects-head')) & 4)")
        pause()
        capture(f"phone-auto-{skin}-390")
        run("$$('dialog.rs[open] [role=checkbox]')[1].click()")
        verify("$('#projects-auto').ariaChecked==='false' && $('.projects-head [role=status]').textContent==='已选 1 个'")
        run("$('dialog.rs[open] #projects-auto').click()")
        wait(closed + f" && {shown}==='自动选项目'", "back to automatic at one press")
    # a lost reply keeps the ID, another choice of projects does not
    run("mock.failStart=true")
    for count in (1, 2):
        run("$('#new-dispatch').requestSubmit()")
        wait(f"mock.starts.length==={count} && !$('#new-send').disabled", "failed")
    verify("mock.starts.every(s=>s.auto_dir===true && !('dir' in s) && !('dirs' in s)) && mock.starts[0].id===mock.starts[1].id")
    run("$('#new-project').click()")
    wait("!!$('dialog.rs[open] #projects-done')", "the projects")
    run("$$('dialog.rs[open] [role=checkbox]')[2].click(); $('dialog.rs[open] #projects-done').click()")
    wait(closed + f" && {shown}==='论文'", "one chosen")
    run("$('#new-dispatch').requestSubmit()")
    wait("mock.starts.length===3 && !$('#new-send').disabled", "failed again")
    verify("mock.starts[2].dir==='论文' && !('auto_dir' in mock.starts[2]) && mock.starts[2].id!==mock.starts[0].id")
    run("$('#new-project').click()")
    wait("!!$('dialog.rs[open] #projects-auto')", "the projects")
    run("$('dialog.rs[open] #projects-auto').click()")
    wait(closed, "automatic")
    run("mock.failStart=false; $('#new-dispatch').requestSubmit()")
    wait("mock.starts.length===4 && RemoteCliPage.tab==='tasks' && !!$('#active-list [data-team]')?.offsetHeight", "its row under 任务")
    run("$('#active-list [data-team] .row-main').click()")
    wait("$('dialog.rs[open]')?.innerText.includes('自动选项目')", "its detail")
    pause()
    run("history.back()")
    wait(closed, "closed")
    pause()
    capture("phone-auto-task-390")
    run("Object.assign(mock.teams[0],{dir:'论文',dirs:['论文','网站']}); RemoteCliPage.refresh()")
    wait("$('#active-list [data-team] .row-sub')?.textContent.includes('论文')", "the project it found")
    run("RemoteCliPage.go('together')")

    # the whole form: automatic for a leader, one project for the others
    run("enterText('#new-goal','更新网站首页'); $('#new-more').click()")
    wait("$('dialog.rs[open] #team-projects')?.innerText.includes('自动 · 网站')", "the form")
    run("enterText('#team-goal','更新网站和论文')")
    verify("$('dialog.rs[open] #team-projects').innerText.includes('自动 · 2 个项目')")
    pause()
    capture("phone-auto-form-390")
    mode = lambda name: run(f"$$('dialog.rs[open] .rs-seg button').find(b=>b.textContent==={name!r}).click()")
    names = run("$$('dialog.rs[open] .rs-section:first-child .rs-seg button').map(b=>b.textContent)")
    lead = run("$('dialog.rs[open] .rs-section:first-child .rs-seg [aria-pressed=true]').textContent")
    for name in names:
        if name == lead:
            continue
        mode(name)
        wait("!$('dialog.rs[open] #team-projects') && !!$('dialog.rs[open] [aria-label=项目] .rs-chip')", name + " needs a project")
        run("$('dialog.rs[open] #team-start').click()")
        wait("$('dialog.rs[open]').innerText.includes('请选择项目')", "asked for")
    mode(lead)
    wait("$('dialog.rs[open] #team-projects')?.innerText.includes('自动 · 2 个项目')", "the leader finds them")
    run("$('dialog.rs[open] #team-start').click()")
    wait("mock.starts.length===5", "begun")
    verify("mock.starts[4].auto_dir===true && mock.starts[4].mode==='lead' && !('dir' in mock.starts[4]) && !('dirs' in mock.starts[4])")
    run("history.back()")
    wait(closed, "closed")

    # standing work
    run("mock.sets=[]; RemoteCliPage.go('together'); enterText('#new-goal','每天检查论文'); $('#new-when').value='later'; $('#new-when').dispatchEvent(new Event('change')); $('#new-more').click()")
    wait("$('dialog.rs[open] #robot-dir')?.innerText.includes('自动 · 论文') && $('.robot-whole').textContent.includes('在 自动匹配的项目 里做')", "a robot")
    run("enterText('#robot-text','每天检查')")
    verify("$('dialog.rs[open] #robot-dir').innerText.includes('自动选项目')")
    pause()
    capture("phone-auto-robot-390")
    run("$('dialog.rs[open] #robot-save').click()")
    wait("mock.sets.length===1 && RemoteRobots.robots?.length===1", "saved")
    verify("mock.sets[0].auto_dir===true && !('dir' in mock.sets[0]) && !('dirs' in mock.sets[0])")
    wait(closed, "closed")
    run("RemoteCliPage.go('tasks')")
    wait("!!$('#scheduled-toggle').offsetHeight", "scheduled work")
    run("$('#scheduled-toggle').click()")
    wait("$('#scheduled-list [data-robot] .row-sub')?.innerText.includes('项目待定')", "automatic project pending")
    # The task row has no on/off switch. Refresh after the computer disables the robot,
    # then edit it through the phone and check that both settings survive the save.
    run("mock.robots[0].on=false; RemoteRobots.load().then(()=>RemoteCliPage.refresh()).then(()=>true)")
    wait("!!$('#paused-list [data-robot]')?.offsetHeight", 'paused robot')
    run("$('#paused-list [data-robot] .row-main').click()")
    wait("!!$('dialog.rs[open] #robot-edit')", "the robot")
    pause()
    capture("phone-paused-robot-390")
    run("$('#robot-edit').click()")
    wait("$('#robot-dir')?.innerText.includes('自动选项目')", "editing keeps automatic selection")
    run("enterText('#robot-text','每天检查进度'); $('#robot-save').click()")
    wait("mock.sets.length===2 && !!$('#robot-edit')", "updated the disabled robot")
    verify("mock.sets[1].on===false && mock.sets[1].auto_dir===true && !('dir' in mock.sets[1]) && mock.sets[1].text==='每天检查进度'")
    run("$('dialog.rs[open] #robot-edit').click()")
    wait("!!$('dialog.rs[open] #robot-dir')", "its form")
    run("$('dialog.rs[open] #robot-dir').click()")
    wait("!!$('dialog.rs[open] #projects-auto')", "its projects")
    run("$$('dialog.rs[open] [role=checkbox]')[3].click(); $('dialog.rs[open] #projects-done').click()")
    wait("$('dialog.rs[open] #robot-dir')?.innerText.includes('网站')", "one project")
    run("$('dialog.rs[open] #robot-save').click()")
    wait("mock.sets.length===3", "saved again")
    verify("mock.sets[2].auto_dir===false && mock.sets[2].dir==='网站' && !errors.length")
    run("history.back()")
    wait(closed, "closed")

    # everything at work and everything that waits, each once
    run("""window.opened=[]; RemoteCliPage.open=(id,form)=>opened.push([id[0],form].join()); RemoteCliPage.openSession=s=>opened.push(s.id);
        quietComputer(); mock.teams=[{id:'team',goal:'改版官网',mode:'lead',state:'running',dir:'网站'}];
        mock.robots=[{...mock.robots[0],on:true,state:'running',next:0,last:{state:'running',note:'',at:Date.now(),session:'talk-robot',terminal:''}}]; RemoteCliPage.refresh(); 0""")
    run("RemoteTeams.load().then(()=>RemoteRobots.load()).then(()=>RemoteCliPage.refresh()).then(()=>true)")
    run("RemoteCliPage.go('tasks')")
    section = lambda name: f"$('#{name}').hidden ? [] : $$('#{name} .work-row .row-title').map(e=>e.textContent).sort()"
    wait("$$('#active .work-row').length===2 && $('#needs').hidden", "the task and the robot at work, nothing else")
    for skin in ("paper", "night"):
        run(f"RemoteCliPaint?.('{skin}'); busyComputer('网站','team'); RemoteCliPage.refresh(); 0")
        wait("$$('#active .work-row').length===4 && $$('#needs .work-row').length===2", "conversations beside the tasks")
        verify(f"(names=>names.includes('改版官网') && names.includes('补文档') && names.includes('重构登录页'))({section('active')})")
        verify(f"({section('needs')}).join()==='升级依赖,整理发布流程' && $('#needs').innerText.includes('允许运行 npm test？') && $('#needs').innerText.includes('覆盖 CHANGELOG 吗？')")
        verify("$('#status-bar [data-status=running] .sf-n').textContent==='4' && $('#status-bar [data-status=waiting] .sf-n').textContent==='2'")
        verify("!$('#sections').innerText.includes('成员的对话') && !$('#sections').innerText.includes('巡检的对话')")
        run("scrollTo(0,0)")
        pause()
        capture(f"phone-global-{skin}-390")
    run("quietComputer(); RemoteCliPage.refresh(); 0")
    wait("$$('#active .work-row').length===2 && $('#needs').hidden", "both gone")
    verify("!errors.length")
    print('Phone: conversations at work and asking beside the tasks, each once, counted as listed, gone when none', flush=True)
    print('Phone: automatic projects by default, hints, one-press return, retry ID, form, robots and explicit choice passed', flush=True)


def phone_follow_up(browser, origin, verify):
    run, wait = browser.value, browser.until
    browser.open(f"{origin}/?tab=together&skin=paper", "!!window.RemoteTeams && !!$('#new-dispatch')", "phone follow-up",
                 width=390, height=844, deviceScaleFactor=2, mobile=True)
    run("""mock.features.push('teams','teams-v2','claude-team','codex-team'); mock.projects=['网站']; mock.fails=false;
      mock.teams=[{id:'original',goal:'原有协作',mode:'lead',state:'running',dir:'网站',tools:['codex'],members:{},log:[],
        tasks:[{task_id:'original-task',title:'补回归',state:'completed',tool:'claude'}]}]; RemoteCliPage.refresh()""")
    wait("!!$('#new-goal')?.offsetHeight && RemoteCliPage.has('teams-v2')", "follow without roster support")

    def submit(draft, hint):
        run(f"$('#toast').hidden=true; enterText('#new-goal','{draft}'); $('#new-dispatch').requestSubmit()")
        wait(f"!$('#new-send').disabled && !$('#toast').hidden && $('#toast').textContent.includes('{hint}')", draft)
        expected = '' if hint == '已发送' else draft
        verify(f"$('#new-goal').value==='{expected}' && !mock.starts.length && !$('dialog.rs[open]')")

    for i, address in enumerate(('team_id=original', '继续协作「原有协作」', 'task_id=original-task', '修改子任务“补回归”')):
        submit(address + '，继续检查', '已发送')
        verify(f"mock.followUps.length==={i+1} && mock.followUps.at(-1).team==='original' && mock.followUps.at(-1).text==='继续检查'")
        verify("mock.followUps.at(-1).target==='original-task'" if i >= 2 else "!mock.followUps.at(-1).target")
    run("mock.features.push('teams-roster'); RemoteCliPage.refresh()")
    wait("RemoteCliPage.has('teams-roster')", "normal dispatch supported")
    run("mock.teams.push({...mock.teams[0],id:'duplicate'})")
    submit('继续协作「原有协作」 补测试', '多个同名')
    submit('task_id=original-task 补测试', '多个同名')
    run("mock.teams.pop()")
    submit('session=id1 补测试', '原对话')
    submit('session_id=id1 补测试', '格式')
    submit('team_id original 补测试', '格式')
    submit('team_id=original task_id=original-task 补测试', '格式')
    submit('team_id=unknown 补测试', '未找到')
    submit('team_id=original', '补充要求')
    submit('继续子任务「补回归 补测试', '格式')
    run("mock.teams[0].tasks[0].state='waiting'")
    submit('task_id=original-task 补测试', '问题')
    submit('team_id=original 补测试', '问题')
    run("mock.teams[0].tasks[0].state='completed'; mock.teams[0].phase='decision'")
    submit('team_id=original 同意', '确认')
    verify("mock.followUps.length===4")
    run("mock.teams[0].phase=''; mock.rejectFollow=true")
    submit('task_id=original-task 补测试', '不可用')
    run("mock.rejectFollow=false; mock.pauseFollow=true")
    submit('team_id=original 补测试', '未能恢复')
    run("mock.pauseFollow=false; mock.features=mock.features.filter(f=>f!=='teams-v2'); RemoteCliPage.refresh()")
    wait("!RemoteCliPage.has('teams-v2')", "old agent")
    submit('team_id=original 补测试', '不支持')
    run("enterText('#new-goal','另做原有协作的测试，记录 team_id=original'); $('#new-dispatch').requestSubmit()")
    wait("mock.starts.length===1", "independent request starts once")
    verify("mock.starts[0].goal.includes('另做') && mock.followUps.length===6 && !errors.length")
    print('Phone: explicit IDs and quoted titles use team_say, refused drafts retained, only independent work starts', flush=True)


def exercise_phone(browser, origin, output):
    """The phone's own page of the same work, on a computer that takes several projects and on one that does not."""
    run, wait = browser.value, browser.until

    def verify(condition):
        assert run(condition), (condition, run("[errors, document.body.innerText.slice(0,600)]"))

    def capture(name):
        verify("Math.max(document.body.scrollWidth, document.documentElement.scrollWidth) <= innerWidth")
        verify("$$('dialog.rs[open] .rs-body').every(e=>e.scrollWidth<=e.clientWidth)")
        if output:
            browser.picture(output / (name + ".png"))

    closed = "!$('dialog.rs[open]')"
    for skin in ("paper", "night"):
        browser.open(f"{origin}/?tab=together&skin={skin}", "!!window.RemoteTeams && !!$('#new-dispatch')", "phone page",
                     width=390, height=844, deviceScaleFactor=2, mobile=True)
        verify("$('#heading').textContent==='Agent' && $('#tabs [data-tab=together]').innerText.trim()==='Agent'")
        run("""mock.features.push('teams','teams-v2','teams-roster','teams-autonomy','teams-answer','robots','robots-v2','teams-multi-dir','claude-team','codex-team');
            mock.projects=['C:/Work/探针','Remote AI','论文','网站'];
            mock.teams=[{id:'a',goal:'夜间推进三个项目',mode:'lead',state:'running',dir:'C:/Work/探针',dirs:['C:/Work/探针','Remote AI','论文'],tools:['codex'],
                members:{},log:[],tasks:[{task_id:'t1',title:'补测试',tool:'claude',state:'running',dir:'Remote AI'},{task_id:'t2',title:'核对表格',tool:'codex',state:'waiting',dir:'论文',
                question:'表 2 用哪一版？',choices:['原稿','修订稿'],ask_id:'q1'}]}];
            mock.robots=[{id:'r',name:'每晚检查',tool:'claude',dir:'Remote AI',dirs:['Remote AI','网站'],text:'检查改动',on:true,kind:'daily',time:'02:00',
                state:'idle',next:Date.now()+3600000,crew:[],runs:0,last:null}]; mock.starts=[]; RemoteCliPage.refresh()""")
        wait("$$('#new-autonomy').some(e=>!e.hidden) && !$('#teams')", "work is listed under 任务 only")
        run("mock.fails=false; $('#together .notice button')?.click()")
        wait("$('#chains').hidden && $$('#schedules .card.rule').length===1", "rules of earlier versions only where there are some")
        capture(f"phone-dispatch-{skin}-390")
        run("$('#new-project').click()")
        wait("$$('dialog.rs[open] [role=checkbox]').length===4", "several projects to choose from")
        run("$$('dialog.rs[open] .projects-head button')[1].click()")
        for name in ("Remote AI", "网站"):
            run(f"$$('dialog.rs[open] [role=checkbox]').find(b=>b.innerText.includes('{name}')).click()")
        verify("$('.projects-head [role=status]').textContent==='已选 2 个'")
        browser.value("new Promise(r=>setTimeout(()=>r(true),350))")
        capture(f"phone-projects-{skin}-390")
        run("$('#projects-done').click()")
        wait(closed + " && $('#new-project').innerText.replace('▾','').trim()==='2 个项目'", "both projects on the card")
        run("enterText('#new-goal','今晚推进两个项目'); $('#new-dispatch').requestSubmit()")
        wait("mock.starts.length===1 && RemoteCliPage.tab==='tasks' && !$('#new-goal').value", "the work is given out and shown under 任务")
        verify("mock.starts[0].dir==='Remote AI' && mock.starts[0].dirs.join()==='Remote AI,网站' && mock.starts[0].mode==='lead'")
        wait("$('#needs-list [data-team=a] .row-ask')?.innerText.includes('表 2 用哪一版？')", "question on the pending task")
        wait("!!$('#scheduled-toggle').offsetHeight", "scheduled work")
        run("$('#scheduled-toggle').click()")
        wait("$('#scheduled-list [data-robot=r] .row-sub')?.innerText.includes('Remote AI')", "scheduled robot's project")
        capture(f"phone-tasks-{skin}-390")
    wait(closed, "no detail in the way")
    run("$('#needs-list [data-team=a] .row-main').click()")
    wait("$$('dialog.rs[open] .member-tags .proj-tag').map(e=>e.textContent).join()==='Remote AI,论文'", "each piece says its project")
    browser.value("new Promise(r=>setTimeout(()=>r(true),350))")
    capture("phone-task-night-390")
    run("history.back()")
    wait(closed, "closed")
    # a robot over two projects brought down to one must say so, or the computer keeps both
    run("$('#scheduled-list [data-robot=r] .row-main').click()")
    wait("!!$('#robot-edit')", "the robot")
    run("$('#robot-edit').click()")
    wait("$('#robot-dir')?.innerText.includes('2 个项目')", "its projects")
    run("$('#robot-dir').click()")
    wait("!!$('#projects-done')", "its projects to choose from")
    run("$$('dialog.rs[open] [role=checkbox]').find(b=>b.innerText.includes('网站')).click(); $('#projects-done').click()")
    wait("$('#robot-dir')?.innerText.includes('Remote AI')", "one is left")
    run("$('#robot-save').click()")
    wait("mock.sets?.length===1", "saved")
    verify("mock.sets[0].dir==='Remote AI' && mock.sets[0].dirs.join()==='Remote AI'")
    phone_automatic(browser, origin, verify, capture, closed)
    phone_follow_up(browser, origin, verify)
    # an earlier computer: one project, and `dirs` is never sent
    browser.open(f"{origin}/?tab=together&skin=paper&older", "!!window.RemoteTeams && !!$('#new-dispatch')", "phone page, older computer",
                 width=320, height=740, deviceScaleFactor=2, mobile=True)
    run("mock.features.push('teams','teams-v2','teams-roster','robots','robots-v2','claude-team','codex-team'); mock.projects=['Remote AI','网站']; RemoteCliPage.refresh()")
    wait("!!$('#new-project')?.offsetHeight", "one project at a time")
    run("$('#new-project').click()")
    wait("$$('dialog.rs[open] [role=radio]').length===2 && !$('.projects-head')", "single choice")
    run("$$('dialog.rs[open] [role=radio]')[1].click()")
    wait(closed + " && $('#new-project').innerText.replace('▾','').trim()==='网站'", "chosen")
    capture("phone-older-320")
    run("enterText('#new-goal','只做一个项目'); $('#new-dispatch').requestSubmit()")
    wait("mock.starts.length===1", "given out")
    verify("mock.starts[0].dir==='网站' && !('dirs' in mock.starts[0]) && !errors.length")
    print('Phone: several projects chosen in a sheet, tags on tasks and subtasks, robot down to one project, older computer single choice passed', flush=True)


def run_part(part, output):
    handler = functools.partial(Static, directory=str(ROOT / "web"))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, \
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = Browser(sys.argv[1], folder)
        try:
            browser.ask("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
            origin = f"http://127.0.0.1:{server.server_port}"
            if part == "phone":
                exercise_phone(browser, origin, output)
            else:
                for query, skin in (("", "paper"), ("?upgrade", "night")):
                    browser.open(origin + "/console/" + query, f"location.search==='{query}' && !!$('.login input') && document.documentElement.dataset.skin==='{skin}'",
                                 f"expected {skin} on startup", width=1440, height=900, deviceScaleFactor=1, mobile=False)
                    assert browser.value("localStorage.getItem('rcli-skin')") == skin
                browser.value("localStorage.removeItem('rcli-skin')")
                browser.open(origin + '/console/', "!!$('.login input') && document.documentElement.dataset.skin==='paper'", 'the console', width=1440, height=900, deviceScaleFactor=1, mobile=False)
                exercise(browser, output)
        except Exception:
            if output:
                browser.picture(output / f"failure-{part}.png")
            raise
        finally:
            browser.close()
            server.shutdown()


def main():
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    part = sys.argv[3] if len(sys.argv) > 3 else ""
    assert part in ("", "phone", "console"), part
    if output:
        output.mkdir(parents=True, exist_ok=True)
    if part:
        run_part(part, output)
    else:
        with ThreadPoolExecutor(2) as pool:
            checks = [pool.submit(run_part, name, output) for name in ("phone", "console")]
            for check in checks:
                check.result()
        print('console_scale_check: phone, desktop, narrow layouts, 5,000 conversations and 3,000 messages passed')


if __name__ == "__main__":
    main()
