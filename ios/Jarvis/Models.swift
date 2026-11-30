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

enum Persona: String, CaseIterable, Identifiable, Codable {
    case jarvis, roberto, trading, rato
    var id: String { rawValue }
    var name: String {
        switch self {
        case .jarvis: return "Jarvis"
        case .roberto: return "Roberto"
        case .trading: return "Trading"
        case .rato: return "Rato al Sol"
        }
    }
    var project: String {
        switch self {
        case .jarvis: return "General"
        case .roberto: return "BuildApp"
        case .trading: return "MTM Trading"
        case .rato: return "Rato al Sol"
        }
    }
    var rate: Float {
        switch self {
        case .jarvis: return 0.46
        case .roberto: return 0.50
        case .trading: return 0.44
        case .rato: return 0.48
        }
    }
}

enum Provider: String, Codable {
    case openai, claude, gemini

    var name: String {
        switch self {
        case .openai: return "Codex"
        case .claude: return "Claude"
        case .gemini: return "Antigravity"
        }
    }
}

struct Conversation: Codable, Identifiable, Equatable {
    let id: String
    let persona: Persona
    let title: String
    let provider: Provider
    let status: String?
    let updated: Double?

    var statusText: String? {
        switch status {
        case "queued": return "Queued"
        case "running": return "Running"
        case "completed": return "Answered"
        case "interrupted": return "Unconfirmed"
        case "failed": return "Needs attention"
        default: return provider == .gemini ? "Sending unavailable" : nil
        }
    }
}

struct RoutePlan: Decodable {
    enum Action: String, Decodable { case resume, new, choose }
    let action: Action
    let conversation: Conversation?
    let choices: [Conversation]?
    let projects: [Persona]?
    let prompt: String?
    let persona: Persona?
    let provider: Provider?
    let title: String?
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

    var isPending: Bool { status == "queued" || status == "running" }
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
        let service = provider == "claude" ? "Claude" : "Codex"
        let fields: [String?] = [
            service, model, effort, fast == 1 ? "Turbo requested" : nil,
            reroutedModel.map { "Codex switched to \($0)" }, decisionText,
            usage.map { "\($0.formatted()) tokens processed" },
            inputTokens.map { "\($0.formatted()) input" },
            outputTokens.map { "\($0.formatted()) output" },
            cachedInput.map { "\($0.formatted()) cached" },
            quotaAtStart.map { "\(Int($0.rounded()))% usage allowance at start" },
            durationMs.map { "\(($0 / 1000).formatted()) s" },
        ]
        return fields.compactMap { $0 }.joined(separator: " · ")
    }
    var statusText: String {
        switch status {
        case "queued": return "Queued"
        case "running": return "Running"
        case "completed": return "Completed"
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
        var title: String { label == "WEEK" ? "Week" : "5 hours" }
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

    init(id: String, persona: Persona, text: String, fast: Bool, conversation: String? = nil) {
        self.id = id
        self.persona = persona
        self.text = text
        self.fast = fast
        self.conversation = conversation
    }
}

struct ParsedSpeech {
    let persona: Persona
    let text: String
    let fast: Bool

    private static let edges = CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters)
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
            let aliases = [candidate.name, names[candidate.rawValue]].compactMap { $0 }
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

    init(address: String, token: String) throws {
        let value = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: value), let url = parts.url,
              parts.scheme == "https", let host = parts.host?.lowercased(),
              host.hasSuffix(".ts.net"), parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/" else {
            throw JarvisError(message: "Use the private Tailscale HTTPS address, without a path.")
        }
        let key = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard key.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil else {
            throw JarvisError(message: "Check your computer pairing code.")
        }
        self.url = url
        self.token = key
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
