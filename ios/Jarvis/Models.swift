import Foundation
import Security

enum DictationLanguage: String, CaseIterable, Identifiable {
    case english = "en-US"
    case spanish = "es-ES"

    var id: String { rawValue }
    var name: String { self == .english ? "English" : "Español" }
    var code: String { self == .english ? "en" : "es" }
    var greeting: String { self == .english ? "Hello" : "Hola" }
}

struct ComputerDictation: Decodable {
    let text: String
    let language: String

    var detectedLanguage: DictationLanguage? {
        DictationLanguage.allCases.first { $0.code == language }
    }
}

enum ReplyTextSize: String, CaseIterable, Identifiable {
    case standard = "Standard"
    case large = "Large"
    case extraLarge = "Extra large"

    var id: String { rawValue }
    var scale: Double {
        switch self {
        case .standard: 1
        case .large: 1.22
        case .extraLarge: 1.44
        }
    }
}

struct ReplyReadout {
    private var thread: String?
    private var expected: Set<String> = []
    private(set) var waiting: [String] = []

    mutating func follow(_ visibleThread: String?) {
        guard thread != visibleThread else { return }
        thread = visibleThread
        expected.removeAll()
        waiting.removeAll()
    }

    mutating func observe(pending: [String], completed: [String], submitted: String? = nil) {
        guard thread != nil else { return }
        expected.formUnion(pending)
        if let submitted { expected.insert(submitted) }
        for id in completed where expected.remove(id) != nil { waiting.append(id) }
    }

    mutating func take() -> String? { waiting.isEmpty ? nil : waiting.removeFirst() }

    mutating func discardWaiting() { waiting.removeAll() }
}

enum Persona: String, CaseIterable, Identifiable, Codable {
    case jarvis, roberto, trading, rato
    var id: String { rawValue }
    var name: String {
        switch self {
        case .jarvis: return "M.A.T.T."
        case .roberto: return "BuildApp"
        case .trading: return "Trading"
        case .rato: return "RaS"
        }
    }
    var recognitionNames: [String] {
        switch self {
        case .jarvis: return ["M.A.T.T.", "Matt", "Jarvis"]
        case .roberto: return ["BuildApp", "Build App", "Roberto"]
        case .trading: return ["Trading", "MTM Trading", "Dalio"]
        case .rato: return ["RaS", "Rato al Sol", "Solete"]
        }
    }
    var project: String {
        switch self {
        case .jarvis: return "M.A.T.T."
        case .roberto: return "BuildApp"
        case .trading: return "Trading"
        case .rato: return "RaS"
        }
    }
    var rate: Float {
        switch self {
        case .jarvis: return 0.46
        case .roberto: return 0.47
        case .trading: return 0.44
        case .rato: return 0.48
        }
    }

    func voiceSample(_ language: DictationLanguage) -> String {
        switch (self, language) {
        case (.jarvis, .spanish): "Hola, Tony. ¿En qué trabajamos hoy?"
        case (.jarvis, .english): "Hello, Tony. What are we working on today?"
        case (.roberto, .spanish): "Dime qué parte de BuildApp revisamos."
        case (.roberto, .english): "Tell me where to start in BuildApp."
        case (.trading, .spanish): "Primero los datos. ¿Qué comprobamos en Trading?"
        case (.trading, .english): "Data first. What are we checking in Trading?"
        case (.rato, .spanish): "¿Qué revisamos en Rato al Sol?"
        case (.rato, .english): "What should we check in Rato al Sol?"
        }
    }
}

enum Provider: String, Codable, CaseIterable {
    case openai, claude, gemini, local

    var name: String {
        switch self {
        case .openai: return "Codex"
        case .claude: return "Claude"
        case .gemini: return "Antigravity"
        case .local: return "Local AI"
        }
    }
}

enum LocalQualityProfile: String, CaseIterable, Identifiable, Codable {
    case fast, smart, quality, deep, max

    var id: String { rawValue }
    var label: String {
        switch self {
        case .fast: return "Fast"
        case .smart: return "Auto"
        case .quality: return "Quality"
        case .deep: return "Deep"
        case .max: return "Max"
        }
    }
}

struct InstantReply: Equatable {
    let question: String
    let answer: String
    let routeLabel: String?
    let latencyMs: Int?
    let isSystem: Bool
}

struct Conversation: Codable, Identifiable, Equatable {
    let id: String
    let persona: Persona
    let title: String
    let provider: Provider
    let status: String?
    let updated: Double?
    var project: String? = nil
    var modelOverride: String? = nil
    var effortOverride: String? = nil
    var unreadCount: Int? = nil
    var progress: String? = nil

    var projectName: String { project ?? persona.project }

    var modelLabel: String? {
        switch modelOverride {
        case "claude-opus-5-5": return "Opus 5.5"
        case "claude-sonnet-5-5": return "Sonnet 5.5"
        case "gemini-4-neon-xhigh": return "Neon XHigh"
        case "gemini-4-neon-high": return "Neon High"
        case "gemini-4-carbon-medium": return "Carbon"
        case "auto": return "Auto"
        case "imagen": return "Z-Image"
        case "editar": return "FLUX"
        case "ltx": return "LTX 2.5"
        case "video": return "Wan 2.2"
        case "musica": return "ACE-Step"
        case "hyperframes": return "Cine"
        case "codigo": return "Coder Next"
        case "qwen": return "Qwen4"
        case "gemma": return "Gemma 4"
        case "deepseek": return "DeepSeek"
        default: return modelOverride
        }
    }

    var providerLabel: String {
        [provider.name, modelLabel, effortOverride?.capitalized].compactMap { $0 }.joined(separator: " · ")
    }

    var activityDate: Date? {
        updated.flatMap { $0.isFinite && $0 > 0 ? Date(timeIntervalSince1970: $0) : nil }
    }

    var activityLabel: String { statusText ?? "No local activity" }

    var statusText: String? {
        switch status {
        case "queued": return "Queued"
        case "running": return "Running"
        case "completed": return "Answered"
        case "cancelled": return "Cancelled"
        case "interrupted": return "Unconfirmed"
        case "failed": return "Needs attention"
        default: return nil
        }
    }
}

struct Repository: Decodable, Identifiable {
    let id: String
    let name: String
    let persona: Persona
}

struct VoiceEngineInfo: Decodable, Equatable {
    let available: Bool
    let engine: String
    let model: String?
    let device: String?

    var summary: String {
        [engine, model, device].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
    }

    var displayName: String {
        switch engine {
        case "qwen3-tts": return "Qwen3-TTS"
        case "kokoro-82m": return "Kokoro-82M"
        case "piper": return "Piper (CPU)"
        case "faster-whisper": return "faster-whisper"
        case "whisper-cpp": return "whisper.cpp"
        default: return engine
        }
    }
}

enum SpeechChunker {
    static func split(_ text: String, maxChunk: Int = 220) -> [String] {
        var cleaned = text.replacingOccurrences(of: #"```[\s\S]*?```"#, with: " code block omitted. ", options: .regularExpression)
        cleaned = cleaned.replacingOccurrences(of: #"`([^`]+)`"#, with: "$1", options: .regularExpression)
        cleaned = cleaned.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]+\)"#, with: "$1", options: .regularExpression)
        cleaned = cleaned.replacingOccurrences(of: #"[*_~#>]+"#, with: " ", options: .regularExpression)
        cleaned = cleaned.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return [] }
        let limited = String(cleaned.prefix(1600))
        var sentences: [String] = []
        limited.enumerateSubstrings(in: limited.startIndex..<limited.endIndex, options: .bySentences) { sub, _, _, _ in
            if let s = sub?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty {
                sentences.append(s)
            }
        }
        if sentences.isEmpty { sentences = [limited] }
        var chunks: [String] = []
        var current = ""
        for part in sentences {
            if part.count > maxChunk {
                if !current.isEmpty { chunks.append(current); current = "" }
                var buf = ""
                for word in part.split(separator: " ") {
                    let candidate = buf.isEmpty ? String(word) : "\(buf) \(word)"
                    if candidate.count > maxChunk && !buf.isEmpty {
                        chunks.append(buf)
                        buf = String(word)
                    } else {
                        buf = candidate
                    }
                }
                if !buf.isEmpty { chunks.append(buf) }
            } else if current.isEmpty {
                current = part
            } else if current.count + 1 + part.count <= maxChunk && current.count < 65 {
                current += " " + part
            } else {
                chunks.append(current)
                current = part
            }
        }
        if !current.isEmpty { chunks.append(current) }
        return chunks
    }

    /// Short, natural spoken summary for automatic J.A.R.V.I.S. readout of long or code-heavy replies.
    static func digest(_ text: String, language: DictationLanguage, maxChars: Int = 240) -> String {
        let hadCode = text.contains("```")
        var prose = text.replacingOccurrences(of: #"```[\s\S]*?```"#, with: " ", options: .regularExpression)
        prose = prose.replacingOccurrences(of: #"`([^`]+)`"#, with: "$1", options: .regularExpression)
        prose = prose.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]+\)"#, with: "$1", options: .regularExpression)
        prose = prose.replacingOccurrences(of: #"(?m)^\s*[-*•]\s+"#, with: "", options: .regularExpression)
        prose = prose.replacingOccurrences(of: #"[*_~#>]+"#, with: " ", options: .regularExpression)
        prose = prose.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prose.isEmpty else {
            return language == .english ? "Done. The code and details are on screen." : "Listo. Tienes el código y el detalle en pantalla."
        }
        if !hadCode && prose.count <= maxChars + 40 {
            return prose
        }
        var sentences: [String] = []
        prose.enumerateSubstrings(in: prose.startIndex..<prose.endIndex, options: .bySentences) { sub, _, _, stop in
            if let s = sub?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty {
                sentences.append(s)
                if sentences.count >= 2 || sentences.joined(separator: " ").count >= maxChars {
                    stop = true
                }
            }
        }
        var summary = sentences.isEmpty ? String(prose.prefix(maxChars)) : sentences.joined(separator: " ")
        if summary.count > maxChars + 30 {
            summary = String(summary.prefix(maxChars)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !summary.hasSuffix(".") && !summary.hasSuffix("?") && !summary.hasSuffix("!") { summary += "." }
        }
        let suffix = language == .english ? "Full details are on screen." : "Tienes el detalle completo en pantalla."
        return "\(summary) \(suffix)"
    }
}

enum SpokenThreadMatcher {
    enum MatchResult {
        case selected(Conversation, instruction: String?)
        case narrowed([Conversation])
        case none
    }

    private static let numberWords: [String: String] = [
        "cero": "0", "uno": "1", "una": "1", "dos": "2", "tres": "3", "cuatro": "4",
        "cinco": "5", "seis": "6", "siete": "7", "ocho": "8", "nueve": "9", "diez": "10",
        "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
        "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    ]
    private static let ignoredWords: Set<String> = [
        "el", "la", "lo", "los", "las", "de", "del", "en", "con", "era", "opcion", "quiero",
        "por", "favor", "version", "hilo", "conversacion", "abre", "abreme", "pon", "ponme",
        "entra", "vamos", "al", "a", "numero", "the", "an", "in", "on", "with", "please",
        "option", "number", "thread", "conversation", "open", "resume",
    ]

    static func normalizeVersions(_ raw: String) -> String {
        var text = raw.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
        let parts = text.split(whereSeparator: { $0.isWhitespace }).map { word -> String in
            let trimmed = word.trimmingCharacters(in: CharacterSet.punctuationCharacters.subtracting(CharacterSet(charactersIn: ".")))
            if trimmed == "punto" || trimmed == "point" || trimmed == "dot" { return "." }
            return numberWords[trimmed] ?? String(word)
        }
        text = parts.joined(separator: " ")
        // Collapse spaced dot sequences between digits ("1 . 5 . 1" -> "1.5.1")
        while let range = text.range(of: #"(\d)\s*\.\s*(\d)"#, options: .regularExpression) {
            let collapsed = text[range].replacingOccurrences(of: " ", with: "")
            if collapsed == String(text[range]) { break }
            text.replaceSubrange(range, with: collapsed)
        }
        return text
    }

    static func versionKeys(in text: String) -> Set<String> {
        let folded = text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
        guard let regex = try? NSRegularExpression(pattern: #"(?:^|[^\p{L}\p{N}])v?(\d+(?:\.\d+)+)(?=$|[^\p{L}\p{N}])"#) else {
            return []
        }
        let ns = folded as NSString
        var keys = Set<String>()
        for match in regex.matches(in: folded, range: NSRange(location: 0, length: ns.length)) {
            let ver = ns.substring(with: match.range(at: 1))
            keys.insert(ver)
            keys.insert(ver.replacingOccurrences(of: ".", with: ""))
        }
        return keys
    }

    private static func rowTokens(_ row: Conversation) -> Set<String> {
        let label = row.title + " " + row.provider.name + " " + row.projectName
        let folded = label.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
        var tokens = Set(folded.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init))
        for tok in Array(tokens) {
            if tok.hasPrefix("v"), tok.count > 1, tok.dropFirst().allSatisfy(\.isNumber) {
                tokens.insert(String(tok.dropFirst()))
            }
        }
        tokens.formUnion(versionKeys(in: label))
        return tokens
    }

    static func match(spoken raw: String, rows: [Conversation], allCandidates: [Conversation]) -> MatchResult {
        if let direct = matchCore(spoken: raw, rows: rows, allCandidates: allCandidates, instruction: nil) {
            return direct
        }
        // Try splitting "<thread reference> [, / y / and / para / to] <follow-up instruction>"
        let splitPatterns = [
            #",\s+"#,
            #"\s+(?:y|and)\s+"#,
            #"\s+(?:para|to)\s+"#,
        ]
        for pattern in splitPatterns {
            guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else { continue }
            let ns = raw as NSString
            let matches = regex.matches(in: raw, range: NSRange(location: 0, length: ns.length))
            for m in matches {
                let left = ns.substring(to: m.range.location).trimmingCharacters(in: .whitespacesAndNewlines)
                let right = ns.substring(from: m.range.location + m.range.length).trimmingCharacters(in: .whitespacesAndNewlines)
                guard !left.isEmpty, right.count >= 3 else { continue }
                if case .selected(let row, _)? = matchCore(spoken: left, rows: rows, allCandidates: allCandidates, instruction: right) {
                    return .selected(row, instruction: right)
                }
            }
        }
        return .none
    }

    private static func matchCore(spoken raw: String, rows: [Conversation],
                                  allCandidates: [Conversation], instruction: String?) -> MatchResult? {
        let normalized = normalizeVersions(raw)
        let versions = versionKeys(in: normalized)
        let rawTokens = normalized.split(whereSeparator: { !$0.isLetter && !$0.isNumber && $0 != "." }).map(String.init)

        // 1. Ordinals ("primera", "la 2", "second", etc.)
        let ordinals = [["first", "primero", "primera", "uno", "1"],
                        ["second", "segundo", "segunda", "dos", "2"],
                        ["third", "tercero", "tercera", "tres", "3"],
                        ["fourth", "cuarto", "cuarta", "4"], ["fifth", "quinto", "quinta", "5"]]
        let ordinalWords = rawTokens.filter { !ignoredWords.contains($0) }
        if ordinalWords.count == 1, let word = ordinalWords.first, !word.contains("."),
           let index = ordinals.firstIndex(where: { $0.contains(word) }), rows.indices.contains(index) {
            return .selected(rows[index], instruction: instruction)
        }

        // 2. Version-first matching ("la 1.5.1" -> matches "v1.5.1", "1.5.1 release", etc.)
        if !versions.isEmpty {
            let extraWords = Set(rawTokens.flatMap { tok -> [String] in
                if tok.contains(".") { return [] }
                let cleaned = tok.hasPrefix("v") && tok.count > 1 && tok.dropFirst().allSatisfy(\.isNumber) ? String(tok.dropFirst()) : tok
                return ignoredWords.contains(cleaned) ? [] : [cleaned]
            })
            let hits = allCandidates.filter { row in
                let rt = rowTokens(row)
                return !versions.isDisjoint(with: rt) && extraWords.isSubset(of: rt)
            }
            if hits.count == 1, let only = hits.first { return .selected(only, instruction: instruction) }
            let visibleHits = hits.filter { hit in rows.contains { $0.id == hit.id } }
            if visibleHits.count == 1, let only = visibleHits.first { return .selected(only, instruction: instruction) }
            if hits.count > 1 { return .narrowed(Array(hits.prefix(5))) }
        }

        // 3. General token subset matching
        let plainTokens = normalized.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init)
        let key = Set(plainTokens).subtracting(ignoredWords)
        guard !key.isEmpty else { return nil }
        let hits = allCandidates.filter { key.isSubset(of: rowTokens($0)) }
        if hits.count == 1, let only = hits.first { return .selected(only, instruction: instruction) }
        let visibleHits = hits.filter { hit in rows.contains { $0.id == hit.id } }
        if visibleHits.count == 1, let only = visibleHits.first { return .selected(only, instruction: instruction) }
        if hits.count > 1 && hits.count <= 4 { return .narrowed(hits) }
        return nil
    }
}

struct NativePreviewTurn: Decodable, Equatable {
    let role: String
    let text: String
}

struct GatewayEvent: Decodable, Equatable {
    let id: String
    let conversation: String?
    let status: String
    var progress: String? = nil
}

struct DiagnosticReport: Decodable, Equatable {
    struct GatewayCheck: Decodable, Equatable {
        let ok: Bool
        let uptimeSeconds: Int
        let activeJobs: Int
        let sseClients: Int
    }
    struct EngineCheck: Decodable, Equatable {
        let ok: Bool
        let engine: String
        let model: String?
        let device: String?
        let warm: Bool
    }
    struct VoiceCheck: Decodable, Equatable {
        let stt: EngineCheck
        let tts: EngineCheck
    }
    struct ProviderCheck: Decodable, Identifiable, Equatable {
        let id: String
        let name: String
        let ok: Bool
        let stale: Bool
        let detail: String
    }
    struct CatalogCheck: Decodable, Equatable {
        let conversations: Int
        let repositories: Int
    }
    let ok: Bool
    let gateway: GatewayCheck
    let voice: VoiceCheck
    let providers: [ProviderCheck]
    let catalog: CatalogCheck
    let checkedAt: Double
}

struct DiagnosticRunResult: Equatable {
    let rttMs: Int?
    let report: DiagnosticReport?
    let linkTitle: String
    let linkDetail: String
    let linkOK: Bool
}

struct ConversationLibrary: Decodable {
    let conversations: [Conversation]
    let repositories: [Repository]?
    let whisper: Bool?
    let stt: VoiceEngineInfo?
    let tts: VoiceEngineInfo?
    let antigravityAcp: Bool?
    let localAi: Bool?
}

struct RoutePlan: Decodable {
    enum Action: String, Decodable {
        case resume, new, choose, browse, open, report
        case fastAnswer = "fast_answer"
        case systemAction = "system_action"
        case localStudio = "local_studio"
    }
    let action: Action
    let conversation: Conversation?
    let choices: [Conversation]?
    let projects: [Persona]?
    let prompt: String?
    let persona: Persona?
    let provider: Provider?
    let title: String?
    var instruction: String? = nil
    var watch: Bool? = nil
    var projectName: String? = nil
    var repository: String? = nil
    var openOnly: Bool? = nil
    var model: String? = nil
    var effort: String? = nil
    var answer: String? = nil
    var routeLabel: String? = nil
    var routeLevel: Int? = nil
    var localMode: String? = nil
    var localProfile: String? = nil
    var specialist: String? = nil
    var skill: String? = nil
    var systemAction: String? = nil
    var readOnly: Bool? = nil
    var sierraGuard: Bool? = nil
    var latencyMs: Int? = nil
}

struct ComputerSpeechPause {
    enum State: Equatable { case listening, finished, noSpeech }
    private var voicedFrames = 0
    private var firstSpeech: TimeInterval?
    private var lastSpeech: TimeInterval?
    var hasSpoken: Bool { lastSpeech != nil }

    mutating func update(power: Float, time: TimeInterval) -> State {
        if power >= -48 {
            voicedFrames += 1
            if voicedFrames >= 3 || lastSpeech != nil {
                if firstSpeech == nil { firstSpeech = time }
                lastSpeech = time
            }
        } else {
            voicedFrames = 0
        }
        if let lastSpeech {
            let speechSpan = lastSpeech - (firstSpeech ?? lastSpeech)
            let threshold: TimeInterval = speechSpan >= 1.2 ? 1.05 : 1.8
            return time - lastSpeech >= threshold ? .finished : .listening
        }
        return time >= 9 ? .noSpeech : .listening
    }
}

struct Ticket: Decodable, Identifiable {
    let id: String
    let persona: Persona
    let text: String
    let status: String
    let model: String?
    let provider: String?
    let effort: String?
    let answer: String?
    let usage: Int?
    let cachedInput: Int?
    let inputTokens: Int?
    let outputTokens: Int?
    let quotaAtStart: Double?
    let reroutedModel: String?
    let category: String?
    let durationMs: Int?
    let error: String?
    let fast: Int
    let conversation: String?
    let seen: Int?
    let progress: String?
    let routeReason: String?

    var isPending: Bool { status == "queued" || status == "running" }
    var hasAuditWarning: Bool {
        (routeReason?.localizedCaseInsensitiveContains("resultado parcial") == true)
            || (answer?.localizedCaseInsensitiveContains("resultado parcial") == true)
    }
    var decisionText: String? {
        switch category {
        case "mechanical": return "Focused question"
        case "routine": return "Routine task"
        case "complex": return "Multi-step task"
        case "critical": return "High-impact decision"
        case "explicit": return "Explicit choice"
        default: return nil
        }
    }
    var receiptText: String {
        let service: String = {
            switch provider {
            case "claude": return "Claude"
            case "gemini": return "Antigravity"
            case "local": return "Local AI"
            default: return "Codex"
            }
        }()
        let fields: [String?] = [
            service, model, effort, fast == 1 ? "Turbo requested" : nil,
            reroutedModel.map { "Codex switched to \($0)" }, decisionText,
            quotaAtStart.map { "\(Int($0.rounded()))% usage allowance at start" },
            provider == "local" ? routeReason : nil,
        ]
        return fields.compactMap { $0 }.joined(separator: " · ")
    }
    var consumptionText: String? {
        guard !isPending else { return nil }
        let duration = durationMs.map { milliseconds in
            milliseconds < 1000
                ? "\(milliseconds.formatted()) ms"
                : "\((Double(milliseconds) / 1000).formatted(.number.precision(.fractionLength(0...1)))) s"
        }
        let total: String?
        if usage == 0 && (model == nil || provider == "local") {
            total = "Local · 0 tokens"
        } else if let usage {
            total = "\(usage.formatted()) tokens"
        } else if model != nil && inputTokens == nil && outputTokens == nil && cachedInput == nil {
            total = "Token usage unavailable"
        } else {
            total = nil
        }
        let fields = [
            duration, total,
            inputTokens.map { "\($0.formatted()) input" },
            outputTokens.map { "\($0.formatted()) output" },
            cachedInput.map { "\($0.formatted()) cached input" },
        ].compactMap { $0 }
        return fields.isEmpty ? nil : fields.joined(separator: " · ")
    }
    var statusText: String {
        switch status {
        case "queued": return "Queued"
        case "running": return "Running"
        case "completed": return "Completed"
        case "cancelled": return "Cancelled"
        case "interrupted": return "Unconfirmed"
        default: return "Needs attention"
        }
    }
}

struct Quota: Decodable, Identifiable {
    struct Window: Decodable, Identifiable {
        let label: String
        let remaining: Double
        let resetsAt: Double
        var id: String { label }
    }
    let provider: String
    let windows: [Window]
    let observedAt: Double?
    var id: String { provider }
    var name: String {
        switch provider {
        case "codex": return "Codex"
        case "claude": return "Claude"
        case "gemini": return "Gemini"
        default: return provider
        }
    }
}

struct Submission: Codable {
    let id: String
    let persona: Persona
    let text: String
    let fast: Bool
    let conversation: String?
    let profile: String?

    init(id: String, persona: Persona, text: String, fast: Bool,
         conversation: String? = nil, profile: String? = nil) {
        self.id = id
        self.persona = persona
        self.text = text
        self.fast = fast
        self.conversation = conversation
        self.profile = profile
    }
}

struct ParsedSpeech {
    let persona: Persona
    let text: String
    let fast: Bool

    private static let edges = CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters)
    static func routerGreeting(_ value: String) -> String? {
        let pattern = #"^[¡¿\s]*(?:hola|hello|hey|hi)[\s,]+(?:matt?|m[.\s]+a[.\s]+t[.\s]+t)\b"#
        guard let match = value.range(of: pattern, options: [.regularExpression, .caseInsensitive]) else { return nil }
        return String(value[match.upperBound...]).trimmingCharacters(in: edges)
    }

    static func isDismissal(_ value: String) -> Bool {
        let folded = clean(value)
        let dismissals: Set<String> = [
            "nada", "nada mas", "eso es todo", "gracias", "muchas gracias", "listo", "ya esta",
            "vale", "vale gracias", "perfecto gracias", "de momento nada", "ahora nada",
            "nothing", "nothing else", "thats all", "that s all", "thanks", "thank you",
            "all good", "never mind", "nevermind", "stop", "cancela", "cancel",
        ]
        return dismissals.contains(folded)
    }

    static func renameTitle(_ value: String) -> String? {
        let pattern = #"^[¡¿\s]*(?:a este(?: hilo)? ll[aá]malo|renombra (?:este|el) hilo como|call this(?: thread)?|rename this thread to)\s+"#
        guard let match = value.range(of: pattern, options: [.regularExpression, .caseInsensitive]) else { return nil }
        let title = String(value[match.upperBound...]).trimmingCharacters(in: edges)
        return title.isEmpty ? nil : title
    }
    private static func clean(_ value: String) -> String {
        value.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
            .trimmingCharacters(in: edges)
    }

    static func parse(_ utterance: String, persona initial: Persona, alias: String,
                      names: [String: String] = [:], keepGreeting: Bool = false) -> Self {
        let trimmed = utterance.trimmingCharacters(in: .whitespacesAndNewlines)
        var text = trimmed
        var persona = initial
        var longest: Range<String.Index>?
        for candidate in Persona.allCases {
            let aliases = candidate.recognitionNames + [names[candidate.rawValue]].compactMap { $0 }
            for name in aliases {
                let escaped = NSRegularExpression.escapedPattern(for: name)
                let greeting = #"^[¡¿\s]*(?:hola|hello|hey|hi)[\s,;:]+\#(escaped)(?![\p{L}\p{N}_])"#
                if let match = trimmed.range(of: greeting, options: [.regularExpression, .caseInsensitive]),
                   longest.map({ $0.upperBound < match.upperBound }) ?? true {
                    persona = candidate
                    longest = match
                }
            }
        }
        if let longest, !keepGreeting {
            text = String(trimmed[longest.upperBound...]).trimmingCharacters(in: edges)
        }
        let parts = text.components(separatedBy: CharacterSet(charactersIn: ".;!?\n"))
        let last = parts.lastIndex { !clean($0).isEmpty }
        if let last, !clean(alias).isEmpty, clean(parts[last]) == clean(alias) {
            let prefix = parts[..<last].filter { !clean($0).isEmpty }
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.joined(separator: ". ")
            return Self(persona: persona, text: prefix, fast: true)
        }
        return Self(persona: persona, text: text, fast: false)
    }
}

struct JarvisError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

struct Credentials: Codable {
    let url: URL
    let token: String

    static func privateURL(_ address: String) throws -> URL {
        let value = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: value), let url = parts.url,
              parts.scheme == "https", let host = parts.host?.lowercased(),
              host.hasSuffix(".ts.net"), parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/" else {
            throw JarvisError(message: "Use the private Tailscale HTTPS address, without a path.")
        }
        return url
    }

    init(address: String, token: String) throws {
        let url = try Self.privateURL(address)
        let key = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard key.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil else {
            throw JarvisError(message: "Check your computer pairing code.")
        }
        self.url = url
        self.token = key
    }
}

struct PairingLink {
    let url: URL
    let ticket: String

    init(_ raw: String) throws {
        guard var parts = URLComponents(string: raw), parts.path == "/pair",
              let value = parts.fragment,
              value.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil else {
            throw JarvisError(message: "Scan the QR shown by Pair M.A.T.T. on your computer.")
        }
        parts.path = ""
        parts.fragment = nil
        url = try Credentials.privateURL(parts.string ?? "")
        ticket = value
    }
}

enum PrivateStorage {
    private static func query(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "JarvisPersonal", kSecAttrAccount as String: account]
    }

    static func get(_ account: String) -> Data? {
        var request = query(account)
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var value: CFTypeRef?
        return SecItemCopyMatching(request as CFDictionary, &value) == errSecSuccess ? value as? Data : nil
    }

    static func save(_ account: String, _ data: Data) throws {
        let location = query(account)
        var code = SecItemUpdate(location as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if code == errSecItemNotFound {
            var item = location
            item[kSecValueData as String] = data
            item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            code = SecItemAdd(item as CFDictionary, nil)
        }
        guard code == errSecSuccess else {
            throw JarvisError(message: "The iPhone could not save the private settings.")
        }
    }
}
