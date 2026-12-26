#!/usr/bin/env bash
# Desinstala AidyCExplorer instalado con install.sh. Tus archivos no se tocan.
#
#   ./uninstall.sh            quita la instalación de tu usuario (~/.local)
#   ./uninstall.sh --system   quita la de todos los usuarios (/opt/aidyc, pide sudo)
#
# Si lo instalaste con el .deb, usa:  sudo apt remove aidycexplorer
set -euo pipefail

SYSTEM=0
case "${1:-}" in
  --system) SYSTEM=1 ;;
  --user|"") ;;
  -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  *) echo "Opción desconocida: $1" >&2; exit 2 ;;
esac

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$SYSTEM" == 0 ]]; then
  SHARE_USER="${XDG_DATA_HOME:-$HOME/.local/share}"
  rm -rf "$SHARE_USER/aidycexplorer"
  rm -f "$HOME/.local/bin/aidycexplorer" "$SHARE_USER/applications/aidycexplorer.desktop" \
    "$SHARE_USER/pixmaps/aidycexplorer.png"
  rm -f "$SHARE_USER"/icons/hicolor/*/apps/aidycexplorer.png
  update-desktop-database "$SHARE_USER/applications" >/dev/null 2>&1 || true

  # Deja de abrir las carpetas, si install.sh --default lo había puesto.
  if [[ -f "$SRC/aidycexplorer/mime.py" ]]; then
    PYTHONPATH="$SRC" python3 - "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list" <<'PY' || true
import sys
from pathlib import Path

from aidycexplorer.mime import clear_directory_handler

clear_directory_handler(Path(sys.argv[1]))
PY
  fi
  echo "AidyCExplorer desinstalado de tu usuario."
  exit 0
fi

# Instalación de sistema hecha con install.sh --system (no la del paquete .deb).
if dpkg-query -W -f='${Status}' aidycexplorer 2>/dev/null | grep -q "install ok"; then
  echo "AidyCExplorer está instalado como paquete: usa  sudo apt remove aidycexplorer" >&2
  exit 1
fi
SUDO=""
[[ "$(id -u)" != 0 ]] && SUDO="sudo"
$SUDO rm -rf /opt/aidyc/aidycexplorer
if grep -qs '/opt/aidyc/aidycexplorer' /usr/local/bin/aidycexplorer; then
  $SUDO rm -f /usr/local/bin/aidycexplorer
fi
$SUDO rm -f /usr/share/applications/aidycexplorer.desktop /usr/share/pixmaps/aidycexplorer.png
$SUDO rm -f /usr/share/icons/hicolor/*/apps/aidycexplorer.png
$SUDO update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
echo "AidyCExplorer desinstalado del sistema."
