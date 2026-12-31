// Shared by the phone's page (robots.js) and the console: how a run of a robot is told, and the examples a new one
// may begin from. An example: its name, what it is good for in a few words, what is to be done, and what it chooses (`crew`: may give work to the others).
globalThis.RemoteRobotWords = {
  states: { running: '执行中', done: '已完成', quiet: '没有新情况', failed: '失败', stopped: '已停止', skipped: '未执行' },
  examples: [
    { name: '每日简报', hint: '改了什么、还差什么、下一步做什么', text: '汇总上次执行以来的提交和还没提交的改动，列出进展、没做完的事，以及接下来最该做的一件事。' },
    { name: '运行测试', hint: '跑一遍测试，有失败才告诉你', text: '运行项目的测试。有失败时找出原因，写明涉及的文件和建议的改法，不改代码。', quiet: true },
    { name: '审查改动', hint: '找出新改动里的问题，不改代码', text: '审查上次执行以来的改动，只列影响正确性的问题，写明文件、行号和理由。', quiet: true, read: true },
    { name: '分工完成', hint: '指挥其他 AI 做完一件待办', text: '从项目的待办里选最靠前、说得清楚的一件事，交给合适的 AI 完成，再交给另一位检查，由你核对后汇总结果。', crew: true },
  ],
  // how one run is told in a line of a list
  line(run) { return run.state === 'done' ? run.note : run.state === 'failed' || run.state === 'skipped' ? this.states[run.state] + ' · ' + run.note : this.states[run.state]; },
  // the name of one its owner gave none: how its words begin
  title(text) { return ((text || '').trim().split(/[\n。，；！？,.;!?]/)[0] || '').trim().slice(0, 16); },
  // the whole of it in a sentence, as its owner would say it: "工作日 07:15，Codex 在 web-shop 里做，可指挥 Claude Code"
  sentence(robot, often, label) {
    const helped = robot.read ? [] : robot.crew;
    return often + '，' + label(robot.tool) + (robot.dir ? ' 在 ' + robot.dir + ' 里做' : ' 来做') + (helped.length ? '，可指挥 ' + helped.map(label).join('、') : '');
  },
  // a form filled with an example; a name its owner wrote stays
  begin(robot, example, others) {
    const own = robot.name.trim() && !this.examples.some(one => one.name === robot.name.trim());
    return Object.assign({}, robot, { name: own ? robot.name : example.name, text: example.text, quiet: !!example.quiet, read: !!example.read, crew: example.crew ? others.slice() : [] });
  },
  // another AI chosen for it: its model is another's, and where it was among those given work, the one before takes its place
  chosen(robot, tool) { return tool === robot.tool ? robot : Object.assign({}, robot, { tool, model: '', effort: '', crew: robot.crew.map(one => one === tool ? robot.tool : one) }); },
};
