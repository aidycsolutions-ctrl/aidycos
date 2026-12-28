#!/usr/bin/env bash
# Instalador de AidyCExplorer para cualquier Linux (no requiere AidyCOS).
#
#   curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycexplorer/main/install.sh | bash
#
# o desde la carpeta descomprimida de aidycexplorer-<versión>.tar.gz:  ./install.sh
#
# Opciones:
#   --user        instala solo para tu usuario en ~/.local (por defecto, sin sudo)
#   --system      instala para todos en /opt/aidyc/aidycexplorer + /usr/local/bin (pide sudo)
#   --default     además, usa AidyCExplorer para abrir carpetas (solo tu usuario)
#   --no-deps     no intenta instalar GTK, PyGObject, GStreamer, bsdtar ni 7zip
#   --ref REF     rama o tag a descargar cuando no hay copia local (por defecto: main)
set -euo pipefail

REPO="aidycsolutions-ctrl/aidycexplorer"
REF="main"
SYSTEM=0
DEPS=1
MAKE_DEFAULT=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --system) SYSTEM=1 ;;
    --user) SYSTEM=0 ;;
    --default) MAKE_DEFAULT=1 ;;
    --no-deps) DEPS=0 ;;
    --ref) REF="${2:?falta valor para --ref}"; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }

# --- Fuente: carpeta local o descarga del repo ----------------------------
SRC=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [[ -z "$SRC" || ! -f "$SRC/aidycexplorer/__main__.py" ]]; then
  command -v curl >/dev/null 2>&1 || { echo "Falta curl para descargar AidyCExplorer." >&2; exit 1; }
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  say "Descargando AidyCExplorer ($REF)…"
  curl -fsSL "https://github.com/${REPO}/archive/${REF}.tar.gz" | tar -xz -C "$TMP"
  SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)"
  [[ -f "$SRC/aidycexplorer/__main__.py" ]] || { echo "La descarga no contiene AidyCExplorer." >&2; exit 1; }
fi

SUDO=""
if [[ "$(id -u)" != 0 ]]; then
  SUDO="sudo"
fi

# --- Dependencias ----------------------------------------------------------
install_deps() {
  if command -v apt-get >/dev/null 2>&1; then
    say "Instalando dependencias (apt)…"
    $SUDO apt-get update -qq || true
    $SUDO apt-get install -y python3 python3-gi gir1.2-gtk-3.0 \
      gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-gtk3 gstreamer1.0-plugins-good || true
    # Aparte: si la distribución no tiene uno de estos, no debe impedir lo demás.
    $SUDO apt-get install -y libarchive-tools || true
    $SUDO apt-get install -y 7zip || $SUDO apt-get install -y p7zip-full || true
  elif command -v dnf >/dev/null 2>&1; then
    say "Instalando dependencias (dnf)…"
    $SUDO dnf install -y python3 python3-gobject gtk3 gstreamer1-plugins-good gstreamer1-plugins-good-gtk || true
    $SUDO dnf install -y bsdtar || true
    $SUDO dnf install -y 7zip || $SUDO dnf install -y p7zip-plugins || true
  elif command -v pacman >/dev/null 2>&1; then
    say "Instalando dependencias (pacman)…"
    $SUDO pacman -S --needed --noconfirm python python-gobject gtk3 gst-plugins-good gst-plugin-gtk || true
    $SUDO pacman -S --needed --noconfirm libarchive || true
    $SUDO pacman -S --needed --noconfirm 7zip || true
  elif command -v zypper >/dev/null 2>&1; then
    say "Instalando dependencias (zypper)…"
    $SUDO zypper --non-interactive install python3 python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-3_0 \
      gstreamer-plugins-good gstreamer-plugins-good-gtk || true
    $SUDO zypper --non-interactive install bsdtar || true
    $SUDO zypper --non-interactive install 7zip || true
  else
    warn "Gestor de paquetes no reconocido. Instala a mano: python3, PyGObject y GTK 3 (GStreamer para el reproductor; bsdtar y 7zip para extraer comprimidos)."
  fi
}

if [[ "$DEPS" == 1 ]]; then
  install_deps
fi
python3 -c 'import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk' 2>/dev/null \
  || warn "Falta GTK 3 / PyGObject: AidyCExplorer no abrirá hasta instalarlo."

# --- Instalación -------------------------------------------------------------
if [[ "$SYSTEM" == 1 ]]; then
  APP_DIR="/opt/aidyc/aidycexplorer"
  BIN_DIR="/usr/local/bin"
  SHARE="/usr/share"
  RUN="$SUDO"
else
  APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/aidycexplorer"
  BIN_DIR="$HOME/.local/bin"
  SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  RUN=""
fi

say "Instalando en $APP_DIR"
$RUN rm -rf "${APP_DIR:?}/aidycexplorer"
$RUN install -d -m 0755 "$APP_DIR/aidycexplorer" "$BIN_DIR" "$SHARE/applications" "$SHARE/pixmaps"
$RUN install -m 0644 "$SRC"/aidycexplorer/*.py "$APP_DIR/aidycexplorer/"
$RUN install -m 0644 "$SRC/aidycexplorer.png" "$APP_DIR/aidycexplorer.png"
$RUN install -m 0644 "$SRC/aidycexplorer.png" "$SHARE/pixmaps/aidycexplorer.png"
$RUN install -m 0644 "$SRC/README.md" "$APP_DIR/README.md"
$RUN install -m 0755 "$SRC/uninstall.sh" "$APP_DIR/uninstall.sh"

TMP_WRAPPER="$(mktemp)"
cat >"$TMP_WRAPPER" <<EOF
#!/bin/sh
set -eu
export PYTHONPATH=${APP_DIR}\${PYTHONPATH:+:\$PYTHONPATH}
exec python3 -m aidycexplorer "\$@"
EOF
$RUN install -m 0755 "$TMP_WRAPPER" "$BIN_DIR/aidycexplorer"
rm -f "$TMP_WRAPPER"

# Exec con ruta completa: el menú lo encuentra aunque ~/.local/bin no esté en el PATH.
TMP_DESKTOP="$(mktemp)"
sed -e "s|^Exec=aidycexplorer|Exec=${BIN_DIR}/aidycexplorer|" -e "s|^TryExec=aidycexplorer|TryExec=${BIN_DIR}/aidycexplorer|" \
  "$SRC/aidycexplorer.desktop" >"$TMP_DESKTOP"
$RUN install -m 0644 "$TMP_DESKTOP" "$SHARE/applications/aidycexplorer.desktop"
rm -f "$TMP_DESKTOP"

for size in 16 24 32 48 64 128 256 512; do
  if [[ -f "$SRC/icons/aidycexplorer-${size}.png" ]]; then
    $RUN install -D -m 0644 "$SRC/icons/aidycexplorer-${size}.png" \
      "$SHARE/icons/hicolor/${size}x${size}/apps/aidycexplorer.png"
  fi
done
$RUN gtk-update-icon-cache -f "$SHARE/icons/hicolor" >/dev/null 2>&1 || true
$RUN update-desktop-database "$SHARE/applications" >/dev/null 2>&1 || true

if [[ "$MAKE_DEFAULT" == 1 ]]; then
  say "AidyCExplorer abrirá las carpetas de tu usuario"
  PYTHONPATH="$SRC" python3 - "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list" <<'PY'
import sys
from pathlib import Path

from aidycexplorer.mime import set_directory_handler

set_directory_handler(Path(sys.argv[1]))
PY
fi

say "AidyCExplorer instalado."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR no está en tu PATH; el menú de aplicaciones sí lo encuentra." ;;
esac
echo
echo "  Ábrelo desde el menú de aplicaciones, o ejecuta:  aidycexplorer"
if [[ "$SYSTEM" == 1 ]]; then
  echo "  Para desinstalar:                                 $APP_DIR/uninstall.sh --system"
else
  echo "  Para desinstalar:                                 $APP_DIR/uninstall.sh"
fi
