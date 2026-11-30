# Diseño de M.A.T.T. para iPhone

[Referencia visual](design/iphone-reference.jpg)

La cabecera muestra M.A.T.T. y su nombre completo, Modular Artificial Thinking & Tasking. La pantalla principal usa grafito y un único botón para hablar. Conversaciones queda en la barra superior y ofrece búsqueda, hilos fijados y estado. General usa azul, BuildApp ámbar teja, Trading verde con un acento rojo y Rato al Sol violeta. El nombre y el icono acompañan al color. El dial se ilumina al escuchar. El botón y el texto comunican el estado con VoiceOver o Reducir movimiento.

Cuando hay un destino claro, la app muestra dónde se enviará el dictado y permite cambiarlo. Ante dos hilos posibles, lee la pregunta, vuelve a escuchar y conserva el dictado original. Las mismas opciones se pueden tocar. Desde un hilo visible, una pregunta de seguimiento usa ese contexto salvo que haya una indicación explícita de cambiar de conversación. El campo de texto permite editar o escribir.

Cada encargo muestra su estado, su modelo y los tokens si Codex informa del consumo. La lectura en voz alta usa la voz elegida para cada persona. La pantalla de cuotas muestra el porcentaje, la renovación y la hora de la lectura.

## Qué aportó la búsqueda

| Referencia | Decisión en Jarvis |
| --- | --- |
| [Ignite](https://github.com/infinitered/ignite) | Su generador y componentes están orientados a equipos React Native. |
| [Very Good CLI](https://github.com/VeryGoodOpenSource/very_good_cli) | Su plantilla está orientada a Flutter. |
| [Create T3 App](https://github.com/t3-oss/create-t3-app) | Su punto de partida es Next.js y una pila web. |
| [shadcn/ui](https://github.com/shadcn-ui/ui) | Sus componentes están pensados para interfaces web. |
| [Vercel Chatbot](https://github.com/vercel/chatbot) | El historial conserva el estado y el resultado del encargo. SwiftUI dibuja cada turno con esos datos. |
| [Dify](https://github.com/langgenius/dify) | Tomamos la idea de dar a la ejecución un estado persistente. El servicio de WSL lo guarda en SQLite. |
| [Public APIs](https://github.com/public-apis/public-apis) | Directorio de posibles integraciones futuras. |
| [Build Your Own X](https://github.com/codecrafters-io/build-your-own-x) | Material para aprender a construir sistemas. |
| [DSWaveformImage](https://github.com/dmrschmidt/DSWaveformImage) | Referencia para pasar muestras de amplitud a un dibujo en vivo. El dial propio usa Canvas y Accelerate. |
| [Apple Speech](https://developer.apple.com/documentation/speech/sfspeechrecognizer) y [SwiftUI Canvas](https://developer.apple.com/documentation/swiftui/canvas) | Dictado local con resultados parciales y un dial nativo dibujado en tiempo real. |
| [SwiftUI de Apple](https://github.com/apple/sample-food-truck) y [Exyte Chat](https://github.com/exyte/Chat) | Referencias para separar pantallas y componer el historial nativo. |
| [WhisperKit](https://github.com/argmaxinc/WhisperKit) | Alternativa para comparar dictado local si el iPhone falla al reconocer nombres y alias con Speech. |

Los recorridos de Rato al Sol sirven para priorizar la interacción principal y su flujo de Codemagic orienta la compilación. BuildApp aporta la idea de que cada encargo conserva su proyecto y estado al retomar el trabajo.
