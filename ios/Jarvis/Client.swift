import Foundation

final class RejectRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct JarvisClient {
    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 12
        config.timeoutIntervalForResource = 20
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: RejectRedirects(), delegateQueue: nil)
    }()
    private static let dictationSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 90
        config.timeoutIntervalForResource = 100
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: RejectRedirects(), delegateQueue: nil)
    }()
    private static let speechSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 25
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: RejectRedirects(), delegateQueue: nil)
    }()
    private static let orchestrateSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 30
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: RejectRedirects(), delegateQueue: nil)
    }()
    private static let streamSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 60
        config.timeoutIntervalForResource = 3600
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: RejectRedirects(), delegateQueue: nil)
    }()

    struct HistoryPayload: Decodable {
        let jobs: [Ticket]
        let conversation: Conversation
        let preview: [NativePreviewTurn]?
    }
    private struct PushStatus: Decodable { let enabled: Bool }
    private struct WatchStatus: Decodable { let watching: Bool }
    private struct ReadReceipt: Decodable { let ok: Bool }
    private struct Routing: Encodable {
        let text: String
        let focus: String?
        let aliases: [String: String]
        let language: String
        let speak: Bool?
        let createInRepo: Bool?
        let voiceControls = true
    }
    private struct NewConversation: Encodable {
        let id: String
        let persona: Persona
        let title: String
        let provider: Provider
        let repository: String?
        let model: String?
        let effort: String?
    }
    private struct SpeechRequest: Encodable {
        let text: String
        let persona: String
        let language: String
    }
    struct StatusPayload: Decodable {
        let quotas: [Quota]
        let stt: VoiceEngineInfo?
        let tts: VoiceEngineInfo?
    }
    private struct ServerError: Decodable { let error: String }
    let connection: Credentials

    static func redeem(_ link: PairingLink) async throws -> Credentials {
        struct PairResponse: Decodable { let token: String }
        var request = URLRequest(url: link.url.appendingPathComponent("v1/pair"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["ticket": link.ticket])
        let (data, response) = try await session.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw JarvisError(message: "That QR is no longer valid. Open Pair M.A.T.T. on your computer for a fresh one.")
        }
        let result = try JSONDecoder().decode(PairResponse.self, from: data)
        return try Credentials(address: link.url.absoluteString, token: result.token)
    }

    func conversations(full: Bool = false, includeLocal: Bool = true) async throws -> ConversationLibrary {
        let query = includeLocal ? [URLQueryItem(name: "include_local", value: "1")] : nil
        return try await request(full ? "v1/conversations/all" : "v1/conversations", queryItems: query)
    }

    func historyPayload(_ conversation: Conversation) async throws -> HistoryPayload {
        try await request("v1/conversations/\(conversation.id)")
    }

    func history(_ conversation: Conversation) async throws -> [Ticket] {
        try await historyPayload(conversation).jobs
    }

    func conversation(_ id: String) async throws -> Conversation {
        let result: HistoryPayload = try await request("v1/conversations/\(id)")
        return result.conversation
    }

    func setNotifications(installation: String, token: String?, automatic: Bool) async throws -> Bool {
        let value: [String: Any] = [
            "installation": installation, "token": token.map { $0 as Any } ?? NSNull(), "automatic": automatic
        ]
        let result: PushStatus = try await request("v1/notifications", body: JSONSerialization.data(withJSONObject: value))
        return result.enabled
    }

    func watch(installation: String, conversation: String) async throws -> Bool {
        let value = ["installation": installation, "conversation": conversation]
        let result: WatchStatus = try await request("v1/notifications/watch", body: JSONEncoder().encode(value))
        return result.watching
    }

    func markSeen(conversation: String, jobs: [String]) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["conversation": conversation, "jobs": jobs])
        let _: ReadReceipt = try await request("v1/conversations/seen", body: body)
    }

    func resolve(_ text: String, focus: String?, aliases: [String: String],
                 language: DictationLanguage, speak: Bool, createInRepo: Bool = false) async throws -> RoutePlan {
        let value = Routing(text: text, focus: focus, aliases: aliases, language: language.code,
                            speak: speak ? true : nil, createInRepo: createInRepo ? true : nil)
        return try await request("v1/resolve", body: JSONEncoder().encode(value))
    }

    func orchestrate(_ text: String, focus: String?, aliases: [String: String],
                     language: DictationLanguage, speak: Bool, createInRepo: Bool = false) async throws -> RoutePlan {
        let value = Routing(text: text, focus: focus, aliases: aliases, language: language.code,
                            speak: speak, createInRepo: createInRepo)
        return try await request("v1/orchestrate", body: JSONEncoder().encode(value), using: Self.orchestrateSession)
    }

    func create(id: String, persona: Persona, title: String, provider: Provider,
                repository: String? = nil, model: String? = nil, effort: String? = nil) async throws -> Conversation {
        let value = NewConversation(id: id, persona: persona, title: title, provider: provider,
                                    repository: repository, model: model, effort: effort)
        return try await request("v1/conversations", body: JSONEncoder().encode(value))
    }

    func statusPayload() async throws -> StatusPayload {
        try await request("v1/status")
    }

    func diagnostics() async throws -> DiagnosticReport {
        try await request("v1/diagnostics")
    }

    func status() async throws -> [Quota] {
        try await statusPayload().quotas
    }

    func transcribe(_ audio: Data) async throws -> ComputerDictation {
        try await request("v1/transcribe", body: audio, contentType: "audio/wav", using: Self.dictationSession)
    }

    func warmVoice() async {
        guard connection.url.scheme == "https",
              connection.url.host?.lowercased().hasSuffix(".ts.net") == true else { return }
        var req = URLRequest(url: connection.url.appendingPathComponent("v1/voice/warm"))
        req.httpMethod = "POST"
        req.setValue("Bearer " + connection.token, forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = Data("{}".utf8)
        _ = try? await Self.session.data(for: req)
    }

    func speak(_ text: String, persona: Persona, language: DictationLanguage) async throws -> Data {
        guard connection.url.scheme == "https",
              connection.url.host?.lowercased().hasSuffix(".ts.net") == true else {
            throw JarvisError(message: "Connect using the private Tailscale address.")
        }
        var req = URLRequest(url: connection.url.appendingPathComponent("v1/speak"))
        req.httpMethod = "POST"
        req.setValue("Bearer " + connection.token, forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(SpeechRequest(text: text, persona: persona.rawValue, language: language.code))
        let (data, response) = try await Self.speechSession.data(for: req)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, !data.isEmpty else {
            throw JarvisError(message: "PC voice synthesis unavailable.")
        }
        return data
    }

    func submit(_ request: Submission) async throws -> Ticket {
        try await self.request("v1/jobs", body: JSONEncoder().encode(request))
    }

    func cancel(job id: String) async throws -> Ticket {
        try await request("v1/jobs/\(id)/cancel", body: Data("{}".utf8))
    }

    func job(_ id: String) async throws -> Ticket {
        try await request("v1/jobs/\(id)")
    }

    func streamEvents() -> AsyncThrowingStream<GatewayEvent, Error> {
        let conn = connection
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    guard conn.url.scheme == "https",
                          conn.url.host?.lowercased().hasSuffix(".ts.net") == true else {
                        continuation.finish()
                        return
                    }
                    var req = URLRequest(url: conn.url.appendingPathComponent("v1/events"))
                    req.setValue("Bearer " + conn.token, forHTTPHeaderField: "Authorization")
                    req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    let (bytes, response) = try await Self.streamSession.bytes(for: req)
                    guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                        continuation.finish()
                        return
                    }
                    let decoder = JSONDecoder()
                    decoder.keyDecodingStrategy = .convertFromSnakeCase
                    for try await line in bytes.lines {
                        if Task.isCancelled { break }
                        guard line.hasPrefix("data: ") else { continue }
                        let json = String(line.dropFirst(6))
                        if let data = json.data(using: .utf8),
                           let event = try? decoder.decode(GatewayEvent.self, from: data) {
                            continuation.yield(event)
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private func request<T: Decodable>(_ path: String, queryItems: [URLQueryItem]? = nil,
                                       body: Data? = nil,
                                       contentType: String = "application/json",
                                       using session: URLSession? = nil) async throws -> T {
        guard connection.url.scheme == "https",
              connection.url.host?.lowercased().hasSuffix(".ts.net") == true else {
            throw JarvisError(message: "Connect using the private Tailscale address.")
        }
        var endpoint = connection.url.appendingPathComponent(path)
        if let queryItems, !queryItems.isEmpty,
           var components = URLComponents(url: endpoint, resolvingAgainstBaseURL: false) {
            components.queryItems = queryItems
            if let composed = components.url { endpoint = composed }
        }
        var request = URLRequest(url: endpoint)
        request.setValue("Bearer " + connection.token, forHTTPHeaderField: "Authorization")
        if let body {
            request.httpMethod = "POST"
            request.setValue(contentType, forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let (data, response) = try await (session ?? Self.session).data(for: request)
        if contentType == "application/json", let status = response as? HTTPURLResponse, status.statusCode >= 500 {
            throw URLError(.cannotConnectToHost)
        }
        guard let status = response as? HTTPURLResponse, (200...299).contains(status.statusCode) else {
            let message = try? JSONDecoder().decode(ServerError.self, from: data).error
            if message == nil && path == "v1/transcribe" {
                throw JarvisError(message: "The PC did not return a transcription. Check Tailscale and try again.")
            }
            throw JarvisError(message: message ?? "The computer did not confirm the request.")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }
}
