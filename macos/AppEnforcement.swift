// AppEnforcement.swift —— 系统事件监听、策略轮询、桌面应用护栏与 Safari AppleScript 网页兜底拦截。

import Cocoa
import CoreGraphics

extension AppDelegate {
    func setupObservers() {
        NSWorkspace.shared.notificationCenter.addObserver(
            self,
            selector: #selector(onAppActivated(_:)),
            name: NSWorkspace.didActivateApplicationNotification,
            object: nil
        )
        NSWorkspace.shared.notificationCenter.addObserver(
            self,
            selector: #selector(onScreenSleep),
            name: NSWorkspace.screensDidSleepNotification,
            object: nil
        )
        DistributedNotificationCenter.default().addObserver(
            self,
            selector: #selector(onScreenLock),
            name: NSNotification.Name("com.apple.screenIsLocked"),
            object: nil
        )
        DistributedNotificationCenter.default().addObserver(
            self,
            selector: #selector(onScreenUnlock),
            name: NSNotification.Name("com.apple.screenIsUnlocked"),
            object: nil
        )
    }

    @objc func onScreenSleep() {
        screenLocked = true
        postIdle(seconds: 0, locked: true)
    }

    @objc func onScreenLock() {
        screenLocked = true
        postIdle(seconds: 0, locked: true)
    }

    @objc func onScreenUnlock() {
        screenLocked = false
        postIdle(seconds: 0, locked: false)
    }

    @objc func onAppActivated(_ note: Notification) {
        guard let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication else { return }
        enforceApp(app, fromSwitch: true)
        if let policy = currentPolicy, applyKeepFrontLevel(policy) {
            showMainWindow()
        }
    }

    func onTick() {
        let idle = currentHIDIdleSeconds()
        postIdle(seconds: idle, locked: screenLocked)
        refreshPolicy()

        if let front = NSWorkspace.shared.frontmostApplication {
            enforceApp(front, fromSwitch: false)
        }
    }

    func currentHIDIdleSeconds() -> Double {
        let types: [CGEventType] = [
            .mouseMoved, .leftMouseDown, .rightMouseDown,
            .keyDown, .flagsChanged, .scrollWheel,
        ]
        return types.map {
            CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: $0)
        }.min() ?? 0.0
    }

    func postJSON(_ path: String, payload: [String: Any], completion: (() -> Void)? = nil) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        var req = makeAuthorizedRequest(BASE_URL.appendingPathComponent(path), timeout: 2.0)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = data
        URLSession.shared.dataTask(with: req) { _, _, _ in
            if let completion {
                DispatchQueue.main.async { completion() }
            }
        }.resume()
    }

    func postIdle(seconds: Double, locked: Bool) {
        postJSON("api/idle", payload: ["idle_seconds": seconds, "screen_locked": locked])
    }

    func postTelemetry(
        appName: String? = nil,
        url: String? = nil,
        blocked: Bool,
        seconds: Double,
        source: String,
        action: String? = nil,
        bundleId: String? = nil
    ) {
        var payload: [String: Any] = ["blocked": blocked, "seconds": seconds, "source": source]
        if let appName { payload["app_name"] = appName }
        if let url { payload["url"] = url }
        if let action { payload["action"] = action }
        if let bundleId, !bundleId.isEmpty { payload["bundle_id"] = bundleId }
        postJSON("api/telemetry", payload: payload)
    }

    func refreshPolicy() {
        var req = makeAuthorizedRequest(BASE_URL.appendingPathComponent("api/policy"), timeout: 1.0)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            guard let self, let data,
                  let policy = try? JSONDecoder().decode(PolicyPayload.self, from: data) else { return }
            DispatchQueue.main.async {
                self.applyPolicy(policy)
            }
        }.resume()
    }

    func applyPolicy(_ policy: PolicyPayload) {
        let prevMode = currentPolicy?.mode
        let prevRestKind = currentPolicy?.rest_kind
        currentPolicy = policy

        let menuText: String
        let capsuleText: String
        let accent: NSColor
        let totalKm = policy.accumulated_km ?? 0.0
        let kmTag = fmtCompactKm(totalKm)

        switch policy.mode {
        case "focus":
            let icon: String
            if policy.is_warmup == true {
                icon = "🌱"
            } else {
                switch policy.visual_theme {
                case "hsr":
                    icon = "🚄"
                case "highway":
                    icon = "🚗"
                default:
                    icon = "✈️"
                }
            }
            let remStr = fmtRemainShort(policy.remaining_seconds)
            menuText = policy.is_warmup == true ? "\(icon) 热身 \(remStr)" : "\(icon) \(remStr)·\(kmTag)"
            capsuleText = policy.is_warmup == true ? "\(icon) 热身 \(remStr)" : "\(icon) \(remStr) · \(kmTag)"
            accent = NSColor(srgbRed: 0.20, green: 0.83, blue: 0.60, alpha: 1)
        case "play":
            menuText = "🎮 \(fmtClock(policy.remaining_seconds))"
            capsuleText = menuText
            accent = NSColor(srgbRed: 0.98, green: 0.44, blue: 0.52, alpha: 1)
        case "rest":
            switch policy.rest_kind ?? "free" {
            case "cooldown":
                let rem = max(0, policy.planned_seconds - policy.active_seconds)
                menuText = "☕ 冷却 \(fmtRemainShort(rem))"
                capsuleText = "☕ \(fmtClock(rem))"
                accent = NSColor(srgbRed: 0.22, green: 0.74, blue: 0.97, alpha: 1)
            case "forced":
                menuText = "☕ 休息 \(fmtClock(policy.active_seconds))"
                capsuleText = menuText
                accent = NSColor(srgbRed: 0.22, green: 0.74, blue: 0.97, alpha: 1)
            case "idle":
                menuText = "💤 离座休息"
                capsuleText = menuText
                accent = NSColor.gray
            default:
                menuText = totalKm > 0 ? "☕ 休息·\(kmTag)" : "☕ 休息中"
                capsuleText = menuText
                accent = NSColor(srgbRed: 0.96, green: 0.62, blue: 0.04, alpha: 1)
            }
        default:
            menuText = totalKm > 0 ? "☕ 休息·\(kmTag)" : "☕ 休息中"
            capsuleText = menuText
            accent = NSColor(srgbRed: 0.96, green: 0.62, blue: 0.04, alpha: 1)
        }

        statusItem.button?.title = menuText
        updateStatusMenu(policy)
        capsuleView.text = capsuleText
        capsuleView.accent = accent
        capsuleView.needsDisplay = true
        updateCapsuleVisibility()

        if applyKeepFrontLevel(policy) {
            showMainWindow()
        }

        let wasFloating = (prevMode == "rest" && (prevRestKind == "cooldown" || prevRestKind == "forced"))
        let enteredFloatingRest = policy.keep_workbench_front && !wasFloating
        let finishedToRest = prevMode != nil && prevMode != "rest" && policy.mode == "rest"
        if let pop = policy.popup, pop.id != lastPopupId {
            lastPopupId = pop.id
            NSSound(named: "Glass")?.play()
            showMainWindow()
        } else if enteredFloatingRest || finishedToRest {
            showMainWindow()
        }
    }

    func updateStatusMenu(_ policy: PolicyPayload) {
        let focusStr = fmtMinutesSummary(policy.today_focus_seconds ?? 0)
        let goalStr = fmtMinutesSummary(policy.daily_goal_seconds ?? 14400)
        let playStr = fmtMinutesSummary(policy.play_remaining_seconds ?? 0)
        menuSummaryItem?.title = "今日专注 \(focusStr) / \(goalStr) · 娱乐余 \(playStr)"

        let canLaunchFocus = policy.mode == "rest" && (policy.rest_kind ?? "free") != "cooldown"
        menuQuickFocusItem?.isHidden = !canLaunchFocus
        if let tripTitle = policy.active_trip_title, !tripTitle.isEmpty {
            let shortTrip = tripTitle.count > 16 ? String(tripTitle.prefix(16)) + "…" : tripTitle
            menuQuickFocusItem?.title = "⚡ 继续行程（\(shortTrip) · 25m）"
        } else {
            menuQuickFocusItem?.title = "⚡ 一键专注 25m"
        }
        menuWarmupItem?.isHidden = !canLaunchFocus
        menuWorkIdleItem?.isHidden = policy.mode != "focus"
        menuResumeIdleItem?.isHidden = policy.can_resume_idle != true

        let canEndFocus = policy.mode == "focus" && policy.strict_locked_now != true
        let canEndPlay = policy.mode == "play"
        menuEndSessionItem?.isHidden = !(canEndFocus || canEndPlay)
        if canEndPlay {
            menuEndSessionItem?.title = "☕ 结束娱乐，回到休息"
        } else {
            menuEndSessionItem?.title = "🏁 结束本轮专注"
        }
    }

    func updateCapsuleVisibility() {
        guard let mode = currentPolicy?.mode else {
            capsuleWindow.orderOut(nil)
            return
        }
        if showCapsule && (mode == "focus" || mode == "play") {
            capsuleWindow.orderFrontRegardless()
        } else {
            capsuleWindow.orderOut(nil)
        }
    }

    /// 置顶护栏期间：前台是通讯软件时把主窗口降回普通层级，避免工作台盖住聊天窗口；
    /// 其余情况保持置顶。返回值表示是否需要把工作台窗口拉到前台。
    @discardableResult
    func applyKeepFrontLevel(_ policy: PolicyPayload) -> Bool {
        guard policy.keep_workbench_front else {
            mainWindow.level = .normal
            return false
        }
        let front = NSWorkspace.shared.frontmostApplication
        let frontIsSelf = front?.processIdentifier == ProcessInfo.processInfo.processIdentifier
        let frontIsComms = !frontIsSelf && appMatches(front?.localizedName ?? "", rules: policy.comms_apps)
        mainWindow.level = frontIsComms ? .normal : .floating
        return !frontIsComms
    }

    func isAppAllowed(_ appName: String, policy: PolicyPayload) -> (allowed: Bool, forceQuit: Bool) {
        if SYSTEM_PROTECTED_APPS.contains(appName) {
            return (true, false)
        }
        if policy.emergency_pass_active == true {
            return (true, false)
        }
        let fq = appMatches(appName, rules: policy.force_quit_apps)

        if policy.mode == "standby" || policy.mode == "rest" || policy.mode == "idle" {
            return (appMatches(appName, rules: policy.comms_apps), fq)
        }

        if policy.mode == "focus" {
            if appMatches(appName, rules: policy.global_blacklist_apps) {
                return (false, fq)
            }
            guard let preset = policy.preset else {
                return (appMatches(appName, rules: policy.comms_apps), fq)
            }
            if (preset.include_comms ?? true) && appMatches(appName, rules: policy.comms_apps) {
                return (true, false)
            }
            let isBrowser = appMatches(appName, rules: policy.browsers)
            let appRule = preset.app_rule_type ?? preset.rule_type ?? "whitelist"
            if appRule == "whitelist" {
                if isBrowser {
                    return (preset.allow_browsers ?? true, fq)
                }
                return (appMatches(appName, rules: preset.allowed_apps), fq)
            } else {
                if isBrowser && !(preset.allow_browsers ?? true) {
                    return (false, fq)
                }
                return (!appMatches(appName, rules: preset.blocked_apps), fq)
            }
        }

        if policy.mode == "play" {
            if let preset = policy.preset, appMatches(appName, rules: preset.blocked_apps) {
                return (false, fq)
            }
            return (true, false)
        }

        return (false, fq)
    }

    func enforceApp(_ app: NSRunningApplication, fromSwitch: Bool) {
        if app.processIdentifier == ProcessInfo.processInfo.processIdentifier {
            return
        }
        guard let policy = currentPolicy else { return }
        let rawName = (app.localizedName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let bundleId = app.bundleIdentifier ?? ""
        let appName = !rawName.isEmpty ? rawName : (!bundleId.isEmpty ? bundleId : "PID:\(app.processIdentifier)")

        let check = isAppAllowed(appName, policy: policy)
        if !check.allowed {
            if check.forceQuit {
                app.forceTerminate()
            } else {
                app.hide()
            }
            showMainWindow()

            let now = Date()
            if fromSwitch || appName != lastAlertedApp || now.timeIntervalSince(lastAlertTime) > 2.0 {
                lastAlertedApp = appName
                lastAlertTime = now
                postTelemetry(
                    appName: appName,
                    blocked: true,
                    seconds: 0,
                    source: "host",
                    action: check.forceQuit ? "force_quit" : "hide",
                    bundleId: bundleId
                )
            }
            return
        }

        if !fromSwitch {
            postTelemetry(appName: appName, blocked: false, seconds: 1.0, source: "host")

            if appName.lowercased().contains("safari") && Date().timeIntervalSince(lastSafariCheckAt) >= 1.5 {
                lastSafariCheckAt = Date()
                checkSafariTab(policy: policy)
            }
        }
    }

    func checkSafariTab(policy: PolicyPayload) {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self else { return }
            let script = NSAppleScript(source: "tell application \"Safari\" to if (count of documents) > 0 then get URL of front document")
            var err: NSDictionary?
            guard let res = script?.executeAndReturnError(&err), let urlStr = res.stringValue, !urlStr.isEmpty else {
                if let code = err?[NSAppleScript.errorNumber] as? Int, code == -1743 {
                    self.reportSafariAutomationDenied()
                }
                return
            }

            guard var comps = URLComponents(url: BASE_URL.appendingPathComponent("api/evaluate-url"), resolvingAgainstBaseURL: false) else { return }
            comps.queryItems = [URLQueryItem(name: "url", value: urlStr)]
            guard let evalURL = comps.url else { return }

            let sem = DispatchSemaphore(value: 0)
            var verdict: EvalURLResult?
            URLSession.shared.dataTask(with: makeAuthorizedRequest(evalURL, timeout: 1.0)) { data, _, _ in
                if let data {
                    verdict = try? JSONDecoder().decode(EvalURLResult.self, from: data)
                }
                sem.signal()
            }.resume()
            _ = sem.wait(timeout: .now() + 1.0)

            guard let v = verdict else { return }
            if !v.allowed {
                self.postTelemetry(url: urlStr, blocked: true, seconds: 0, source: "safari", action: "redirect")
                guard var bComps = URLComponents(url: BASE_URL.appendingPathComponent("blocked.html"), resolvingAgainstBaseURL: false) else { return }
                bComps.queryItems = [
                    URLQueryItem(name: "domain", value: v.domain ?? ""),
                    URLQueryItem(name: "url", value: urlStr),
                    URLQueryItem(name: "reason", value: v.reason ?? ""),
                    URLQueryItem(name: "mode", value: policy.mode),
                ]
                let blockURL = bComps.url?.absoluteString ?? BASE_URL.absoluteString
                let escaped = blockURL.replacingOccurrences(of: "\"", with: "\\\"")
                let redirect = NSAppleScript(source: "tell application \"Safari\" to if (count of documents) > 0 then set URL of front document to \"\(escaped)\"")
                redirect?.executeAndReturnError(nil)
            } else {
                self.postTelemetry(url: urlStr, blocked: false, seconds: 2.0, source: "safari")
            }
        }
    }

    /// Safari 自动化权限被拒时提示一次，避免网页护栏静默失效
    func reportSafariAutomationDenied() {
        DispatchQueue.main.async {
            if self.safariAutomationAlertShown { return }
            self.safariAutomationAlertShown = true
            let alert = NSAlert()
            alert.messageText = "Safari 网页护栏未授权"
            alert.informativeText = "工作台需要「自动化」权限才能读取并拦截 Safari 标签页。请在 系统设置 → 隐私与安全性 → 自动化 中，允许「人生工作台」控制 Safari。"
            alert.addButton(withTitle: "知道了")
            alert.runModal()
        }
    }
}
