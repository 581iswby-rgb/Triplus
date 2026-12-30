import AppKit
import Combine
import Darwin
import Foundation
import SwiftUI
import WebKit
import WidgetKit

// MARK: - Data Models (matching `triplus quota --json`)

struct QuotaSnapshot: Codable {
    let schemaVersion: String
    let collectedAtUtc: String
    let collectedAtLocal: String
    let compactBar: String
    let antigravity: AntigravityPayload
    let codex: CodexPayload
    let routing: RoutingPayload
    let recentRuns: [RecentRun]
    let bucketDisclosure: String

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case collectedAtUtc = "collected_at_utc"
        case collectedAtLocal = "collected_at_local"
        case compactBar = "compact_bar"
        case antigravity
        case codex
        case routing
        case recentRuns = "recent_runs"
        case bucketDisclosure = "bucket_disclosure"
    }
}

struct WindowQuota: Codable {
    let remainingPct: Double?
    let usedPct: Double?
    let resetIso: String?
    let resetLocal: String?
    let countdown: String?

    enum CodingKeys: String, CodingKey {
        case remainingPct = "remaining_pct"
        case usedPct = "used_pct"
        case resetIso = "reset_iso"
        case resetLocal = "reset_local"
        case countdown
    }
}

struct AntigravityGroup: Codable {
    let groupName: String?
    let modelsNote: String?
    let fiveHour: WindowQuota?
    let weekly: WindowQuota?

    enum CodingKeys: String, CodingKey {
        case groupName = "group_name"
        case modelsNote = "models_note"
        case fiveHour = "five_hour"
        case weekly
    }
}

struct AntigravityPayload: Codable {
    let ok: Bool
    let error: String?
    let gemini: AntigravityGroup?
    let claude: AntigravityGroup?
}

struct CodexInfo: Codable {
    let planType: String?
    let ordinaryUsageAllowed: Bool?
    let modelsNote: String?
    let fiveHour: WindowQuota?
    let weekly: WindowQuota?
    let resetCreditsAvailable: Int?

    enum CodingKeys: String, CodingKey {
        case planType = "plan_type"
        case ordinaryUsageAllowed = "ordinary_usage_allowed"
        case modelsNote = "models_note"
        case fiveHour = "five_hour"
        case weekly
        case resetCreditsAvailable = "reset_credits_available"
    }
}

struct CodexPayload: Codable {
    let ok: Bool
    let error: String?
    let codex: CodexInfo?
}

struct AgentHealth: Codable {
    let minRemainingPct: Double?
    let health: String
    let recommendedHighModel: String?
    let recommendedPolicy: String?

    enum CodingKeys: String, CodingKey {
        case minRemainingPct = "min_remaining_pct"
        case health
        case recommendedHighModel = "recommended_high_model"
        case recommendedPolicy = "recommended_policy"
    }
}

struct RoutingAgents: Codable {
    let neon: AgentHealth
    let opus: AgentHealth
    let codex: AgentHealth
}

struct RoutingPayload: Codable {
    let overallStatus: String
    let warnThresholdPct: Double
    let criticalThresholdPct: Double
    let agents: RoutingAgents
    let advisories: [String]

    enum CodingKeys: String, CodingKey {
        case overallStatus = "overall_status"
        case warnThresholdPct = "warn_threshold_pct"
        case criticalThresholdPct = "critical_threshold_pct"
        case agents
        case advisories
    }
}

struct RecentRun: Codable, Identifiable {
    var id: String { "\(ts ?? "")-\(role ?? "")-\(model ?? "")-\(durationS ?? 0)" }
    let ts: String?
    let role: String?
    let model: String?
    let effort: String?
    let ok: Bool?
    let durationS: Double?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case ts, role, model, effort, ok, note
        case durationS = "duration_s"
    }
}

enum QuotaWindowMode: String {
    case fiveHour = "5h"
    case weekly = "weekly"
}

enum HUDLayerMode: String, CaseIterable {
    case desktop = "desktop"
    case floating = "floating"
    case normal = "normal"

    var title: String {
        switch self {
        case .desktop: return "桌面小组件（贴壁纸）"
        case .floating: return "置顶浮窗"
        case .normal: return "普通窗口"
        }
    }

    var symbol: String {
        switch self {
        case .desktop: return "desktopcomputer"
        case .floating: return "pin.fill"
        case .normal: return "pin.slash"
        }
    }

    var helpText: String {
        switch self {
        case .desktop: return "桌面小组件层（贴壁纸、永在应用下方；点击切置顶浮窗）"
        case .floating: return "置顶浮窗（悬浮于所有窗口上方；点击切普通层）"
        case .normal: return "普通窗口层（点击切桌面小组件层）"
        }
    }

    var next: HUDLayerMode {
        switch self {
        case .desktop: return .floating
        case .floating: return .normal
        case .normal: return .desktop
        }
    }
}

enum LaunchAgentManager {
    static let label = "io.github.triplus.hud"

    static var plistURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }

    static func isEnabled() -> Bool {
        FileManager.default.fileExists(atPath: plistURL.path)
    }

    static func setEnabled(_ enabled: Bool) throws {
        let fm = FileManager.default
        if !enabled {
            if fm.fileExists(atPath: plistURL.path) {
                try fm.removeItem(at: plistURL)
            }
            return
        }
        guard let execPath = Bundle.main.executablePath, !execPath.isEmpty else {
            throw NSError(domain: label, code: 1, userInfo: [NSLocalizedDescriptionKey: "无法定位当前 TriplusHUD 可执行文件路径"])
        }
        let dir = plistURL.deletingLastPathComponent()
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        let plist: [String: Any] = [
            "Label": label,
            "ProgramArguments": [execPath],
            "RunAtLoad": true,
            "KeepAlive": false,
            "ProcessType": "Interactive",
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: plistURL, options: .atomic)
    }
}

private extension WidgetSnapshot {
    func publish() {
        guard antigravity.ok || codex.ok, schemaVersion == "1.0", collectedAtUtc != nil else { return }
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        guard let payload = try? encoder.encode(self) else { return }

        let fm = FileManager.default
        var targets: [URL] = []
        if let override = ProcessInfo.processInfo.environment["TRIPLUS_WIDGET_CACHE_FILE"] {
            guard !["", "0", "off", "false"].contains(override.lowercased()) else { return }
            let target = URL(fileURLWithPath: override)
            do {
                try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true,
                                       attributes: [.posixPermissions: 0o700])
            } catch { return }
            targets.append(target)
        } else {
            if let group = Self.groupFile { targets.append(group) }
            let cache = fm.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Containers/io.github.triplus.hud.widget/Data/Library/Caches")
            var isDir: ObjCBool = false
            if fm.fileExists(atPath: cache.path, isDirectory: &isDir) && isDir.boolValue {
                targets.append(cache.appendingPathComponent(Self.filename))
            }
        }
        var updated = false
        for target in targets {
            do {
                let dir = target.deletingLastPathComponent()
                // Set private permissions before writing any bytes or replacing the last good snapshot.
                let path = dir.appendingPathComponent(".triplus-" + UUID().uuidString).path
                let fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
                guard fd >= 0 else { continue }
                let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
                defer { unlink(path) }
                try file.write(contentsOf: payload)
                try file.close()
                if rename(path, target.path) == 0 { updated = true }
            } catch { continue }
        }
        if updated { WidgetCenter.shared.reloadAllTimelines() }
    }
}

// MARK: - Portable Runner Discovery & ViewModel

final class TriplusStore: ObservableObject {
    @Published var snapshot: QuotaSnapshot?
    @Published var isLoading: Bool = false
    @Published var lastError: String?
    @Published var colorTheme: TriplusTheme = .slate
    @Published var layerMode: HUDLayerMode = .desktop
    @Published var isPositionLocked: Bool = false
    @Published var isLoginItemEnabled: Bool = false
    @Published var isCompact: Bool = false
    @Published var windowMode: QuotaWindowMode = .fiveHour
    @Published var refreshIntervalMinutes: Int = 5

    var onStatusBarUpdate: ((String) -> Void)?
    var onLayerModeChanged: ((HUDLayerMode) -> Void)?
    var onPositionLockChanged: ((Bool) -> Void)?
    var onResetPositionRequested: (() -> Void)?
    var onResizeRequested: ((Bool) -> Void)?
    var onHideRequested: (() -> Void)?
    var onQuitRequested: (() -> Void)?
    var onOpenStudioRequested: (() -> Void)?

    private var timer: Timer?
    private let processLock = NSLock()
    private var activeProcess: Process?
    private let subprocessTimeoutSeconds: TimeInterval = 25.0

    init() {
        if let raw = UserDefaults.standard.string(forKey: "TriplusColorTheme"),
           let theme = TriplusTheme(rawValue: raw) {
            colorTheme = theme
        }
        let savedInterval = UserDefaults.standard.integer(forKey: "TriplusRefreshMinutes")
        if savedInterval > 0 || UserDefaults.standard.object(forKey: "TriplusRefreshMinutes") != nil {
            self.refreshIntervalMinutes = savedInterval
        }
        if let rawLayer = UserDefaults.standard.string(forKey: "TriplusLayerMode"),
           let parsedLayer = HUDLayerMode(rawValue: rawLayer) {
            self.layerMode = parsedLayer
        }
        if UserDefaults.standard.object(forKey: "TriplusPositionLocked") != nil {
            self.isPositionLocked = UserDefaults.standard.bool(forKey: "TriplusPositionLocked")
        }
        if UserDefaults.standard.object(forKey: "TriplusCompact") != nil {
            self.isCompact = UserDefaults.standard.bool(forKey: "TriplusCompact")
        }
        if let rawWin = UserDefaults.standard.string(forKey: "TriplusWindowMode"),
           let parsed = QuotaWindowMode(rawValue: rawWin) {
            self.windowMode = parsed
        }
        self.isLoginItemEnabled = LaunchAgentManager.isEnabled()
    }

    func startAutoRefresh() {
        timer?.invalidate()
        timer = nil
        guard refreshIntervalMinutes > 0 else { return }
        timer = Timer.scheduledTimer(withTimeInterval: TimeInterval(refreshIntervalMinutes * 60), repeats: true) { [weak self] _ in
            self?.refresh()
        }
    }

    func setRefreshInterval(_ minutes: Int) {
        refreshIntervalMinutes = minutes
        UserDefaults.standard.set(minutes, forKey: "TriplusRefreshMinutes")
        startAutoRefresh()
    }

    func setColorTheme(_ theme: TriplusTheme) {
        colorTheme = theme
        UserDefaults.standard.set(theme.rawValue, forKey: "TriplusColorTheme")
    }

    func setWindowMode(_ mode: QuotaWindowMode) {
        windowMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "TriplusWindowMode")
    }

    func setLayerMode(_ mode: HUDLayerMode) {
        layerMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "TriplusLayerMode")
        onLayerModeChanged?(mode)
    }

    func cycleLayerMode() {
        setLayerMode(layerMode.next)
    }

    func setPositionLocked(_ locked: Bool) {
        isPositionLocked = locked
        UserDefaults.standard.set(locked, forKey: "TriplusPositionLocked")
        onPositionLockChanged?(locked)
    }

    func togglePositionLock() {
        setPositionLocked(!isPositionLocked)
    }

    func toggleLoginItem() {
        let next = !isLoginItemEnabled
        do {
            try LaunchAgentManager.setEnabled(next)
            isLoginItemEnabled = LaunchAgentManager.isEnabled()
        } catch {
            lastError = "设置登录自启失败: \(error.localizedDescription)"
            isLoginItemEnabled = LaunchAgentManager.isEnabled()
        }
    }

    func toggleCompact() {
        isCompact.toggle()
        UserDefaults.standard.set(isCompact, forKey: "TriplusCompact")
        onResizeRequested?(isCompact)
    }

    func loadSnapshotFromFile(_ path: String) -> Bool {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
              let decoded = try? JSONDecoder().decode(QuotaSnapshot.self, from: data) else {
            return false
        }
        try? WidgetSnapshot.decode(data).publish()
        snapshot = decoded
        isLoading = false
        lastError = nil
        onStatusBarUpdate?(decoded.compactBar)
        return true
    }

    func cancelActiveProcess() {
        processLock.lock()
        let proc = activeProcess
        activeProcess = nil
        processLock.unlock()
        guard let p = proc, p.isRunning else { return }
        let pid = p.processIdentifier
        p.terminate()
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 1.5) {
            if p.isRunning && pid > 0 {
                kill(pid, SIGKILL)
            }
        }
    }

    private func resolvePythonBinary() -> String {
        let fm = FileManager.default
        let env = ProcessInfo.processInfo.environment
        var candidates: [String] = []
        if let custom = env["TRIPLUS_PYTHON"], !custom.isEmpty {
            candidates.append(custom)
        }
        candidates.append(contentsOf: [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ])
        for c in candidates where fm.isExecutableFile(atPath: c) {
            return c
        }
        return "/usr/bin/python3"
    }

    private func resolveInvocation() -> (executable: String, arguments: [String], extraPythonPath: String?) {
        let fm = FileManager.default
        let env = ProcessInfo.processInfo.environment

        // 1. Explicit script/src override via environment
        if let srcDir = env["TRIPLUS_SRC_DIR"], !srcDir.isEmpty,
           fm.fileExists(atPath: (srcDir as NSString).appendingPathComponent("triplus/__main__.py")) {
            return (resolvePythonBinary(), ["-m", "triplus", "quota", "--json"], srcDir)
        }

        // 2. Self-contained bundled pylib inside TriplusHUD.app/Contents/Resources/pylib
        if let resPath = Bundle.main.resourcePath {
            let bundledPyLib = (resPath as NSString).appendingPathComponent("pylib")
            let marker = (bundledPyLib as NSString).appendingPathComponent("triplus/__main__.py")
            if fm.fileExists(atPath: marker) {
                return (resolvePythonBinary(), ["-m", "triplus", "quota", "--json"], bundledPyLib)
            }
        }

        // 3. Installed `triplus` CLI on standard user/system paths
        let home = NSHomeDirectory()
        let cliCandidates = [
            (home as NSString).appendingPathComponent(".local/bin/triplus"),
            "/opt/homebrew/bin/triplus",
            "/usr/local/bin/triplus",
        ]
        for cli in cliCandidates where fm.isExecutableFile(atPath: cli) {
            return (cli, ["quota", "--json"], nil)
        }

        // 4. Fallback to python3 -m triplus
        return (resolvePythonBinary(), ["-m", "triplus", "quota", "--json"], nil)
    }

    func resolveStudioInvocation() -> (executable: String, arguments: [String], extraPythonPath: String?) {
        let base = resolveInvocation()
        if base.arguments.first == "-m" {
            return (base.executable, ["-m", "triplus", "app", "--headless", "--port", "0", "--print-url"], base.extraPythonPath)
        }
        return (base.executable, ["app", "--headless", "--port", "0", "--print-url"], base.extraPythonPath)
    }

    func refresh(completion: (() -> Void)? = nil) {
        guard !isLoading else {
            completion?()
            return
        }
        DispatchQueue.main.async {
            self.isLoading = true
            self.lastError = nil
            if self.snapshot == nil {
                self.onStatusBarUpdate?("Triplus ⟳")
            }
        }

        let invocation = resolveInvocation()
        let timeoutSec = subprocessTimeoutSeconds

        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: invocation.executable)
            proc.arguments = invocation.arguments

            var env = ProcessInfo.processInfo.environment
            let home = NSHomeDirectory()
            let extraPath = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
            env["PATH"] = (env["PATH"].map { $0 + ":" + extraPath }) ?? extraPath
            if let pyPath = invocation.extraPythonPath {
                if let existing = env["PYTHONPATH"], !existing.isEmpty {
                    env["PYTHONPATH"] = pyPath + ":" + existing
                } else {
                    env["PYTHONPATH"] = pyPath
                }
            }
            env["TRIPLUS_WIDGET_CACHE_FILE"] = "" // The host publishes both copies after decoding.
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc.environment = env

            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe

            var outData = Data()
            var errData = Data()
            let readGroup = DispatchGroup()
            var timedOut = false

            let timeoutWork = DispatchWorkItem {
                if proc.isRunning {
                    timedOut = true
                    let pid = proc.processIdentifier
                    proc.terminate()
                    DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 1.5) {
                        if proc.isRunning && pid > 0 {
                            kill(pid, SIGKILL)
                        }
                    }
                }
            }

            do {
                self.processLock.lock()
                self.activeProcess = proc
                self.processLock.unlock()

                try proc.run()
                DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + timeoutSec, execute: timeoutWork)

                // Drain stdout and stderr concurrently to avoid pipe deadlocks
                readGroup.enter()
                DispatchQueue.global(qos: .utility).async {
                    outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                    readGroup.leave()
                }
                readGroup.enter()
                DispatchQueue.global(qos: .utility).async {
                    errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                    readGroup.leave()
                }

                proc.waitUntilExit()
                timeoutWork.cancel()
                readGroup.wait()

                self.processLock.lock()
                if self.activeProcess === proc {
                    self.activeProcess = nil
                }
                self.processLock.unlock()

                if timedOut {
                    DispatchQueue.main.async {
                        self.isLoading = false
                        self.lastError = "刷新超时（>\(Int(timeoutSec))s），请检查网络/代理后重试"
                        self.onStatusBarUpdate?("Triplus ⚠")
                        completion?()
                    }
                    return
                }

                let decoder = JSONDecoder()
                if !outData.isEmpty, let decoded = try? decoder.decode(QuotaSnapshot.self, from: outData) {
                    try? WidgetSnapshot.decode(outData).publish()
                    DispatchQueue.main.async {
                        self.snapshot = decoded
                        self.isLoading = false
                        self.lastError = nil
                        self.onStatusBarUpdate?(decoded.compactBar)
                        completion?()
                    }
                } else {
                    let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
                    DispatchQueue.main.async {
                        self.isLoading = false
                        self.lastError = (errStr?.isEmpty == false) ? errStr : "采集返回空结果（rc=\(proc.terminationStatus)）"
                        self.onStatusBarUpdate?("Triplus ⚠")
                        completion?()
                    }
                }
            } catch {
                timeoutWork.cancel()
                self.processLock.lock()
                if self.activeProcess === proc {
                    self.activeProcess = nil
                }
                self.processLock.unlock()

                DispatchQueue.main.async {
                    self.isLoading = false
                    self.lastError = "无法启动采集模块: \(error.localizedDescription)"
                    self.onStatusBarUpdate?("Triplus ⚠")
                    completion?()
                }
            }
        }
    }
}

// MARK: - Helpers & Concentric Rings

struct VisualEffectBackground: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = .hudWindow
        view.blendingMode = .behindWindow
        view.state = .active
        return view
    }
    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

struct RingItem {
    let id: String
    let name: String
    let shortTag: String
    let baseColor: Color
    let activePct: Double?
    let secondaryPct: Double?
    let countdown: String?
    let ok: Bool
    let allowed: Bool
}

func fmtPctShort(_ pct: Double?) -> String {
    guard let v = pct else { return "--" }
    return "\(Int(v.rounded()))%"
}

func fmtPctPrecise(_ pct: Double?) -> String {
    guard let v = pct else { return "--" }
    if abs(v.rounded() - v) < 0.05 {
        return "\(Int(v.rounded()))%"
    }
    return String(format: "%.1f%%", v)
}

func effectiveRingColor(base: Color, pct: Double?, warn: Double, crit: Double, ok: Bool, allowed: Bool) -> Color {
    if !ok || !allowed { return TriplusPalette.critical }
    guard let v = pct else { return Color.secondary }
    if v <= crit { return TriplusPalette.critical }
    if v <= warn { return TriplusPalette.warning }
    return base
}

struct ConcentricRingsView: View {
    let items: [RingItem]
    let centerLabel: String
    let diameter: CGFloat
    let strokeWidth: CGFloat
    let gap: CGFloat
    let warnPct: Double
    let critPct: Double

    var body: some View {
        ZStack {
            ForEach(Array(items.enumerated()), id: \.element.id) { idx, item in
                let inset = CGFloat(idx) * (strokeWidth + gap)
                let ringSize = max(16, diameter - inset * 2 - strokeWidth)
                let color = effectiveRingColor(
                    base: item.baseColor,
                    pct: item.activePct,
                    warn: warnPct,
                    crit: critPct,
                    ok: item.ok,
                    allowed: item.allowed
                )
                let progress = item.ok ? max(0.0, min(1.0, (item.activePct ?? 0) / 100.0)) : 0.0

                Circle()
                    .stroke(color.opacity(0.18), lineWidth: strokeWidth)
                    .frame(width: ringSize, height: ringSize)

                if progress > 0.005 {
                    Circle()
                        .trim(from: 0, to: progress)
                        .stroke(
                            color,
                            style: StrokeStyle(lineWidth: strokeWidth, lineCap: .round)
                        )
                        .rotationEffect(.degrees(-90))
                        .frame(width: ringSize, height: ringSize)
                }
            }

            Text(centerLabel)
                .font(.system(size: diameter >= 100 ? 12 : 10, weight: .semibold, design: .monospaced))
                .foregroundColor(.secondary)
        }
        .frame(width: diameter, height: diameter)
    }
}

struct RingLegendRow: View {
    let item: RingItem
    let secondaryPrefix: String
    let compact: Bool
    let warnPct: Double
    let critPct: Double

    var body: some View {
        let color = effectiveRingColor(
            base: item.baseColor,
            pct: item.activePct,
            warn: warnPct,
            crit: critPct,
            ok: item.ok,
            allowed: item.allowed
        )

        if compact {
            HStack(spacing: 6) {
                Circle()
                    .fill(color)
                    .frame(width: 7, height: 7)
                Text(item.name)
                    .font(.system(size: 11.5, weight: .medium))
                    .lineLimit(1)
                Spacer(minLength: 4)
                Text(item.ok ? fmtPctShort(item.activePct) : "离线")
                    .font(.system(size: 12, weight: .semibold, design: .monospaced))
                    .foregroundColor(item.ok ? .primary : TriplusPalette.critical)
            }
        } else {
            HStack(alignment: .center, spacing: 8) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(color)
                    .frame(width: 4, height: 24)

                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 5) {
                        Text(item.name)
                            .font(.system(size: 12, weight: .semibold))
                            .lineLimit(1)
                        Text(item.shortTag)
                            .font(.system(size: 9.5, design: .monospaced))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                    if item.ok {
                        let meta: String = {
                            var parts: [String] = []
                            if let sec = item.secondaryPct {
                                parts.append("\(secondaryPrefix) \(fmtPctShort(sec))")
                            }
                            if let cd = item.countdown, !cd.isEmpty {
                                parts.append(cd)
                            }
                            return parts.isEmpty ? "满额" : parts.joined(separator: " · ")
                        }()
                        Text(meta)
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    } else {
                        Text("读取失败")
                            .font(.system(size: 10))
                            .foregroundColor(TriplusPalette.critical)
                    }
                }

                Spacer(minLength: 4)

                Text(item.ok ? fmtPctPrecise(item.activePct) : "--")
                    .font(.system(size: 13.5, weight: .bold, design: .monospaced))
                    .foregroundColor(color)
                    .lineLimit(1)
            }
        }
    }
}

struct TriplusHUDView: View {
    @ObservedObject var store: TriplusStore

    private func buildItems(_ snap: QuotaSnapshot) -> [RingItem] {
        let colors = store.colorTheme.ringColors
        let is5h = store.windowMode == .fiveHour
        let g = snap.antigravity.gemini
        let c = snap.antigravity.claude
        let x = snap.codex.codex

        let gAct = is5h ? g?.fiveHour : g?.weekly
        let gSec = is5h ? g?.weekly : g?.fiveHour
        let cAct = is5h ? c?.fiveHour : c?.weekly
        let cSec = is5h ? c?.weekly : c?.fiveHour
        let xAct = is5h ? x?.fiveHour : x?.weekly
        let xSec = is5h ? x?.weekly : x?.fiveHour

        return [
            RingItem(
                id: "neon",
                name: "Neon",
                shortTag: "监管",
                baseColor: colors[0],
                activePct: gAct?.remainingPct,
                secondaryPct: gSec?.remainingPct,
                countdown: gAct?.countdown,
                ok: snap.antigravity.ok && g != nil,
                allowed: true
            ),
            RingItem(
                id: "opus",
                name: "Opus",
                shortTag: "审核",
                baseColor: colors[1],
                activePct: cAct?.remainingPct,
                secondaryPct: cSec?.remainingPct,
                countdown: cAct?.countdown,
                ok: snap.antigravity.ok && c != nil,
                allowed: true
            ),
            RingItem(
                id: "codex",
                name: "Codex",
                shortTag: "执行",
                baseColor: colors[2],
                activePct: xAct?.remainingPct,
                secondaryPct: xSec?.remainingPct,
                countdown: xAct?.countdown,
                ok: snap.codex.ok && x != nil,
                allowed: x?.ordinaryUsageAllowed ?? true
            ),
        ]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: store.isCompact ? 4 : 6) {
                if !store.isCompact {
                    Text("Triplus")
                        .font(.system(size: 12.5, weight: .bold))
                        .fixedSize()
                } else {
                    Circle()
                        .fill(effectiveRingColor(
                            base: store.colorTheme.ringColors[1],
                            pct: store.snapshot?.routing.agents.codex.minRemainingPct,
                            warn: store.snapshot?.routing.warnThresholdPct ?? 20,
                            crit: store.snapshot?.routing.criticalThresholdPct ?? 10,
                            ok: (store.snapshot?.antigravity.ok ?? true) && (store.snapshot?.codex.ok ?? true),
                            allowed: store.snapshot?.codex.codex?.ordinaryUsageAllowed ?? true
                        ))
                        .frame(width: 7, height: 7)
                }

                HStack(spacing: 2) {
                    windowPill("5h", mode: .fiveHour)
                    windowPill("周", mode: .weekly)
                }
                .padding(2)
                .background(Color.primary.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 6))
                .fixedSize()

                Spacer(minLength: 4)

                iconButton(
                    symbol: "slider.horizontal.3",
                    active: false,
                    help: "打开 Triplus Studio 工作台"
                ) { store.onOpenStudioRequested?() }

                iconButton(
                    symbol: store.layerMode.symbol,
                    active: store.layerMode != .normal,
                    help: store.layerMode.helpText
                ) { store.cycleLayerMode() }

                iconButton(
                    symbol: store.isCompact ? "rectangle.expand.vertical" : "rectangle.compress.vertical",
                    active: false,
                    help: store.isCompact ? "展开详情" : "精简模式"
                ) { store.toggleCompact() }

                Button(action: { store.refresh() }) {
                    Group {
                        if store.isLoading {
                            ProgressView().controlSize(.mini)
                        } else {
                            Image(systemName: "arrow.clockwise")
                                .font(.system(size: 10.5))
                                .foregroundColor(.secondary)
                        }
                    }
                    .frame(width: 22, height: 20)
                    .background(Color.primary.opacity(0.06))
                    .clipShape(RoundedRectangle(cornerRadius: 5))
                }
                .buttonStyle(.plain)
                .help("刷新额度")

                if !store.isCompact {
                    Menu {
                        menuControls()
                    } label: {
                        Image(systemName: "ellipsis")
                            .font(.system(size: 10.5))
                            .foregroundColor(.secondary)
                            .frame(width: 22, height: 20)
                            .background(Color.primary.opacity(0.06))
                            .clipShape(RoundedRectangle(cornerRadius: 5))
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                    .help("设置")
                }

                iconButton(symbol: "xmark", active: false, help: "收起到菜单栏") {
                    store.onHideRequested?()
                }
            }

            if let snap = store.snapshot {
                let items = buildItems(snap)
                let warn = snap.routing.warnThresholdPct
                let crit = snap.routing.criticalThresholdPct
                let centerTxt = store.windowMode == .fiveHour ? "5h" : "周限"
                let secPrefix = store.windowMode == .fiveHour ? "周" : "5h"

                HStack(alignment: .center, spacing: store.isCompact ? 12 : 14) {
                    ConcentricRingsView(
                        items: items,
                        centerLabel: centerTxt,
                        diameter: store.isCompact ? 86 : 112,
                        strokeWidth: store.isCompact ? 8 : 10,
                        gap: store.isCompact ? 3.5 : 4.5,
                        warnPct: warn,
                        critPct: crit
                    )

                    VStack(alignment: .leading, spacing: store.isCompact ? 7 : 9) {
                        ForEach(items, id: \.id) { item in
                            RingLegendRow(
                                item: item,
                                secondaryPrefix: secPrefix,
                                compact: store.isCompact,
                                warnPct: warn,
                                critPct: crit
                            )
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }

                if !store.isCompact {
                    let rec = snap.routing.agents.codex.recommendedHighModel ?? "--"
                    let shortRec = rec.replacingOccurrences(of: "gpt-", with: "")
                    let credits = snap.codex.codex?.resetCreditsAvailable ?? 0

                    HStack(spacing: 6) {
                        Text("高难 \(shortRec)")
                            .font(.system(size: 10, weight: .medium, design: .monospaced))
                            .foregroundColor(.secondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.primary.opacity(0.07))
                            .clipShape(Capsule())

                        if credits > 0 {
                            Text("券×\(credits)")
                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                .foregroundColor(store.colorTheme.chipAccent)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(store.colorTheme.chipAccent.opacity(0.15))
                                .clipShape(Capsule())
                        }

                        Spacer(minLength: 4)

                        if store.isPositionLocked {
                            Image(systemName: "lock.fill")
                                .font(.system(size: 9))
                                .foregroundColor(.secondary)
                                .help("位置已锁定")
                        }

                        Text("\(shortTime(snap.collectedAtLocal)) · \(store.refreshIntervalMinutes > 0 ? "\(store.refreshIntervalMinutes)m" : "手动")")
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                    }
                    .padding(.top, 2)
                }
            } else if let err = store.lastError {
                Text(err)
                    .font(.system(size: 11))
                    .foregroundColor(TriplusPalette.critical)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 70, alignment: .leading)
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("读取实时额度…")
                        .font(.system(size: 11.5))
                        .foregroundColor(.secondary)
                }
                .frame(maxWidth: .infinity, minHeight: 84)
            }
        }
        .padding(store.isCompact ? 11 : 13)
        .frame(width: store.isCompact ? 248 : 332)
        .background(VisualEffectBackground())
        .overlay(
            RoundedRectangle(cornerRadius: 16)
                .stroke(Color.primary.opacity(store.layerMode == .desktop ? 0.16 : 0.14), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .contextMenu {
            menuControls()
        }
    }

    @ViewBuilder
    private func menuControls() -> some View {
        Button("打开 Triplus 工作台…") {
            store.onOpenStudioRequested?()
        }
        Divider()
        Menu("配色主题") {
            ForEach(TriplusTheme.allCases) { theme in
                Button(store.colorTheme == theme ? "✓ \(theme.title)" : theme.title) {
                    store.setColorTheme(theme)
                }
            }
        }
        Section("窗口层级") {
            ForEach(HUDLayerMode.allCases, id: \.self) { mode in
                Button(store.layerMode == mode ? "✓ \(mode.title)" : mode.title) {
                    store.setLayerMode(mode)
                }
            }
        }
        Divider()
        Button(store.isPositionLocked ? "✓ 锁定桌面位置" : "锁定桌面位置") {
            store.togglePositionLock()
        }
        Button("重置到右上角") {
            store.onResetPositionRequested?()
        }
        Button(store.isCompact ? "切换展开模式" : "切换精简模式") {
            store.toggleCompact()
        }
        Divider()
        Section("自动刷新") {
            Button(store.refreshIntervalMinutes == 1 ? "✓ 每 1 分钟" : "每 1 分钟") { store.setRefreshInterval(1) }
            Button(store.refreshIntervalMinutes == 5 ? "✓ 每 5 分钟" : "每 5 分钟") { store.setRefreshInterval(5) }
            Button(store.refreshIntervalMinutes == 15 ? "✓ 每 15 分钟" : "每 15 分钟") { store.setRefreshInterval(15) }
            Button(store.refreshIntervalMinutes == 0 ? "✓ 仅手动" : "仅手动") { store.setRefreshInterval(0) }
        }
        Divider()
        Button(store.isLoginItemEnabled ? "✓ 登录时自动启动" : "登录时自动启动") {
            store.toggleLoginItem()
        }
        Divider()
        Button("收起到菜单栏") { store.onHideRequested?() }
        Button("退出 Triplus HUD") { store.onQuitRequested?() }
    }

    @ViewBuilder
    private func windowPill(_ title: String, mode: QuotaWindowMode) -> some View {
        let selected = store.windowMode == mode
        Button(action: { store.setWindowMode(mode) }) {
            Text(title)
                .font(.system(size: 10, weight: selected ? .semibold : .regular, design: .monospaced))
                .foregroundColor(selected ? .primary : .secondary)
                .fixedSize()
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(selected ? Color.primary.opacity(0.14) : Color.clear)
                .clipShape(RoundedRectangle(cornerRadius: 4))
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func iconButton(symbol: String, active: Bool, help: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 10.5, weight: symbol == "xmark" ? .semibold : .regular))
                .foregroundColor(active ? store.colorTheme.pinAccent : .secondary)
                .frame(width: 22, height: 20)
                .background(active ? store.colorTheme.pinAccent.opacity(0.18) : Color.primary.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 5))
        }
        .buttonStyle(.plain)
        .help(help)
    }

    private func shortTime(_ raw: String) -> String {
        let parts = raw.split(separator: " ")
        if parts.count >= 2 {
            let hms = parts[1].split(separator: ":")
            if hms.count >= 2 {
                return "\(hms[0]):\(hms[1])"
            }
            return String(parts[1])
        }
        return raw
    }
}

// MARK: - Native Studio Window (WKWebView + Managed Loopback Backend)

private struct StudioLaunchTicket: Decodable {
    let ok: Bool?
    let url: String?
    let port: Int?
}

@MainActor
final class StudioWindowController: NSObject, NSWindowDelegate, WKUIDelegate {
    private let store: TriplusStore
    private var window: NSWindow?
    private var webView: WKWebView?
    private var serverProcess: Process?
    private var studioURL: URL?
    private var isStartingServer = false

    init(store: TriplusStore) {
        self.store = store
        super.init()
    }

    func openStudio() {
        ensureMainMenu()
        NSApp.setActivationPolicy(.regular)
        let win = ensureWindow()
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        if let url = studioURL, let proc = serverProcess, proc.isRunning {
            let themed = studioURLWithTheme(url)
            if webView?.url == nil || webView?.url?.query != themed.query {
                webView?.load(URLRequest(url: themed))
            }
            return
        }
        startStudioServerAndLoad()
    }

    private func studioURLWithTheme(_ base: URL) -> URL {
        guard var comps = URLComponents(url: base, resolvingAgainstBaseURL: false) else { return base }
        comps.queryItems = [URLQueryItem(name: "theme", value: store.colorTheme.rawValue)]
        return comps.url ?? base
    }

    func reloadStudio() {
        if let url = studioURL {
            webView?.load(URLRequest(url: url))
        }
    }

    func shutdown() {
        guard let proc = serverProcess else { return }
        serverProcess = nil
        studioURL = nil
        guard proc.isRunning else { return }
        let pid = proc.processIdentifier
        proc.terminate()
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 1.0) {
            if proc.isRunning && pid > 0 {
                kill(pid, SIGKILL)
            }
        }
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    private func ensureWindow() -> NSWindow {
        if let existing = window {
            return existing
        }
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        let wv = WKWebView(frame: NSRect(x: 0, y: 0, width: 1120, height: 760), configuration: cfg)
        wv.uiDelegate = self
        wv.autoresizingMask = [.width, .height]

        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Triplus Studio"
        win.backgroundColor = NSColor.windowBackgroundColor
        win.minSize = NSSize(width: 820, height: 560)
        win.isReleasedWhenClosed = false
        win.delegate = self
        win.contentView = wv
        win.center()

        self.webView = wv
        self.window = win
        return win
    }

    private func startStudioServerAndLoad() {
        guard !isStartingServer else { return }
        isStartingServer = true
        webView?.loadHTMLString(
            """
            <!doctype html><html><head><meta charset="utf-8"><style>
            :root{color-scheme:light dark}
            body{margin:0;height:100vh;display:grid;place-items:center;font:14px -apple-system,sans-serif;
            background:#f5f7fa;color:#526377}
            @media(prefers-color-scheme:dark){body{background:#161b22;color:#9fb0c3}}
            </style></head><body><div>正在启动本地 Triplus Studio…</div></body></html>
            """,
            baseURL: nil
        )

        let inv = store.resolveStudioInvocation()
        Self.spawnServer(
            executable: inv.executable,
            arguments: inv.arguments,
            extraPythonPath: inv.extraPythonPath
        ) { [weak self] proc, urlString, errMsg in
            Task { @MainActor [weak self] in
                guard let self = self else {
                    proc?.terminate()
                    return
                }
                self.isStartingServer = false
                if let proc = proc, let raw = urlString, let parsed = URL(string: raw) {
                    self.serverProcess = proc
                    self.studioURL = parsed
                    self.webView?.load(URLRequest(url: self.studioURLWithTheme(parsed)))
                } else {
                    let safeErr = (errMsg ?? "无法启动本地 Studio 服务")
                        .replacingOccurrences(of: "&", with: "&amp;")
                        .replacingOccurrences(of: "<", with: "&lt;")
                        .replacingOccurrences(of: ">", with: "&gt;")
                    self.webView?.loadHTMLString(
                        "<!doctype html><html><body style='font:14px -apple-system,sans-serif;padding:32px'><h3>Triplus Studio 启动失败</h3><pre>\(safeErr)</pre></body></html>",
                        baseURL: nil
                    )
                }
            }
        }
    }

    nonisolated private static func spawnServer(
        executable: String,
        arguments: [String],
        extraPythonPath: String?,
        completion: @escaping @Sendable (Process?, String?, String?) -> Void
    ) {
        DispatchQueue.global(qos: .userInitiated).async {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: executable)
            proc.arguments = arguments

            var env = ProcessInfo.processInfo.environment
            let home = NSHomeDirectory()
            let extraPath = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
            env["PATH"] = (env["PATH"].map { $0 + ":" + extraPath }) ?? extraPath
            if let pyPath = extraPythonPath {
                if let existing = env["PYTHONPATH"], !existing.isEmpty {
                    env["PYTHONPATH"] = pyPath + ":" + existing
                } else {
                    env["PYTHONPATH"] = pyPath
                }
            }
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc.environment = env

            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe

            do {
                try proc.run()
            } catch {
                completion(nil, nil, error.localizedDescription)
                return
            }

            // Drain stderr asynchronously so pipe never blocks
            DispatchQueue.global(qos: .utility).async {
                _ = errPipe.fileHandleForReading.readDataToEndOfFile()
            }

            let handle = outPipe.fileHandleForReading
            var buffer = Data()
            let deadline = Date().addingTimeInterval(15.0)
            while Date() < deadline {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                if let nl = buffer.firstIndex(of: 0x0A) {
                    let lineData = buffer.subdata(in: 0..<nl)
                    if let ticket = try? JSONDecoder().decode(StudioLaunchTicket.self, from: lineData),
                       let url = ticket.url {
                        // Keep draining stdout in background so server prints never block
                        DispatchQueue.global(qos: .utility).async {
                            _ = handle.readDataToEndOfFile()
                        }
                        completion(proc, url, nil)
                        return
                    }
                }
            }
            if proc.isRunning { proc.terminate() }
            let rawOut = String(data: buffer, encoding: .utf8) ?? "未收到 Studio 启动地址"
            completion(nil, nil, rawOut)
        }
    }

    private func ensureMainMenu() {
        guard NSApp.mainMenu == nil else { return }
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "打开 Triplus 工作台", action: #selector(openAction), keyEquivalent: "o").target = self
        appMenu.addItem(withTitle: "刷新工作台", action: #selector(reloadAction), keyEquivalent: "r").target = self
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "关闭工作台窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: "退出 Triplus", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    @objc private func openAction() { openStudio() }
    @objc private func reloadAction() { reloadStudio() }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "Triplus Studio"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.runModal()
        completionHandler()
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "确认操作"
        alert.informativeText = message
        alert.addButton(withTitle: "确认")
        alert.addButton(withTitle: "取消")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }
}

// MARK: - Floating Panel & AppDelegate

final class FloatingHUDPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let store = TriplusStore()
    private var studioController: StudioWindowController?
    private var panel: FloatingHUDPanel!
    private var statusItem: NSStatusItem!
    private var hostingView: NSHostingView<TriplusHUDView>!
    var requestedTheme: TriplusTheme?
    private var previewOutPath: String?
    private var snapshotFilePath: String?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        if let idx = args.firstIndex(of: "--dump-preview"), idx + 1 < args.count {
            previewOutPath = args[idx + 1]
        }
        if let idx = args.firstIndex(of: "--snapshot-json"), idx + 1 < args.count {
            snapshotFilePath = args[idx + 1]
        }
        if args.contains("--compact") {
            store.isCompact = true
        } else if args.contains("--expanded") {
            store.isCompact = false
        }
        if args.contains("--weekly") {
            store.windowMode = .weekly
        } else if args.contains("--5h") {
            store.windowMode = .fiveHour
        }
        var requestedLayer: HUDLayerMode? = nil
        if args.contains("--desktop") {
            requestedLayer = .desktop
            store.layerMode = .desktop
        } else if args.contains("--floating") {
            requestedLayer = .floating
            store.layerMode = .floating
        } else if args.contains("--normal") {
            requestedLayer = .normal
            store.layerMode = .normal
        }
        if args.contains("--lock") {
            store.isPositionLocked = true
        } else if args.contains("--unlock") {
            store.isPositionLocked = false
        }

        let openStudioOnLaunch = args.contains("--open-app")

        if previewOutPath == nil, let bundleID = Bundle.main.bundleIdentifier {
            let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            if running.count > 1 {
                var info: [String: String] = [:]
                if let requestedTheme { info["palette"] = requestedTheme.rawValue }
                if openStudioOnLaunch { info["openApp"] = "1" }
                DistributedNotificationCenter.default().postNotificationName(
                    Notification.Name("io.github.triplus.hud.show"),
                    object: requestedLayer?.rawValue,
                    userInfo: info.isEmpty ? nil : info,
                    deliverImmediately: true
                )
                NSApp.terminate(nil)
                return
            }
        }

        if let requestedTheme {
            if previewOutPath == nil {
                store.setColorTheme(requestedTheme)
            } else {
                store.colorTheme = requestedTheme
            }
        }
        DistributedNotificationCenter.default().addObserver(
            self,
            selector: #selector(handleShowNotification(_:)),
            name: Notification.Name("io.github.triplus.hud.show"),
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleScreenParametersChanged),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )

        setupPanel()
        setupStatusBar()
        bindStore()
        store.startAutoRefresh()
        if openStudioOnLaunch && previewOutPath == nil {
            openStudioWindow()
        }

        if let snapPath = snapshotFilePath, store.loadSnapshotFromFile(snapPath) {
            self.resizePanelToFit(animated: false)
            if let outPath = self.previewOutPath {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    self.capturePreview(to: outPath)
                    NSApp.terminate(nil)
                }
            }
            return
        }

        store.refresh { [weak self] in
            guard let self = self else { return }
            self.resizePanelToFit(animated: false)
            if let outPath = self.previewOutPath {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    self.capturePreview(to: outPath)
                    NSApp.terminate(nil)
                }
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            studioController?.shutdown()
        }
        store.cancelActiveProcess()
    }

    private func setupPanel() {
        let rootView = TriplusHUDView(store: store)
        hostingView = NSHostingView(rootView: rootView)
        hostingView.wantsLayer = true
        hostingView.layer?.backgroundColor = NSColor.clear.cgColor

        let initialSize = NSSize(width: store.isCompact ? 248 : 332, height: store.isCompact ? 139 : 198)
        let origin = defaultOrigin(for: initialSize)
        panel = FloatingHUDPanel(
            contentRect: NSRect(origin: origin, size: initialSize),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.hidesOnDeactivate = false
        panel.canHide = false
        panel.delegate = self
        panel.contentView = hostingView

        applyPositionLock(locked: store.isPositionLocked)
        applyWindowLevel(mode: store.layerMode)
        panel.orderFrontRegardless()
    }

    private func topRightOrigin(for size: NSSize) -> NSPoint {
        if let screen = NSScreen.main ?? NSScreen.screens.first {
            let vf = screen.visibleFrame
            return NSPoint(x: vf.maxX - size.width - 20, y: vf.maxY - size.height - 20)
        }
        return NSPoint(x: 100, y: 100)
    }

    private func clampedOrigin(_ point: NSPoint, for size: NSSize) -> NSPoint {
        let probe = NSPoint(x: point.x + size.width * 0.5, y: point.y + size.height * 0.5)
        let screen = NSScreen.screens.first(where: { $0.visibleFrame.contains(probe) })
            ?? NSScreen.screens.first(where: { $0.visibleFrame.contains(point) })
            ?? NSScreen.main
            ?? NSScreen.screens.first
        guard let vf = screen?.visibleFrame else { return point }
        let clampedX = min(max(point.x, vf.minX + 8), vf.maxX - size.width - 8)
        let clampedY = min(max(point.y, vf.minY + 8), vf.maxY - size.height - 8)
        return NSPoint(x: clampedX, y: clampedY)
    }

    private func defaultOrigin(for size: NSSize) -> NSPoint {
        let defaults = UserDefaults.standard
        if defaults.object(forKey: "TriplusPosX") != nil && defaults.object(forKey: "TriplusPosY") != nil {
            let saved = NSPoint(x: defaults.double(forKey: "TriplusPosX"), y: defaults.double(forKey: "TriplusPosY"))
            return clampedOrigin(saved, for: size)
        }
        return topRightOrigin(for: size)
    }

    private func applyPositionLock(locked: Bool) {
        panel.isMovable = !locked
        panel.isMovableByWindowBackground = !locked
    }

    private func applyWindowLevel(mode: HUDLayerMode) {
        switch mode {
        case .desktop:
            panel.isFloatingPanel = false
            panel.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopIconWindow)) + 1)
            panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
            panel.orderFrontRegardless()
        case .floating:
            panel.isFloatingPanel = true
            panel.level = .floating
            panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
            panel.orderFrontRegardless()
        case .normal:
            panel.isFloatingPanel = false
            panel.level = .normal
            panel.collectionBehavior = [.managed]
            panel.orderFrontRegardless()
        }
    }

    private func resetPositionToDefault() {
        UserDefaults.standard.removeObject(forKey: "TriplusPosX")
        UserDefaults.standard.removeObject(forKey: "TriplusPosY")
        let origin = topRightOrigin(for: panel.frame.size)
        panel.setFrameOrigin(origin)
        UserDefaults.standard.set(origin.x, forKey: "TriplusPosX")
        UserDefaults.standard.set(origin.y, forKey: "TriplusPosY")
    }

    private func resizePanelToFit(animated: Bool) {
        hostingView.layoutSubtreeIfNeeded()
        let fitting = hostingView.fittingSize
        guard fitting.width > 50, fitting.height > 50 else { return }
        var frame = panel.frame
        let topY = frame.maxY
        let rightX = frame.maxX
        frame.size = fitting
        frame.origin.y = topY - fitting.height
        frame.origin.x = rightX - fitting.width
        frame.origin = clampedOrigin(frame.origin, for: fitting)
        panel.setFrame(frame, display: true, animate: animated)
    }

    private func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.title = "Triplus ⟳"
            button.font = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .medium)
            button.action = #selector(statusItemClicked(_:))
            button.target = self
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
    }

    private func bindStore() {
        store.onStatusBarUpdate = { [weak self] text in
            self?.statusItem.button?.title = text
        }
        store.onLayerModeChanged = { [weak self] mode in
            self?.applyWindowLevel(mode: mode)
        }
        store.onPositionLockChanged = { [weak self] locked in
            self?.applyPositionLock(locked: locked)
        }
        store.onResetPositionRequested = { [weak self] in
            self?.resetPositionToDefault()
        }
        store.onResizeRequested = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.03) {
                self?.resizePanelToFit(animated: true)
            }
        }
        store.onHideRequested = { [weak self] in
            self?.panel.orderOut(nil)
        }
        store.onQuitRequested = {
            NSApp.terminate(nil)
        }
        store.onOpenStudioRequested = { [weak self] in
            self?.openStudioWindow()
        }
    }

    private func openStudioWindow() {
        let work: @Sendable () -> Void = { [weak self] in
            MainActor.assumeIsolated {
                guard let self = self else { return }
                if self.studioController == nil {
                    self.studioController = StudioWindowController(store: self.store)
                }
                self.studioController?.openStudio()
            }
        }
        if Thread.isMainThread {
            work()
        } else {
            DispatchQueue.main.async(execute: work)
        }
    }

    @objc private func handleShowNotification(_ note: Notification) {
        if let raw = note.userInfo?["palette"] as? String, let theme = TriplusTheme(rawValue: raw) {
            store.setColorTheme(theme)
        }
        if let raw = note.object as? String, let requested = HUDLayerMode(rawValue: raw) {
            store.setLayerMode(requested)
        }
        if (note.userInfo?["openApp"] as? String) == "1" {
            openStudioWindow()
        }
        panel.orderFrontRegardless()
        store.refresh()
    }

    @objc private func handleScreenParametersChanged() {
        let clamped = clampedOrigin(panel.frame.origin, for: panel.frame.size)
        if clamped != panel.frame.origin {
            panel.setFrameOrigin(clamped)
        }
    }

    @objc private func selectTheme(_ sender: NSMenuItem) {
        if let theme = sender.representedObject as? TriplusTheme {
            store.setColorTheme(theme)
        }
    }

    @objc private func statusItemClicked(_ sender: AnyObject?) {
        if let event = NSApp.currentEvent, event.type == .rightMouseUp {
            let menu = NSMenu()
            menu.addItem(withTitle: "打开 Triplus 工作台…", action: #selector(triggerOpenStudio), keyEquivalent: "o")
            menu.addItem(NSMenuItem.separator())
            menu.addItem(withTitle: panel.isVisible ? "隐藏看板" : "显示看板", action: #selector(togglePanelVisibility), keyEquivalent: "")
            menu.addItem(withTitle: "立即刷新额度", action: #selector(triggerRefresh), keyEquivalent: "r")
            menu.addItem(NSMenuItem.separator())

            let themes = NSMenu(title: "配色主题")
            for theme in TriplusTheme.allCases {
                let item = themes.addItem(withTitle: theme.title, action: #selector(selectTheme(_:)), keyEquivalent: "")
                item.target = self
                item.representedObject = theme
                item.state = store.colorTheme == theme ? .on : .off
            }
            menu.addItem(withTitle: themes.title, action: nil, keyEquivalent: "").submenu = themes

            let desktopItem = menu.addItem(withTitle: HUDLayerMode.desktop.title, action: #selector(selectDesktopMode), keyEquivalent: "")
            desktopItem.state = store.layerMode == .desktop ? .on : .off
            let floatingItem = menu.addItem(withTitle: HUDLayerMode.floating.title, action: #selector(selectFloatingMode), keyEquivalent: "")
            floatingItem.state = store.layerMode == .floating ? .on : .off
            let normalItem = menu.addItem(withTitle: HUDLayerMode.normal.title, action: #selector(selectNormalMode), keyEquivalent: "")
            normalItem.state = store.layerMode == .normal ? .on : .off

            menu.addItem(NSMenuItem.separator())
            let lockItem = menu.addItem(withTitle: "锁定桌面位置", action: #selector(triggerTogglePositionLock), keyEquivalent: "")
            lockItem.state = store.isPositionLocked ? .on : .off
            menu.addItem(withTitle: "重置到右上角", action: #selector(triggerResetPosition), keyEquivalent: "")
            let loginItem = menu.addItem(withTitle: "登录时自动启动", action: #selector(triggerToggleLoginItem), keyEquivalent: "")
            loginItem.state = store.isLoginItemEnabled ? .on : .off

            menu.addItem(NSMenuItem.separator())
            menu.addItem(withTitle: "退出 Triplus HUD", action: #selector(triggerQuit), keyEquivalent: "q")
            statusItem.menu = menu
            statusItem.button?.performClick(nil)
            statusItem.menu = nil
        } else {
            togglePanelVisibility()
        }
    }

    @objc private func togglePanelVisibility() {
        if panel.isVisible {
            panel.orderOut(nil)
        } else {
            resizePanelToFit(animated: false)
            applyWindowLevel(mode: store.layerMode)
            store.refresh()
        }
    }

    @objc private func triggerRefresh() {
        store.refresh { [weak self] in
            self?.resizePanelToFit(animated: false)
        }
    }

    @objc private func selectDesktopMode() {
        store.setLayerMode(.desktop)
    }

    @objc private func selectFloatingMode() {
        store.setLayerMode(.floating)
    }

    @objc private func selectNormalMode() {
        store.setLayerMode(.normal)
    }

    @objc private func triggerTogglePositionLock() {
        store.togglePositionLock()
    }

    @objc private func triggerResetPosition() {
        resetPositionToDefault()
    }

    @objc private func triggerToggleLoginItem() {
        store.toggleLoginItem()
    }

    @objc private func triggerOpenStudio() {
        openStudioWindow()
    }

    @objc private func triggerQuit() {
        NSApp.terminate(nil)
    }

    func windowDidMove(_ notification: Notification) {
        guard (notification.object as? NSWindow) === panel else { return }
        UserDefaults.standard.set(panel.frame.origin.x, forKey: "TriplusPosX")
        UserDefaults.standard.set(panel.frame.origin.y, forKey: "TriplusPosY")
    }

    private func capturePreview(to path: String) {
        resizePanelToFit(animated: false)
        panel.displayIfNeeded()
        guard let content = panel.contentView else { return }
        content.layoutSubtreeIfNeeded()
        let bounds = content.bounds
        guard let rep = content.bitmapImageRepForCachingDisplay(in: bounds) else { return }
        content.cacheDisplay(in: bounds, to: rep)
        if let pngData = rep.representation(using: .png, properties: [:]) {
            try? pngData.write(to: URL(fileURLWithPath: path))
        }
    }
}

// MARK: - Main Entry

@main
@MainActor
struct TriplusHUD {
    static func main() {
        let args = CommandLine.arguments
        func value(_ flag: String) -> String? {
            guard let i = args.firstIndex(of: flag), i + 1 < args.count else { return nil }
            return args[i + 1]
        }
        let theme = value("--palette").flatMap(TriplusTheme.init(rawValue:))
        if args.contains("--palette"), theme == nil {
            fputs("Invalid --palette. Expected slate, sage, graphite, plum or triband.\n", stderr)
            if args.contains("--dump-preview") || args.contains("--dump-widget-preview") { exit(2) }
        }
        if args.contains("--dump-widget-preview") {
            guard let path = value("--dump-widget-preview"), let size = value("--widget-family"),
                  ["small", "medium"].contains(size) else { exit(2) }
            do {
                let now = Date()
                let snapshot: WidgetSnapshot
                if let input = value("--snapshot-json") {
                    snapshot = try WidgetSnapshot.decode(Data(contentsOf: URL(fileURLWithPath: input)))
                    snapshot.publish()
                } else {
                    snapshot = .sample(at: now)
                }
                let small = size == "small"
                let dark = UserDefaults.standard.string(forKey: "AppleInterfaceStyle") == "Dark"
                let view = QuotaWidgetView(entry: QuotaEntry(date: now, snapshot: snapshot),
                                           previewFamily: small ? .systemSmall : .systemMedium,
                                           theme: theme ?? .slate)
                    .padding(16)
                    .frame(width: small ? 164 : 344, height: 164)
                    .background(.background, in: RoundedRectangle(cornerRadius: 24))
                    .environment(\.colorScheme, dark ? .dark : .light)
                let renderer = ImageRenderer(content: view)
                renderer.scale = 2
                guard let image = renderer.cgImage,
                      let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
                else { throw CocoaError(.fileWriteUnknown) }
                try png.write(to: URL(fileURLWithPath: path), options: .atomic)
            } catch {
                fputs("Widget preview failed: \(error)\n", stderr)
                exit(1)
            }
            return
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = AppDelegate()
        delegate.requestedTheme = theme
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
