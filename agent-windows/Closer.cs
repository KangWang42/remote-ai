using System;
using System.Collections.Generic;
using System.Linq;

namespace RemoteCli {
/// Closes conversations whose work is over, and sees that they are: a conversation counts as closed only once it is
/// seen gone. One that stays is closed again a few times, then that is told, and it is watched on, so that one its owner
/// ends by hand is known too. Used for the tasks a conversation gives out (Delegations.cs) and a team's members (Teams.cs).
/// The conversations are closed and looked at without this object's lock.
internal sealed class Closer {
    /// How often closing is tried before it is told that it failed, and how long after each try.
    public const int MostTries = 3;
    public long RetryMs = 3000;
    sealed class Going { public Action<string> Told; public int Tries; public long Next; public string Error = ""; public bool Failed, Busy; }
    readonly Action<string> close;
    readonly Dictionary<string, Going> going = new Dictionary<string, Going>();
    public Closer(Action<string> close) { this.close = close; }

    /// Closes a conversation. `told` hears "" once it is gone, or after the last try why it is not.
    public void Close(string terminal, Func<string, string> stateOf, Action<string> told) {
        if (String.IsNullOrEmpty(terminal)) return;
        lock (going) { if (going.ContainsKey(terminal)) return; going[terminal] = new Going { Told = told }; }
        Look(terminal, stateOf);
    }
    /// Now and then: those that were not gone yet.
    public void Sweep(Func<string, string> stateOf) {
        string[] due;
        lock (going) due = going.Where(p => !p.Value.Busy && Now() >= p.Value.Next).Select(p => p.Key).ToArray();
        foreach (string terminal in due) Look(terminal, stateOf);
    }
    void Look(string terminal, Func<string, string> stateOf) {
        Going one; string problem = null;
        lock (going) { if (!going.TryGetValue(terminal, out one) || one.Busy) return; one.Busy = true; }
        bool gone = Gone(terminal, stateOf);
        if (!gone && one.Tries < MostTries) {
            one.Tries++;
            try { close(terminal); one.Error = ""; } catch (Exception ex) { one.Error = ex.Message; }
            gone = Gone(terminal, stateOf);
        } else if (!gone && !one.Failed) { one.Failed = true; problem = one.Error.Length > 0 ? one.Error : "程序没有退出"; }
        lock (going) { one.Busy = false; one.Next = Now() + RetryMs; if (gone) going.Remove(terminal); }
        if (gone) one.Told(""); else if (problem != null) one.Told(problem);
    }
    static bool Gone(string terminal, Func<string, string> stateOf) {
        try { return String.IsNullOrEmpty(stateOf(terminal)); } catch (Exception) { return false; }
    }
    static long Now() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalMilliseconds; }
}
}
