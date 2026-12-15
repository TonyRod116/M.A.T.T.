import AVFoundation
import Accelerate
import Speech
import SwiftUI
import UIKit

/// Lock-guarded live audio meter read directly inside Canvas at 60/120 fps (0 SwiftUI view re-renders).
final class LiveAudioMeter: @unchecked Sendable {
    struct Snapshot {
        let level: CGFloat
        let b0: CGFloat
        let b1: CGFloat
        let b2: CGFloat
        let b3: CGFloat
        let b4: CGFloat
    }

    private let lock = NSLock()
    private var _level: Float = 0
    private var _bands: [Float] = [0, 0, 0, 0, 0]
    private var _noiseFloor: Float = -54
    private var _peakAbove: Float = 14
    private var _lastUpdate: CFAbsoluteTime = 0
    private var _preview = false

    /// Ingest a live Float32 mono audio tap (~10ms) and return average dB for silence detection.
    @discardableResult
    func ingest(samples: UnsafePointer<Float>, count: Int, sampleRate: Double) -> Float {
        guard count > 0, sampleRate > 0 else { return -80 }
        var rms: Float = 0
        var peak: Float = 0
        vDSP_rmsqv(samples, 1, &rms, vDSP_Length(count))
        vDSP_maxmgv(samples, 1, &peak, vDSP_Length(count))
        let avgDB = 20 * log10(max(rms, 0.00001))
        let peakDB = 20 * log10(max(peak, 0.00001))
        let instant = avgDB * 0.25 + peakDB * 0.75

        // Compute 5 real-time voice frequency bands via fast Goertzel (180, 420, 950, 2100, 4200 Hz).
        let n = min(count, 256)
        let freqs: [Double] = [180, 420, 950, 2100, 4200]
        var rawBands: [Float] = [0, 0, 0, 0, 0]
        var maxBand: Float = 0.0001
        for i in 0..<5 {
            let omega = 2.0 * Double.pi * freqs[i] / sampleRate
            let coeff = Float(2.0 * cos(omega))
            var s0: Float = 0
            var s1: Float = 0
            var s2: Float = 0
            for j in 0..<n {
                s0 = samples[j] + coeff * s1 - s2
                s2 = s1
                s1 = s0
            }
            let power = max(0, s1 * s1 + s2 * s2 - coeff * s1 * s2)
            let mag = sqrtf(power) / Float(n)
            rawBands[i] = mag
            if mag > maxBand { maxBand = mag }
        }

        lock.lock()
        _preview = false
        if instant < _noiseFloor {
            _noiseFloor = instant
        } else if instant < _noiseFloor + 6 {
            _noiseFloor = _noiseFloor * 0.96 + instant * 0.04
        }
        let above = max(0, instant - (_noiseFloor + 3.0))
        _peakAbove = max(above, max(10, _peakAbove * 0.992))
        let norm = min(1, above / _peakAbove)
        let visual = powf(norm, 0.62)

        // Instant attack (0ms lag), crisp release (~80ms snap back to flat).
        if visual >= _level {
            _level = visual
        } else {
            _level = max(visual, _level * 0.56)
        }
        for i in 0..<5 {
            let rel = min(1, (rawBands[i] / maxBand) * 0.85 + 0.15)
            let target = min(1, visual * rel * 1.15)
            if target >= _bands[i] {
                _bands[i] = target
            } else {
                _bands[i] = max(target, _bands[i] * 0.52)
            }
        }
        _lastUpdate = CFAbsoluteTimeGetCurrent()
        lock.unlock()
        return avgDB
    }

    func snapshot() -> Snapshot {
        lock.lock()
        let lvl = _level
        let bands = _bands
        let last = _lastUpdate
        let preview = _preview
        lock.unlock()
        if preview {
            return Snapshot(
                level: CGFloat(lvl),
                b0: CGFloat(bands[0]), b1: CGFloat(bands[1]),
                b2: CGFloat(bands[2]), b3: CGFloat(bands[3]), b4: CGFloat(bands[4])
            )
        }
        let age = max(0, CFAbsoluteTimeGetCurrent() - last)
        let decay: CGFloat = age > 0.03 ? CGFloat(exp(-age * 16.0)) : 1.0
        return Snapshot(
            level: CGFloat(lvl) * decay,
            b0: CGFloat(bands[0]) * decay,
            b1: CGFloat(bands[1]) * decay,
            b2: CGFloat(bands[2]) * decay,
            b3: CGFloat(bands[3]) * decay,
            b4: CGFloat(bands[4]) * decay
        )
    }

    func reset() {
        lock.lock()
        _level = 0
        _bands = [0, 0, 0, 0, 0]
        _noiseFloor = -54
        _peakAbove = 14
        _lastUpdate = 0
        _preview = false
        lock.unlock()
    }

    #if DEBUG
    func setPreview(_ value: Float) {
        lock.lock()
        _preview = true
        _level = value
        _bands = [value, value * 0.88, value * 0.74, value * 0.58, value * 0.42]
        _lastUpdate = CFAbsoluteTimeGetCurrent()
        lock.unlock()
    }
    #endif
}

/// Thread-safe non-isolated PCM capture buffer + pause detector for AVAudioEngine taps.
final class AudioCaptureBuffer: @unchecked Sendable {
    private let lock = NSLock()
    private var pcm: [Float] = []
    private var sampleRate: Double = 48_000
    private var startTime: CFAbsoluteTime = 0
    private var pause = ComputerSpeechPause()

    func begin(sampleRate: Double) {
        lock.lock()
        pcm.removeAll(keepingCapacity: true)
        self.sampleRate = sampleRate
        startTime = CFAbsoluteTimeGetCurrent()
        pause = ComputerSpeechPause()
        lock.unlock()
    }

    func append(samples: UnsafePointer<Float>, count: Int, avgDB: Float,
                maxSamples: Int, idleSilent: Bool, maxIdleWait: TimeInterval) -> (hitLimit: Bool, pause: ComputerSpeechPause.State, idleExpired: Bool) {
        lock.lock()
        let remaining = max(0, maxSamples - pcm.count)
        if remaining > 0 {
            let take = min(count, remaining)
            pcm.append(contentsOf: UnsafeBufferPointer(start: samples, count: take))
        }
        let hitLimit = pcm.count >= maxSamples
        let elapsed = CFAbsoluteTimeGetCurrent() - startTime
        let state = pause.update(power: avgDB, time: elapsed)
        let idleExpired = idleSilent && !pause.hasSpoken && elapsed >= maxIdleWait
        lock.unlock()
        return (hitLimit, state, idleExpired)
    }

    func take() -> (samples: [Float], sampleRate: Double) {
        lock.lock()
        let out = pcm
        let rate = sampleRate
        pcm.removeAll(keepingCapacity: false)
        lock.unlock()
        return (out, rate)
    }

    func clear() {
        lock.lock()
        pcm.removeAll(keepingCapacity: false)
        lock.unlock()
    }
}

private enum PCMWave {
    static let listenChimeWAV = makeChimeWAV(f1: 523.25, f2: 659.25, duration: 0.075, volume: 0.14)
    static let confirmChimeWAV = makeChimeWAV(f1: 659.25, f2: 880.0, duration: 0.080, volume: 0.14)

    static func encodePCM16WAV(samples: [Float], sourceRate: Double) -> Data {
        let targetRate: Double = 16_000
        let outputCount: Int
        if samples.isEmpty || sourceRate <= 0 {
            outputCount = 0
        } else {
            outputCount = max(1, Int(Double(samples.count) * targetRate / sourceRate))
        }
        var pcm = Data(capacity: 44 + outputCount * 2)
        let dataSize = UInt32(outputCount * 2)
        let riffSize = UInt32(36) &+ dataSize

        func appendLE<T: FixedWidthInteger>(_ value: T) {
            var le = value.littleEndian
            withUnsafeBytes(of: &le) { pcm.append(contentsOf: $0) }
        }

        pcm.append(contentsOf: [0x52, 0x49, 0x46, 0x46] as [UInt8]) // "RIFF"
        appendLE(riffSize)
        pcm.append(contentsOf: [0x57, 0x41, 0x56, 0x45] as [UInt8]) // "WAVE"
        pcm.append(contentsOf: [0x66, 0x6d, 0x74, 0x20] as [UInt8]) // "fmt "
        appendLE(UInt32(16))
        appendLE(UInt16(1))
        appendLE(UInt16(1))
        appendLE(UInt32(16_000))
        appendLE(UInt32(32_000))
        appendLE(UInt16(2))
        appendLE(UInt16(16))
        pcm.append(contentsOf: [0x64, 0x61, 0x74, 0x61] as [UInt8]) // "data"
        appendLE(dataSize)

        if outputCount > 0 {
            var outSamples = [Int16](repeating: 0, count: outputCount)
            let ratio = sourceRate / targetRate
            let lastIdx = samples.count - 1
            for i in 0..<outputCount {
                let pos = Double(i) * ratio
                let low = min(lastIdx, Int(pos))
                let high = min(lastIdx, low + 1)
                let frac = Float(pos - Double(low))
                let value = samples[low] + (samples[high] - samples[low]) * frac
                let clamped = max(-1.0, min(1.0, value))
                outSamples[i] = Int16(clamped * 32767.0).littleEndian
            }
            outSamples.withUnsafeBytes { pcm.append(contentsOf: $0) }
        }
        return pcm
    }

    static func makeChimeWAV(f1: Double, f2: Double, duration: Double, volume: Double) -> Data {
        let rate: Double = 24_000
        let count = Int(rate * duration)
        var samples: [Float] = []
        samples.reserveCapacity(count)
        for i in 0..<count {
            let t = Double(i) / rate
            let u = t / duration
            let freq = u < 0.45 ? f1 : f2
            let env = sin(Double.pi * u) * (1.0 - 0.35 * u)
            let wave = sin(2.0 * Double.pi * freq * t) * 0.75 + sin(4.0 * Double.pi * freq * t) * 0.25
            samples.append(Float(wave * env * volume))
        }
        return encodePCM16WAV(samples: samples, sourceRate: rate)
    }
}

@MainActor final class Voice: NSObject, ObservableObject, AVSpeechSynthesizerDelegate, AVAudioPlayerDelegate {
    enum Chime { case listen, confirm }

    @Published var listening = false
    @Published var transcript = ""
    @Published var error: String?
    @Published private(set) var transcribing = false
    @Published private(set) var synthesizing = false
    let liveMeter = LiveAudioMeter()
    private(set) var detectedLanguage: DictationLanguage?

    private let engine = AVAudioEngine()
    private let speaker = AVSpeechSynthesizer()
    private var audioPlayer: AVAudioPlayer?
    private var chimePlayer: AVAudioPlayer?
    private var speakTask: Task<Void, Never>?
    private var prefetchTask: Task<Data?, Never>?
    private var speakQueue: [String] = []
    private var speakClient: JarvisClient?
    private var speakPersona: Persona = .jarvis
    private var speakVoiceID: String = ""
    private var speakLanguage: DictationLanguage = .spanish
    private var speakGeneration = UUID()
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var tapInstalled = false
    private var generation = UUID()
    private var starting = false
    private var silentIdle = false
    private var silence: Task<Void, Never>?
    private var finishing: Task<Void, Never>?
    private var computer: JarvisClient?
    private let captureBuffer = AudioCaptureBuffer()
    private var spoken: (() -> Void)?
    private var activeUtterance: ObjectIdentifier?
    private var bargeEngine: AVAudioEngine?
    private var bargeTapInstalled = false
    private var bargeInEnabled = false
    private var bargeInHandler: (() -> Void)?

    override init() {
        super.init()
        speaker.delegate = self
    }

    #if DEBUG
    func previewListening() {
        liveMeter.setPreview(0.86)
        listening = true
    }
    #endif

    func playChime(_ kind: Chime) {
        let wav = kind == .listen ? PCMWave.listenChimeWAV : PCMWave.confirmChimeWAV
        guard !wav.isEmpty else { return }
        if !listening && !speaking {
            try? AVAudioSession.sharedInstance().setCategory(.ambient, options: [.mixWithOthers])
            try? AVAudioSession.sharedInstance().setActive(true)
        }
        if let player = try? AVAudioPlayer(data: wav) {
            player.volume = 0.75
            chimePlayer = player
            player.play()
        }
    }

    func start(aliases: [String], language: DictationLanguage, computer: JarvisClient? = nil,
               silentIdle: Bool = false) async {
        guard !listening, !starting else { return }
        starting = true
        defer { starting = false }
        let intent = generation
        error = nil
        detectedLanguage = nil
        self.silentIdle = silentIdle
        if let computer {
            guard await microphoneAllowed(), intent == generation else { return }
            guard UIApplication.shared.applicationState == .active else { return }
            startComputer(computer)
            return
        }
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language.rawValue)),
              recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else {
            error = "On-device dictation is unavailable for this language. You can type your request."
            return
        }
        let allowed: Bool = await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0 == .authorized) }
        }
        guard allowed else {
            error = "Enable Microphone and Speech Recognition in Settings, or type your request."
            return
        }
        guard await microphoneAllowed() else { return }
        guard UIApplication.shared.applicationState == .active, intent == generation else { return }
        stop()
        self.silentIdle = silentIdle
        self.recognizer = recognizer
        mute()
        transcript = ""
        let stamp = UUID()
        generation = stamp
        let capture = SFSpeechAudioBufferRecognitionRequest()
        capture.requiresOnDeviceRecognition = true
        capture.shouldReportPartialResults = true
        let vocabulary = ["MATT", "Codex", "Claude", "Antigravity", "BuildApp"]
            + Persona.allCases.flatMap(\.recognitionNames) + aliases
        var seen = Set<String>()
        capture.contextualStrings = Array(vocabulary.filter { !$0.isEmpty && seen.insert($0).inserted }.prefix(100))
        do {
            try AVAudioSession.sharedInstance().setCategory(.record, mode: .measurement)
            try AVAudioSession.sharedInstance().setActive(true)
            let node = engine.inputNode
            let format = node.outputFormat(forBus: 0)
            guard format.channelCount > 0 && format.sampleRate > 0 else {
                throw JarvisError(message: "The microphone is unavailable.")
            }
            liveMeter.reset()
            let meterRef = liveMeter
            node.installTap(onBus: 0, bufferSize: 512, format: format) { buffer, _ in
                capture.append(buffer)
                guard let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
                meterRef.ingest(samples: UnsafePointer(channel), count: Int(buffer.frameLength), sampleRate: format.sampleRate)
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
                        if problem != nil && self.finishing == nil && !self.silentIdle {
                            self.error = "Could not transcribe that. Try again or type your request."
                        }
                        self.stop()
                    }
                }
            }
            engine.prepare()
            try engine.start()
            UIApplication.shared.isIdleTimerDisabled = true
            listening = true
            if silentIdle {
                silence = Task {
                    do { try await Task.sleep(for: .seconds(6.5)) } catch { return }
                    if generation == stamp && transcript.isEmpty { stop() }
                }
            }
        } catch {
            stop()
            self.error = "Could not open the microphone. You can type your request."
        }
    }

    private func microphoneAllowed() async -> Bool {
        let allowed: Bool = await withCheckedContinuation { continuation in
            AVAudioApplication.requestRecordPermission { continuation.resume(returning: $0) }
        }
        if !allowed { error = "Enable Microphone in Settings, or type your request." }
        return allowed
    }

    private func startComputer(_ client: JarvisClient) {
        let idleSilent = silentIdle
        stop()
        silentIdle = idleSilent
        mute()
        transcript = ""
        let stamp = UUID()
        generation = stamp
        do {
            try AVAudioSession.sharedInstance().setCategory(.record, mode: .measurement)
            try AVAudioSession.sharedInstance().setActive(true)
            let node = engine.inputNode
            let format = node.outputFormat(forBus: 0)
            guard format.channelCount > 0 && format.sampleRate > 0 else {
                throw JarvisError(message: "The microphone is unavailable.")
            }
            liveMeter.reset()
            captureBuffer.begin(sampleRate: format.sampleRate)

            let maxSamples = Int(format.sampleRate * 29.5)
            let meterRef = liveMeter
            let captureRef = captureBuffer
            let maxIdleWait: TimeInterval = idleSilent ? 6.5 : 9.0
            node.installTap(onBus: 0, bufferSize: 512, format: format) { [weak self] buffer, _ in
                guard let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
                let count = Int(buffer.frameLength)
                let samples = UnsafePointer(channel)
                let avgDB = meterRef.ingest(samples: samples, count: count, sampleRate: format.sampleRate)
                let status = captureRef.append(
                    samples: samples, count: count, avgDB: avgDB,
                    maxSamples: maxSamples, idleSilent: idleSilent, maxIdleWait: maxIdleWait
                )
                if status.hitLimit || status.pause == .finished {
                    Task { @MainActor [weak self] in
                        guard let self, self.generation == stamp, self.listening else { return }
                        self.finish()
                    }
                } else if status.pause == .noSpeech || status.idleExpired {
                    Task { @MainActor [weak self] in
                        guard let self, self.generation == stamp, self.listening else { return }
                        if !self.silentIdle {
                            self.error = "No speech detected. Tap the microphone and try again."
                        }
                        self.stop()
                    }
                }
            }
            tapInstalled = true
            engine.prepare()
            try engine.start()
            computer = client
            UIApplication.shared.isIdleTimerDisabled = true
            listening = true
        } catch {
            stop()
            self.error = "Could not record. Check your microphone or type your request."
        }
    }

    private func armSilence(_ stamp: UUID) {
        guard !transcript.isEmpty, finishing == nil else { return }
        silence?.cancel()
        silence = Task {
            do { try await Task.sleep(for: .seconds(1.7)) } catch { return }
            if generation == stamp { finish() }
        }
    }

    func finish() {
        guard listening, finishing == nil else { return }
        if let computer {
            finishComputer(computer)
            return
        }
        silence?.cancel()
        stopAudio()
        request?.endAudio()
        let stamp = generation
        finishing = Task {
            do { try await Task.sleep(for: .seconds(0.6)) } catch { return }
            if generation == stamp { stop() }
        }
    }

    private func finishComputer(_ client: JarvisClient) {
        stopAudio()
        liveMeter.reset()
        let captured = captureBuffer.take()
        transcribing = true
        try? AVAudioSession.sharedInstance().setActive(false, options: [.notifyOthersOnDeactivation])
        let stamp = generation
        finishing = Task {
            do {
                let wavData = PCMWave.encodePCM16WAV(samples: captured.samples, sourceRate: captured.sampleRate)
                let result = try await client.transcribe(wavData)
                guard generation == stamp, !Task.isCancelled else { return }
                detectedLanguage = result.detectedLanguage
                transcript = result.text
            } catch {
                guard generation == stamp, !Task.isCancelled else { return }
                if let connectionError = error as? URLError {
                    self.error = connectionError.code == .timedOut
                        ? "The PC took too long to transcribe. Try a shorter recording."
                        : "Could not reach the PC for dictation. Check Tailscale and try again."
                } else if !self.silentIdle {
                    self.error = error.localizedDescription
                }
            }
            stop()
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
        computer = nil
        silentIdle = false
        transcribing = false
        stopAudio()
        captureBuffer.clear()
        request?.endAudio()
        request = nil
        task?.cancel()
        task = nil
        recognizer = nil
        listening = false
        liveMeter.reset()
        UIApplication.shared.isIdleTimerDisabled = false
        try? AVAudioSession.sharedInstance().setActive(false, options: [.notifyOthersOnDeactivation])
    }

    var speaking: Bool { activeUtterance != nil || audioPlayer?.isPlaying == true || synthesizing }

    func speak(_ text: String, as persona: Persona, voiceID: String, language: DictationLanguage,
               computerTTS: JarvisClient? = nil, bargeIn: Bool = false,
               onBargeIn: (() -> Void)? = nil, completion: (() -> Void)? = nil) {
        stop()
        mute()
        bargeInEnabled = bargeIn
        bargeInHandler = bargeIn ? onBargeIn : nil
        if let computerTTS {
            let chunks = SpeechChunker.split(text)
            guard !chunks.isEmpty else { completion?(); return }
            let stamp = UUID()
            speakGeneration = stamp
            spoken = completion
            speakClient = computerTTS
            speakPersona = persona
            speakVoiceID = voiceID
            speakLanguage = language
            speakQueue = Array(chunks.dropFirst())
            synthesizing = true
            speakTask = Task { [weak self] in
                do {
                    let firstWav = try await computerTTS.speak(chunks[0], persona: persona, language: language)
                    guard let self, self.speakGeneration == stamp, !Task.isCancelled else { return }
                    self.synthesizing = false
                    self.startPrefetchNext(stamp: stamp)
                    try self.playChunk(firstWav, stamp: stamp, fallbackText: text)
                } catch {
                    guard let self, self.speakGeneration == stamp, !Task.isCancelled else { return }
                    self.synthesizing = false
                    self.speakQueue.removeAll()
                    let cb = self.spoken
                    self.spoken = nil
                    self.speakOnDevice(text, as: persona, voiceID: voiceID, language: language, completion: cb)
                }
            }
            return
        }
        speakOnDevice(text, as: persona, voiceID: voiceID, language: language, completion: completion)
    }

    private func preparePlaybackSession(stamp: UUID) {
        if bargeInEnabled, bargeInHandler != nil, AVAudioApplication.shared.recordPermission == .granted {
            do {
                try AVAudioSession.sharedInstance().setCategory(
                    .playAndRecord,
                    mode: .voiceChat,
                    options: [.defaultToSpeaker, .allowBluetooth]
                )
                try AVAudioSession.sharedInstance().setActive(true)
                startBargeInMonitor(stamp: stamp)
                return
            } catch {
                stopBargeInMonitor()
            }
        }
        stopBargeInMonitor()
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        try? AVAudioSession.sharedInstance().setActive(true)
    }

    private func startBargeInMonitor(stamp: UUID) {
        guard bargeEngine == nil else { return }
        let monitor = AVAudioEngine()
        let input = monitor.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0 && format.sampleRate > 0 else { return }
        let startedAt = Date()
        var ambientDB: Float = -44
        var sustainedSeconds: Double = 0
        var triggered = false
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard !triggered, let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
            let elapsed = Date().timeIntervalSince(startedAt)
            if elapsed < 0.35 { return }
            var rms: Float = 0
            vDSP_rmsqv(channel, 1, &rms, vDSP_Length(buffer.frameLength))
            let db = 20 * log10(max(rms, 0.00001))
            let frameDuration = Double(buffer.frameLength) / format.sampleRate
            if db < ambientDB {
                ambientDB = db
            } else if db < ambientDB + 6 {
                ambientDB = ambientDB * 0.96 + db * 0.04
            }
            if db > -26 && db > ambientDB + 10 {
                sustainedSeconds += frameDuration
                if sustainedSeconds >= 0.32 {
                    triggered = true
                    Task { @MainActor [weak self] in
                        guard let self, self.speakGeneration == stamp, self.speaking else { return }
                        let handler = self.bargeInHandler
                        UIImpactFeedbackGenerator(style: .light).impactOccurred()
                        self.mute()
                        handler?()
                    }
                }
            } else {
                sustainedSeconds = max(0, sustainedSeconds - frameDuration * 1.5)
            }
        }
        do {
            monitor.prepare()
            try monitor.start()
            bargeEngine = monitor
            bargeTapInstalled = true
        } catch {
            input.removeTap(onBus: 0)
            bargeEngine = nil
            bargeTapInstalled = false
        }
    }

    private func stopBargeInMonitor() {
        if let monitor = bargeEngine {
            monitor.stop()
            if bargeTapInstalled {
                monitor.inputNode.removeTap(onBus: 0)
                bargeTapInstalled = false
            }
            bargeEngine = nil
        }
    }

    private func startPrefetchNext(stamp: UUID) {
        prefetchTask?.cancel()
        prefetchTask = nil
        guard let nextText = speakQueue.first, let client = speakClient else { return }
        let persona = speakPersona
        let lang = speakLanguage
        prefetchTask = Task { [weak self] in
            guard let self, self.speakGeneration == stamp, !Task.isCancelled else { return nil }
            return try? await client.speak(nextText, persona: persona, language: lang)
        }
    }

    private func playChunk(_ wav: Data, stamp: UUID, fallbackText: String?) throws {
        preparePlaybackSession(stamp: stamp)
        let player = try AVAudioPlayer(data: wav)
        player.delegate = self
        self.audioPlayer = player
        if !player.play() {
            self.audioPlayer = nil
            self.speakQueue.removeAll()
            let cb = self.spoken
            self.spoken = nil
            if let fallbackText {
                self.speakOnDevice(fallbackText, as: speakPersona, voiceID: speakVoiceID, language: speakLanguage, completion: cb)
            } else {
                cb?()
            }
        }
    }

    private func advanceComputerSpeech(stamp: UUID) {
        guard speakGeneration == stamp else { return }
        guard !speakQueue.isEmpty else {
            let callback = spoken
            audioPlayer = nil
            spoken = nil
            stopBargeInMonitor()
            bargeInHandler = nil
            callback?()
            return
        }
        let nextText = speakQueue.removeFirst()
        let pending = prefetchTask
        prefetchTask = nil
        synthesizing = true
        speakTask = Task { [weak self] in
            guard let self, self.speakGeneration == stamp, !Task.isCancelled else { return }
            let wav: Data?
            if let pending {
                wav = await pending.value
            } else if let client = self.speakClient {
                wav = try? await client.speak(nextText, persona: self.speakPersona, language: self.speakLanguage)
            } else {
                wav = nil
            }
            guard self.speakGeneration == stamp, !Task.isCancelled else { return }
            self.synthesizing = false
            if let wav {
                self.startPrefetchNext(stamp: stamp)
                do {
                    try self.playChunk(wav, stamp: stamp, fallbackText: nil)
                } catch {
                    self.advanceComputerSpeech(stamp: stamp)
                }
            } else {
                let remaining = ([nextText] + self.speakQueue).joined(separator: " ")
                self.speakQueue.removeAll()
                let cb = self.spoken
                self.spoken = nil
                self.speakOnDevice(remaining, as: self.speakPersona, voiceID: self.speakVoiceID,
                                   language: self.speakLanguage, completion: cb)
            }
        }
    }

    private func speakOnDevice(_ text: String, as persona: Persona, voiceID: String,
                               language: DictationLanguage, completion: (() -> Void)?) {
        let stamp = UUID()
        speakGeneration = stamp
        preparePlaybackSession(stamp: stamp)
        let utterance = AVSpeechUtterance(string: text)
        let position = Persona.allCases.firstIndex(of: persona) ?? 0
        let languagePrefix = language.code + "-"
        if let requestedVoice = AVSpeechSynthesisVoice(identifier: voiceID),
           requestedVoice.language.hasPrefix(languagePrefix) {
            utterance.voice = requestedVoice
        } else {
            let voices = AVSpeechSynthesisVoice.speechVoices().filter { $0.language.hasPrefix(languagePrefix) }
            let bestQuality = voices.map { $0.quality.rawValue }.max() ?? 0
            let bestVoices = voices.filter { $0.quality.rawValue == bestQuality }
            let regionalVoices = bestVoices.filter { $0.language == language.rawValue }
            let candidates = (regionalVoices.isEmpty ? bestVoices : regionalVoices)
                .sorted { $0.identifier < $1.identifier }
            utterance.voice = candidates.isEmpty ? AVSpeechSynthesisVoice(language: language.rawValue)
                : candidates[position % candidates.count]
        }
        utterance.rate = persona.rate
        utterance.pitchMultiplier = [Float(0.88), 1.0, 0.81, 1.14][position]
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
            self.stopBargeInMonitor()
            self.bargeInHandler = nil
            callback?()
        }
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            guard let self, self.audioPlayer === player else { return }
            self.audioPlayer = nil
            self.advanceComputerSpeech(stamp: self.speakGeneration)
        }
    }

    func mute() {
        speakGeneration = UUID()
        stopBargeInMonitor()
        bargeInEnabled = false
        bargeInHandler = nil
        speakTask?.cancel()
        speakTask = nil
        prefetchTask?.cancel()
        prefetchTask = nil
        speakQueue.removeAll()
        speakClient = nil
        synthesizing = false
        audioPlayer?.stop()
        audioPlayer = nil
        spoken = nil
        activeUtterance = nil
        speaker.stopSpeaking(at: .immediate)
    }
}
