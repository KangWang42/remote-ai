using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

namespace RemoteCli {
static class DesktopDpiCheck {
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] static extern IntPtr GetWindowDpiAwarenessContext(IntPtr window);
    [DllImport("user32.dll")] static extern bool AreDpiAwarenessContextsEqual(IntPtr a, IntPtr b);
    [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
    [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr monitor, int dpiType, out uint dpiX, out uint dpiY);

    static readonly BindingFlags Priv = BindingFlags.Instance | BindingFlags.NonPublic;

    static void Assert(bool cond, string message) {
        if (!cond) throw new Exception(message);
    }

    static void AssertTreeWithinParents(Control parent, string path, string stage) {
        Size limit = parent.ClientSize;
        foreach (Control child in parent.Controls) {
            string here = path + "/" + child.GetType().Name + (String.IsNullOrEmpty(child.Text) ? "" : "[" + child.Text.Substring(0, Math.Min(12, child.Text.Length)) + "]");
            Assert(child.Left >= 0 && child.Top >= 0 && child.Right <= limit.Width && child.Bottom <= limit.Height,
                String.Format("{0}: {1} bounds {2} exceed parent {3} client {4}", stage, here, child.Bounds, path, limit));
            AssertTreeWithinParents(child, here, stage);
        }
    }

    static void AssertAppLayout(App app, float scale, string stage) {
        int expectW = (int)Math.Round(920 * scale);
        int expectH = (int)Math.Round(600 * scale);
        Assert(Math.Abs(app.ClientSize.Width - expectW) <= 4 && Math.Abs(app.ClientSize.Height - expectH) <= 4,
            String.Format("{0}: App ClientSize={1}, expected ~{2}x{3} at scale {4:0.##}", stage, app.ClientSize, expectW, expectH, scale));

        AssertTreeWithinParents(app, "App", stage);

        var modeAbout = (Label)typeof(App).GetField("modeAbout", Priv).GetValue(app);
        var tunnelButton = (Control)typeof(App).GetField("tunnelButton", Priv).GetValue(app);
        var relayPick = (Control)typeof(App).GetField("relayPick", Priv).GetValue(app);
        Assert(modeAbout.Bottom <= tunnelButton.Top && modeAbout.Bottom <= relayPick.Top,
            String.Format("{0}: modeAbout {1} overlaps controls below ({2}, {3})", stage, modeAbout.Bounds, tunnelButton.Bounds, relayPick.Bounds));

        var folders = (RowList)typeof(App).GetField("folders", Priv).GetValue(app);
        var activity = (RowList)typeof(App).GetField("activity", Priv).GetValue(app);
        int expectRowH = (int)Math.Round(54 * scale);
        Assert(Math.Abs(folders.ItemHeight - expectRowH) <= 2 && Math.Abs(activity.ItemHeight - expectRowH) <= 2,
            String.Format("{0}: RowList ItemHeight={1}/{2}, expected ~{3}", stage, folders.ItemHeight, activity.ItemHeight, expectRowH));

        var pages = (List<Panel>)typeof(App).GetField("pages", Priv).GetValue(app);
        foreach (SettingRow row in AllOfType<SettingRow>(pages[3])) {
            Control side = row.Controls.Cast<Control>().FirstOrDefault(c => !(c is Label));
            Assert(side != null, stage + ": SettingRow missing side control");
            Assert(side.Left >= 0 && side.Right <= row.ClientSize.Width,
                String.Format("{0}: SettingRow side {1} outside row width {2}", stage, side.Bounds, row.ClientSize.Width));
            foreach (Label lbl in row.Controls.OfType<Label>()) {
                Assert(lbl.Right <= side.Left,
                    String.Format("{0}: SettingRow label '{1}' {2} overlaps side {3}", stage, lbl.Text, lbl.Bounds, side.Bounds));
            }
        }
    }

    static IEnumerable<T> AllOfType<T>(Control root) where T : Control {
        foreach (Control c in root.Controls) {
            if (c is T) yield return (T)c;
            foreach (T inner in AllOfType<T>(c)) yield return inner;
        }
    }

    static int CheckDesktopConsole(string profileDir, string origin) {
        var form = new DesktopConsole(profileDir, Rectangle.Empty, FormWindowState.Normal, null, null, null, null, null, null, null);
        int result = 1;
        form.ShowInTaskbar = false;
        form.Opacity = 0;
        form.Shown += async (s, e) => {
            try {
                Assert(!form.Controls.OfType<WebView2>().Any(), "WebView2 started before first navigation");
                form.NavigateTo(origin, "");
                var web = form.Controls.OfType<WebView2>().Single();
                for (int i = 0; !web.Visible && i < 100; i++) await Task.Delay(100);
                Assert(web.CoreWebView2 != null && web.Visible, "WebView2 did not become visible");
                Assert(await web.ExecuteScriptAsync("document.title") == "\"DPI test\"", "Missing DPI test page");
                var screens = Screen.AllScreens;
                foreach (var screen in screens.Concat(screens.Take(1))) {
                    uint monDpiX, monDpiY;
                    form.Bounds = new Rectangle(screen.WorkingArea.Left + 10, screen.WorkingArea.Top + 10,
                        Math.Min(screen.WorkingArea.Width - 20, 1400), Math.Min(screen.WorkingArea.Height - 20, 900));
                    await Task.Delay(400);
                    Assert(GetDpiForMonitor(MonitorFromWindow(form.Handle, 2), 0, out monDpiX, out monDpiY) == 0 && monDpiX >= 96,
                        "Unknown display DPI");
                    var dpi = GetDpiForWindow(form.Handle);
                    var ratio = Double.Parse(await web.ExecuteScriptAsync("devicePixelRatio"), CultureInfo.InvariantCulture);
                    var innerW = Double.Parse(await web.ExecuteScriptAsync("window.innerWidth"), CultureInfo.InvariantCulture);
                    Console.WriteLine("console {0} mon={1} win={2} dev={3} dpr={4} client={5} web={6} innerW={7}",
                        screen.DeviceName, monDpiX, dpi, form.DeviceDpi, ratio, form.ClientSize, web.Bounds, innerW);
                    Assert(AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(form.Handle), (IntPtr)(-4)),
                        "DesktopConsole is not PerMonitorV2");
                    Assert(Math.Abs((int)dpi - (int)monDpiX) <= 1, "Window DPI did not follow monitor DPI");
                    Assert(Math.Abs(form.DeviceDpi - (int)dpi) <= 1, "WinForms DeviceDpi did not match window DPI (missing TargetFrameworkAttribute?)");
                    Assert(Math.Abs(ratio - monDpiX / 96.0) <= 0.02, "WebView2 devicePixelRatio did not follow monitor DPI");
                    Assert(web.Bounds == form.ClientRectangle, "WebView2 bounds did not match DesktopConsole client area");
                    Assert(Math.Abs(innerW * ratio - form.ClientSize.Width) <= 3.0, "WebView2 viewport width diverged from client area");
                }
                result = 0;
            } catch (Exception err) { Console.Error.WriteLine(err); }
            finally { form.ForceClose(); }
        };
        Application.Run(form);
        return result;
    }

    static int CheckClassicApp() {
        var app = new App();
        int result = 1;
        int dpiChanges = 0;
        app.ShowInTaskbar = false;
        app.Opacity = 0;
        app.StartPosition = FormStartPosition.Manual;
        app.DpiChanged += (s, e) => { dpiChanges++; };
        app.Shown += async (s, e) => {
            try {
                await Task.Delay(250);
                uint dpi = GetDpiForWindow(app.Handle);
                Assert(AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(app.Handle), (IntPtr)(-4)),
                    "Classic App is not PerMonitorV2");
                Assert(Math.Abs(app.DeviceDpi - (int)dpi) <= 1,
                    String.Format("Classic App DeviceDpi={0} != GetDpiForWindow={1}", app.DeviceDpi, dpi));

                float nativeScale = dpi / 96f;
                Console.WriteLine("app native dpi={0} scale={1:0.##} client={2}", dpi, nativeScale, app.ClientSize);
                AssertAppLayout(app, nativeScale, "native-" + dpi);

                // Exercise real multi-monitor DPI transition when connected displays have differing scales.
                var screens = Screen.AllScreens;
                if (screens.Length > 1) {
                    var distinctDpis = new HashSet<uint>();
                    foreach (var sc in screens.Concat(screens.Take(1))) {
                        app.Location = new Point(sc.WorkingArea.Left + 20, sc.WorkingArea.Top + 20);
                        await Task.Delay(350);
                        uint curDpi = GetDpiForWindow(app.Handle);
                        distinctDpis.Add(curDpi);
                        Assert(Math.Abs(app.DeviceDpi - (int)curDpi) <= 1,
                            String.Format("After move to {0}: DeviceDpi={1} != Win32Dpi={2}", sc.DeviceName, app.DeviceDpi, curDpi));
                        AssertAppLayout(app, curDpi / 96f, "monitor-" + curDpi);
                    }
                    if (distinctDpis.Count > 1) {
                        Assert(dpiChanges > 0, "DpiChanged did not fire across monitors with differing DPI");
                    }
                }

                // Exercise 175% (168 DPI) scaling explicitly regardless of the test host's monitor scale.
                float currentScale = GetDpiForWindow(app.Handle) / 96f;
                float to175 = 1.75f / currentScale;
                app.Scale(new SizeF(to175, to175));
                var folders = (RowList)typeof(App).GetField("folders", Priv).GetValue(app);
                var activity = (RowList)typeof(App).GetField("activity", Priv).GetValue(app);
                folders.ItemHeight = activity.ItemHeight = (int)Math.Round(54 * 1.75f);
                Console.WriteLine("app scaled-175% client={0}", app.ClientSize);
                AssertAppLayout(app, 1.75f, "scaled-175%");

                result = 0;
            } catch (Exception err) { Console.Error.WriteLine(err); }
            finally {
                try { typeof(App).GetField("quitting", Priv).SetValue(app, true); } catch { }
                try { typeof(App).GetMethod("Shutdown", Priv).Invoke(app, null); } catch { }
                app.Close();
                Application.ExitThread();
            }
        };
        Application.Run(app);
        return result;
    }

    [STAThread] static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length > 0 && args[0] == "--app") return CheckClassicApp();
        return CheckDesktopConsole(args[0], args[1]);
    }
}
}
