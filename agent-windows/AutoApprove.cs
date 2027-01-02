using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Whether the owner has every permission request of a conversation with full permission answered with yes
/// (agent-linux/auto_approve.py). On until the owner turns it off; kept in
/// `auto-approve.json` of the data folder, and a file that cannot be read counts as off.
public sealed class AutoApprove {
    // a question, a plan or this program's own confirmation stays the owner's
    static readonly string[] Kinds = { "tool", "command", "edit" };
    readonly string file;
    readonly object gate = new object();
    bool on;
    public AutoApprove(string directory) {
        file = Path.Combine(directory, "auto-approve.json");
        if (!File.Exists(file)) { on = true; return; }
        try {
            var row = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(file, Encoding.UTF8));
            object value;
            on = row != null && row.TryGetValue("on", out value) && true.Equals(value);
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { } catch (InvalidOperationException) { }
    }
    public bool On {
        get { lock (gate) return on; }
        set {
            lock (gate) {
                string temporary = file + ".tmp";
                File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(new Dictionary<string, object> { { "on", value } }), new UTF8Encoding(false));
                if (File.Exists(file)) File.Replace(temporary, file, null); else File.Move(temporary, file);
                on = value;
            }
        }
    }
    public bool Allows(string mode, string kind) { return On && Kinds.Contains(kind) && mode != "read" && mode != "edit"; }
}
}
