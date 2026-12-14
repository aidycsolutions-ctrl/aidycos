#!/usr/bin/env bash
# Reinstala AidyShip en este PC desde packaging/aidyship (la única copia del código).
#
#   scripts/actualizar-aidyship.sh          # /opt/aidyc/aidyship (pide la contraseña de sudo)
#   scripts/actualizar-aidyship.sh --user   # ~/.local, sin sudo
#
# Usa el mismo instalador que se publica en github.com/aidycsolutions-ctrl/aidyship.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [[ "${1:-}" == "--user" ]]; then
  exec bash "$ROOT/packaging/aidyship/install.sh" --user --no-deps
fi
exec bash "$ROOT/packaging/aidyship/install.sh" --system --no-deps
