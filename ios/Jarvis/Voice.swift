import AVFoundation
import Accelerate
import Speech
import SwiftUI
import UIKit

@MainActor final class Voice: NSObject, ObservableObject, AVSpeechSynthesizerDelegate {
    @Published var listening = false
    @Published private(set) var level: Float = 0
    @Published var transcript = ""
    @Published var error: String?
    private let engine = AVAudioEngine()
    private let speaker = AVSpeechSynthesizer()
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var tapInstalled = false
    private var generation = UUID()
    private var starting = false
    private var silence: Task<Void, Never>?
    private var finishing: Task<Void, Never>?
    private var spoken: (() -> Void)?
    private var activeUtterance: ObjectIdentifier?

    override init() {
        super.init()
        speaker.delegate = self
    }

    func start(aliases: [String], language: DictationLanguage) async {
        guard !listening, !starting else { return }
        starting = true
        defer { starting = false }
        error = nil
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language.rawValue)),
              recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else {
            error = "On-device dictation is unavailable for this language. You can type your request."
            return
        }
        let allowed: Bool = await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0 == .authorized) }
        }
        let microphone: Bool = await withCheckedContinuation { continuation in
            AVAudioApplication.requestRecordPermission { continuation.resume(returning: $0) }
        }
        guard allowed && microphone else {
            error = "Enable Microphone and Speech Recognition in Settings, or type your request."
            return
        }
        guard UIApplication.shared.applicationState == .active else { return }
        stop()
        self.recognizer = recognizer
        mute()
        transcript = ""
        let stamp = UUID()
        generation = stamp
        let capture = SFSpeechAudioBufferRecognitionRequest()
        capture.requiresOnDeviceRecognition = true
        capture.shouldReportPartialResults = true
        capture.contextualStrings = Persona.allCases.map { language.greeting + " " + $0.name }
            + aliases.filter { !$0.isEmpty }
        do {
            try AVAudioSession.sharedInstance().setCategory(.record, mode: .measurement)
            try AVAudioSession.sharedInstance().setActive(true)
            let node = engine.inputNode
            let format = node.outputFormat(forBus: 0)
            guard format.channelCount > 0 && format.sampleRate > 0 else {
                throw JarvisError(message: "The microphone is unavailable.")
            }
            node.installTap(onBus: 0, bufferSize: 2048, format: format) { [weak self] buffer, _ in
                capture.append(buffer)
                guard let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
                var rms: Float = 0
                vDSP_rmsqv(channel, 1, &rms, vDSP_Length(buffer.frameLength))
                let amplitude = min(1, max(0, (20 * log10(max(rms, 0.00001)) + 55) / 45))
                Task { @MainActor [weak self] in
                    guard let self, self.generation == stamp, self.listening else { return }
                    self.level = max(amplitude, self.level * 0.7)
                }
            }
            tapInstalled = true
            request = capture
            task = recognizer.recognitionTask(with: capture) { [weak self] result, problem in
                let latest = result?.bestTranscription.formattedString
                let final = result?.isFinal == true || problem != nil
                Task { @MainActor [weak self] in
                    guard let self, self.generation == stamp else { return }
                    if let latest, latest != self.transcript {
                        self.transcript = latest
                        self.armSilence(stamp)
                    }
                    if final {
                        if problem != nil && self.finishing == nil {
                            self.error = "Could not transcribe that. Try again or type your request."
                        }
                        self.stop()
                    }
                }
            }
            engine.prepare()
            try engine.start()
            listening = true
        } catch {
            stop()
            self.error = "Could not open the microphone. You can type your request."
        }
    }

    private func armSilence(_ stamp: UUID) {
        guard !transcript.isEmpty, finishing == nil else { return }
        silence?.cancel()
        silence = Task {
            do { try await Task.sleep(for: .seconds(2.4)) } catch { return }
            if generation == stamp { finish() }
        }
    }

    func finish() {
        guard listening, finishing == nil else { return }
        silence?.cancel()
        stopAudio()
        request?.endAudio()
        let stamp = generation
        finishing = Task {
            do { try await Task.sleep(for: .seconds(0.7)) } catch { return }
            if generation == stamp { stop() }
        }
    }

    private func stopAudio() {
        engine.stop()
        if tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
    }

    func stop() {
        generation = UUID()
        silence?.cancel()
        silence = nil
        finishing?.cancel()
        finishing = nil
        stopAudio()
        request?.endAudio()
        request = nil
        task?.cancel()
        task = nil
        recognizer = nil
        listening = false
        level = 0
        try? AVAudioSession.sharedInstance().setActive(false, options: [.notifyOthersOnDeactivation])
    }

    func speak(_ text: String, as persona: Persona, voiceID: String, language: DictationLanguage,
               completion: (() -> Void)? = nil) {
        stop()
        mute()
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        let utterance = AVSpeechUtterance(string: String(text.prefix(2200)))
        let voices = AVSpeechSynthesisVoice.speechVoices().filter { $0.language == language.rawValue }
            .sorted { $0.identifier < $1.identifier }
        let position = Persona.allCases.firstIndex(of: persona) ?? 0
        let defaultVoice = voices.isEmpty ? nil : voices[position % voices.count]
        let requestedVoice = AVSpeechSynthesisVoice(identifier: voiceID)
        utterance.voice = requestedVoice?.language.hasPrefix(language.code + "-") == true
            ? requestedVoice : defaultVoice ?? AVSpeechSynthesisVoice(language: language.rawValue)
        utterance.rate = persona.rate
        utterance.pitchMultiplier = [Float(0.88), 1.06, 0.81, 1.14][position]
        spoken = completion
        activeUtterance = ObjectIdentifier(utterance)
        speaker.speak(utterance)
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        let identifier = ObjectIdentifier(utterance)
        Task { @MainActor [weak self] in
            guard let self, self.activeUtterance == identifier else { return }
            let callback = self.spoken
            self.activeUtterance = nil
            self.spoken = nil
            callback?()
        }
    }

    func mute() {
        spoken = nil
        activeUtterance = nil
        speaker.stopSpeaking(at: .immediate)
    }
}
