// Both quick composers use the same explicit address grammar. Never search the body of a new brief.
window.RemoteFollowUp = (() => {
  const invalid = { kind: 'invalid', value: '', message: '', byId: false };
  const idPrefix = /^(?:请)?(?:继续|跟进|修改|补充)?\s*(?:(?:session(?:_id)?|team_id|task_id)\s*[=:：]|(?:team_id|task_id)(?:\s|$))/i;
  const titlePrefix = /^(?:请)?(?:继续|跟进|修改|补充)\s*(?:对话|会话|协作任务|协作|子任务)\s*[「“"『‘']/;
  function address(text) {
    const input = text.trim();
    const id = /^(?:请)?(?:继续|跟进|修改|补充)?\s*(session|team_id|task_id)\s*[=:：]\s*([\w-]+)(?=[\s，,：:]|$)/i.exec(input);
    const name = /^(?:请)?(?:继续|跟进|修改|补充)\s*(对话|会话|协作任务|协作|子任务)\s*(?:「([^」]+)」|“([^”]+)”|"([^"]+)")/.exec(input);
    if (!id && !name) {
      // A broken address is still a follow-up, never permission to create work.
      return idPrefix.test(input) || titlePrefix.test(input) ? invalid : null;
    }
    const match = id || name;
    const kind = id ? id[1].toLowerCase() : /对话|会话/.test(match[1]) ? 'session' : match[1] === '子任务' ? 'task_id' : 'team_id';
    const message = input.slice(match[0].length).replace(/^[\s，,：:]+/, '');
    if (idPrefix.test(message) || titlePrefix.test(message)) return invalid;
    return { kind, value: match[2] || match[3] || match[4], byId: !!id, message };
  }

  function unique(matches) {
    if (matches.length !== 1) throw new Error(matches.length ? '找到多个同名目标，请用编号指定' : '未找到原目标，请核对名称或编号');
    return matches[0];
  }

  async function send({ kind, value, byId, message }, work, cards, supportsSay, owner) {
    if (kind === 'invalid') throw new Error('目标地址格式不正确，请核对编号或标题引号');
    if (!message) throw new Error('请在目标后填写补充要求');
    if (kind === 'session' && !owner) throw new Error('请在原对话中发送补充要求');
    if (!supportsSay) throw new Error('电脑端不支持跟进协作，请更新电脑端');
    const { teams = [] } = await work('teams');
    let team, target;
    if (kind === 'team_id') {
      team = unique(teams.filter(t => byId ? t.id === value : t.goal === value));
    } else if (kind === 'session' && !owner.taskId) {
      team = unique(teams.filter(t => t.id === owner.teamId));
      const leader = team.member_sessions?.leader;
      if (!owner.session || leader?.id !== owner.session || leader.tool !== owner.tool)
        throw new Error('请在原协作中选择要跟进的成员');
    } else {
      const match = unique(teams.filter(t => t.mode === 'lead' && (!owner || t.id === owner.teamId))
        .flatMap(t => (t.tasks || []).filter(task => owner || byId ? task.task_id === (owner?.taskId || value) : task.title === value)
          .map(task => ({ team: t, task }))));
      team = match.team;
      target = match.task.task_id;
      if (!target || target === 'leader') throw new Error('原子任务编号无效');
      if (owner && (!owner.session || match.task.session !== owner.session || match.task.tool !== owner.tool))
        throw new Error('无法确认原子任务所属的会话，请在原协作中查看');
      if (match.task.state === 'waiting' || match.task.confirm) throw new Error('请先处理原子任务的问题或确认请求');
    }
    if (!team.id || !['lead', 'review', 'compare', 'panel'].includes(team.mode) ||
        team.state === 'failed' || (team.mode === 'compare' && team.state === 'done'))
      throw new Error('原协作暂时无法继续，请打开原协作查看');
    if ([team, ...(cards || []).filter(t => t.id === team.id)].some(t =>
      t.phase === 'decision' || t.state === 'confirm' || t.confirm || t.waiting_question || t.task_counts?.waiting ||
      t.tasks?.some(task => task.state === 'waiting' || task.confirm)))
      throw new Error('请先在原协作中处理确认请求或问题');
    const result = await work('team_say', { team: team.id, text: message, ...(target ? { target } : {}) });
    if (result.team?.id !== team.id) throw new Error('未能确认送达，请查看原协作');
    if (['paused', 'failed'].includes(result.team.state)) throw new Error(result.team.note || '原协作已暂停，请查看原协作');
    return result.team;
  }
  return { address, unique, send };
})();
