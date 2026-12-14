#!/usr/bin/env bash
# Desinstala AidyShip (instalación de usuario y/o de sistema).
# Tu configuración (~/.config/aidyship) y tu sesión de gh no se tocan.
set -euo pipefail

SHARE_USER="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$SHARE_USER/aidyship"
rm -f "$HOME/.local/bin/aidyship" "$SHARE_USER/applications/aidyship.desktop" "$SHARE_USER/pixmaps/aidyship.png"
rm -f "$SHARE_USER"/icons/hicolor/*/apps/aidyship.png
update-desktop-database "$SHARE_USER/applications" >/dev/null 2>&1 || true

# Instalación de sistema (install.sh --system o el perfil AidyCOS).
if [[ -d /opt/aidyc/aidyship ]]; then
  SUDO=""
  [[ "$(id -u)" != 0 ]] && SUDO="sudo"
  $SUDO rm -rf /opt/aidyc/aidyship
  if grep -q '/opt/aidyc/aidyship' /usr/local/bin/aidyship 2>/dev/null; then
    $SUDO rm -f /usr/local/bin/aidyship
  fi
  $SUDO rm -f /usr/share/applications/aidyship.desktop /usr/share/pixmaps/aidyship.png
  $SUDO rm -f /usr/share/icons/hicolor/*/apps/aidyship.png
  $SUDO update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi

echo "AidyShip desinstalado. (Tu configuración en ~/.config/aidyship se conserva.)"
