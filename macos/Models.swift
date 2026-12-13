// Models.swift —— macOS 宿主共享常量、策略载荷结构体、路径定位与文本格式化工具。

import Cocoa

let SERVER_PORT = Int(ProcessInfo.processInfo.environment["WORKBENCH_PORT"] ?? "") ?? 18421
let BASE_URL = URL(string: "http://127.0.0.1:\(SERVER_PORT)")!

// 与后端共享的密钥：后端据此校验本机调用方，避免其他进程占用端口后接管护栏
var WORKBENCH_SECRET = ""

func ensureWorkbenchSecret(root: URL) -> String {
    let path = root.appendingPathComponent("data/.workbench-secret")
    if let existing = try? String(contentsOf: path, encoding: .utf8) {
        let trimmed = existing.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
    }
    var bytes = [UInt8](repeating: 0, count: 32)
    arc4random_buf(&bytes, bytes.count)
    let secret = Data(bytes).base64EncodedString()
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
    try? FileManager.default.createDirectory(at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
    try? secret.write(to: path, atomically: true, encoding: .utf8)
    try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
    return secret
}

func makeAuthorizedRequest(_ url: URL, timeout: TimeInterval) -> URLRequest {
    var req = URLRequest(url: url, timeoutInterval: timeout)
    req.setValue(WORKBENCH_SECRET, forHTTPHeaderField: "X-Workbench-Secret")
    return req
}

let SYSTEM_PROTECTED_APPS: Set<String> = [
    "loginwindow",
    "NotificationCenter",
    "ControlCenter",
    "SystemUIServer",
    "ScreenSaverEngine",
    "UserNotificationCenter",
    "SecurityAgent",
    "CoreServicesUIAgent",
    "Spotlight",
    "universalAccessAuthWarn",
    "Dock",
]

struct PolicyPreset: Codable {
    let id: String
    let name: String
    let mode_scope: String
    let app_rule_type: String?
    let web_rule_type: String?
    let rule_type: String?
    let include_comms: Bool?
    let allow_browsers: Bool?
    let allowed_apps: [String]
    let blocked_apps: [String]
    let allowed_domains: [String]
    let blocked_domains: [String]
}

struct PolicyPayload: Codable {
    let mode: String
    let rest_kind: String?
    let preset_id: String?
    let preset_name: String?
    let title: String?
    let visual_theme: String?
    let planned_seconds: Int
    let active_seconds: Int
    let remaining_seconds: Int
    let is_warmup: Bool?
    let warmup_upgraded: Bool?
    let trip_done_km: Double?
    let passport_km: Double?
    let accumulated_km: Double?
    let active_trip_title: String?
    let active_trip_goal: String?
    let today_focus_seconds: Int?
    let daily_goal_seconds: Int?
    let play_remaining_seconds: Int?
    let can_resume_idle: Bool?
    let play_locked: Bool
    let strict_mode: Bool?
    let strict_locked_now: Bool?
    let emergency_pass_active: Bool?
    let browsers: [String]
    let comms_apps: [String]
    let global_blacklist_apps: [String]
    let global_blacklist_domains: [String]
    let force_quit_apps: [String]
    let preset: PolicyPreset?
    let keep_workbench_front: Bool
    let allow_only_comms: Bool
    let popup: PopupPayload?
}

struct PopupPayload: Codable {
    let id: Int
    let kind: String
    let title: String
    let message: String
}

struct EvalURLResult: Codable {
    let allowed: Bool
    let domain: String?
    let reason: String?
}

func findProjectRoot() -> URL {
    let fm = FileManager.default
    var candidates: [URL] = []

    let execURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
    var cursor = execURL.deletingLastPathComponent()
    for _ in 0..<5 {
        candidates.append(cursor)
        cursor = cursor.deletingLastPathComponent()
    }
    candidates.append(URL(fileURLWithPath: fm.currentDirectoryPath))

    for dir in candidates {
        let serverFile = dir.appendingPathComponent("backend/server.py")
        if fm.fileExists(atPath: serverFile.path) {
            return dir
        }
    }
    return URL(fileURLWithPath: fm.currentDirectoryPath)
}

func findPython3() -> String? {
    let candidates = [
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]
    for c in candidates where FileManager.default.isExecutableFile(atPath: c) {
        return c
    }
    return nil
}

func appMatches(_ appName: String, rules: [String]) -> Bool {
    let low = appName.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if low.isEmpty { return false }
    for entry in rules {
        let r = entry.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if r.isEmpty { continue }
        if r.hasSuffix("*") {
            let prefix = String(r.dropLast())
            if low.hasPrefix(prefix) { return true }
        } else if low == r {
            return true
        }
    }
    return false
}

func fmtClock(_ seconds: Int) -> String {
    let s = max(0, seconds)
    return String(format: "%02d:%02d", s / 60, s % 60)
}

func fmtRemainShort(_ seconds: Int) -> String {
    let s = max(0, seconds)
    if s >= 60 {
        return "\((s + 59) / 60)m"
    }
    return "\(s)s"
}

func fmtMinutesSummary(_ seconds: Int) -> String {
    let mins = max(0, seconds) / 60
    let h = mins / 60
    let m = mins % 60
    if h > 0 {
        return m > 0 ? "\(h)h \(m)m" : "\(h)h"
    }
    return "\(m)m"
}

func fmtCompactKm(_ km: Double) -> String {
    if km >= 10000 {
        return String(format: "%.1fw", km / 10000.0)
    }
    if km >= 1000 {
        return String(format: "%.1fk", km / 1000.0)
    }
    if km >= 100 || km == 0 {
        return "\(Int(km.rounded()))km"
    }
    return String(format: "%.1fkm", km)
}
