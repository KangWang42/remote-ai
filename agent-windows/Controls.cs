using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace RemoteCli {
/// The look of the windows: the skins of the phone app, and the small things drawn with them.
public static class Theme {
    // One row per skin of the phone app (web/terminal/skins.js, Kit.java in the app): background, panel, raised,
    // line, ink, muted, accent, on accent, good, busy, bad. A new installation starts with the skin the app starts with.
    public static readonly string[] Names = { "night", "slate", "pine", "dusk", "paper", "dawn", "pond", "pixel" }, Titles = { "夜航", "墨岩", "松林", "暮紫", "纸白 · 清爽", "晨光 · 暖黄纸感", "锦鲤池塘", "像素山谷" };
    static readonly int[][] Skins = {
        new[] { 0x1a1b26, 0x222436, 0x2c3048, 0x323756, 0xc0caf5, 0x8892b8, 0x7aa2f7, 0x10121c, 0x9ece6a, 0xe0af68, 0xf7768e },
        new[] { 0x17191e, 0x1f232a, 0x292e38, 0x333a47, 0xd7dae0, 0x8891a0, 0x61afef, 0x0f1216, 0x98c379, 0xe5c07b, 0xe06c75 },
        new[] { 0x1e2427, 0x262e32, 0x313b40, 0x3b474d, 0xd3c6aa, 0x8e9d92, 0xa7c080, 0x182019, 0xa7c080, 0xdbbc7f, 0xe67e80 },
        new[] { 0x1e1e2e, 0x262638, 0x313247, 0x3a3b54, 0xcdd6f4, 0x969ab5, 0xcba6f7, 0x181524, 0xa6e3a1, 0xf9e2af, 0xf38ba8 },
        new[] { 0xf2f3f7, 0xffffff, 0xeef0f5, 0xe2e6ee, 0x0e1116, 0x5b6270, 0x2f54eb, 0xffffff, 0x15803d, 0x9a5b00, 0xc0261a },
        new[] { 0xf3ede3, 0xfcf8f2, 0xeae1d3, 0xe0d5c4, 0x3e3956, 0x6f667a, 0x286983, 0xffffff, 0x357455, 0xa86914, 0xb44864 },
        new[] { 0x10191b, 0x192628, 0x243537, 0x2e4244, 0xe2ece9, 0xa4b7b6, 0xedbb83, 0x10191b, 0xa8c99a, 0xe7c58b, 0xf39188 },
        new[] { 0xf6eedc, 0xfffaf0, 0xede2cb, 0xb9a588, 0x37334a, 0x685e59, 0x136c70, 0xffffff, 0x326a40, 0x8a500b, 0xa63635 } };
    public static bool Pixel { get { return Skin == "pixel"; } }
    public const string Default = "paper";
    public static Color Bg, Side, Panel, Raised, Hover, Line, Ink, Muted, Faint, Accent, AccentOver, AccentDown, OnAccent, SolidInk, SolidOver, SolidDown, OnSolid, Good, Busy, Bad;
    public static bool Light;
    public static string Skin = "";
    static Theme() { Use(Default); }
    public static Color Mix(Color a, Color b, float t) { return Color.FromArgb((int)(a.R + (b.R - a.R) * t), (int)(a.G + (b.G - a.G) * t), (int)(a.B + (b.B - a.B) * t)); }
    /// Takes the skin with this name; a name that is not one of them gives the default.
    public static void Use(string name) {
        int at = Array.IndexOf(Names, name);
        if (at < 0) at = Array.IndexOf(Names, Default);
        Color[] c = Array.ConvertAll(Skins[at], value => Color.FromArgb(255, Color.FromArgb(value)));
        Skin = Names[at];
        Bg = c[0]; Panel = c[1]; Raised = c[2]; Line = c[3]; Ink = c[4]; Muted = c[5]; Accent = c[6]; OnAccent = c[7]; Good = c[8]; Busy = c[9]; Bad = c[10];
        Light = (Bg.R * 299 + Bg.G * 587 + Bg.B * 114) / 1000 > 150;
        Side = Mix(Bg, Panel, 0.55f); Hover = Mix(Raised, Ink, 0.08f); Faint = Mix(Muted, Bg, 0.42f);
        AccentOver = Mix(Accent, Light ? Color.Black : Color.White, Light ? 0.1f : 0.18f); AccentDown = Mix(Accent, Color.Black, 0.14f);
        // Calm high-contrast primary button fill (charcoal ink on light skins, soft crisp ink on dark skins) instead of loud blue.
        SolidInk = Light ? Mix(Ink, Bg, 0.06f) : Mix(Ink, Panel, 0.08f);
        SolidOver = Light ? Mix(SolidInk, Color.White, 0.12f) : Mix(SolidInk, Color.White, 0.14f);
        SolidDown = Light ? Mix(SolidInk, Color.Black, 0.12f) : Mix(SolidInk, Panel, 0.16f);
        OnSolid = Light ? Panel : Bg;
        if (Pixel) { SolidInk = Accent; SolidOver = AccentOver; SolidDown = AccentDown; OnSolid = OnAccent; }
    }
    // Controls are given their colours when they are made. To change the skin of a window that is open, the part of
    // the palette each control was given is noted once (under the default skin, whose colours all differ), and the
    // same part of the new palette is given to it. A colour that is no part of the palette, as the white under the
    // code a phone reads, stays.
    static Color[] Palette() { return new[] { Bg, Side, Panel, Raised, Line, Ink, Muted, Faint, Accent, OnAccent, Good, Busy, Bad }; }
    public static Dictionary<Control, int[]> Parts(Control root) {
        var found = new Dictionary<Control, int[]>();
        Color[] palette = Palette();
        Action<Control> note = null;
        note = control => {
            int back = Array.FindIndex(palette, 0, 6, c => c.ToArgb() == control.BackColor.ToArgb()), fore = Array.FindIndex(palette, c => c.ToArgb() == control.ForeColor.ToArgb());
            if (back >= 0 || fore >= 0) found[control] = new[] { back, fore };
            foreach (Control inner in control.Controls) note(inner);
        };
        note(root);
        return found;
    }
    public static void Paint(Dictionary<Control, int[]> parts) {
        Color[] palette = Palette();
        foreach (var part in parts) {
            if (part.Value[0] >= 0) part.Key.BackColor = palette[part.Value[0]];
            if (part.Value[1] >= 0) part.Key.ForeColor = palette[part.Value[1]];
            part.Key.Invalidate();
        }
        foreach (Control list in scrolled) if (list.IsHandleCreated) try { SetWindowTheme(list.Handle, Light ? "Explorer" : "DarkMode_Explorer", null); } catch { }
    }
    public const string Family = "Microsoft YaHei UI", Icons = "Segoe MDL2 Assets";
    // Glyphs of the icon typeface that ships with Windows 10 and 11.
    public const string IconLink = "", IconFolder = "", IconPulse = "", IconGear = "", IconCopy = "", IconRefresh = "",
        IconAdd = "", IconDelete = "", IconEdit = "", IconOpen = "", IconWifi = "", IconGlobe = "", IconServer = "",
        IconLock = "", IconDownload = "", IconCheck = "", IconPhone = "", IconPower = "", IconTerminal = "";

    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr window);
    public static Font Text(float size = 9f, bool bold = false) { return new Font(Family, size, bold ? FontStyle.Bold : FontStyle.Regular); }
    public static float Dpi(Graphics g) { return g.DpiX / 96f; }
    /// The monitor scale of this control (PerMonitorV2-aware; falls back to DeviceDpi before a handle exists).
    public static float Dpi(Control control) {
        if (control != null) {
            if (control.IsHandleCreated) {
                try { uint dpi = GetDpiForWindow(control.Handle); if (dpi >= 96) return dpi / 96f; } catch { }
            }
            if (control.DeviceDpi >= 96) return control.DeviceDpi / 96f;
        }
        return 1f;
    }
    public static void Smooth(Graphics g) {
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.CompositingQuality = CompositingQuality.HighQuality;
        g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
    }

    public static GraphicsPath Rounded(RectangleF r, float radius) {
        if (Pixel) radius = Math.Min(radius, 2);
        float d = Math.Max(0.1f, Math.Min(radius * 2, Math.Min(r.Width, r.Height)));
        var path = new GraphicsPath();
        path.AddArc(r.X, r.Y, d, d, 180, 90); path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90); path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
    public static void Fill(Graphics g, RectangleF r, float radius, Color fill, Color? edge = null, float edgeWidth = 1f) {
        using (var path = Rounded(r, radius)) {
            using (var brush = new SolidBrush(fill)) g.FillPath(brush, path);
            if (edge.HasValue) using (var pen = new Pen(edge.Value, edgeWidth)) g.DrawPath(pen, path);
        }
    }
    static Icon AppIcon(Size? preferred = null) {
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("remote-ai.ico")) {
            return preferred.HasValue ? new Icon(stream, preferred.Value) : new Icon(stream);
        }
    }
    public static Bitmap Mark(int size) {
        // System.Drawing on .NET Framework can draw a PNG-compressed ICO frame through its Win32 handle.
        using (var icon = AppIcon(new Size(128, 128)))
        using (var frame = Icon.FromHandle(icon.Handle))
        using (var bitmap = frame.ToBitmap())
            return new Bitmap(bitmap, size, size);
    }
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    public static Icon TrayIcon() { return AppIcon(SystemInformation.SmallIconSize); }
    /// Applies the shared multi-size icon to a Form, binding exact small (title bar) and big (taskbar / Alt+Tab) frames.
    public static void ApplyIcon(Form form) {
        if (form == null) return;
        Icon baseIcon = AppIcon(), smallIcon = AppIcon(SystemInformation.SmallIconSize), bigIcon = AppIcon(SystemInformation.IconSize);
        form.Icon = baseIcon;
        Action push = () => {
            if (!form.IsHandleCreated) return;
            SendMessage(form.Handle, 0x0080, IntPtr.Zero, smallIcon.Handle);
            SendMessage(form.Handle, 0x0080, (IntPtr)1, bigIcon.Handle);
        };
        form.HandleCreated += (s, e) => push();
        if (form.IsHandleCreated) push();
        form.Disposed += (s, e) => { baseIcon.Dispose(); smallIcon.Dispose(); bigIcon.Dispose(); };
    }
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
    [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)] static extern int SetWindowTheme(IntPtr window, string app, string ids);
    /// A title bar that goes with the skin where Windows offers one (10 version 2004 and later); older systems keep theirs.
    public static void Title(IntPtr window) {
        try { int dark = Light ? 0 : 1; DwmSetWindowAttribute(window, 20, ref dark, 4); int colour = Bg.R | Bg.G << 8 | Bg.B << 16; DwmSetWindowAttribute(window, 35, ref colour, 4); } catch { }
    }
    /// Scroll bars for a list that go with the skin.
    static readonly List<Control> scrolled = new List<Control>();
    public static void Scroll(Control control) { scrolled.Add(control); control.HandleCreated += (s, e) => { try { SetWindowTheme(control.Handle, Light ? "Explorer" : "DarkMode_Explorer", null); } catch { } }; }
    /// A menu in the look of the windows: what is chosen has a mark, and a note may stand at the right of an entry.
    public static ContextMenuStrip Menu() { return new ContextMenuStrip { Renderer = new MenuLook(), ShowImageMargin = false, ShowCheckMargin = true, Font = Text(9.2f), BackColor = Panel, ForeColor = Ink, Padding = new Padding(4, 6, 4, 6) }; }
    sealed class MenuLook : ToolStripProfessionalRenderer {
        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e) { using (var back = new SolidBrush(Panel)) e.Graphics.FillRectangle(back, e.AffectedBounds); }
        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e) { using (var pen = new Pen(Mix(Line, Panel, 0.25f))) e.Graphics.DrawRectangle(pen, 0, 0, e.ToolStrip.Width - 1, e.ToolStrip.Height - 1); }
        protected override void OnRenderImageMargin(ToolStripRenderEventArgs e) { }
        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e) {
            if (!e.Item.Selected || !e.Item.Enabled) return;
            Smooth(e.Graphics);
            float k = e.ToolStrip != null ? Dpi(e.ToolStrip) : Dpi(e.Graphics);
            Fill(e.Graphics, new RectangleF(4 * k, 2 * k, e.Item.Width - 8 * k, e.Item.Height - 4 * k), 8f * k, Raised);
        }
        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e) {
            // The note at the right (how long a relay took to answer) is quieter than the name; a heading is quieter still.
            e.TextColor = !e.Item.Enabled ? Faint : e.Text != e.Item.Text ? Muted : Ink;
            base.OnRenderItemText(e);
        }
        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e) { using (var pen = new Pen(Line)) e.Graphics.DrawLine(pen, 10, e.Item.Height / 2, e.Item.Width - 10, e.Item.Height / 2); }
        protected override void OnRenderArrow(ToolStripArrowRenderEventArgs e) { e.ArrowColor = Muted; base.OnRenderArrow(e); }
        protected override void OnRenderItemCheck(ToolStripItemImageRenderEventArgs e) {
            Smooth(e.Graphics);
            float k = e.ToolStrip != null ? Dpi(e.ToolStrip) : Dpi(e.Graphics), x = e.ImageRectangle.X + e.ImageRectangle.Width / 2f, y = e.Item.Height / 2f;
            using (var pen = new Pen(Accent, 1.8f * k) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                e.Graphics.DrawLines(pen, new[] { new PointF(x - 4 * k, y), new PointF(x - 1 * k, y + 3 * k), new PointF(x + 5 * k, y - 4 * k) });
        }
    }

    public static Button Button(string text, bool primary = false) { return new RoundButton { Text = text, Kind = primary ? ButtonKind.Primary : ButtonKind.Normal }; }
    public static Label Label(string text, Color color, Color back, float size = 0, bool bold = false) {
        var label = new Label { Text = text, ForeColor = color, BackColor = back, AutoEllipsis = true, UseMnemonic = false };
        if (size > 0 || bold) label.Font = Text(size > 0 ? size : 9f, bold);
        return label;
    }
}

public enum ButtonKind { Normal, Primary, Ghost, Danger }

/// A button with rounded corners, an optional icon before its text, and the four looks used in the windows.
public sealed class RoundButton : Button {
    public ButtonKind Kind = ButtonKind.Normal;
    public string Glyph = "";
    bool over, down;
    public RoundButton() {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        FlatStyle = FlatStyle.Flat; FlatAppearance.BorderSize = 0; Cursor = Cursors.Hand; UseVisualStyleBackColor = false; BackColor = Theme.Bg; ForeColor = Theme.Ink;
    }
    protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { over = down = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { down = true; Invalidate(); base.OnMouseDown(e); }
    protected override void OnMouseUp(MouseEventArgs e) { down = false; Invalidate(); base.OnMouseUp(e); }
    protected override void OnEnabledChanged(EventArgs e) { Invalidate(); base.OnEnabledChanged(e); }
    protected override void OnTextChanged(EventArgs e) { Invalidate(); base.OnTextChanged(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) g.FillRectangle(back, ClientRectangle);
        Color fill, ink, edge;
        switch (Kind) {
            case ButtonKind.Primary: fill = down ? Theme.SolidDown : over ? Theme.SolidOver : Theme.SolidInk; ink = Theme.OnSolid; edge = fill; break;
            case ButtonKind.Ghost: fill = down ? Theme.Line : over ? Theme.Raised : (Parent == null ? Theme.Bg : Parent.BackColor); ink = over ? Theme.Ink : Theme.Muted; edge = fill; break;
            case ButtonKind.Danger: fill = down ? Theme.Mix(Theme.Panel, Theme.Bad, 0.24f) : over ? Theme.Mix(Theme.Panel, Theme.Bad, 0.14f) : Theme.Mix(Theme.Panel, Theme.Bad, 0.08f); ink = Theme.Bad; edge = over ? Theme.Bad : Theme.Mix(Theme.Line, Theme.Bad, 0.28f); break;
            default: fill = down ? Theme.Raised : over ? Theme.Mix(Theme.Panel, Theme.Raised, 0.65f) : Theme.Panel; ink = Theme.Ink; edge = over ? Theme.Mix(Theme.Line, Theme.Ink, 0.18f) : Theme.Line; break;
        }
        if (!Enabled) { ink = Theme.Faint; if (Kind == ButtonKind.Primary) { fill = Theme.Raised; edge = Theme.Line; } }
        float depth = Theme.Pixel && Kind != ButtonKind.Ghost ? 2 * k : 0;
        if (depth > 0) {
            if (!down) Theme.Fill(g, new RectangleF(1, 1 + depth, Width - 2, Height - 2 - depth), 2, Theme.Mix(edge, Theme.Ink, .32f));
            else g.TranslateTransform(0, depth);
        }
        Theme.Fill(g, new RectangleF(1f, 1f, Width - 2f, Height - 2f - depth), 10f * k, fill, edge, 1f);
        if (Focused && ShowFocusCues) using (var ring = new Pen(Theme.Accent, 1.4f * k)) using (var path = Theme.Rounded(new RectangleF(1.5f, 1.5f, Width - 3, Height - 3 - depth), 7f * k)) g.DrawPath(ring, path);
        if (depth > 0) g.TranslateTransform(0, -depth / 2);
        using (var brush = new SolidBrush(ink)) using (var icon = new Font(Theme.Icons, Font.Size * (10f / 9f))) {
            SizeF text = g.MeasureString(Text, Font), glyph = Glyph.Length > 0 ? g.MeasureString(Glyph, icon) : SizeF.Empty;
            float gap = Glyph.Length > 0 && Text.Length > 0 ? 3 * k : 0, total = text.Width + glyph.Width + gap, x = (Width - total) / 2;
            if (Glyph.Length > 0) { g.DrawString(Glyph, icon, brush, x, (Height - glyph.Height) / 2 + 1 * k); x += glyph.Width + gap; }
            g.DrawString(Text, Font, brush, x, (Height - text.Height) / 2);
        }
    }
}

/// A rounded panel that groups related controls.
public sealed class Card : Panel {
    public Color? Fill;         // a colour of its own; without one it has the panel's
    public Card() { BackColor = Theme.Panel; DoubleBuffered = true; }
    protected override void OnPaint(PaintEventArgs e) {
        Theme.Smooth(e.Graphics);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) e.Graphics.FillRectangle(back, ClientRectangle);
        Theme.Fill(e.Graphics, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 14f * Theme.Dpi(this), Fill ?? Theme.Panel, Theme.Line, 1f);
    }
}

/// A text box on a rounded dark field.
public sealed class Field : Panel {
    public readonly TextBox Box = new TextBox { BorderStyle = BorderStyle.None, BackColor = Theme.Bg, ForeColor = Theme.Ink };
    bool arranging;
    public Field() {
        BackColor = Theme.Panel; DoubleBuffered = true; Controls.Add(Box);
        Box.GotFocus += (s, e) => Invalidate(); Box.LostFocus += (s, e) => Invalidate();
        Box.LocationChanged += (s, e) => Arrange(); Box.SizeChanged += (s, e) => Arrange(); Box.FontChanged += (s, e) => Arrange();
        Click += (s, e) => Box.Focus();
    }
    void Arrange() {
        if (arranging || Box == null) return;
        arranging = true;
        try {
            int inset = Math.Max((int)Math.Round(8 * Theme.Dpi(this)), Height / 3);
            int h = Math.Min(Math.Max(1, Height - 2), Box.PreferredHeight);
            Box.SetBounds(inset, Math.Max(0, (Height - h) / 2), Math.Max(10, Width - inset * 2), h);
        } finally { arranging = false; }
    }
    // Scaling the window for the screen also moves the box; it is centred again afterwards.
    protected override void ScaleControl(SizeF factor, BoundsSpecified specified) { base.ScaleControl(factor, specified); Arrange(); }
    protected override void OnLayout(LayoutEventArgs e) { base.OnLayout(e); Arrange(); }
    protected override void OnSizeChanged(EventArgs e) { base.OnSizeChanged(e); Arrange(); }
    protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Arrange(); }
    protected override void OnPaint(PaintEventArgs e) {
        Theme.Smooth(e.Graphics);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) e.Graphics.FillRectangle(back, ClientRectangle);
        Theme.Fill(e.Graphics, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 10f * Theme.Dpi(this), Theme.Bg, Box.Focused && !Box.ReadOnly ? Theme.SolidInk : Theme.Line, 1f);
    }
}

/// One of several choices: a title, a line of explanation, and a mark when it is the chosen one. (Used by the installer.)
public sealed class Option : Control {
    public string Title = "", About = "";
    bool chosen, hover;
    public event EventHandler Chosen;
    public bool Checked { get { return chosen; } set { if (chosen == value) return; chosen = value; Invalidate(); } }
    public Option() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Selectable, true); BackColor = Theme.Panel; Cursor = Cursors.Hand; TabStop = true; }
    void Pick() { if (chosen) return; if (Chosen != null) Chosen(this, EventArgs.Empty); }
    protected override void OnClick(EventArgs e) { Focus(); Pick(); base.OnClick(e); }
    protected override void OnKeyDown(KeyEventArgs e) { if (e.KeyCode == Keys.Space || e.KeyCode == Keys.Enter) Pick(); base.OnKeyDown(e); }
    protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        Theme.Fill(g, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 10f * k, chosen ? Theme.Raised : hover ? Theme.Mix(Theme.Panel, Theme.Raised, 0.5f) : Theme.Panel, chosen ? Theme.SolidInk : Theme.Line, chosen ? 1.5f : 1f);
        float ring = 16 * k, x = 14 * k, y = (Height - ring) / 2;
        using (var pen = new Pen(chosen ? Theme.SolidInk : Theme.Muted, 1.6f * k)) g.DrawEllipse(pen, x, y, ring, ring);
        if (chosen) using (var dot = new SolidBrush(Theme.SolidInk)) g.FillEllipse(dot, x + 4 * k, y + 4 * k, ring - 8 * k, ring - 8 * k);
        float left = x + ring + 12 * k;
        using (var bold = new Font(Font, FontStyle.Bold)) using (var ink = new SolidBrush(Theme.Ink)) using (var muted = new SolidBrush(Theme.Muted))
        using (var format = new StringFormat { Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap }) {
            float line = bold.GetHeight(g), top = (Height - line * 2 - 2 * k) / 2;
            g.DrawString(Title, bold, ink, new RectangleF(left, top, Width - left - 8 * k, line), format);
            g.DrawString(About, Font, muted, new RectangleF(left, top + line + 2 * k, Width - left - 8 * k, line), format);
        }
    }
}

/// An on/off switch.
public sealed class Switch : Control {
    bool on, over;
    public event EventHandler Changed;
    public bool On { get { return on; } set { if (on == value) return; on = value; Invalidate(); } }
    public Switch() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Selectable, true); Cursor = Cursors.Hand; TabStop = true; BackColor = Theme.Panel; }
    void Flip() { on = !on; Invalidate(); if (Changed != null) Changed(this, EventArgs.Empty); }
    protected override void OnClick(EventArgs e) { Focus(); Flip(); base.OnClick(e); }
    protected override void OnKeyDown(KeyEventArgs e) { if (e.KeyCode == Keys.Space) Flip(); base.OnKeyDown(e); }
    protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { over = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
    protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) g.FillRectangle(back, ClientRectangle);
        float h = Math.Min(Height - 2, Width / 1.9f), y = (Height - h) / 2, knob = h - 6 * Theme.Dpi(this) * 0.8f;
        Theme.Fill(g, new RectangleF(1, y, Width - 2, h), h / 2, on ? (over ? Theme.SolidOver : Theme.SolidInk) : (over ? Theme.Hover : Theme.Raised), on ? (Color?)null : Theme.Line);
        float pad = (h - knob) / 2, x = on ? Width - 1 - pad - knob : 1 + pad;
        using (var brush = new SolidBrush(on ? Theme.OnSolid : Theme.Muted)) g.FillEllipse(brush, x, y + pad, knob, knob);
        if (Focused && ShowFocusCues) using (var ring = new Pen(Theme.Ink, 1f)) using (var path = Theme.Rounded(new RectangleF(0.5f, y - 0.5f, Width - 1, h + 1), h / 2)) g.DrawPath(ring, path);
    }
}

/// A row of choices of which one is chosen.
public sealed class Segmented : Control {
    public string[] Items = new string[0];
    int chosen, over = -1;
    public event EventHandler Changed;
    public int Chosen { get { return chosen; } set { if (chosen == value) return; chosen = value; Invalidate(); } }
    public Segmented() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Selectable, true); Cursor = Cursors.Hand; TabStop = true; BackColor = Theme.Panel; }
    int At(int x) { return Items.Length == 0 ? -1 : Math.Max(0, Math.Min(Items.Length - 1, x * Items.Length / Math.Max(1, Width))); }
    void Pick(int index) { if (index < 0 || index == chosen) return; chosen = index; Invalidate(); if (Changed != null) Changed(this, EventArgs.Empty); }
    /// As a click on that part would do.
    public void Choose(int index) { Pick(index); }
    protected override void OnMouseMove(MouseEventArgs e) { int at = At(e.X); if (at != over) { over = at; Invalidate(); } base.OnMouseMove(e); }
    protected override void OnMouseLeave(EventArgs e) { over = -1; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { Focus(); Pick(At(e.X)); base.OnMouseDown(e); }
    protected override bool IsInputKey(Keys key) { return key == Keys.Left || key == Keys.Right || base.IsInputKey(key); }
    protected override void OnKeyDown(KeyEventArgs e) { if (e.KeyCode == Keys.Left) Pick(Math.Max(0, chosen - 1)); else if (e.KeyCode == Keys.Right) Pick(Math.Min(Items.Length - 1, chosen + 1)); base.OnKeyDown(e); }
    protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
    protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) g.FillRectangle(back, ClientRectangle);
        Theme.Fill(g, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 10f * k, Theme.Raised, Focused && ShowFocusCues ? Theme.Muted : Theme.Line, 1f);
        if (Items.Length == 0) return;
        float each = (Width - 6 * k) / Items.Length;
        using (var bold = new Font(Font, FontStyle.Bold)) using (var format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center, FormatFlags = StringFormatFlags.NoWrap })
            for (int i = 0; i < Items.Length; i++) {
                var cell = new RectangleF(3 * k + i * each + 1, 3 * k + 1, each - 2, Height - 6 * k - 2);
                if (i == chosen) Theme.Fill(g, cell, 8f * k, Theme.Panel, Theme.Line, 1f);
                else if (i == over) Theme.Fill(g, cell, 8f * k, Theme.Mix(Theme.Raised, Theme.Panel, 0.5f));
                using (var brush = new SolidBrush(i == chosen ? Theme.Ink : Theme.Muted)) g.DrawString(Items[i], i == chosen ? bold : Font, brush, cell, format);
            }
    }
}

/// An entry of the side bar: an icon, a name, and a small count when there is something to show.
public sealed class NavItem : Control {
    public string Glyph = "", Title = "", Badge = "";
    bool chosen, over;
    public bool Chosen { get { return chosen; } set { if (chosen == value) return; chosen = value; Invalidate(); } }
    public NavItem() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Selectable, true); Cursor = Cursors.Hand; TabStop = true; BackColor = Theme.Side; }
    public void SetBadge(string text) { if (Badge == text) return; Badge = text; Invalidate(); }
    protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { over = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnKeyDown(KeyEventArgs e) { if (e.KeyCode == Keys.Space || e.KeyCode == Keys.Enter) OnClick(EventArgs.Empty); base.OnKeyDown(e); }
    protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
    protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        using (var back = new SolidBrush(Theme.Side)) g.FillRectangle(back, ClientRectangle);
        if (chosen || over || (Focused && ShowFocusCues)) Theme.Fill(g, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 10f * k, chosen ? Theme.Panel : Theme.Mix(Theme.Side, Theme.Panel, 0.55f), chosen ? Theme.Line : (Focused && ShowFocusCues ? Theme.Muted : (Color?)null), 1f);
        if (chosen) Theme.Fill(g, new RectangleF(2f, Height * 0.28f, 3 * k, Height * 0.44f), 1.5f * k, Theme.SolidInk);
        using (var icon = new Font(Theme.Icons, Font.Size * (11.5f / 9f))) using (var bold = new Font(Font, chosen ? FontStyle.Bold : FontStyle.Regular))
        using (var ink = new SolidBrush(chosen ? Theme.Ink : Theme.Muted)) using (var accent = new SolidBrush(chosen ? Theme.Ink : Theme.Muted))
        using (var format = new StringFormat { LineAlignment = StringAlignment.Center, FormatFlags = StringFormatFlags.NoWrap }) {
            g.DrawString(Glyph, icon, accent, new RectangleF(13 * k, 1 * k, 30 * k, Height), format);
            g.DrawString(Title, bold, ink, new RectangleF(44 * k, 0, Width - 44 * k, Height), format);
            if (Badge.Length > 0) {
                SizeF size = g.MeasureString(Badge, Font);
                var pill = new RectangleF(Width - size.Width - 22 * k, (Height - size.Height - 2 * k) / 2, size.Width + 10 * k, size.Height + 2 * k);
                Theme.Fill(g, pill, pill.Height / 2, Theme.Raised);
                using (var brush = new SolidBrush(Theme.Ink)) g.DrawString(Badge, Font, brush, pill.X + 5 * k, pill.Y + 1 * k);
            }
        }
    }
}

/// A coloured dot followed by a line of text: the state of something at a glance.
public sealed class StatusLine : Control {
    Color dot = Theme.Busy; string line = "";
    public StatusLine() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true); BackColor = Theme.Bg; }
    public void Set(string text, Color colour) { if (text == line && colour == dot) return; line = text; dot = colour; Invalidate(); }
    public string Line { get { return line; } }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this), size = 8 * k;
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) g.FillRectangle(back, ClientRectangle);
        using (var halo = new SolidBrush(Color.FromArgb(50, dot))) g.FillEllipse(halo, 1 * k, (Height - size) / 2 - 3 * k, size + 6 * k, size + 6 * k);
        using (var brush = new SolidBrush(dot)) g.FillEllipse(brush, 4 * k, (Height - size) / 2, size, size);
        using (var brush = new SolidBrush(Theme.Ink)) using (var format = new StringFormat { LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap })
            g.DrawString(line, Font, brush, new RectangleF(22 * k, 0, Width - 22 * k, Height), format);
    }
}

/// One row of a RowList.
public sealed class Row { public string Glyph = "", Title = "", About = "", Tag = ""; public Color TagColour = Theme.Muted; public object Value; }

/// A list of rows with an icon, a title, a second line and an optional tag at the right; a hint is shown while it is empty.
public sealed class RowList : ListBox {
    public string EmptyTitle = "", EmptyAbout = "";
    public readonly List<Row> Rows = new List<Row>();
    public RowList() {
        DrawMode = DrawMode.OwnerDrawFixed; BorderStyle = BorderStyle.None; IntegralHeight = false; BackColor = Theme.Panel; ForeColor = Theme.Ink; ItemHeight = 54;
        SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        Theme.Scroll(this);
    }
    public void Show(IEnumerable<Row> rows) {
        int keep = SelectedIndex;
        BeginUpdate(); Rows.Clear(); Rows.AddRange(rows); Items.Clear(); foreach (var row in Rows) Items.Add(row.Title); EndUpdate();
        if (keep >= 0 && keep < Items.Count) SelectedIndex = keep;
        Invalidate();
    }
    public Row Selected { get { return SelectedIndex >= 0 && SelectedIndex < Rows.Count ? Rows[SelectedIndex] : null; } }
    protected override void OnDrawItem(DrawItemEventArgs e) {
        if (e.Index < 0 || e.Index >= Rows.Count) return;
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        Row row = Rows[e.Index];
        bool chosen = (e.State & DrawItemState.Selected) != 0;
        using (var back = new SolidBrush(Theme.Panel)) g.FillRectangle(back, e.Bounds);
        var inner = new RectangleF(e.Bounds.X + 2 * k, e.Bounds.Y + 2 * k, e.Bounds.Width - 4 * k, e.Bounds.Height - 4 * k);
        if (chosen) Theme.Fill(g, inner, 9f * k, Theme.Raised, Theme.Line);
        var tile = new RectangleF(inner.X + 8 * k, inner.Y + (inner.Height - 34 * k) / 2, 34 * k, 34 * k);
        Theme.Fill(g, tile, 9f * k, chosen ? Theme.Hover : Theme.Bg);
        using (var icon = new Font(Theme.Icons, Font.Size * (12f / 9f))) using (var accent = new SolidBrush(Theme.Ink)) using (var centre = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            g.DrawString(row.Glyph, icon, accent, new RectangleF(tile.X, tile.Y + 1 * k, tile.Width, tile.Height), centre);
        float left = tile.Right + 12 * k, right = inner.Right - 10 * k;
        if (row.Tag.Length > 0) {
            SizeF size = g.MeasureString(row.Tag, Font);
            var pill = new RectangleF(right - size.Width - 14 * k, inner.Y + (inner.Height - size.Height - 4 * k) / 2, size.Width + 14 * k, size.Height + 4 * k);
            Theme.Fill(g, pill, pill.Height / 2, Color.FromArgb(36, row.TagColour));
            using (var brush = new SolidBrush(row.TagColour)) g.DrawString(row.Tag, Font, brush, pill.X + 7 * k, pill.Y + 2 * k);
            right = pill.X - 8 * k;
        }
        using (var bold = new Font(Font, FontStyle.Bold)) using (var ink = new SolidBrush(Theme.Ink)) using (var muted = new SolidBrush(Theme.Muted))
        using (var one = new StringFormat { Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap }) using (var path = new StringFormat { Trimming = StringTrimming.EllipsisPath, FormatFlags = StringFormatFlags.NoWrap }) {
            float line = bold.GetHeight(g), top = inner.Y + (inner.Height - line * 2 - 2 * k) / 2;
            g.DrawString(row.Title, bold, ink, new RectangleF(left, top, right - left, line), one);
            g.DrawString(row.About, Font, muted, new RectangleF(left, top + line + 2 * k, right - left, line), path);
        }
    }
    const int Paint = 0x000F, EraseBackground = 0x0014;
    protected override void WndProc(ref Message m) {
        base.WndProc(ref m);
        // An empty list says what belongs in it.
        if (m.Msg == Paint && Items.Count == 0 && EmptyTitle.Length > 0) using (var g = CreateGraphics()) {
            Theme.Smooth(g);
            using (var back = new SolidBrush(Theme.Panel)) g.FillRectangle(back, ClientRectangle);
            using (var bold = new Font(Font.FontFamily, Font.Size * (10.5f / 9f), FontStyle.Bold)) using (var ink = new SolidBrush(Theme.Ink)) using (var muted = new SolidBrush(Theme.Muted))
            using (var centre = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center }) {
                float mid = Height / 2f, line = bold.GetHeight(g);
                g.DrawString(EmptyTitle, bold, ink, new RectangleF(0, mid - line * 1.5f, Width, line * 1.4f), centre);
                g.DrawString(EmptyAbout, Font, muted, new RectangleF(Width * 0.1f, mid, Width * 0.8f, line * 2.6f), centre);
            }
        }
    }
}

/// A choice shown as a field: what is chosen, a note at its right (how fast, which kind) and an arrow. A press asks
/// for the list, which the window shows as a menu under it.
public sealed class Picker : Control {
    string title = "", note = "";
    int tone;       // of the note: 0 quiet, 1 good, 2 bad
    bool over;
    public event EventHandler Opening;
    public string Title { get { return title; } }
    public string Note { get { return note; } }
    public void Set(string chosen, string beside = "", int kind = 0) { if (chosen == title && beside == note && kind == tone) return; title = chosen; note = beside; tone = kind; Invalidate(); }
    public Picker() { SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Selectable, true); Cursor = Cursors.Hand; TabStop = true; BackColor = Theme.Panel; }
    /// As a press on it would do.
    public void Open() { if (Opening != null) Opening(this, EventArgs.Empty); }
    protected override void OnClick(EventArgs e) { Focus(); Open(); base.OnClick(e); }
    protected override void OnKeyDown(KeyEventArgs e) { if (e.KeyCode == Keys.Space || e.KeyCode == Keys.Enter || e.KeyCode == Keys.Down) { e.Handled = true; Open(); } base.OnKeyDown(e); }
    protected override bool IsInputKey(Keys key) { return key == Keys.Down || base.IsInputKey(key); }
    protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { over = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
    protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics; Theme.Smooth(g);
        float k = Theme.Dpi(this);
        using (var back = new SolidBrush(Parent == null ? Theme.Bg : Parent.BackColor)) g.FillRectangle(back, ClientRectangle);
        Theme.Fill(g, new RectangleF(1f, 1f, Width - 2f, Height - 2f), 10f * k, over ? Theme.Mix(Theme.Panel, Theme.Raised, 0.65f) : Theme.Panel, Focused && ShowFocusCues ? Theme.Accent : over ? Theme.Mix(Theme.Line, Theme.Ink, 0.18f) : Theme.Line, 1f);
        using (var bold = new Font(Font, FontStyle.Bold)) using (var arrow = new Font(Theme.Icons, Font.Size * (8f / 9f))) using (var ink = new SolidBrush(Theme.Ink)) using (var muted = new SolidBrush(Theme.Muted))
        using (var beside = new SolidBrush(tone == 1 ? Theme.Good : tone == 2 ? Theme.Bad : Theme.Muted))
        using (var left = new StringFormat { LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap })
        using (var right = new StringFormat { LineAlignment = StringAlignment.Center, Alignment = StringAlignment.Far, FormatFlags = StringFormatFlags.NoWrap }) {
            float end = Width - 30 * k, taken = note.Length > 0 ? g.MeasureString(note, Font).Width + 8 * k : 0;
            g.DrawString("\uE70D", arrow, muted, new RectangleF(Width - 30 * k, 1 * k, 24 * k, Height), right);
            if (note.Length > 0) g.DrawString(note, Font, beside, new RectangleF(end - taken, 0, taken, Height), right);
            g.DrawString(title, bold, ink, new RectangleF(12 * k, 0, end - taken - 14 * k, Height), left);
        }
    }
}

/// A title, a line of explanation and a control at the right: one setting.
public sealed class SettingRow : Panel {
    readonly Control side; readonly Label name, text;
    bool arranging;
    /// What the setting is for, at length: shown where the pointer rests on its words.
    public void Tip(ToolTip tips, string words) { foreach (Control over in new Control[] { this, name, text }) tips.SetToolTip(over, words); }
    /// The line under the title says how the setting stands, where that changes: in the colour of what it says.
    public void Say(string about, Color colour) { if (text.Text != about) text.Text = about; if (text.ForeColor != colour) text.ForeColor = colour; }
    public SettingRow(string title, string about, Control control, int controlWidth, int controlHeight) {
        SuspendLayout();
        BackColor = Theme.Panel; Height = 53; side = control;
        // The words end short of the control, which sits at the right edge of a row 648 wide: beside a switch there is room for a longer line.
        int room = 600 - controlWidth;
        name = Theme.Label(title, Theme.Ink, Theme.Panel, 9.5f, true); name.SetBounds(18, 3, Math.Min(360, room), 20);
        text = Theme.Label(about, Theme.Muted, Theme.Panel, 8.5f); text.SetBounds(18, 22, Math.Min(controlWidth <= 60 ? 540 : 370, room), 18);
        Controls.Add(name); Controls.Add(text);
        name.LocationChanged += (s, e) => Arrange(); name.SizeChanged += (s, e) => Arrange(); name.FontChanged += (s, e) => Arrange();
        text.LocationChanged += (s, e) => Arrange(); text.SizeChanged += (s, e) => Arrange(); text.FontChanged += (s, e) => Arrange();
        if (control != null) {
            control.SetBounds(0, 0, controlWidth, controlHeight);
            Controls.Add(control);
            control.BringToFront();
            control.LocationChanged += (s, e) => Arrange();
            control.SizeChanged += (s, e) => Arrange();
        }
        ResumeLayout(false);
    }
    void Arrange() {
        if (arranging || name == null || text == null) return;
        arranging = true;
        try {
            float k = Theme.Dpi(this);
            int pad = (int)Math.Round(18 * k);
            if (side != null) {
                var wanted = new Point(Math.Max(pad, Width - side.Width - pad), Math.Max(0, (Height - side.Height) / 2));
                if (side.Location != wanted) side.Location = wanted;
            }
            int gap = (int)Math.Round(12 * k);
            int textWidth = Math.Max(40, (side != null ? side.Left - pad - gap : Width - pad * 2));
            int availH = Math.Max(2, Height - 2);
            int nameH = Math.Max(1, Math.Min(availH, name.PreferredHeight));
            int textH = Math.Max(1, Math.Min(Math.Max(1, availH - nameH), text.PreferredHeight));
            int top = Math.Max(1, (Height - nameH - textH) / 2);
            if (name.Left != pad || name.Top != top || name.Width != textWidth || name.Height != nameH)
                name.SetBounds(pad, top, textWidth, nameH);
            int textTop = Math.Min(Height - textH - 1, top + nameH);
            if (text.Left != pad || text.Top != textTop || text.Width != textWidth || text.Height != textH)
                text.SetBounds(pad, textTop, textWidth, textH);
        } finally { arranging = false; }
    }
    // The control keeps to the right edge, also after the window was scaled for the screen.
    protected override void ScaleControl(SizeF factor, BoundsSpecified specified) { base.ScaleControl(factor, specified); Arrange(); }
    protected override void OnLayout(LayoutEventArgs e) { base.OnLayout(e); Arrange(); }
    protected override void OnSizeChanged(EventArgs e) { base.OnSizeChanged(e); Arrange(); }
    protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Arrange(); }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        float pad = 18 * Theme.Dpi(this);
        using (var pen = new Pen(Theme.Line)) e.Graphics.DrawLine(pen, pad, Height - 1, Width - pad, Height - 1);
    }
}
}
