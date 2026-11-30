import Foundation

@main struct VoiceRoutes {
    static func main() {
        let alias = "métele el turbo en la siguiente respuesta"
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
        let key = String(repeating: "a", count: 43)
        precondition((try? Credentials(address: "https://equipo.red.ts.net:9443", token: key)) != nil)
        precondition((try? Credentials(address: "https://equipo.red.ts.net.example.org", token: key)) == nil)
        precondition((try? Credentials(address: "http://equipo.red.ts.net", token: key)) == nil)
        print("Alias, cambio de persona y dirección privada verificados.")
    }
}
