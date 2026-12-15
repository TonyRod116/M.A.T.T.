import AVFoundation
import SwiftUI
import VisionKit

struct PairScanner: UIViewControllerRepresentable {
    let found: (String) -> Void
    let unavailable: () -> Void

    @MainActor final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let parent: PairScanner
        var delivered = false
        init(_ parent: PairScanner) { self.parent = parent }
        func dataScanner(_ scanner: DataScannerViewController, didAdd items: [RecognizedItem], allItems: [RecognizedItem]) {
            guard !delivered else { return }
            for case let .barcode(barcode) in items {
                if let text = barcode.payloadStringValue {
                    delivered = true
                    scanner.stopScanning()
                    parent.found(text)
                    return
                }
            }
        }
        func dataScanner(_ scanner: DataScannerViewController, becameUnavailableWithError error: DataScannerViewController.ScanningUnavailable) {
            parent.unavailable()
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
                                                qualityLevel: .balanced, recognizesMultipleItems: false)
        scanner.delegate = context.coordinator
        DispatchQueue.main.async {
            do { try scanner.startScanning() } catch { unavailable() }
        }
        return scanner
    }
    func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {}
    static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
        scanner.delegate = nil
        scanner.stopScanning()
    }
}

struct Settings: View {
    @ObservedObject var model: AppModel
    @Binding var announce: Bool
    @Binding var pushEnabled: Bool
    let pushMessage: String?
    @Binding var jarvisVoice: String
    @Binding var robertoVoice: String
    @Binding var tradingVoice: String
    @Binding var ratoVoice: String
    @Binding var language: DictationLanguage
    @Binding var computerDictation: Bool
    @Binding var computerTTS: Bool
    @Binding var voiceInterrupt: Bool
    @Binding var continuousVoice: Bool
    @Binding var confirmBeforeSend: Bool
    @Binding var replyTextSize: ReplyTextSize
    let previewVoice: (Persona, String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var token = ""
    @State private var alias = ""
    @State private var names: [String: String] = [:]
    @State private var saving = false
    @State private var connectionError: String?
    @State private var namesError: String?
    @State private var namesSaved = false
    @State private var aliasError: String?
    @State private var aliasSaved = false
    @State private var showCode = false
    @State private var manual = false
    @State private var scanning = false
    @State private var scanned: String?

    private func connect(_ qr: String? = nil) async {
        guard !saving else { return }
        saving = true
        connectionError = nil
        defer { saving = false }
        do {
            if let qr {
                let link = try PairingLink(qr)
                if model.pending != nil, let old = model.connection, old.url != link.url {
                    throw JarvisError(message: "Check the pending request before switching computers.")
                }
                let credentials = try await JarvisClient.redeem(link)
                address = credentials.url.absoluteString
                token = credentials.token
            }
            try await model.saveConnection(address: address, token: token, newAlias: alias)
            await model.refresh()
            dismiss()
        } catch is URLError {
            connectionError = "Couldn’t reach the computer. Check Tailscale on both devices and make sure the computer is awake."
        } catch {
            connectionError = error.localizedDescription
        }
    }

    private var pcEngineCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                HStack(spacing: 7) {
                    Circle()
                        .fill(model.connected ? Desk.accent : Desk.warning)
                        .frame(width: 7, height: 7)
                        .shadow(color: (model.connected ? Desk.accent : Desk.warning).opacity(0.6), radius: 3)
                    Text(model.connection?.url.host ?? "Paired PC · Tailscale")
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(1)
                }
                Spacer()
                Text(model.connected ? "ONLINE" : "OFFLINE")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(model.connected ? Desk.accent : Desk.warning)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background((model.connected ? Desk.accent : Desk.warning).opacity(0.14),
                                in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            }
            HStack(spacing: 8) {
                engineSpecTile(
                    label: "DICTATION (STT)",
                    value: model.sttEngine?.available == true
                        ? [model.sttEngine?.displayName, model.sttEngine?.device?.uppercased()].compactMap { $0 }.joined(separator: " · ")
                        : "iPhone on-device"
                )
                engineSpecTile(
                    label: "REPLY VOICE (TTS)",
                    value: model.ttsAvailable
                        ? (model.ttsEngine?.displayName ?? "Local PC")
                        : "iPhone voices"
                )
            }
        }
        .padding(14)
        .background(
            LinearGradient(colors: [Desk.accent.opacity(0.10), Desk.surface],
                           startPoint: .topLeading, endPoint: .bottomTrailing),
            in: RoundedRectangle(cornerRadius: 16, style: .continuous)
        )
        .overlay {
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Desk.cardBorder(highlight: Desk.accent.opacity(0.32)), lineWidth: 1)
        }
    }

    private func engineSpecTile(label: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label)
                .font(.system(size: 9.5, weight: .bold, design: .monospaced))
                .foregroundStyle(.secondary)
            Text(value)
                .font(.caption.weight(.medium))
                .foregroundStyle(.primary)
                .lineLimit(1)
                .minimumScaleFactor(0.85)
        }
        .padding(.horizontal, 9)
        .padding(.vertical, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Desk.codeWell.opacity(0.75), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay { RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(Desk.line, lineWidth: 1) }
    }

    var body: some View {
        NavigationStack {
            Form {
                if model.connection != nil {
                    Section {
                        pcEngineCard
                            .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
                            .listRowBackground(Color.clear)
                    }
                }
                Section("Private computer") {
                    Button {
                        connectionError = nil
                        Task {
                            guard DataScannerViewController.isSupported,
                                  await AVCaptureDevice.requestAccess(for: .video),
                                  DataScannerViewController.isAvailable else {
                                connectionError = "Camera unavailable. Scan with the iPhone Camera app, or enter details below."
                                manual = true
                                return
                            }
                            scanning = true
                        }
                    } label: { Label(saving ? "Connecting…" : "Scan computer QR", systemImage: "qrcode.viewfinder") }
                    .disabled(saving)
                    Text("Open Pair M.A.T.T. on the computer to display its QR.").font(.footnote).foregroundStyle(.secondary)
                    DisclosureGroup("Enter details manually", isExpanded: $manual) {
                        TextField("Tailscale HTTPS address", text: $address)
                            .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                        HStack {
                            Group {
                                if showCode { TextField("Computer pairing code", text: $token) }
                                else { SecureField("Computer pairing code", text: $token) }
                            }
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            Button { showCode.toggle() } label: {
                                Image(systemName: showCode ? "eye.slash" : "eye").frame(minWidth: 44, minHeight: 44)
                            }.buttonStyle(.borderless).accessibilityLabel(showCode ? "Hide pairing code" : "Show pairing code")
                        }
                        Button(saving ? "Connecting…" : "Check and save") { Task { await connect() } }
                            .disabled(saving || address.isEmpty || token.isEmpty)
                    }
                    if let connectionError { Text(connectionError).font(.footnote).foregroundStyle(Desk.danger) }
                }
                .listRowBackground(Desk.surface)

                Section("Notifications") {
                    Toggle("Notify for every request", isOn: $pushEnabled)
                    if let pushMessage { Text(pushMessage).font(.footnote).foregroundStyle(.secondary) }
                    Text("Say “notify me” to follow one request. Tap an alert to open its thread.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                .listRowBackground(Desk.surface)

                Section("Voice") {
                    Picker("Dictation", selection: $computerDictation) {
                        Text("iPhone").tag(false)
                        Text("Automatic on PC").tag(true)
                    }
                    if computerDictation {
                        let detail = model.sttEngine?.summary ?? "Whisper"
                        Text(model.whisperAvailable
                             ? "Active on PC: \(detail). Detects English or Spanish automatically."
                             : "PC speech recognition is unavailable. Run scripts/install-voice.sh on your PC or choose iPhone dictation.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    Picker("Reply voice", selection: $computerTTS) {
                        Text("iPhone (Apple voices)").tag(false)
                        Text("Local voice on PC").tag(true)
                    }
                    if computerTTS {
                        let ttsName = model.ttsEngine?.displayName ?? "PC TTS"
                        Text(model.ttsAvailable
                             ? "Active on PC: \(ttsName) (sentence-pipelined), with automatic iPhone fallback."
                             : "No local PC voice engine detected yet. Run python3 -m gateway.setup_wizard on your PC; M.A.T.T. falls back to iPhone voices.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    Picker(computerDictation ? "Voice preview language" : "Dictation language", selection: $language) {
                        ForEach(DictationLanguage.allCases) { language in
                            Text(language.name).tag(language)
                        }
                    }
                    Toggle("Interrupt by speaking", isOn: $voiceInterrupt)
                    Text("Start speaking while M.A.T.T. reads a reply to silence it and listen immediately.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Toggle("Continuous J.A.R.V.I.S. conversation", isOn: $continuousVoice)
                    Text("Re-open the microphone automatically after opening a thread or reading a short reply. Say “gracias” or pause to stop.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Toggle("Confirm before sending", isOn: $confirmBeforeSend)
                    Text(confirmBeforeSend
                         ? "Wait for your tap before sending a voice-routed request."
                         : "Send automatically after a short visual countdown unless you cancel or switch thread.")
                        .font(.footnote).foregroundStyle(.secondary)
                    voicePicker(.jarvis, voice: $jarvisVoice)
                    voicePicker(.roberto, voice: $robertoVoice)
                    voicePicker(.trading, voice: $tradingVoice)
                    voicePicker(.rato, voice: $ratoVoice)
                }
                .listRowBackground(Desk.surface)

                Section {
                    Picker("Reply playback", selection: $announce) {
                        Text("Tap to listen").tag(false)
                        Text("Auto in open conversation").tag(true)
                    }
                    Picker("Reply text size", selection: $replyTextSize) {
                        ForEach(ReplyTextSize.allCases) { size in Text(size.rawValue).tag(size) }
                    }
                } header: {
                    Text("Replies")
                } footer: {
                    Text("I read new replies in the open thread. One at a time.")
                }
                .listRowBackground(Desk.surface)

                Section("Assistant names") {
                    ForEach(Persona.allCases) { persona in
                        TextField(persona.name, text: Binding(
                            get: { names[persona.rawValue] ?? "" },
                            set: { names[persona.rawValue] = $0; namesSaved = false; namesError = nil }
                        ))
                        .accessibilityLabel("Name for \(persona.project)")
                    }
                    HStack {
                        Button("Save names") {
                            do {
                                try model.saveNames(names)
                                namesError = nil
                                namesSaved = true
                            } catch {
                                namesSaved = false
                                namesError = error.localizedDescription
                            }
                        }
                        Spacer()
                        if namesSaved {
                            Label("Saved", systemImage: "checkmark.circle.fill")
                                .font(.caption).foregroundStyle(Desk.accent)
                        }
                    }
                    if let namesError { Text(namesError).font(.footnote).foregroundStyle(Desk.danger) }
                }
                .listRowBackground(Desk.surface)

                Section("Private trigger phrase") {
                    SecureField("Your Turbo phrase", text: Binding(
                        get: { alias },
                        set: { alias = $0; aliasSaved = false; aliasError = nil }
                    ))
                    Text("Say this as your last sentence to request Turbo for one turn.")
                        .font(.footnote).foregroundStyle(.secondary)
                    HStack {
                        Button("Save phrase") {
                            do {
                                try PrivateStorage.save("alias", Data(alias.utf8))
                                model.alias = alias
                                aliasError = nil
                                aliasSaved = true
                            } catch {
                                aliasSaved = false
                                aliasError = error.localizedDescription
                            }
                        }
                        Spacer()
                        if aliasSaved {
                            Label("Saved", systemImage: "checkmark.circle.fill")
                                .font(.caption).foregroundStyle(Desk.accent)
                        }
                    }
                    if let aliasError { Text(aliasError).font(.footnote).foregroundStyle(Desk.danger) }
                }
                .listRowBackground(Desk.surface)
            }
            .scrollContentBackground(.hidden)
            .background(Desk.background)
            .navigationTitle("Settings")
            .sheet(isPresented: $scanning, onDismiss: {
                if let qr = scanned { scanned = nil; Task { await connect(qr) } }
            }) {
                NavigationStack {
                    PairScanner(found: { scanned = $0; scanning = false }, unavailable: {
                        scanning = false
                        connectionError = "The camera stopped. Try again or enter the details manually."
                    })
                    .navigationTitle("Scan computer QR").navigationBarTitleDisplayMode(.inline)
                    .toolbar { Button("Cancel") { scanning = false } }
                }
                .tint(Desk.accent)
            }
            .toolbar { Button("Done") { dismiss() } }
            .onAppear {
                address = model.connection?.url.absoluteString ?? ""
                token = model.connection?.token ?? ""
                alias = model.alias
                names = model.names
            }
        }
        .tint(Desk.accent)
    }

    private func voicePicker(_ persona: Persona, voice: Binding<String>) -> some View {
        HStack {
            Picker(model.name(for: persona), selection: voice) {
                Text("Default").tag("")
                ForEach(AVSpeechSynthesisVoice.speechVoices().filter { $0.language.hasPrefix(language.code + "-") }, id: \.identifier) { item in
                    Text("\(item.name) · \(item.language)").tag(item.identifier)
                }
            }
            Button { previewVoice(persona, voice.wrappedValue) } label: {
                Image(systemName: "speaker.wave.2").frame(width: 44, height: 44)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Preview voice for " + model.name(for: persona))
        }
    }
}

struct AboutMatt: View {
    @Environment(\.dismiss) private var dismiss
    let connectionStatus: String
    let sttSummary: String
    let ttsSummary: String

    private func bundleValue(_ key: String) -> String {
        Bundle.main.object(forInfoDictionaryKey: key) as? String ?? "—"
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Much Above Typical Tech")
                        .font(.title2.weight(.semibold))
                        .padding(.vertical, 4)
                }
                .listRowBackground(Desk.surface)
                Section {
                    LabeledContent("Version", value: bundleValue("CFBundleShortVersionString"))
                    LabeledContent("Build", value: bundleValue("CFBundleVersion"))
                    LabeledContent("Connection", value: connectionStatus)
                    LabeledContent("PC Dictation", value: sttSummary)
                    LabeledContent("PC Voice", value: ttsSummary)
                }
                .listRowBackground(Desk.surface)
            }
            .scrollContentBackground(.hidden)
            .background(Desk.background)
            .navigationTitle("About M.A.T.T.")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
        .tint(Desk.accent)
        .presentationDetents([.medium, .large])
    }
}

struct VoiceCommandsSheet: View {
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("Zero-quota & instant local brain") {
                    commandRow("“¿Qué tengo corriendo?” / “What is running?”", "Checks active jobs & unread replies locally.")
                    commandRow("“¿Cuánta VRAM queda?” / “¿Cómo va DeepSeek?”", "Reads live RTX 5070 Ti VRAM and local download status.")
                    commandRow("“Recuerda que prefiero…” / “¿Qué recuerdas de mí?”", "Saves or reads persistent M.A.T.T. memory notes.")
                    commandRow("“Crea un anuncio vertical para BuildApp”", "Launches Local Studio Cine + /buildapp-marketing at 0 cloud quota.")
                }
                .listRowBackground(Desk.surface)
                Section("Workspaces & navigation") {
                    commandRow("“Hola BuildApp” / “Hola Trading” / “Hola RaS”", "Browse conversations for that workspace (legacy names still work).")
                    commandRow("“Pick up where we left off in AMT 2”", "Opens that thread without sending a turn.")
                    commandRow("“Notify me when AMT 2 is done”", "Sends an Apple push alert on completion.")
                }
                .listRowBackground(Desk.surface)
                Section("New threads & model controls") {
                    commandRow("“Start a new conversation with Claude Opus 5.5 High”", "Opens an empty thread with those defaults.")
                    commandRow("“Switch model to Astra 6.2 high effort”", "Changes model/effort inside the open thread.")
                    commandRow("“Reset settings” / “Vuelve a automático”", "Clears overrides on the open thread.")
                }
                .listRowBackground(Desk.surface)
                Section("Slash commands inside a thread") {
                    commandRow("/rename <title>", "Renames the thread in M.A.T.T. (and Codex).")
                    commandRow("/model [model-id]", "Inspects last model or sets specialist / model override.")
                    commandRow("/effort <low|medium|high|xhigh|auto>", "Sets reasoning effort override for cloud threads.")
                    commandRow("/<skill> <prompt>", "Runs a synced guide (e.g. /buildapp-marketing) inside Local AI threads.")
                }
                .listRowBackground(Desk.surface)
            }
            .scrollContentBackground(.hidden)
            .background(Desk.background)
            .navigationTitle("Voice & Shortcuts")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
        .tint(Desk.accent)
        .presentationDetents([.medium, .large])
    }

    private func commandRow(_ phrase: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(phrase).font(.subheadline.weight(.medium))
            Text(detail).font(.caption).foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}
