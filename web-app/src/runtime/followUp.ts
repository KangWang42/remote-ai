import { say } from './actions';
import { workAction } from './api';
import { canSay, type ThreadModel } from './threads';
import type { DeviceInfo, TeamCardEntry } from './types';
import '../../../web/ui/follow-up.js';

type Address = { kind: 'team_id' | 'task_id' | 'session' | 'invalid'; value: string; byId: boolean; message: string };
type Owner = { teamId: string; taskId: string; session: string; tool: string };
declare global {
  interface Window {
    RemoteFollowUp: {
      address(text: string): Address | null;
      unique<T>(matches: T[]): T;
      send(address: Address, work: typeof workAction, cards: TeamCardEntry[] | undefined, supportsSay: boolean, owner?: Owner): Promise<TeamCardEntry>;
    };
  }
}

export const followAddress = window.RemoteFollowUp.address;

export async function followUp(address: Address, model: ThreadModel, device: DeviceInfo) {
  const { kind, value, byId, message } = address;
  let owner: Owner | undefined;
  if (kind === 'session') {
    if (!message) throw new Error('请在目标后填写补充要求');
    const thread = window.RemoteFollowUp.unique([...model.byKey.values()].filter(t => byId ? t.session === value : t.title === value));
    if (thread.needs === 'confirm') throw new Error('请先在原对话中处理确认请求');
    const teamId = thread.team || thread.parentThread?.team || '';
    const taskId = thread.child?.task_id || '';
    if (!teamId) {
      const ability = canSay(thread);
      if (!ability.ok) throw new Error(ability.why);
      if (thread.runtime === 'idle' && (taskId || !thread.session)) throw new Error('请从原派工对话续派这个子任务');
      await say(thread, message);
      return;
    }
    owner = { teamId, taskId, session: thread.session, tool: thread.tool };
  }
  const features = device.features || [];
  await window.RemoteFollowUp.send(address, workAction, device.team_cards, features.includes('teams') && features.includes('teams-v2'), owner);
}
