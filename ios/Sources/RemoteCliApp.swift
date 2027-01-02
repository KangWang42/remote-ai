import SwiftUI

@main
struct RemoteCliApp: App {
    @StateObject private var store = ComputerStore()

    init() {
        let defaults = UserDefaults.standard
        // 2.13.0: the plain look is the look; whoever was given the pixel one is taken out of it once.
        if !defaults.bool(forKey: "rcli.plainThemeApplied") {
            if (defaults.string(forKey: "rcli.pref.skin") ?? "pixel") == "pixel" { defaults.set("paper", forKey: "rcli.pref.skin") }
            defaults.set(true, forKey: "rcli.plainThemeApplied")
        }
    }

    var body: some Scene {
        WindowGroup {
            HomeView(store: store)
                .onOpenURL { url in
                    if let parsed = PairingLink.parse(url.absoluteString) {
                        store.upsert(name: parsed.name, url: parsed.url, password: parsed.password)
                    }
                }
        }
    }
}

struct ActiveSessionTarget: Identifiable {
    let id = UUID()
    let computer: ComputerRecord
    let origin: String
    let path: String
    let password: String
}

struct HomeView: View {
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage("rcli.pref.skin") private var skin = "paper"
    private var pixel: Bool { skin == "pixel" }
    private let paper = Color(red: 246/255, green: 238/255, blue: 220/255)
    private let panel = Color(red: 1, green: 250/255, blue: 240/255)
    private let teal = Color(red: 19/255, green: 108/255, blue: 112/255)
    @ObservedObject var store: ComputerStore
    @State private var showScanner = false
    @State private var showManualAdd = false
    @State private var manualName = ""
    @State private var manualUrl = ""
    @State private var manualPassword = ""
    @State private var addError = ""
    @State private var activeTarget: ActiveSessionTarget?
    @State private var pagePainted = false
    @State private var diagnosticsText: String? = nil
    @State private var openingId: String?
    @State private var chromeColor: Color = Color(uiColor: .systemBackground)

    var body: some View {
        NavigationStack {
            mainContent
                .background(pixel ? paper.ignoresSafeArea() : Color.clear.ignoresSafeArea())
                .navigationTitle("Remote AI")
                .toolbar { toolbarContent }
                .task {
                    await store.refreshAll()
                }
                .onChange(of: scenePhase) { nextPhase in
                    if nextPhase == .active {
                        Task {
                            if let active = activeTarget {
                                await store.reviveOnForeground(for: active.computer)
                            } else {
                                await store.refreshAll()
                            }
                        }
                    }
                }
                .alert(
                    "连接诊断",
                    isPresented: Binding(
                        get: { diagnosticsText != nil },
                        set: { if !$0 { diagnosticsText = nil } }
                    )
                ) {
                    Button("复制诊断信息") {
                        if let text = diagnosticsText {
                            UIPasteboard.general.string = text
                        }
                        diagnosticsText = nil
                    }
                    Button("关闭", role: .cancel) { diagnosticsText = nil }
                } message: {
                    Text(diagnosticsText ?? "")
                }
                .fullScreenCover(isPresented: $showScanner) {
                    scannerCover
                }
                .sheet(isPresented: $showManualAdd) {
                    manualAddSheet
                }
                .fullScreenCover(item: $activeTarget) { target in
                    activeSessionCover(target)
                }
        }
        .tint(pixel ? teal : nil)
        .preferredColorScheme(pixel ? .light : nil)
    }

    @ViewBuilder
    private var mainContent: some View {
        if store.computers.isEmpty {
            emptyState
        } else {
            computerList
        }
    }

    private var computerList: some View {
        List {
            Section {
                ForEach(store.computers) { computer in
                    ComputerRow(
                        computer: computer,
                        state: store.states[computer.id],
                        opening: openingId == computer.id,
                        onOpenConsole: { open(computer, path: "/console/") },
                        onOpenClassic: { open(computer, path: "/") },
                        onDiagnose: {
                            Task {
                                diagnosticsText = await store.diagnose(computer)
                            }
                        }
                    )
                    .listRowBackground(pixel ? panel : nil)
                    .swipeActions(edge: .trailing) {
                        Button(role: .destructive) {
                            store.remove(computer)
                        } label: {
                            Label("移除", systemImage: "trash")
                        }
                    }
                }
            } header: {
                if pixel, let path = Bundle.main.path(forResource: "village-day", ofType: "webp"),
                   let image = UIImage(contentsOfFile: path) {
                    Image(uiImage: image).resizable().interpolation(.none)
                        .scaledToFit().frame(maxWidth: 440)
                        .overlay(Rectangle().stroke(teal, lineWidth: 1))
                        .accessibilityHidden(true)
                }
                Text("我的电脑")
            } footer: {
                Text("点击电脑直接进入统一总控台（支持 Diff 审查、Worktree 隔离、多 AI 工具与动态主题）；长按可切换经典移动视图。")
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(pixel ? .hidden : .automatic)
        .refreshable {
            await store.refreshAll()
        }
    }

    @ToolbarContentBuilder
    private var toolbarContent: some ToolbarContent {
        ToolbarItem(placement: .navigationBarLeading) {
            Button {
                Task { await store.refreshAll() }
            } label: {
                Image(systemName: "arrow.clockwise")
            }
            .accessibilityLabel("刷新状态")
        }
        ToolbarItem(placement: .navigationBarTrailing) {
            Menu {
                Button {
                    showScanner = true
                } label: {
                    Label("扫码连接电脑", systemImage: "qrcode.viewfinder")
                }
                Button {
                    addError = ""
                    showManualAdd = true
                } label: {
                    Label("手动输入地址", systemImage: "keyboard")
                }
            } label: {
                Image(systemName: "plus.circle.fill")
                    .font(.title3)
            }
        }
    }

    private var scannerCover: some View {
        ScannerView(
            onCode: { raw in
                showScanner = false
                if let parsed = PairingLink.parse(raw),
                   let saved = store.upsert(name: parsed.name, url: parsed.url, password: parsed.password) {
                    open(saved, path: "/console/")
                } else {
                    addError = "未识别到有效的 Remote AI 连接二维码"
                    showManualAdd = true
                }
            },
            onCancel: {
                showScanner = false
            }
        )
        .ignoresSafeArea()
    }

    private func activeSessionCover(_ target: ActiveSessionTarget) -> some View {
        ZStack {
            chromeColor.ignoresSafeArea()
            ConsoleWebView(
                origin: target.origin,
                path: target.path,
                computerId: target.computer.id,
                computerName: target.computer.name,
                password: target.password,
                onHome: {
                    activeTarget = nil
                    pagePainted = false
                    Task { await store.refreshAll() }
                },
                onThemeColor: { uiColor in
                    chromeColor = Color(uiColor: uiColor)
                },
                onPagePainted: {
                    withAnimation(.easeOut(duration: 0.14)) {
                        pagePainted = true
                    }
                }
            )
            .ignoresSafeArea(.container, edges: .bottom)

            if !pagePainted {
                chromeColor
                    .ignoresSafeArea()
                    .overlay(ProgressView().tint(.secondary))
                    .allowsHitTesting(false)
                    .transition(.opacity)
            }
        }
        .task(id: target.id) {
            pagePainted = false
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            withAnimation(.easeOut(duration: 0.14)) {
                pagePainted = true
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 18) {
            Image(systemName: "desktopcomputer")
                .font(.system(size: 52))
                .foregroundStyle(.tint)
            Text("连接你的电脑")
                .font(.title2.bold())
            Text("在电脑上打开 Remote AI，点击“扫码”按钮，用 iPhone 扫描二维码即可自动多路由直连并打开总控台。")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 28)
            VStack(spacing: 10) {
                Button {
                    showScanner = true
                } label: {
                    Label("扫码连接电脑", systemImage: "qrcode.viewfinder")
                        .frame(maxWidth: 260)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)

                Button {
                    addError = ""
                    showManualAdd = true
                } label: {
                    Text("手动输入地址与密码")
                        .frame(maxWidth: 260)
                }
                .buttonStyle(.bordered)
                .controlSize(.large)
            }
            .padding(.top, 6)
        }
        .padding()
    }

    private var manualAddSheet: some View {
        NavigationStack {
            Form {
                Section("连接信息") {
                    TextField("名称（可选，例如 工作台电脑）", text: $manualName)
                    TextField("地址（例如 https://... 或 http://192.168.1.10:8722）", text: $manualUrl)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("访问密码", text: $manualPassword)
                }
                if !addError.isEmpty {
                    Section {
                        Text(addError)
                            .foregroundStyle(.red)
                            .font(.footnote)
                    }
                }
            }
            .navigationTitle("添加电脑")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { showManualAdd = false }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("连接") {
                        let cleaned = RouteNormalizer.clean(manualUrl)
                        guard !cleaned.isEmpty else {
                            addError = "请输入有效的 http:// 或 https:// 地址（不能使用 127.0.0.1）"
                            return
                        }
                        if let saved = store.upsert(name: manualName, url: cleaned, password: manualPassword) {
                            manualName = ""
                            manualUrl = ""
                            manualPassword = ""
                            showManualAdd = false
                            open(saved, path: "/console/")
                        }
                    }
                    .disabled(manualUrl.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }

    private func open(_ computer: ComputerRecord, path: String) {
        openingId = computer.id
        Task {
            var picked = await store.selectBestOrigin(for: computer)
            let token = await store.ensureAuthenticated(origin: picked.origin, record: computer, isLocal: picked.isLocal)
            if token == nil && picked.origin.caseInsensitiveCompare(computer.url) != .orderedSame {
                picked = (computer.url, computer.displayHost, nil, false)
                _ = await store.ensureAuthenticated(origin: picked.origin, record: computer, isLocal: false)
            }
            let pw = store.password(for: computer, isLocalDirect: picked.isLocal)
            openingId = nil
            activeTarget = ActiveSessionTarget(computer: computer, origin: picked.origin, path: path, password: pw)
        }
    }
}

private struct ComputerRow: View {
    let computer: ComputerRecord
    let state: ComputerLiveState?
    let opening: Bool
    let onOpenConsole: () -> Void
    let onOpenClassic: () -> Void
    let onDiagnose: () -> Void

    var body: some View {
        Button(action: onOpenConsole) {
            HStack(spacing: 12) {
                Circle()
                    .fill((state?.online ?? false) ? Color.green : Color.secondary.opacity(0.4))
                    .frame(width: 10, height: 10)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(computer.name)
                            .font(.headline)
                            .foregroundStyle(.primary)
                        if let v = state?.version, !v.isEmpty {
                            Text("v\(v)")
                                .font(.caption2)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.secondary.opacity(0.14), in: Capsule())
                                .foregroundStyle(.secondary)
                        }
                    }
                    HStack(spacing: 6) {
                        Text(state?.activeRouteLabel.isEmpty == false ? state!.activeRouteLabel : computer.displayHost)
                        if let ms = state?.latencyMs {
                            Text("· \(ms)ms")
                        }
                        if let running = state?.runningCount, running > 0 {
                            Text("· \(running) 运行中")
                                .foregroundStyle(.blue)
                        }
                        if let confirm = state?.confirmCount, confirm > 0 {
                            Text("· \(confirm) 待确认")
                                .foregroundStyle(.orange)
                        }
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }
                Spacer()
                if opening {
                    ProgressView()
                } else {
                    Image(systemName: "chevron.right")
                        .font(.caption.bold())
                        .foregroundStyle(.tertiary)
                }
            }
            .padding(.vertical, 4)
        }
        .contextMenu {
            Button("打开总控台", action: onOpenConsole)
            Button("打开经典移动视图", action: onOpenClassic)
            Button("网络诊断", action: onDiagnose)
        }
    }
}
