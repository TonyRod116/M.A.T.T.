#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if (( $# > 1 )) || [[ ${1:-} && $1 != --init && ! $1 =~ ^matt-[[:alnum:].-]+$ ]]; then
    printf 'Uso: bash scripts/agent-preflight.sh [matt-ID | --init]\n' >&2
    exit 2
fi

if ! command -v bd >/dev/null; then
    printf 'Falta la herramienta bd compatible con el registro SQLite de M.A.T.T.\n' >&2
    exit 1
fi

beads() {
    env -u BEADS_DB -u BEADS_DIR bd --no-daemon "$@"
}

git status --short --branch
git worktree list
if [[ ${1:-} == --init ]]; then
    if [[ $(git rev-parse --git-dir) != $(git rev-parse --git-common-dir) ]]; then
        printf 'Inicializa Beads desde el checkout principal de este clon.\n' >&2
        exit 2
    fi
    if [[ -f .beads/beads.db ]]; then
        printf 'Beads ya está inicializado en este clon.\n'
        exit 0
    fi
    stage="$(mktemp -d .beads/.bootstrap.XXXXXX)"
    trap 'rm -r -- "$stage"' EXIT
    beads --db "$stage/beads.db" import --input .beads/issues.jsonl --strict --no-git-history
    ln "$stage/beads.db" .beads/beads.db
elif [[ ${1:-} ]]; then
    beads --readonly show "$1"
else
    beads --readonly ready --limit 8
    beads --readonly list --status blocked --limit 8
fi
