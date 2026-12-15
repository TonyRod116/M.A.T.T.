import SwiftUI
import UIKit

@main struct JarvisApp: App {
    @UIApplicationDelegateAdaptor(MattNotifications.self) private var notifications
    var body: some Scene {
        WindowGroup { Home(notifications: notifications).preferredColorScheme(.dark) }
    }
}

struct Home: View {
    private enum Sheet: String, Identifiable {
        case settings, conversations, about, commands, diagnostics
        var id: String { rawValue }
    }
    private enum Tab: String, CaseIterable {
        case speak = "AI"
        case conversations = "Conversations"
        case usage = "Usage"

        var symbol: String {
            switch self {
            case .speak: "mic"
            case .conversations: "bubble.left.and.bubble.right"
            case .usage: "chart.bar.xaxis"
            }
        }
    }

    @StateObject private var model = AppModel()
    @StateObject private var voice = Voice()
    @ObservedObject var notifications: MattNotifications
    @AppStorage("pushEnabled") private var pushEnabled = false
    @AppStorage("pushOnDemand") private var pushOnDemand = false
    @AppStorage("pushInstallation") private var pushInstallation = ""
    @State private var pushMessage: String?
    @State private var pushSyncing = false
    @State private var pushSyncRequested = false
    @State private var readsInFlight: Set<String> = []
    @State private var watchRequests: [String: Conversation] = [:]
    @State private var watchingFromLibrary = false
    @State private var greetingLine: String?
    @State private var copiedTicketID: String?
    @State private var copiedInstant = false
    @State private var showingConnectionInfo = false
    @State private var renamingThread = false
    @State private var renameDraft = ""
    @State private var trackedRunning: [String: Conversation] = [:]
    @State private var parallelNotices: [String] = []
    @AppStorage("announce") private var announce = true
    @AppStorage("jarvisMuted") private var jarvisMuted = false
    @AppStorage("continuousVoice") private var continuousVoice = true
    @AppStorage("replyTextSize") private var replyTextSize: ReplyTextSize = .standard
    @ScaledMetric(relativeTo: .body) private var replyPointSize: CGFloat = 17
    @AppStorage("dictationLanguage") private var language: DictationLanguage = .spanish
    @AppStorage("computerDictation") private var computerDictation = false
    @AppStorage("computerTTS") private var computerTTS = true
    @AppStorage("voiceInterrupt") private var voiceInterrupt = true
    @AppStorage("confirmBeforeSend") private var confirmBeforeSend = false
    @AppStorage("jarvisVoice") private var jarvisVoice = ""
    @AppStorage("robertoVoice") private var robertoVoice = ""
    @AppStorage("tradingVoice") private var tradingVoice = ""
    @AppStorage("ratoVoice") private var ratoVoice = ""
    @AppStorage("conversationPins") private var conversationPins = ""
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @FocusState private var composing: Bool
    @State private var tab: Tab = .speak
    @State private var readingThread = false
    @State private var libraryProject: String?
    @State private var sheet: Sheet?
    @State private var readout = ReplyReadout()
    @State private var playingReply: String?
    @State private var correcting = false
    @State private var routeRecording = false

    private var accent: Color { Desk.accent }
    private var spokenLanguage: DictationLanguage { voice.detectedLanguage ?? language }
    private var activeComputerTTS: JarvisClient? {
        guard computerTTS, model.ttsAvailable, let connection = model.connection, model.captureScene == nil else {
            return nil
        }
        return JarvisClient(connection: connection)
    }
    private var visibleThreadID: String? {
        tab == .conversations && readingThread && sheet == nil && scenePhase == .active ? model.active?.id : nil
    }
    private var replyFont: Font { .system(size: replyPointSize * CGFloat(replyTextSize.scale)) }

    var body: some View {
        NavigationStack {
            syncedContent
                .onChange(of: voice.transcript) { _, text in
                    if routeRecording, model.choice == nil, !text.isEmpty { model.draft = text }
                }
                .onChange(of: voice.listening) { _, listening in handleVoiceFinish(listening) }
                .onChange(of: model.proposed?.id) { _, id in
                    guard id != nil, let row = model.proposed, scenePhase == .active else { return }
                    speakDestination(row, opening: false) {
                        model.confirmProposal(row, manualConfirm: confirmBeforeSend)
                    }
                }
                .onChange(of: model.choice?.prompt) { _, prompt in
                    guard prompt != nil else { return }
                    if tab == .conversations && readingThread {
                        readingThread = false
                        tab = .speak
                    }
                    speakClarification()
                }
                .onChange(of: model.latestSentID) { _, id in handleLatestSent(id) }
                .onChange(of: model.conversations) { _, rows in observeParallelCompletions(rows) }
                .onChange(of: visibleThreadID) { _, _ in checkReplies() }
                .onChange(of: model.jobs.map { $0.id + ":" + $0.status }) { _, _ in checkReplies() }
                .onChange(of: model.sending) { _, _ in playNextReply() }
                .onChange(of: announce) { _, enabled in
                    if !enabled { stopReplies() }
                    checkReplies()
                }
                .onChange(of: jarvisMuted) { _, muted in
                    if muted {
                        voice.mute()
                        playingReply = nil
                    }
                }
        }
    }

    private var syncedContent: some View {
        mainContent
            .task(id: model.connection?.url) { await runConnectionLoop() }
            .task(id: model.connection?.url) { await runEventStream() }
            .task(id: model.connection?.url) {
                await refreshPushPermission()
                await openNotification()
            }
            .onChange(of: notifications.token) { _, _ in Task { await synchronizePush() } }
            .onChange(of: notifications.destination) { _, _ in Task { await openNotification() } }
            .onChange(of: model.notificationWatch?.id) { _, id in
                guard id != nil, let row = model.notificationWatch else { return }
                model.notificationWatch = nil
                Task { await requestWatch(row) }
            }
            .onChange(of: scenePhase) { _, next in handleScenePhase(next) }
    }

    private var mainContent: some View {
        VStack(spacing: 0) {
            workspaceHeader
            switch tab {
            case .speak:
                speakScreen
            case .conversations:
                if readingThread, let row = model.active {
                    threadScreen(row)
                } else {
                    library
                }
            case .usage:
                Quotas(model: model)
            }
            if !composing { navigation }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Desk.backdrop)
        .toolbar(.hidden, for: .navigationBar)
        .tint(accent)
        .sheet(item: $sheet, onDismiss: { correcting = false }) { screen in
            sheetView(for: screen)
        }
        .alert("Rename thread", isPresented: $renamingThread) {
            TextField("New title", text: $renameDraft)
            Button("Cancel", role: .cancel) {}
            Button("Rename") {
                let clean = renameDraft.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !clean.isEmpty else { return }
                model.draft = "/rename " + clean
                Task { await model.resolveDraft(language: language, typed: true, inThread: true, open: openThread) }
            }
        }
    }

    @ViewBuilder
    private func sheetView(for screen: Sheet) -> some View {
        switch screen {
        case .settings:
            Settings(model: model, announce: $announce,
                     pushEnabled: Binding(get: { pushEnabled }, set: setPushEnabled),
                     pushMessage: notifications.error ?? pushMessage,
                     jarvisVoice: $jarvisVoice, robertoVoice: $robertoVoice,
                     tradingVoice: $tradingVoice, ratoVoice: $ratoVoice, language: $language,
                     computerDictation: $computerDictation,
                     computerTTS: $computerTTS,
                     voiceInterrupt: $voiceInterrupt,
                     continuousVoice: $continuousVoice,
                     confirmBeforeSend: $confirmBeforeSend,
                     replyTextSize: $replyTextSize,
                     previewVoice: { persona, voiceID in
                         voice.speak(persona.voiceSample(language), as: persona, voiceID: voiceID,
                                     language: language, computerTTS: activeComputerTTS)
                     })
        case .conversations:
            NavigationStack {
                library
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { sheet = nil } } }
            }
            .tint(Desk.accent)
        case .about:
            AboutMatt(
                connectionStatus: model.connection == nil ? "Not paired" : model.connected ? "Connected" : "Offline",
                sttSummary: model.sttEngine?.available == true ? model.sttEngine?.summary ?? "Available" : "Not installed",
                ttsSummary: model.ttsAvailable ? (model.ttsEngine?.displayName ?? "Local PC") : "iPhone voices"
            )
        case .commands:
            VoiceCommandsSheet()
        case .diagnostics:
            ConnectionDiagnosticsSheet(model: model)
        }
    }

    private func runConnectionLoop() async {
        if let captureScene = model.captureScene {
            switch captureScene {
            case "quotas": tab = .usage
            case "conversations": tab = .conversations
            case "about": sheet = .about
            case "settings": sheet = .settings
            case "router": greetingLine = Persona.jarvis.voiceSample(.english)
            case "composer": composing = true
            #if DEBUG
            case "listening": voice.previewListening()
            #endif
            default:
                if model.active != nil {
                    tab = .conversations
                    readingThread = true
                }
            }
            return
        }
        var offlineAttempts = 0
        while !Task.isCancelled, model.connection != nil {
            if scenePhase == .active || !model.connected {
                await model.refresh()
            }
            if model.connected {
                offlineAttempts = 0
                let activeJob = model.conversations.contains { $0.status == "queued" || $0.status == "running" }
                let pollDelay: Int = activeJob ? 5 : 15
                try? await Task.sleep(for: Duration.seconds(pollDelay))
            } else {
                offlineAttempts += 1
                let retryDelay: Int = offlineAttempts <= 4 ? 2 : 5
                try? await Task.sleep(for: Duration.seconds(retryDelay))
            }
        }
    }

    private func runEventStream() async {
        guard model.captureScene == nil, let connection = model.connection else { return }
        let client = JarvisClient(connection: connection)
        while !Task.isCancelled {
            if scenePhase == .active {
                do {
                    for try await event in client.streamEvents() {
                        if Task.isCancelled { break }
                        model.applyEvent(event)
                        if event.progress == nil || event.status != "running" {
                            await model.refresh()
                        }
                    }
                } catch {
                    // Fall back silently to periodic polling and retry SSE shortly.
                }
            }
            try? await Task.sleep(for: Duration.seconds(4))
        }
    }

    private func handleScenePhase(_ next: ScenePhase) {
        if next == .active {
            Task {
                await model.refresh()
                if model.connected && model.whisperAvailable {
                    await model.warmVoice()
                }
                await refreshPushPermission()
                await openNotification()
            }
        } else {
            routeRecording = false
            voice.stop()
            stopReplies()
            model.changeDestination()
        }
    }

    private func handleLatestSent(_ id: String?) {
        if id != nil && !jarvisMuted {
            voice.playChime(.confirm)
        }
        if id != nil && tab == .speak && model.active != nil {
            tab = .conversations
            readingThread = true
        }
        checkReplies(submitted: id)
    }

    private func handleVoiceFinish(_ listening: Bool) {
        guard !listening else { return }
        if routeRecording {
            routeRecording = false
            let text = voice.transcript.trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty, voice.error == nil, scenePhase == .active {
                handleSpokenCommand(text)
                return
            }
        }
        playNextReply()
        flushParallelNotice()
    }

    private func handleSpokenCommand(_ text: String) {
        let recognizedLanguage = spokenLanguage
        greetingLine = nil
        if ParsedSpeech.isDismissal(text) {
            model.changeDestination()
            model.draft = ""
            if !jarvisMuted {
                let bye = recognizedLanguage == .english ? "Standing by, Tony." : "Aquí estoy si me necesitas."
                voice.speak(bye, as: .jarvis, voiceID: voiceID(for: .jarvis),
                            language: recognizedLanguage, computerTTS: activeComputerTTS)
            }
            return
        }
        if tab == .speak, let instruction = ParsedSpeech.routerGreeting(text) {
            receiveRouterGreeting(instruction, utterance: text)
            return
        }
        if model.choice != nil {
            Task {
                if !(await model.chooseSpoken(text, language: recognizedLanguage, open: openSpokenThread)) {
                    await model.resolveDraft(language: recognizedLanguage, clarificationReply: text,
                                             open: openSpokenThread, report: speakReport)
                }
            }
        } else {
            model.draft = text
            let inThread = visibleThreadID != nil
            if let title = spokenRename(text) {
                guard inThread else {
                    model.message = "Open the thread you want to rename."
                    return
                }
                model.draft = "/rename " + title
                Task { await model.resolveDraft(language: recognizedLanguage, typed: true, inThread: true, open: openThread) }
            } else {
                Task { await model.resolveDraft(language: recognizedLanguage, inThread: inThread, open: openSpokenThread, report: speakReport) }
            }
        }
    }

    private var workspaceHeader: some View {
        HStack(spacing: 6) {
            Button { stopVoice(); model.changeDestination(); sheet = .about } label: {
                Text("M.A.T.T.")
                    .font(.system(.subheadline, design: .monospaced).weight(.bold))
                    .tracking(1.3)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("About M.A.T.T.")
            Spacer(minLength: 6)
            if model.connection != nil {
                Button { showingConnectionInfo = true } label: {
                    let dotColor: Color = model.connected ? Desk.accent : (model.connecting ? Desk.accent.opacity(0.65) : Desk.warning)
                    let labelText: String = model.connected ? "Connected" : (model.connecting ? "Connecting" : "Offline")
                    let labelColor: Color = (model.connected || model.connecting) ? Color.secondary : Desk.warning
                    HStack(spacing: 5) {
                        Circle()
                            .fill(dotColor)
                            .frame(width: 6, height: 6)
                            .shadow(color: dotColor.opacity(0.6), radius: 3)
                        Text(labelText)
                            .font(.caption.weight(.medium))
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                            .foregroundStyle(labelColor)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 6)
                    .background(Desk.surface, in: Capsule())
                    .overlay { Capsule().stroke(Desk.line, lineWidth: 1) }
                }
                .buttonStyle(.plain)
                .popover(isPresented: $showingConnectionInfo) {
                    VStack(alignment: .leading, spacing: 10) {
                        Label(model.connected ? "Gateway connected" : "Gateway offline",
                              systemImage: model.connected ? "checkmark.circle.fill" : "wifi.slash")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(model.connected ? Desk.accent : Desk.warning)
                        if let synced = model.lastSynced {
                            Text("Last sync \(synced, style: .relative) ago")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if let stt = model.sttEngine, stt.available {
                            Text("STT: \(stt.summary)").font(.caption).foregroundStyle(.secondary)
                        }
                        if model.ttsAvailable, let tts = model.ttsEngine {
                            Text("TTS: \(tts.displayName)").font(.caption).foregroundStyle(.secondary)
                        }
                        Button("Refresh now") {
                            showingConnectionInfo = false
                            Task { await model.refresh() }
                        }
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(Desk.accent)
                        Button("Run diagnostics") {
                            showingConnectionInfo = false
                            sheet = .diagnostics
                        }
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Color.secondary)
                    }
                    .padding(16)
                    .presentationCompactAdaptation(.popover)
                }
            }
            Button {
                jarvisMuted.toggle()
                if jarvisMuted {
                    voice.mute()
                    playingReply = nil
                }
            } label: {
                Image(systemName: jarvisMuted ? "speaker.slash.fill" : "speaker.wave.2.fill")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(jarvisMuted ? Desk.warning : Desk.accent)
                    .frame(width: 30, height: 30)
                    .background(Desk.surface, in: Circle())
                    .overlay { Circle().stroke(jarvisMuted ? Desk.warning.opacity(0.4) : Desk.line, lineWidth: 1) }
                    .frame(width: 34, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(jarvisMuted ? "Unmute M.A.T.T. voice" : "Mute M.A.T.T. voice")
            Button { stopVoice(); sheet = .commands } label: {
                Image(systemName: "questionmark")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 30, height: 30)
                    .background(Desk.surface, in: Circle())
                    .overlay { Circle().stroke(Desk.line, lineWidth: 1) }
                    .frame(width: 34, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Voice commands and shortcuts")
            Button { stopVoice(); model.changeDestination(); sheet = .settings } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(.secondary)
                    .frame(width: 30, height: 30)
                    .background(Desk.surface, in: Circle())
                    .overlay { Circle().stroke(Desk.line, lineWidth: 1) }
                    .frame(width: 34, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Settings")
        }
        .padding(.leading, 16)
        .padding(.trailing, 12)
        .padding(.vertical, 2)
    }

    private var navigation: some View {
        HStack(spacing: 4) {
            ForEach(Tab.allCases, id: \.self) { item in
                let selected = tab == item
                Button { navigate(item) } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: item.symbol)
                                .font(.system(size: 16, weight: selected ? .semibold : .medium))
                            if item == .conversations && model.activeOrUnreadCount > 0 {
                                Circle()
                                    .fill(Desk.accent)
                                    .frame(width: 7, height: 7)
                                    .overlay { Circle().stroke(Desk.surface, lineWidth: 1.5) }
                                    .offset(x: 6, y: -3)
                            }
                        }
                        Text(item.rawValue)
                            .font(.caption2.weight(selected ? .semibold : .medium))
                            .lineLimit(1).minimumScaleFactor(0.75)
                    }
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .background(selected ? Desk.accentSoft : Color.clear,
                                in: RoundedRectangle(cornerRadius: 23, style: .continuous))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .foregroundStyle(selected ? Desk.accent : Color.secondary)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(4)
        .background {
            ZStack {
                RoundedRectangle(cornerRadius: 27, style: .continuous)
                    .fill(.ultraThinMaterial)
                RoundedRectangle(cornerRadius: 27, style: .continuous)
                    .fill(Desk.surface.opacity(0.84))
            }
        }
        .overlay {
            RoundedRectangle(cornerRadius: 27, style: .continuous)
                .stroke(Desk.cardBorder(), lineWidth: 1)
        }
        .shadow(color: .black.opacity(0.42), radius: 14, y: 8)
        .padding(.horizontal, 16)
        .padding(.top, 4)
        .padding(.bottom, 6)
    }

    private var onboardingView: some View {
        VStack(spacing: 20) {
            Spacer()
            ZStack {
                Circle()
                    .fill(Desk.accent.opacity(0.06))
                    .frame(width: 112, height: 112)
                Circle()
                    .fill(LinearGradient(colors: [Desk.dialCoreTop, Desk.dialCoreBottom], startPoint: .topLeading, endPoint: .bottomTrailing))
                    .frame(width: 88, height: 88)
                    .overlay { Circle().stroke(Desk.accent.opacity(0.55), lineWidth: 1.5) }
                    .shadow(color: .black.opacity(0.5), radius: 16, y: 10)
                Image(systemName: "waveform")
                    .font(.system(size: 32, weight: .medium))
                    .foregroundStyle(Desk.accent)
            }
            .accessibilityHidden(true)

            VStack(spacing: 6) {
                Text("Pair your computer")
                    .font(.title2.weight(.bold))
                    .tracking(-0.5)
                Text("Connect privately over Tailscale to your local coding agents and PC voice engine.")
                    .font(.subheadline).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 28)
            }

            VStack(alignment: .leading, spacing: 12) {
                onboardingStep(number: "1", text: "Open Pair M.A.T.T. on your PC to show a 10-minute single-use QR.")
                onboardingStep(number: "2", text: "Scan the QR code below to store credentials in your iPhone Keychain.")
            }
            .padding(16)
            .tactileCard(radius: 18)
            .padding(.horizontal, 22)

            Button {
                sheet = .settings
            } label: {
                Label("Scan computer QR", systemImage: "qrcode.viewfinder")
                    .font(.subheadline.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .frame(height: 48)
                    .foregroundStyle(Desk.accentInk)
                    .background(Desk.accent, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 22)
            Spacer()
        }
    }

    private func onboardingStep(number: String, text: String) -> some View {
        HStack(alignment: .top, spacing: 11) {
            Text(number)
                .font(.caption.monospaced().weight(.bold))
                .foregroundStyle(Desk.accent)
                .frame(width: 22, height: 22)
                .background(Desk.accentSoft, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            Text(text)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var activeRunningConversation: Conversation? {
        model.conversations.first { $0.status == "running" || $0.status == "queued" }
    }

    private var speakScreen: some View {
        Group {
            if model.connection == nil {
                onboardingView
            } else {
                VStack(spacing: 12) {
                    if model.choice == nil && model.proposed == nil && model.instantReply == nil && !composing,
                       let liveRow = activeRunningConversation {
                        Button { openThread(liveRow) } label: {
                            HStack(spacing: 10) {
                                WorkspaceMark(row: liveRow, size: 28)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(liveRow.title)
                                        .font(.footnote.weight(.semibold))
                                        .lineLimit(1)
                                    Text(model.stepText(for: liveRow) ?? "\(liveRow.projectName) · \(liveRow.providerLabel)")
                                        .font(.caption2)
                                        .foregroundStyle(model.stepText(for: liveRow) != nil ? Desk.accent : Color.secondary)
                                        .lineLimit(1)
                                }
                                Spacer(minLength: 6)
                                HStack(spacing: 5) {
                                    Circle().fill(Desk.accent).frame(width: 6, height: 6)
                                    Text(liveRow.status == "running" ? "Running" : "Queued")
                                        .font(.caption2.monospaced().weight(.semibold))
                                        .foregroundStyle(Desk.accent)
                                }
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(Desk.accentSoft, in: Capsule())
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 9)
                            .tactileCard(radius: 14)
                        }
                        .buttonStyle(.plain)
                        .padding(.horizontal, 18)
                        .padding(.top, 4)
                    }
                    if model.choice == nil && model.instantReply == nil && !composing { Spacer(minLength: 4) }
                    if !composing || voice.listening { voiceControl }
                    if let plan = model.choice {
                        clarification(plan)
                    } else if let proposed = model.proposed {
                        destination(proposed)
                    } else if let reply = model.instantReply {
                        instantReplyCard(reply)
                    } else if composing && !model.conversations.isEmpty {
                        recentQuickPicks
                    } else if !voice.listening && !voice.transcribing && !model.sending {
                        quickSuggestions
                        if let row = model.active, row.id != activeRunningConversation?.id {
                            Button { openThread(row) } label: {
                                Label("Continue " + row.title, systemImage: "arrow.turn.down.right")
                                    .lineLimit(1)
                            }
                            .font(.footnote).foregroundStyle(.secondary)
                            .padding(.horizontal, 22)
                        }
                    }
                    if model.choice == nil && model.instantReply == nil { Spacer(minLength: 4) }
                    composer(inThread: false)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(.bottom, 6)
            }
        }
    }

    private var quickSuggestions: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                suggestionChip(language == .spanish ? "¿Qué tengo corriendo?" : "What is running?")
                suggestionChip(language == .spanish ? "¿Cuánta VRAM queda?" : "Check VRAM")
                suggestionChip(language == .spanish ? "Hola Trading" : "Hello Trading")
                suggestionChip(language == .spanish ? "Crea un anuncio BuildApp" : "Create BuildApp ad")
            }
            .padding(.horizontal, 20)
            .padding(.trailing, 18)
        }
        .mask(
            LinearGradient(
                stops: [
                    .init(color: .black, location: 0),
                    .init(color: .black, location: 0.88),
                    .init(color: .clear, location: 1.0),
                ],
                startPoint: .leading,
                endPoint: .trailing
            )
        )
    }

    private func instantReplyCard(_ reply: InstantReply) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    if let badge = reply.routeLabel, !badge.isEmpty {
                        Text(badge)
                            .font(.system(size: 10, weight: .semibold, design: .monospaced))
                            .foregroundStyle(Desk.accent)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(Desk.accentSoft, in: Capsule())
                            .lineLimit(1)
                    }
                    if let ms = reply.latencyMs {
                        Text("\(ms) ms")
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 4)
                    Button {
                        voice.mute()
                        model.instantReply = nil
                    } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(.secondary)
                            .frame(width: 28, height: 28)
                            .background(Desk.elevated, in: Circle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Dismiss reply")
                }

                if !reply.question.isEmpty {
                    Text(reply.question)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }

                MarkdownAnswer(text: reply.answer, font: replyFont)

                HStack(spacing: 14) {
                    Button {
                        speakReport(reply.answer)
                    } label: {
                        Label("Listen", systemImage: "speaker.wave.2")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(Desk.accent)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(Desk.accentSoft, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .frame(minHeight: 34)

                    Button {
                        UIPasteboard.general.string = reply.answer
                        copiedInstant = true
                        Task {
                            try? await Task.sleep(for: .seconds(1.6))
                            copiedInstant = false
                        }
                    } label: {
                        Label(copiedInstant ? "Copied" : "Copy",
                              systemImage: copiedInstant ? "checkmark" : "doc.on.doc")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .frame(minHeight: 34)

                    Spacer()
                }
            }
            .padding(15)
            .tactileCard(radius: 18, highlight: Desk.accent.opacity(0.42))
            .padding(.horizontal, 18)
        }
        .defaultScrollAnchor(.top)
    }

    private func suggestionChip(_ phrase: String) -> some View {
        Button {
            model.draft = phrase
            Task { await model.resolveDraft(language: language, open: openSpokenThread, report: speakReport) }
        } label: {
            Text(phrase)
                .font(.caption.weight(.medium))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(Desk.surface, in: Capsule())
                .overlay { Capsule().stroke(Desk.line, lineWidth: 1) }
        }
        .buttonStyle(.plain)
    }

    private var recentQuickPicks: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Recent threads").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            VStack(spacing: 0) {
                ForEach(Array(model.conversations.prefix(3).enumerated()), id: \.element.id) { index, row in
                    if index > 0 {
                        Rectangle().fill(Desk.line).frame(height: 1)
                    }
                    Button { openThread(row) } label: {
                        HStack(spacing: 10) {
                            WorkspaceMark(row: row, size: 32)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(row.title).font(.subheadline.weight(.medium)).lineLimit(1)
                                Text("\(row.projectName) · \(row.provider.name)").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.secondary)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .tactileCard(radius: 16)
        }
        .padding(.horizontal, 18)
        .padding(.top, 6)
    }

    private func threadScreen(_ row: Conversation) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Button { navigate(.conversations) } label: {
                    Label("Conversations", systemImage: "chevron.left")
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Desk.accent)
                        .frame(minHeight: 40)
                }
                .buttonStyle(.plain)
                Spacer()
                threadActionsMenu(row)
            }
            .padding(.horizontal, 18)
            .overlay(alignment: .bottom) { Rectangle().fill(Desk.line).frame(height: 1).padding(.horizontal, 18) }

            let personaLabel = model.name(for: row.persona)
            let spaceBadge = personaLabel.caseInsensitiveCompare(row.projectName) == .orderedSame
                ? row.projectName
                : "\(personaLabel) · \(row.projectName)"
            HStack(alignment: .center, spacing: 12) {
                WorkspaceMark(row: row, size: 40)
                VStack(alignment: .leading, spacing: 4) {
                    Text(row.title)
                        .font(.title3.weight(.semibold))
                        .tracking(-0.3)
                        .lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                    HStack(spacing: 6) {
                        Text(spaceBadge)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Desk.elevated, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                            .overlay { RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Desk.line, lineWidth: 1) }
                        Text(row.providerLabel)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Desk.elevated, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                            .overlay { RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Desk.line, lineWidth: 1) }
                        if row.status == "running" || row.status == "queued" {
                            HStack(spacing: 4) {
                                ProgressView().controlSize(.mini).tint(Desk.accent)
                                Text(row.status == "running" ? "Running" : "Queued")
                                    .font(.caption2.monospaced().weight(.semibold))
                                    .foregroundStyle(Desk.accent)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 18)
            if let plan = model.choice {
                clarification(plan)
            } else {
                if let proposed = model.proposed { destination(proposed) }
                conversation
            }
            composer(inThread: true)
        }
        .padding(.bottom, 6)
    }

    private func sendSlash(_ command: String) {
        model.draft = command
        Task { await model.resolveDraft(language: language, typed: true, inThread: true, open: openThread) }
    }

    private func threadActionsMenu(_ row: Conversation) -> some View {
        Menu {
            Button {
                renameDraft = row.title
                renamingThread = true
            } label: { Label("Rename thread", systemImage: "pencil") }
            if row.provider == .openai {
                Menu("Model override") {
                    Button("Automatic") { sendSlash("/model auto") }
                    Button("gpt-6.2-astra") { sendSlash("/model gpt-6.2-astra") }
                    Button("gpt-6.2-sol") { sendSlash("/model gpt-6.2-sol") }
                    Button("gpt-6-luna") { sendSlash("/model gpt-6-luna") }
                }
            } else if row.provider == .claude {
                Menu("Model override") {
                    Button("Automatic") { sendSlash("/model auto") }
                    Button("Claude Opus 5.5") { sendSlash("/model claude-opus-5-5") }
                    Button("Claude Sonnet 5.5") { sendSlash("/model claude-sonnet-5-5") }
                }
            } else if row.provider == .gemini && model.antigravityAcpAvailable {
                Menu("Model override") {
                    Button("Automatic") { sendSlash("/model auto") }
                    Button("Gemini 4 Neon XHigh") { sendSlash("/model gemini-4-neon-xhigh") }
                    Button("Gemini 4 Neon High") { sendSlash("/model gemini-4-neon-high") }
                    Button("Gemini 4 Carbon") { sendSlash("/model gemini-4-carbon-medium") }
                }
            } else if row.provider == .local {
                Menu("Local specialist") {
                    Button("Auto (Hermes)") { sendSlash("/model auto") }
                    Button("Qwen4") { sendSlash("/model qwen") }
                    Button("Coder Next") { sendSlash("/model codigo") }
                    Button("Gemma 4") { sendSlash("/model gemma") }
                    Button("Z-Image Turbo") { sendSlash("/model imagen") }
                    Button("LTX 2.5") { sendSlash("/model ltx") }
                    Button("Wan 2.2") { sendSlash("/model video") }
                    Button("HyperFrames (Cine)") { sendSlash("/model hyperframes") }
                    Button("ACE-Step") { sendSlash("/model musica") }
                }
                Menu("Quality profile") {
                    ForEach(LocalQualityProfile.allCases) { profile in
                        Button {
                            model.localProfile = profile
                        } label: {
                            if model.localProfile == profile {
                                Label(profile.label, systemImage: "checkmark")
                            } else {
                                Text(profile.label)
                            }
                        }
                    }
                }
            }
            if row.provider != .local && (row.provider != .gemini || model.antigravityAcpAvailable) {
                Menu("Effort override") {
                    ForEach(["auto", "low", "medium", "high", "xhigh"], id: \.self) { level in
                        Button(level.capitalized) { sendSlash("/effort \(level)") }
                    }
                }
            }
            Button {
                model.notificationWatch = row
            } label: { Label("Notify when finished", systemImage: "bell") }
        } label: {
            Image(systemName: "ellipsis")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(.secondary)
                .frame(width: 32, height: 32)
                .background(Desk.surface, in: Circle())
                .overlay { Circle().stroke(Desk.line, lineWidth: 1) }
                .frame(width: 40, height: 40)
        }
        .accessibilityLabel("Thread actions")
    }

    private func stopVoice() {
        routeRecording = false
        voice.stop()
        stopReplies()
    }

    private func navigate(_ destination: Tab) {
        stopVoice()
        composing = false
        model.changeDestination()
        watchingFromLibrary = false
        greetingLine = nil
        readingThread = false
        tab = destination
    }

    private func openConversations() {
        let browsing = model.choice?.action == .browse
        let watching = model.choice?.watch == true
        if browsing { libraryProject = model.choice?.projectName ?? model.choice?.projects?.first?.project }
        correcting = !browsing && (model.proposed != nil || model.choice != nil)
        stopVoice()
        model.changeDestination()
        if correcting { sheet = .conversations }
        else {
            navigate(.conversations)
            watchingFromLibrary = browsing && watching
        }
    }

    private func openThread(_ row: Conversation) {
        stopVoice()
        composing = false
        model.changeDestination()
        if model.active?.id != row.id && model.pending == nil { model.draft = "" }
        model.select(row)
        tab = .conversations
        readingThread = true
        Task { await model.refresh() }
    }

    private func openSpokenThread(_ row: Conversation) {
        openThread(row)
        speakDestination(row, opening: true)
    }

    private func setPushEnabled(_ enabled: Bool) {
        if !enabled {
            pushEnabled = false
            notifications.error = nil
            Task { await synchronizePush() }
            return
        }
        Task {
            guard await notifications.requestPermission() else { return }
            if pushInstallation.isEmpty { pushInstallation = UUID().uuidString.lowercased() }
            pushEnabled = true
            pushMessage = "Connecting to Apple…"
            UIApplication.shared.registerForRemoteNotifications()
            await synchronizePush()
        }
    }

    private func requestWatch(_ row: Conversation) async {
        guard await notifications.requestPermission() else {
            model.message = notifications.error
            return
        }
        if pushInstallation.isEmpty { pushInstallation = UUID().uuidString.lowercased() }
        pushOnDemand = true
        watchRequests[row.id] = row
        UIApplication.shared.registerForRemoteNotifications()
        await synchronizePush()
    }

    private func refreshPushPermission() async {
        if pushEnabled || pushOnDemand {
            if await notifications.permissionIsEnabled() {
                if notifications.token == nil { UIApplication.shared.registerForRemoteNotifications() }
            } else {
                pushEnabled = false
                pushOnDemand = false
                watchRequests.removeAll()
                notifications.error = "Completion alerts are disabled in iPhone Settings."
            }
        }
        await synchronizePush()
    }

    private func synchronizePush() async {
        pushSyncRequested = true
        guard !pushSyncing else { return }
        pushSyncing = true
        defer { pushSyncing = false }
        while pushSyncRequested {
            pushSyncRequested = false
            await syncPushRegistration()
        }
    }

    private func syncPushRegistration() async {
        guard model.captureScene == nil, !pushInstallation.isEmpty else { return }
        guard let connection = model.connection else {
            if pushEnabled { pushMessage = "Pair the computer to enable completion alerts." }
            return
        }
        let automatic = pushEnabled
        let enabled = automatic || pushOnDemand
        if enabled && notifications.token == nil { return }
        do {
            let client = JarvisClient(connection: connection)
            let active = try await client.setNotifications(installation: pushInstallation,
                token: enabled ? notifications.token : nil, automatic: automatic)
            if automatic == pushEnabled, model.connection?.url == connection.url {
                pushMessage = active && automatic ? "Completion alerts are on." : nil
            }
            if active, model.connection?.url == connection.url {
                for row in Array(watchRequests.values) {
                    let watching = try await client.watch(installation: pushInstallation, conversation: row.id)
                    watchRequests.removeValue(forKey: row.id)
                    let message = language == .spanish
                        ? (watching ? "Te aviso cuando termine \(row.title)." : "No hay un encargo en curso en \(row.title).")
                        : (watching ? "I’ll let you know when \(row.title) finishes." : "Nothing is running in \(row.title).")
                    model.message = message
                    if scenePhase == .active, visibleThreadID == row.id {
                        voice.speak(message, as: row.persona, voiceID: voiceID(for: row.persona),
                                    language: language, computerTTS: activeComputerTTS)
                    }
                }
            }
        } catch {
            if automatic == pushEnabled, model.connection?.url == connection.url {
                pushMessage = error.localizedDescription
                if !watchRequests.isEmpty { model.message = error.localizedDescription }
            }
        }
    }

    private func openNotification() async {
        guard let target = notifications.destination, let connection = model.connection else { return }
        do {
            let row = try await JarvisClient(connection: connection).conversation(target.conversation)
            guard notifications.destination == target, model.connection?.url == connection.url else { return }
            notifications.destination = nil
            sheet = nil
            openSpokenThread(row)
            if announce, let job = target.job {
                readout.follow(row.id)
                readout.observe(pending: [], completed: [], submitted: job)
                checkReplies()
            }
        } catch {
            model.message = "Connect to the paired computer to see the result."
        }
    }

    private var library: some View {
        ConversationInbox(rows: model.conversations, repositories: model.repositories, error: model.libraryError, pins: $conversationPins,
                          project: $libraryProject,
                          connection: sheet == nil ? model.connection : nil,
                          antigravityAvailable: model.antigravityAcpAvailable,
                          localAiAvailable: model.localAiAvailable,
                          refresh: { await model.refresh(fullLibrary: true) }) { row in
            let wasCorrecting = correcting
            sheet = nil
            if wasCorrecting { model.offer(row) }
            else {
                let watching = watchingFromLibrary
                watchingFromLibrary = false
                model.openChoice(row, watching: watching, open: openThread)
            }
        }
    }

    private func destination(_ row: Conversation) -> some View {
        let tone = Desk.color(row.persona)
        return VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 10) {
                WorkspaceMark(row: row, size: 36)
                VStack(alignment: .leading, spacing: 2) {
                    Text("SENDING · \(row.projectName.uppercased()) · \(row.provider.name.uppercased())")
                        .font(.system(size: 10, weight: .semibold, design: .monospaced))
                        .foregroundStyle(tone)
                    Text(row.title)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(1)
                }
                Spacer()
            }
            if let badge = model.lastRouteLabel, !badge.isEmpty {
                Text(badge)
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .foregroundStyle(tone)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(tone.opacity(0.14), in: Capsule())
                    .lineLimit(1)
            }
            if !model.proposedText.isEmpty {
                Text("“\(model.proposedText)”")
                    .font(.footnote)
                    .foregroundStyle(.primary)
                    .lineLimit(3)
                    .padding(11)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Desk.codeWell.opacity(0.85), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay { RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Desk.line, lineWidth: 1) }
            }
            if !confirmBeforeSend && model.proposalProgress > 0 {
                GeometryReader { bar in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.white.opacity(0.08))
                        Capsule().fill(tone)
                            .frame(width: bar.size.width * CGFloat(model.proposalProgress))
                            .animation(.linear(duration: 0.1), value: model.proposalProgress)
                    }
                }
                .frame(height: 3)
                .accessibilityHidden(true)
            }
            HStack(spacing: 8) {
                Button {
                    voice.mute()
                    model.sendProposalNow(row)
                } label: {
                    Text("Send now")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(Desk.accentInk)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 9)
                        .background(tone, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                }
                .buttonStyle(.plain)

                Button { openConversations() } label: {
                    Text("Change")
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(.primary)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 9)
                        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                        .overlay { RoundedRectangle(cornerRadius: 11, style: .continuous).stroke(Desk.line, lineWidth: 1) }
                }
                .buttonStyle(.plain)

                Spacer()
                Button("Cancel") {
                    voice.mute()
                    model.changeDestination()
                }
                .font(.footnote.weight(.medium))
                .foregroundStyle(.secondary)
                .frame(minHeight: 36)
            }
        }
        .padding(15)
        .background(
            LinearGradient(colors: [Desk.elevated, Desk.surface], startPoint: .top, endPoint: .bottom),
            in: RoundedRectangle(cornerRadius: 18, style: .continuous)
        )
        .overlay {
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(Desk.cardBorder(highlight: tone.opacity(0.65)), lineWidth: 1)
        }
        .shadow(color: .black.opacity(0.42), radius: 18, y: 10)
        .padding(.horizontal, 18)
    }

    private func clarification(_ plan: RoutePlan) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 11) {
                Text(plan.prompt ?? "Which conversation do you want to resume?")
                    .font(.headline)
                    .tracking(-0.3)
                    .accessibilityAddTraits(.isHeader)

                if let projects = plan.projects, projects.count == 1, let persona = projects.first {
                    let tone = Desk.color(persona)
                    Button {
                        startNewChoice(plan, persona: persona)
                    } label: {
                        Label("New conversation in " + persona.project, systemImage: "plus")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(tone)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(tone.opacity(0.14), in: RoundedRectangle(cornerRadius: 13, style: .continuous))
                            .overlay {
                                RoundedRectangle(cornerRadius: 13, style: .continuous)
                                    .stroke(tone.opacity(0.38), lineWidth: 1)
                            }
                    }
                    .buttonStyle(.plain)
                } else if plan.action == .choose {
                    Menu {
                        ForEach(plan.projects?.isEmpty == false ? (plan.projects ?? []) : Persona.allCases) { persona in
                            Button(persona.project) { startNewChoice(plan, persona: persona) }
                        }
                    } label: {
                        Label("New conversation", systemImage: "plus")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Desk.accent)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Desk.accentSoft, in: RoundedRectangle(cornerRadius: 13, style: .continuous))
                            .overlay {
                                RoundedRectangle(cornerRadius: 13, style: .continuous)
                                    .stroke(Desk.accent.opacity(0.32), lineWidth: 1)
                            }
                    }
                }

                let choices = Array((plan.choices ?? []).prefix(5))
                if !choices.isEmpty {
                    VStack(spacing: 0) {
                        ForEach(Array(choices.enumerated()), id: \.element.id) { idx, row in
                            if idx > 0 {
                                Rectangle().fill(Desk.line).frame(height: 1)
                            }
                            Button {
                                voice.mute()
                                if plan.action == .browse { model.openChoice(row, watching: plan.watch == true, open: openSpokenThread) }
                                else { model.offer(row) }
                            } label: {
                                ConversationLabel(row: row)
                                    .padding(12)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .tactileCard(radius: 18)
                }

                Button("View all") { openConversations() }
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(.secondary)
                    .frame(minHeight: 38)
            }
            .padding(.horizontal, 18)
        }
        .defaultScrollAnchor(.top)
    }

    private func startNewChoice(_ plan: RoutePlan, persona: Persona) {
        routeRecording = false
        voice.stop()
        voice.mute()
        Task {
            if plan.action == .browse {
                await model.chooseNew(persona, provider: plan.provider ?? .openai, openEmpty: openSpokenThread)
            } else {
                await model.chooseNew(persona, provider: plan.provider ?? .openai)
            }
        }
    }

    private func startVoice(silentIdle: Bool = false) {
        guard !model.sending, model.pending == nil, model.proposed == nil else { return }
        composing = false
        if playingReply != nil {
            playingReply = nil
            voice.mute()
        }
        if !silentIdle && !jarvisMuted {
            voice.playChime(.listen)
        }
        routeRecording = true
        let names = model.conversations.prefix(20).map(\.title) + ["M.A.T.T.", "Hola Matt", "Hello Matt"]
        Task {
            let computer: JarvisClient?
            if computerDictation {
                if !model.whisperAvailable && model.connection != nil {
                    await model.refresh()
                }
                guard model.whisperAvailable, let connection = model.connection else {
                    routeRecording = false
                    voice.error = "PC speech recognition is unavailable. Check your computer or switch to iPhone dictation in Settings."
                    return
                }
                computer = JarvisClient(connection: connection)
                Task { await model.warmVoice() }
            } else {
                computer = nil
            }
            await voice.start(aliases: [model.alias] + Array(model.names.values) + names
                              + model.repositories.map(\.name), language: language,
                              computer: computer, silentIdle: silentIdle)
            if !voice.listening { routeRecording = false }
        }
    }

    private func handleBargeIn() {
        playingReply = nil
        readout.discardWaiting()
        if scenePhase == .active && sheet == nil {
            startVoice(silentIdle: false)
        }
    }

    private func speakClarification() {
        guard scenePhase == .active, let plan = model.choice, sheet != .conversations else { return }
        if jarvisMuted {
            if continuousVoice { startVoice(silentIdle: true) }
            return
        }
        let prompt = plan.prompt ?? "Which conversation do you want to resume?"
        playingReply = nil
        let projects = Set((plan.projects?.isEmpty == false ? plan.projects : plan.choices?.map(\.persona)) ?? [])
        let persona = projects.count == 1 ? projects.first ?? .jarvis : .jarvis
        voice.speak(prompt, as: persona, voiceID: voiceID(for: persona), language: spokenLanguage,
                    computerTTS: activeComputerTTS, bargeIn: voiceInterrupt, onBargeIn: handleBargeIn) {
            if model.choice != nil { startVoice(silentIdle: true) }
        }
    }

    private func speakDestination(_ row: Conversation, opening: Bool, done: (() -> Void)? = nil) {
        if jarvisMuted {
            done?()
            return
        }
        playingReply = nil
        let line: String
        if opening {
            line = spokenLanguage == .spanish
                ? "Listo Tony, estamos en \(row.title). ¿Qué hacemos?"
                : "Opened \(row.title). What's next, Tony?"
        } else if row.provider == .local {
            line = spokenLanguage == .spanish
                ? "Lanzando en local sin gastar cuota en \(row.title)."
                : "Sending locally to \(row.title), zero cloud quota."
        } else {
            let engine = [row.provider.name, row.modelLabel, row.effortOverride].compactMap { $0 }.joined(separator: ", ")
            line = spokenLanguage == .spanish
                ? "Voy a enviarlo a \(row.title), \(engine)."
                : "Sending to \(row.title), \(engine)."
        }
        voice.speak(line, as: row.persona,
                    voiceID: voiceID(for: row.persona), language: spokenLanguage, computerTTS: activeComputerTTS,
                    bargeIn: opening && voiceInterrupt, onBargeIn: opening ? handleBargeIn : nil) {
            done?()
            if opening && continuousVoice && !jarvisMuted && scenePhase == .active && sheet == nil {
                startVoice(silentIdle: true)
            } else {
                playNextReply()
            }
        }
    }

    private func speakReport(_ report: String) {
        guard !jarvisMuted else { return }
        playingReply = nil
        voice.speak(report, as: .jarvis, voiceID: voiceID(for: .jarvis),
                    language: spokenLanguage, computerTTS: activeComputerTTS,
                    bargeIn: voiceInterrupt, onBargeIn: handleBargeIn) {
            if continuousVoice && !jarvisMuted && scenePhase == .active && sheet == nil {
                startVoice(silentIdle: true)
            }
        }
    }

    private func observeParallelCompletions(_ rows: [Conversation]) {
        var nextRunning: [String: Conversation] = [:]
        for row in rows {
            if row.status == "running" || row.status == "queued" {
                nextRunning[row.id] = row
            } else if row.status == "completed", let previous = trackedRunning[row.id], row.id != visibleThreadID {
                let agentName = model.name(for: previous.persona)
                let note = language == .english
                    ? "By the way Tony, \(agentName) finished in \(row.title)."
                    : "Por cierto Tony, \(agentName) terminó en \(row.title)."
                if !parallelNotices.contains(note) {
                    parallelNotices.append(note)
                }
            }
        }
        trackedRunning = nextRunning
        flushParallelNotice()
    }

    private func flushParallelNotice() {
        guard announce, !jarvisMuted, scenePhase == .active, sheet == nil,
              !voice.listening, !voice.speaking, !routeRecording, !model.sending,
              playingReply == nil, model.choice == nil, model.proposed == nil,
              !parallelNotices.isEmpty else { return }
        let notice = parallelNotices.removeFirst()
        voice.speak(notice, as: .jarvis, voiceID: voiceID(for: .jarvis),
                    language: language, computerTTS: activeComputerTTS,
                    bargeIn: voiceInterrupt, onBargeIn: handleBargeIn) {
            flushParallelNotice()
        }
    }

    private func spokenRename(_ text: String) -> String? {
        let command = ParsedSpeech.parse(text, persona: model.persona, alias: model.alias, names: model.names).text
        return ParsedSpeech.renameTitle(command)
    }

    private func receiveRouterGreeting(_ instruction: String, utterance: String) {
        model.changeDestination()
        model.draft = instruction
        if !instruction.isEmpty {
            let inputLanguage = spokenLanguage
            Task { await model.resolveDraft(language: inputLanguage, open: openSpokenThread, report: speakReport) }
            return
        }
        let folded = utterance.lowercased().trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
        let responseLanguage: DictationLanguage = folded.hasPrefix("hola") ? .spanish : .english
        let greeting = Persona.jarvis.voiceSample(responseLanguage)
        model.message = nil
        greetingLine = greeting
        if !jarvisMuted {
            voice.speak(greeting, as: .jarvis, voiceID: voiceID(for: .jarvis),
                        language: responseLanguage, computerTTS: activeComputerTTS,
                        bargeIn: voiceInterrupt, onBargeIn: handleBargeIn) {
                if scenePhase == .active && tab == .speak && sheet == nil { startVoice(silentIdle: true) }
            }
        } else if scenePhase == .active && tab == .speak && sheet == nil {
            startVoice(silentIdle: true)
        }
    }

    private func stopReplies() {
        readout.follow(nil)
        playingReply = nil
        voice.mute()
    }

    private func checkReplies(submitted: String? = nil) {
        readout.follow(announce ? visibleThreadID : nil)
        guard let ident = visibleThreadID else { return }
        let rows = model.jobs.filter { $0.conversation == ident }
        let unread = rows.filter { $0.status == "completed" && $0.seen == 0 && !readsInFlight.contains($0.id) }.map(\.id)
        if !unread.isEmpty, let connection = model.connection, model.captureScene == nil {
            readsInFlight.formUnion(unread)
            Task {
                defer { readsInFlight.subtract(unread) }
                try? await JarvisClient(connection: connection).markSeen(conversation: ident, jobs: unread)
            }
        }
        guard announce else { return }
        readout.observe(pending: rows.filter(\.isPending).map(\.id),
                        completed: rows.reversed().filter { $0.status == "completed" && $0.answer != nil }.map(\.id),
                        submitted: rows.contains { $0.id == submitted } ? submitted : nil)
        playNextReply()
    }

    private func playNextReply() {
        guard announce, !jarvisMuted, let ident = visibleThreadID, playingReply == nil, !voice.listening, !voice.speaking,
              !routeRecording, !model.sending, model.choice == nil, model.proposed == nil else { return }
        while let next = readout.take() {
            if let ticket = model.jobs.first(where: { $0.id == next && $0.conversation == ident }) {
                playReply(ticket, automatic: true)
                return
            }
        }
        flushParallelNotice()
    }

    private func playReply(_ ticket: Ticket, automatic: Bool = false) {
        if playingReply == ticket.id {
            playingReply = nil
            readout.discardWaiting()
            voice.mute()
            return
        }
        guard let answer = ticket.answer, visibleThreadID != nil else { return }
        let spokenText = automatic ? SpeechChunker.digest(answer, language: language) : answer
        routeRecording = false
        playingReply = ticket.id
        voice.speak(spokenText, as: ticket.persona, voiceID: voiceID(for: ticket.persona),
                    language: language, computerTTS: activeComputerTTS,
                    bargeIn: voiceInterrupt, onBargeIn: handleBargeIn) {
            guard playingReply == ticket.id else { return }
            playingReply = nil
            playNextReply()
            if playingReply == nil && automatic && continuousVoice && !jarvisMuted
                && scenePhase == .active && sheet == nil && !voice.speaking {
                startVoice(silentIdle: true)
            }
        }
    }

    private var voiceEngineTag: String? {
        var parts: [String] = []
        if computerDictation, let stt = model.sttEngine, stt.available {
            parts.append(stt.displayName)
            if let device = stt.device, !device.isEmpty { parts.append(device.uppercased()) }
        }
        if computerTTS, model.ttsAvailable, let tts = model.ttsEngine {
            parts.append(tts.displayName)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    private var voiceControl: some View {
        let compact = model.choice != nil || model.proposed != nil || model.instantReply != nil
        let frameSize: CGFloat = compact ? 116 : 252
        return VStack(spacing: compact ? 6 : 10) {
            ZStack {
                if !compact {
                    MachinedDialReticle(
                        meter: voice.liveMeter,
                        listening: voice.listening && !voice.transcribing,
                        speaking: voice.speaking,
                        reduceMotion: reduceMotion,
                        tint: accent
                    )
                    .frame(width: frameSize, height: frameSize)
                }
                micButton(diameter: compact ? 76 : 114)
            }
            .frame(height: compact ? 86 : 244)

            if compact {
                Text(model.proposed != nil ? "Tap mic to correct by voice" :
                        model.choice != nil ? "Tap mic to choose by voice" : "Tap mic to ask anything")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                VStack(spacing: 4) {
                    HStack(spacing: 8) {
                        if voice.transcribing || model.sending {
                            ProgressView().controlSize(.small).tint(Desk.accent)
                        }
                        Text(voice.transcribing ? "Transcribing on your PC…" : voice.listening ? "Listening…" :
                                model.sending ? "On it…" : greetingLine ?? "Your move.")
                            .font(.title3.weight(.semibold))
                            .tracking(-0.3)
                            .multilineTextAlignment(.center)
                    }
                    if voice.listening && !voice.transcript.isEmpty {
                        Text("“\(voice.transcript)”")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 26)
                    } else if !voice.listening && !voice.transcribing && !model.sending && greetingLine == nil {
                        Text("Name a workspace, thread, or new task")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    if let engineTag = voiceEngineTag, !model.sending {
                        Text(engineTag)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.tertiary)
                            .padding(.top, 2)
                    }
                    if voice.listening || voice.transcribing {
                        Button("Cancel") {
                            routeRecording = false
                            voice.stop()
                        }
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(.secondary)
                        .frame(minHeight: 34)
                        .padding(.top, 2)
                    }
                }
            }
        }
    }

    private func micButton(diameter: CGFloat) -> some View {
        let isMainDial = diameter >= 70
        let solidAccent = !isMainDial
        let coreGlow = isMainDial && voice.listening ? 0.24 : 0.0
        return Button {
            if voice.listening { voice.finish() }
            else if let proposed = model.proposed { model.correctByVoice(proposed, language: language) }
            else { startVoice() }
        } label: {
            Image(systemName: voice.listening ? "stop.fill" : "mic.fill")
                .font(.system(size: diameter >= 100 ? (voice.listening ? 28 : 34) : diameter >= 70 ? 24 : 18, weight: .medium))
                .frame(width: diameter, height: diameter)
                .foregroundStyle(solidAccent ? Desk.accentInk : accent)
                .background {
                    if solidAccent {
                        Circle().fill(accent)
                    } else {
                        ZStack {
                            Circle().fill(
                                LinearGradient(colors: [Desk.dialCoreTop, Desk.dialCoreBottom],
                                               startPoint: .topLeading, endPoint: .bottomTrailing)
                            )
                            if coreGlow > 0 {
                                Circle().fill(
                                    RadialGradient(colors: [accent.opacity(coreGlow), .clear],
                                                   center: .center, startRadius: 6, endRadius: diameter * 0.52)
                                )
                            }
                        }
                    }
                }
                .overlay {
                    if isMainDial {
                        Circle()
                            .stroke(accent.opacity(voice.listening ? 0.92 : 0.55),
                                    lineWidth: voice.listening ? 2.2 : 1.5)
                    }
                }
                .shadow(color: isMainDial ? accent.opacity(voice.listening ? 0.34 : 0.14) : .black.opacity(0.35),
                        radius: isMainDial ? (voice.listening ? 22 : 16) : 8, y: isMainDial ? 6 : 4)
                .overlay {
                    if diameter < 70 && voice.listening && !voice.transcribing && !reduceMotion {
                        VoiceRing(meter: voice.liveMeter, active: true, tint: accent)
                            .frame(width: 68, height: 68)
                            .allowsHitTesting(false)
                            .accessibilityHidden(true)
                    }
                }
                .opacity(model.connection == nil || model.sending || model.pending != nil || voice.transcribing ? 0.5 : 1)
        }
        .buttonStyle(.plain)
        .disabled(model.connection == nil || model.sending || model.pending != nil || voice.transcribing)
        .accessibilityLabel(voice.listening ? "Finish dictation" : model.proposed != nil ? "Change destination by voice" : "Speak")
    }

    private var conversation: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    if model.jobs.isEmpty, let row = model.active {
                        if !model.previewTurns.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                Label("Recent context from \(row.provider.name)", systemImage: "clock.arrow.circlepath")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.secondary)
                                ForEach(Array(model.previewTurns.enumerated()), id: \.offset) { _, turn in
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text(turn.role == "user" ? "You" : row.provider.name)
                                            .font(.caption2.weight(.semibold))
                                            .foregroundStyle(turn.role == "user" ? Desk.accent : Color.secondary)
                                        Text(turn.text)
                                            .font(.footnote)
                                            .foregroundStyle(.secondary)
                                            .lineLimit(5)
                                    }
                                    .padding(10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(Desk.surface.opacity(0.65), in: RoundedRectangle(cornerRadius: 10))
                                }
                            }
                            .padding(.top, 4)
                        } else {
                            Text(row.provider == .gemini && !model.antigravityAcpAvailable ? "You can resume this conversation in Antigravity." : "Speak or write to continue this conversation.")
                                .font(.subheadline).foregroundStyle(.secondary)
                                .padding(.top, 16)
                        }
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
            .defaultScrollAnchor(model.jobs.count > 1 ? .bottom : .top)
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: model.jobs.first?.id) { _, _ in reader.scrollTo("bottom", anchor: .bottom) }
        }
    }

    private func ticketCard(_ ticket: Ticket) -> some View {
        let tone = Desk.color(ticket.persona)
        return VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 0) {
                Rectangle()
                    .fill(tone)
                    .frame(width: 3)
                VStack(alignment: .leading, spacing: 4) {
                    Text("You")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                    Text(ticket.text.hasPrefix("/configure ") ? "Voice settings" : ticket.text)
                        .font(replyFont.weight(.medium))
                        .textSelection(.enabled)
                }
                .padding(.horizontal, 13)
                .padding(.vertical, 11)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(Desk.surface)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(Desk.cardBorder(), lineWidth: 1)
            }

            HStack(spacing: 8) {
                if ticket.isPending {
                    ProgressView().controlSize(.mini).tint(accent)
                } else {
                    Image(systemName: ticket.status == "completed" ? "checkmark" : ticket.status == "cancelled" ? "xmark.circle" : "exclamationmark.circle")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(ticket.status == "completed" ? accent : ticket.status == "cancelled" ? Color.secondary : Desk.warning)
                }
                let liveStatusText: String = {
                    if ticket.isPending, let step = model.stepText(for: ticket) { return step }
                    if ticket.status == "interrupted", let step = model.stepText(for: ticket) {
                        return "\(ticket.statusText) · \(step)"
                    }
                    return ticket.statusText
                }()
                Text(liveStatusText)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(ticket.status == "completed" || ticket.isPending ? accent : ticket.status == "cancelled" ? Color.secondary : Desk.warning)
                    .lineLimit(1)
                if ticket.hasAuditWarning {
                    Label("Partial result", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Desk.warning)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Desk.warning.opacity(0.16), in: Capsule())
                }
                Spacer()
                if ticket.isPending {
                    Button("Cancel") {
                        Task { await model.cancelJob(ticket.id) }
                    }
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Desk.danger)
                } else if ticket.status == "failed" || ticket.status == "interrupted" {
                    Button {
                        Task { await model.retryJob(ticket) }
                    } label: {
                        Label("Retry", systemImage: "arrow.clockwise")
                            .font(.caption.weight(.semibold))
                    }
                    .foregroundStyle(Desk.accent)
                }
            }

            if let answer = ticket.answer {
                MarkdownAnswer(text: answer, font: replyFont)
                if playingReply == ticket.id {
                    HStack(spacing: 10) {
                        Button { playReply(ticket) } label: {
                            Image(systemName: "stop.fill")
                                .font(.system(size: 11, weight: .bold))
                                .foregroundStyle(Desk.accentInk)
                                .frame(width: 28, height: 28)
                                .background(Desk.accent, in: Circle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Stop playback")

                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text("\(activeComputerTTS != nil ? (model.ttsEngine?.displayName ?? "PC voice") : "iPhone voice") · \(model.name(for: ticket.persona))")
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(.secondary)
                                Spacer()
                                Text(voice.synthesizing ? "Preparing…" : "Playing")
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(Desk.accent)
                            }
                            Capsule()
                                .fill(Desk.accent.opacity(voice.synthesizing ? 0.35 : 0.85))
                                .frame(height: 3)
                        }
                    }
                    .padding(.horizontal, 11)
                    .padding(.vertical, 9)
                    .tactileCard(radius: 13, highlight: Desk.accent.opacity(0.45))
                }
                HStack(spacing: 16) {
                    if playingReply != ticket.id {
                        Button { playReply(ticket) } label: {
                            Label("Listen", systemImage: "speaker.wave.2")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(Desk.accent)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(Desk.accentSoft, in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .frame(minHeight: 36)
                    }

                    Button {
                        UIPasteboard.general.string = answer
                        copiedTicketID = ticket.id
                        Task {
                            try? await Task.sleep(for: .seconds(1.8))
                            if copiedTicketID == ticket.id { copiedTicketID = nil }
                        }
                    } label: {
                        Label(copiedTicketID == ticket.id ? "Copied" : "Copy",
                              systemImage: copiedTicketID == ticket.id ? "checkmark" : "doc.on.doc")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .frame(minHeight: 36)

                    Spacer()
                }
            }
            if let error = ticket.error { Text(error).font(.footnote).foregroundStyle(.secondary) }
            if ticket.model != nil {
                Text(ticket.receiptText)
                    .font(.caption2.monospaced())
                    .foregroundStyle(.tertiary)
            }
            if let consumption = ticket.consumptionText {
                Text(consumption)
                    .font(.caption2.monospaced())
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Rectangle().fill(Desk.line).frame(height: 1) }
    }

    private func composer(inThread: Bool) -> some View {
        let canSend = !(model.sending || model.proposed != nil || (model.pending == nil && model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
        return VStack(alignment: .leading, spacing: 8) {
            if !inThread && composing {
                Button("Done") { composing = false }
                    .keyboardShortcut(.cancelAction)
                    .frame(minHeight: 40)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .accessibilityHint("Closes the keyboard and keeps your draft.")
            }
            if let hint = voice.error ?? model.message {
                Text(hint).font(.footnote).foregroundStyle(.secondary)
            }
            if model.turbo {
                Label("Turbo for one turn", systemImage: "bolt.fill").font(.caption).foregroundStyle(accent)
            }
            if inThread && (voice.listening || voice.transcribing) {
                HStack(spacing: 8) {
                    if voice.transcribing { ProgressView().controlSize(.mini).tint(accent) }
                    Text(voice.transcribing ? "Transcribing on your PC…" : "Listening…")
                        .font(.footnote.weight(.medium)).foregroundStyle(accent)
                    Spacer()
                    Button("Cancel") {
                        routeRecording = false
                        voice.stop()
                    }
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(.secondary)
                }
            }
            if inThread && model.active?.provider == .local {
                HStack(spacing: 8) {
                    Menu {
                        ForEach(LocalQualityProfile.allCases) { profile in
                            Button {
                                model.localProfile = profile
                            } label: {
                                if model.localProfile == profile {
                                    Label(profile.label, systemImage: "checkmark")
                                } else {
                                    Text(profile.label)
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "cpu")
                                .font(.system(size: 10, weight: .semibold))
                            Text("Local · \(model.localProfile.label)")
                                .font(.caption2.weight(.semibold))
                            Image(systemName: "chevron.down")
                                .font(.system(size: 8, weight: .semibold))
                        }
                        .foregroundStyle(Desk.accent)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(Desk.accentSoft, in: Capsule())
                        .overlay { Capsule().stroke(Desk.accent.opacity(0.32), lineWidth: 1) }
                    }
                    .accessibilityLabel("Local quality profile")
                    Spacer()
                }
            }
            if inThread && model.draft.hasPrefix("/") {
                Text(model.active?.provider == .local
                     ? "/buildapp-marketing <prompt>  ·  /rename  ·  /model"
                     : "/rename <title>  ·  /model  ·  /effort")
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField(inThread ? "Message or /…" : "Or type a request…", text: $model.draft, axis: .vertical)
                    .accessibilityLabel(inThread ? "Write a message or command" : "Type a request")
                    .lineLimit(1...4)
                    .focused($composing)
                    .padding(.horizontal, 13)
                    .padding(.vertical, 11)
                    .tactileCard(radius: 14)
                Button {
                    routeRecording = false
                    voice.stop()
                    voice.mute()
                    composing = false
                    if !inThread, let instruction = ParsedSpeech.routerGreeting(model.draft) {
                        receiveRouterGreeting(instruction, utterance: model.draft)
                    } else {
                        greetingLine = nil
                        Task { await model.resolveDraft(language: language, typed: inThread, open: openSpokenThread, report: speakReport) }
                    }
                } label: {
                    Image(systemName: model.pending == nil ? "arrow.up" : "arrow.clockwise")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(canSend ? Desk.accentInk : Color.secondary)
                        .frame(width: 44, height: 44)
                        .background(canSend ? Desk.accent : Desk.elevated,
                                    in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay {
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .stroke(canSend ? Color.clear : Desk.line, lineWidth: 1)
                        }
                }
                .buttonStyle(.plain)
                .accessibilityLabel(model.pending == nil ? "Send request" : "Retry the same request")
                .disabled(!canSend)
                if inThread { micButton(diameter: 44) }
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
}

struct ConnectionDiagnosticsSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var warming = false

    var body: some View {
        NavigationStack {
            List {
                if let result = model.diagnosticResult {
                    Section("Link to PC") {
                        diagnosticRow(
                            ok: result.linkOK,
                            title: result.linkTitle,
                            detail: result.linkDetail
                        )
                    }
                    .listRowBackground(Desk.surface)

                    if let report = result.report {
                        Section("WSL Gateway") {
                            diagnosticRow(
                                ok: report.gateway.ok,
                                title: "matt-local.service",
                                detail: "Uptime \(formatUptime(report.gateway.uptimeSeconds)) · \(report.gateway.activeJobs) active · \(report.gateway.sseClients) SSE · \(report.catalog.conversations) threads"
                            )
                        }
                        .listRowBackground(Desk.surface)

                        Section("PC Voice Engines") {
                            diagnosticRow(
                                ok: report.voice.stt.ok,
                                title: "STT · \(report.voice.stt.model ?? report.voice.stt.engine)",
                                detail: "\(report.voice.stt.engine)\(report.voice.stt.device.map { " (\($0.uppercased()))" } ?? "") · \(report.voice.stt.warm ? "Warm in memory" : "Cold (0 MiB VRAM)")"
                            )
                            diagnosticRow(
                                ok: report.voice.tts.ok,
                                title: "TTS · \(report.voice.tts.engine)",
                                detail: report.voice.tts.warm ? "Warm in memory" : "Cold (loads on first reply)"
                            )
                            if report.voice.stt.ok && (!report.voice.stt.warm || !report.voice.tts.warm) {
                                Button {
                                    guard !warming else { return }
                                    warming = true
                                    Task {
                                        await model.warmVoice()
                                        try? await Task.sleep(for: .seconds(2))
                                        await model.runDiagnostics()
                                        warming = false
                                    }
                                } label: {
                                    HStack {
                                        if warming { ProgressView().controlSize(.small).tint(Desk.accent) }
                                        Text(warming ? "Warming up STT & TTS…" : "Warm up PC voice now")
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(Desk.accent)
                                    }
                                }
                            }
                        }
                        .listRowBackground(Desk.surface)

                        Section("AI Providers & Quotas") {
                            ForEach(report.providers) { provider in
                                diagnosticRow(
                                    ok: provider.ok,
                                    warningOnly: provider.stale && provider.id == "gemini",
                                    title: provider.name,
                                    detail: provider.detail
                                )
                            }
                        }
                        .listRowBackground(Desk.surface)
                    }
                } else {
                    Section {
                        HStack(spacing: 10) {
                            ProgressView().tint(Desk.accent)
                            Text("Checking Tailscale, WSL gateway, voice engines and providers…")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 6)
                    }
                    .listRowBackground(Desk.surface)
                }

                Section {
                    Button {
                        Task { await model.runDiagnostics() }
                    } label: {
                        HStack {
                            if model.runningDiagnostics {
                                ProgressView().controlSize(.small).tint(Desk.accent)
                            }
                            Text(model.runningDiagnostics ? "Running check…" : "Run diagnostics again")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(Desk.accent)
                        }
                    }
                    .disabled(model.runningDiagnostics)
                }
                .listRowBackground(Desk.surface)
            }
            .scrollContentBackground(.hidden)
            .background(Desk.background)
            .navigationTitle("Diagnostics")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
            .task { await model.runDiagnostics() }
        }
        .tint(Desk.accent)
    }

    private func diagnosticRow(ok: Bool, warningOnly: Bool = false, title: String, detail: String) -> some View {
        let icon = ok ? "checkmark.circle.fill" : (warningOnly ? "exclamationmark.circle.fill" : "xmark.circle.fill")
        let tintColor: Color = ok ? Desk.accent : (warningOnly ? Desk.warning : Desk.danger)
        return HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon)
                .font(.body)
                .foregroundStyle(tintColor)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.subheadline.weight(.semibold))
                Text(detail).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }

    private func formatUptime(_ seconds: Int) -> String {
        if seconds < 60 { return "\(seconds)s" }
        let mins = seconds / 60
        if mins < 60 { return "\(mins)m" }
        let hours = mins / 60
        return "\(hours)h \(mins % 60)m"
    }
}
