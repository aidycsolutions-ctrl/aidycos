#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# Llamadas, videollamadas e intercomunicador: GStreamer WebRTC necesita los
# bindings GstWebRTC y el transporte ICE (libnice). Sin ellos no se puede llamar.
call_packages=(gir1.2-gst-plugins-bad-1.0 gstreamer1.0-nice gstreamer1.0-gtk3
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad)
missing_call_packages=()
for package in "${call_packages[@]}"; do
  if ! dpkg-query -W -f='${db:Status-Status}' "${package}" 2>/dev/null | grep -qx installed; then
    missing_call_packages+=("${package}")
  fi
done
if ((${#missing_call_packages[@]})); then
  sudo apt-get install -y --no-install-recommends "${missing_call_packages[@]}" \
    || echo "Aviso: no se instalaron ${missing_call_packages[*]}; las llamadas de AidyChat no funcionarán." >&2
fi
# adb instala AidyC_launcher en los celulares desde AidyChat.
if ! command -v adb >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends adb \
    || echo "Aviso: sin adb, AidyChat no podrá instalar AidyC en un celular." >&2
fi
sudo install -d -m 0755 /opt/aidyc/aidylink/aidylink
sudo install -D -m 0644 "$ROOT/packaging/aidylink/launcher/AidyC_launcher.apk" /opt/aidyc/aidylink/launcher/AidyC_launcher.apk
sudo install -m 0644 "$ROOT/packaging/aidylink/aidylink/"*.py /opt/aidyc/aidylink/aidylink/
sudo install -m 0644 "$ROOT/packaging/aidylink/README.md" /opt/aidyc/aidylink/README.md
sudo install -D -m 0644 "$ROOT/packaging/aidylink/aidylink.service" /usr/lib/systemd/user/aidylink.service
sudo install -D -m 0644 "$ROOT/packaging/aidylink/aidylink.timer" /usr/lib/systemd/user/aidylink.timer
sudo install -m 0755 "$ROOT/packaging/aidylink/aidylink-wrapper" /usr/local/bin/aidylink
sudo install -m 0644 "$ROOT/packaging/aidylink/aidylink.desktop" /usr/share/applications/aidychat.desktop
sudo rm -f /usr/share/applications/aidylink.desktop
install -m 0644 "$ROOT/packaging/aidylink/aidylink.desktop" "${HOME}/.local/share/applications/aidychat.desktop"
rm -f "${HOME}/.local/share/applications/aidylink.desktop"
sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
user_unit_dir="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
wants_dir="${user_unit_dir}/default.target.wants"
install -d "${user_unit_dir}" "${wants_dir}"
install -m 0644 "$ROOT/packaging/aidylink/aidylink.service" "${user_unit_dir}/aidylink.service"
install -m 0644 "$ROOT/packaging/aidylink/aidylink.timer" "${user_unit_dir}/aidylink.timer"
rm -f "${wants_dir}/aidylink.service"
ln -sfn "${user_unit_dir}/aidylink.timer" "${wants_dir}/aidylink.timer"
systemctl --user daemon-reload >/dev/null 2>&1 || true
systemctl --user enable --now aidylink.timer >/dev/null 2>&1 || true
# Una copia vieja en la carpeta del usuario tiene prioridad sobre /opt y taparía
# lo recién instalado. Se aparta, no se borra.
overlay="${HOME}/.local/share/aidycos/aidylink-overlay"
if [[ -d "${overlay}" ]]; then
  apartada="${overlay}.anterior-$(date +%Y%m%d-%H%M%S)"
  mv -n -- "${overlay}" "${apartada}"
  echo "Había una copia anterior de AidyLink que tapaba la actualización; quedó en ${apartada}"
fi
if systemctl --user is-active --quiet aidylink.service; then
  systemctl --user restart aidylink.service >/dev/null 2>&1 || true
fi

# Logos AidyChat (ventana / barra).
sudo rm -f /usr/share/icons/hicolor/scalable/apps/aidychat.svg
for icon_size in 16 24 32 48 64 128 256 512; do
  if [[ -f "$ROOT/packaging/aidylink/icons/aidychat-${icon_size}.png" ]]; then
    sudo install -D -m 0644 \
      "$ROOT/packaging/aidylink/icons/aidychat-${icon_size}.png" \
      "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidychat.png"
    install -D -m 0644 \
      "$ROOT/packaging/aidylink/icons/aidychat-${icon_size}.png" \
      "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidychat.png"
  fi
done
if [[ -f "$ROOT/packaging/aidylink/aidychat.png" ]]; then
  sudo install -D -m 0644 "$ROOT/packaging/aidylink/aidychat.png" /usr/share/pixmaps/aidychat.png
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  sudo gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
  gtk-update-icon-cache -f "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
echo "AidyChat actualizado. Solo debe aparecer AidyChat en el menú."
