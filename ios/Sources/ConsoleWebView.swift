import SwiftUI
import UIKit
import WebKit

/// Full-screen WKWebView hosting the unified Remote AI Console (/console/) or classic UI (/)
/// with a native window.RemoteCliNative bridge for haptics, skin sync, and returning to multi-computer list.
struct ConsoleWebView: UIViewRepresentable {
    let origin: String
    let path: String
    let computerId: String
    let computerName: String
    let password: String
    let onHome: () -> Void
    let onThemeColor: (UIColor) -> Void
    var onPagePainted: (() -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(
            computerId: computerId,
            computerName: computerName,
            onHome: onHome,
            onThemeColor: onThemeColor,
            onPagePainted: onPagePainted
        )
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.allowsInlineMediaPlayback = true
        config.defaultWebpagePreferences.allowsContentJavaScript = true

        let controller = WKUserContentController()
        controller.add(context.coordinator, name: "remotecli")

        let initialSkin = UserDefaults.standard.string(forKey: "rcli.pref.skin") ?? "pixel"
        let escapedName = computerName.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'")
        let escapedSkin = initialSkin.replacingOccurrences(of: "'", with: "")
        let appVersion = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "2.10.0"
        let escapedVersion = appVersion.replacingOccurrences(of: "'", with: "")
        let initialSeenJson = Self.safeSeenJson(forKey: Self.seenDefaultsKey(computerId))
        let shim = """
        (function() {
          var prefs = { skin: '\(escapedSkin)' };
          var seenMap = \(initialSeenJson);
          window.RemoteCliShellDescriptor = Object.freeze({
            platform: 'ios',
            shellVersion: '\(escapedVersion)',
            bundleGeneration: 'ios-v2',
            grants: [
              'native.storage',
              'native.clipboard',
              'native.haptics',
              'native.file.share',
              'native.file.pick',
              'native.qr.scan',
              'native.route.select',
              'native.terminal.keyrail',
              'native.pdf.view'
            ]
          });
          try {
            var stored = localStorage.getItem('rcli-skin');
            if (!prefs.skin && stored) prefs.skin = stored;
          } catch (e) {}
          function send(action, payload) {
            try { window.webkit.messageHandlers.remotecli.postMessage(Object.assign({ action: action }, payload || {})); } catch (e) {}
          }
          window.RemoteCliNative = {
            home: function() { send('home'); },
            disconnect: function() { send('home'); },
            computer: function() { return '\(escapedName)'; },
            haptic: function(kind) { send('haptic', { kind: kind || 'tick' }); },
            chrome: function(color) { send('chrome', { color: color || '' }); },
            openUrl: function(url) { send('openUrl', { url: url || '' }); },
            copy: function(text) { send('copy', { text: String(text || '') }); return true; },
            pagePainted: function() { send('pagePainted'); },
            grants: function() { return JSON.stringify(window.RemoteCliShellDescriptor); },
            pref: function(key) { return prefs[key] || ''; },
            setPref: function(key, value) { prefs[key] = String(value || ''); send('setPref', { key: key, value: String(value || '') }); },
            seenMap: function() { try { return JSON.stringify(seenMap); } catch (e) { return '{}'; } },
            saveSeenMap: function(json) {
              try {
                var parsed = JSON.parse(String(json || '{}'));
                if (parsed && typeof parsed === 'object') {
                  seenMap = parsed;
                  send('saveSeenMap', { json: JSON.stringify(seenMap) });
                }
              } catch (e) {}
            },
            seen: function(terminal, at) {
              var id = String(terminal || '');
              var n = Number(at) || Date.now();
              if (!id || !(n > 0)) return;
              if ((seenMap[id] || 0) < n) seenMap[id] = n;
              var tk = 't:' + id;
              if ((seenMap[tk] || 0) < n) seenMap[tk] = n;
              send('seen', { terminal: id, at: String(Math.floor(n)) });
            },
            version: function() { return '\(escapedVersion)'; },
            canUploadFiles: function() { return true; },
            canDictate: function() { return false; }
          };
        })();
        """
        controller.addUserScript(WKUserScript(source: shim, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        config.userContentController = controller

        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.allowsBackForwardNavigationGestures = false
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.isOpaque = false
        web.backgroundColor = .systemBackground

        loadTarget(in: web)
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {
        context.coordinator.onHome = onHome
        context.coordinator.onThemeColor = onThemeColor
        context.coordinator.onPagePainted = onPagePainted
    }

    private func loadTarget(in webView: WKWebView) {
        let cleanOrigin = origin.hasSuffix("/") ? String(origin.dropLast()) : origin
        var urlString = cleanOrigin + path
        if !password.isEmpty,
           let encoded = password.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
            urlString += "#p=\(encoded)"
        }
        if let url = URL(string: urlString) {
            webView.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
        }
    }

    private static func seenDefaultsKey(_ computerId: String) -> String {
        "rcli.seen.\(computerId.isEmpty ? "default" : computerId)"
    }

    private static func sanitizeSeen(_ raw: [String: Any]) -> [String: Double] {
        var clean: [String: Double] = [:]
        for (key, value) in raw {
            guard !key.isEmpty, key.count <= 128 else { continue }
            let num: Double?
            if let d = value as? Double { num = d }
            else if let i = value as? Int { num = Double(i) }
            else if let n = value as? NSNumber { num = n.doubleValue }
            else if let s = value as? String { num = Double(s) }
            else { num = nil }
            if let v = num, v.isFinite, v > 0 {
                clean[key] = max(clean[key] ?? 0, v)
            }
        }
        if clean.count > 400 {
            let kept = clean.sorted { $0.value > $1.value }.prefix(300)
            clean = Dictionary(uniqueKeysWithValues: kept.map { ($0.key, $0.value) })
        }
        return clean
    }

    private static func encodeSeen(_ map: [String: Double]) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: map, options: []),
              let text = String(data: data, encoding: .utf8) else {
            return "{}"
        }
        return text
            .replacingOccurrences(of: "</", with: "<\\/")
            .replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
    }

    private static func loadSeenDict(forKey key: String) -> [String: Double] {
        guard let raw = UserDefaults.standard.string(forKey: key),
              let data = raw.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return [:]
        }
        return sanitizeSeen(obj)
    }

    private static func safeSeenJson(forKey key: String) -> String {
        encodeSeen(loadSeenDict(forKey: key))
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        let computerId: String
        let computerName: String
        var onHome: () -> Void
        var onThemeColor: (UIColor) -> Void
        var onPagePainted: (() -> Void)?

        init(computerId: String, computerName: String, onHome: @escaping () -> Void, onThemeColor: @escaping (UIColor) -> Void, onPagePainted: (() -> Void)? = nil) {
            self.computerId = computerId
            self.computerName = computerName
            self.onHome = onHome
            self.onThemeColor = onThemeColor
            self.onPagePainted = onPagePainted
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any],
                  let action = body["action"] as? String else { return }
            switch action {
            case "home":
                onHome()
            case "haptic":
                let kind = body["kind"] as? String ?? "tick"
                let style: UIImpactFeedbackGenerator.FeedbackStyle = kind == "confirm" ? .medium : .light
                UIImpactFeedbackGenerator(style: style).impactOccurred()
            case "setPref":
                if let key = body["key"] as? String, let val = body["value"] as? String, !key.isEmpty {
                    UserDefaults.standard.set(val, forKey: "rcli.pref.\(key)")
                }
            case "saveSeenMap":
                if let raw = body["json"] as? String, raw.utf8.count <= 65536,
                   let data = raw.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    let defaultsKey = ConsoleWebView.seenDefaultsKey(computerId)
                    var merged = ConsoleWebView.loadSeenDict(forKey: defaultsKey)
                    for (k, v) in ConsoleWebView.sanitizeSeen(obj) {
                        merged[k] = max(merged[k] ?? 0, v)
                    }
                    let encoded = ConsoleWebView.encodeSeen(ConsoleWebView.sanitizeSeen(merged))
                    UserDefaults.standard.set(encoded, forKey: defaultsKey)
                }
            case "seen":
                if let terminal = body["terminal"] as? String, !terminal.isEmpty, terminal.count <= 64,
                   let atRaw = body["at"] as? String, let at = Double(atRaw), at.isFinite, at > 0 {
                    let defaultsKey = ConsoleWebView.seenDefaultsKey(computerId)
                    var merged = ConsoleWebView.loadSeenDict(forKey: defaultsKey)
                    merged[terminal] = max(merged[terminal] ?? 0, at)
                    merged["t:\(terminal)"] = max(merged["t:\(terminal)"] ?? 0, at)
                    let encoded = ConsoleWebView.encodeSeen(ConsoleWebView.sanitizeSeen(merged))
                    UserDefaults.standard.set(encoded, forKey: defaultsKey)
                }
            case "chrome":
                if let hex = body["color"] as? String, let color = UIColor(hexString: hex) {
                    onThemeColor(color)
                }
            case "pagePainted":
                DispatchQueue.main.async { [weak self] in
                    self?.onPagePainted?()
                }
            case "copy":
                // Only the computer's own pages: a preview of a reply's HTML runs in a frame without an origin.
                if let text = body["text"] as? String, !text.isEmpty, text.utf8.count <= 4_194_304,
                   !message.frameInfo.securityOrigin.host.isEmpty,
                   message.frameInfo.securityOrigin.host == message.webView?.url?.host {
                    UIPasteboard.general.string = text
                }
            case "openUrl":
                if let raw = body["url"] as? String, let url = URL(string: raw),
                   let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" {
                    UIApplication.shared.open(url)
                }
            default:
                break
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = navigationAction.request.url else {
                decisionHandler(.allow)
                return
            }
            if navigationAction.targetFrame == nil,
               let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" {
                UIApplication.shared.open(url)
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }
    }
}

private extension UIColor {
    convenience init?(hexString: String) {
        let hex = hexString.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
        guard hex.count == 6, let int = UInt64(hex, radix: 16) else { return nil }
        let r = CGFloat((int >> 16) & 0xFF) / 255.0
        let g = CGFloat((int >> 8) & 0xFF) / 255.0
        let b = CGFloat(int & 0xFF) / 255.0
        self.init(red: r, green: g, blue: b, alpha: 1.0)
    }
}
