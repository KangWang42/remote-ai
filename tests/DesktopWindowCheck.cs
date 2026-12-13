using System;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace RemoteCli {
static class DesktopWindowCheck {
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);

    static readonly BindingFlags Priv = BindingFlags.Instance | BindingFlags.NonPublic;

    static int RunCase(bool openConsole, bool checkReveal) {
        var app = new App();
        app.ConfigureHiddenLaunch(openConsole);
        int result = 1;
        string failure = "";
        int step = 0;
        var timer = new Timer { Interval = 350 };
        timer.Tick += (s, e) => {
            try {
                step++;
                if (step == 1) {
                    bool runtimeStarted = (bool)typeof(App).GetField("runtimeStarted", Priv).GetValue(app);
                    if (!runtimeStarted) throw new Exception("StartRuntime did not run on hidden launch");
                    if (!app.IsHandleCreated) throw new Exception("App handle was not created");
                    if (app.Visible || IsWindowVisible(app.Handle))
                        throw new Exception("Legacy App window leaked as visible (Visible=" + app.Visible + ", Win32=" + IsWindowVisible(app.Handle) + ")");
                    var console = typeof(App).GetField("desktopConsole", Priv).GetValue(app) as Form;
                    if (openConsole) {
                        if (console == null || !console.Visible || !IsWindowVisible(console.Handle))
                            throw new Exception("DesktopConsole did not open as the sole visible window");
                    } else if (console != null && console.Visible) {
                        throw new Exception("DesktopConsole should stay closed for --hidden launch");
                    }
                    if (!checkReveal) {
                        result = 0;
                        timer.Stop();
                        typeof(App).GetMethod("Shutdown", Priv).Invoke(app, null);
                        Application.ExitThread();
                        return;
                    }
                    typeof(App).GetMethod("Reveal", Priv).Invoke(app, null);
                } else {
                    if (!app.Visible || !IsWindowVisible(app.Handle))
                        throw new Exception("Reveal did not show the legacy settings window");
                    result = 0;
                    timer.Stop();
                    typeof(App).GetMethod("Shutdown", Priv).Invoke(app, null);
                    Application.ExitThread();
                }
            } catch (Exception ex) {
                failure = ex.Message;
                timer.Stop();
                try { typeof(App).GetMethod("Shutdown", Priv).Invoke(app, null); } catch { }
                Application.ExitThread();
            }
        };
        timer.Start();
        Application.Run(app);
        if (result != 0) Console.Error.WriteLine(failure.Length > 0 ? failure : "Unknown failure");
        return result;
    }

    [STAThread] static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string mode = args.Length > 0 ? args[0] : "hidden";
        if (mode == "idle") return DesktopIdleCheck.Run(args[1], args[2]);
        if (mode == "console") return RunCase(true, false);
        return RunCase(false, true);
    }
}
}
