#!/usr/bin/env bash
# Reinstala AidyCExplorer en este PC desde packaging/aidycexplorer (la única copia del código).
#
#   scripts/actualizar-aidycexplorer.sh          # /opt/aidyc/aidycexplorer (pide la contraseña de sudo)
#   scripts/actualizar-aidycexplorer.sh --user   # ~/.local, sin sudo
#
# Usa el mismo instalador que se publica en github.com/aidycsolutions-ctrl/aidycexplorer.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [[ "${1:-}" == "--user" ]]; then
  exec bash "$ROOT/packaging/aidycexplorer/install.sh" --user --no-deps
fi
exec bash "$ROOT/packaging/aidycexplorer/install.sh" --system --no-deps
