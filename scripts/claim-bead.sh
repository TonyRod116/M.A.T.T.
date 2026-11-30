#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if (( $# != 2 )) || [[ ! $1 =~ ^matt-[[:alnum:].-]+$ || ! $2 =~ ^[[:alnum:]][[:alnum:]._/-]*$ ]]; then
    printf 'Uso: bash scripts/claim-bead.sh matt-ID ACTOR\n' >&2
    exit 2
fi

beads() {
    env -u BEADS_DB -u BEADS_DIR bd --no-daemon "$@"
}

beads --actor "$2" update "$1" --claim >&2
# Some bd versions report a rejected claim with exit status zero.
beads --readonly show "$1" --json | python3 -c '
import json
import sys

issue_id, actor = sys.argv[1:]
rows = json.load(sys.stdin)
if len(rows) != 1 or rows[0].get("id") != issue_id:
    raise SystemExit("No se pudo confirmar la tarea exacta.")
issue = rows[0]
if issue.get("status") != "in_progress" or issue.get("assignee") != actor:
    owner = issue.get("assignee") or "sin asignar"
    raise SystemExit(f"Asignación de {issue_id} sin confirmar. Responsable {owner}.")
print(f"{issue_id} asignado a {actor}.")
' "$1" "$2"
