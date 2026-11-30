import AVFoundation
import SwiftUI

@main struct JarvisApp: App {
    var body: some Scene {
        WindowGroup { Home().preferredColorScheme(.dark) }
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
    @Published private(set) var choice: RoutePlan?
    @Published private(set) var proposed: Conversation?
    @Published private(set) var latestSentID: String?
    private var draftText = ""
    private var draftFast = false
    private var proposalTask: Task<Void, Never>?
    var persona: Persona { active?.persona ?? .jarvis }
    @Published var draft = ""
    @Published var turbo = false
    @Published var sending = false
    @Published var connected = false
    @Published var message: String?
    @Published var jobs: [Ticket] = []
    @Published var quotas: [Quota] = []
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
        conversations = [
            Conversation(id: "demo-apple", persona: .roberto, title: "Apple login", provider: .openai, status: "running", updated: nil),
            Conversation(id: "demo-android", persona: .roberto, title: "Android login", provider: .claude, status: nil, updated: nil),
            Conversation(id: "demo-or30", persona: .trading, title: "OR30 validation", provider: .openai, status: "completed", updated: nil),
            Conversation(id: "demo-ideas", persona: .jarvis, title: "Budget ideas", provider: .openai, status: nil, updated: nil),
            Conversation(id: "demo-rato", persona: .rato, title: "Onboarding review", provider: .gemini, status: nil, updated: nil),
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
        let sample: [String: Any] = [
            "id": "demo", "persona": persona.rawValue, "status": "completed", "fast": 0,
            "text": persona == .roberto ? "What is still pending in BuildApp?" : "What is on the list today?",
            "answer": persona == .roberto
                ? "One iPhone navigation check is still pending. The rest of the test flow is ready."
                : "You have two pending tasks. Tell me which one to resume.",
            "model": "gpt-6.2-sol", "provider": "openai", "effort": "medium", "usage": 1160,
        ]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let data = try? JSONSerialization.data(withJSONObject: sample),
           let ticket = try? decoder.decode(Ticket.self, from: data) {
            if active != nil { jobs = [ticket] }
        }
        let now = Date().timeIntervalSince1970
        quotas = [
            Quota(provider: "codex", windows: [.init(label: "WEEK", remaining: 72, resetsAt: now + 200000)], observedAt: now),
            Quota(provider: "claude", windows: [.init(label: "WEEK", remaining: 41, resetsAt: now + 180000)], observedAt: now),
            Quota(provider: "gemini", windows: [.init(label: "WEEK", remaining: 0, resetsAt: now + 80000)], observedAt: now),
        ]
    }
    #endif

    func name(for persona: Persona) -> String { names[persona.rawValue] ?? persona.name }

    func saveNames(_ proposed: [String: String]) throws {
        var checked: [String: String] = [:]
        var owners = Dictionary(uniqueKeysWithValues: Persona.allCases.map {
            ($0.name.lowercased(), $0)
        })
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
        let status = try await JarvisClient(connection: proposed).status()
        try PrivateStorage.save("connection", JSONEncoder().encode(proposed))
        try PrivateStorage.save("alias", Data(newAlias.utf8))
        alias = newAlias
        connection = proposed
        quotas = status
        connected = true
        message = nil
    }

    func select(_ row: Conversation?) {
        guard active?.id != row?.id else { return }
        active = row
        jobs = []
    }

    func refresh() async {
        guard captureScene == nil, let connection else { return }
        let client = JarvisClient(connection: connection)
        do {
            let inbox = try await client.conversations()
            guard !Task.isCancelled, self.connection?.url == connection.url else { return }
            conversations = inbox
            connected = true
            if let row = active {
                let history = try await client.history(row)
                if !Task.isCancelled, active?.id == row.id { jobs = history }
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
            if !Task.isCancelled { connected = false }
        }
    }

    func refreshQuotas() async {
        guard captureScene == nil, let connection else { return }
        do { quotas = try await JarvisClient(connection: connection).status() }
        catch { quotas = [] }
    }

    private func clearPending() {
        try? PrivateStorage.save("pending", Data())
        pending = nil
    }

    func resolveDraft(language: DictationLanguage) async {
        guard captureScene == nil, !sending, let connection else { return }
        if let pending {
            await transmit(pending, using: JarvisClient(connection: connection))
            return
        }
        let parsed = ParsedSpeech.parse(draft, persona: persona, alias: alias, names: names, keepGreeting: true)
        guard !parsed.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        sending = true
        defer { sending = false }
        message = nil
        choice = nil
        let withoutGreeting = ParsedSpeech.parse(draft, persona: persona, alias: alias, names: names)
        draftText = withoutGreeting.text.isEmpty ? language.greeting : withoutGreeting.text
        draftFast = parsed.fast || turbo
        let client = JarvisClient(connection: connection)
        do {
            let plan = try await client.resolve(parsed.text, focus: active?.id, aliases: names, language: language)
            switch plan.action {
            case .resume:
                if let row = plan.conversation { offer(row) }
            case .new:
                guard let persona = plan.persona, let title = plan.title else { return }
                let row = try await client.create(id: UUID().uuidString.lowercased(), persona: persona,
                                                  title: title, provider: plan.provider ?? .openai)
                offer(row)
            case .choose:
                choice = plan
            }
        } catch {
            message = error.localizedDescription
        }
    }

    func offer(_ row: Conversation) {
        choice = nil
        guard row.provider != .gemini else {
            select(row)
            message = "This conversation is in Antigravity. Sending from M.A.T.T. is currently unavailable."
            return
        }
        proposalTask?.cancel()
        proposed = row
        proposalTask = Task {
            do { try await Task.sleep(for: .seconds(1.4)) } catch { return }
            guard proposed?.id == row.id, let connection else { return }
            proposed = nil
            select(row)
            let request = Submission(id: UUID().uuidString.lowercased(), persona: row.persona,
                                     text: draftText, fast: draftFast, conversation: row.id)
            await transmit(request, using: JarvisClient(connection: connection))
        }
    }

    func changeDestination() {
        proposalTask?.cancel()
        proposed = nil
        choice = nil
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

    func chooseNew(_ persona: Persona, provider: Provider = .openai) async {
        guard let connection, !sending, !draftText.isEmpty else { return }
        sending = true
        defer { sending = false }
        do {
            let row = try await JarvisClient(connection: connection).create(
                id: UUID().uuidString.lowercased(), persona: persona, title: draftText, provider: provider)
            offer(row)
        } catch { message = error.localizedDescription }
    }

    func chooseSpoken(_ text: String) async -> Bool {
        guard let plan = choice else { return false }
        let rows = plan.choices ?? []
        let spoken = text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
        let terms = Set(spoken.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init))
        let asksForNew = !terms.isDisjoint(with: ["nueva", "nuevo"])
            || (terms.contains("new") && (terms.count == 1 || !terms.isDisjoint(with: ["conversation", "thread"])))
        if asksForNew, let projects = plan.projects, projects.count <= 1 {
            let persona = projects.first ?? active?.persona ?? .jarvis
            await chooseNew(persona, provider: plan.provider ?? .openai)
            return true
        }
        let ordinals = [["first", "primero", "primera", "uno", "1"],
                        ["second", "segundo", "segunda", "dos", "2"],
                        ["third", "tercero", "tercera", "tres", "3"],
                        ["fourth", "cuarto", "cuarta", "4"], ["fifth", "quinto", "quinta", "5"]]
        let position = ordinals.enumerated().filter { !terms.isDisjoint(with: $0.element) }.map { $0.offset }
        if position.count == 1, let first = position.first, rows.indices.contains(first) {
            offer(rows[first])
            return true
        }
        let ignored = Set(["el", "la", "lo", "de", "del", "en", "con", "era", "opcion", "quiero", "por", "favor",
                           "the", "a", "in", "on", "with", "please", "option", "one"])
        let key = terms.subtracting(ignored)
        let candidates = rows + conversations.filter { candidate in
            !rows.contains { $0.id == candidate.id }
            && (plan.projects?.isEmpty != false || plan.projects?.contains(candidate.persona) == true)
        }
        let matches = candidates.filter { row in
            let label = row.title + " " + row.provider.name + " " + row.persona.project
            let title = label.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "es-ES"))
            let words = Set(title.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init))
            return !key.isEmpty && key.isSubset(of: words)
        }
        if matches.count == 1, let row = matches.first {
            offer(row)
            return true
        }
        return false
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

struct Home: View {
    private enum Sheet: String, Identifiable {
        case settings, quotas, conversations
        var id: String { rawValue }
    }

    @StateObject private var model = AppModel()
    @StateObject private var voice = Voice()
    @AppStorage("announce") private var announce = false
    @AppStorage("dictationLanguage") private var language: DictationLanguage = .english
    @AppStorage("jarvisVoice") private var jarvisVoice = ""
    @AppStorage("robertoVoice") private var robertoVoice = ""
    @AppStorage("tradingVoice") private var tradingVoice = ""
    @AppStorage("ratoVoice") private var ratoVoice = ""
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @FocusState private var composing: Bool
    @State private var sheet: Sheet?
    @State private var announceAfter: String?
    @State private var correcting = false
    @State private var routeRecording = false
    @AppStorage("conversationPins") private var conversationPins = ""

    private let graphite = Color(red: 0.075, green: 0.091, blue: 0.113)
    private let panel = Color(red: 0.11, green: 0.14, blue: 0.17)
    private var accent: Color { projectColor(model.proposed?.persona ?? model.persona) }

    private func projectColor(_ persona: Persona) -> Color {
        switch persona {
        case .jarvis: return Color(red: 0.51, green: 0.78, blue: 0.96)
        case .roberto: return Color(red: 0.98, green: 0.68, blue: 0.43)
        case .trading: return Color(red: 0.47, green: 0.84, blue: 0.67)
        case .rato: return Color(red: 0.85, green: 0.76, blue: 0.99)
        }
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                header
                if model.connection == nil {
                    Spacer()
                    voiceControl
                    Button("Connect computer") { sheet = .settings }.buttonStyle(.borderedProminent)
                    Spacer()
                } else {
                    if model.active == nil, model.choice == nil, !composing { Spacer(minLength: 8) }
                    if !composing || voice.listening { voiceControl }
                    if let plan = model.choice {
                        clarification(plan)
                    } else if let proposed = model.proposed {
                        destination(proposed)
                    }
                    if model.active != nil, model.choice == nil { conversation }
                    if model.active == nil, model.choice == nil, !composing { Spacer(minLength: 8) }
                    composer
                }
            }
            .padding(.bottom, 8)
            .background(graphite.ignoresSafeArea())
            .navigationTitle("M.A.T.T.")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    VStack(spacing: 1) {
                        Text("M.A.T.T.").font(.headline)
                        Text(verbatim: "Modular Artificial Thinking & Tasking")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.75)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(.isHeader)
                }
                ToolbarItem(placement: .topBarLeading) {
                    Button { openConversations() } label: {
                        Label("Conversations", systemImage: "list.bullet.bubble")
                            .labelStyle(.iconOnly)
                    }
                    .accessibilityLabel("Conversations")
                    .disabled(model.connection == nil)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button { sheet = .quotas } label: { Label("Usage", systemImage: "gauge.with.dots.needle.67percent") }
                            .disabled(model.connection == nil)
                        Button { sheet = .settings } label: { Label("Settings", systemImage: "gearshape") }
                    } label: {
                        Label("Options", systemImage: "ellipsis.circle")
                    }
                }
            }
            .tint(accent)
            .sheet(item: $sheet, onDismiss: { correcting = false }) { screen in
                switch screen {
                case .settings:
                    Settings(model: model, announce: $announce, jarvisVoice: $jarvisVoice, robertoVoice: $robertoVoice,
                             tradingVoice: $tradingVoice, ratoVoice: $ratoVoice, language: $language)
                case .quotas: Quotas(model: model)
                case .conversations: inbox
                }
            }
            .task(id: model.connection?.url) {
                if let captureScene = model.captureScene {
                    if let screen = Sheet(rawValue: captureScene) {
                        try? await Task.sleep(for: .milliseconds(600))
                        if !Task.isCancelled { sheet = screen }
                    }
                    return
                }
                while !Task.isCancelled, model.connection != nil {
                    if scenePhase == .active { await model.refresh() }
                    let activeJob = model.conversations.contains { $0.status == "queued" || $0.status == "running" }
                    try? await Task.sleep(for: .seconds(activeJob ? 3 : 12))
                }
            }
            .onChange(of: scenePhase) { _, next in
                if next != .active {
                    routeRecording = false
                    voice.stop()
                    voice.mute()
                    model.changeDestination()
                }
            }
            .onChange(of: voice.transcript) { _, text in
                if routeRecording, model.choice == nil, !text.isEmpty { model.draft = text }
            }
            .onChange(of: voice.listening) { _, listening in
                guard !listening, routeRecording else { return }
                routeRecording = false
                let text = voice.transcript.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !text.isEmpty, voice.error == nil, scenePhase == .active else { return }
                if model.choice != nil {
                    Task {
                        if !(await model.chooseSpoken(text)) {
                            model.message = "Say the conversation name or tap an option."
                        }
                    }
                } else {
                    model.draft = text
                    Task { await model.resolveDraft(language: language) }
                }
            }
            .onChange(of: model.choice?.prompt) { _, prompt in
                if prompt != nil { speakClarification() }
            }
            .onChange(of: model.latestSentID) { _, id in
                announceAfter = announce ? id : nil
                announceIfReady()
            }
            .onChange(of: model.jobs.first?.status) { _, _ in announceIfReady() }
        }
    }

    private var header: some View {
        HStack(alignment: .top) {
            if let current = model.active {
                VStack(alignment: .leading, spacing: 4) {
                    Button {
                        model.changeDestination()
                        model.select(nil)
                    } label: {
                        Label(current.persona.project, systemImage: "chevron.left")
                            .foregroundStyle(projectColor(current.persona))
                    }
                    .accessibilityLabel("Back to Home, " + current.persona.project)
                    Text(current.title).font(.title2.weight(.semibold))
                        .multilineTextAlignment(.leading)
                        .accessibilityAddTraits(.isHeader)
                    Text(current.provider.name).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 4)
            if model.connection != nil, !model.connected {
                Label("Offline", systemImage: "wifi.slash").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 18)
    }

    private func openConversations() {
        correcting = model.proposed != nil || model.choice != nil
        routeRecording = false
        voice.stop()
        voice.mute()
        model.changeDestination()
        sheet = .conversations
    }

    private var inbox: some View {
        ConversationInbox(rows: model.conversations, pins: $conversationPins,
                          personalColor: projectColor) { row in
            sheet = nil
            if correcting { model.offer(row) }
            else {
                model.select(row)
                Task { await model.refresh() }
            }
        }
    }

    private func destination(_ row: Conversation) -> some View {
        HStack {
            Label("Sending to " + row.title, systemImage: "arrow.up.right")
                .font(.footnote)
            Spacer()
            Button("Change") { openConversations() }
                .font(.footnote.weight(.semibold))
        }
        .foregroundStyle(projectColor(row.persona))
        .padding(.horizontal, 18)
    }

    private func clarification(_ plan: RoutePlan) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                Text(plan.prompt ?? "Which conversation do you want to resume?")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                ForEach(Array((plan.choices ?? []).prefix(5))) { row in
                    Button { voice.mute(); model.offer(row) } label: {
                        ConversationLabel(row: row, tint: projectColor(row.persona))
                            .padding(10).background(panel, in: RoundedRectangle(cornerRadius: 12))
                    }
                    .buttonStyle(.plain)
                }
                HStack {
                    Button("View all") { openConversations() }
                    Spacer()
                    Menu("Start new") {
                        ForEach(plan.projects?.isEmpty == false ? (plan.projects ?? []) : Persona.allCases) { persona in
                            Button(persona.project) {
                                routeRecording = false
                                voice.stop()
                                voice.mute()
                                Task { await model.chooseNew(persona, provider: plan.provider ?? .openai) }
                            }
                        }
                    }
                }
                .font(.footnote)
            }
            .padding(.horizontal, 18)
        }
        .defaultScrollAnchor(.top)
    }

    private func startVoice() {
        guard !model.sending, model.pending == nil, model.proposed == nil else { return }
        composing = false
        routeRecording = true
        let names = model.conversations.prefix(20).map(\.title)
        Task {
            await voice.start(aliases: [model.alias] + Array(model.names.values) + names, language: language)
            if !voice.listening { routeRecording = false }
        }
    }

    private func speakClarification() {
        guard scenePhase == .active, let plan = model.choice, sheet != .conversations else { return }
        let prompt = plan.prompt ?? "Which conversation do you want to resume?"
        voice.speak(prompt, as: model.persona, voiceID: voiceID(for: model.persona), language: language) {
            if model.choice != nil { startVoice() }
        }
    }

    private func announceIfReady() {
        guard let id = announceAfter, let ticket = model.jobs.first(where: { $0.id == id }),
              let answer = ticket.answer, ticket.status == "completed" else { return }
        announceAfter = nil
        if !voice.listening { speak(answer, as: ticket.persona) }
    }

    private var voiceControl: some View {
        VStack(spacing: 2) {
            ZStack {
                VoiceDial(tint: accent, active: voice.listening, level: reduceMotion ? 0 : CGFloat(voice.level))
                    .frame(height: 136)
                    .accessibilityHidden(true)
                Button {
                    if voice.listening { voice.finish() }
                    else if let proposed = model.proposed { model.correctByVoice(proposed, language: language) }
                    else { startVoice() }
                } label: {
                    Image(systemName: voice.listening ? "stop.fill" : "mic.fill")
                        .font(.system(size: 30, weight: .medium))
                        .frame(width: 74, height: 74)
                        .background(accent.opacity(voice.listening ? 0.22 : 0.10), in: Circle())
                        .overlay { Circle().strokeBorder(accent, lineWidth: 1.5) }
                        .shadow(color: accent.opacity(0.22), radius: 13)
                }
                .buttonStyle(.plain)
                .foregroundStyle(accent)
                .disabled(model.connection == nil || model.sending || model.pending != nil)
                .accessibilityLabel(voice.listening ? "Finish dictation" : model.proposed != nil ? "Change destination by voice" : "Speak")
            }
            if model.connection != nil {
                Text(voice.listening ? "Listening" : model.sending ? "Finding a conversation…" : "Tap to speak")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 18)
    }

    private var conversation: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    if model.jobs.isEmpty, let row = model.active {
                        Text(row.provider == .gemini ? "You can resume this conversation in Antigravity." : "Speak to continue this conversation.")
                            .font(.subheadline).foregroundStyle(.secondary)
                            .padding(.top, 16)
                    }
                    ForEach(Array(model.jobs.reversed())) { ticket in
                        ticketCard(ticket).id(ticket.id)
                    }
                    Color.clear.frame(height: 1).id("bottom")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 18)
                .padding(.vertical, 8)
            }
            .defaultScrollAnchor(.bottom)
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: model.jobs.first?.id) { _, _ in reader.scrollTo("bottom", anchor: .bottom) }
        }
    }

    private func ticketCard(_ ticket: Ticket) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(ticket.text).font(.body.weight(.medium)).textSelection(.enabled)
            Divider()
            Label(ticket.statusText, systemImage: ticket.isPending ? "clock" : ticket.status == "completed" ? "checkmark.circle" : "exclamationmark.circle")
                .font(.caption).foregroundStyle(accent)
            if let answer = ticket.answer {
                Text(.init(answer)).font(.body).textSelection(.enabled)
                Button { speak(answer, as: ticket.persona) } label: {
                    Label("Listen", systemImage: "speaker.wave.2")
                }.font(.subheadline).buttonStyle(.bordered)
            }
            if let error = ticket.error { Text(error).foregroundStyle(.secondary) }
            if ticket.model != nil {
                Text(ticket.receiptText)
                    .font(.caption).foregroundStyle(.secondary)
            } else if ticket.usage == 0 {
                Text("Local reply · 0 tokens").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(panel, in: RoundedRectangle(cornerRadius: 16))
        .overlay { RoundedRectangle(cornerRadius: 16).strokeBorder(.white.opacity(0.08)) }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let hint = voice.error ?? model.message {
                Text(hint).font(.footnote).foregroundStyle(.secondary)
            }
            if model.turbo {
                Label("Turbo for one turn", systemImage: "bolt.fill").font(.caption).foregroundStyle(accent)
            }
            HStack(alignment: .bottom, spacing: 10) {
                TextField("Type or review your dictation", text: $model.draft, axis: .vertical)
                    .lineLimit(1...4)
                    .focused($composing)
                    .padding(12)
                    .background(panel, in: RoundedRectangle(cornerRadius: 15))
                Button {
                    routeRecording = false
                    voice.stop()
                    voice.mute()
                    composing = false
                    Task { await model.resolveDraft(language: language) }
                } label: {
                    Image(systemName: model.pending == nil ? "arrow.up.circle.fill" : "arrow.clockwise.circle.fill")
                        .font(.system(size: 32)).frame(width: 44, height: 48)
                }
                .accessibilityLabel(model.pending == nil ? "Send request" : "Retry the same request")
                .disabled(model.sending || model.proposed != nil || (model.pending == nil && model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
            }
        }
        .padding(.horizontal, 18)
    }

    private func voiceID(for persona: Persona) -> String {
        switch persona {
        case .jarvis: return jarvisVoice
        case .roberto: return robertoVoice
        case .trading: return tradingVoice
        case .rato: return ratoVoice
        }
    }

    private func speak(_ text: String, as persona: Persona) {
        voice.speak(text, as: persona, voiceID: voiceID(for: persona), language: language)
    }
}

private struct ConversationLabel: View {
    let row: Conversation
    let tint: Color

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon).foregroundStyle(tint)
                .overlay(alignment: .bottomTrailing) {
                    if row.persona == .trading {
                        Circle().fill(.red).frame(width: 5, height: 5).offset(x: 2, y: 1)
                    }
                }
                .frame(width: 24).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(row.title).font(.body.weight(.medium))
                Text([row.persona.project, row.provider.name, row.statusText].compactMap { $0 }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var icon: String {
        switch row.persona {
        case .roberto: return "hammer"
        case .trading: return "chart.bar.xaxis"
        case .jarvis: return "lightbulb"
        case .rato: return "sun.max"
        }
    }
}

private struct ConversationInbox: View {
    @Environment(\.dismiss) private var dismiss
    let rows: [Conversation]
    @Binding var pins: String
    let personalColor: (Persona) -> Color
    let select: (Conversation) -> Void
    @State private var search = ""

    private var pinnedIDs: Set<String> { Set(pins.split(separator: ",").map(String.init)) }
    private var filtered: [Conversation] {
        guard !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return rows }
        return rows.filter {
            [$0.title, $0.persona.project, $0.provider.name].contains { $0.localizedStandardContains(search) }
        }
    }

    var body: some View {
        NavigationStack {
            List {
                let pinned = filtered.filter { pinnedIDs.contains($0.id) }
                if !pinned.isEmpty {
                    Section("Pinned") { ForEach(pinned) { row in conversationRow(row) } }
                }
                ForEach(filtered.filter { !pinnedIDs.contains($0.id) }) { row in conversationRow(row) }
                if filtered.isEmpty {
                    Text(search.isEmpty ? "Conversations from your computer will appear here." : "No matching conversations.")
                        .foregroundStyle(.secondary)
                }
            }
            .searchable(text: $search, prompt: "Find a conversation")
            .navigationTitle("Conversations")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }

    private func conversationRow(_ row: Conversation) -> some View {
        Button { select(row) } label: { ConversationLabel(row: row, tint: personalColor(row.persona)) }
            .buttonStyle(.plain)
            .swipeActions(edge: .trailing) {
                Button {
                    var ids = pinnedIDs
                    if ids.contains(row.id) { ids.remove(row.id) }
                    else { ids.insert(row.id) }
                    pins = ids.sorted().joined(separator: ",")
                } label: {
                    Label(pinnedIDs.contains(row.id) ? "Unpin" : "Pin", systemImage: "pin")
                }
                .tint(personalColor(row.persona))
            }
    }
}

private struct VoiceDial: View {
    let tint: Color
    let active: Bool
    let level: CGFloat

    var body: some View {
        Canvas { context, size in
            let center = CGPoint(x: size.width / 2, y: size.height / 2)
            let inner: CGFloat = 47 + 3 * level
            let outer: CGFloat = 64
            for radius in [inner, outer] {
                let circle = CGRect(x: center.x - radius, y: center.y - radius,
                                    width: radius * 2, height: radius * 2)
                context.stroke(Path(ellipseIn: circle), with: .color(tint.opacity(active ? 0.45 : 0.23)), lineWidth: 1)
            }
            for mark in 0..<48 {
                let angle = CGFloat(mark) * .pi / 24
                let start: CGFloat = mark.isMultiple(of: 6) ? 53 : 56
                let end: CGFloat = 60
                var path = Path()
                path.move(to: CGPoint(x: center.x + cos(angle) * start, y: center.y + sin(angle) * start))
                path.addLine(to: CGPoint(x: center.x + cos(angle) * end, y: center.y + sin(angle) * end))
                context.stroke(path, with: .color(tint.opacity(active ? 0.75 : 0.38)), lineWidth: 1)
            }
            let available = max(0, center.x - outer - 10)
            let distance = min(9, available / 8)
            for column in 1...8 {
                let envelope = max(0, sin(CGFloat(column) * .pi / 9))
                let length = 2 + envelope * (4 + 31 * level)
                for side in [CGFloat(-1), CGFloat(1)] where distance > 2 {
                    let x = center.x + side * (outer + 6 + distance * CGFloat(column))
                    var line = Path()
                    line.move(to: CGPoint(x: x, y: center.y - length / 2))
                    line.addLine(to: CGPoint(x: x, y: center.y + length / 2))
                    context.stroke(line, with: .color(tint.opacity(active ? 0.9 : 0.32)),
                                   style: StrokeStyle(lineWidth: 2, lineCap: .round))
                }
            }
        }
    }
}

struct Settings: View {
    @ObservedObject var model: AppModel
    @Binding var announce: Bool
    @Binding var jarvisVoice: String
    @Binding var robertoVoice: String
    @Binding var tradingVoice: String
    @Binding var ratoVoice: String
    @Binding var language: DictationLanguage
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var token = ""
    @State private var alias = ""
    @State private var names: [String: String] = [:]
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Private computer") {
                    TextField("Tailscale HTTPS address", text: $address)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Computer pairing code", text: $token)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button(saving ? "Checking connection…" : "Check and save") {
                        saving = true
                        Task {
                            defer { saving = false }
                            do {
                                try await model.saveConnection(address: address, token: token, newAlias: alias)
                                await model.refresh()
                                dismiss()
                            } catch {
                                self.error = error.localizedDescription
                            }
                        }
                    }.disabled(saving)
                    if let error { Text(error).foregroundStyle(.red) }
                }
                Section("Voice") {
                    Picker("Dictation language", selection: $language) {
                        ForEach(DictationLanguage.allCases) { language in
                            Text(language.name).tag(language)
                        }
                    }
                    voicePicker(model.name(for: .jarvis), voice: $jarvisVoice)
                    voicePicker(model.name(for: .roberto), voice: $robertoVoice)
                    voicePicker(model.name(for: .trading), voice: $tradingVoice)
                    voicePicker(model.name(for: .rato), voice: $ratoVoice)
                    Toggle("Read replies aloud", isOn: $announce)
                }
                Section("Assistant names") {
                    ForEach(Persona.allCases) { persona in
                        TextField(persona.name, text: Binding(
                            get: { names[persona.rawValue] ?? "" },
                            set: { names[persona.rawValue] = $0 }
                        ))
                        .accessibilityLabel("Name for \(persona.project)")
                    }
                    Button("Save names") {
                        do {
                            try model.saveNames(names)
                            dismiss()
                        } catch {
                            self.error = error.localizedDescription
                        }
                    }
                }
                Section("Private trigger phrase") {
                    SecureField("Your Turbo phrase", text: $alias)
                    Text("Say this as your last sentence to request Turbo for one turn.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Button("Save phrase") {
                        do {
                            try PrivateStorage.save("alias", Data(alias.utf8))
                            model.alias = alias
                            dismiss()
                        } catch {
                            self.error = error.localizedDescription
                        }
                    }
                }
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { dismiss() } }
            .onAppear {
                address = model.connection?.url.absoluteString ?? ""
                token = model.connection?.token ?? ""
                alias = model.alias
                names = model.names
            }
        }
    }

    private func voicePicker(_ title: String, voice: Binding<String>) -> some View {
        Picker(title, selection: voice) {
            Text("Default").tag("")
            ForEach(AVSpeechSynthesisVoice.speechVoices().filter { $0.language.hasPrefix(language.code + "-") }, id: \.identifier) { item in
                Text("\(item.name) · \(item.language)").tag(item.identifier)
            }
        }
    }
}

struct Quotas: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List {
                if model.quotas.isEmpty { Text("No readings available.") }
                ForEach(model.quotas) { provider in
                    Section(provider.name) {
                        if provider.windows.isEmpty { Text("Usage unavailable").foregroundStyle(.secondary) }
                        ForEach(provider.windows) { window in
                            VStack(alignment: .leading, spacing: 6) {
                                Text("\(window.title) · \(Int(window.remaining.rounded()))% remaining").bold()
                                ProgressView(value: window.remaining, total: 100)
                                Text("Resets \(displayDate(Date(timeIntervalSince1970: window.resetsAt)))")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        if let time = provider.observedAt {
                            let date = Date(timeIntervalSince1970: time)
                            let label = Date().timeIntervalSince(date) > 480 ? "Last reading" : "Current reading"
                            Text("\(label) · \(displayDate(date))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .task { await model.refreshQuotas() }
            .refreshable { await model.refreshQuotas() }
            .navigationTitle("AI usage")
            .toolbar { Button("Done") { dismiss() } }
        }
    }

    private func displayDate(_ date: Date) -> String {
        date.formatted(.dateTime.year().month(.abbreviated).day().hour().minute()
            .locale(Locale(identifier: "en_US")))
    }
}
