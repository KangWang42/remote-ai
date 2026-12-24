// The phone and desktop use the same editable goals and resume a saved chat without sending a turn.
(() => {
  const goals = {
    '接着完善': '继续当前对话中已确定的任务，核对项目中的最新文件，找出遗漏和分歧。只在原有授权范围内完善，并说明改动和仍待确认的问题。',
    '论文精修': '接着完善当前论文。先确认最新稿件和对应结果，逐项核对研究问题、方法、数据、表图和结论是否一致，检查论证与行文。审查意见请标明具体位置和依据。由主笔核实后修改原稿并复审，不编造数据或引文。稿件版本不明、需要改变研究方法或结论时先问我。',
    '只审不改': '只审查当前成果，不修改文件。请按重要性列出问题、具体位置、依据和修改建议，汇总一致意见、分歧及需要我决定的事项。',
  };
  async function resume(start, source) {
    if (!source.session || !source.dir) throw new Error('未找到可继续的项目对话');
    const result = await start({ action: 'start', tool: source.tool, dir: source.dir, session: source.session, form: 'chat' });
    if (!result?.terminal) throw new Error('原对话未能恢复，请刷新后重试');
    return result.terminal;
  }
  window.RemotePromotion = { goals, resume };
})();
