#!/usr/bin/env bash
# Instalador de AidyShip para cualquier Linux (no requiere AidyCOS).
#
#   curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidyship/main/install.sh | bash
#
# Opciones:
#   --system      instala en /opt/aidyc/aidyship + /usr/local/bin (pide sudo)
#   --no-deps     no intenta instalar git, gh ni GTK
#   --ref REF     rama o tag a descargar (por defecto: main)
set -euo pipefail

REPO="aidycsolutions-ctrl/aidyship"
REF="main"
SYSTEM=0
DEPS=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --system) SYSTEM=1 ;;
    --user) SYSTEM=0 ;;
    --no-deps) DEPS=0 ;;
    --ref) REF="${2:?falta valor para --ref}"; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }

SUDO=""
if [[ "$(id -u)" != 0 ]]; then
  SUDO="sudo"
fi

# --- Fuente: checkout local o descarga del repo ---------------------------
SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/aidyship/__main__.py" ]]; then
  SRC="$SCRIPT_DIR"
else
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  say "Descargando AidyShip ($REF)…"
  curl -fsSL "https://github.com/${REPO}/archive/${REF}.tar.gz" | tar -xz -C "$TMP"
  SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)"
fi

# --- Dependencias ----------------------------------------------------------
install_deps() {
  if command -v apt-get >/dev/null 2>&1; then
    say "Instalando dependencias (apt)…"
    $SUDO apt-get update -qq || true
    $SUDO apt-get install -y git python3 python3-gi gir1.2-gtk-3.0 libnotify-bin || true
    if ! command -v gh >/dev/null 2>&1; then
      $SUDO apt-get install -y gh || warn "No se pudo instalar 'gh' con apt. Mira https://cli.github.com"
    fi
  elif command -v dnf >/dev/null 2>&1; then
    say "Instalando dependencias (dnf)…"
    $SUDO dnf install -y git python3 python3-gobject gtk3 libnotify gh || true
  elif command -v pacman >/dev/null 2>&1; then
    say "Instalando dependencias (pacman)…"
    $SUDO pacman -S --needed --noconfirm git python python-gobject gtk3 libnotify github-cli || true
  elif command -v zypper >/dev/null 2>&1; then
    say "Instalando dependencias (zypper)…"
    $SUDO zypper --non-interactive install git python3 python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-3_0 libnotify-tools gh || true
  else
    warn "Gestor de paquetes no reconocido. Instala a mano: git, gh, python3, PyGObject y GTK 3."
  fi
}

if [[ "$DEPS" == 1 ]]; then
  install_deps
fi

for bin in git gh python3; do
  command -v "$bin" >/dev/null 2>&1 || warn "Falta '$bin' en el sistema."
done
python3 -c 'import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk' 2>/dev/null \
  || warn "Falta GTK 3 / PyGObject: la ventana (aidyship ui) no abrirá hasta instalarlo."

# --- Instalación -------------------------------------------------------------
if [[ "$SYSTEM" == 1 ]]; then
  APP_DIR="/opt/aidyc/aidyship"
  BIN_DIR="/usr/local/bin"
  SHARE="/usr/share"
  RUN="$SUDO"
else
  APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/aidyship"
  BIN_DIR="$HOME/.local/bin"
  SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  RUN=""
fi

say "Instalando en $APP_DIR"
$RUN rm -rf "${APP_DIR:?}/aidyship"
$RUN install -d -m 0755 "$APP_DIR/aidyship" "$BIN_DIR" "$SHARE/applications" "$SHARE/pixmaps"
$RUN install -m 0644 "$SRC"/aidyship/*.py "$APP_DIR/aidyship/"
$RUN install -m 0644 "$SRC/aidyship.png" "$APP_DIR/aidyship.png"
$RUN install -m 0644 "$SRC/aidyship.png" "$SHARE/pixmaps/aidyship.png"

TMP_WRAPPER="$(mktemp)"
cat >"$TMP_WRAPPER" <<EOF
#!/bin/sh
set -eu
export PYTHONPATH=${APP_DIR}\${PYTHONPATH:+:\$PYTHONPATH}
exec python3 -m aidyship "\$@"
EOF
$RUN install -m 0755 "$TMP_WRAPPER" "$BIN_DIR/aidyship"
rm -f "$TMP_WRAPPER"

TMP_DESKTOP="$(mktemp)"
sed "s|/usr/local/bin/aidyship|${BIN_DIR}/aidyship|g" "$SRC/aidyship.desktop" >"$TMP_DESKTOP"
$RUN install -m 0644 "$TMP_DESKTOP" "$SHARE/applications/aidyship.desktop"
rm -f "$TMP_DESKTOP"

for size in 16 24 32 48 64 128 256 512; do
  if [[ -f "$SRC/icons/aidyship-${size}.png" ]]; then
    $RUN install -D -m 0644 "$SRC/icons/aidyship-${size}.png" \
      "$SHARE/icons/hicolor/${size}x${size}/apps/aidyship.png"
  fi
done
$RUN gtk-update-icon-cache -f "$SHARE/icons/hicolor" >/dev/null 2>&1 || true
$RUN update-desktop-database "$SHARE/applications" >/dev/null 2>&1 || true

# Una sola instalación: al instalar en el sistema se quita la copia de usuario,
# que si no tapa a la de /usr/local/bin en el PATH.
if [[ "$SYSTEM" == 1 ]]; then
  USER_SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
  if grep -qs "$USER_SHARE/aidyship" "$HOME/.local/bin/aidyship"; then
    say "Quitando la copia antigua de usuario (~/.local)…"
    rm -f "$HOME/.local/bin/aidyship"
    rm -rf "${USER_SHARE:?}/aidyship"
    rm -f "$USER_SHARE/pixmaps/aidyship.png"
  fi
  if grep -qs "$HOME/.local/bin/aidyship" "$USER_SHARE/applications/aidyship.desktop"; then
    sed "s|/usr/local/bin/aidyship|${BIN_DIR}/aidyship|g" "$SRC/aidyship.desktop" \
      >"$USER_SHARE/applications/aidyship.desktop"
  fi
fi

say "AidyShip instalado."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR no está en tu PATH. Añádelo o ejecuta: $BIN_DIR/aidyship ui" ;;
esac
echo
echo "  Abre AidyShip desde el menú de aplicaciones, o ejecuta:  aidyship ui"
echo "  Primero conecta tu cuenta con:                          aidyship login"
