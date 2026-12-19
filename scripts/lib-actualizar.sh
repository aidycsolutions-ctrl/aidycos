# shellcheck shell=bash
# Actualizar en dos etapas: primero se descarga todo (preparar-actualizacion.sh)
# sin tocar el sistema, y solo entonces se aplica, ya sin esperar a la red.
# Lo cargan install-debian-profile.sh y preparar-actualizacion.sh.

# Paquetes que el instalador pide fuera de los módulos de aidycos/modules.
# tests/test_actualizar_etapas.py comprueba que no falte ninguno.
AIDYCOS_APT_PERFIL=(
  ca-certificates curl git python3 python3-pip python3-venv python3-setuptools
  qt6-wayland plymouth plymouth-themes python3-pil
  system-config-printer cups-client synaptic pkexec polkitd flatpak
  adwaita-icon-theme hicolor-icon-theme adwaita-icon-theme-legacy
  librsvg2-common gvfs-fuse python3-gi-cairo swaybg bluez rfkill xdg-user-dirs
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-gst-plugins-bad-1.0
  gstreamer1.0-nice gstreamer1.0-gtk3 gstreamer1.0-plugins-good
  gstreamer1.0-plugins-bad gstreamer1.0-pulseaudio gstreamer1.0-libav
  gh python3-gi gir1.2-gtk-3.0 libnotify-bin python3-cairo sound-theme-freedesktop
)
# Estos salen de trixie-backports, junto con Hyprland.
AIDYCOS_APT_BACKPORTS=(
  hyprland xdg-desktop-portal-hyprland hyprland-guiutils hyprpolkitagent
  hyprland-dev pkgconf libpango1.0-dev libpixman-1-dev libudev-dev g++
)

aidycos_cache_dir() {
  printf '%s\n' "${XDG_CACHE_HOME:-${HOME}/.cache}/aidycos/actualizacion"
}

aidycos_pkg_installed() {
  dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null | grep -qx installed
}

# Lo que pide el equipo al terminar: nivel «reiniciar» o «sesion», y el motivo.
aidycos_pide() {
  [[ -n "${AIDYCOS_PIDE_FILE:-}" ]] || return 0
  printf '%s\t%s\n' "$1" "$2" >>"${AIDYCOS_PIDE_FILE}" || true
}

# Antepone un «sudo» que conoce las llamadas de instalar.sh de Jugoo: no repite
# apt-get update ni reinstala (y de paso sube de versión) lo que ya está.
# Con AIDYCOS_APT_LISTA solo apunta lo que falta y no cambia nada del equipo.
aidycos_shims() {
  local dir="$1" real_sudo real_cache real_systemctl
  mkdir -p "${dir}"
  real_sudo="$(command -v sudo || echo /usr/bin/sudo)"
  real_cache="$(command -v apt-cache || echo /usr/bin/apt-cache)"
  real_systemctl="$(command -v systemctl || echo /usr/bin/systemctl)"
  cat >"${dir}/sudo" <<SHIM
#!/usr/bin/env bash
real=$(printf '%q' "${real_sudo}")
SHIM
  cat >>"${dir}/sudo" <<'SHIM'
if [[ "${1:-}" == apt-get ]]; then
  verb="" flags=() missing=()
  for arg in "${@:2}"; do
    if [[ "${arg}" == -* ]]; then
      flags+=("${arg}")
    elif [[ -z "${verb}" ]]; then
      verb="${arg}"
    elif ! dpkg-query -W -f='${db:Status-Status}' "${arg}" 2>/dev/null | grep -qx installed; then
      missing+=("${arg}")
    fi
  done
  [[ "${verb}" != update ]] || exit 0
  if [[ "${verb}" == install ]]; then
    ((${#missing[@]})) || exit 0
    if [[ -n "${AIDYCOS_APT_LISTA:-}" ]]; then
      printf '%s\n' "${missing[@]}" >>"${AIDYCOS_APT_LISTA}"
      exit 0
    fi
    # Igual que se descargaron: sin los recomendados, que habría que bajar.
    [[ -z "${AIDYCOS_PREPARADO:-}" ]] || flags+=(--no-install-recommends)
    exec "${real}" apt-get install "${flags[@]}" "${missing[@]}"
  fi
fi
[[ -z "${AIDYCOS_APT_LISTA:-}" ]] || exit 0
exec "${real}" "$@"
SHIM
  cat >"${dir}/apt-cache" <<SHIM
#!/usr/bin/env bash
real=$(printf '%q' "${real_cache}")
SHIM
  cat >>"${dir}/apt-cache" <<'SHIM'
if [[ "${1:-}" == show && $# == 2 ]]; then
  [[ -z "${AIDYCOS_APT_LISTA:-}" ]] || exit 0
  if dpkg-query -W -f='${db:Status-Status}' "$2" 2>/dev/null | grep -qx installed; then
    exit 0
  fi
fi
exec "${real}" "$@"
SHIM
  cat >"${dir}/systemctl" <<SHIM
#!/usr/bin/env bash
[[ -z "\${AIDYCOS_APT_LISTA:-}" ]] || exit 0
exec $(printf '%q' "${real_systemctl}") "\$@"
SHIM
  chmod 755 "${dir}/sudo" "${dir}/apt-cache" "${dir}/systemctl"
}

_aidycos_git_redirect() {
  local n="${GIT_CONFIG_COUNT:-0}"
  export "GIT_CONFIG_KEY_${n}=url.file://$1.insteadOf" "GIT_CONFIG_VALUE_${n}=$2"
  export GIT_CONFIG_COUNT=$((n + 1))
}

# git lee Jugoo e hyprConfig de las copias ya descargadas, sin cambiar las
# direcciones guardadas en cada checkout. Solo vale para este proceso.
aidycos_usar_copias() {
  local repos="$1/repos" hypr="${AIDYCOS_HYPR_REPO:-https://github.com/CarlosJGO/hyprConfig.git}"
  hypr="${hypr%.git}"
  _aidycos_git_redirect "${repos}/jugoo" https://github.com/aidycsolutions-ctrl/jugoo
  _aidycos_git_redirect "${repos}/hyprConfig" "${hypr}"
  if [[ "${hypr}" == https://github.com/* ]]; then
    _aidycos_git_redirect "${repos}/hyprConfig" "git@github.com:${hypr#https://github.com/}"
  fi
}

# La copia descargada solo vale para el instalador que la preparó.
aidycos_preparado() {
  [[ -n "${1:-}" && -f "$1/listo" && "$(cat "$1/listo")" == "$2" ]]
}
