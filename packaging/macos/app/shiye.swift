import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var serverProcess: Process?
    var logHandle: FileHandle?
    var isTerminating = false
    var starting = false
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
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !window.isVisible { window.makeKeyAndOrderFront(nil) }
        NSApp.activate(ignoringOtherApps: true)
        if webView.url == nil { ensureServerAndLoad() }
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
