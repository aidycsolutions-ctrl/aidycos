#!/usr/bin/env bash
# Desinstala AidyPaint instalado con install.sh. Tus imágenes no se tocan.
#
#   ./uninstall.sh            quita la instalación de tu usuario (~/.local)
#   ./uninstall.sh --system   quita la de todos los usuarios (/opt/aidyc, pide sudo)
#
# Si lo instalaste con el .deb, usa:  sudo apt remove aidypaint
set -euo pipefail

SYSTEM=0
case "${1:-}" in
  --system) SYSTEM=1 ;;
  --user|"") ;;
  -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  *) echo "Opción desconocida: $1" >&2; exit 2 ;;
esac

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$SYSTEM" == 1 ]] && dpkg-query -W -f='${Status}' aidypaint 2>/dev/null | grep -q "install ok"; then
  echo "AidyPaint está instalado como paquete: usa  sudo apt remove aidypaint" >&2
  exit 1
fi

# Antes de borrar el programa: mime.py puede ser el de la copia instalada.
if [[ -f "$SRC/aidypaint/mime.py" ]]; then
  python3 -B "$SRC/aidypaint/mime.py" "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list" --clear || true
fi

if [[ "$SYSTEM" == 0 ]]; then
  SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  APP_DIR="$SHARE/aidypaint"
  BIN="$HOME/.local/bin/aidypaint"
  RUN=""
else
  SHARE="/usr/share"
  APP_DIR="/opt/aidyc/aidypaint"
  BIN="/usr/local/bin/aidypaint"
  RUN=""
  [[ "$(id -u)" == 0 ]] || RUN="sudo"
fi

$RUN rm -rf "${APP_DIR:?}"
$RUN rm -f "$BIN" "$SHARE/applications/aidypaint.desktop" "$SHARE/applications/aidypaint-visor.desktop" \
  "$SHARE/pixmaps/aidypaint.png" "$SHARE"/icons/hicolor/*/apps/aidypaint.png
$RUN update-desktop-database "$SHARE/applications" >/dev/null 2>&1 || true
echo "AidyPaint desinstalado."
