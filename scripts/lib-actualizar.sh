# shellcheck shell=bash
# Actualizar en dos etapas: primero se descarga todo (preparar-actualizacion.sh)
# sin tocar el sistema, y solo entonces se aplica, ya sin esperar a la red.
# Lo cargan install-debian-profile.sh y preparar-actualizacion.sh.

# Paquetes que el instalador pide fuera de los módulos de aidycos/modules.
# tests/test_actualizar_etapas.py comprueba que no falte ninguno.
AIDYCOS_APT_PERFIL=(
  ca-certificates curl git python3 python3-pip python3-venv python3-setuptools
  qt6-wayland plymouth plymouth-themes python3-pil
  system-config-printer cups cups-client python3-cups avahi-daemon avahi-utils openssl
  synaptic pkexec polkitd flatpak
  adwaita-icon-theme hicolor-icon-theme adwaita-icon-theme-legacy
  librsvg2-common gvfs-fuse python3-gi-cairo swaybg bluez rfkill xdg-user-dirs
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-gst-plugins-bad-1.0
  gstreamer1.0-nice gstreamer1.0-gtk3 gstreamer1.0-plugins-good
  gstreamer1.0-plugins-bad gstreamer1.0-pulseaudio gstreamer1.0-libav
  gh python3-gi gir1.2-gtk-3.0 libnotify-bin python3-cairo sound-theme-freedesktop
  libarchive-tools 7zip adb python3-qrcode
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

# Lo mínimo para que se vea la barra. Si falta algo, su proceso Qt muere sin
# avisar y el escritorio queda vacío.
AIDYCOS_APT_BARRA=(
  python3-gi python3-gi-cairo python3-cairo python3-numpy gir1.2-gtk-3.0
  gir1.2-gtklayershell-0.1 gir1.2-dbusmenu-gtk3-0.4
  python3-pyqt6 python3-pyqt6.qtqml python3-pyqt6.qtquick qt6-wayland
  qml6-module-qtquick qml6-module-qtquick-controls qml6-module-qtquick-layouts
  qml6-module-qtquick-shapes qml6-module-qtquick-window
  qml6-module-qtquick-templates qml6-module-qtquick-effects
  qml6-module-qtqml-workerscript
  layer-shell-qt qml6-module-org-kde-layershell qt6-svg-plugins
)

# Instala lo que le falte a la barra, uno por uno para que un choque no bloquee
# al resto. Falla si al final no puede arrancar.
aidycos_reparar_barra() {
  local pkg actualizado=0
  for pkg in "${AIDYCOS_APT_BARRA[@]}"; do
    aidycos_pkg_installed "${pkg}" && continue
    echo "A la barra de Jugoo le falta ${pkg}; se instala."
    sudo apt-get install -y --no-install-recommends "${pkg}" && continue
    if [[ "${actualizado}" == 0 ]]; then
      sudo apt-get update || true
      actualizado=1
    fi
    sudo apt-get install -y --no-install-recommends "${pkg}" \
      || sudo apt-get install -y --no-install-recommends -t trixie-backports "${pkg}" \
      || echo "Aviso: no se pudo instalar ${pkg}." >&2
  done
  /usr/bin/python3 -c 'import cairo, gi, numpy
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
import PyQt6.QtQml, PyQt6.QtQuick'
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
    "${real}" apt-get install "${flags[@]}" "${missing[@]}" && exit 0
    # APT cancela el bloque entero si un solo paquete choca (PipeWire de trixie
    # con la librería de backports que trae Hyprland) y la barra se quedaba sin
    # GTK ni Qt. Uno por uno, y con backports el que lo necesite.
    echo "Aviso: APT no pudo con todos a la vez; se instalan uno por uno." >&2
    failed=()
    for pkg in "${missing[@]}"; do
      "${real}" apt-get install "${flags[@]}" "${pkg}" \
        || "${real}" apt-get install "${flags[@]}" -t trixie-backports "${pkg}" \
        || failed+=("${pkg}")
    done
    ((${#failed[@]})) || exit 0
    echo "Aviso: no se pudieron instalar: ${failed[*]}" >&2
    exit 1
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

# git lee Jugoo, AidyCExplorer, AidyCPaint e hyprConfig de las copias ya
# descargadas, sin cambiar las direcciones guardadas en cada checkout. Solo vale
# para este proceso.
aidycos_usar_copias() {
  local repos="$1/repos" hypr="${AIDYCOS_HYPR_REPO:-https://github.com/CarlosJGO/hyprConfig.git}"
  hypr="${hypr%.git}"
  _aidycos_git_redirect "${repos}/jugoo" https://github.com/aidycsolutions-ctrl/jugoo
  if [[ -d "${repos}/aidycexplorer.git" ]]; then
    _aidycos_git_redirect "${repos}/aidycexplorer" https://github.com/aidycsolutions-ctrl/aidycexplorer
  fi
  if [[ -d "${repos}/aidypaint.git" ]]; then
    _aidycos_git_redirect "${repos}/aidypaint" https://github.com/aidycsolutions-ctrl/aidypaint
  fi
  _aidycos_git_redirect "${repos}/hyprConfig" "${hypr}"
  if [[ "${hypr}" == https://github.com/* ]]; then
    _aidycos_git_redirect "${repos}/hyprConfig" "git@github.com:${hypr#https://github.com/}"
  fi
}

# La copia descargada solo vale para el instalador que la preparó.
aidycos_preparado() {
  [[ -n "${1:-}" && -f "$1/listo" && "$(cat "$1/listo")" == "$2" ]]
}

# ------------------------------------------------------ barra de Jugoo y apt
# Nombre único de la barra en D-Bus (:1.42); vacío si no está. No sirve su PID:
# «restart» usa execv y lo conserva, pero cada arranque abre otra conexión.
jugoo_bar_owner() {
  gdbus call --session --timeout 2 --dest org.freedesktop.DBus \
    --object-path /org/freedesktop/DBus \
    --method org.freedesktop.DBus.GetNameOwner com.jugoo.Shell 2>/dev/null \
    | sed -n "s/.*'\(:[0-9.]*\)'.*/\1/p"
}

# Waits for a bar other than OLD_OWNER. Slow PCs need several seconds to start it.
jugoo_bar_back() {
  local old_owner="$1" owner _try
  for _try in $(seq "${JUGOO_RESTART_WAIT:-60}"); do
    owner="$(jugoo_bar_owner)"
    if [[ -n "${owner}" && "${owner}" != "${old_owner}" ]]; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

# Hyprland starts it, as at login: with the session environment and not with
# the low priority of the update. Never in the foreground of the installer.
start_jugoo_bar() {
  local launcher="${HOME}/.local/bin/jugoo"
  local hypr="${HYPR_DIR:-${XDG_CONFIG_HOME:-${HOME}/.config}/hypr}"
  # ventanas.dispatch speaks both configs: with Lua (Hyprland 0.55) a plain
  # «hyprctl dispatch exec» is a syntax error that still exits 0.
  if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" && -f "${hypr}/scripts/ventanas.py" ]] \
    && python3 - "${hypr}/scripts" "${launcher}" <<'PY' >/dev/null 2>&1; then
import shlex, sys
sys.path.insert(0, sys.argv[1])
import ventanas
ventanas.dispatch("exec " + shlex.quote(sys.argv[2]))
PY
    return 0
  fi
  setsid nohup python3 -c 'import os,sys
for fd in range(3, 256):
    try:
        os.close(fd)
    except OSError:
        pass
os.execv(sys.argv[1], sys.argv[1:])' "${launcher}" </dev/null >/dev/null 2>&1 &
  disown || true
}

# La barra de Jugoo anterior al arreglo de su círculo de descargas toma sus
# propias consultas de apt por descargas nuevas y lanza dos más por cada una:
# cientos de apt-get hasta trabar el equipo. El actualizador viejo deja esa
# barra abierta mientras corre el instalador nuevo, así que se cierra antes del
# primer apt-get y vuelve a abrirse al terminar, también si algo falla.
#
#   trap 'aidycos_barra_reabrir || true' EXIT
#   aidycos_barra_cerrar_si_vieja
AIDYCOS_PROC="${AIDYCOS_PROC:-/proc}"
AIDYCOS_BARRA_CERRADA=0

# 0 si la Jugoo de CARPETA no sigue sus propias consultas: ya trae el arreglo,
# o es anterior al círculo de descargas.
aidycos_jugoo_con_arreglo() {
  local paquetes="$1/shell/servicios/descargas/paquetes.py"
  [[ -f "${paquetes}" ]] || return 0
  grep -q '_apt_solo_consulta' "${paquetes}"
}

# Vivo y no zombi. Siempre en el /proc real: es el que ve kill.
_aidycos_vivo() {
  local stat
  stat="$(cat "/proc/$1/stat" 2>/dev/null)" || return 1
  stat="${stat##*) }"
  [[ -n "${stat}" && "${stat:0:1}" != Z ]]
}

_aidycos_argv() {
  tr '\0' ' ' <"${AIDYCOS_PROC}/$1/cmdline" 2>/dev/null || true
}

# Procesos principales de la barra de este usuario. No el --task-watcher, que
# no mira apt, ni el proceso Qt, que es su hijo.
aidycos_barra_pids() {
  local dir pid comm argv
  for dir in "${AIDYCOS_PROC}"/[0-9]*; do
    [[ -O "${dir}" ]] || continue
    pid="${dir##*/}"
    comm="$(cat "${dir}/comm" 2>/dev/null)" || continue
    argv=" $(_aidycos_argv "${pid}")"
    [[ "${argv}" == *" --task-watcher "* ]] && continue
    if [[ "${comm}" == jugoo || "${argv}" == *"/jugoo_aidycos_boot.py "* \
      || "${argv}" =~ \ -m\ shell\ *$ ]] && _aidycos_vivo "${pid}"; then
      echo "${pid}"
    fi
  done
}

# Carpeta de Jugoo de la que se cargó la barra PID.
aidycos_barra_fuente() {
  local fuente
  fuente="$(tr '\0' '\n' <"${AIDYCOS_PROC}/$1/environ" 2>/dev/null \
    | sed -n 's/^AIDYCOS_JUGOO_SOURCE=//p' | head -n 1)"
  [[ -n "${fuente}" ]] || fuente="$(readlink "${AIDYCOS_PROC}/$1/cwd" 2>/dev/null || true)"
  printf '%s\n' "${fuente}"
}

# Hijos de PID que también hay que cerrar: el proceso Qt (lo relanzaría) y las
# consultas de apt que ya lanzó. hyprpaper sigue: es el fondo.
_aidycos_barra_hijos() {
  local dir stat ppid comm
  for dir in "${AIDYCOS_PROC}"/[0-9]*; do
    stat="$(cat "${dir}/stat" 2>/dev/null)" || continue
    stat="${stat##*) }"
    ppid="$(cut -d ' ' -f 2 <<<"${stat}")"
    [[ "${ppid}" == "$1" ]] || continue
    comm="$(cat "${dir}/comm" 2>/dev/null || true)"
    if [[ "${comm}" == apt || "${comm}" == apt-get || " $(_aidycos_argv "${dir##*/}")" == *" -m shell.qt"* ]]; then
      echo "${dir##*/}"
    fi
  done
}

aidycos_barra_cerrar_si_vieja() {
  [[ "${AIDYCOS_BARRA_CERRADA}" == 1 ]] && return 0
  local pid fuente _try
  local -a viejas=() todos=() vivos=()
  for pid in $(aidycos_barra_pids); do
    fuente="$(aidycos_barra_fuente "${pid}")"
    # Sin saber de dónde salió, se cierra: es lo seguro.
    if [[ -n "${fuente}" ]] && aidycos_jugoo_con_arreglo "${fuente}"; then
      continue
    fi
    viejas+=("${pid}")
  done
  ((${#viejas[@]})) || return 0
  echo "La barra de Jugoo se cierra mientras se instalan paquetes (su versión puede trabar el equipo con apt). Vuelve sola al terminar."
  # Antes de cerrarla: la propia barra puede ser la que muestra los avisos.
  if command -v notify-send >/dev/null 2>&1; then
    timeout 5 notify-send -a AidyCOS "AidyCOS" \
      "La barra desaparece mientras se instalan paquetes y vuelve sola al terminar." >/dev/null 2>&1 || true
  fi
  todos=("${viejas[@]}")
  for pid in "${viejas[@]}"; do
    while IFS= read -r fuente; do todos+=("${fuente}"); done < <(_aidycos_barra_hijos "${pid}")
  done
  AIDYCOS_BARRA_CERRADA=1
  # Primero el principal, para que no vuelva a abrir el proceso Qt.
  kill -TERM "${todos[@]}" 2>/dev/null || true
  for _try in $(seq "${AIDYCOS_BARRA_ESPERA:-50}"); do
    vivos=()
    for pid in "${todos[@]}"; do _aidycos_vivo "${pid}" && vivos+=("${pid}"); done
    ((${#vivos[@]})) || return 0
    sleep 0.1
  done
  kill -KILL "${vivos[@]}" 2>/dev/null || true
}

# Solo si la cerró aidycos_barra_cerrar_si_vieja. restart_jugoo_shell no sirve:
# no hace nada si com.jugoo.Shell no está en D-Bus.
aidycos_barra_reabrir() {
  [[ "${AIDYCOS_BARRA_CERRADA}" == 1 ]] || return 0
  AIDYCOS_BARRA_CERRADA=0
  # Si ya se abrió otra (Super+Shift+J), no se duplica.
  [[ -z "$(aidycos_barra_pids)" ]] || return 0
  echo "Se vuelve a abrir la barra de Jugoo."
  start_jugoo_bar
  if command -v gdbus >/dev/null 2>&1 && ! jugoo_bar_back ""; then
    echo "Aviso: la barra de Jugoo no arrancó. Pulsa Super+Shift+J o cierra sesión." >&2
    aidycos_pide sesion "la barra Jugoo no volvió a arrancar"
  fi
}
