import SwiftUI
import UIKit
import UserNotifications

@MainActor final class MattNotifications: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate, ObservableObject {
    struct Destination: Equatable, Sendable {
        let conversation: String
        let job: String?
    }
    @Published var token: String?
    @Published var destination: Destination?
    @Published var error: String?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func requestPermission() async -> Bool {
        do {
            let allowed = try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
            error = allowed ? nil : "Allow notifications for M.A.T.T. in iPhone Settings."
            return allowed
        } catch {
            self.error = "The iPhone could not enable notifications."
            return false
        }
    }

    func permissionIsEnabled() async -> Bool {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        return [.authorized, .provisional, .ephemeral].contains(settings.authorizationStatus)
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        error = nil
        token = deviceToken.map { String(format: "%02x", $0) }.joined()
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        self.error = "Apple could not register this build for push notifications."
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse) async {
        let data = response.notification.request.content.userInfo
        guard let value = data["conversation"] as? String,
              let id = UUID(uuidString: value)?.uuidString.lowercased() else { return }
        let job = (data["job"] as? String).flatMap { UUID(uuidString: $0)?.uuidString.lowercased() }
        await MainActor.run { destination = Destination(conversation: id, job: job) }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .list]
    }
}

@MainActor final class AppModel: ObservableObject {
    #if DEBUG
    let captureScene = ProcessInfo.processInfo.arguments.dropFirst()
        .first { $0.hasPrefix("--jarvis-capture=") }
        .map { String($0.dropFirst("--jarvis-capture=".count)) }
    #else
    let captureScene: String? = nil
    #endif
    @Published private(set) var active: Conversation?
    @Published private(set) var conversations: [Conversation] = []
    @Published private(set) var repositories: [Repository] = []
    @Published private(set) var whisperAvailable = false
    @Published private(set) var sttEngine: VoiceEngineInfo?
    @Published private(set) var ttsEngine: VoiceEngineInfo?
    @Published private(set) var antigravityAcpAvailable = false
    @Published private(set) var localAiAvailable = false
    @Published var localProfile: LocalQualityProfile = .smart
    @Published private(set) var lastRouteLabel: String?
    @Published var instantReply: InstantReply?
    @Published private(set) var libraryError: String?
    @Published private(set) var choice: RoutePlan?
    @Published private(set) var proposed: Conversation?
    @Published private(set) var proposedText: String = ""
    @Published private(set) var proposalProgress: Double = 0
    @Published private(set) var latestSentID: String?
    @Published var notificationWatch: Conversation?
    private var draftText = ""
    private var draftFast = false
    private var draftLocalProfile: String?
    private var proposalTask: Task<Void, Never>?
    var persona: Persona { active?.persona ?? .jarvis }
    var ttsAvailable: Bool { ttsEngine?.available == true }
    var activeOrUnreadCount: Int {
        conversations.reduce(0) { sum, row in
            let running = (row.status == "running" || row.status == "queued") ? 1 : 0
            return sum + max(running, row.unreadCount ?? 0)
        }
    }
    @Published var draft = ""
    @Published var turbo = false
    @Published var sending = false
    @Published var connected = false
    @Published private(set) var connecting = false
    @Published var lastSynced: Date?
    @Published var message: String?
    @Published var jobs: [Ticket] = []
    @Published var previewTurns: [NativePreviewTurn] = []
    @Published var quotas: [Quota] = []
    @Published private(set) var liveProgress: [String: String] = [:]
    @Published private(set) var diagnosticResult: DiagnosticRunResult?
    @Published private(set) var runningDiagnostics = false
    @Published var pending: Submission?
    @Published var connection: Credentials?
    @Published var alias: String = ""
    @Published private(set) var names: [String: String] = [:]

    init() {
        #if DEBUG
        if let captureScene {
            loadCaptureScene(captureScene)
            return
        }
        #endif
        if let data = PrivateStorage.get("connection") {
            connection = try? JSONDecoder().decode(Credentials.self, from: data)
        }
        if let data = PrivateStorage.get("alias"), let text = String(data: data, encoding: .utf8) {
            alias = text
        }
        if let data = PrivateStorage.get("pending") {
            pending = try? JSONDecoder().decode(Submission.self, from: data)
        }
        if let data = PrivateStorage.get("names"),
           let saved = try? JSONDecoder().decode([String: String].self, from: data) {
            names = saved
        }
    }

    #if DEBUG
    private func loadCaptureScene(_ scene: String) {
        guard scene != "onboarding" else { return }
        connection = try? Credentials(address: "https://ejemplo.demo.ts.net", token: String(repeating: "a", count: 43))
        connected = true
        lastSynced = Date()
        whisperAvailable = true
        antigravityAcpAvailable = true
        localAiAvailable = true
        sttEngine = VoiceEngineInfo(available: true, engine: "faster-whisper", model: "large-v3-turbo", device: "cuda")
        ttsEngine = VoiceEngineInfo(available: true, engine: "kokoro-82m", model: nil, device: nil)
        let now = Date().timeIntervalSince1970
        conversations = [
            Conversation(id: "demo-apple", persona: .roberto, title: "Apple login", provider: .openai, status: "running", updated: now - 60, unreadCount: 1),
            Conversation(id: "demo-android", persona: .roberto, title: "Android login", provider: .claude, status: nil, updated: now - 3800),
            Conversation(id: "demo-or30", persona: .trading, title: "OR30 validation", provider: .openai, status: "completed", updated: now - 89000),
            Conversation(id: "demo-ideas", persona: .jarvis, title: "Budget ideas", provider: .openai, status: "completed", updated: now - 92000),
            Conversation(id: "demo-rato", persona: .rato, title: "Onboarding review", provider: .gemini, status: nil, updated: now - 175000),
        ]
        if let selected = Persona(rawValue: scene), selected != .jarvis {
            active = conversations.first { $0.persona == selected }
        }
        if scene == "clarification" {
            draft = "Continue the BuildApp login"
            choice = RoutePlan(action: .choose, conversation: nil, choices: Array(conversations.prefix(2)),
                               projects: [.roberto], prompt: "Apple login or Android login?",
                               persona: nil, provider: nil, title: nil)
        }
        if scene == "trading-browse" {
            choice = RoutePlan(action: .browse, conversation: nil,
                               choices: conversations.filter { $0.persona == .trading },
                               projects: [.trading], prompt: "Choose a conversation to open.",
                               persona: nil, provider: nil, title: nil)
        }
        if scene == "proposal" {
            proposed = conversations.first
            proposedText = "Verify the iOS navigation check before uploading."
            proposalProgress = 0.65
        }
        let sample: [String: Any] = [
            "id": "demo", "persona": persona.rawValue, "status": "completed", "fast": 0,
            "text": persona == .roberto ? "What is still pending in BuildApp?" : "What is on the list today?",
            "answer": persona == .roberto
                ? "One iPhone navigation check is still pending. The rest of the test flow is ready."
                : "You have two pending tasks. Tell me which one to resume.",
            "model": "gpt-6.2-sol", "provider": "openai", "effort": "medium", "usage": 1160,
            "input_tokens": 980, "output_tokens": 180, "cached_input": 720, "duration_ms": 5400,
        ]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let data = try? JSONSerialization.data(withJSONObject: sample),
           let ticket = try? decoder.decode(Ticket.self, from: data) {
            if active != nil { jobs = [ticket] }
        }
        quotas = [
            Quota(provider: "codex", windows: [.init(label: "WEEK", remaining: 72, resetsAt: now + 200000),
                                                .init(label: "5H", remaining: 46, resetsAt: now + 9600)], observedAt: now),
            Quota(provider: "claude", windows: [.init(label: "WEEK", remaining: 41, resetsAt: now + 180000),
                                                  .init(label: "5H", remaining: 63, resetsAt: now + 12600)], observedAt: now),
            Quota(provider: "gemini", windows: [.init(label: "WEEK", remaining: 0, resetsAt: now + 80000)], observedAt: now),
        ]
    }
    #endif

    func name(for persona: Persona) -> String { names[persona.rawValue] ?? persona.name }

    func saveNames(_ proposed: [String: String]) throws {
        var checked: [String: String] = [:]
        var owners = Dictionary(
            Persona.allCases.flatMap { persona in
                persona.recognitionNames.map { ($0.lowercased(), persona) }
            },
            uniquingKeysWith: { first, _ in first }
        )
        for persona in Persona.allCases {
            let value = (proposed[persona.rawValue] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if value.isEmpty { continue }
            let key = value.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
            guard (2...28).contains(value.count),
                  value.range(of: #"^[\p{L}][\p{L}\p{N} -]*$"#, options: .regularExpression) != nil,
                  owners[key] == nil || owners[key] == persona else {
                throw JarvisError(message: "Use distinct names with 2 to 28 letters, numbers or spaces.")
            }
            checked[persona.rawValue] = value
            owners[key] = persona
        }
        try PrivateStorage.save("names", JSONEncoder().encode(checked))
        names = checked
    }

    func saveConnection(address: String, token: String, newAlias: String) async throws {
        let proposed = try Credentials(address: address, token: token)
        if pending != nil, let connection, proposed.url != connection.url {
            throw JarvisError(message: "Check the pending request on this computer before switching computers.")
        }
        let status = try await JarvisClient(connection: proposed).statusPayload()
        try PrivateStorage.save("connection", JSONEncoder().encode(proposed))
        try PrivateStorage.save("alias", Data(newAlias.utf8))
        alias = newAlias
        connection = proposed
        quotas = status.quotas
        sttEngine = status.stt
        ttsEngine = status.tts
        whisperAvailable = status.stt?.available == true
        connected = true
        lastSynced = Date()
        message = nil
    }

    func select(_ row: Conversation?) {
        guard active?.id != row?.id else { return }
        active = row
        instantReply = nil
        jobs = []
        previewTurns = []
    }

    func applyEvent(_ event: GatewayEvent) {
        if let step = event.progress, !step.isEmpty {
            liveProgress[event.id] = step
            if let conv = event.conversation {
                liveProgress[conv] = step
            }
        } else if event.status == "completed" || event.status == "cancelled" {
            liveProgress.removeValue(forKey: event.id)
            if let conv = event.conversation {
                liveProgress.removeValue(forKey: conv)
            }
        }
    }

    func stepText(for conversation: Conversation) -> String? {
        if let live = liveProgress[conversation.id], !live.isEmpty { return live }
        return conversation.progress
    }

    func stepText(for ticket: Ticket) -> String? {
        if let live = liveProgress[ticket.id], !live.isEmpty { return live }
        return ticket.progress
    }

    func runDiagnostics() async {
        guard !runningDiagnostics else { return }
        runningDiagnostics = true
        defer { runningDiagnostics = false }
        guard let connection else {
            diagnosticResult = DiagnosticRunResult(
                rttMs: nil, report: nil,
                linkTitle: "iPhone not paired",
                linkDetail: "Scan the pairing QR on your computer in Settings.",
                linkOK: false
            )
            return
        }
        let started = Date()
        do {
            let report = try await JarvisClient(connection: connection).diagnostics()
            let rtt = max(1, Int(Date().timeIntervalSince(started) * 1000))
            connected = true
            lastSynced = Date()
            diagnosticResult = DiagnosticRunResult(
                rttMs: rtt, report: report,
                linkTitle: "Tailscale HTTPS · \(rtt) ms",
                linkDetail: connection.url.host ?? "Private tunnel reachable",
                linkOK: true
            )
        } catch let err as URLError {
            connected = false
            let detail: String
            switch err.code {
            case .notConnectedToInternet:
                detail = "iPhone has no internet connection."
            case .cannotFindHost, .dnsLookupFailed:
                detail = "Tailscale DNS could not resolve your PC. Check Tailscale VPN is ON on iPhone."
            case .cannotConnectToHost, .timedOut, .networkConnectionLost:
                detail = "PC unreachable over Tailscale. Make sure PC is awake, Tailscale is ON, and matt-local.service is running in WSL."
            case .secureConnectionFailed, .serverCertificateUntrusted:
                detail = "Tailscale HTTPS certificate failed. Check tailscale serve on your PC."
            default:
                detail = err.localizedDescription
            }
            diagnosticResult = DiagnosticRunResult(
                rttMs: nil, report: nil,
                linkTitle: "Link to PC failed",
                linkDetail: detail,
                linkOK: false
            )
        } catch {
            diagnosticResult = DiagnosticRunResult(
                rttMs: nil, report: nil,
                linkTitle: "Gateway rejected request",
                linkDetail: error.localizedDescription,
                linkOK: false
            )
        }
    }

    func warmVoice() async {
        guard captureScene == nil, let connection else { return }
        await JarvisClient(connection: connection).warmVoice()
    }

    func refresh(fullLibrary: Bool = false) async {
        guard captureScene == nil, let connection else { return }
        let wasConnected = connected
        if !wasConnected { connecting = true }
        defer { connecting = false }
        let client = JarvisClient(connection: connection)
        do {
            let library: ConversationLibrary
            do {
                library = try await client.conversations(full: fullLibrary, includeLocal: true)
            } catch is URLError {
                guard !Task.isCancelled else { return }
                try? await Task.sleep(for: .milliseconds(700))
                guard !Task.isCancelled else { return }
                library = try await client.conversations(full: fullLibrary, includeLocal: true)
            }
            let inbox = library.conversations
            guard !Task.isCancelled, self.connection?.url == connection.url else { return }
            repositories = library.repositories ?? []
            whisperAvailable = library.whisper == true || library.stt?.available == true
            if let stt = library.stt { sttEngine = stt }
            if let tts = library.tts { ttsEngine = tts }
            antigravityAcpAvailable = library.antigravityAcp == true
            localAiAvailable = library.localAi == true
            if fullLibrary {
                conversations = inbox
                libraryError = nil
            } else {
                let updated = Set(inbox.map(\.id))
                conversations = inbox + conversations.filter { !updated.contains($0.id) }
            }
            for row in inbox {
                if row.status == "running" || row.status == "queued" {
                    if let step = row.progress, !step.isEmpty { liveProgress[row.id] = step }
                } else {
                    liveProgress.removeValue(forKey: row.id)
                }
            }
            connected = true
            lastSynced = Date()
            if !wasConnected && whisperAvailable {
                Task { await client.warmVoice() }
            }
            if let row = active {
                if let latest = inbox.first(where: { $0.id == row.id }) { active = latest }
                let history = try await client.historyPayload(row)
                if !Task.isCancelled, active?.id == row.id {
                    jobs = history.jobs
                    previewTurns = history.preview ?? []
                }
            }
            if let pending, !sending, let existing = try? await client.job(pending.id),
               self.pending?.id == existing.id {
                clearPending()
                latestSentID = existing.id
                draft = ""
                turbo = false
                message = nil
            }
        } catch {
            if !Task.isCancelled {
                if fullLibrary { libraryError = error.localizedDescription }
                else { connected = false }
            }
        }
    }

    func refreshQuotas() async {
        guard captureScene == nil, let connection else { return }
        do {
            let payload = try await JarvisClient(connection: connection).statusPayload()
            quotas = payload.quotas
            if let stt = payload.stt { sttEngine = stt }
            if let tts = payload.tts { ttsEngine = tts }
            lastSynced = Date()
        } catch {
            quotas = []
        }
    }

    func cancelJob(_ id: String) async {
        guard captureScene == nil, let connection else { return }
        do {
            let updated = try await JarvisClient(connection: connection).cancel(job: id)
            jobs = jobs.map { $0.id == updated.id ? updated : $0 }
            await refresh()
        } catch {
            message = error.localizedDescription
        }
    }

    func retryJob(_ ticket: Ticket) async {
        guard captureScene == nil, !sending, let connection else { return }
        let profileToSend: String? = ticket.provider == "local" ? localProfile.rawValue : nil
        let request = Submission(id: UUID().uuidString.lowercased(), persona: ticket.persona,
                                 text: ticket.text, fast: ticket.fast == 1,
                                 conversation: ticket.conversation ?? active?.id,
                                 profile: profileToSend)
        await transmit(request, using: JarvisClient(connection: connection))
    }

    private func clearPending() {
        try? PrivateStorage.save("pending", Data())
        pending = nil
    }

    func resolveDraft(language: DictationLanguage, typed: Bool = false, inThread: Bool = false,
                      clarificationReply: String? = nil,
                      open: (Conversation) -> Void, report: (String) -> Void = { _ in }) async {
        guard captureScene == nil, !sending, let connection else { return }
        if let pending {
            await transmit(pending, using: JarvisClient(connection: connection))
            return
        }
        let input = (clarificationReply ?? draft).trimmingCharacters(in: .whitespacesAndNewlines)
        if input.hasPrefix("/") && (!typed || active == nil) {
            message = "Type slash commands inside an open conversation."
            return
        }
        if typed, let row = active, !input.isEmpty {
            guard row.provider != .gemini || antigravityAcpAvailable || input.hasPrefix("/") else {
                message = "Sending to Antigravity is currently unavailable."
                return
            }
            changeDestination()
            let cmdWord = input.split(maxSplits: 1, whereSeparator: \.isWhitespace).first.map { String($0).lowercased() } ?? ""
            let isGatewayCommand = ["/rename", "/model", "/effort", "/configure"].contains(cmdWord)
            let profileToSend: String? = (row.provider == .local && !isGatewayCommand) ? localProfile.rawValue : nil
            let request = Submission(id: UUID().uuidString.lowercased(), persona: row.persona,
                                     text: input, fast: turbo && !input.hasPrefix("/"),
                                     conversation: row.id, profile: profileToSend)
            await transmit(request, using: JarvisClient(connection: connection))
            return
        }
        let parsed = ParsedSpeech.parse(input, persona: persona, alias: alias, names: names, keepGreeting: true)
        guard !parsed.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        sending = true
        defer { sending = false }
        message = nil
        instantReply = nil
        lastRouteLabel = nil
        let withoutGreeting = ParsedSpeech.parse(input, persona: persona, alias: alias, names: names)
        let client = JarvisClient(connection: connection)
        do {
            let plan: RoutePlan
            if clarificationReply != nil {
                plan = try await client.resolve(parsed.text, focus: inThread ? active?.id : nil,
                                                aliases: names, language: language, speak: !inThread,
                                                createInRepo: !repositories.isEmpty)
            } else {
                do {
                    plan = try await client.orchestrate(parsed.text, focus: inThread ? active?.id : nil,
                                                        aliases: names, language: language, speak: !inThread,
                                                        createInRepo: !repositories.isEmpty)
                } catch let err as JarvisError where err.message == "Endpoint unavailable." {
                    plan = try await client.resolve(parsed.text, focus: inThread ? active?.id : nil,
                                                    aliases: names, language: language, speak: !inThread,
                                                    createInRepo: !repositories.isEmpty)
                }
            }
            if clarificationReply != nil && plan.action != .new && plan.action != .report
                && plan.instruction?.hasPrefix("/configure ") != true {
                message = "Say the conversation name or ask for a new conversation."
                return
            }
            choice = nil
            lastRouteLabel = plan.routeLabel
            draft = input
            draftText = plan.instruction ?? (withoutGreeting.text.isEmpty ? language.greeting : withoutGreeting.text)
            draftFast = parsed.fast || turbo
            draftLocalProfile = plan.localProfile
            switch plan.action {
            case .report:
                draft = ""
                if let summary = plan.prompt {
                    if plan.sierraGuard == true || plan.routeLabel != nil {
                        instantReply = InstantReply(question: input, answer: summary,
                                                    routeLabel: plan.routeLabel, latencyMs: nil, isSystem: true)
                    } else {
                        message = summary
                    }
                    report(summary)
                }
            case .fastAnswer:
                draft = ""
                let answer = plan.answer ?? plan.prompt ?? ""
                if !answer.isEmpty {
                    instantReply = InstantReply(question: input, answer: answer,
                                                routeLabel: plan.routeLabel ?? "Capa 1 · 0 cuota · 0 VRAM",
                                                latencyMs: plan.latencyMs, isSystem: false)
                    report(answer)
                }
            case .systemAction:
                draft = ""
                let answer = plan.answer ?? plan.prompt ?? ""
                if !answer.isEmpty {
                    instantReply = InstantReply(question: input, answer: answer,
                                                routeLabel: plan.routeLabel ?? "Sistema · 0 cuota",
                                                latencyMs: nil, isSystem: true)
                    report(answer)
                }
                if plan.systemAction == "vram_mode" || plan.systemAction == "vram_unload" || plan.systemAction == "quotas" {
                    Task { await self.refreshQuotas() }
                }
            case .localStudio:
                let targetPersona = plan.persona ?? .jarvis
                let title = plan.title ?? String(input.prefix(56))
                let row = try await client.create(id: UUID().uuidString.lowercased(), persona: targetPersona,
                                                  title: title, provider: .local,
                                                  repository: plan.repository, model: plan.localMode, effort: nil)
                draftText = plan.instruction ?? input
                draftFast = false
                draftLocalProfile = plan.localProfile ?? localProfile.rawValue
                offer(row)
            case .open:
                draft = ""
                if let row = plan.conversation {
                    open(row)
                    if plan.watch == true { notificationWatch = row }
                }
            case .resume:
                if let row = plan.conversation {
                    if draftText.hasPrefix("/configure ") {
                        let request = Submission(id: UUID().uuidString.lowercased(), persona: row.persona,
                                                 text: draftText, fast: false, conversation: row.id)
                        await transmit(request, using: client)
                    } else {
                        offer(row)
                    }
                }
            case .new:
                guard let persona = plan.persona, let title = plan.title else { return }
                let row = try await client.create(id: UUID().uuidString.lowercased(), persona: persona,
                                                  title: title, provider: plan.provider ?? .openai,
                                                  repository: plan.repository, model: plan.model, effort: plan.effort)
                if plan.openOnly == true {
                    draft = ""
                    open(row)
                } else {
                    offer(row)
                }
            case .choose:
                choice = plan
            case .browse:
                draft = ""
                choice = plan
            }
        } catch {
            message = error.localizedDescription
        }
    }

    func offer(_ row: Conversation) {
        choice = nil
        guard row.provider != .gemini || antigravityAcpAvailable else {
            select(row)
            message = "This conversation is in Antigravity. Sending from M.A.T.T. is currently unavailable."
            return
        }
        proposalTask?.cancel()
        proposedText = draftText
        proposalProgress = 1.0
        proposed = row
    }

    func sendProposalNow(_ row: Conversation) {
        guard proposed?.id == row.id, let connection else { return }
        proposalTask?.cancel()
        proposed = nil
        proposedText = ""
        proposalProgress = 0
        let profileToSend: String? = row.provider == .local ? (draftLocalProfile ?? localProfile.rawValue) : nil
        draftLocalProfile = nil
        select(row)
        let request = Submission(id: UUID().uuidString.lowercased(), persona: row.persona,
                                 text: draftText, fast: draftFast, conversation: row.id, profile: profileToSend)
        Task { await transmit(request, using: JarvisClient(connection: connection)) }
    }

    func confirmProposal(_ row: Conversation, manualConfirm: Bool = false) {
        guard proposed?.id == row.id else { return }
        proposalTask?.cancel()
        if manualConfirm {
            proposalProgress = 0
            return
        }
        let duration: Double = 2.6
        let steps = 26
        proposalTask = Task {
            for step in 0...steps {
                guard proposed?.id == row.id, !Task.isCancelled else { return }
                proposalProgress = max(0, 1.0 - Double(step) / Double(steps))
                if step < steps {
                    do { try await Task.sleep(for: .milliseconds(Int(duration * 1000) / steps)) } catch { return }
                }
            }
            guard proposed?.id == row.id, let connection else { return }
            proposed = nil
            proposedText = ""
            proposalProgress = 0
            let profileToSend: String? = row.provider == .local ? (draftLocalProfile ?? localProfile.rawValue) : nil
            draftLocalProfile = nil
            select(row)
            let request = Submission(id: UUID().uuidString.lowercased(), persona: row.persona,
                                     text: draftText, fast: draftFast, conversation: row.id, profile: profileToSend)
            await transmit(request, using: JarvisClient(connection: connection))
        }
    }

    func changeDestination() {
        proposalTask?.cancel()
        proposed = nil
        proposedText = ""
        proposalProgress = 0
        draftLocalProfile = nil
        choice = nil
        instantReply = nil
    }

    func correctByVoice(_ row: Conversation, language: DictationLanguage) {
        changeDestination()
        let sameProject = conversations.filter { $0.persona == row.persona && $0.id != row.id }
        let otherProjects = conversations.filter { $0.persona != row.persona }
        let prompt = language == .english ? "Which conversation should receive this?" : "¿En qué conversación quieres enviarlo?"
        choice = RoutePlan(action: .choose, conversation: nil,
                           choices: [row] + sameProject + otherProjects, projects: [row.persona],
                           prompt: prompt, persona: nil, provider: nil, title: nil)
    }

    func chooseNew(_ persona: Persona, provider: Provider = .openai,
                   openEmpty: ((Conversation) -> Void)? = nil) async {
        guard let connection, !sending, !draftText.isEmpty || openEmpty != nil else { return }
        sending = true
        defer { sending = false }
        do {
            let row = try await JarvisClient(connection: connection).create(
                id: UUID().uuidString.lowercased(), persona: persona,
                title: openEmpty == nil ? draftText : "New conversation", provider: provider)
            if let openEmpty {
                choice = nil
                draft = ""
                openEmpty(row)
            } else {
                offer(row)
            }
        } catch { message = error.localizedDescription }
    }

    func chooseSpoken(_ text: String, language: DictationLanguage = .spanish,
                      open: @escaping (Conversation) -> Void) async -> Bool {
        guard let plan = choice else { return false }
        func selectChoice(_ row: Conversation, followUp: String?) {
            if let followUp, !followUp.isEmpty {
                draftText = followUp
                draft = followUp
                offer(row)
            } else if plan.action == .browse {
                openChoice(row, watching: plan.watch == true, open: open)
            } else {
                offer(row)
            }
        }
        let rows = plan.choices ?? []
        let spoken = text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
        let tokens = spoken.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init)
        let asksForNew = ["nueva", "nuevo", "new", "nueva conversacion", "hilo nuevo", "new conversation", "new thread"]
            .contains(tokens.joined(separator: " "))
        if asksForNew, let projects = plan.projects, projects.count <= 1, plan.projectName == nil {
            let persona = projects.first ?? active?.persona ?? .jarvis
            if plan.action == .browse {
                await chooseNew(persona, provider: plan.provider ?? .openai, openEmpty: open)
            } else {
                await chooseNew(persona, provider: plan.provider ?? .openai)
            }
            return true
        }
        let candidates = rows + conversations.filter { candidate in
            !rows.contains { $0.id == candidate.id }
            && (plan.projects?.isEmpty != false || plan.projects?.contains(candidate.persona) == true)
        }
        switch SpokenThreadMatcher.match(spoken: text, rows: rows, allCandidates: candidates) {
        case .selected(let row, let followUp):
            selectChoice(row, followUp: followUp)
            return true
        case .narrowed(let narrowed):
            let prompt: String
            if narrowed.count == 2 {
                let first = narrowed[0]
                let second = narrowed[1]
                let sameTitle = first.title.caseInsensitiveCompare(second.title) == .orderedSame
                if language == .english {
                    prompt = sameTitle
                        ? "\(first.title) in \(first.provider.name) or \(second.provider.name)?"
                        : "\(first.title) or \(second.title)?"
                } else {
                    prompt = sameTitle
                        ? "¿\(first.title) en \(first.provider.name) o en \(second.provider.name)?"
                        : "¿\(first.title) o \(second.title)?"
                }
            } else {
                prompt = language == .english ? "Which of those do you want to open?" : "¿Cuál de esos quieres abrir?"
            }
            choice = RoutePlan(
                action: plan.action, conversation: nil, choices: narrowed,
                projects: plan.projects, prompt: prompt, persona: plan.persona,
                provider: plan.provider, title: plan.title, instruction: plan.instruction,
                watch: plan.watch, projectName: plan.projectName, repository: plan.repository,
                openOnly: plan.openOnly, model: plan.model, effort: plan.effort
            )
            return true
        case .none:
            return false
        }
    }

    func openChoice(_ row: Conversation, watching: Bool, open: (Conversation) -> Void) {
        open(row)
        if watching { notificationWatch = row }
    }

    private func transmit(_ request: Submission, using client: JarvisClient) async {
        sending = true
        defer { sending = false }
        do {
            if pending == nil {
                try PrivateStorage.save("pending", JSONEncoder().encode(request))
                pending = request
            }
            let ticket = try await client.submit(request)
            clearPending()
            latestSentID = ticket.id
            if active?.id == request.conversation {
                jobs = [ticket] + jobs.filter { $0.id != ticket.id }
            }
            draft = ""
            turbo = false
            message = nil
            await refresh()
        } catch let rejection as JarvisError {
            clearPending()
            message = rejection.message
        } catch {
            message = "The computer did not confirm receipt. You can retry the same request."
        }
    }
}
