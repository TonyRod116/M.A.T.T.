import Foundation

@main struct VoiceRoutes {
    static func main() {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let metered = Data(#"{"id":"test","persona":"jarvis","text":"Example","status":"completed","model":"test-model","fast":0,"usage":110,"input_tokens":100,"output_tokens":10,"cached_input":0,"quota_at_start":57,"duration_ms":750}"#.utf8)
        let ticket = try! decoder.decode(Ticket.self, from: metered)
        precondition(ticket.consumptionText?.contains("750 ms") == true)
        precondition(ticket.consumptionText?.contains("0 cached input") == true)
        precondition(ticket.receiptText.contains("57%"))
        precondition(ticket.consumptionText?.contains("57%") == false)
        let older = Data(#"{"id":"old","persona":"jarvis","text":"Example","status":"completed","model":"test-model","fast":0}"#.utf8)
        precondition(try! decoder.decode(Ticket.self, from: older).consumptionText == "Token usage unavailable")
        let pending = Data(#"{"id":"pending","persona":"jarvis","text":"Example","status":"running","model":"test-model","fast":0}"#.utf8)
        precondition(try! decoder.decode(Ticket.self, from: pending).consumptionText == nil)
        for language in DictationLanguage.allCases {
            let response = Data(#"{"language":"\#(language.code)","text":"M.A.T.T."}"#.utf8)
            let result = try! JSONDecoder().decode(ComputerDictation.self, from: response)
            precondition(result.detectedLanguage == language && result.text == "M.A.T.T.")
        }
        let alias = "métele el turbo en la siguiente respuesta"
        precondition(ParsedSpeech.routerGreeting("Hola, M.A.T.T.") == "")
        precondition(ParsedSpeech.routerGreeting("Hola Matt, abre Trading") == "abre Trading")
        precondition(ParsedSpeech.routerGreeting("Hola Dalio") == nil)
        precondition(ParsedSpeech.renameTitle("A este hilo llámalo AMT principal.") == "AMT principal")
        precondition(ParsedSpeech.renameTitle("No renombres este hilo") == nil)
        let inquiry = ParsedSpeech.parse("¡Hola, Roberto! Resume los cambios. Metele el turbo en la siguiente respuesta.",
                                         persona: .jarvis, alias: alias)
        precondition(inquiry.persona == .roberto && inquiry.text == "Resume los cambios" && inquiry.fast)
        let routed = ParsedSpeech.parse("Hola Roberto. Sigue con el login. \(alias).",
                                       persona: .jarvis, alias: alias, keepGreeting: true)
        precondition(routed.persona == .roberto && routed.text == "Hola Roberto. Sigue con el login" && routed.fast)
        let english = ParsedSpeech.parse("Hey Roberto. Resume the Apple login.", persona: .jarvis, alias: alias)
        precondition(english.persona == .roberto && english.text == "Resume the Apple login")
        let ordinary = ParsedSpeech.parse("Hola Jarvis. Dime cuánto queda.",
                                          persona: .roberto, alias: alias)
        precondition(ordinary.persona == .jarvis && ordinary.text == "Dime cuánto queda" && !ordinary.fast)
        let mention = ParsedSpeech.parse("Tokeniza la frase «\(alias)» sin cambiar de modelo.",
                                         persona: .jarvis, alias: alias)
        precondition(!mention.fast)
        let next = ParsedSpeech.parse("¿Hola Roberto? \(alias)", persona: .jarvis, alias: alias)
        precondition(next.persona == .roberto && next.text.isEmpty && next.fast)
        let similar = ParsedSpeech.parse("Hola Roberto2", persona: .jarvis, alias: alias)
        precondition(similar.persona == .jarvis && similar.text == "Hola Roberto2" && !similar.fast)
        let custom = ParsedSpeech.parse("Hola, Sol de tarde. Cuotas", persona: .jarvis, alias: alias,
                                        names: ["rato": "Sol de tarde"])
        precondition(custom.persona == .rato && custom.text == "Cuotas")
        let trading = ParsedSpeech.parse("Hola Trading. ¿Funciona?", persona: .rato, alias: alias)
        precondition(trading.persona == .trading && trading.text == "Funciona")
        let dalio = ParsedSpeech.parse("Hola Dalio. Retoma las notas.", persona: .jarvis, alias: alias)
        precondition(dalio.persona == .trading && dalio.text == "Retoma las notas")
        let solete = ParsedSpeech.parse("Hola Solete. Retoma el mapa.", persona: .jarvis, alias: alias)
        let oldRato = ParsedSpeech.parse("Hola Rato al Sol. Retoma el mapa.", persona: .jarvis, alias: alias)
        precondition(solete.persona == .rato && solete.text == oldRato.text && oldRato.persona == .rato)
        let browseJSON = Data(#"{"action":"browse","projects":["trading"],"choices":[]}"#.utf8)
        let browse = try? JSONDecoder().decode(RoutePlan.self, from: browseJSON)
        precondition(browse?.action == .browse && browse?.projects == [.trading])
        let taskJSON = Data(#"{"action":"resume","instruction":"Try the last strategy in 2025"}"#.utf8)
        let task = try? JSONDecoder().decode(RoutePlan.self, from: taskJSON)
        precondition(task?.instruction == "Try the last strategy in 2025")
        let freshJSON = Data(#"{"action":"new","openOnly":true,"provider":"claude","model":"claude-opus-5-5","effort":"high"}"#.utf8)
        let fresh = try! JSONDecoder().decode(RoutePlan.self, from: freshJSON)
        precondition(fresh.openOnly == true && fresh.provider == .claude
                     && fresh.model == "claude-opus-5-5" && fresh.effort == "high")
        var pause = ComputerSpeechPause()
        precondition(pause.update(power: -60, time: 4) == .listening)
        for frame in 0..<4 {
            precondition(pause.update(power: -28, time: 4.1 + Double(frame) * 0.05) == .listening)
        }
        precondition(pause.update(power: -70, time: 5.9) == .listening)
        precondition(pause.update(power: -70, time: 6.2) == .finished)
        var empty = ComputerSpeechPause()
        precondition(empty.update(power: -70, time: 9.1) == .noSpeech)
        let key = String(repeating: "a", count: 43)
        let pair = try? PairingLink("https://computer.example.ts.net:9443/pair#" + key)
        precondition(pair?.ticket == key && pair?.url.absoluteString == "https://computer.example.ts.net:9443")
        for invalid in ["https://evil.example/pair#", "http://host.ts.net/pair#",
                        "https://host.ts.net/other#", "https://user@host.ts.net/pair#",
                        "https://host.ts.net/pair?token=bad#"] {
            precondition((try? PairingLink(invalid + key)) == nil)
        }
        precondition((try? Credentials(address: "https://equipo.red.ts.net:9443", token: key)) != nil)
        precondition((try? Credentials(address: "https://equipo.red.ts.net.example.org", token: key)) == nil)
        precondition((try? Credentials(address: "http://equipo.red.ts.net", token: key)) == nil)
        var readout = ReplyReadout()
        readout.follow("visible")
        readout.observe(pending: ["first", "second"], completed: ["old"])
        precondition(readout.take() == nil)
        readout.observe(pending: [], completed: ["old", "first", "second"])
        precondition(readout.take() == "first")
        precondition(readout.take() == "second")
        readout.observe(pending: [], completed: ["first", "second"])
        precondition(readout.take() == nil)
        readout.observe(pending: ["leave"], completed: [])
        readout.follow("different")
        readout.observe(pending: [], completed: ["leave"])
        precondition(readout.take() == nil)
        readout.observe(pending: [], completed: ["immediate"], submitted: "immediate")
        precondition(readout.take() == "immediate")
        let engineJSON = Data(#"{"available":true,"engine":"faster-whisper","model":"large-v3-turbo","device":"cuda"}"#.utf8)
        let engine = try! JSONDecoder().decode(VoiceEngineInfo.self, from: engineJSON)
        precondition(engine.available && engine.summary == "faster-whisper · large-v3-turbo · cuda")
        let previewJSON = Data(#"{"role":"user","text":"Check Apple login"}"#.utf8)
        let preview = try! JSONDecoder().decode(NativePreviewTurn.self, from: previewJSON)
        precondition(preview.role == "user" && preview.text == "Check Apple login")
        let eventJSON = Data(#"{"id":"job-1","conversation":"conv-1","status":"cancelled"}"#.utf8)
        let event = try! JSONDecoder().decode(GatewayEvent.self, from: eventJSON)
        precondition(event.status == "cancelled" && event.conversation == "conv-1")
        let cancelled = Conversation(id: "c1", persona: .roberto, title: "Test", provider: .openai,
                                     status: "cancelled", updated: nil, unreadCount: 2)
        precondition(cancelled.statusText == "Cancelled" && cancelled.unreadCount == 2)
        let qwenInfo = VoiceEngineInfo(available: true, engine: "qwen3-tts", model: "1.7B", device: "cuda")
        precondition(qwenInfo.displayName == "Qwen3-TTS")
        let chunks = SpeechChunker.split("Primera frase corta. Segunda frase un poco más larga para verificar el pipelining de voz en el iPhone. ```swift\nlet x = 1\n``` Tercera frase final.")
        precondition(chunks.count >= 2 && !chunks.joined().contains("```"))
        let digest = SpeechChunker.digest("He arreglado el login en Apple. Todos los tests pasan.\n```swift\nfunc login() {}\n```\nDetalles largos adicionales.", language: .spanish)
        precondition(digest.contains("He arreglado") && digest.contains("en pantalla") && !digest.contains("```"))
        precondition(ParsedSpeech.isDismissal("nada más") && ParsedSpeech.isDismissal("gracias") && !ParsedSpeech.isDismissal("revisa login"))
        let v151 = Conversation(id: "c-151", persona: .roberto, title: "v1.5.1 release", provider: .openai, status: nil, updated: nil)
        let v152 = Conversation(id: "c-152", persona: .roberto, title: "1.5.2 hotfix", provider: .openai, status: nil, updated: nil)
        if case .selected(let picked, let instr) = SpokenThreadMatcher.match(spoken: "la uno punto cinco punto uno", rows: [v151, v152], allCandidates: [v151, v152]) {
            precondition(picked.id == "c-151" && instr == nil)
        } else { preconditionFailure("Expected 1.5.1 match") }
        if case .selected(let picked, let instr) = SpokenThreadMatcher.match(spoken: "la 1.5.1 y revisa qué tests fallan", rows: [v151, v152], allCandidates: [v151, v152]) {
            precondition(picked.id == "c-151" && instr == "revisa qué tests fallan")
        } else { preconditionFailure("Expected 1.5.1 + instruction match") }
        print("Alias, dirección privada y cola de lectura verificados.")
    }
}
