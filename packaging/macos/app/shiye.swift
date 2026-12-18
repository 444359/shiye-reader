import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var serverProcess: Process?
    var logHandle: FileHandle?
    var isTerminating = false
    var starting = false
    var externalServicesRunning = false
    var activePort = 0

    let portMin = 8765
    let portMax = 8775

    var baseURL: URL { URL(string: "http://127.0.0.1:\(activePort)/")! }

    var supportDir: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Shiye", isDirectory: true)
    }
    var dataDir: URL { supportDir.appendingPathComponent("data", isDirectory: true) }
    var runtimePython: URL { supportDir.appendingPathComponent("runtime/python/bin/python3") }

    // MARK: - lifecycle
    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        ensureServerAndLoad()
        ensureExternalServices()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !window.isVisible { window.makeKeyAndOrderFront(nil) }
        NSApp.activate(ignoringOtherApps: true)
        if webView.url == nil { ensureServerAndLoad() }
        ensureExternalServices()
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if isTerminating { return .terminateNow }
        isTerminating = true
        var port = activePort
        if port == 0 { port = findExistingShiye() ?? 0 }
        if port != 0, let url = URL(string: "http://127.0.0.1:\(port)/api/shutdown") {
            var req = URLRequest(url: url)
            req.httpMethod = "POST"
            req.timeoutInterval = 1.5
            let sem = DispatchSemaphore(value: 0)
            URLSession.shared.dataTask(with: req) { _, _, _ in sem.signal() }.resume()
            _ = sem.wait(timeout: .now() + 2.0)
        }
        if let p = serverProcess {
            let deadline = Date().addingTimeInterval(2.0)
            while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        }
        return .terminateNow
    }

    // MARK: - UI
    func buildMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 拾页", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "隐藏 拾页", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "退出 拾页", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "显示")
        let reloadItem = NSMenuItem(title: "重新载入", action: #selector(reloadPage), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)
        viewItem.submenu = viewMenu

        NSApp.mainMenu = mainMenu
    }

    func buildWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1120, height: 800)
        window = NSWindow(contentRect: rect,
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "拾页"
        window.center()
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.setFrameAutosaveName("ShiyeMainWindow")

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        window.contentView!.addSubview(webView)
    }

    func windowWillClose(_ notification: Notification) {
        // Closing the window keeps the app in the Dock; click the icon to reopen.
    }

    // MARK: - external services (Tailscale + Windows handoff station)

    func logExternal(_ message: String) {
        let fm = FileManager.default
        let dir = dataDir
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent("app-launch.log")
        if !fm.fileExists(atPath: url.path) { fm.createFile(atPath: url.path, contents: nil) }
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let line = "\(df.string(from: Date())) [shell] \(message)\n"
        if let fh = try? FileHandle(forWritingTo: url) {
            fh.seekToEndOfFile()
            if let data = line.data(using: .utf8) { fh.write(data) }
            try? fh.close()
        }
    }

    func runCommand(_ executable: String, _ arguments: [String], timeout: TimeInterval = 4.0) -> String {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: executable)
        proc.arguments = arguments
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        do {
            try proc.run()
        } catch {
            return ""
        }
        let deadline = Date().addingTimeInterval(timeout)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if proc.isRunning { proc.terminate() }
        proc.waitUntilExit()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        return String(data: data, encoding: .utf8) ?? ""
    }

    func findTailscaleCLI() -> String? {
        let candidates = [
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            "/usr/local/bin/tailscale",
            "/opt/homebrew/bin/tailscale",
            "/usr/bin/tailscale"
        ]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            return path
        }
        let found = runCommand("/bin/sh", ["-lc", "command -v tailscale"], timeout: 2.0)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if !found.isEmpty, found.hasPrefix("/"), FileManager.default.isExecutableFile(atPath: found) {
            return found
        }
        return nil
    }

    func tailscaleIPv4() -> String {
        guard let cli = findTailscaleCLI() else { return "" }
        let output = runCommand(cli, ["ip", "-4"], timeout: 3.0)
        for raw in output.split(whereSeparator: { $0 == "\n" || $0 == "\r" }) {
            let line = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if line.hasPrefix("100.") { return line }
        }
        return ""
    }

    func tailscaleAppRunning() -> Bool {
        return NSWorkspace.shared.runningApplications.contains { app in
            if let bundle = app.bundleIdentifier?.lowercased(), bundle.contains("tailscale") { return true }
            if let name = app.localizedName?.lowercased(), name.contains("tailscale") { return true }
            return false
        }
    }

    func ensureTailscale() -> String {
        var ip = tailscaleIPv4()
        if !tailscaleAppRunning() {
            logExternal("Tailscale app not running; opening Tailscale")
            _ = runCommand("/usr/bin/open", ["-g", "-a", "Tailscale"], timeout: 4.0)
        }
        if !ip.isEmpty {
            logExternal("tailscale ip=\(ip)")
            return ip
        }
        logExternal("tailscale not connected; trying tailscale up")
        if let cli = findTailscaleCLI() {
            _ = runCommand(cli, ["up"], timeout: 6.0)
        }
        for _ in 0..<16 {
            ip = tailscaleIPv4()
            if !ip.isEmpty {
                logExternal("tailscale ip=\(ip)")
                return ip
            }
            Thread.sleep(forTimeInterval: 0.5)
        }
        logExternal("tailscale unavailable")
        return ""
    }

    func httpOK(_ url: URL, timeout: TimeInterval) -> Bool {
        var ok = false
        let sem = DispatchSemaphore(value: 0)
        var req = URLRequest(url: url)
        req.timeoutInterval = timeout
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 { ok = true }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + timeout + 0.5)
        return ok
    }

    func checkHandoffReachable() {
        let env = ProcessInfo.processInfo.environment["SHIYE_HANDOFF_URL"]
            ?? UserDefaults.standard.string(forKey: "shiye.handoffURL")
            ?? "http://100.104.139.48:8780"
        let base = env.hasSuffix("/") ? String(env.dropLast()) : env
        guard let url = URL(string: base + "/api/state") else { return }
        for attempt in 1...3 {
            if httpOK(url, timeout: 2.0) {
                logExternal("handoff reachable at \(base)")
                return
            }
            if attempt < 3 { Thread.sleep(forTimeInterval: 0.8) }
        }
        logExternal("handoff unreachable at \(base)")
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            if !self.window.isVisible { return }
            let alert = NSAlert()
            alert.messageText = "未连接到 Windows 交接站"
            alert.informativeText = "无法访问 \(base)。请确认 Windows 上的拾页已打开（会自动启动 Tailscale 和交接站）；本机阅读不受影响。"
            alert.addButton(withTitle: "好")
            alert.beginSheetModal(for: self.window, completionHandler: nil)
        }
    }

    func ensureExternalServices() {
        if externalServicesRunning { return }
        externalServicesRunning = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            _ = self.ensureTailscale()
            self.checkHandoffReachable()
            DispatchQueue.main.async { self.externalServicesRunning = false }
        }
    }

    @objc func reloadPage() {
        if webView.url == nil { ensureServerAndLoad() } else { webView.reload() }
    }

    // MARK: - server discovery
    func checkHealth(port: Int, timeout: TimeInterval = 0.5) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { return false }
        var ok = false
        let sem = DispatchSemaphore(value: 0)
        var req = URLRequest(url: url)
        req.timeoutInterval = timeout
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200,
               let d = data,
               let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
               let app = obj["app"] as? String, app == "shiye" {
                ok = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + timeout + 0.3)
        return ok
    }

    func findExistingShiye() -> Int? {
        for p in portMin...portMax where checkHealth(port: p, timeout: 0.3) {
            return p
        }
        return nil
    }

    func ensureServerAndLoad() {
        if starting { return }
        starting = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            if let p = self.findExistingShiye() {
                DispatchQueue.main.async { self.activePort = p; self.starting = false; self.loadPage() }
                return
            }
            self.launchServer()
            let deadline = Date().addingTimeInterval(30)
            while Date() < deadline {
                if let p = self.findExistingShiye() {
                    DispatchQueue.main.async { self.activePort = p; self.starting = false; self.loadPage() }
                    return
                }
                Thread.sleep(forTimeInterval: 0.3)
            }
            DispatchQueue.main.async {
                self.starting = false
                let alert = NSAlert()
                alert.messageText = "拾页无法启动"
                alert.informativeText = "内置服务未在 30 秒内就绪（端口 \(self.portMin)-\(self.portMax)），请查看 ~/Library/Application Support/Shiye/data/app-launch.log"
                alert.runModal()
            }
        }
    }

    func loadPage() {
        if activePort == 0 { ensureServerAndLoad(); return }
        if webView.url == nil {
            webView.load(URLRequest(url: baseURL))
        } else {
            webView.reload()
        }
    }

    func launchServer() {
        let fm = FileManager.default
        let data = dataDir
        try? fm.createDirectory(at: data, withIntermediateDirectories: true)

        let py = runtimePython
        if !fm.isExecutableFile(atPath: py.path) {
            let tar = Bundle.main.resourceURL!.appendingPathComponent("python-runtime.tar.gz")
            let rt = supportDir.appendingPathComponent("runtime")
            try? fm.createDirectory(at: rt, withIntermediateDirectories: true)
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/tar")
            p.arguments = ["-xzf", tar.path, "-C", rt.path]
            try? p.run()
            p.waitUntilExit()
        }

        guard let appDir = Bundle.main.resourceURL?.appendingPathComponent("app") else { return }
        let serverPy = appDir.appendingPathComponent("server.py")
        guard fm.isExecutableFile(atPath: py.path), fm.fileExists(atPath: serverPy.path) else { return }

        let proc = Process()
        proc.executableURL = py
        proc.arguments = [serverPy.path, "--no-browser"]
        proc.currentDirectoryURL = appDir
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUTF8"] = "1"
        env["SHIYE_DATA_DIR"] = data.path
        proc.environment = env

        let logURL = data.appendingPathComponent("app-launch.log")
        if !fm.fileExists(atPath: logURL.path) { fm.createFile(atPath: logURL.path, contents: nil) }
        if let fh = try? FileHandle(forWritingTo: logURL) {
            fh.seekToEndOfFile()
            proc.standardOutput = fh
            proc.standardError = fh
            self.logHandle = fh
        }

        proc.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.serverProcess = nil
                if !self.isTerminating {
                    NSApp.terminate(nil)
                }
            }
        }
        do {
            try proc.run()
            self.serverProcess = proc
        } catch {
            NSLog("failed to launch server: \(error)")
        }
    }

    // MARK: - WKUIDelegate / WKNavigationDelegate
    func webView(_ webView: WKWebView,
                 runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: self.window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, navigationAction.targetFrame == nil {
            webView.load(URLRequest(url: url))
        }
        return nil
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
