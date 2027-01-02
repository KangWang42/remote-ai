// What a tool gave as the reason a turn was not done, in words for people; what is already said in Chinese stays.
// Shared by the page of a conversation and the console. `RemoteTrouble(x) !== x`: the tool's own words are worth keeping within reach.
globalThis.RemoteTrouble = (() => {
  const TROUBLES = [[/empty prompt/i, '内容是空的，没有发出'], [/tim(?:ed?[ -]?)out|deadline/i, '等了太久，工具没有回应'],
    [/econn|socket|network|connection|disconnected|stream (?:closed|ended)|fetch failed/i, '和工具的连接断开了'],
    [/(?:session|conversation|thread).{0,20}not found/i, '找不到原来的对话'], [/process .{0,20}exit|exited|crash/i, '工具意外退出了'],
    [/unauthori[sz]ed|not logged in|\b401\b/i, '工具的登录已失效，请在电脑上重新登录'], [/overloaded|\b5\d\d\b/i, '工具的服务暂时繁忙']];
  return text => {
    const raw = (text || '').trim();
    return !raw || /[\u3400-\u9fff]/.test(raw) ? raw : (TROUBLES.find(([words]) => words.test(raw)) || [0, '工具出错，这一轮没有完成'])[1];
  };
})();
