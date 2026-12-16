// Filler Cutter's own window (16 Dec 2026, like the Voice Maker): starts the Filler Cutter from the
// copies inside the app, then shows its pages in this window instead of a browser tab.
// Interviews: Movies > Filler Cutter Files (made the first time, with its To delete folder).
// Quitting stops the Filler Cutter it started; if a job is running it asks first.
import Cocoa
import WebKit

let res = Bundle.main.resourceURL!
let home = FileManager.default.homeDirectoryForCurrentUser
let port = Int(ProcessInfo.processInfo.environment["FILLER_CUTTER_PORT"] ?? "") ?? 4181
let base = URL(string: "http://127.0.0.1:\(port)/")!
let logURL = home.appendingPathComponent("Library/Logs/Filler Cutter.log")
let dataURL = home.appendingPathComponent("Library/Application Support/Filler Cutter")
let light = NSColor(srgbRed: 0xe7/255, green: 0xe4/255, blue: 0xdf/255, alpha: 1)
let dark = NSColor(srgbRed: 0x21/255, green: 0x1f/255, blue: 0x1d/255, alpha: 1)

/// One small request to the Filler Cutter, waiting at most `wait` seconds.
func fetch(_ path: String, wait: Double = 1) -> Data? {
    var req = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: wait)
    req.setValue("127.0.0.1:\(port)", forHTTPHeaderField: "Host")
    var out: Data?
    let done = DispatchSemaphore(value: 0)
    URLSession.shared.dataTask(with: req) { d, r, _ in
        if (r as? HTTPURLResponse)?.statusCode == 200 { out = d }
        done.signal()
    }.resume()
    _ = done.wait(timeout: .now() + wait + 0.5)
    return out
}

func jobRunning() -> Bool {
    guard let d = fetch("/api/state"), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
          let p = j["progress"] as? [String: Any] else { return false }
    return (p["running"] as? Bool) ?? false
}

/// Stops a process and everything it started (the job's own helpers too).
func stopTree(_ pid: Int32) {
    let ps = Process()
    ps.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
    ps.arguments = ["-P", String(pid)]
    let pipe = Pipe(); ps.standardOutput = pipe
    try? ps.run(); ps.waitUntilExit()
    let kids = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    for k in kids.split(separator: "\n") { if let c = Int32(k) { stopTree(c) } }
    kill(pid, SIGTERM)
}

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, NSWindowDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?          // only set when this window started the Filler Cutter
    var quitting = false

    func applicationWillFinishLaunching(_ n: Notification) {
        NSApp.setActivationPolicy(.regular)
        if let icon = NSImage(contentsOf: res.appendingPathComponent("Filler Cutter.icns")) { NSApp.applicationIconImage = icon }
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        makeMenu()
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        // the title bar follows the page's Light / Dark switch
        let watch = """
        (function(){ const send = () => window.webkit.messageHandlers.fc.postMessage(document.documentElement.className || "light");
          new MutationObserver(send).observe(document.documentElement, {attributes: true, attributeFilter: ["class"]}); send(); })();
        """
        cfg.userContentController.addUserScript(WKUserScript(source: watch, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        cfg.userContentController.add(self, name: "fc")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.setValue(false, forKey: "drawsBackground")
        web.navigationDelegate = self
        web.uiDelegate = self

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Filler Cutter"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isRestorable = false
        window.minSize = NSSize(width: 900, height: 600)
        window.contentView = web
        window.delegate = self
        window.setFrameAutosaveName("Filler Cutter window")
        if !window.setFrameUsingName("Filler Cutter window") { window.center() }
        paint("light")
        web.loadHTMLString("""
            <html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
            background:#e7e4df;font:500 15px/1 ui-monospace,Menlo,monospace;letter-spacing:.2em;color:#ff6a1f">STARTING…</body></html>
            """, baseURL: nil)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.global().async { self.start() }
    }

    /// Starts the Filler Cutter (unless one is already running on this port), then shows its first page.
    func start() {
        if fetch("/", wait: 0.5) == nil {
            let fm = FileManager.default
            try? fm.createDirectory(at: dataURL, withIntermediateDirectories: true)
            try? fm.createDirectory(at: home.appendingPathComponent("Movies/Filler Cutter Files/To delete"), withIntermediateDirectories: true)
            try? fm.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            let speakers = dataURL.appendingPathComponent("speakers.json")
            if !fm.fileExists(atPath: speakers.path) {
                try? fm.copyItem(at: res.appendingPathComponent("app/speakers.json"), to: speakers)
            }
            let py = res.appendingPathComponent("python/bin/python3.14")
            var env = ProcessInfo.processInfo.environment
            env["PYTHONHOME"] = res.appendingPathComponent("python").path
            env["PYTHONNOUSERSITE"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["FILLERCUT_PY"] = py.path
            env["FILLERCUT_DATA"] = dataURL.path
            env["FILLERCUT_WHISPER"] = res.appendingPathComponent("models/whisper-large-v3-int8").path
            env["FILLERCUT_W2V"] = res.appendingPathComponent("models/word-timing/w2v.npz").path
            env["HF_HUB_OFFLINE"] = "1"
            env["PATH"] = res.appendingPathComponent("bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
            fm.createFile(atPath: logURL.path, contents: nil)
            let log = try? FileHandle(forWritingTo: logURL)
            let p = Process()
            p.executableURL = py
            p.arguments = ["-m", "app", "--port", String(port)]
            p.currentDirectoryURL = res.appendingPathComponent("app")
            p.environment = env
            p.standardOutput = log; p.standardError = log
            do { try p.run(); server = p } catch { }
            for _ in 0..<120 { if fetch("/", wait: 0.5) != nil { break }; Thread.sleep(forTimeInterval: 0.25) }
        }
        let up = fetch("/", wait: 1) != nil
        DispatchQueue.main.async {
            if up { self.web.load(URLRequest(url: base)) } else { self.failed() }
        }
    }

    func failed() {
        let a = NSAlert()
        a.messageText = "Filler Cutter didn't start."
        a.informativeText = "The details are in your Library > Logs > Filler Cutter.log. Send a screenshot of this to Claude."
        a.alertStyle = .warning
        a.addButton(withTitle: "OK")
        a.runModal()
        quitting = true
        NSApp.terminate(nil)
    }

    func paint(_ theme: String) {
        let isDark = theme.contains("dark")
        window.appearance = NSAppearance(named: isDark ? .darkAqua : .aqua)
        window.backgroundColor = isDark ? dark : light
    }

    func userContentController(_ uc: WKUserContentController, didReceive m: WKScriptMessage) {
        if let t = m.body as? String { paint(t) }
    }

    // Links that leave the Filler Cutter open in the normal browser.
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = a.request.url, let h = u.host, !["127.0.0.1", "localhost"].contains(h) {
            NSWorkspace.shared.open(u); decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    func webView(_ w: WKWebView, createWebViewWith c: WKWebViewConfiguration, for a: WKNavigationAction, windowFeatures f: WKWindowFeatures) -> WKWebView? {
        if let u = a.request.url { NSWorkspace.shared.open(u) }
        return nil
    }

    // The page's own pop-ups (for example "Name this layout" on Angle switching).
    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage msg: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = msg; a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage msg: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = msg; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ w: WKWebView, runJavaScriptTextInputPanelWithPrompt msg: String, defaultText: String?, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = msg; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.window.initialFirstResponder = field
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { w.reload() }

    // Closing the window quits, after the same check.
    func windowShouldClose(_ s: NSWindow) -> Bool { NSApp.terminate(nil); return false }

    func applicationShouldTerminate(_ s: NSApplication) -> NSApplication.TerminateReply {
        if quitting || server == nil { return .terminateNow }
        if jobRunning() {
            let a = NSAlert()
            a.messageText = "An interview is still being worked on."
            a.informativeText = "If you quit now, it stops part-way. Next time, press Try again on that interview to finish it."
            a.alertStyle = .warning
            a.addButton(withTitle: "Keep working")
            a.addButton(withTitle: "Quit anyway")
            if a.runModal() == .alertFirstButtonReturn { return .terminateCancel }
        }
        return .terminateNow
    }

    func applicationWillTerminate(_ n: Notification) {
        if let p = server, p.isRunning { stopTree(p.processIdentifier) }
    }

    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows v: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }

    @objc func reloadPage(_ sender: Any?) { web.reload() }
    @objc func openFolder(_ sender: Any?) {
        NSWorkspace.shared.open(home.appendingPathComponent("Movies/Filler Cutter Files"))
    }

    func makeMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Filler Cutter", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Filler Cutter", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Filler Cutter", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let fileItem = NSMenuItem(); main.addItem(fileItem)
        let file = NSMenu(title: "File")
        file.addItem(withTitle: "Open Filler Cutter Files Folder", action: #selector(openFolder(_:)), keyEquivalent: "o")
        fileItem.submenu = file
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload Page", action: #selector(reloadPage(_:)), keyEquivalent: "r")
        viewItem.submenu = view
        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimise", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
