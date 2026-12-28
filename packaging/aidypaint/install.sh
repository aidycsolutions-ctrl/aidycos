#!/usr/bin/env bash
# Instalador de AidyPaint para cualquier Linux (no requiere AidyCOS).
#
#   curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidypaint/main/install.sh | bash
#
# o desde la carpeta descomprimida de aidypaint-<versión>.tar.gz:  ./install.sh
#
# Opciones:
#   --user        instala solo para tu usuario en ~/.local (por defecto)
#   --system      instala para todos en /opt/aidyc/aidypaint + /usr/local/bin (pide sudo)
#   --default     además, abre las imágenes con el visor de AidyPaint (solo tu usuario)
#   --no-deps     no intenta instalar GTK, PyGObject, Cairo ni Pillow
#   --ref REF     rama o tag a descargar cuando no hay copia local (por defecto: main)
set -euo pipefail

REPO="aidycsolutions-ctrl/aidypaint"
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
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# --- Fuente: carpeta local o descarga del repo ----------------------------
SRC=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [[ -z "$SRC" || ! -f "$SRC/aidypaint/__main__.py" ]]; then
  command -v curl >/dev/null 2>&1 || { echo "Falta curl para descargar AidyPaint." >&2; exit 1; }
  say "Descargando AidyPaint ($REF)…"
  mkdir "$TMP/src"
  curl -fsSL "https://github.com/${REPO}/archive/${REF}.tar.gz" | tar -xz -C "$TMP/src"
  SRC="$(find "$TMP/src" -mindepth 1 -maxdepth 1 -type d | head -n1)"
  [[ -f "$SRC/aidypaint/__main__.py" ]] || { echo "La descarga no contiene AidyPaint." >&2; exit 1; }
fi

SUDO=""
[[ "$(id -u)" == 0 ]] || SUDO="sudo"

# --- Dependencias ----------------------------------------------------------
has_required() {
  python3 - 2>/dev/null <<'PY'
import cairo, gi
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gtk, PangoCairo
PY
}
has_pillow() { python3 -c 'import PIL' 2>/dev/null; }

# </dev/null: con «curl | bash» el gestor de paquetes se comería este script.
pkg() { $SUDO "$@" </dev/null || true; }

install_deps() {
  say "Instalando las dependencias que faltan…"
  if command -v apt-get >/dev/null 2>&1; then
    pkg apt-get update -qq
    pkg apt-get install -y python3 python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0
    # Aparte: lo opcional no debe impedir lo demás.
    pkg apt-get install -y python3-pil librsvg2-common
  elif command -v dnf >/dev/null 2>&1; then
    pkg dnf install -y python3 python3-gobject python3-cairo gtk3
    pkg dnf install -y python3-pillow
  elif command -v pacman >/dev/null 2>&1; then
    pkg pacman -S --needed --noconfirm python python-gobject python-cairo gtk3
    pkg pacman -S --needed --noconfirm python-pillow librsvg
  elif command -v zypper >/dev/null 2>&1; then
    pkg zypper --non-interactive install python3 python3-gobject python3-gobject-Gdk python3-pycairo typelib-1_0-Gtk-3_0
    pkg zypper --non-interactive install python3-Pillow
  else
    warn "Gestor de paquetes no reconocido. Instala a mano: python3, PyGObject, pycairo y GTK 3 (Pillow es opcional)."
  fi
}

if [[ "$DEPS" == 1 ]] && ! { has_required && has_pillow; }; then
  install_deps
fi
has_required || warn "Faltan GTK 3, PyGObject o pycairo: AidyPaint no abrirá hasta instalarlos."
has_pillow || warn "Sin Pillow: no podrá exportar GIF y quizá no abra WebP."

# --- Instalación -----------------------------------------------------------
if [[ "$SYSTEM" == 1 ]]; then
  APP_DIR="/opt/aidyc/aidypaint"
  BIN_DIR="/usr/local/bin"
  SHARE="/usr/share"
  RUN="$SUDO"
  if dpkg-query -W -f='${Status}' aidypaint 2>/dev/null | grep -q "install ok"; then
    echo "AidyPaint ya está instalado como paquete .deb: actualízalo con el .deb nuevo." >&2
    exit 1
  fi
else
  SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  APP_DIR="$SHARE/aidypaint"
  BIN_DIR="$HOME/.local/bin"
  RUN=""
fi

say "Instalando en $APP_DIR"
$RUN rm -rf "${APP_DIR:?}/aidypaint"
$RUN install -d -m 0755 "$APP_DIR/aidypaint" "$BIN_DIR" "$SHARE/applications" "$SHARE/pixmaps"
$RUN install -m 0644 "$SRC"/aidypaint/*.py "$APP_DIR/aidypaint/"
$RUN install -m 0644 "$SRC/aidypaint.png" "$SRC/README.md" "$SRC/LICENSE" "$APP_DIR/"
$RUN install -m 0644 "$SRC/aidypaint.png" "$SHARE/pixmaps/aidypaint.png"
$RUN install -m 0755 "$SRC/uninstall.sh" "$APP_DIR/uninstall.sh"

cat >"$TMP/aidypaint" <<EOF
#!/bin/sh
set -eu
export PYTHONPATH="${APP_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
# No importar .py sueltos de la carpeta desde la que se abre (Python 3.11+).
export PYTHONSAFEPATH=1
exec python3 -m aidypaint "\$@"
EOF
$RUN install -m 0755 "$TMP/aidypaint" "$BIN_DIR/aidypaint"

# Exec con ruta completa: el menú lo encuentra aunque ~/.local/bin no esté en el PATH.
for entry in aidypaint.desktop aidypaint-visor.desktop; do
  sed -e "s|^Exec=aidypaint|Exec=${BIN_DIR}/aidypaint|" -e "s|^TryExec=aidypaint|TryExec=${BIN_DIR}/aidypaint|" \
    "$SRC/$entry" >"$TMP/$entry"
  $RUN install -m 0644 "$TMP/$entry" "$SHARE/applications/$entry"
done

for size in 16 24 32 48 64 128 256 512; do
  $RUN install -D -m 0644 "$SRC/icons/aidypaint-${size}.png" \
    "$SHARE/icons/hicolor/${size}x${size}/apps/aidypaint.png"
done
$RUN gtk-update-icon-cache -f "$SHARE/icons/hicolor" >/dev/null 2>&1 || true
$RUN update-desktop-database "$SHARE/applications" >/dev/null 2>&1 || true

if [[ "$MAKE_DEFAULT" == 1 ]]; then
  say "Las imágenes se abrirán con el visor de AidyPaint"
  python3 -B "$SRC/aidypaint/mime.py" "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list" --force
fi

say "AidyPaint instalado."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR no está en tu PATH; el menú de aplicaciones sí lo encuentra." ;;
esac
echo
echo "  Ábrelo desde el menú de aplicaciones, o ejecuta:  aidypaint"
if [[ "$SYSTEM" == 1 ]]; then
  echo "  Para desinstalar:                                 $APP_DIR/uninstall.sh --system"
else
  echo "  Para desinstalar:                                 $APP_DIR/uninstall.sh"
fi
