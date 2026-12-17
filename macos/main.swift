// main.swift —— 人生工作台 macOS 原生应用入口、后端进程托管、主窗口、菜单栏与 JS 桥接。

import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler, WKUIDelegate {
    let projectRoot = findProjectRoot()
    var pythonProc: Process?
    var spawnedBackend = false

    var statusItem: NSStatusItem!
    var menuSummaryItem: NSMenuItem!
    var menuQuickFocusItem: NSMenuItem!
    var menuWarmupItem: NSMenuItem!
    var menuWorkIdleItem: NSMenuItem!
    var menuResumeIdleItem: NSMenuItem!
    var menuEndSessionItem: NSMenuItem!
    var mainWindow: NSWindow!
    var webView: WKWebView!
    var capsuleWindow: NSWindow!
    var capsuleView: CapsuleView!
    var showCapsule = true

    var currentPolicy: PolicyPayload?
    var screenLocked = false
    var tickTimer: Timer?
    var lastAlertedApp: String = ""
    var lastAlertTime: Date = .distantPast
    var lastPopupId: Int = 0
    var lastSafariCheckAt: Date = .distantPast
    var safariAutomationAlertShown = false

    var signalSources: [DispatchSourceSignal] = []

    // MARK: 生命周期

    func applicationDidFinishLaunching(_ notification: Notification) {
        ensureSingleInstance()
        setupSignalHandlers()
        WORKBENCH_SECRET = ensureWorkbenchSecret(root: projectRoot)
        startBackendIfNeeded()
        setupMenu()
        setupStatusBar()
        setupMainWindow()
        setupCapsuleWindow()
        setupObservers()

        refreshPolicy()
        tickTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.onTick()
        }
        RunLoop.current.add(tickTimer!, forMode: .common)
    }

    func setupSignalHandlers() {
        for sig in [SIGINT, SIGTERM] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler {
                NSApp.terminate(nil)
            }
            src.resume()
            signalSources.append(src)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        if spawnedBackend, let proc = pythonProc, proc.isRunning {
            proc.terminate()
            proc.waitUntilExit()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    func ensureSingleInstance() {
        guard let bid = Bundle.main.bundleIdentifier else { return }
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: bid)
            .filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
        if let existing = others.first {
            if #available(macOS 14.0, *) {
                existing.activate()
            } else {
                existing.activate(options: .activateIgnoringOtherApps)
            }
            NSApp.terminate(nil)
        }
    }

    // MARK: Python 后端托管

    func isBackendAlive() -> Bool {
        let sem = DispatchSemaphore(value: 0)
        var alive = false
        let url = BASE_URL.appendingPathComponent("api/health")
        var req = makeAuthorizedRequest(url, timeout: 0.4)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                alive = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 0.6)
        return alive
    }

    func startBackendIfNeeded() {
        if isBackendAlive() { return }
        guard let py = findPython3() else {
            let alert = NSAlert()
            alert.messageText = "找不到 Python 3"
            alert.informativeText = "请确认系统已安装 Python 3.10+（例如 /opt/homebrew/bin/python3）。"
            alert.runModal()
            NSApp.terminate(nil)
            return
        }

        let serverPath = projectRoot.appendingPathComponent("backend/server.py").path
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: py)
        proc.arguments = [serverPath]
        proc.currentDirectoryURL = projectRoot
        var env = ProcessInfo.processInfo.environment
        env["WORKBENCH_PORT"] = "\(SERVER_PORT)"
        env["WORKBENCH_SECRET"] = WORKBENCH_SECRET
        proc.environment = env

        do {
            try proc.run()
            pythonProc = proc
            spawnedBackend = true
        } catch {
            NSLog("Failed to launch python backend: \(error)")
        }

        for _ in 0..<20 {
            if isBackendAlive() { break }
            Thread.sleep(forTimeInterval: 0.2)
        }
    }

    // MARK: UI 与菜单初始化

    func setupMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "打开工作台", action: #selector(showMainWindow), keyEquivalent: "o"))
        appMenu.addItem(NSMenuItem(title: "正念呼吸", action: #selector(openBreatheWindow), keyEquivalent: "b"))
        appMenu.addItem(NSMenuItem(title: "刷新界面", action: #selector(reloadWebView), keyEquivalent: "r"))
        appMenu.addItem(NSMenuItem(title: "退出工作台", action: #selector(quitApp), keyEquivalent: "q"))
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenu.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "🔒 待命"

        let menu = NSMenu()
        menuSummaryItem = NSMenuItem(title: "今日专注 0m · 娱乐余 --", action: nil, keyEquivalent: "")
        menuSummaryItem.isEnabled = false
        menu.addItem(menuSummaryItem)
        menu.addItem(NSMenuItem.separator())

        menuQuickFocusItem = NSMenuItem(title: "⚡ 一键专注 25m", action: #selector(quickFocusAction), keyEquivalent: "")
        menuQuickFocusItem.target = self
        menu.addItem(menuQuickFocusItem)

        menuWarmupItem = NSMenuItem(title: "🌱 5 分钟热身起步（无缝续跑）", action: #selector(warmupFocusAction), keyEquivalent: "")
        menuWarmupItem.target = self
        menu.addItem(menuWarmupItem)

        menuWorkIdleItem = NSMenuItem(title: "⏸ 工作暂歇 (Idle)", action: #selector(workIdleAction), keyEquivalent: "")
        menuWorkIdleItem.target = self
        menuWorkIdleItem.isHidden = true
        menu.addItem(menuWorkIdleItem)

        menuResumeIdleItem = NSMenuItem(title: "▶️ 恢复原专注", action: #selector(resumeIdleAction), keyEquivalent: "")
        menuResumeIdleItem.target = self
        menuResumeIdleItem.isHidden = true
        menu.addItem(menuResumeIdleItem)

        menuEndSessionItem = NSMenuItem(title: "🏁 结束本轮专注", action: #selector(endSessionAction), keyEquivalent: "")
        menuEndSessionItem.target = self
        menuEndSessionItem.isHidden = true
        menu.addItem(menuEndSessionItem)

        menu.addItem(NSMenuItem.separator())
        let breatheItem = NSMenuItem(title: "🌬️ 正念呼吸（稳住情绪）", action: #selector(openBreatheWindow), keyEquivalent: "")
        breatheItem.target = self
        menu.addItem(breatheItem)

        let openItem = NSMenuItem(title: "打开工作台", action: #selector(showMainWindow), keyEquivalent: "")
        openItem.target = self
        menu.addItem(openItem)

        let capItem = NSMenuItem(title: "切换迷你悬浮条", action: #selector(toggleCapsule), keyEquivalent: "")
        capItem.target = self
        menu.addItem(capItem)

        menu.addItem(NSMenuItem.separator())
        let quitItem = NSMenuItem(title: "退出工作台", action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
    }

    @objc func quickFocusAction() {
        postJSON("api/mode/quick-focus", payload: ["minutes": 25, "warmup": false]) { [weak self] in
            self?.refreshPolicy()
        }
    }

    @objc func warmupFocusAction() {
        postJSON("api/mode/quick-focus", payload: ["minutes": 5, "warmup": true]) { [weak self] in
            self?.refreshPolicy()
        }
    }

    @objc func workIdleAction() {
        postJSON("api/mode/work-idle", payload: [:]) { [weak self] in
            self?.refreshPolicy()
        }
    }

    @objc func resumeIdleAction() {
        postJSON("api/mode/resume-idle", payload: ["resume_previous": true]) { [weak self] in
            self?.refreshPolicy()
        }
    }

    @objc func endSessionAction() {
        postJSON("api/mode/rest-free", payload: [:]) { [weak self] in
            self?.refreshPolicy()
        }
    }

    func setupMainWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1240, height: 820)
        mainWindow = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        mainWindow.title = "人生工作台 · Life Workbench"
        mainWindow.titlebarAppearsTransparent = true
        mainWindow.titleVisibility = .hidden
        mainWindow.backgroundColor = .windowBackgroundColor
        mainWindow.minSize = NSSize(width: 920, height: 620)
        mainWindow.delegate = self
        mainWindow.center()
        mainWindow.isReleasedWhenClosed = false

        let container = NSView(frame: rect)
        container.autoresizingMask = [.width, .height]
        container.autoresizesSubviews = true

        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "workbench")
        webView = WKWebView(frame: container.bounds, configuration: config)
        webView.uiDelegate = self
        webView.autoresizingMask = [.width, .height]
        container.addSubview(webView)

        let dragHeight: CGFloat = 40
        let trafficClearance: CGFloat = 74
        let dragView = TitlebarDragView(frame: NSRect(
            x: trafficClearance,
            y: container.bounds.height - dragHeight,
            width: container.bounds.width - trafficClearance,
            height: dragHeight
        ))
        dragView.autoresizingMask = [.width, .minYMargin]
        container.addSubview(dragView, positioned: .above, relativeTo: webView)

        mainWindow.contentView = container

        let cacheTypes: Set<String> = [
            WKWebsiteDataTypeDiskCache,
            WKWebsiteDataTypeMemoryCache,
            WKWebsiteDataTypeOfflineWebApplicationCache,
        ]
        WKWebsiteDataStore.default().removeData(ofTypes: cacheTypes, modifiedSince: .distantPast) { [weak self] in
            DispatchQueue.main.async {
                var req = URLRequest(url: BASE_URL, cachePolicy: .reloadIgnoringLocalCacheData)
                req.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
                self?.webView.load(req)
            }
        }
        showMainWindow()
    }

    func setupCapsuleWindow() {
        let rect = NSRect(x: 0, y: 0, width: 176, height: 34)
        capsuleWindow = NSWindow(
            contentRect: rect,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        capsuleWindow.isOpaque = false
        capsuleWindow.backgroundColor = .clear
        capsuleWindow.hasShadow = true
        capsuleWindow.level = .floating
        capsuleWindow.collectionBehavior = [.canJoinAllSpaces, .ignoresCycle]

        capsuleView = CapsuleView(frame: rect)
        capsuleView.onClick = { [weak self] in self?.showMainWindow() }
        capsuleWindow.contentView = capsuleView

        if let f = (NSScreen.screens.first ?? NSScreen.main)?.visibleFrame {
            capsuleWindow.setFrameOrigin(NSPoint(x: f.maxX - 196, y: f.maxY - 46))
        }
        capsuleWindow.orderOut(nil)
    }

    // MARK: 窗口与菜单交互

    @objc func showMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        mainWindow.makeKeyAndOrderFront(nil)
    }

    @objc func openBreatheWindow() {
        showMainWindow()
        webView.evaluateJavaScript("window.LW?.switchTab?.('breathe')", completionHandler: nil)
    }

    @objc func reloadWebView() {
        webView.reloadFromOrigin()
    }

    @objc func toggleCapsule() {
        showCapsule.toggle()
        updateCapsuleVisibility()
    }

    @objc func quitApp() {
        DispatchQueue.main.async {
            if self.currentPolicy?.strict_locked_now == true {
                let alert = NSAlert()
                alert.messageText = "严格锁生效中"
                alert.informativeText = "当前专注或强制冷却尚未结束，已启用严格锁限制退出。若确有紧急事务，请在工作台申请「紧急通行（需填理由）」。"
                alert.addButton(withTitle: "知道了")
                alert.runModal()
                self.showMainWindow()
                return
            }
            NSApp.terminate(nil)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "人生工作台"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "请确认"
        alert.informativeText = message
        alert.addButton(withTitle: "确认")
        alert.addButton(withTitle: "取消")
        let res = alert.runModal() == .alertFirstButtonReturn
        completionHandler(res)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if currentPolicy?.keep_workbench_front == true {
            return false
        }
        mainWindow.orderOut(nil)
        return false
    }

    // MARK: JS Bridge

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let dict = message.body as? [String: Any],
              let type = dict["type"] as? String else { return }
        if type == "refreshPolicy" {
            refreshPolicy()
        } else if type == "bringToFront" {
            showMainWindow()
        } else if type == "quitApp" {
            quitApp()
        } else if type == "revealFile", let path = dict["path"] as? String {
            let url = URL(fileURLWithPath: path)
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else if type == "openFocusSettings" {
            if let url = URL(string: "x-apple.systempreferences:com.apple.Focus-Settings.extension") {
                NSWorkspace.shared.open(url)
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
