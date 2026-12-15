# Diseño de M.A.T.T. para iPhone

[Referencia visual](design/iphone-reference.jpg)

La nueva vista usa grafito cálido, texto marfil y un acento verde discreto. AI, Conversations y Usage están en la barra inferior. El micrófono principal tiene un aro que responde a la amplitud medida de voz durante la escucha. Reducir movimiento oculta el aro y conserva el estado de escucha. Al tocar M.A.T.T. se muestra Much Above Typical Tech, la versión y el número de build.

Las conversaciones se ordenan de más nueva a más antigua y se agrupan por fecha. La búsqueda combina título, repositorio, IA y actividad conocida por M.A.T.T. Fijar un hilo añade un acceso directo. BuildApp usa su marca, Trading una línea quebrada ascendente, General una brújula y Rato al Sol un horizonte. El hilo abierto muestra el nombre del asistente. Una actividad desconocida en otro cliente se muestra como tal.

En un hilo abierto el campo de texto queda a la izquierda y el micrófono a la derecha. `/rename <título>` guarda el título y `/model` consulta el último modelo confirmado. Por voz se puede cambiar el modelo y el esfuerzo del hilo dentro del proveedor. La cabecera indica las preferencias guardadas.

En AI, retomar un hilo por su nombre abre su historial. Una orden clara de crear un hilo lo abre directamente, también desde una aclaración. Si incluye un encargo, la app anuncia el destino y envía la instrucción. El botón para crear un hilo está encima de las sugerencias del proyecto.

Usage muestra las dos ventanas por proveedor. La semanal tiene siete segmentos, ancho completo y más altura. La de cinco horas tiene cinco segmentos, aproximadamente dos tercios del ancho y una altura menor. Los segmentos representan cuánto queda del cupo, con relleno parcial. El verde menta es más vivo con saldo alto y se apaga al bajar. El tramo entre 20 % y 40 % usa ámbar. Con 20 % o menos, la cifra y la barra usan rojo, incluido el fondo de la barra si queda cero. Una ventana sin lectura confirmada se muestra como desconocida y conserva el color neutro.

Usage se adapta al espacio disponible sin desplazamiento. El iPhone 13 mini es la referencia de la vista vertical. La interfaz compacta conserva ambas ventanas y sus fechas. Un formato horizontal ancho muestra los proveedores en columnas. Si las lecturas juntas superan la altura disponible, se puede cambiar de proveedor con un selector. El botón de actualizar de iPhone reemplaza el gesto de arrastrar.

Ajustes permite cambiar el tamaño de letra de conversaciones, escuchar muestras de voz y elegir si las respuestas se leen al tocar o automáticamente. El modo automático solo encola las respuestas nuevas observadas en el hilo abierto, lee una por vez y deja de leer al salir del hilo o pasar a segundo plano. [Propuestas de perfiles y skills](docs/PERSONALITIES.md)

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
