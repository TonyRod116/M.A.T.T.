import SwiftUI
import UIKit

enum Desk {
    // Estudio Grafito — warm anodized graphite ramp + acoustic sage accent
    static let background = Color(red: 0.047, green: 0.055, blue: 0.059)
    static let surface = Color(red: 0.078, green: 0.090, blue: 0.098)
    static let elevated = Color(red: 0.106, green: 0.122, blue: 0.133)
    static let codeWell = Color(red: 0.035, green: 0.043, blue: 0.047)
    static let line = Color.white.opacity(0.08)
    static let specular = Color.white.opacity(0.14)
    static let accent = Color(red: 0.620, green: 0.859, blue: 0.769)
    static let accentSoft = Color(red: 0.620, green: 0.859, blue: 0.769).opacity(0.14)
    static let accentInk = Color(red: 0.039, green: 0.078, blue: 0.063)
    static let warning = Color(red: 0.847, green: 0.663, blue: 0.400)
    static let danger = Color(red: 0.949, green: 0.455, blue: 0.439)
    static let dangerTrack = Color(red: 0.949, green: 0.455, blue: 0.439).opacity(0.22)
    static let dialCoreTop = Color(red: 0.102, green: 0.129, blue: 0.122)
    static let dialCoreBottom = Color(red: 0.055, green: 0.071, blue: 0.067)

    static func color(_ persona: Persona) -> Color {
        switch persona {
        case .jarvis: accent
        case .roberto: Color(red: 0.941, green: 0.663, blue: 0.427)
        case .trading: Color(red: 0.482, green: 0.788, blue: 0.588)
        case .rato: Color(red: 0.898, green: 0.808, blue: 0.604)
        }
    }

    static var backdrop: some View {
        ZStack {
            background
            RadialGradient(
                colors: [accent.opacity(0.07), .clear],
                center: UnitPoint(x: 0.5, y: 0.24),
                startRadius: 12,
                endRadius: 340
            )
        }
        .ignoresSafeArea()
    }

    static func cardBorder(highlight: Color? = nil) -> LinearGradient {
        LinearGradient(
            colors: [highlight ?? specular, line],
            startPoint: .top,
            endPoint: .bottom
        )
    }

    static func heading(_ title: String) -> some View {
        Text(title).font(.largeTitle.weight(.bold)).tracking(-1.1)
            .accessibilityAddTraits(.isHeader)
    }
}

struct TactileCardModifier: ViewModifier {
    var radius: CGFloat = 18
    var fill: Color = Desk.surface
    var highlight: Color? = nil

    func body(content: Content) -> some View {
        content
            .background(fill, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .stroke(Desk.cardBorder(highlight: highlight), lineWidth: 1)
            }
    }
}

extension View {
    func tactileCard(radius: CGFloat = 18, fill: Color = Desk.surface, highlight: Color? = nil) -> some View {
        modifier(TactileCardModifier(radius: radius, fill: fill, highlight: highlight))
    }
}

struct WorkspaceMark: View {
    let row: Conversation
    var size: CGFloat = 38

    private var cornerRadius: CGFloat { size <= 28 ? 7 : 10 }

    var body: some View {
        Group {
            switch row.persona {
            case .roberto:
                Image("BuildAppMark").resizable().scaledToFit()
                    .padding(size <= 28 ? 3 : 6)
                    .background(Color(red: 0.149, green: 0.118, blue: 0.090))
            case .rato:
                Image("RatoMark").resizable().scaledToFit()
            case .trading:
                Image("TradingMark").resizable().scaledToFit()
            case .jarvis:
                if row.provider == .local {
                    Image(systemName: "cpu")
                        .font(.system(size: size * 0.44, weight: .semibold))
                        .foregroundStyle(Desk.accent)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Desk.accentSoft)
                } else if row.project == nil || row.project == "M.A.T.T." || row.project == "General" {
                    Image("MattMark").resizable().scaledToFit()
                } else {
                    Image(systemName: "folder")
                        .font(.system(size: size * 0.44, weight: .medium))
                        .foregroundStyle(Desk.color(.jarvis))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Desk.elevated)
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .stroke(Desk.cardBorder(), lineWidth: 0.85)
        }
        .accessibilityHidden(true)
    }
}

/// Precision 60-tick machined acoustic dial with instant zero-inertia multi-band voice waves.
struct MachinedDialReticle: View {
    let meter: LiveAudioMeter
    let listening: Bool
    var speaking: Bool = false
    let reduceMotion: Bool
    let tint: Color

    private var activeMotion: Bool { (listening || speaking) && !reduceMotion }

    var body: some View {
        TimelineView(.animation(paused: !activeMotion)) { timeline in
            let time = activeMotion ? timeline.date.timeIntervalSinceReferenceDate : 0
            Canvas { context, size in
                drawDial(in: &context, size: size, time: time)
            }
        }
        .accessibilityHidden(true)
    }

    private func bandEnergy(at distFromCenter: CGFloat, snap: LiveAudioMeter.Snapshot, phase: CGFloat, direction: CGFloat) -> CGFloat {
        if listening {
            // Map 5 live frequency bands smoothly from center (bass/vowels) to outer wings (highs/sibilants).
            let bands: [CGFloat] = [snap.b0, snap.b1, snap.b2, snap.b3, snap.b4]
            let pos = max(0, min(1, distFromCenter)) * 4.0
            let low = Int(floor(pos))
            let high = min(4, low + 1)
            let frac = pos - CGFloat(low)
            let bandVal = bands[low] + (bands[high] - bands[low]) * frac
            return max(0, min(1, bandVal * 0.72 + snap.level * 0.28))
        }
        if speaking {
            let shifted = phase * 5.4 - distFromCenter * 2.2 * direction
            let pulse = 0.16 + 0.68 * abs(sin(shifted)) * (0.55 + 0.45 * sin(shifted * 2.3 + 0.6))
            return max(0, min(1, pulse))
        }
        return 0
    }

    private func drawDial(in context: inout GraphicsContext, size: CGSize, time: TimeInterval) {
        let center = CGPoint(x: size.width / 2, y: size.height / 2)
        let radius = min(size.width, size.height) / 2
        let outerR = radius * 0.96
        let innerGuideR = radius * 0.635
        let phase = CGFloat(time)
        let snap = listening ? meter.snapshot() : LiveAudioMeter.Snapshot(level: 0, b0: 0, b1: 0, b2: 0, b3: 0, b4: 0)
        let speakingCadence: CGFloat = activeMotion
            ? 0.22 + 0.58 * abs(sin(phase * 4.6)) * (0.55 + 0.45 * sin(phase * 9.1 + 0.7))
            : 0.34
        let energy: CGFloat = listening ? snap.level : (speaking ? speakingCadence : 0)

        // Subtle outer hairline boundary
        let outerCircle = Path(ellipseIn: CGRect(
            x: center.x - outerR, y: center.y - outerR,
            width: outerR * 2, height: outerR * 2
        ))
        context.stroke(outerCircle, with: .color(.white.opacity(listening ? 0.085 : 0.06)), lineWidth: 1)

        // Dashed inner telemetry guide track
        let guideCircle = Path(ellipseIn: CGRect(
            x: center.x - innerGuideR, y: center.y - innerGuideR,
            width: innerGuideR * 2, height: innerGuideR * 2
        ))
        context.stroke(
            guideCircle,
            with: .color(.white.opacity(listening ? 0.16 : 0.11)),
            style: StrokeStyle(lineWidth: 1, dash: [2, 6])
        )

        // Counter-rotating segmented HUD orbital ring (classic J.A.R.V.I.S. kinetic ring)
        if listening || speaking {
            let orbitR = radius * 0.675
            let drift = reduceMotion ? 0 : -Double(phase) * (listening ? 0.55 + Double(snap.level) * 1.15 : 0.30)
            let segments: [(Double, Double)] = [
                (0, 38),
                (118, 24),
                (212, 46),
            ]
            for (startDeg, spanDeg) in segments {
                let startRad = startDeg * .pi / 180 + drift
                var arc = Path()
                arc.addArc(
                    center: center,
                    radius: orbitR,
                    startAngle: .radians(startRad),
                    endAngle: .radians(startRad + spanDeg * .pi / 180),
                    clockwise: false
                )
                context.stroke(
                    arc,
                    with: .color(tint.opacity(0.24 + Double(energy) * 0.42)),
                    style: StrokeStyle(lineWidth: 1.25, lineCap: .round)
                )
            }
        }

        // Instant zero-inertia multi-band curved voice waves (top & bottom)
        drawVoiceWaveArc(in: &context, center: center, radius: radius, centerAngle: -.pi / 2,
                         snap: snap, energy: energy, phase: phase, direction: 1,
                         primaryOpacity: listening ? 0.98 : speaking ? 0.84 : 0.48)
        drawVoiceWaveArc(in: &context, center: center, radius: radius, centerAngle: .pi / 2,
                         snap: snap, energy: energy, phase: phase + 0.72, direction: -1,
                         primaryOpacity: listening ? 0.94 : speaking ? 0.78 : 0.30)

        // 60 precision graduated ticks snapping instantaneously with voice level
        var majorTicks = Path()
        var minorTicks = Path()
        for step in 0..<60 {
            let major = step % 5 == 0
            let angle = CGFloat(step) * (.pi / 30) - (.pi / 2)
            let ripple: CGFloat = activeMotion
                ? energy * radius * 0.072 * (0.28 + 0.72 * abs(sin(3 * angle - phase * 6.0)))
                : 0
            let r1 = radius * (major ? 0.535 : 0.568)
            let r2 = radius * (major ? 0.612 : 0.602) + ripple
            let p1 = CGPoint(x: center.x + cos(angle) * r1, y: center.y + sin(angle) * r1)
            let p2 = CGPoint(x: center.x + cos(angle) * r2, y: center.y + sin(angle) * r2)
            if major {
                majorTicks.move(to: p1)
                majorTicks.addLine(to: p2)
            } else {
                minorTicks.move(to: p1)
                minorTicks.addLine(to: p2)
            }
        }
        context.stroke(majorTicks, with: .color(tint.opacity(listening ? 0.60 + Double(energy) * 0.38 : speaking ? 0.62 : 0.50)),
                       style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
        context.stroke(minorTicks, with: .color(tint.opacity(listening ? 0.24 + Double(energy) * 0.30 : 0.20)),
                       style: StrokeStyle(lineWidth: 1.0, lineCap: .round))
    }

    private func drawVoiceWaveArc(
        in context: inout GraphicsContext,
        center: CGPoint,
        radius: CGFloat,
        centerAngle: CGFloat,
        snap: LiveAudioMeter.Snapshot,
        energy: CGFloat,
        phase: CGFloat,
        direction: CGFloat,
        primaryOpacity: Double
    ) {
        let baseR = radius * 0.76
        let sweepDeg: CGFloat = (listening || speaking) ? (96 + energy * 44) : 78
        let halfSweep = (sweepDeg * .pi / 180) / 2
        let maxSwing = radius * (listening ? 0.225 : 0.145)
        let steps = 96

        var primaryPath = Path()
        var secondaryPath = Path()
        var shimmerPath = Path()
        var upperAuraPoints: [CGPoint] = []
        var lowerAuraPoints: [CGPoint] = []
        var basePoints: [CGPoint] = []
        var primaryPoints: [CGPoint] = []
        upperAuraPoints.reserveCapacity(steps + 1)
        lowerAuraPoints.reserveCapacity(steps + 1)
        basePoints.reserveCapacity(steps + 1)
        primaryPoints.reserveCapacity(steps + 1)

        for idx in 0...steps {
            let u = CGFloat(idx) / CGFloat(steps)
            let angle = centerAngle - halfSweep + u * (halfSweep * 2)
            let cosA = cos(angle)
            let sinA = sin(angle)
            let distFromCenter = abs(u - 0.5) * 2.0
            let env = pow(max(0, sin(.pi * u)), 1.12)
            let localAmp: CGFloat = activeMotion ? bandEnergy(at: distFromCenter, snap: snap, phase: phase, direction: direction) : 0

            // Crisp live speech carriers driven directly by instantaneous frequency bands
            let c1 = sin(u * .pi * 7.0 - phase * 13.0 * direction) * 0.76
                + sin(u * .pi * 13.0 + phase * 18.5 * direction) * 0.24
            let c2 = sin(u * .pi * 5.0 + phase * 10.5 * direction) * 0.78
                + cos(u * .pi * 11.0 - phase * 15.0 * direction) * 0.22
            let c3 = cos(u * .pi * 9.0 - phase * 16.5 * direction)

            let idleBreath: CGFloat = activeMotion ? radius * 0.008 : 0
            let amp1 = env * (idleBreath + localAmp * maxSwing)
            let amp2 = env * (idleBreath * 0.7 + localAmp * maxSwing * 0.85)
            let amp3 = env * (localAmp * maxSwing * 0.65)
            let auraHalf = env * (radius * 0.006 + localAmp * maxSwing * 0.64)

            let pBase = CGPoint(x: center.x + cosA * baseR, y: center.y + sinA * baseR)
            let r1 = baseR + amp1 * c1
            let p1 = CGPoint(x: center.x + cosA * r1, y: center.y + sinA * r1)
            let r2 = baseR + amp2 * c2
            let p2 = CGPoint(x: center.x + cosA * r2, y: center.y + sinA * r2)
            let r3 = baseR + amp3 * c3
            let p3 = CGPoint(x: center.x + cosA * r3, y: center.y + sinA * r3)

            basePoints.append(pBase)
            primaryPoints.append(p1)
            upperAuraPoints.append(CGPoint(x: center.x + cosA * (baseR + auraHalf), y: center.y + sinA * (baseR + auraHalf)))
            lowerAuraPoints.append(CGPoint(x: center.x + cosA * (baseR - auraHalf), y: center.y + sinA * (baseR - auraHalf)))

            if idx == 0 {
                primaryPath.move(to: p1)
                secondaryPath.move(to: p2)
                shimmerPath.move(to: p3)
            } else {
                primaryPath.addLine(to: p1)
                secondaryPath.addLine(to: p2)
                shimmerPath.addLine(to: p3)
            }
        }

        if listening || speaking {
            var auraRibbon = Path()
            if let first = upperAuraPoints.first {
                auraRibbon.move(to: first)
                for pt in upperAuraPoints.dropFirst() { auraRibbon.addLine(to: pt) }
                for pt in lowerAuraPoints.reversed() { auraRibbon.addLine(to: pt) }
                auraRibbon.closeSubpath()
                context.fill(auraRibbon, with: .color(tint.opacity(0.06 + Double(energy) * 0.18)))
            }

            var primaryRibbon = Path()
            if let first = primaryPoints.first {
                primaryRibbon.move(to: first)
                for pt in primaryPoints.dropFirst() { primaryRibbon.addLine(to: pt) }
                for pt in basePoints.reversed() { primaryRibbon.addLine(to: pt) }
                primaryRibbon.closeSubpath()
                context.fill(primaryRibbon, with: .color(tint.opacity(0.08 + Double(energy) * 0.20)))
            }

            context.stroke(
                primaryPath,
                with: .color(tint.opacity(0.16 + Double(energy) * 0.26)),
                style: StrokeStyle(lineWidth: 7.0, lineCap: .round, lineJoin: .round)
            )
            context.stroke(
                secondaryPath,
                with: .color(tint.opacity(listening ? 0.54 + Double(energy) * 0.34 : 0.45)),
                style: StrokeStyle(lineWidth: 1.85, lineCap: .round, lineJoin: .round)
            )
            context.stroke(
                shimmerPath,
                with: .color(Color.white.opacity(0.10 + Double(energy) * 0.62)),
                style: StrokeStyle(lineWidth: 1.25, lineCap: .round, lineJoin: .round)
            )
        }

        context.stroke(
            primaryPath,
            with: .color(tint.opacity(primaryOpacity)),
            style: StrokeStyle(lineWidth: listening ? 2.8 : speaking ? 2.2 : 1.55, lineCap: .round, lineJoin: .round)
        )
    }
}

/// Compact reactive ring for the inline thread microphone.
struct VoiceRing: View {
    let meter: LiveAudioMeter
    let active: Bool
    let tint: Color

    var body: some View {
        TimelineView(.animation(paused: !active)) { _ in
            Canvas { context, size in
                let center = CGPoint(x: size.width / 2, y: size.height / 2)
                let diameter = min(size.width, size.height)
                let radius = diameter * 0.35
                let signal = active ? meter.snapshot().level : 0
                var wave = Path()
                for step in 0..<24 {
                    let angle = CGFloat(step) * .pi / 12
                    let envelope = 0.52 + 0.48 * abs(sin(3 * angle) * cos(2 * angle))
                    let end = radius + diameter * (0.025 + 0.13 * signal * envelope)
                    wave.move(to: CGPoint(x: center.x + cos(angle) * radius, y: center.y + sin(angle) * radius))
                    wave.addLine(to: CGPoint(x: center.x + cos(angle) * end, y: center.y + sin(angle) * end))
                }
                context.stroke(wave, with: .color(tint), style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
            }
        }
        .accessibilityHidden(true)
    }
}

struct MarkdownAnswer: View {
    let text: String
    let font: Font
    @State private var copiedBlockID: Int?

    private enum Block: Identifiable {
        case prose(Int, String)
        case code(Int, String, String)

        var id: Int {
            switch self {
            case .prose(let idx, _), .code(let idx, _, _): idx
            }
        }
    }

    private var blocks: [Block] {
        var result: [Block] = []
        let lines = text.components(separatedBy: .newlines)
        var proseBuffer: [String] = []
        var codeBuffer: [String] = []
        var inCode = false
        var language = ""
        var index = 0

        func flushProse() {
            let joined = proseBuffer.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            if !joined.isEmpty {
                result.append(.prose(index, joined))
                index += 1
            }
            proseBuffer.removeAll()
        }

        for line in lines {
            if line.trimmingCharacters(in: .whitespaces).hasPrefix("```") {
                if inCode {
                    result.append(.code(index, language, codeBuffer.joined(separator: "\n")))
                    index += 1
                    codeBuffer.removeAll()
                    language = ""
                    inCode = false
                } else {
                    flushProse()
                    language = String(line.trimmingCharacters(in: .whitespaces).dropFirst(3)).trimmingCharacters(in: .whitespaces)
                    inCode = true
                }
            } else if inCode {
                codeBuffer.append(line)
            } else {
                proseBuffer.append(line)
            }
        }
        if inCode && !codeBuffer.isEmpty {
            result.append(.code(index, language, codeBuffer.joined(separator: "\n")))
        } else {
            flushProse()
        }
        return result
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            ForEach(blocks) { block in
                switch block {
                case .prose(_, let content):
                    Text(.init(content))
                        .font(font)
                        .lineSpacing(3)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                case .code(let idx, let lang, let code):
                    VStack(alignment: .leading, spacing: 0) {
                        HStack {
                            Text(lang.isEmpty ? "code" : lang)
                                .font(.caption2.monospaced())
                                .foregroundStyle(.secondary)
                            Spacer()
                            Button {
                                UIPasteboard.general.string = code
                                copiedBlockID = idx
                                Task {
                                    try? await Task.sleep(for: .seconds(1.6))
                                    if copiedBlockID == idx { copiedBlockID = nil }
                                }
                            } label: {
                                Label(copiedBlockID == idx ? "Copied" : "Copy",
                                      systemImage: copiedBlockID == idx ? "checkmark" : "doc.on.doc")
                                    .font(.caption2.weight(.medium))
                            }
                            .buttonStyle(.plain)
                            .foregroundStyle(Desk.accent)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(Color.white.opacity(0.03))
                        .overlay(alignment: .bottom) { Rectangle().fill(Desk.line).frame(height: 1) }

                        ScrollView(.horizontal, showsIndicators: false) {
                            Text(code)
                                .font(.system(.footnote, design: .monospaced))
                                .foregroundStyle(Color(red: 0.839, green: 0.886, blue: 0.863))
                                .lineSpacing(3)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(12)
                        }
                    }
                    .background(Desk.codeWell, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay {
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(Desk.cardBorder(), lineWidth: 1)
                    }
                }
            }
        }
    }
}
