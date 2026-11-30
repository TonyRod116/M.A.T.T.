# Beads en M.A.T.T.

Usa `bd` 0.49.6 con el backend SQLite del proyecto. La base local `.beads/beads.db` es la fuente vigente. `issues.jsonl` es la exportación versionada para recuperar el registro en otro clon. La configuración desactiva el daemon y las importaciones y exportaciones automáticas.

## Empezar y retomar

```sh
bash scripts/agent-preflight.sh
bash scripts/agent-preflight.sh matt-ios-preview
bd --no-daemon ready
bd --no-daemon show matt-ios-preview
```

Para trabajo no trivial, reutiliza el ID que corresponda al objetivo o crea un encargo nuevo. Define la evidencia de cierre y reclama el encargo solo si está libre. Usa un actor que identifique la sesión o el responsable real. Un ayudante comparte el encargo del principal.

```sh
bd --no-daemon create "Título concreto" --type task --description "Objetivo y alcance" --acceptance "Comprobación que permite cerrarlo"
bash scripts/claim-bead.sh ID ACTOR
bd --no-daemon update ID --append-notes "Revisión, resultado, recibo y siguiente paso"
bd --no-daemon dep add ID DEL_REQUISITO
```

El script de asignación comprueba en Beads quién quedó como responsable. Esta versión de `bd` puede devolver código cero incluso cuando rechaza el intento.

Al entregar un relevo, deja el objetivo, sus límites, revisión y evidencia, recibos en marcha y siguiente paso. El responsable actual puede liberar la asignación con `bd --no-daemon update ID --status open --assignee ""` si ya puede continuar otro agente. Usa `blocked` si necesita una acción externa. Al cerrar, anota resultado y comprobación. Si el encargo se reanuda con recibo incierto, consulta la operación original antes de repetirla.

## Recuperación y exportación

La copia compartible se obtiene con `bd --no-daemon sync --flush-only`. Revisa el cambio en `issues.jsonl` antes de guardarlo en Git. Esta operación exporta localmente y prescinde de commits automáticos y llamadas al remoto. Las notas largas van a un documento enlazado. Mantén credenciales, transcripciones, cuotas reales y datos ajenos fuera del registro.

En un clon nuevo con la copia de tareas ya descargada, ejecuta `bash scripts/agent-preflight.sh --init` desde el checkout principal. El script valida la importación en una base temporal y la instala al terminar. Conserva las instrucciones, el export y la base existente. En una base ya inicializada, revisa las diferencias antes de importar un cambio de otro clon. Los worktrees del mismo clon usan la base común.
