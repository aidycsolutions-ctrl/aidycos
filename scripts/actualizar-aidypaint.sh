#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USER_MODE=0
if [[ "${1:-}" == "--user" ]]; then
  USER_MODE=1
fi

can_sudo() {
  sudo -n true >/dev/null 2>&1
}

if [[ "${USER_MODE}" != 1 ]] && ! can_sudo; then
  echo "Sin sudo no interactivo; instalando en el usuario (~/.local). Usa --user o vuelve a lanzar con sudo."
  USER_MODE=1
fi

install_icons() {
  local dest_root="$1"
  local icon_size
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "$ROOT/packaging/aidypaint/icons/aidypaint-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "$ROOT/packaging/aidypaint/icons/aidypaint-${icon_size}.png" \
        "${dest_root}/icons/hicolor/${icon_size}x${icon_size}/apps/aidypaint.png"
    fi
  done
}

visor_predeterminado() {
  python3 -B "$ROOT/packaging/aidypaint/aidypaint/mime.py" "${XDG_CONFIG_HOME:-${HOME}/.config}/mimeapps.list"
}

if [[ "${USER_MODE}" == 1 ]]; then
  SHARE="${HOME}/.local/share"
  BIN="${HOME}/.local/bin"
  APP_DIR="${SHARE}/aidypaint"
  install -d -m 0755 "${APP_DIR}/aidypaint" "${BIN}" "${SHARE}/applications"
  install -m 0644 "$ROOT/packaging/aidypaint/aidypaint/"*.py "${APP_DIR}/aidypaint/"
  install -m 0644 "$ROOT/packaging/aidypaint/README.md" "${APP_DIR}/README.md"
  if [[ -f "$ROOT/packaging/aidypaint/aidypaint.png" ]]; then
    install -D -m 0644 "$ROOT/packaging/aidypaint/aidypaint.png" "${APP_DIR}/aidypaint.png"
    install -D -m 0644 "$ROOT/packaging/aidypaint/aidypaint.png" "${SHARE}/pixmaps/aidypaint.png"
  fi
  cat >"${BIN}/aidypaint" <<EOF
#!/bin/sh
set -eu
export PYTHONPATH=${APP_DIR}\${PYTHONPATH:+:\$PYTHONPATH}
export PYTHONSAFEPATH=1
exec python3 -m aidypaint "\$@"
EOF
  chmod 0755 "${BIN}/aidypaint"
  install -m 0644 "$ROOT/packaging/aidypaint/aidypaint.desktop" "${SHARE}/applications/aidypaint.desktop"
  install -m 0644 "$ROOT/packaging/aidypaint/aidypaint-visor.desktop" "${SHARE}/applications/aidypaint-visor.desktop"
  visor_predeterminado
  install_icons "${SHARE}"
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f "${SHARE}/icons/hicolor" >/dev/null 2>&1 || true
  fi
  update-desktop-database "${SHARE}/applications" >/dev/null 2>&1 || true
  echo "AidyPaint instalada en el usuario. Asegura PATH con ~/.local/bin y ejecuta: aidypaint ui"
  exit 0
fi

sudo install -d -m 0755 /opt/aidyc/aidypaint/aidypaint
sudo install -m 0644 "$ROOT/packaging/aidypaint/aidypaint/"*.py /opt/aidyc/aidypaint/aidypaint/
sudo install -m 0644 "$ROOT/packaging/aidypaint/README.md" /opt/aidyc/aidypaint/README.md
if [[ -f "$ROOT/packaging/aidypaint/aidypaint.png" ]]; then
  sudo install -D -m 0644 "$ROOT/packaging/aidypaint/aidypaint.png" /opt/aidyc/aidypaint/aidypaint.png
  sudo install -D -m 0644 "$ROOT/packaging/aidypaint/aidypaint.png" /usr/share/pixmaps/aidypaint.png
fi
sudo install -m 0755 "$ROOT/packaging/aidypaint/aidypaint-wrapper" /usr/local/bin/aidypaint
sudo install -m 0644 "$ROOT/packaging/aidypaint/aidypaint.desktop" /usr/share/applications/aidypaint.desktop
install -d "${HOME}/.local/share/applications"
install -m 0644 "$ROOT/packaging/aidypaint/aidypaint.desktop" "${HOME}/.local/share/applications/aidypaint.desktop"
sudo install -m 0644 "$ROOT/packaging/aidypaint/aidypaint-visor.desktop" /usr/share/applications/aidypaint-visor.desktop
install -m 0644 "$ROOT/packaging/aidypaint/aidypaint-visor.desktop" "${HOME}/.local/share/applications/aidypaint-visor.desktop"
visor_predeterminado

for icon_size in 16 24 32 48 64 128 256 512; do
  if [[ -f "$ROOT/packaging/aidypaint/icons/aidypaint-${icon_size}.png" ]]; then
    sudo install -D -m 0644 \
      "$ROOT/packaging/aidypaint/icons/aidypaint-${icon_size}.png" \
      "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidypaint.png"
    install -D -m 0644 \
      "$ROOT/packaging/aidypaint/icons/aidypaint-${icon_size}.png" \
      "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidypaint.png"
  fi
done

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  sudo gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
  gtk-update-icon-cache -f "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
echo "AidyPaint actualizada. Ejecuta: aidypaint ui"
