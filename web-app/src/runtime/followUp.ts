import { say } from './actions';
import { workAction } from './api';
import { canSay, type ThreadModel } from './threads';
import type { TeamCardEntry } from './types';

// Match an address at the start only. A project name, similar goal or ID in the
// body of a new brief is not an instruction to send that brief to someone else.
export function followAddress(text: string) {
  const input = text.trim();
  const id = /^(?:请)?(?:继续|跟进|修改|补充)?\s*(session|team_id|task_id)\s*[=:：]\s*([\w-]+)(?=[\s，,：:]|$)/i.exec(input);
  const name = /^(?:请)?(?:继续|跟进|修改|补充)\s*(对话|会话|协作任务|协作|子任务)\s*(?:「([^」]+)」|“([^”]+)”|"([^"]+)")/.exec(input);
  if (!id && !name) return null;
  const match = (id || name)!;
  const kind = id ? id[1].toLowerCase() : /对话|会话/.test(match[1]) ? 'session' : match[1] === '子任务' ? 'task_id' : 'team_id';
  return { kind, value: match[2] || match[3] || match[4], byId: !!id, message: input.slice(match[0].length).replace(/^[\s，,：:]+/, '') };
}

type Team = TeamCardEntry & {
  tasks?: { task_id: string; title: string; state: string }[];
  member_sessions?: Record<string, { tool: string; id: string }>;
};

function unique<T>(matches: T[]): T {
  if (matches.length !== 1) throw new Error(matches.length ? '找到多个同名目标，请用编号指定' : '未找到原目标，请核对名称或编号');
  return matches[0];
}

export async function followUp(address: NonNullable<ReturnType<typeof followAddress>>, model: ThreadModel) {
  const { kind, value, byId, message } = address;
  if (!message) throw new Error('请在目标后填写补充要求');
  let teamId = '', taskId = '', leaderSession = '', leaderTool = '';
  if (kind === 'session') {
    const thread = unique([...model.byKey.values()].filter(t => byId ? t.session === value : t.title === value));
    if (thread.needs === 'confirm') throw new Error('请先在原对话中处理确认请求');
    teamId = thread.team || thread.parentThread?.team || '';
    taskId = thread.child?.task_id || '';
    if (!teamId) {
      const ability = canSay(thread);
      if (!ability.ok) throw new Error(ability.why);
      if (thread.runtime === 'idle' && (taskId || !thread.session)) throw new Error('请从原派工对话续派这个子任务');
      await say(thread, message);
      return;
    }
    if (!taskId) {
      leaderSession = thread.session;
      leaderTool = thread.tool;
    }
  }
  const { teams = [] } = await workAction<{ teams: Team[] }>('teams');
  let team: Team;
  if (kind === 'team_id') {
    team = unique(teams.filter(t => byId ? t.id === value : t.goal === value));
  } else if (kind === 'session' && !taskId) {
    team = unique(teams.filter(t => t.id === teamId));
    const leader = team.member_sessions?.leader;
    if (!leaderSession || leader?.id !== leaderSession || leader.tool !== leaderTool)
      throw new Error('请在原协作中选择要跟进的成员');
  } else {
    const match = unique(teams.filter(t => !teamId || t.id === teamId).flatMap(team => (team.tasks || [])
      .filter(t => taskId || byId ? t.task_id === (taskId || value) : t.title === value).map(task => ({ team, task }))));
    if (match.task.state === 'waiting') throw new Error('请先回答原子任务的问题');
    team = match.team;
    taskId = match.task.task_id;
  }
  if (team.phase === 'decision' || team.confirm)
    throw new Error('请先在原协作中处理确认请求');
  await workAction('team_say', { team: team.id, text: message, ...(taskId ? { target: taskId } : {}) });
}
