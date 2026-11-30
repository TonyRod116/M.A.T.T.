# Arquitectura operativa

## iPhone y servicio privado

- SwiftUI controla micrófono, dictado, aclaración y lista de conversaciones. El llavero conserva el emparejamiento, la frase de Turbo y el envío pendiente. El cliente habla por HTTPS privado con WSL. [Cliente iOS](../ios/Jarvis/) · [Diseño](../DESIGN.md)
- El servicio valida autenticación, conversación, espacio y proveedor. SQLite conserva el resultado de cada encargo; el identificador de la solicitud permite reconocer reintentos. Si se pierde la respuesta tras enviar, consulta el recibo antes de reintentar. Los hilos del mismo proyecto mantienen historial independiente. [Servicio](../gateway/server.py)
- El catálogo solo incorpora sesiones visibles en directorios aprobados. Codex y Claude CLI reanudan por el ID original. Antigravity aporta metadatos en el estado verificado de este piloto. [Catálogo](../gateway/catalog.py) · [Estado](../STATUS.md)

## Selección y cuotas

- WSL resuelve nombres, proyecto y conversación activa. Ante una referencia ambigua conserva el dictado y pide aclaración. Ollama es un apoyo local opcional para ordenar candidatos.
- El selector canónico de ejecución elige modelo y esfuerzo dentro de los permisos y la cuota. Codex usa lectura y Auto Review. Claude requiere su cuenta verificada, ambas ventanas de cuota recientes, crédito adicional apagado y herramientas desactivadas. Turbo tiene alcance de un turno. [Reglas](../AGENTS.md) · [Proveedor Claude](../gateway/claude.py)
- Estado privado en `~/.local/state/matt`, servicio de usuario en `ops/matt-local.service`. Mantén el estado de ejecución, historiales y secretos fuera del repositorio y de los paquetes. [Operativa local](../README.md)

## Pruebas y distribución

- WSL verifica contratos y reintentos con `python3 -B -m unittest discover -s tests -v`. Una maqueta valida el recorrido visual. Xcode y el simulador validan la app nativa. El dispositivo físico acredita micrófono, permisos y conexión privada.
- Vincula cada evidencia con la revisión probada. Los flujos de vista previa usan datos ficticios y compilan sin firma. La distribución inicial prevista es TestFlight interno, tras revisar la vista previa. [GitHub Actions](../.github/workflows/ios-preview.yml) · [Codemagic](../codemagic.yaml)
