using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace RemoteCli {

/// Native Windows desktop console window hosting the unified Preact/TS workspace inside Edge WebView2.
/// Opens directly as the primary window on launch while keeping installer overhead under 800 KB.
internal sealed class DesktopConsole : Form {
    const int LogicalMinWidth = 920;
    const int LogicalMinHeight = 600;
    const int LogicalDefaultWidth = 1340;
    const int LogicalDefaultHeight = 860;
    const int WM_GETMINMAXINFO = 0x0024;
    const uint MONITOR_DEFAULTTONEAREST = 2;
    const uint ABM_GETSTATE = 0x00000004;
    const uint ABM_GETTASKBARPOS = 0x00000005;
    const uint ABM_GETAUTOHIDEBAREX = 0x0000000B;
    const uint ABS_AUTOHIDE = 0x00000001;
    const uint ABE_LEFT = 0;
    const uint ABE_TOP = 1;
    const uint ABE_RIGHT = 2;
    const uint ABE_BOTTOM = 3;
    const int AutoHideTaskbarGapPx = 2;
    internal const int EdgeLeft = 1;
    internal const int EdgeTop = 2;
    internal const int EdgeRight = 4;
    internal const int EdgeBottom = 8;

    [StructLayout(LayoutKind.Sequential)] internal struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] internal struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] internal struct MINMAXINFO {
        public POINT ptReserved;
        public POINT ptMaxSize;
        public POINT ptMaxPosition;
        public POINT ptMinTrackSize;
        public POINT ptMaxTrackSize;
    }
    [StructLayout(LayoutKind.Sequential)] struct MONITORINFO {
        public int cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
    }
    [StructLayout(LayoutKind.Sequential)] struct APPBARDATA {
        public uint cbSize;
        public IntPtr hWnd;
        public uint uCallbackMessage;
        public uint uEdge;
        public RECT rc;
        public IntPtr lParam;
    }
    [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(POINT pt, uint flags);
    [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);
    [DllImport("shell32.dll")] static extern UIntPtr SHAppBarMessage(uint dwMessage, ref APPBARDATA pData);
    [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);

    readonly string userDataDir;
    readonly Action openClassic;
    readonly Action openSettings;
    readonly Action checkUpdate;
    readonly Action pickFolder;
    internal Action<string, string> ProjectFiles;
    readonly Action openInstaller;
    readonly Action<string> onSkinChanged;
    readonly Action<Rectangle, FormWindowState> saveBounds;
    readonly Label loadingLabel;
    readonly Timer trayTimer = new Timer { Interval = 120000 };
    WebView2 webView;
    bool initialized;
    bool initializing;
    bool pageReady;
    bool background;
    int visibilityRevision;
    string restoreTerminal = "";
    bool forceClose;
    FormWindowState lastWindowState = FormWindowState.Normal;
    string currentOrigin = "";
    string pendingUrl = "";

    internal static bool IsRuntimeAvailable() {
        try {
            string ver = CoreWebView2Environment.GetAvailableBrowserVersionString();
            return !String.IsNullOrEmpty(ver);
        } catch {
            return false;
        }
    }

    internal DesktopConsole(
        string dataDir,
        Rectangle initialBounds,
        FormWindowState initialState,
        Action onOpenClassic,
        Action onOpenSettings,
        Action onCheckUpdate,
        Action onPickFolder,
        Action onOpenInstaller,
        Action<string> onSkin,
        Action<Rectangle, FormWindowState> onSaveBounds) {
        userDataDir = Path.Combine(dataDir, "webview2");
        openClassic = onOpenClassic ?? (() => { });
        openSettings = onOpenSettings ?? openClassic;
        checkUpdate = onCheckUpdate ?? (() => { });
        pickFolder = onPickFolder ?? (() => { });
        openInstaller = onOpenInstaller ?? (() => { });
        onSkinChanged = onSkin;
        saveBounds = onSaveBounds;

        Text = "Remote AI";
        AutoScaleMode = AutoScaleMode.None;
        Font = Theme.Text();
        BackColor = Theme.Bg;
        ForeColor = Theme.Ink;
        Theme.ApplyIcon(this);

        // PerMonitorV2 reports window bounds in physical pixels; scale minimum/default DIPs by the
        // target monitor's DPI so high-DPI screens never collapse WebView2 into the mobile layout.
        Screen targetScreen = initialBounds.Width > 0 && IsOnAnyScreen(initialBounds)
            ? Screen.FromRectangle(initialBounds)
            : Screen.PrimaryScreen;
        Rectangle work = targetScreen.WorkingArea;
        float dpiScale = MonitorDpiScale(targetScreen);
        Size minSize = ScaledMinimumSize(work, dpiScale);
        MinimumSize = minSize;

        if (initialBounds.Width >= minSize.Width && initialBounds.Height >= minSize.Height && IsOnAnyScreen(initialBounds)) {
            StartPosition = FormStartPosition.Manual;
            Bounds = initialBounds;
            if (initialState == FormWindowState.Maximized) WindowState = FormWindowState.Maximized;
        } else {
            int defW = Math.Max(minSize.Width, Math.Min((int)Math.Round(LogicalDefaultWidth * dpiScale), (int)Math.Round(work.Width * 0.92)));
            int defH = Math.Max(minSize.Height, Math.Min((int)Math.Round(LogicalDefaultHeight * dpiScale), (int)Math.Round(work.Height * 0.90)));
            StartPosition = FormStartPosition.Manual;
            Bounds = new Rectangle(
                work.Left + Math.Max(0, (work.Width - defW) / 2),
                work.Top + Math.Max(0, (work.Height - defH) / 2),
                defW,
                defH);
        }

        loadingLabel = new Label {
            Text = "正在启动 Remote AI 总控台…",
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter,
            BackColor = Theme.Bg,
            ForeColor = Theme.Muted,
            Font = Theme.Text(11f)
        };
        Controls.Add(loadingLabel);

        trayTimer.Tick += (s, e) => {
            trayTimer.Stop();
            if (!Visible) RestPage(true);
        };
        Disposed += (s, e) => trayTimer.Dispose();
        VisibleChanged += (s, e) => UpdatePageVisibility();
        FormClosing += (s, e) => {
            PersistWindowGeometry();
            if (!forceClose && e.CloseReason == CloseReason.UserClosing) {
                e.Cancel = true;
                // Once the parent is hidden, WinForms can skip the child's visibility notification.
                if (webView != null) webView.Visible = false;
                Hide();
            }
        };
        ResizeEnd += (s, e) => PersistWindowGeometry();
        SizeChanged += (s, e) => {
            if ((WindowState == FormWindowState.Minimized) != background && Visible) UpdatePageVisibility();
            if (IsDisposed || WindowState == FormWindowState.Minimized) return;
            if (WindowState != lastWindowState) {
                lastWindowState = WindowState;
                PersistWindowGeometry();
            }
        };
        ClientSizeChanged += (s, e) => {
            if (!IsDisposed && webView != null && !webView.IsDisposed) webView.Bounds = ClientRectangle;
        };
        DpiChanged += (s, e) => {
            if (IsDisposed) return;
            Screen cur = Screen.FromControl(this);
            MinimumSize = ScaledMinimumSize(cur.WorkingArea, Math.Max(1f, e.DeviceDpiNew / 96f));
            PerformLayout();
            if (webView != null && !webView.IsDisposed) webView.Bounds = ClientRectangle;
            BeginInvoke(new Action(() => {
                if (!IsDisposed && webView != null && !webView.IsDisposed) webView.Bounds = ClientRectangle;
            }));
        };
    }

    void CreateWebView() {
        webView = new WebView2 {
            Dock = DockStyle.Fill,
            Visible = false,
            DefaultBackgroundColor = Theme.Bg
        };
        Controls.Add(webView);
    }

    void PageReady(WebView2 view) {
        if (view != webView || IsDisposed || pageReady) return;
        pageReady = true;
        view.Bounds = ClientRectangle;
        loadingLabel.Visible = false;
        UpdatePageVisibility();
    }

    void UpdatePageVisibility() {
        if (forceClose || IsDisposed || !pageReady || webView == null) return;
        visibilityRevision++;
        trayTimer.Stop();
        bool wasBackground = background;
        background = !Visible || WindowState == FormWindowState.Minimized;
        // WinForms does not hide child windows on minimize. Showing WebView2 also resumes it.
        webView.Visible = !background;
        if (!background) {
            if (wasBackground) NotifyRefresh();
            return;
        }
        if (!Visible) trayTimer.Start();
        RestPage(false);
    }

    async void RestPage(bool release) {
        int revision = visibilityRevision;
        var view = webView;
        try {
            // Let the visibility change reach the controller and skip brief task switches.
            if (!release) await Task.Delay(750);
            if (revision != visibilityRevision || view != webView || IsDisposed || !background) return;
            var core = view.CoreWebView2;
            if (core.IsSuspended) {
                if (!release) return;
                core.Resume(); // Recheck the live page before discarding any state.
            }
            string state = await core.ExecuteScriptAsync("window.RemoteAiConsoleIdle?.()");
            if (revision != visibilityRevision || view != webView || IsDisposed || !background) return;
            bool home = state == "\"home\"";
            bool thread = System.Text.RegularExpressions.Regex.IsMatch(state ?? "", "^\"[0-9a-f]{32}\"$");
            // Unknown pages and pages with work in flight must keep running.
            if (!home && !thread && state != "\"keep\"") {
                if (release && !Visible && state == "\"busy\"") trayTimer.Start();
                return;
            }
            if (release && !Visible && (home || thread)) {
                restoreTerminal = thread ? state.Substring(1, 32) : "";
                pageReady = initialized = background = false;
                pendingUrl = "";
                webView = null;
                view.Dispose();
                loadingLabel.Text = "正在打开 Remote AI 总控台…";
                loadingLabel.Visible = true;
                return;
            }
            await core.TrySuspendAsync();
            if (view == webView && !IsDisposed && !background && core.IsSuspended) core.Resume();
        } catch (COMException) {
            // Suspension is best effort and can race a native window restore.
        } catch (ArgumentException) {
            // A visible controller rejects TrySuspendAsync.
        } catch (InvalidOperationException) {
            // The window may have closed during the async request.
        } catch (NotImplementedException) {
            // Older installed WebView2 runtimes still benefit from hiding the control.
        }
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Theme.Title(Handle);
    }

    protected override void WndProc(ref Message m) {
        base.WndProc(ref m);
        if (m.Msg == WM_GETMINMAXINFO && IsHandleCreated && m.LParam != IntPtr.Zero) {
            AdjustMinMaxForAutoHideTaskbar(m.LParam);
        }
    }

    void AdjustMinMaxForAutoHideTaskbar(IntPtr lParam) {
        try {
            IntPtr mon = MonitorFromWindow(Handle, MONITOR_DEFAULTTONEAREST);
            if (mon == IntPtr.Zero) return;
            var mi = new MONITORINFO { cbSize = Marshal.SizeOf(typeof(MONITORINFO)) };
            if (!GetMonitorInfo(mon, ref mi)) return;
            // Only adjust when the monitor has no docked taskbar reserving space (typical of auto-hide taskbar).
            if (mi.rcWork.Left != mi.rcMonitor.Left || mi.rcWork.Top != mi.rcMonitor.Top
                || mi.rcWork.Right != mi.rcMonitor.Right || mi.rcWork.Bottom != mi.rcMonitor.Bottom) {
                return;
            }
            int edges = DetectAutoHideEdges(mi.rcMonitor);
            if (edges == 0) return;
            var mmi = (MINMAXINFO)Marshal.PtrToStructure(lParam, typeof(MINMAXINFO));
            ApplyAutoHideGap(ref mmi, edges, AutoHideTaskbarGapPx);
            Marshal.StructureToPtr(mmi, lParam, false);
        } catch { }
    }

    static int DetectAutoHideEdges(RECT monitorRect) {
        int edges = 0;
        uint[] checkEdges = { ABE_LEFT, ABE_TOP, ABE_RIGHT, ABE_BOTTOM };
        int[] edgeBits = { EdgeLeft, EdgeTop, EdgeRight, EdgeBottom };
        for (int i = 0; i < checkEdges.Length; i++) {
            var abd = new APPBARDATA {
                cbSize = (uint)Marshal.SizeOf(typeof(APPBARDATA)),
                uEdge = checkEdges[i],
                rc = monitorRect
            };
            if (SHAppBarMessage(ABM_GETAUTOHIDEBAREX, ref abd) != UIntPtr.Zero) {
                edges |= edgeBits[i];
            }
        }
        if (edges != 0) return edges;

        // Fallback when Windows 11 secondary-monitor taskbar or shell state does not answer ABM_GETAUTOHIDEBAREX.
        var stateData = new APPBARDATA { cbSize = (uint)Marshal.SizeOf(typeof(APPBARDATA)) };
        bool autoHide = (SHAppBarMessage(ABM_GETSTATE, ref stateData).ToUInt64() & ABS_AUTOHIDE) != 0;
        uint edge = ABE_BOTTOM;
        if (autoHide) {
            var posData = new APPBARDATA { cbSize = (uint)Marshal.SizeOf(typeof(APPBARDATA)) };
            if (SHAppBarMessage(ABM_GETTASKBARPOS, ref posData) != UIntPtr.Zero && posData.uEdge <= ABE_BOTTOM) {
                edge = posData.uEdge;
            }
        } else if (!ReadExplorerAutoHideEdge(out edge)) {
            return 0;
        }
        return EdgeFlagFromAppBarEdge(edge);
    }

    static bool ReadExplorerAutoHideEdge(out uint edge) {
        edge = ABE_BOTTOM;
        try {
            byte[] settings = Registry.GetValue(
                @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3",
                "Settings",
                null) as byte[];
            if (settings == null || settings.Length < 13 || (settings[8] & 1) == 0) return false;
            if (settings[12] <= ABE_BOTTOM) edge = settings[12];
            return true;
        } catch {
            return false;
        }
    }

    internal static int EdgeFlagFromAppBarEdge(uint appBarEdge) {
        switch (appBarEdge) {
            case ABE_LEFT: return EdgeLeft;
            case ABE_TOP: return EdgeTop;
            case ABE_RIGHT: return EdgeRight;
            default: return EdgeBottom;
        }
    }

    internal static void ApplyAutoHideGap(ref MINMAXINFO mmi, int edges, int gapPx) {
        if (gapPx <= 0 || mmi.ptMaxSize.X <= 200 || mmi.ptMaxSize.Y <= 200) return;
        if ((edges & EdgeBottom) != 0) mmi.ptMaxSize.Y -= gapPx;
        if ((edges & EdgeRight) != 0) mmi.ptMaxSize.X -= gapPx;
        if ((edges & EdgeLeft) != 0) {
            mmi.ptMaxPosition.X += gapPx;
            mmi.ptMaxSize.X -= gapPx;
        }
        if ((edges & EdgeTop) != 0) {
            mmi.ptMaxPosition.Y += gapPx;
            mmi.ptMaxSize.Y -= gapPx;
        }
    }

    internal void ApplyTheme() {
        BackColor = Theme.Bg;
        ForeColor = Theme.Ink;
        if (loadingLabel != null) { loadingLabel.BackColor = Theme.Bg; loadingLabel.ForeColor = Theme.Muted; }
        if (webView != null) webView.DefaultBackgroundColor = Theme.Bg;
        if (IsHandleCreated) Theme.Title(Handle);
    }

    internal void SetStatusText(string text) {
        if (IsDisposed || loadingLabel == null || !loadingLabel.Visible) return;
        loadingLabel.Text = text;
    }

    internal async void NotifyRefresh() {
        if (background || !initialized || webView == null || webView.CoreWebView2 == null || IsDisposed) return;
        try { await webView.ExecuteScriptAsync("window.RemoteAiConsoleRefresh && window.RemoteAiConsoleRefresh();"); } catch { }
    }

    internal async void ShowToast(string text, bool bad = false) {
        if (background || !initialized || webView == null || webView.CoreWebView2 == null || IsDisposed || String.IsNullOrEmpty(text)) return;
        try {
            string js = "window.RemoteAiConsoleToast && window.RemoteAiConsoleToast(" + JsQuote(text) + "," + (bad ? "true" : "false") + ");";
            await webView.ExecuteScriptAsync(js);
        } catch { }
    }

    static bool IsConsoleUrl(string uri, string origin) {
        if (String.IsNullOrEmpty(uri) || String.IsNullOrEmpty(origin)) return false;
        string cleanOrigin = origin.TrimEnd('/');
        if (uri.StartsWith(cleanOrigin + "/console/", StringComparison.OrdinalIgnoreCase)) return true;
        if (String.Equals(uri, cleanOrigin + "/console", StringComparison.OrdinalIgnoreCase)) return true;
        return uri.StartsWith(cleanOrigin + "/console?", StringComparison.OrdinalIgnoreCase)
            || uri.StartsWith(cleanOrigin + "/console#", StringComparison.OrdinalIgnoreCase);
    }

    internal void ForceClose() {
        forceClose = true;
        trayTimer.Stop();
        visibilityRevision++;
        PersistWindowGeometry();
        try {
            if (webView != null) { webView.Dispose(); webView = null; }
        } catch { }
        try { Close(); } catch { }
    }

    internal async void NavigateTo(string origin, string ticket, string openId = "", string tab = "", string skin = "") {
        string cleanOrigin = (origin ?? "").TrimEnd('/');
        if (cleanOrigin.Length == 0 || forceClose || IsDisposed) return;
        if (webView == null) {
            if (String.IsNullOrEmpty(openId) && String.IsNullOrEmpty(tab)
                    && String.Equals(currentOrigin, cleanOrigin, StringComparison.OrdinalIgnoreCase))
                openId = restoreTerminal;
            restoreTerminal = "";
            CreateWebView();
        }

        // If already loaded on the desktop console of the same origin, jump directly in-place without reloading.
        // If WebView2 ever navigated away from /console/, force a reload back into /console/.
        if (initialized && webView != null && webView.CoreWebView2 != null
            && String.Equals(currentOrigin, cleanOrigin, StringComparison.OrdinalIgnoreCase)
            && IsConsoleUrl(webView.CoreWebView2.Source, cleanOrigin)) {
            if (!String.IsNullOrEmpty(openId) || !String.IsNullOrEmpty(tab)) {
                string js = "window.RemoteAiConsoleNavigate && window.RemoteAiConsoleNavigate(" + JsQuote(openId) + "," + JsQuote(tab) + ");";
                try { await webView.ExecuteScriptAsync(js); } catch { }
            }
            return;
        }

        var qs = new StringBuilder();
        if (!String.IsNullOrEmpty(openId)) qs.Append("open=").Append(Uri.EscapeDataString(openId));
        if (!String.IsNullOrEmpty(tab)) {
            if (qs.Length > 0) qs.Append('&');
            qs.Append("tab=").Append(Uri.EscapeDataString(tab));
        }
        if (!String.IsNullOrEmpty(skin)) {
            if (qs.Length > 0) qs.Append('&');
            qs.Append("skin=").Append(Uri.EscapeDataString(skin));
        }
        string query = qs.Length > 0 ? "?" + qs.ToString() : "";
        string targetUrl = cleanOrigin + "/console/" + query + (String.IsNullOrEmpty(ticket) ? "" : "#t=" + Uri.EscapeDataString(ticket));

        currentOrigin = cleanOrigin;
        pendingUrl = targetUrl;

        if (!initialized) {
            await EnsureInitializedAsync();
        }
        if (initialized && webView != null && webView.CoreWebView2 != null && !String.IsNullOrEmpty(pendingUrl)) {
            string url = pendingUrl;
            pendingUrl = "";
            try { webView.CoreWebView2.Navigate(url); } catch { }
        }
    }

    async Task EnsureInitializedAsync() {
        if (initialized || initializing || webView == null || IsDisposed) return;
        initializing = true;
        try {
            Directory.CreateDirectory(userDataDir);
            var env = await CoreWebView2Environment.CreateAsync(null, userDataDir);
            if (IsDisposed || webView == null) return;
            await webView.EnsureCoreWebView2Async(env);
            if (IsDisposed || webView == null || webView.CoreWebView2 == null) return;

            var view = webView;
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = Environment.GetEnvironmentVariable("REMOTECLI_DEVTOOLS") == "1";
            core.Settings.AreDefaultContextMenusEnabled = true;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsZoomControlEnabled = true;
            core.Settings.AreHostObjectsAllowed = false;

            // Inject declarative shell grants descriptor before page scripts execute.
            const string grantsInitScript =
                "window.RemoteCliShellDescriptor = Object.freeze({" +
                "platform:'windows',shellVersion:'2.0',bundleGeneration:'desktop-wv2'," +
                "grants:['native.storage','native.clipboard','native.file.pick','native.desktop.open','native.notifications']" +
                "});" +
                "if (!window.RemoteCliNative) { window.RemoteCliNative = {}; }" +
                "if (!window.RemoteCliNative.pagePainted) { window.RemoteCliNative.pagePainted = function(){ try { window.chrome.webview.postMessage('page-painted'); } catch(e){} }; }";
            try { await core.AddScriptToExecuteOnDocumentCreatedAsync(grantsInitScript); } catch { }

            // Keep the top-level DesktopConsole WebView2 locked to /console/ so links to /computer/, /files/,
            // or mobile / can never replace the desktop workspace with the phone UI.
            core.NavigationStarting += (s, args) => {
                string uri = args.Uri ?? "";
                if (String.IsNullOrEmpty(uri) || uri.Equals("about:blank", StringComparison.OrdinalIgnoreCase)) return;
                if (!String.IsNullOrEmpty(currentOrigin) && !IsConsoleUrl(uri, currentOrigin)) {
                    args.Cancel = true;
                    if (uri.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || uri.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) {
                        try { Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true }); } catch { }
                    }
                }
            };

            core.NavigationCompleted += (s, args) => PageReady(view);

            core.NewWindowRequested += (s, args) => {
                args.Handled = true;
                string uri = args.Uri ?? "";
                if (uri.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || uri.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) {
                    try { Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true }); } catch { }
                }
            };

            core.WebMessageReceived += (s, args) => {
                try {
                    string msg = args.TryGetWebMessageAsString() ?? "";
                    if (msg == "page-painted") {
                        BeginInvoke(new Action(() => PageReady(view)));
                    } else if (msg == "open-classic") BeginInvoke(new Action(openClassic));
                    else if (msg == "open-settings") BeginInvoke(new Action(openSettings));
                    else if (msg == "check-update") BeginInvoke(new Action(checkUpdate));
                    else if (msg == "pick-folder") BeginInvoke(new Action(pickFolder));
                    else if (msg.StartsWith("project-files:", StringComparison.Ordinal) && ProjectFiles != null
                            && IsConsoleUrl(args.Source, currentOrigin) && IsConsoleUrl(core.Source, currentOrigin)) {
                        ProjectFiles(currentOrigin, msg.Substring("project-files:".Length));
                    }
                    else if (msg == "open-installer") BeginInvoke(new Action(openInstaller));
                    else if (msg.StartsWith("skin:", StringComparison.Ordinal) && onSkinChanged != null) {
                        string skin = msg.Substring(5).Trim();
                        BeginInvoke(new Action(() => onSkinChanged(skin)));
                    }
                } catch { }
            };

            initialized = true;
            if (!String.IsNullOrEmpty(pendingUrl)) {
                string url = pendingUrl;
                pendingUrl = "";
                try { core.Navigate(url); } catch { }
            }
        } catch (Exception error) {
            if (!IsDisposed && loadingLabel != null) {
                loadingLabel.Text = "无法初始化 Edge WebView2 总控台：" + error.Message;
            }
        } finally {
            initializing = false;
        }
    }

    void PersistWindowGeometry() {
        if (saveBounds == null) return;
        try {
            Rectangle rect = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            if (rect.Width >= MinimumSize.Width && rect.Height >= MinimumSize.Height) saveBounds(rect, WindowState);
        } catch { }
    }

    static Size ScaledMinimumSize(Rectangle workArea, float dpiScale) {
        float s = Math.Max(1f, dpiScale);
        int minW = Math.Min((int)Math.Round(LogicalMinWidth * s), Math.Max(640, workArea.Width));
        int minH = Math.Min((int)Math.Round(LogicalMinHeight * s), Math.Max(480, workArea.Height));
        return new Size(minW, minH);
    }

    float MonitorDpiScale(Screen screen) {
        try {
            var center = new POINT {
                X = screen.WorkingArea.Left + screen.WorkingArea.Width / 2,
                Y = screen.WorkingArea.Top + screen.WorkingArea.Height / 2
            };
            IntPtr mon = MonitorFromPoint(center, 2); // MONITOR_DEFAULTTONEAREST
            uint dx, dy;
            if (mon != IntPtr.Zero && GetDpiForMonitor(mon, 0, out dx, out dy) == 0 && dx >= 96) {
                return dx / 96f;
            }
        } catch { }
        try {
            using (var g = CreateGraphics()) return Math.Max(1f, g.DpiX / 96f);
        } catch { }
        return 1f;
    }

    static bool IsOnAnyScreen(Rectangle rect) {
        foreach (Screen screen in Screen.AllScreens) {
            if (screen.WorkingArea.IntersectsWith(rect)) return true;
        }
        return false;
    }

    static string JsQuote(string value) {
        if (String.IsNullOrEmpty(value)) return "''";
        return "'" + value.Replace("\\", "\\\\").Replace("'", "\\'").Replace("\r", "").Replace("\n", "") + "'";
    }
}

}
