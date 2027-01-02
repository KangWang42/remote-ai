package io.github.kangwang42.remotecli;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognizerIntent;
import android.text.InputType;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.DecelerateInterpolator;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Moves between the app's screens: its four lists over every computer, each under its tab at the foot (Tabs: 任务 and
 * 项目 are Workbench's, 协作 and 我的 are AppPages'), adding a computer by scanning its code or typing its address,
 * and the pages served by the program on one computer, shown full screen. Those pages draw the same four tabs at
 * their foot, and a press on one there leads to the app's list of that name (Bridge.appPage).
 */
public final class MainActivity extends Activity {
    private static final int SPEECH = 4103, CAMERA = 4104, NOTIFY = 4105;
    /** Colours the system bars and picks dark or light icons on them, so they stay readable on any skin. */
    private void bars(int shade) {
        boolean light = Kit.light(shade);
        getWindow().setStatusBarColor(shade); getWindow().setNavigationBarColor(shade);
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(light ? decor.getSystemUiVisibility() | flags : decor.getSystemUiVisibility() & ~flags);
        if (kit != null && shade == kit.BG) root.setBackground(kit.canvasBackground());
        else root.setBackgroundColor(shade);
    }
    /** Resolves "auto" against Android's night mode into the concrete light or dark palette name. */
    private String resolveSkin(String chosen) {
        if (!"auto".equals(chosen)) return chosen == null || chosen.isEmpty() ? "paper" : chosen;
        boolean night = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        return night ? "night" : "paper";
    }
    /** The app's own screens use the app's skin, whatever the page shown last looked like. */
    private void repaint() { kit.palette(Kit.shade(resolveSkin(prefs.getString("look-skin", "paper")))); }
    /** The look: one skin for the app (workbench and lists), and for the terminal either the same or one of its own. */
    void look() {
        final String app = prefs.getString("look-skin", "paper"), terminal = prefs.getString("look-termskin", "");
        String appShown = "auto".equals(app) ? "跟随系统" : Kit.title(app);
        String termShown = terminal.isEmpty() ? "跟随 App" : "auto".equals(terminal) ? "跟随系统" : Kit.title(terminal);
        kit.sheet("外观", "对所有电脑生效。", new String[]{"App 外观", "终端外观"},
            new String[]{"工作台和列表 · 当前：" + appShown, "当前：" + termShown}, -1, which -> {
            final boolean own = which == 1;
            int extra = own ? 2 : 1;
            String[] labels = new String[Kit.NAMES.length + extra], notes = new String[labels.length];
            int idx = 0;
            if (own) { labels[idx] = "跟随 App 外观"; notes[idx] = terminal.isEmpty() ? "当前使用" : null; idx++; }
            labels[idx] = "跟随系统";
            notes[idx] = ("auto".equals(own ? terminal : app) ? "当前使用 · " : "") + "深色时用夜航，浅色时用纸白";
            for (int i = 0; i < Kit.NAMES.length; i++) {
                labels[i + extra] = Kit.TITLES[i];
                notes[i + extra] = Kit.NAMES[i].equals(own ? terminal : app) ? "当前使用" : null;
                if (Kit.NAMES[i].equals("pond")) notes[i + extra] = (notes[i + extra] == null ? "" : "当前使用 · ") + "对话和终端显示动态锦鲤，可暂停";
            }
            kit.sheet(own ? "终端外观" : "App 外观", own ? "只用于终端画面。" : "用于工作台和每台电脑的列表；终端跟随时也用它。", labels, notes, -1, picked -> {
                if (own && picked == 0) prefs.edit().remove("look-termskin").apply();
                else if (picked == (own ? 1 : 0)) prefs.edit().putString(own ? "look-termskin" : "look-skin", "auto").apply();
                else prefs.edit().putString(own ? "look-termskin" : "look-skin", Kit.NAMES[picked - extra]).apply();
                home("");
            });
        });
    }

    SharedPreferences prefs;
    TextView message;
    final Handler ticker = new Handler(Looper.getMainLooper());
    final ExecutorService net = Executors.newFixedThreadPool(3);
    Kit kit;
    private Workbench bench;
    private ComputerManagement computerManagement;
    private UuRemote uuRemote;
    RouteCoordinator routes;
    private String pairingRecord = "";
    AppPages appPages;          // (the workbench redraws the limits on 我的 when it has read them)
    private Tabs tabs;
    private String appTab = "home";                 // the tab the app's lists were left at
    private FrameLayout root;
    private ScrollView nativeScroll;
    /** The tabs at the foot of a list, and a bar that stands in their place for a while (多选 on 任务). */
    private View tabsView, footBar;
    private WebView web;                        // one WebView for the whole activity: its session, bridge and scroll survive a tab change
    private View pageCover;                     // themed splash cover dismissed after double-rAF `pagePainted()`
    private final Runnable coverFallback = this::dismissPageCover;
    private View connectionBanner;              // an inline retry when a computer's pages cannot be reached
    private TextView bannerText;
    private EditText nameBox, addressBox, passwordBox;
    private GithubUpdater updater;
    private Scanner scanner;
    private String screen = "";                 // one of the tabs ("home", "projects", "me"), "add", "scan" or "web"
    private final Runnable watch = this::checkConnection;
    private boolean foreground;
    private volatile long usedAt;          // when the phone was last touched, for what a page may only do then
    private String currentOrigin = "", currentComputerUrl = "";
    private String loadedOrigin = "", loadedPath = "";
    private boolean loadedClean = false;
    private String cachedPagesOrigin = "";
    private EmbeddedPages cachedPages = null;
    private boolean webWarmupScheduled = false;
    private boolean agentPreloadAttempted = false;
    private String movedFrom = "", movedTo = "";       // a computer that is turning to another line: where it was, and where its page was sent
    private ConnectionHealth connectionHealth = new ConnectionHealth();
    boolean showing(String name) { return foreground && name.equals(screen); }
    /** One of the app's own lists is on the screen. */
    boolean onTabs() { return foreground && Tabs.has(screen); }
    /** How many things wait for an answer on every computer: Workbench says it, the tab of 任务 shows it. */
    void waiting(int count) { tabs.count(count); }
    /** One of the computers, for what is done on one of them: asked only where there are several. */
    void pick(String title, java.util.List<String> urls, java.util.function.Consumer<String> chosen) {
        if (urls.isEmpty()) { android.widget.Toast.makeText(this, computers().length() == 0 ? "请先添加电脑" : "没有在线的电脑", android.widget.Toast.LENGTH_SHORT).show(); return; }
        if (urls.size() == 1) { chosen.accept(urls.get(0)); return; }
        String[] names = new String[urls.size()];
        JSONArray list = computers();
        for (int i = 0; i < names.length; i++) {
            names[i] = host(urls.get(i));
            for (int k = 0; k < list.length(); k++) { JSONObject one = list.optJSONObject(k); if (one != null && urls.get(i).equals(one.optString("url")) && !one.optString("name").isEmpty()) names[i] = one.optString("name"); }
        }
        kit.sheet(title, "", names, null, -1, which -> chosen.accept(urls.get(which)));
    }

    // ---- the computers this phone knows: [{"name": ..., "url": ...}]
    JSONArray computers() {
        try {
            JSONArray list = new JSONArray(prefs.getString("computers", "[]"));
            boolean changed = false;
            java.util.Set<String> ids = new java.util.HashSet<>();
            for (int i = 0; i < list.length(); i++) {
                JSONObject item = list.getJSONObject(i);
                String id = item.optString("id");
                if (!DesktopProtocol.validId(id) || !ids.add(id)) {
                    id = DesktopProtocol.id(); item.put("id", id); ids.add(id); changed = true;
                }
            }
            if (changed && !prefs.edit().putString("computers", list.toString()).commit()) throw new IllegalStateException();
            return list;
        } catch (Exception broken) { return new JSONArray(); }
    }
    private void store(JSONArray list) { prefs.edit().putString("computers", list.toString()).apply(); }
    /** Only an existing address or an explicitly chosen record may inherit a desktop binding. */
    private void remember(String name, String url) {
        try {
            JSONArray list = computers();
            String[] ids = new String[list.length()], urls = new String[list.length()];
            for (int i = 0; i < list.length(); i++) { ids[i] = list.getJSONObject(i).optString("id"); urls[i] = list.getJSONObject(i).optString("url"); }
            int at = ComputerIdentity.match(ids, urls, url, pairingRecord);
            if (at >= 0 && !pairingRecord.isEmpty() && !pairingRecord.equals(ids[at])) toastMessage("扫描的是另一条已保存电脑记录，原电脑关联保持不变。");
            String shown = !name.isEmpty() ? name : at >= 0 ? list.getJSONObject(at).optString("name") : host(url);
            JSONObject item = at >= 0 ? list.getJSONObject(at) : new JSONObject().put("id", DesktopProtocol.id());
            item.put("name", shown).put("url", url);
            if (at >= 0) list.put(at, item); else list.put(item);
            store(list);
            pairingRecord = "";
        } catch (Exception ignored) { }
    }
    /** What is shown for a computer's address. A place at a relay for everyone shows none: whose relay it is, is not told. */
    static String host(String url) {
        Uri address = Uri.parse(url);
        String path = address.getPath(), h = address.getHost();
        return path != null && path.matches("/c/[a-f0-9]{20}") ? "公共中转" : h == null ? url : h;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("remote-cli", MODE_PRIVATE);
        // An earlier version knew one computer only.
        String single = prefs.getString("server", "");
        if (!single.isEmpty() && computers().length() == 0) remember("", single);
        updater = new GithubUpdater(this, new GithubUpdater.Listener() {
            @Override public void found(GithubUpdater.Release release) { kit.confirmSheet("发现 Remote AI 新版本", "GitHub 上有 v" + release.version + "，现在下载并安装吗？", "立即更新", false, () -> updater.install(release)); }
            @Override public void message(String text) {
                if (text == null || text.isEmpty()) return;
                // Inside a computer's pages there is no line of the app's own to write on.
                if (!Tabs.has(screen) || message == null) android.widget.Toast.makeText(MainActivity.this, text, android.widget.Toast.LENGTH_LONG).show(); else { message.setTextColor(kit.MUTED); message.setText(text); }
            }
        });
        // 2.13.0: the plain look is the look; whoever was given the pixel one without choosing it is taken out of it once.
        if (!prefs.getBoolean("plain-theme-applied", false)) {
            prefs.edit().putString("look-skin", "pixel".equals(prefs.getString("look-skin", "pixel")) ? "paper" : prefs.getString("look-skin", "paper")).putBoolean("plain-theme-applied", true).apply();
        }
        kit = new Kit(this);
        bench = new Workbench(this, kit);
        if (state != null) bench.tasks.restoreState(state.getBundle("workbench"));
        computerManagement = new ComputerManagement(this, kit, bench);
        uuRemote = new UuRemote(this, kit);
        routes = new RouteCoordinator(this, net);
        routes.setNetworkChangeListener(() -> reprobeRoutes(true));
        routes.startMonitoring();
        appPages = new AppPages(this, kit, bench);
        tabs = new Tabs(this, kit);
        repaint();
        root = new FrameLayout(this);
        setContentView(root);
        bars(kit.BG);
        boolean opened = external(getIntent(), true) || linked(getIntent());
        if (!opened && state != null) {
            appTab = state.getString("appTab", "home");
            currentOrigin = state.getString("origin", "");
        }
        if (!opened) home("");
        updater.checkIfDue();
        scheduleWebWarmup();
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        // Process death should reopen the tab the owner was on, not always 任务.
        out.putString("appTab", appTab);
        out.putString("origin", currentOrigin);
        rememberWorkbenchPosition();
        out.putBundle("workbench", bench.tasks.saveState());
    }

    @Override protected void onNewIntent(Intent intent) { super.onNewIntent(intent); setIntent(intent); if (!external(intent, false)) linked(intent); }

    JSONObject computerByUrl(String url) { JSONArray list = computers(); for (int i = 0; i < list.length(); i++) { JSONObject item = list.optJSONObject(i); if (item != null && url.equals(item.optString("url"))) return item; } return null; }
    JSONObject computerById(String id) { JSONArray list = computers(); for (int i = 0; i < list.length(); i++) { JSONObject item = list.optJSONObject(i); if (item != null && DesktopProtocol.validId(id) && id.equals(item.optString("id"))) return item; } return null; }
    String recordIdByUrl(String url) { JSONObject c = computerByUrl(url); return c == null ? "" : c.optString("id"); }
    String activeOrigin(String savedUrl) { return routes == null ? savedUrl : routes.activeOrigin(recordIdByUrl(savedUrl), savedUrl); }
    String failoverOrigin(String savedUrl, String failedOrigin) {
        if (routes == null) return savedUrl;
        String id = recordIdByUrl(savedUrl);
        return id.isEmpty() ? savedUrl : routes.failover(id, savedUrl, failedOrigin);
    }
    void reprobeRoutes(boolean refreshAfter) {
        if (routes == null) return;
        JSONArray list = computers();
        java.util.List<String[]> pairs = new java.util.ArrayList<>();
        for (int i = 0; i < list.length(); i++) {
            JSONObject c = list.optJSONObject(i);
            if (c != null) pairs.add(new String[]{ c.optString("id"), c.optString("url") });
        }
        if (pairs.isEmpty()) return;
        routes.reprobeAll(pairs, () -> {
            if (!refreshAfter) return;
            runOnUiThread(() -> {
                if (!foreground) return;
                if (Tabs.has(screen) && bench != null) bench.refresh();
                if ("computer".equals(screen) && computerManagement != null) computerManagement.refresh();
            });
        });
    }
    String routeSummary(String savedUrl) { return routes == null ? host(savedUrl) : routes.activeRouteSummary(recordIdByUrl(savedUrl), savedUrl); }
    void desktop(String url) { uuRemote.menu(url); }
    private boolean external(Intent intent, boolean cold) {
        Uri uri = intent == null ? null : intent.getData();
        if (uri == null) return false;
        if (uuRemote.receive(uri, cold)) { intent.setData(null); return true; }
        if (!"remoteai".equals(uri.getScheme())) return false;
        JSONObject computer = null;
        try {
            java.net.URI parsed = new java.net.URI(uri.toString());
            if ("computer".equals(parsed.getRawAuthority()) && (parsed.getRawPath().isEmpty() || "/".equals(parsed.getRawPath())) && parsed.getRawFragment() == null) {
                java.util.Map<String, String> values = DesktopProtocol.query(parsed);
                if (values.size() == 1) computer = computerById(values.get("id"));
            }
        } catch (Exception invalid) { }
        intent.setData(null);
        if (computer == null) { if (cold) home(""); toastMessage("这部手机未保存对应电脑，请在 Remote AI 中重新复制运维入口。"); }
        else manage(computer.optString("url"));
        return true;
    }
    private View snack;
    /** A word at the foot of the screen, above the tabs; `undo` takes back what it tells of, while it can be read. */
    void snack(String text, Runnable undo, long ms) {
        if (snack != null) { root.removeView(snack); snack = null; }
        android.widget.LinearLayout bar = kit.row();
        bar.setPadding(kit.dp(16), 0, kit.dp(undo == null ? 16 : 4), 0); bar.setMinimumHeight(kit.dp(48));
        bar.setBackground(kit.shape(kit.INK, 0, 10));
        TextView said = kit.text(text, 14, kit.PANEL);
        said.setMaxLines(3); said.setEllipsize(android.text.TextUtils.TruncateAt.END); said.setPadding(0, kit.dp(10), 0, kit.dp(10));
        said.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        bar.addView(said, new android.widget.LinearLayout.LayoutParams(0, -2, 1));
        final View shown = bar;
        Runnable off = () -> { if (snack == shown) { root.removeView(shown); snack = null; } };
        if (undo != null) {
            TextView back = kit.semibold("撤销", 14.5f, kit.PANEL);
            back.setGravity(Gravity.CENTER); back.setMinHeight(kit.dp(48)); back.setPadding(kit.dp(14), 0, kit.dp(14), 0);
            kit.press(back, () -> { off.run(); undo.run(); });
            bar.addView(back);
        }
        FrameLayout.LayoutParams place = new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM);
        place.setMargins(kit.dp(12), 0, kit.dp(12), kit.dp(76));
        root.addView(bar, place);
        snack = bar;
        ticker.postDelayed(off, ms);
    }
    private void toastMessage(String text) { android.widget.Toast.makeText(this, text, android.widget.Toast.LENGTH_LONG).show(); }

    /** remotecli://connect?u=address&p=password&n=name, from the code on the computer's screen. */
    private boolean linked(Intent intent) {
        if (intent != null && intent.hasExtra("computer")) {
            String url = intent.getStringExtra("computer"), task = intent.getStringExtra("task");
            JSONArray saved = computers();
            for (int i = 0; i < saved.length(); i++) if (url != null && url.equals(saved.optJSONObject(i).optString("url"))) {
                if (task != null && task.matches("[a-f0-9]{32}")) openTerminal(url, task);
                else openSession(url, intent.getStringExtra("project") == null ? "" : intent.getStringExtra("project"), task);
                intent.removeExtra("computer"); return true;
            }
        }
        return link(intent == null ? null : intent.getData());
    }
    private boolean link(Uri link) {
        if (link == null || !"remotecli".equals(link.getScheme()) || !"connect".equals(link.getHost()) || !link.isHierarchical()) return false;
        String address = clean(link.getQueryParameter("u")), password = link.getQueryParameter("p"), name = link.getQueryParameter("n");
        if (address.isEmpty()) { home("二维码里的地址无效，请在电脑上重新显示后再扫。"); return true; }
        remember(name == null ? "" : name.trim(), address);
        open(address, password == null ? "" : password);
        return true;
    }

    /**
     * "192.168.1.5:8722" and "https://x.example.com/" both become an origin; anything else is refused. A computer at
     * a relay for everyone has an address of its own there, "https://relay.example.com/c/<id>", and keeps that path.
     */
    static String clean(String typed) {
        String text = typed == null ? "" : typed.trim();
        if (text.isEmpty()) return "";
        if (!text.contains("://")) text = "http://" + text;
        Uri uri = Uri.parse(text);
        String scheme = uri.getScheme(), host = uri.getHost();
        if (host == null || host.isEmpty() || !("http".equals(scheme) || "https".equals(scheme))) return "";
        String path = uri.getPath(), space = path != null && path.matches("/c/[a-f0-9]{20}/?") ? path.substring(0, 23) : "";
        return scheme + "://" + host + (uri.getPort() > 0 ? ":" + uri.getPort() : "") + space;
    }

    private void show(View content, String name) {
        String previous = screen;
        ticker.removeCallbacks(watch);
        bench.stop();
        computerManagement.stop();
        // Detach only: the WebView is kept for the next page of this computer, so its
        // session, scroll position and the app's bridge are not thrown away on every tab.
        detachWeb();
        connectionHealth.retire();
        connectionBanner = null; bannerText = null;
        root.removeAllViews();
        tabsView = null; footBar = null;
        bars(kit.BG);
        ScrollView scroll = new ScrollView(this);
        nativeScroll = scroll;
        scroll.setFillViewport(true);
        scroll.addView(content, new ViewGroup.LayoutParams(-1, -2));
        View incoming;
        if (Tabs.has(name)) {
            // the tabs stay at the foot while the list above them is scrolled
            LinearLayout shell = kit.column();
            shell.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
            tabsView = tabs.build(name, this::appPage);
            shell.addView(tabsView);
            root.addView(shell, new FrameLayout.LayoutParams(-1, -1));
            incoming = scroll;
        } else {
            root.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
            incoming = scroll;
        }
        if (!previous.isEmpty() && !previous.equals(name) && Motion.enabled()) {
            int fromTab = Tabs.index(previous), toTab = Tabs.index(name);
            boolean secondary = !Tabs.has(name);
            incoming.setAlpha(0f);
            if (fromTab >= 0 && toTab >= 0) {
                incoming.setTranslationX((toTab > fromTab ? 1 : -1) * kit.dp(14));
            } else if (secondary) {
                incoming.setTranslationX(kit.dp(22));
            } else {
                incoming.setTranslationX(-kit.dp(10));
            }
            incoming.animate().alpha(1f).translationX(0f).translationY(0f).setDuration(secondary ? 210 : 190)
                .setInterpolator(Motion.EASE_OUT).start();
        }
        screen = name;
        if ("home".equals(name)) bench.tasks.restorePosition(scroll);
    }

    /** Puts `bar` at the foot of the list in the tabs' place; null gives the tabs back. */
    void foot(View bar) {
        if (tabsView == null || !(tabsView.getParent() instanceof LinearLayout)) return;
        LinearLayout shell = (LinearLayout) tabsView.getParent();
        if (footBar != null) shell.removeView(footBar);
        footBar = bar;
        tabs.away = bar != null;
        tabsView.setVisibility(bar == null ? View.VISIBLE : View.GONE);
        if (bar != null) shell.addView(bar, new LinearLayout.LayoutParams(-1, -2));
    }

    void rememberWorkbenchPosition() {
        if ("home".equals(screen) && nativeScroll != null) bench.tasks.rememberPosition(nativeScroll);
    }

    // ---- the app's own lists: back to the one that was open last, or to 任务 with what went wrong
    void home(String problem) {
        pairingRecord = "";
        repaint();
        if (problem.isEmpty() && !"home".equals(appTab)) { appPage(appTab); return; }
        appTab = "home";
        show(bench.build("home", problem), "home");
        bench.refresh();
    }
    void appPage(String tab) {
        if (!Tabs.has(tab)) return;
        rememberWorkbenchPosition();
        if ("together".equals(tab)) { dispatch(); return; }
        appTab = tab;
        if ("home".equals(tab)) { home(""); return; }
        repaint();
        boolean projects = "projects".equals(tab);
        show(projects ? bench.build(tab, "") : appPages.build(), tab);
        if (!projects) appPages.refresh();
        bench.refresh();        // (also under 协作 and 我的: what waits for an answer is counted on the tab of 任务)
    }
    /** 协作 is the page of a computer (web/together.js), the same for every way in: of the one used last, else of one that answers. */
    private void dispatch() {
        java.util.List<String> on = bench.reachable();
        String last = prefs.getString("server", "");
        if (on.isEmpty() && computers().length() > 0) on = java.util.Collections.singletonList(last.isEmpty() ? computers().optJSONObject(0).optString("url") : last);
        if (on.isEmpty()) { home("请先添加电脑"); return; }
        together(on.contains(last) ? last : on.get(0));
    }
    /** One computer's own page of a tab: where what the app lists of it is seen whole and changed. */
    void computerPage(String url, String tab) { openPage(url, "", "/?tab=" + tab + ("me".equals(tab) ? "&stats=1" : "")); }
    /** Opens a computer's settings page directly at a given section anchor (e.g. "part-team-defaults"). */
    void computerSettings(String url, String anchor) { openPage(url, "", "/computer/" + (anchor != null && !anchor.isEmpty() ? "#" + anchor : "")); }
    /** That computer's page of 协作 with one of its sheets open: "team", "handoff", "many", "chain", "schedule", "robot" (web/together.js). */
    void together(String url, String what) { openPage(url, "", "/?tab=together&do=" + what); }
    void together(String url, String what, String item) { openPage(url, "", "/?tab=together&do=" + Uri.encode(what) + "&item=" + Uri.encode(item)); }
    boolean autoUpdate() { return updater != null && updater.automatic(); }
    void toggleAutoUpdate() { if (updater == null) return; updater.automatic(!updater.automatic()); home(""); }
    boolean previewUpdates() { return updater != null && updater.includePrereleases(); }
    void togglePreviewUpdates() { if (updater == null) return; updater.includePrereleases(!previewUpdates()); home(""); }
    void checkUpdate() { message.setTextColor(kit.MUTED); message.setText("正在检查新版本…"); updater.check(true); }
    void manage(String url) {
        JSONArray list = computers();
        for (int i = 0; i < list.length(); i++) {
            JSONObject computer = list.optJSONObject(i);
            if (computer == null || !url.equals(computer.optString("url"))) continue;
            repaint();
            String name = computer.optString("name");
            show(computerManagement.build(url, name.isEmpty() ? host(url) : name), "computer");
            computerManagement.refresh();
            return;
        }
    }
    void computerSettings(String url) { openPage(url, "", "/computer/"); }
    void manageConnection(String url) {
        int found = -1;
        JSONArray list = computers();
        for (int i = 0; i < list.length(); i++) if (url.equals(list.optJSONObject(i).optString("url"))) found = i;
        if (found < 0) return;
        final int index = found;
        final String name = list.optJSONObject(index).optString("name");
        kit.sheet(name, host(url), new String[]{"打开这台电脑", "改名", "重新扫码登录", "从列表移除"},
            new String[]{null, null, "地址变了或登录过期时使用", "只从这部手机移除，不需要电脑在线或密码"}, 3, which -> {
            if (which == 0) open(url, "");
            else if (which == 2) { pairingRecord = computers().optJSONObject(index).optString("id"); scan(); }
            else if (which == 1) {
                kit.promptSheet("电脑名称", name, "输入电脑名称", "保存", wanted -> {
                    if (wanted.length() > 40) return;
                    try { JSONArray now = computers(); now.getJSONObject(index).put("name", wanted); store(now); } catch (Exception ignored) { }
                    home("");
                });
            } else {
                confirmRemoveComputer(url);
            }
        });
    }

    /** Removes a saved computer from this phone only — never needs the computer online or a password. */
    void confirmRemoveComputer(String url) {
        if (url == null || url.isEmpty()) return;
        String label = host(url);
        JSONArray list = computers();
        for (int i = 0; i < list.length(); i++) {
            JSONObject one = list.optJSONObject(i);
            if (one != null && url.equals(one.optString("url"))) {
                String given = one.optString("name");
                if (!given.isEmpty()) label = given;
                break;
            }
        }
        kit.confirmSheet("从手机移除“" + label + "”？",
            "只从这部手机的列表移除，不需要电脑在线或访问密码，也不会影响电脑上的程序和对话。",
            "从手机移除", true, () -> removeComputer(url));
    }

    private void removeComputer(String url) {
        JSONArray now = computers();
        String removedId = "";
        for (int i = now.length() - 1; i >= 0; i--) {
            JSONObject item = now.optJSONObject(i);
            if (item == null || !url.equals(item.optString("url"))) continue;
            removedId = item.optString("id");
            uuRemote.forget(removedId);
            if (routes != null) routes.forget(removedId);
            now.remove(i);
        }
        store(now);
        bench.forget(url, removedId);
        if (url.equals(currentOrigin)) currentOrigin = "";
        if (url.equals(loadedOrigin)) { loadedClean = false; loadedOrigin = ""; loadedPath = ""; }
        home("已从手机移除");
    }

    String versionName() { try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception unknown) { return ""; } }

    /** The top of a screen one step below the workbench: a navigation bar and a concise subtitle. */
    private LinearLayout step(String title, String about) {
        LinearLayout page = kit.page(12);
        page.addView(kit.navBar(title, () -> { endScan(); home(""); }));
        if (about != null && !about.isEmpty()) {
            TextView sub = kit.text(about, 13.5f, kit.MUTED);
            sub.setPadding(kit.dp(4), 0, kit.dp(4), 0);
            page.addView(sub, kit.below(4));
        }
        return page;
    }

    // ---- adding a computer by typing
    void add(String problem) {
        repaint();
        LinearLayout page = step("手动添加电脑", "填电脑上 Remote AI 窗口里显示的地址和密码。");
        nameBox = kit.field("名称（可不填），例如 办公室电脑", InputType.TYPE_CLASS_TEXT);
        page.addView(nameBox, kit.below(22));
        addressBox = kit.field("地址，例如 192.168.1.5:8722", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        page.addView(addressBox, kit.below(10));
        passwordBox = kit.field("访问密码", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        passwordBox.setImeOptions(EditorInfo.IME_ACTION_GO);
        passwordBox.setOnEditorActionListener((view, action, event) -> { connect(); return true; });
        page.addView(passwordBox, kit.below(10));
        message = kit.text(problem, 14, kit.BAD);
        page.addView(message, kit.below(12));
        page.addView(kit.button("连接", 0, this::connect), kit.below(8));
        page.addView(kit.button("改用扫码", 1, this::scan), kit.below(10));
        page.addView(kit.text("在公共网络下请用电脑端的“公网隧道”或自己的 https 中转；以 http:// 开头的地址只适合家里或办公室的 Wi-Fi。", 12.5f, kit.MUTED), kit.below(16));
        show(page, "add");
    }
    private void connect() {
        String address = clean(addressBox.getText().toString());
        if (address.isEmpty()) { message.setText("地址无效。例如 192.168.1.5:8722，或 https:// 开头的地址。"); return; }
        remember(nameBox.getText().toString().trim(), address);
        open(address, passwordBox.getText().toString().trim());
    }

    // ---- scanning the code inside the app
    void scan() {
        if (checkSelfPermission(android.Manifest.permission.CAMERA) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.CAMERA}, CAMERA);
            return;
        }
        repaint();
        LinearLayout page = step("扫码添加电脑", "对准电脑端 Remote AI 窗口中的二维码，识别后自动连接。");
        final int side = Math.min(getResources().getDisplayMetrics().widthPixels - kit.dp(36), kit.dp(380));
        FrameLayout frame = new FrameLayout(this);
        frame.setBackground(kit.shape(Color.BLACK, kit.LINE, 24));
        frame.setClipToOutline(true);
        LinearLayout.LayoutParams square = new LinearLayout.LayoutParams(side, side);
        square.topMargin = kit.dp(22); square.gravity = Gravity.CENTER_HORIZONTAL;
        page.addView(frame, square);
        // four corners that mark where the code should be
        FrameLayout aim = new FrameLayout(this);
        int[] gravities = { Gravity.TOP | Gravity.START, Gravity.TOP | Gravity.END, Gravity.BOTTOM | Gravity.START, Gravity.BOTTOM | Gravity.END };
        for (int gravity : gravities) for (int part = 0; part < 2; part++) {
            View bar = new View(this);
            bar.setBackground(kit.shape(kit.ACCENT, 0, 2));
            FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(part == 0 ? kit.dp(34) : kit.dp(4), part == 0 ? kit.dp(4) : kit.dp(34), gravity);
            params.setMargins(kit.dp(40), kit.dp(40), kit.dp(40), kit.dp(40));
            aim.addView(bar, params);
        }
        page.addView(kit.button("手动输入地址", 1, () -> { endScan(); add(""); }), kit.below(22));
        page.addView(kit.text("相机画面仅用于在本机识别二维码，不保存，不上传。", 12.5f, kit.MUTED), kit.below(14));
        show(page, "scan");
        scanner = new Scanner(this, frame, value -> {
            scanner = null;
            if (!link(Uri.parse(value))) home("这不是 Remote AI 的二维码。请扫描电脑端窗口中显示的二维码。");
        }, problem -> { scanner = null; add(problem + "。可以手动输入地址和密码。"); });
        frame.post(() -> { if (scanner != null) { scanner.start(); frame.addView(aim, new FrameLayout.LayoutParams(-1, -1)); } });
    }
    private void endScan() { if (scanner != null) { scanner.stop(); scanner = null; } }
    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == NOTIFY) {
            if (results.length == 0 || results[0] != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                prefs.edit().putBoolean("watch", false).apply();
                Watcher.stop(this);
                android.widget.Toast.makeText(this, "没有通知权限，请在系统设置中允许通知", android.widget.Toast.LENGTH_LONG).show();
            }
            else Watcher.start(this, true);
            reminderSettings();
            return;
        }
        if (request != CAMERA) return;
        if (results.length > 0 && results[0] == android.content.pm.PackageManager.PERMISSION_GRANTED) scan();
        else add("没有相机权限，不能扫码。可以在系统设置里允许，或在这里手动输入");
    }

    /** Shows the pages of the computer at this address, its projects first; a password signs in first. */
    void open(String address, String password) {
        open(address, password, "");
    }
    void open(String address, String password, String project) {
        openPage(address, password, project.isEmpty() ? "/?tab=projects" : "/?project=" + Uri.encode(project));
    }
    /** A conversation running on the computer: its project page asks at once how to take it over. */
    void openSession(String address, String project, String session) {
        if (session == null || !session.matches("[A-Za-z0-9-]{8,64}")) { open(address, "", project); return; }
        openPage(address, "", "/?project=" + Uri.encode(project) + "&take=" + session);
    }
    /** That computer's page of 协作, ready to write in. */
    private void together(String address) { openPage(address, "", "/?tab=together"); }
    /** A new conversation on that computer: which AI and which project are asked on its page. */
    void startNew(String address) { openPage(address, "", "/?tab=tasks&new=1"); }
    void organize(String address, String tool, String session) {
        String target = session.isEmpty() ? "" : "&session=" + Uri.encode(session) + "&tool=" + Uri.encode(tool);
        openPage(address, "", "/?tab=tasks&organize=1&from=bench" + target);
    }
    void readSession(String address, String tool, String session) {
        readSession(address, tool, session, "", "");
    }
    void readSession(String address, String tool, String session, String project, String title) {
        StringBuilder path = new StringBuilder("/chat/?session=").append(Uri.encode(session))
            .append("&tool=").append(Uri.encode(tool))
            .append("&from=bench");
        if (project != null && !project.isEmpty()) path.append("&dir=").append(Uri.encode(project));
        if (title != null && !title.isEmpty()) path.append("&title=").append(Uri.encode(title));
        openPage(address, "", path.toString());
    }
    // ---- reminders: off until the person turns them on
    boolean watching() { return prefs.getBoolean("watch", false); }
    String reminderStatus() {
        boolean allowed = getSystemService(NotificationManager.class).areNotificationsEnabled();
        android.app.NotificationChannel channel = getSystemService(NotificationManager.class).getNotificationChannel("tasks");
        allowed &= channel == null || channel.getImportance() > NotificationManager.IMPORTANCE_NONE;
        return watching() && allowed ? "已开启" : allowed ? "未开启" : "需授权";
    }
    String appearanceName() {
        String chosen = prefs.getString("look-skin", "paper");
        return "auto".equals(chosen) ? "跟随系统" : Kit.title(chosen);
    }
    void toggleWatch() {
        boolean on = !watching();
        prefs.edit().putBoolean("watch", on).apply();
        if (on && android.os.Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != android.content.pm.PackageManager.PERMISSION_GRANTED)
            { requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, NOTIFY); return; }
        if (!on) Watcher.stop(this); else Watcher.start(this, true);
        if ("reminders".equals(screen)) reminderSettings(); else home("");
    }
    /** A plain-language checklist for Android's controls that decide whether background reminders can arrive. */
    void reminderSettings() {
        repaint();
        LinearLayout page = kit.page(12);
        page.addView(kit.navBar("提醒与权限", () -> appPage("me")));
        TextView intro = kit.text("开启后台提醒并放行系统权限后，锁屏通知更及时稳定。", 13, kit.MUTED);
        intro.setPadding(kit.dp(4), 0, kit.dp(4), 0);
        page.addView(intro, kit.below(4));

        LinearLayout control = kit.settingGroup(page, "任务提醒");
        kit.settingSwitch(control, R.drawable.ic_bell, 0xffc77c1a, "开启任务提醒", "约每 10 秒检查任务，回到应用时暂停弹出", watching(), this::toggleWatch);
        kit.setting(control, R.drawable.ic_say, kit.ACCENT, "发送测试通知", "验证当前通知栏与提示音是否正常", "", kit.MUTED, () -> {
            Watcher.test(this);
            android.widget.Toast.makeText(this, "已请求发送测试通知，请检查通知栏", android.widget.Toast.LENGTH_LONG).show();
        });

        NotificationManager nm = getSystemService(NotificationManager.class);
        boolean notifications = nm.areNotificationsEnabled();
        boolean channel = nm.getNotificationChannel("tasks") == null || nm.getNotificationChannel("tasks").getImportance() != NotificationManager.IMPORTANCE_NONE;
        boolean battery = getSystemService(android.os.PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
        int data = getSystemService(android.net.ConnectivityManager.class).getRestrictBackgroundStatus();

        LinearLayout perms = kit.settingGroup(page, "系统权限检查");
        kit.setting(perms, R.drawable.ic_bell, notifications && channel ? kit.GOOD : kit.BAD,
            "通知权限", "允许 Remote AI 发送提醒", notifications && channel ? "已允许" : "需允许", notifications && channel ? kit.GOOD : kit.BAD,
            () -> systemSettings(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName())));
        kit.setting(perms, R.drawable.ic_settings, kit.MUTED,
            "任务通知类别", "调整声音、振动与锁屏显示", "", kit.MUTED,
            () -> systemSettings(new Intent(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS).putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName()).putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, "tasks")));
        kit.setting(perms, R.drawable.ic_shield, battery ? kit.GOOD : kit.BUSY,
            "电池优化", battery ? "已不受电池优化限制" : "建议设为不限制，避免锁屏延迟", battery ? "已放行" : "可能延迟", battery ? kit.GOOD : kit.BUSY,
            () -> systemSettings(new Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)));
        boolean dataRestricted = data == android.net.ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED;
        kit.setting(perms, R.drawable.ic_link, dataRestricted ? kit.BUSY : kit.GOOD,
            "后台联网", dataRestricted ? "省流量模式正在限制后台联网" : "未被省流量模式限制", dataRestricted ? "受限" : "正常", dataRestricted ? kit.BUSY : kit.GOOD,
            () -> systemSettings(new Intent(android.provider.Settings.ACTION_IGNORE_BACKGROUND_DATA_RESTRICTIONS_SETTINGS, Uri.parse("package:" + getPackageName()))));
        kit.setting(perms, R.drawable.ic_computer, kit.ACCENT,
            "应用详情", "检查自启动、后台活动与省电策略", "", kit.MUTED,
            () -> systemSettings(new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()))));

        String error = getSharedPreferences("remote-cli-watch", MODE_PRIVATE).getString("error", "");
        if (!error.isEmpty()) {
            LinearLayout warn = kit.column();
            warn.setPadding(kit.dp(14), kit.dp(12), kit.dp(14), kit.dp(12));
            warn.setBackground(kit.shape(Kit.mix(kit.BAD, kit.PANEL, .09f), Kit.mix(kit.BAD, kit.LINE, .45f), 14));
            warn.addView(kit.text(error, 13, kit.BAD));
            page.addView(warn, kit.below(14));
        }

        TextView note = kit.text("开启后状态栏会保留“后台连接”通知。部分机型还需在“应用详情”中手动允许自启动和后台活动；电脑须保持在线，确认在电脑端处理后旧提醒会自动撤下。", 12.5f, kit.MUTED);
        note.setPadding(kit.dp(6), 0, kit.dp(6), 0);
        page.addView(note, kit.below(16));
        show(page, "reminders");
    }
    private void systemSettings(Intent intent) {
        try { startActivity(intent); }
        catch (android.content.ActivityNotFoundException unavailable) {
            startActivity(new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())));
        }
    }
    /** Straight into the unified console workspace (Diff, Worktree, multi-pane chat/terminal). */
    void openConsole(String address) { openPage(address, "", "/console/"); }
    /** Straight into one terminal; its page is told to come back here rather than to that computer's list. */
    void openTerminal(String address, String terminal) { openTerminal(address, terminal, false); }
    void openTerminal(String address, String terminal, boolean chat) {
        try { openPage(address, "", AggregateSessions.terminalPath(terminal, chat) + "&from=bench"); }
        catch (IllegalArgumentException invalid) { android.widget.Toast.makeText(this, invalid.getMessage(), android.widget.Toast.LENGTH_SHORT).show(); }
    }
    /** The WebView sits under the retry banner's LinearLayout, not directly under root:
     * detach it from whatever holds it now, or the next openPage cannot add it again. */
    private void detachWeb() {
        if (web == null) return;
        web.onPause();
        if (web.getParent() instanceof ViewGroup) ((ViewGroup) web.getParent()).removeView(web);
        filePicker.cancel();
    }

    /** Pre-initializes the single Chromium WebView once the native home screen is idle, avoiding a cold-start hitch on the first tap into Agent or a chat. */
    private void scheduleWebWarmup() {
        if (webWarmupScheduled || web != null) return;
        webWarmupScheduled = true;
        ticker.postDelayed(() -> {
            if (isFinishing() || isDestroyed() || web != null || !foreground) return;
            Looper.myQueue().addIdleHandler(() -> {
                if (!isFinishing() && !isDestroyed() && web == null && foreground) {
                    try { ensureWeb(); } catch (Throwable ignored) { }
                }
                return false;
            });
        }, 700L);
    }

    private EmbeddedPages embeddedPages(String origin) {
        if (cachedPages != null && origin.equals(cachedPagesOrigin)) return cachedPages;
        EmbeddedPages built = new EmbeddedPages(getAssets(), origin);
        cachedPagesOrigin = origin;
        cachedPages = built;
        return built;
    }

    /** Pre-loads the Agent page into the detached single WebView once the first computer comes online,
     * so even the very first tap on Agent opens immediately without a network or script-parse stall. */
    void maybePreloadAgent(String savedUrl) {
        if (agentPreloadAttempted || !foreground || !Tabs.has(screen) || !loadedOrigin.isEmpty()) return;
        if (savedUrl == null || savedUrl.isEmpty()) return;
        String last = prefs.getString("server", "");
        if (!last.isEmpty() && !last.equals(savedUrl) && computerByUrl(last) != null) return;
        agentPreloadAttempted = true;
        ticker.postDelayed(() -> {
            if (isFinishing() || isDestroyed() || !foreground || !Tabs.has(screen) || !loadedOrigin.isEmpty()) return;
            Looper.myQueue().addIdleHandler(() -> {
                if (!isFinishing() && !isDestroyed() && foreground && Tabs.has(screen) && loadedOrigin.isEmpty()) {
                    preloadAgentPage(savedUrl);
                }
                return false;
            });
        }, 350L);
    }

    private void preloadAgentPage(String savedUrl) {
        final String origin = activeOrigin(savedUrl);
        if (origin == null || origin.isEmpty()) return;
        final EmbeddedPages pages;
        try { pages = embeddedPages(origin); }
        catch (IllegalStateException ignored) { return; }
        WebView view = ensureWeb();
        currentComputerUrl = savedUrl;
        currentOrigin = origin;
        loadedClean = false;
        loadedOrigin = origin;
        loadedPath = "/?tab=together";
        view.setWebViewClient(new WebViewClient() {
            private boolean failed = false;
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest req) { return pages.intercept(req); }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) { return !req.getUrl().toString().startsWith(origin + "/"); }
            @Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
                failed = false;
                if (url.startsWith(origin + "/")) v.evaluateJavascript(lookScript(false, false), null);
            }
            @Override public void onPageFinished(WebView v, String url) {
                if (!url.startsWith(origin + "/")) return;
                v.clearHistory();
                if (!failed && origin.equals(loadedOrigin) && "/?tab=together".equals(loadedPath)) loadedClean = true;
                v.evaluateJavascript(lookScript(false, true), null);
                if (!"web".equals(screen)) v.onPause();
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) { failed = true; loadedClean = false; }
            }
            @Override public void onReceivedHttpError(WebView v, WebResourceRequest req, WebResourceResponse resp) {
                if (req.isForMainFrame()) { failed = true; loadedClean = false; }
            }
            @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail detail) {
                loadedClean = false; loadedOrigin = ""; loadedPath = "";
                if (web == v) { detachWeb(); try { v.destroy(); } catch (Exception ignored) { } web = null; }
                return true;
            }
        });
        view.onResume();
        view.loadUrl(origin + "/?tab=together");
    }

    /** True when the single WebView already holds the clean Agent dispatch page for this origin, so switching back needs no reload or blank cover. */
    private boolean canReuseLoadedPage(WebView view, String origin, String password, String path) {
        if (view == null || !loadedClean || !password.isEmpty() || !dispatchWords.isEmpty()) return false;
        if (!"/?tab=together".equals(path)) return false;
        if (!origin.equals(loadedOrigin) || !path.equals(loadedPath)) return false;
        String current = view.getUrl();
        if (current == null || !current.startsWith(origin + "/")) return false;
        // Strip the origin prefix (which may include `/c/<20hex>` for public relays) before inspecting the route path.
        String tail = current.substring(origin.length());
        int hash = tail.indexOf('#');
        if (hash >= 0) tail = tail.substring(0, hash);
        int q = tail.indexOf('?');
        String route = q >= 0 ? tail.substring(0, q) : tail;
        if (!route.isEmpty() && !"/".equals(route)) return false;
        Uri uri = Uri.parse(current);
        return "together".equals(uri.getQueryParameter("tab"))
            && uri.getQueryParameter("do") == null
            && uri.getQueryParameter("item") == null
            && uri.getQueryParameter("project") == null;
    }

    /** The one WebView, made once: moving between screens only detaches it, so the page's
     * session, its scroll and the app's bridge are not thrown away on every tab change. */
    private WebView ensureWeb() {
        if (web != null) return web;
        web = new WebView(this);
        web.setBackgroundColor(kit.BG);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false); settings.setAllowContentAccess(false);
        settings.setTextZoom(100); settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false); settings.setDisplayZoomControls(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptCookie(true);
        // Keep the WebView renderer process bound while briefly switching apps so returning to a live terminal is instant.
        if (Build.VERSION.SDK_INT >= 26) web.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false);
        web.addJavascriptInterface(new Bridge(), "RemoteCliNative");
        // Without a chrome client a page's confirm() and prompt() are answered "no" without being shown.
        web.setWebChromeClient(filePicker);
        return web;
    }

    private void openPage(String address, String password, String path) {
        rememberWorkbenchPosition();
        nativeScroll = null;
        ticker.removeCallbacks(watch);
        bench.stop();
        computerManagement.stop();
        final String savedComputerUrl = address;
        final String targetOrigin = password.isEmpty() ? activeOrigin(address) : address;
        currentComputerUrl = savedComputerUrl;
        currentOrigin = targetOrigin;
        connectionHealth.retire();
        connectionHealth = new ConnectionHealth();
        final ConnectionHealth health = connectionHealth;
        prefs.edit().putString("server", savedComputerUrl).apply();
        detachWeb();
        root.removeAllViews();
        screen = "web";
        bars(kit.BG);
        WebView view = ensureWeb();
        view.onResume();
        final String origin = targetOrigin;
        final EmbeddedPages pages;
        try {
            pages = embeddedPages(origin);
        } catch (IllegalStateException broken) {
            // A build without its bundled pages cannot show any computer's page: say so on the
            // workbench instead of crashing on the first tap into a terminal.
            home(broken.getMessage());
            return;
        }
        final boolean reuse = canReuseLoadedPage(view, origin, password, path);
        if (!reuse) {
            loadedClean = false;
            loadedOrigin = origin;
            loadedPath = path;
        }
        view.setWebViewClient(new WebViewClient() {
            private boolean firstPage = !reuse;
            private boolean mainFrameFailed = false;
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return pages.intercept(request);
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !request.getUrl().toString().startsWith(origin + "/");       // the pages of this computer only
            }
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
                mainFrameFailed = false;
                if (health.isActive() && url.startsWith(origin + "/")) view.evaluateJavascript(lookScript(url.startsWith(origin + "/terminal/"), false), null);
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (!health.isActive() || !url.startsWith(origin + "/")) return;
                // Clear only after the new page commits, so the previous computer is not retained.
                if (firstPage) { view.clearHistory(); firstPage = false; }
                if (!mainFrameFailed && origin.equals(loadedOrigin)) loadedClean = true;
                view.evaluateJavascript(lookScript(url.startsWith(origin + "/terminal/"), true), null);
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) { mainFrameFailed = true; loadedClean = false; reconnect(view, origin, health); }
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                String url = request.getUrl().toString();
                boolean relayRequest = url.startsWith(origin + "/api/");
                if (ConnectionHealth.httpError(request.isForMainFrame(), relayRequest, response.getStatusCode())) {
                    if (request.isForMainFrame()) { mainFrameFailed = true; loadedClean = false; }
                    reconnect(view, origin, health);
                }
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                // System reclaimed the WebView renderer in background: recreate cleanly instead of crashing or leaving a blank screen.
                String currentUrl = view.getUrl();
                String recoverPath = currentUrl != null && currentUrl.startsWith(origin + "/") ? currentUrl.substring(origin.length()) : path;
                loadedClean = false; loadedOrigin = ""; loadedPath = "";
                if (web == view) {
                    detachWeb();
                    try { view.destroy(); } catch (Exception ignored) { }
                    web = null;
                }
                if (health.isActive() && "web".equals(screen)) root.post(() -> openPage(origin, "", recoverPath));
                return true;
            }
        });
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        LinearLayout banner = new LinearLayout(this);
        banner.setOrientation(LinearLayout.HORIZONTAL);
        banner.setBackgroundColor(Kit.mix(kit.BAD, kit.PANEL, .08f));
        banner.setGravity(Gravity.CENTER_VERTICAL);
        banner.setPadding(kit.dp(14), kit.dp(8), kit.dp(10), kit.dp(8));
        bannerText = kit.text("", 13, kit.INK);
        banner.addView(bannerText, new LinearLayout.LayoutParams(0, -2, 1));
        TextView again = kit.bold("重试", 13.5f, kit.ON_ACCENT);
        again.setGravity(Gravity.CENTER); again.setMinHeight(kit.dp(48)); again.setPadding(kit.dp(14), 0, kit.dp(14), 0);
        again.setBackground(kit.shape(kit.ACCENT, 0, 12));
        again.setClickable(true); again.setFocusable(true);
        again.setOnClickListener(v -> openPage(address, password, path));
        LinearLayout.LayoutParams retryGap = new LinearLayout.LayoutParams(-2, -2);
        retryGap.leftMargin = kit.dp(8);
        banner.addView(again, retryGap);
        TextView diag = kit.bold("诊断", 13.5f, kit.ACCENT);
        diag.setGravity(Gravity.CENTER); diag.setMinHeight(kit.dp(48)); diag.setPadding(kit.dp(10), 0, kit.dp(10), 0);
        kit.press(diag, this::showConnectionDiagnostics);
        LinearLayout.LayoutParams diagGap = new LinearLayout.LayoutParams(-2, -2);
        diagGap.leftMargin = kit.dp(4);
        banner.addView(diag, diagGap);
        TextView back = kit.bold("返回", 13.5f, kit.MUTED);
        back.setGravity(Gravity.CENTER); back.setMinHeight(kit.dp(48)); back.setPadding(kit.dp(12), 0, kit.dp(12), 0);
        kit.press(back, () -> home(""));
        LinearLayout.LayoutParams backGap = new LinearLayout.LayoutParams(-2, -2);
        backGap.leftMargin = kit.dp(4);
        banner.addView(back, backGap);
        banner.setVisibility(View.GONE);
        connectionBanner = banner;
        page.addView(banner, new LinearLayout.LayoutParams(-1, -2));
        FrameLayout webHost = new FrameLayout(this);
        webHost.addView(view, new FrameLayout.LayoutParams(-1, -1));
        ticker.removeCallbacks(coverFallback);
        if (reuse) {
            pageCover = null;
            page.addView(webHost, new LinearLayout.LayoutParams(-1, 0, 1));
            root.addView(page, new FrameLayout.LayoutParams(-1, -1));
            view.evaluateJavascript(lookScript(false, false)
                + ";(function(){try{if(window.RemoteCliPage){if(RemoteCliPage.paint)RemoteCliPage.paint();if(RemoteCliPage.refresh)RemoteCliPage.refresh();}}catch(e){}})()", null);
        } else {
            View cover = new View(this);
            cover.setBackgroundColor(kit.BG);
            cover.setClickable(false);
            pageCover = cover;
            webHost.addView(cover, new FrameLayout.LayoutParams(-1, -1));
            page.addView(webHost, new LinearLayout.LayoutParams(-1, 0, 1));
            page.setAlpha(0f);
            root.addView(page, new FrameLayout.LayoutParams(-1, -1));
            page.animate().alpha(1f).setDuration(120).setInterpolator(new DecelerateInterpolator(1.8f)).start();
            ticker.postDelayed(coverFallback, ShellGrants.PAGE_COVER_FALLBACK_MS);
            String webTarget = origin + path;
            if (!password.isEmpty()) webTarget += "#p=" + Uri.encode(password);
            view.loadUrl(webTarget);
        }
        if (foreground) ticker.post(watch);
    }

    private void dismissPageCover() {
        ticker.removeCallbacks(coverFallback);
        final View cover = pageCover;
        if (cover == null || cover.getVisibility() != View.VISIBLE) return;
        cover.animate().alpha(0f).setDuration(120).withEndAction(() -> {
            cover.setVisibility(View.GONE);
            if (pageCover == cover) pageCover = null;
        }).start();
    }

    private void showConnectionDiagnostics() {
        final String saved = currentComputerUrl.isEmpty() ? currentOrigin : currentComputerUrl;
        final String id = recordIdByUrl(saved);
        final String summary = routes != null && !id.isEmpty() ? routes.activeRouteSummary(id, saved) : RouteSelector.labelOf(RouteSelector.classifyUrl(currentOrigin));
        final String report = ShellGrants.formatDiagnosticsReport(
            new Bridge().computer(),
            saved,
            currentOrigin,
            summary,
            "",
            1,
            bannerText != null ? String.valueOf(bannerText.getText()) : ""
        );
        kit.sheet("连接诊断", report, new String[]{"复制诊断信息", "立即重连"}, null, -1, which -> {
            if (which == 0) {
                android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                if (cm != null) cm.setPrimaryClip(android.content.ClipData.newPlainText("Remote AI 诊断", report));
                toastMessage("已复制连接诊断信息");
            } else if (which == 1 && !saved.isEmpty()) {
                openPage(saved, "", "/console/");
            }
        });
    }

    /** Queries the page's `RemoteAiConsoleSwapSafe()` hook before executing an automatic route hot-swap. */
    private void runWhenSwapSafe(WebView view, Runnable swapAction) {
        if (view == null) { swapAction.run(); return; }
        view.evaluateJavascript("(function(){try{return window.RemoteAiConsoleSwapSafe?JSON.stringify(window.RemoteAiConsoleSwapSafe()):null;}catch(e){return null;}})()", result -> {
            ShellGrants.SwapSafety safety = ShellGrants.evaluateSwapSafetyJson(result);
            if (safety.safe) swapAction.run();
        });
    }

    /** Runs independently of the page, including while a terminal is open or its WebSocket has stopped. */
    private void checkConnection() {
        ticker.removeCallbacks(watch);
        if (!foreground || web == null || !"web".equals(screen)) return;
        if (!connectionHealth.isActive()) return;
        if (!connectionHealth.beginCheck()) { ticker.postDelayed(watch, 1000); return; }
        final WebView checked = web;
        final String origin = currentOrigin;
        final ConnectionHealth health = connectionHealth;
        net.execute(() -> {
            boolean reachable = false, whole = false;       // whole: read to its end, so the connection serves the next check too
            int status = 0;
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(origin + "/api/session").openConnection();
                connection.setConnectTimeout(3000); connection.setReadTimeout(3000);
                connection.setInstanceFollowRedirects(false); connection.setUseCaches(false);
                status = connection.getResponseCode();
                if (status == 200) {
                    ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                    try (InputStream input = connection.getInputStream()) {
                        byte[] part = new byte[1024]; int n;
                        while ((n = input.read(part)) > 0) {
                            if (bytes.size() + n > 16384) throw new java.io.IOException("Unexpected session response");
                            bytes.write(part, 0, n);
                        }
                    }
                    whole = true;
                    JSONObject session = new JSONObject(bytes.toString("UTF-8"));
                    reachable = session.opt("signed_in") instanceof Boolean;
                }
            } catch (Exception unreachable) { /* A second failed check returns to pairing. */ }
            finally { if (connection != null && !whole) connection.disconnect(); }
            final boolean ok = reachable;
            final int code = status;
            runOnUiThread(() -> {
                boolean failed = health.sample(ok, code);
                if (!foreground || !health.isActive() || web != checked || !"web".equals(screen)) return;
                if (ok && connectionBanner != null && connectionBanner.getVisibility() == View.VISIBLE) {
                    connectionBanner.setVisibility(View.GONE);
                }
                if (ok && routes != null && !currentComputerUrl.isEmpty()) {
                    routes.maybeUpgradeInBackground(recordIdByUrl(currentComputerUrl), currentComputerUrl, origin);
                }
                if (failed) reconnect(checked, origin, health);
                else ticker.postDelayed(watch, 3000);
            });
        });
    }

    private void reconnect(WebView failed, String origin, ConnectionHealth health) {
        final String savedUrl = currentComputerUrl.isEmpty() ? origin : currentComputerUrl;
        final String recordId = recordIdByUrl(savedUrl);
        if (routes != null && !recordId.isEmpty() && !origin.equals(movedTo)) {
            net.execute(() -> {
                String alternate = routes.failover(recordId, savedUrl, origin);
                if (!alternate.isEmpty() && !alternate.equals(origin)) {
                    runOnUiThread(() -> {
                        if (!health.isActive() || web != failed || !"web".equals(screen)) return;
                        String currentUrl = failed.getUrl();
                        String recoverPath = currentUrl != null && currentUrl.startsWith(origin + "/") ? currentUrl.substring(origin.length()) : "/console/";
                        runWhenSwapSafe(failed, () -> openPage(savedUrl, "", recoverPath));
                    });
                    return;
                }
                showReconnectBanner(failed, origin, health);
            });
            return;
        }
        showReconnectBanner(failed, origin, health);
    }

    private void showReconnectBanner(WebView failed, String origin, ConnectionHealth health) {
        root.post(() -> {
            // The same WebView may now show another page; only its active connection may stop it.
            if (!health.isActive() || web != failed || !"web".equals(screen)) return;
            failed.stopLoading();
            // The line the computer was asked to turn to cannot be reached from here: the computer finds that out by
            // the phone's absence and goes back, and it is still listed under the address it had.
            String text = origin.equals(movedTo)
                    ? "新线路没有连上。电脑会在 2 分钟内回到原来的线路，之后可以从这里重新打开它。"
                    : "电脑连接已断开。请确认电脑上的 Remote AI 已打开，然后重试；局域网直连时请检查是否在同一个 Wi-Fi。";
            if (origin.equals(movedTo)) movedFrom = movedTo = "";
            // A transient error leaves the page where it is, with a retry of its own: being
            // thrown back to the home screen loses the terminal that was open.
            if (connectionBanner != null && bannerText != null) {
                bannerText.setText(text);
                connectionBanner.setVisibility(View.VISIBLE);
                if (foreground) ticker.postDelayed(watch, 4000);
                return;
            }
            home(text);
        });
    }

    /**
     * Writes the app's look into the page's own storage. Pages of a computer that has not been updated know nothing of
     * pref() and read only that storage; this keeps them in the app's look too. When such a page has already drawn
     * itself in another skin, it is loaded once more.
     */
    private String lookScript(boolean terminal, boolean drawn) {
        String own = prefs.getString("look-termskin", ""), skin = terminal && !own.isEmpty() ? own : prefs.getString("look-skin", "paper");
        String grantsJson = ShellGrants.descriptorJson(versionName(), "apk-v2", new Bridge().canDictate(), watching());
        StringBuilder script = new StringBuilder("(function(){try{window.RemoteCliShellDescriptor=Object.freeze(").append(grantsJson).append(");var s=localStorage,was=s.getItem('rcli-skin')||'night';");
        for (String key : new String[]{"skin", "text", "font", "spacing", "cursor", "renderer"}) {
            String value = "skin".equals(key) ? skin : prefs.getString("look-" + key, "");
            if (value.matches("[a-z0-9]{1,16}")) script.append("s.setItem('rcli-").append(key).append("','").append(value).append("');");
        }
        // A page that asks the app (window.RemoteCliNative.pref) has drawn the right skin whatever its storage held.
        if (drawn) script.append("if(was!=='").append(skin).append("'&&!(window.RemoteCliNative&&RemoteCliNative.pref)&&!location.hash)location.reload();");
        return script.append("}catch(e){}})()").toString();
    }
    // (and, kept the same way for every computer: the AI its owner begins a conversation with, "newtool")
    private static final java.util.List<String> LOOK = java.util.Arrays.asList("skin", "termskin", "text", "font", "spacing", "cursor", "renderer", "readfont", "readsize", "readline", "newtool");
    private final Saver saver = new Saver(this);
    private final FilePicker filePicker = new FilePicker(this);
    @Override public void onUserInteraction() { super.onUserInteraction(); usedAt = android.os.SystemClock.elapsedRealtime(); }

    private volatile String dispatchWords = "";
    private final class Bridge {
        @JavascriptInterface public boolean canUploadFiles() { return true; }
        /** Declarative shell capability descriptor JSON (`grants`). */
        @JavascriptInterface public String grants() { return ShellGrants.descriptorJson(versionName(), "apk-v2", canDictate(), watching()); }
        /** Called by the console after double-rAF first paint to dismiss the splash cover seamlessly. */
        @JavascriptInterface public void pagePainted() { runOnUiThread(MainActivity.this::dismissPageCover); }
        /** Cached `/api/terminal` snapshot already fetched by Workbench so embedded pages render frame 1 with zero network wait. */
        @JavascriptInterface public String cachedSnapshot() { return bench == null ? "" : bench.cachedTerminalJson(currentComputerUrl, currentOrigin); }
        /** Returns a redacted 4-step network diagnostics summary for troubleshooting. */
        @JavascriptInterface public String diagnostics() {
            String saved = currentComputerUrl.isEmpty() ? currentOrigin : currentComputerUrl;
            String id = recordIdByUrl(saved);
            String summary = routes != null && !id.isEmpty() ? routes.activeRouteSummary(id, saved) : RouteSelector.labelOf(RouteSelector.classifyUrl(currentOrigin));
            return ShellGrants.formatDiagnosticsReport(computer(), saved, currentOrigin, summary, "", 1, "");
        }
        /** Subtle tactile feedback for embedded terminal keys and sheet controls, respecting system haptics. */
        @JavascriptInterface public void haptic(String kind) {
            final int code = "key".equals(kind) ? HapticFeedbackConstants.KEYBOARD_TAP
                : "confirm".equals(kind) && Build.VERSION.SDK_INT >= 23 ? HapticFeedbackConstants.CONTEXT_CLICK
                : HapticFeedbackConstants.CLOCK_TICK;
            runOnUiThread(() -> { if (web != null && "web".equals(screen)) web.performHapticFeedback(code); });
        }
        /** Puts text on the phone's clipboard, soon after a touch or key only: a page shown but not used cannot change it. */
        @JavascriptInterface public boolean copy(String text) {
            if (text == null || text.isEmpty() || text.length() > ShellGrants.CLIPBOARD_CHARS) return false;
            if (!foreground || android.os.SystemClock.elapsedRealtime() - usedAt > ShellGrants.CLIPBOARD_AFTER_USE_MS) return false;
            java.util.concurrent.FutureTask<Boolean> put = new java.util.concurrent.FutureTask<>(() -> {
                android.content.ClipboardManager clipboard = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                if (clipboard == null) return false;
                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("Remote AI", text));
                return true;
            });
            runOnUiThread(put);
            try { return put.get(1500, java.util.concurrent.TimeUnit.MILLISECONDS); } catch (Exception refused) { return false; }
        }
        /** Opens an http(s) link tapped in the terminal in the phone's browser. */
        @JavascriptInterface public void openUrl(String url) {
            if (url == null || !url.matches("(?i)https?://\\S{1,2048}")) return;
            runOnUiThread(() -> {
                try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); }
                catch (Exception ignored) { }
            });
        }
        // 终端按键条的自定义键：存应用偏好，App 升级与换连接线路都不丢（web 端有 localStorage 回退）。
        @JavascriptInterface public String termKeys() { return prefs.getString("term-keys", "[]"); }
        @JavascriptInterface public void termKeys(String json) {
            if (json == null || json.length() > 20000) return;
            try {
                // The page is not the owner of this store: keep only a small array of keys,
                // and write it at once so a pause or a process death cannot lose it.
                JSONArray keys = new JSONArray(json);
                if (keys.length() > 12) return;
                for (int i = 0; i < keys.length(); i++) {
                    Object key = keys.get(i);
                    if (!(key instanceof JSONObject) && !(key instanceof String)) return;
                }
                prefs.edit().putString("term-keys", json).commit();
            } catch (JSONException invalid) {
                // a page that sends something else keeps the keys it had
            }
        }
        @JavascriptInterface public void reminders() { runOnUiThread(MainActivity.this::reminderSettings); }
        @JavascriptInterface public String reminderStatus() { return MainActivity.this.reminderStatus(); }
        /** The system's speech recognizer; what was said goes into the page's message box. */
        @JavascriptInterface public void voice() { runOnUiThread(MainActivity.this::dictate); }
        /** Whether this phone has a speech recognizer of its own; without one the page does not offer the microphone. */
        @JavascriptInterface public boolean canDictate() {
            try { return new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).resolveActivity(getPackageManager()) != null; } catch (Exception unknown) { return false; }
        }
        /** The page tells the colour of its skin so the bars around it match. */
        @JavascriptInterface public void chrome(String color) {
            if (color == null || !color.matches("#[0-9a-fA-F]{6}")) return;
            final int shade = Color.parseColor(color);
            runOnUiThread(() -> { if (web == null || !"web".equals(screen)) return; bars(shade); web.setBackgroundColor(shade); });
        }
        /** Looks for a newer version of the app now; the answer comes as a short notice or a question. */
        @JavascriptInterface public boolean autoUpdate() { return updater != null && updater.automatic(); }
        @JavascriptInterface public void setAutoUpdate(boolean on) { runOnUiThread(() -> { if (updater != null) updater.automatic(on); }); }
        @JavascriptInterface public boolean previewUpdates() { return MainActivity.this.previewUpdates(); }
        @JavascriptInterface public void setPreviewUpdates(boolean on) { runOnUiThread(() -> { if (updater != null) updater.includePrereleases(on); }); }
        @JavascriptInterface public void update() { runOnUiThread(() -> { android.widget.Toast.makeText(MainActivity.this, "正在检查新版本…", android.widget.Toast.LENGTH_SHORT).show(); updater.check(true); }); }
        @JavascriptInterface public String version() { return versionName(); }
        /**
         * The look (skin, the terminal's own skin, text size, terminal font, line spacing, drawing) is kept by the app,
         * so that it is the same on every computer.
         */
        @JavascriptInterface public String pref(String key) {
            return LOOK.contains(key) ? prefs.getString("look-" + key, "") : "";
        }
        @JavascriptInterface public void setPref(String key, String value) {
            if (value == null || !LOOK.contains(key) || !value.matches("[a-z0-9]{1,16}")) return;
            // "app" gives the terminal's own skin up again
            if ("termskin".equals(key) && "app".equals(value)) prefs.edit().remove("look-termskin").apply();
            else prefs.edit().putString("look-" + key, value).apply();
        }
        /**
         * A file from the computer is kept on the phone: the page begins it, hands over its pieces as base64 text and
         * ends it. Each answers with nothing when it went well, else with what to tell the user; the end answers
         * with where the file is.
         */
        @JavascriptInterface public String saveStart(String name) { return saver.start(name); }
        @JavascriptInterface public String savePiece(String data) { return saver.piece(data); }
        @JavascriptInterface public String saveEnd() { return saver.finish(); }
        @JavascriptInterface public void saveCancel() { saver.cancel(); }
        /** Opens the file saved last with an app of the phone. */
        @JavascriptInterface public void openSaved() { runOnUiThread(() -> { if (!saver.open()) say("手机上没有能打开这种文件的应用，文件在“下载 / RemoteCLI”里"); }); }
        /**
         * The computer made another line ready and handed its page the address there, with a sign-in that works once
         * and the word to say on arrival (docs/PROTOCOL.md, "The program itself"). The app follows: it opens the page
         * for that at the new address. The computer stays listed under its old address until the page there says the
         * line was kept, so that a line the phone cannot reach changes nothing here.
         */
        @JavascriptInterface public void moved(String address, String ticket, String key) {
            final String to = clean(address), from = currentOrigin;
            if (to.isEmpty() || ticket == null || !ticket.matches("[A-Za-z0-9_-]{16,80}") || key == null || !key.matches("[a-f0-9]{32}")) return;
            runOnUiThread(() -> { movedFrom = from; movedTo = to; openPage(to, "", "/computer/#t=" + ticket + "&keep=" + key); });
        }
        /** The page at the new address: the computer has kept the line. From now on the computer is known by it. */
        @JavascriptInterface public void kept() {
            final String at = currentOrigin;
            runOnUiThread(() -> {
                if (movedTo.isEmpty() || !movedTo.equals(at)) return;
                try {
                    JSONArray list = MainActivity.this.computers(), now = new JSONArray();
                    boolean known = false;
                    for (int i = 0; i < list.length(); i++) known |= movedTo.equals(list.getJSONObject(i).optString("url"));
                    String discardedId = "";
                    for (int i = 0; i < list.length(); i++) {
                        JSONObject item = list.getJSONObject(i);
                        if (!movedFrom.equals(item.optString("url"))) now.put(item);
                        else if (!known) now.put(item.put("url", movedTo));
                        else { discardedId = item.optString("id"); uuRemote.forget(discardedId); toastMessage("新线路已有电脑记录，原记录的桌面关联已移除，请核对后重新关联。"); }
                    }
                    store(now); bench.forget(movedFrom, discardedId);
                } catch (Exception ignored) { }
                movedFrom = movedTo = "";
            });
        }
        /** Back to the workbench. disconnect is the name older pages call. */
        @JavascriptInterface public void home() { runOnUiThread(() -> MainActivity.this.home("")); }
        /**
         * The tabs at the foot of a computer's page are the app's: the page asks which of them the app has lists
         * for, and a press on one of those leads to that list (by the page's name of the tab).
         */
        @JavascriptInterface public String appTabs() { return "tasks,projects,me"; }        // (协作 is the page itself)
        /** How many computers 协作 can be for, and the choice of another one; `words`: what is written already goes along. */
        @JavascriptInterface public int computers() { return MainActivity.this.computers().length(); }
        @JavascriptInterface public void dispatchElsewhere(String words) {
            runOnUiThread(() -> pick("选择电脑", bench.reachable(), url -> { dispatchWords = words; together(url); }));
        }
        @JavascriptInterface public String dispatchWords() { String words = dispatchWords; dispatchWords = ""; return words; }
        @JavascriptInterface public void appPage(String tab) {
            final String key = Tabs.key(tab);
            if (key != null) runOnUiThread(() -> MainActivity.this.appPage(key));
        }
        /** The name this phone gave the computer whose pages are shown, for the line under the page's heading. */
        @JavascriptInterface public String computer() {
            JSONArray list = MainActivity.this.computers();
            for (int i = 0; i < list.length(); i++) {
                JSONObject one = list.optJSONObject(i);
                if (one != null && (currentComputerUrl.equals(one.optString("url")) || currentOrigin.equals(one.optString("url"))) && !one.optString("name").isEmpty()) return one.optString("name");
            }
            return host(currentComputerUrl.isEmpty() ? currentOrigin : currentComputerUrl);
        }
        @JavascriptInterface public void disconnect() { home(); }
        /** Removes the currently opened computer from this phone without needing its password. */
        @JavascriptInterface public void forgetCurrent() {
            final String target = currentComputerUrl.isEmpty() ? currentOrigin : currentComputerUrl;
            if (target != null && !target.isEmpty()) runOnUiThread(() -> confirmRemoveComputer(target));
        }
        /** The terminal page reports the finished work it has shown, so the workbench stops listing it as new. */
        @JavascriptInterface public void seen(String terminal, String at) {
            final String origin = currentComputerUrl.isEmpty() ? currentOrigin : currentComputerUrl;
            runOnUiThread(() -> { try { bench.markSeen(origin, terminal, Long.parseLong(at)); } catch (Exception invalid) { /* not a time */ } });
        }
    }

    private void dictate() {
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_PROMPT, "说出要输入的内容");
        try { startActivityForResult(intent, SPEECH); }
        catch (Exception missing) { say("这台手机没有系统语音识别，请用输入法的语音键"); }
    }
    private void say(String text) { if (web != null) web.evaluateJavascript("window.TerminalUI&&TerminalUI.error(" + JSONObject.quote(text) + ")", null); }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == FilePicker.REQUEST) { filePicker.result(result, data); return; }
        if (request != SPEECH || result != RESULT_OK || data == null || web == null || !"web".equals(screen)) return;
        ArrayList<String> heard = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
        if (heard != null && !heard.isEmpty()) web.evaluateJavascript("window.RemoteCliDictated&&RemoteCliDictated(" + JSONObject.quote(heard.get(0)) + ")", null);
    }

    @Override public void onBackPressed() {
        if ("home".equals(screen) && bench.tasks.back()) return;
        if ("computer".equals(screen)) { home(""); return; }
        if ("reminders".equals(screen)) { appPage("me"); return; }
        if ("scan".equals(screen) || "add".equals(screen)) { endScan(); home(""); return; }
        if ("web".equals(screen) && web != null && web.canGoBack()) { web.goBack(); return; }
        if ("web".equals(screen) && web != null) { home(""); return; }
        if (Tabs.has(screen) && !"home".equals(screen)) { appPage("home"); return; }
        super.onBackPressed();
    }
    @Override protected void onPause() { super.onPause(); foreground = false; bench.tasks.tidy.flush(); if (watching() && computers().length() > 0) Watcher.start(this); ticker.removeCallbacks(watch); bench.stop(); computerManagement.stop(); CookieManager.getInstance().flush(); if (web != null) web.onPause(); if (scanner != null) { endScan(); home(""); } }
    @Override protected void onResume() { super.onResume(); foreground = true; reprobeRoutes(true); if (watching()) Watcher.start(this, true); if (web != null && "web".equals(screen)) { web.onResume(); ticker.post(watch); ticker.postDelayed(() -> { if (foreground && "web".equals(screen) && web != null) web.evaluateJavascript("window.RemoteAiConsoleRefresh&&window.RemoteAiConsoleRefresh()", null); }, ShellGrants.FOREGROUND_DUAL_RACE_MS); } if (Tabs.has(screen)) bench.refresh(); if ("me".equals(screen)) appPages.refresh(); if ("computer".equals(screen)) computerManagement.refresh(); if ("reminders".equals(screen)) reminderSettings(); if (updater != null) updater.checkIfDue(); }
    @Override protected void onDestroy() { foreground = false; ticker.removeCallbacks(watch); bench.stop(); computerManagement.stop(); if (routes != null) routes.stopMonitoring(); net.shutdownNow(); if (updater != null) updater.stop(); if (web != null) { detachWeb(); web.destroy(); web = null; } super.onDestroy(); }
}
