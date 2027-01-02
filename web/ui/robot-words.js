// Shared by the phone's page (robots.js) and the console: how a run of a robot is told, and the examples a new one
// may begin from. An example: its name, what it is good for in a few words, what is to be done, and what it chooses (`crew`: may give work to the others).
globalThis.RemoteRobotWords = {
  states: { running: '执行中', done: '已完成', quiet: '没有新情况', failed: '失败', stopped: '已停止', skipped: '未执行' },
  // What work is often given out as, for the page that gives it out (phone and console). `later`: done at a time.
  briefs: [
    { name: '全局跟进', autonomy: 'auto', text: '查看本机所有正在进行的对话和任务进展，汇总卡点并帮我接着推进。重点：' },
    { name: '多项目并行', autonomy: 'auto', text: '同时跟进多个项目，按项目拆分推进并分别汇总结果：\n' },
    { name: '多线开发', autonomy: 'auto', text: '请并行开发以下功能，补齐测试并汇总改动、证据、回滚点和未验证项。\n' },
    { name: '文档审查', autonomy: 'semi', text: '请分别审查内容、证据和表述，列出原文位置与修改建议，等我确认后再改。\n' },
    { name: '好价巡检', autonomy: 'auto', later: true, text: '请定时巡检以下目标，发现好价或状态变化时附来源和时间提醒我。\n' },
  ],
  examples: [
    { name: '每日简报', hint: '改了什么、还差什么、下一步做什么', text: '汇总上次执行以来的提交和还没提交的改动，列出进展、没做完的事，以及接下来最该做的一件事。' },
    { name: '运行测试', hint: '跑一遍测试，有失败才告诉你', text: '运行项目的测试。有失败时找出原因，写明涉及的文件和建议的改法，不改代码。', quiet: true },
    { name: '审查改动', hint: '找出新改动里的问题，不改代码', text: '审查上次执行以来的改动，只列影响正确性的问题，写明文件、行号和理由。', quiet: true, read: true },
    { name: '分工完成', hint: '指挥其他 AI 做完一件待办', text: '从项目的待办里选最靠前、说得清楚的一件事，交给合适的 AI 完成，再交给另一位检查，由你核对后汇总结果。', crew: true },
    { name: '好价/变更巡检', hint: '填入预检命令，发现降价或变更才唤醒 AI', text: '核对项目中监测的价格或内容与上次记录的差异。只在达到目标价或出现重要变化时，告诉我变化前后的值和来源。', quiet: true, precheck: true },
    { name: '夜间托管推进', hint: '夜间分工处理待办，汇总进度和待确认事项', text: '从已明确授权的待办中选一项，安排其他 AI 分工完成并交叉检查。遇到需要我决定的事项先停下，汇总已完成的改动、验证结果和待确认的问题。', crew: true },
  ],
  // how one run is told in a line of a list
  line(run) { return run.state === 'done' ? run.note : run.state === 'failed' || run.state === 'skipped' ? this.states[run.state] + ' · ' + run.note : this.states[run.state]; },
  // the name of one its owner gave none: how its words begin
  title(text) { return ((text || '').trim().split(/[\n。，；！？,.;!?]/)[0] || '').trim().slice(0, 16); },
  // the whole of it in a sentence, as its owner would say it: "工作日 07:15，Codex 在 web-shop 里做，可指挥 Claude Code"
  sentence(robot, often, label) {
    const helped = robot.read ? [] : robot.crew;
    return often + (!robot.read && robot.check?.trim() ? '，先预检再决定' : '') + '，' + label(robot.tool) + (robot.dir ? ' 在 ' + robot.dir + ' 里做' : ' 来做') + (helped.length ? '，可指挥 ' + helped.map(label).join('、') : '');
  },
  // a form filled with an example; a name its owner wrote stays
  begin(robot, example, others) {
    const own = robot.name.trim() && !this.examples.some(one => one.name === robot.name.trim());
    return Object.assign({}, robot, { name: own ? robot.name : example.name, text: example.text, quiet: !!example.quiet, read: !!example.read, crew: example.crew ? others.slice() : [] });
  },
  // another AI chosen for it: its model is another's, and where it was among those given work, the one before takes its place
  chosen(robot, tool) { return tool === robot.tool ? robot : Object.assign({}, robot, { tool, model: '', effort: '', crew: robot.crew.map(one => one === tool ? robot.tool : one) }); },
};
