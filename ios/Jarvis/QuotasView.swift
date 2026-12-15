import SwiftUI

struct Quotas: View {
    @ObservedObject var model: AppModel
    @State private var displayedProvider: String?
    @State private var refreshing = false

    var body: some View {
        GeometryReader { area in
            let sideBySide = area.size.width >= 580 && area.size.height < 500
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Desk.heading("Usage")
                    Spacer()
                    Button {
                        guard !refreshing else { return }
                        refreshing = true
                        Task {
                            await model.refreshQuotas()
                            refreshing = false
                        }
                    } label: {
                        Group {
                            if refreshing {
                                ProgressView().controlSize(.small).tint(Desk.accent)
                            } else {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 14, weight: .semibold))
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .frame(width: 34, height: 34)
                        .background(Desk.surface, in: Circle())
                        .overlay { Circle().stroke(Desk.line, lineWidth: 1) }
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(refreshing)
                    .accessibilityLabel("Refresh usage")
                }

                if model.quotas.isEmpty {
                    Text("No numbers to report yet.")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .tactileCard(radius: 16)
                } else {
                    ViewThatFits(in: .vertical) {
                        if sideBySide {
                            HStack(alignment: .top, spacing: 12) {
                                ForEach(model.quotas) { provider in
                                    providerPanel(provider, compact: true)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                }
                            }
                            .fixedSize(horizontal: false, vertical: true)
                        } else {
                            providers(compact: false)
                            providers(compact: true)
                        }
                        selectedProvider
                    }
                }
            }
            .padding(.horizontal, 18)
            .padding(.top, 2)
            .padding(.bottom, 4)
        }
        .task { await model.refreshQuotas() }
    }

    private func providers(compact: Bool) -> some View {
        VStack(alignment: .leading, spacing: compact ? 7 : 10) {
            ForEach(model.quotas) { provider in
                providerPanel(provider, compact: compact)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var selectedProvider: some View {
        let provider = model.quotas.first { $0.id == displayedProvider } ?? model.quotas.first
        let selection = Binding(get: { provider?.id ?? "" }, set: { displayedProvider = $0 })
        return VStack(alignment: .leading, spacing: 8) {
            Picker("Usage provider", selection: selection) {
                ForEach(model.quotas) { quota in
                    Text(quota.name).tag(quota.id)
                }
            }
            .pickerStyle(.menu)
            if let provider {
                providerPanel(provider, compact: true)
            }
        }
    }

    private func monogram(for provider: Quota) -> String {
        switch provider.id.lowercased() {
        case "codex", "openai": return "CX"
        case "claude", "anthropic": return "CL"
        case "gemini", "antigravity": return "GM"
        default: return String(provider.name.prefix(2)).uppercased()
        }
    }

    private func providerPanel(_ provider: Quota, compact: Bool) -> some View {
        VStack(alignment: .leading, spacing: compact ? 5 : 7) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .center, spacing: 8) {
                    providerName(provider, compact: compact)
                    Spacer(minLength: 0)
                    observation(provider)
                }
                VStack(alignment: .leading, spacing: 2) {
                    providerName(provider, compact: compact)
                    observation(provider)
                }
            }
            quotaWindow(provider.windows.first { $0.label == "WEEK" }, weekly: true, compact: compact)
            quotaWindow(provider.windows.first { $0.label == "5H" }, weekly: false, compact: compact)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, compact ? 9 : 11)
        .tactileCard(radius: compact ? 15 : 17)
    }

    private func providerName(_ provider: Quota, compact: Bool) -> some View {
        HStack(spacing: 8) {
            Text(monogram(for: provider))
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(.secondary)
                .frame(width: 22, height: 22)
                .background(Desk.elevated, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay { RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Desk.line, lineWidth: 1) }
            Text(provider.name)
                .font(compact ? .subheadline.weight(.semibold) : .headline)
                .accessibilityAddTraits(.isHeader)
        }
    }

    @ViewBuilder
    private func observation(_ provider: Quota) -> some View {
        if let time = provider.observedAt {
            let date = Date(timeIntervalSince1970: time)
            let age = max(0, Date().timeIntervalSince(date))
            let stale = age > 480
            Text(relativeFreshness(age: age, date: date, stale: stale))
                .font(.caption2)
                .foregroundStyle(stale ? Desk.warning : Color.secondary)
                .accessibilityLabel("\(stale ? "Stale reading" : "Updated") · \(displayDate(date, full: true))")
        }
    }

    private func relativeFreshness(age: TimeInterval, date: Date, stale: Bool) -> String {
        if age < 60 { return "Updated just now" }
        if age < 3600 {
            let mins = Int(age / 60)
            return stale ? "Stale · \(mins)m ago" : "Updated \(mins)m ago"
        }
        if age < 86400 {
            let hours = Int(age / 3600)
            return stale ? "Stale · \(hours)h ago" : "Updated \(hours)h ago"
        }
        return "Last reading · \(displayDate(date))"
    }

    private func quotaWindow(_ window: Quota.Window?, weekly: Bool, compact: Bool) -> some View {
        let label = weekly ? "7 days" : "5 hours"
        let segments = weekly ? 7 : 5
        let value = window.map { "\(Int($0.remaining.rounded()))% left" } ?? "No reading"
        let tone = window.map { allowanceColor($0.remaining) }
        let low = window.map { $0.remaining <= 20 } ?? false
        return VStack(alignment: .leading, spacing: compact ? 3 : 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(label)
                    .font(weekly ? .footnote.weight(.medium) : .caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Text(value)
                    .font(weekly ? (compact ? .headline.weight(.semibold) : .title3.weight(.semibold)) : .caption.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(tone ?? Color.secondary)
            }
            GeometryReader { row in
                HStack(spacing: 4) {
                    ForEach(0..<segments, id: \.self) { index in
                        let progress = window?.remaining ?? 0
                        let fill = min(1, max(0, progress / 100 * Double(segments) - Double(index)))
                        GeometryReader { segment in
                            ZStack(alignment: .leading) {
                                Rectangle().fill(low ? Desk.dangerTrack : Color.white.opacity(0.08))
                                Rectangle().fill((tone ?? Color.white.opacity(0.08)).opacity(weekly || low ? 1 : 0.85))
                                    .frame(width: segment.size.width * CGFloat(fill))
                            }
                            .clipShape(RoundedRectangle(cornerRadius: 3, style: .continuous))
                        }
                    }
                }
                .frame(width: row.size.width * (weekly ? 1 : 0.64))
            }
            .frame(height: weekly ? (compact ? 11 : 13) : (compact ? 4.5 : 5.5))
            .accessibilityHidden(true)
            if let window {
                let date = Date(timeIntervalSince1970: window.resetsAt)
                Text("Resets \(displayDate(date))")
                    .font(.caption2).foregroundStyle(.secondary)
                    .accessibilityLabel("Resets \(displayDate(date, full: true))")
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func allowanceColor(_ remaining: Double) -> Color {
        if remaining <= 20 { return Desk.danger }
        if remaining <= 40 { return Desk.warning }
        let level = min(1, (remaining - 40) / 60)
        return Color(red: (134 - 43 * level) / 255, green: (157 + 84 * level) / 255,
                     blue: (147 + 46 * level) / 255)
    }

    private func displayDate(_ date: Date, full: Bool = false) -> String {
        let style = Date.FormatStyle.dateTime.month(.abbreviated).day().hour().minute()
            .locale(Locale(identifier: "en_US"))
        return date.formatted(full || !Calendar.current.isDate(date, equalTo: Date(), toGranularity: .year)
                              ? style.year() : style)
    }
}
