#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
runtime=build/selector/venv/bin/python
if [[ ! -x "$runtime" ]]; then runtime=python3; fi
exec "$runtime" -B -m gateway.pairing "$@"
