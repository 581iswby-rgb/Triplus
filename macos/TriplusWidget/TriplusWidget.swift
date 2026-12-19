import Foundation
import SwiftUI
import WidgetKit

func adaptiveColor(dark: (CGFloat, CGFloat, CGFloat), light: (CGFloat, CGFloat, CGFloat)) -> Color {
    Color(nsColor: NSColor(name: nil) { appearance in
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let rgb = isDark ? dark : light
        return NSColor(srgbRed: rgb.0, green: rgb.1, blue: rgb.2, alpha: 1.0)
    })
}

enum TriplusPalette {
    // Low-saturation 3-depth slate blue (Outer -> Middle -> Inner)
    static let neonBlue  = adaptiveColor(dark: (0.32, 0.48, 0.69), light: (0.18, 0.31, 0.48)) // #527AB0 / #2E4F7A
    static let opusBlue  = adaptiveColor(dark: (0.48, 0.62, 0.78), light: (0.32, 0.46, 0.65)) // #7A9EC7 / #5275A6
    static let codexBlue = adaptiveColor(dark: (0.68, 0.78, 0.88), light: (0.49, 0.62, 0.77)) // #ADC7E0 / #7D9EC4

    // Muted UI accents & alert tones
    static let pinAccent = adaptiveColor(dark: (0.48, 0.62, 0.78), light: (0.26, 0.42, 0.62))
    static let chipBlue  = adaptiveColor(dark: (0.62, 0.74, 0.86), light: (0.29, 0.45, 0.64))
    static let warning   = adaptiveColor(dark: (0.82, 0.62, 0.38), light: (0.72, 0.47, 0.18))
    static let critical  = adaptiveColor(dark: (0.80, 0.42, 0.42), light: (0.72, 0.28, 0.28))
}

enum TriplusTheme: String, CaseIterable, Identifiable {
    case slate, sage, graphite, plum, triband

    var id: String { rawValue }

    var title: String {
        switch self {
        case .slate: "雾蓝"
        case .sage: "松青"
        case .graphite: "石墨"
        case .plum: "暮紫"
        case .triband: "三色"
        }
    }

    var widgetKind: String {
        switch self {
        case .slate: "io.github.triplus.hud.widget.quota"
        case .sage: "io.github.triplus.hud.widget.quota.sage"
        case .graphite: "io.github.triplus.hud.widget.quota.graphite"
        case .plum: "io.github.triplus.hud.widget.quota.plum"
        case .triband: "io.github.triplus.hud.widget.quota.triband"
        }
    }

    var widgetDisplayName: String {
        self == .slate ? "Triplus 额度" : "Triplus 额度 · \(title)"
    }

    var ringColors: [Color] {
        switch self {
        case .slate:
            [TriplusPalette.neonBlue, TriplusPalette.opusBlue, TriplusPalette.codexBlue]
        case .sage:
            [
                adaptiveColor(dark: (0.30, 0.57, 0.44), light: (0.17, 0.42, 0.30)),
                adaptiveColor(dark: (0.46, 0.69, 0.56), light: (0.30, 0.55, 0.42)),
                adaptiveColor(dark: (0.66, 0.82, 0.72), light: (0.48, 0.69, 0.56)),
            ]
        case .graphite:
            [
                adaptiveColor(dark: (0.52, 0.55, 0.60), light: (0.27, 0.30, 0.35)),
                adaptiveColor(dark: (0.67, 0.70, 0.75), light: (0.44, 0.47, 0.52)),
                adaptiveColor(dark: (0.82, 0.84, 0.88), light: (0.62, 0.65, 0.70)),
            ]
        case .plum:
            [
                adaptiveColor(dark: (0.51, 0.40, 0.68), light: (0.37, 0.25, 0.54)),
                adaptiveColor(dark: (0.64, 0.54, 0.78), light: (0.50, 0.39, 0.66)),
                adaptiveColor(dark: (0.78, 0.70, 0.88), light: (0.65, 0.55, 0.79)),
            ]
        case .triband:
            [
                adaptiveColor(dark: (0.34, 0.52, 0.75), light: (0.19, 0.35, 0.56)),
                adaptiveColor(dark: (0.62, 0.49, 0.76), light: (0.47, 0.33, 0.62)),
                adaptiveColor(dark: (0.42, 0.68, 0.56), light: (0.24, 0.51, 0.39)),
            ]
        }
    }

    var pinAccent: Color {
        switch self {
        case .slate: TriplusPalette.pinAccent
        case .sage: adaptiveColor(dark: (0.46, 0.69, 0.56), light: (0.22, 0.48, 0.35))
        case .graphite: adaptiveColor(dark: (0.70, 0.73, 0.78), light: (0.34, 0.37, 0.42))
        case .plum: adaptiveColor(dark: (0.64, 0.54, 0.78), light: (0.43, 0.31, 0.60))
        case .triband: TriplusPalette.pinAccent
        }
    }

    var chipAccent: Color {
        switch self {
        case .slate: TriplusPalette.chipBlue
        case .sage: adaptiveColor(dark: (0.60, 0.78, 0.67), light: (0.26, 0.52, 0.39))
        case .graphite: adaptiveColor(dark: (0.76, 0.79, 0.84), light: (0.40, 0.43, 0.48))
        case .plum: adaptiveColor(dark: (0.73, 0.64, 0.85), light: (0.47, 0.36, 0.64))
        case .triband: adaptiveColor(dark: (0.58, 0.70, 0.84), light: (0.29, 0.45, 0.64))
        }
    }
}

// Decode only display fields. Never forward CLI errors, telemetry or account metadata.
struct WidgetSnapshot: Codable {
    struct Window: Codable {
        let remainingPct: Double?
        let resetIso: Date?
        var countdown: String?

        // Older offline fixtures only have countdown text. Never cache free-form labels.
        func encode(to encoder: Encoder) throws {
            var fields = encoder.container(keyedBy: CodingKeys.self)
            try fields.encodeIfPresent(remainingPct, forKey: .remainingPct)
            try fields.encodeIfPresent(resetIso, forKey: .resetIso)
        }
    }
    struct Bucket: Codable { let fiveHour: Window? }
    struct Antigravity: Codable {
        let ok: Bool
        let gemini: Bucket?
        let claude: Bucket?
    }
    struct Codex: Codable {
        let ok: Bool
        let codex: Bucket?
    }

    let schemaVersion: String
    let collectedAtUtc: Date?
    let antigravity: Antigravity
    let codex: Codex

    var windows: [Window?] {
        [antigravity.ok ? antigravity.gemini?.fiveHour : nil,
         antigravity.ok ? antigravity.claude?.fiveHour : nil,
         codex.ok ? codex.codex?.fiveHour : nil]
    }

    static let filename = "triplus-widget-snapshot.json"
    static var groupFile: URL? {
        guard let id = Bundle.main.object(forInfoDictionaryKey: "TriplusAppGroup") as? String,
              let folder = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: id),
              FileManager.default.fileExists(atPath: folder.path) else { return nil }
        return folder.appendingPathComponent(filename)
    }

    static func decode(_ data: Data) throws -> WidgetSnapshot {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .custom { decoder in
            let raw = try decoder.singleValueContainer().decode(String.self)
            if let date = try? Date.ISO8601FormatStyle(includingFractionalSeconds: true).parse(raw) {
                return date
            }
            return try Date.ISO8601FormatStyle().parse(raw)
        }
        return try decoder.decode(Self.self, from: data)
    }

    static func sample(at date: Date) -> Self {
        func bucket(_ pct: Double, _ minutes: Double) -> Bucket {
            Bucket(fiveHour: Window(remainingPct: pct, resetIso: date.addingTimeInterval(minutes * 60)))
        }
        return Self(schemaVersion: "1.0", collectedAtUtc: date,
                    antigravity: Antigravity(ok: true, gemini: bucket(86, 138), claude: bucket(65, 38)),
                    codex: Codex(ok: true, codex: bucket(42, 66)))
    }
}

struct QuotaEntry: TimelineEntry {
    let date: Date
    let snapshot: WidgetSnapshot?

    var staleAt: Date? { snapshot?.collectedAtUtc?.addingTimeInterval(20 * 60) }

    var status: String? {
        guard let staleAt else { return "未知" }
        return date >= staleAt ? "过期" : nil
    }
}

struct QuotaWidgetView: View {
    @Environment(\.widgetFamily) private var widgetFamily
    let entry: QuotaEntry
    var previewFamily: WidgetFamily?
    private var family: WidgetFamily { previewFamily ?? widgetFamily }
    private let names = ["Neon", "Opus", "Codex"]
    var theme: TriplusTheme = .slate

    private func statusColor(_ window: WidgetSnapshot.Window?, index: Int) -> Color {
        guard let window else { return TriplusPalette.critical }
        if let pct = window.remainingPct {
            if pct <= 10 { return TriplusPalette.critical }
            if pct <= 20 { return TriplusPalette.warning }
        }
        return theme.ringColors[index]
    }

    var body: some View {
        if let snapshot = entry.snapshot, snapshot.windows.contains(where: { $0?.remainingPct != nil }) {
            let windows = snapshot.windows
            if family == .systemSmall {
                VStack(spacing: 4) {
                    rings(windows, width: 7)
                    HStack(spacing: 2) {
                        ForEach(0..<3) { i in
                            VStack(spacing: 1) {
                                Text(names[i]).font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                                    .lineLimit(1).minimumScaleFactor(0.85)
                                percentage(windows[i]).minimumScaleFactor(0.75)
                            }
                            .frame(maxWidth: .infinity)
                        }
                    }
                }
            } else {
                HStack(spacing: 12) {
                    rings(windows, width: 9).frame(maxWidth: 108)
                    VStack(spacing: 11) {
                        ForEach(0..<3) { i in
                            HStack(spacing: 5) {
                                Circle().fill(statusColor(windows[i], index: i)).frame(width: 7, height: 7).widgetAccentable()
                                Text(names[i]).font(.system(size: 13.5, weight: .medium))
                                    .lineLimit(1).fixedSize(horizontal: true, vertical: false)
                                Spacer(minLength: 4)
                                percentage(windows[i])
                                    .fixedSize(horizontal: true, vertical: false)
                                countdown(windows[i]).frame(width: 52, alignment: .trailing)
                            }
                        }
                        HStack {
                            Text(entry.status.map { "数据" + $0 } ?? "更新于")
                            Spacer()
                            if let time = snapshot.collectedAtUtc { Text(time, style: .time) }
                        }
                        .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        } else {
            VStack(spacing: 6) {
                Image(systemName: "chart.pie").font(.title).widgetAccentable()
                Text("Triplus").font(.headline)
                Text("打开 Triplus HUD\n刷新额度").font(.caption).foregroundStyle(.secondary)
            }
            .multilineTextAlignment(.center)
        }
    }

    private func percentage(_ window: WidgetSnapshot.Window?) -> some View {
        Text(window?.remainingPct.map { "\(Int(min(100, max(0, $0)).rounded()))%" } ?? "—")
            .font(.system(size: family == .systemSmall ? 16 : 15, weight: .semibold, design: .rounded))
            .monospacedDigit().lineLimit(1)
    }

    private func countdown(_ window: WidgetSnapshot.Window?) -> some View {
        Group {
            if let reset = window?.resetIso {
                if reset > entry.date {
                    Text(timerInterval: entry.date...reset, countsDown: true)
                        .multilineTextAlignment(.trailing)
                } else {
                    Text("待刷新")
                }
            } else if let label = window?.countdown, !label.isEmpty {
                Text(label)
            } else {
                Text(window?.remainingPct == 100 ? "满额" : "—")
            }
        }
        .font(.system(size: 11.5)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.85)
        .foregroundStyle(.secondary)
    }

    private func rings(_ windows: [WidgetSnapshot.Window?], width: CGFloat) -> some View {
        ZStack {
            ForEach(0..<3) { i in
                let progress = min(1, max(0, (windows[i]?.remainingPct ?? 0) / 100))
                let color = statusColor(windows[i], index: i)
                ZStack {
                    Circle().stroke(color.opacity(0.18), lineWidth: width)
                    if progress > 0 {
                        Circle().trim(from: 0, to: progress)
                            .stroke(color, style: StrokeStyle(lineWidth: width, lineCap: .round))
                            .rotationEffect(.degrees(-90)).widgetAccentable()
                    }
                }
                .padding(width / 2 + CGFloat(i) * (width + 3))
            }
            Text(family == .systemSmall ? entry.status ?? "5h" : "5h")
                .font(.system(size: family == .systemSmall ? 11 : 14, weight: .semibold, design: .rounded))
        }
        .aspectRatio(1, contentMode: .fit)
    }
}

#if WIDGET_EXTENSION
struct QuotaProvider: TimelineProvider {
    func placeholder(in context: Context) -> QuotaEntry {
        let now = Date()
        return QuotaEntry(date: now, snapshot: .sample(at: now))
    }

    private func load() -> QuotaEntry {
        let cache = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent(WidgetSnapshot.filename)
        for url in [WidgetSnapshot.groupFile, cache].compactMap({ $0 }) {
            if let data = try? Data(contentsOf: url), let snapshot = try? WidgetSnapshot.decode(data) {
                return QuotaEntry(date: Date(), snapshot: snapshot)
            }
        }
        return QuotaEntry(date: Date(), snapshot: nil)
    }

    func getSnapshot(in context: Context, completion: @escaping (QuotaEntry) -> Void) {
        completion(context.isPreview ? placeholder(in: context) : load())
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<QuotaEntry>) -> Void) {
        let entry = load()
        var entries = [entry]
        if let staleAt = entry.staleAt, staleAt > entry.date {
            entries.append(QuotaEntry(date: staleAt, snapshot: entry.snapshot))
        }
        completion(Timeline(entries: entries, policy: .after(entry.date.addingTimeInterval(15 * 60))))
    }
}

private func quotaConfiguration(_ theme: TriplusTheme) -> some WidgetConfiguration {
    StaticConfiguration(kind: theme.widgetKind, provider: QuotaProvider()) { entry in
        QuotaWidgetView(entry: entry, theme: theme)
            .containerBackground(.fill.tertiary, for: .widget)
    }
    .configurationDisplayName(Text(theme.widgetDisplayName))
    .description("查看 Neon、Opus 和 Codex 的 5 小时剩余额度。")
    .supportedFamilies([.systemSmall, .systemMedium])
}

struct TriplusQuotaWidget: Widget {
    var body: some WidgetConfiguration { quotaConfiguration(.slate) }
}

struct TriplusSageQuotaWidget: Widget {
    var body: some WidgetConfiguration { quotaConfiguration(.sage) }
}

struct TriplusGraphiteQuotaWidget: Widget {
    var body: some WidgetConfiguration { quotaConfiguration(.graphite) }
}

struct TriplusPlumQuotaWidget: Widget {
    var body: some WidgetConfiguration { quotaConfiguration(.plum) }
}

struct TriplusTribandQuotaWidget: Widget {
    var body: some WidgetConfiguration { quotaConfiguration(.triband) }
}

@main
struct TriplusWidgetBundle: WidgetBundle {
    var body: some Widget {
        TriplusQuotaWidget()
        TriplusSageQuotaWidget()
        TriplusGraphiteQuotaWidget()
        TriplusPlumQuotaWidget()
        TriplusTribandQuotaWidget()
    }
}
#endif
