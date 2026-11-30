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

    private struct History: Decodable { let jobs: [Ticket] }
    private struct Inbox: Decodable { let conversations: [Conversation] }
    private struct Routing: Encodable {
        let text: String
        let focus: String?
        let aliases: [String: String]
        let language: String
    }
    private struct NewConversation: Encodable {
        let id: String
        let persona: Persona
        let title: String
        let provider: Provider
    }
    private struct Status: Decodable { let quotas: [Quota] }
    private struct ServerError: Decodable { let error: String }
    let connection: Credentials

    func conversations() async throws -> [Conversation] {
        let result: Inbox = try await request("v1/conversations")
        return result.conversations
    }

    func history(_ conversation: Conversation) async throws -> [Ticket] {
        let result: History = try await request("v1/conversations/\(conversation.id)")
        return result.jobs
    }

    func resolve(_ text: String, focus: String?, aliases: [String: String], language: DictationLanguage) async throws -> RoutePlan {
        let value = Routing(text: text, focus: focus, aliases: aliases, language: language.code)
        return try await request("v1/resolve", body: JSONEncoder().encode(value))
    }

    func create(id: String, persona: Persona, title: String, provider: Provider) async throws -> Conversation {
        let value = NewConversation(id: id, persona: persona, title: title, provider: provider)
        return try await request("v1/conversations", body: JSONEncoder().encode(value))
    }
    func status() async throws -> [Quota] {
        let result: Status = try await request("v1/status")
        return result.quotas
    }
    func submit(_ request: Submission) async throws -> Ticket {
        try await self.request("v1/jobs", body: JSONEncoder().encode(request))
    }

    func job(_ id: String) async throws -> Ticket {
        try await request("v1/jobs/\(id)")
    }

    private func request<T: Decodable>(_ path: String, body: Data? = nil) async throws -> T {
        guard connection.url.scheme == "https",
              connection.url.host?.lowercased().hasSuffix(".ts.net") == true else {
            throw JarvisError(message: "Connect using the private Tailscale address.")
        }
        var request = URLRequest(url: connection.url.appendingPathComponent(path))
        request.setValue("Bearer " + connection.token, forHTTPHeaderField: "Authorization")
        if let body {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let (data, response) = try await Self.session.data(for: request)
        if let status = response as? HTTPURLResponse, status.statusCode >= 500 {
            throw URLError(.cannotConnectToHost)
        }
        guard let status = response as? HTTPURLResponse, (200...299).contains(status.statusCode) else {
            let message = try? JSONDecoder().decode(ServerError.self, from: data).error
            throw JarvisError(message: message ?? "The computer did not confirm the request.")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }
}
