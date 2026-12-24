using System;
using System.Diagnostics;
using System.Drawing;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

namespace RemoteCli {
static class DesktopIdleCheck {
    static T Field<T>(DesktopConsole form, string name) {
        return (T)typeof(DesktopConsole).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(form);
    }

    static async Task Until(Func<bool> condition, string action) {
        var clock = Stopwatch.StartNew();
        while (!condition()) {
            if (clock.ElapsedMilliseconds > 10000) throw new Exception("Timed out: " + action);
            await Task.Delay(50);
        }
    }

    static async Task<WebView2> Open(DesktopConsole form, string origin, string id, bool restore) {
        form.Show();
        form.NavigateTo(origin, Console.ReadLine(), restore ? "" : id);
        var view = Field<WebView2>(form, "webView");
        await Until(() => view.Visible && view.CoreWebView2 != null, "visible WebView2");
        for (int i = 0; i < 100; i++) {
            if (await view.ExecuteScriptAsync("!!document.querySelector('.composer textarea') && window.RemoteAiConsoleIdle?.()") == "\"" + id + "\"")
                return view;
            await Task.Delay(100);
        }
        throw new Exception("Active chat did not open, restore=" + restore);
    }

    static async Task Exercise(DesktopConsole form, string origin, string id) {
        var timer = Field<Timer>(form, "trayTimer");
        if (timer.Interval != 120000) throw new Exception("Unexpected tray delay");
        timer.Interval = 2400;
        var view = await Open(form, origin, id, false);
        var core = view.CoreWebView2;
        // Observe the native boundary without changing the user's Windows clipboard or launching Explorer.
        string received = null;
        form.ProjectFiles = (sender, body) => { if (sender == origin) received = body; };
        await view.ExecuteScriptAsync("chrome.webview.postMessage('project-files:' + JSON.stringify({action:'copy',dir:'demo',paths:['资料/a.txt']}))");
        await Until(() => received != null, "local console file message");
        if (!received.Contains("资料/a.txt")) throw new Exception("Project path lost in WebView2");
        received = null;
        await view.ExecuteScriptAsync("chrome.webview.postMessage('project-files:' + JSON.stringify({action:'open',dir:'demo',paths:['']}))");
        await Until(() => received != null, "open project folder message");
        if (received != "{\"action\":\"open\",\"dir\":\"demo\",\"paths\":[\"\"]}") throw new Exception("Project root lost in WebView2");
        form.ProjectFiles = null;
        form.WindowState = FormWindowState.Minimized;
        await Until(() => !view.Visible && core.IsSuspended, "suspend minimized console");
        if (timer.Enabled) throw new Exception("Minimize must not schedule disposal");
        form.WindowState = FormWindowState.Normal;
        await Until(() => view.Visible && !core.IsSuspended, "resume minimized console");

        form.Close();
        if (form.Visible || !timer.Enabled) throw new Exception("Close did not hide to tray");
        form.Show();
        await Task.Delay(1000);
        if (timer.Enabled || core.IsSuspended || !view.Visible) throw new Exception("Stale suspend after re-opening");

        const string edit = "value => { const b=document.querySelector('.composer textarea'); b.value=value; b.dispatchEvent(new Event('input',{bubbles:true})); }";
        await view.ExecuteScriptAsync("(" + edit + ")('unsent')");
        form.Close();
        await Until(() => core.IsSuspended && !timer.Enabled, "retain draft past deadline");
        form.Show();
        await Until(() => view.Visible && !core.IsSuspended, "resume draft");
        if (await view.ExecuteScriptAsync("document.querySelector('.composer textarea').value") != "\"unsent\"")
            throw new Exception("Draft lost");
        await view.ExecuteScriptAsync("(" + edit + ")('')");

        form.Close();
        await Until(() => core.IsSuspended, "suspend hidden chat");
        form.Show();
        await Until(() => view.Visible && !core.IsSuspended, "resume before background work");

        // Keep the actual page probe in place and simulate a component with work in flight.
        await view.ExecuteScriptAsync("document.body.dataset.consoleIdle = 'busy'");
        bool checkedBusy = false;
        timer.Tick += (s, e) => checkedBusy = true;
        form.Close();
        await Until(() => checkedBusy && timer.Enabled, "reschedule disposal while busy");
        if (core.IsSuspended) throw new Exception("Background work was suspended");
        await view.ExecuteScriptAsync("delete document.body.dataset.consoleIdle");
        await Until(() => view.IsDisposed && Field<WebView2>(form, "webView") == null, "release idle chat");
        var restored = await Open(form, origin, id, true);
        await restored.ExecuteScriptAsync("(" + edit + ")('restored')");
        if (await restored.ExecuteScriptAsync("RemoteAiConsoleIdle()") != "\"keep\"")
            throw new Exception("Restored chat cannot accept a new draft");
        Console.WriteLine("Desktop idle: minimize, rapid reopen, draft retention, background work, release and authenticated chat restore passed");
    }

    internal static int Run(string origin, string id) {
        var form = new DesktopConsole(Environment.GetEnvironmentVariable("REMOTECLI_DATA"), Rectangle.Empty,
            FormWindowState.Normal, null, null, null, null, null, null, null);
        int result = 1;
        form.Shown += async (s, e) => {
            try {
                await Exercise(form, origin, id);
                result = 0;
            } catch (Exception error) {
                Console.Error.WriteLine(error);
            } finally {
                form.ForceClose();
            }
        };
        Application.Run(form);
        return result;
    }
}
}
