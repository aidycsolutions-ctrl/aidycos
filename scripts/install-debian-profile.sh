#!/usr/bin/env bash
# Apply the initial Debian 13 profile used by AidyCOS (without live-image settings).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DRY_RUN=0
NO_REBOOT=0
SOLO_PREPARAR=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --no-reboot) NO_REBOOT=1 ;;
    --preparar) SOLO_PREPARAR=1 ;;
    -h|--help)
      echo "Uso: install-debian-profile.sh [--dry-run] [--no-reboot] [--preparar]"
      echo "  --preparar  descarga lo que necesita la actualización y no cambia nada"
      exit 0 ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

if [[ ! -r /etc/os-release ]]; then echo "No se puede identificar la distribución." >&2; exit 1; fi
# shellcheck disable=SC1091
source /etc/os-release
if [[ "${ID:-}" != debian || "${VERSION_ID:-}" != 13 ]]; then
  echo "Este perfil inicial requiere Debian 13. Detectado: ${PRETTY_NAME:-desconocido}." >&2
  exit 1
fi

if [[ "${DRY_RUN}" == 1 ]]; then
  cat <<'EOF'
Vista previa del perfil AidyCOS para Debian 13:
  * Preparar sudo/curl en instalaciones mínimas (sin escritorio) si hace falta.
  * Verificar fuentes oficiales de Debian y añadir trixie-backports si faltan paquetes.
  * Instalar el conjunto de paquetes del perfil Hyprland/SDDM/Wayland/Jugoo.
  * Instalar AidyC Explorer con Nemo, su icono en GTK y la acción segura para etiquetar USB.
  * Instalar y activar AidyC Print (servicio de impresión; no cambia las colas de CUPS).
  * Instalar la CLI AidyCOS y Jugoo (en ~/.config/jugoo) para el usuario actual.
  * Llevar a ~/.config/jugoo las instalaciones de Jugoo en /opt/aidyc/jugoo y quitar la copia duplicada.
  * Configurar el comprobador diario de actualizaciones de AidyCOS, con confirmación antes de aplicar.
  * Instalar el comando y acceso de menú para buscar actualizaciones Linux de AidyC.
  * Quitar la versión anterior del paquete AidyC si está instalada (conservar sus datos).
  * Instalar AidyChat nativo, icono/acceso de escritorio y daemon de usuario para notificaciones.
  * Instalar AidyShip (commit/push GitHub con gh por usuario), icono de menú y atajo Super+G.
  * Instalar AidyShare (respaldo a AidyCShare del negocio con login AidyC).
  * Instalar Calculadora (aritmética, porcentajes, memoria, historial y científicas) y el atajo Super+K.
  * Instalar AidyCExplorer (de su repositorio en GitHub) como explorador de archivos (Super+E) y abrir las carpetas con él.
  * Instalar AidyCPaint (de su repositorio en GitHub) para dibujar y ver imágenes.
  * Habilitar NetworkManager, UPower y BlueZ para Wi-Fi, batería y Bluetooth de Jugoo.
  * Migrar Wi-Fi de ifupdown (instalador Debian) a NetworkManager para que Jugoo no lo vea como LAN.
  * Instalar librsvg2-common para que los iconos symbolic SVG de Adwaita no salgan como rectángulos.
  * Instalar los ajustes de Jugoo para volumen, fondo de escritorio, iconos y atajos.
  * Sembrar fondo AidyCOS e iconos del escritorio (AidyChat, Firefox, AidyCExplorer, Terminal, Calculadora, paquetes, OnlyOffice).
  * Instalar Firefox ESR como navegador por defecto del perfil.
  * Instalar Synaptic, Flatpak/Flathub y el agente Polkit para descargar OnlyOffice u otras apps.
  * Instalar udisks2/gvfs/gvfs-fuse y aidycos-archivos, que monta las USB y las abre en AidyCExplorer.
  * Quitar Thunar si está instalado (se conserva si otro escritorio, como XFCE, lo necesita).
  * Instalar Bloc de notas para leer y editar archivos de texto.
  * Unificar Descargas/Downloads (XDG) y refrescar la carpeta al terminar descargas del navegador.
  * Instalar botones de cerrar, maximizar y minimizar, y atajos de Hyprland para ventanas y escritorios.
  * Configurar GRUB sin menú, modo gráfico con fallbacks y el splash de Plymouth con logo (apply-aidycos-boot.sh).
  * Preferir la resolución del monitor externo detectado para GRUB/Plymouth cuando exista.
  * Desactivar drop-ins legados de AidyC que vuelvan a mostrar texto de arranque.
  * Seleccionar SDDM y habilitar el arranque gráfico; logo y formulario de acceso en todas las pantallas.
  * Activar NumLock en la pantalla de acceso y en Hyprland (con refuerzo al entrar).
  * Tratar el Intro del teclado numérico (KP_Enter) como Enter.
  * Crear configuración inicial de Hyprland si no existe.
  * Ocultar GRUB y los mensajes de arranque; mostrar el logo en Plymouth y SDDM.
  * Retrasar cups-browsed hasta el entorno gráfico.
  * Instalar el gestor de impresoras y Alt+F4 para el menú de apagado.
  * Crear la cola raw Tickets cuando hay una térmica ESC/POS, para los tickets.
  * Cargar usblp al arranque, desactivar el autosuspend de la Xprinter 0483:070b y dar al usuario del POS el grupo lp.
  * Instalar el comando aidycos-cajon (escribe el pulso ESC/POS en /dev/usb/lp0).
  * Mantener usuario, contraseña y autologin actuales; cambiar el gestor de sesión a SDDM y respaldar los ajustes Hyprland tocados.
  * Instalar el comando y acceso de menú «Quitar AidyCOS» para devolver el sistema anterior.
No se hicieron cambios.
EOF
  exit 0
fi

# Resolve the first interactive desktop user (uid >= 1000), preferring AIDYCOS_USER.
aidycos_target_user() {
  local candidate=""
  if [[ -n "${AIDYCOS_USER:-}" && "${AIDYCOS_USER}" != "root" ]]; then
    if getent passwd "${AIDYCOS_USER}" >/dev/null; then
      printf '%s\n' "${AIDYCOS_USER}"
      return 0
    fi
    echo "AIDYCOS_USER=${AIDYCOS_USER} no existe en el sistema." >&2
    return 1
  fi
  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    printf '%s\n' "${SUDO_USER}"
    return 0
  fi
  candidate="$(getent passwd | awk -F: '$3 >= 1000 && $3 < 65534 && $1 != "nobody" { print $1; exit }')"
  if [[ -n "${candidate}" ]]; then
    printf '%s\n' "${candidate}"
    return 0
  fi
  return 1
}

aidycos_print_sudo_fix() {
  local user_name="$1"
  cat <<EOF >&2
Tu usuario «${user_name}» aún no puede usar sudo.

Como root, ejecuta exactamente esto (copia/pega):

  su -
  apt-get update
  apt-get install -y sudo curl ca-certificates
  usermod -aG sudo ${user_name}
  printf '%s\n' '%sudo ALL=(ALL:ALL) ALL' >/etc/sudoers.d/10-aidycos-sudo
  chmod 440 /etc/sudoers.d/10-aidycos-sudo
  exit
  reboot

Después entra otra vez como «${user_name}» y vuelve a lanzar el instalador.
EOF
}

aidycos_ensure_sudoers_group_rule() {
  local rule_file=/etc/sudoers.d/10-aidycos-sudo
  if [[ -e "${rule_file}" ]]; then
    return 0
  fi
  if grep -RqsE '^[[:space:]]*%sudo[[:space:]]+' /etc/sudoers /etc/sudoers.d 2>/dev/null; then
    return 0
  fi
  printf '%s\n' '%sudo ALL=(ALL:ALL) ALL' >"${rule_file}"
  chmod 440 "${rule_file}"
}

# Root on a minimal Debian: install sudo/curl, enable the user, and re-run as that user.
aidycos_bootstrap_from_root() {
  local target home_dir
  target="$(aidycos_target_user)" || {
    echo "No hay un usuario normal (uid >= 1000). Crea uno y vuelve a ejecutar, o usa AIDYCOS_USER=nombre." >&2
    exit 1
  }
  echo "Instalación mínima detectada (root). Preparando sudo para «${target}»…"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y --no-install-recommends sudo curl ca-certificates
  getent group sudo >/dev/null || groupadd --system sudo
  usermod -aG sudo "${target}"
  aidycos_ensure_sudoers_group_rule
  home_dir="$(getent passwd "${target}" | cut -d: -f6)"
  if [[ -z "${home_dir}" || ! -d "${home_dir}" ]]; then
    echo "No se pudo resolver el HOME de «${target}»." >&2
    exit 1
  fi
  # Solo la descarga temporal de install.sh; un checkout no cambia de dueño.
  if [[ -n "${AIDYCOS_BOOTSTRAP_DIR:-}" && "${ROOT}" == "${AIDYCOS_BOOTSTRAP_DIR}" ]]; then
    chown -R "${target}:" "${ROOT}"
  fi
  # /root no es legible para el usuario: que no herede esa carpeta de trabajo.
  cd "${home_dir}"
  echo "Continuando la instalación como «${target}»…"
  exec runuser -u "${target}" -- \
    env HOME="${home_dir}" USER="${target}" LOGNAME="${target}" \
    bash "${ROOT}/scripts/install-debian-profile.sh" "$@"
}

aidycos_ensure_admin() {
  local me
  me="$(id -un)"

  if [[ "${EUID}" -eq 0 ]]; then
    aidycos_bootstrap_from_root "$@"
    exit 1
  fi

  if ! command -v sudo >/dev/null; then
    aidycos_print_sudo_fix "${me}"
    exit 1
  fi

  if sudo -n true 2>/dev/null; then
    return 0
  fi

  if sudo -v 2>/dev/null; then
    return 0
  fi

  aidycos_print_sudo_fix "${me}"
  exit 1
}

aidycos_ensure_admin "$@"

APT_SOURCES_DIR=/etc/apt/sources.list.d
APT_SOURCES_LIST=/etc/apt/sources.list
STANDARD_SOURCE="${APT_SOURCES_DIR}/aidycos-debian.sources"
BACKPORT_SOURCE="${APT_SOURCES_DIR}/aidycos-backports.sources"

apt_has_candidate() {
  # apt-cache localizes its headings (for example, "Candidato:" in Spanish).
  # Force the stable English field name so source detection works on every locale.
  LC_ALL=C apt-cache policy "$1" 2>/dev/null \
    | awk '/Candidate:/ { if ($2 != "(none)") found=1 } END { exit !found }'
}

apt_has_suite() {
  local package="$1" suite="$2"
  # A package can look available only because it is already installed. Verify
  # that APT has an index entry from the suite needed by the profile.
  LC_ALL=C apt-cache policy "${package}" 2>/dev/null \
    | awk -v suite="${suite}/" 'index($0, suite) { found=1 } END { exit !found }'
}

pkg_installed() {
  dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null | grep -qx installed
}

# Install only packages that are missing. Re-running apt-get install on a
# current profile prints "ya está en su versión más reciente" once per package
# and still solves the whole dependency tree.
apt_install_missing() {
  local suite=""
  if [[ "${1:-}" == "-t" ]]; then
    suite="$2"
    shift 2
  fi
  local -a missing=()
  local pkg
  for pkg in "$@"; do
    if ! pkg_installed "${pkg}"; then
      missing+=("${pkg}")
    fi
  done
  if ((${#missing[@]} == 0)); then
    return 0
  fi
  echo "Instalando paquetes que faltan: ${missing[*]}"
  if [[ -n "${suite}" ]]; then
    sudo apt-get install -y --no-install-recommends -t "${suite}" "${missing[@]}"
  else
    sudo apt-get install -y --no-install-recommends "${missing[@]}"
  fi
}

# On an update install only what is missing: `aidycos install --apply` asks APT
# for the whole list and upgrades everything that has a newer version.
desktop_packages_present() {
  local line
  line="$("${HOME}/.local/bin/aidycos" plan aidyc-desktop 2>/dev/null | sed -n 's/^Paquetes: //p' | head -n1)"
  [[ -n "${line}" && "${line}" != "ninguno" ]] || return 1
  # shellcheck disable=SC2086
  apt_install_missing ${line}
}

# -f rebuilds every icon. On an update, refresh only if files are newer, and
# never rebuild Adwaita (the profile does not edit that theme).
refresh_icon_cache() {
  local as_root="$1" theme="$2"
  [[ -d "${theme}" ]] || return 0
  command -v gtk-update-icon-cache >/dev/null 2>&1 || return 0
  if [[ "${theme}" == */Adwaita && "${PROFILE_REFRESH:-0}" == 1 ]]; then
    return 0
  fi
  local -a cmd=(gtk-update-icon-cache)
  if [[ "${PROFILE_REFRESH:-0}" != 1 ]]; then
    cmd+=(-f)
  fi
  cmd+=("${theme}")
  if [[ "${as_root}" == sudo ]]; then
    sudo "${cmd[@]}" >/dev/null 2>&1 || true
  else
    "${cmd[@]}" >/dev/null 2>&1 || true
  fi
}

# One line per (archive, suite) of the enabled "deb" entries in the given files:
# "host/path suite component…". http/https and a trailing slash do not matter,
# so deb.debian.org over http and https count as the same archive. Plain awk:
# this runs before python3 is guaranteed on a minimal Debian.
apt_source_entries() {
  awk '
    function norm(u) { u = tolower(u); sub(/^[a-z+]+:\/\//, "", u); sub(/\/+$/, "", u); return u }
    function flush(   i, j, nu, ns, us, ss) {
      if (types ~ /(^| )deb( |$)/ && enabled != "no" && uris != "" && suites != "") {
        nu = split(uris, us, " "); ns = split(suites, ss, " ")
        for (i = 1; i <= nu; i++) for (j = 1; j <= ns; j++) print norm(us[i]), ss[j], comps
      }
      types = uris = suites = comps = enabled = ""
    }
    FNR == 1 { flush(); deb822 = (FILENAME ~ /\.sources$/) }
    /^[[:space:]]*#/ { next }
    deb822 {
      if ($0 ~ /^[[:space:]]*$/) { flush(); next }
      if ($0 ~ /^[[:space:]]/) next
      key = tolower($0); sub(/:.*/, "", key)
      val = $0; sub(/^[^:]*:[[:space:]]*/, "", val); sub(/[[:space:]]+$/, "", val)
      if (key == "types") types = val
      else if (key == "uris") uris = val
      else if (key == "suites") suites = val
      else if (key == "components") comps = val
      else if (key == "enabled") enabled = tolower(val)
      next
    }
    $1 == "deb" {
      i = 2
      if ($2 ~ /^\[/) { while (i <= NF && $i !~ /\]$/) i++; i++ }
      c = ""; for (k = i + 2; k <= NF; k++) c = c (c == "" ? "" : " ") $k
      print norm($i), $(i + 1), c
    }
    END { flush() }
  ' "$@"
}

# True when every archive/suite/component of FILE is already provided by
# another APT source, i.e. FILE only makes apt download the same indexes twice
# ("configurado varias veces" warnings and a slower apt-get update).
apt_source_redundant() {
  local file="$1" f
  local -a others=()
  for f in "${APT_SOURCES_LIST}" "${APT_SOURCES_DIR}"/*.list "${APT_SOURCES_DIR}"/*.sources; do
    [[ -f "${f}" && "${f}" != "${file}" ]] && others+=("${f}")
  done
  ((${#others[@]})) || return 1
  awk '
    FILENAME == ARGV[1] { k = $1 " " $2; seen[k] = 1; for (i = 3; i <= NF; i++) have[k " " $i] = 1; next }
    {
      n++; k = $1 " " $2
      if (!(k in seen)) { missing = 1; exit }
      for (i = 3; i <= NF; i++) if (!((k " " $i) in have)) { missing = 1; exit }
    }
    END { exit (missing || n == 0) }
  ' <(apt_source_entries "${others[@]}") <(apt_source_entries "${file}")
}

# Earlier profiles added aidycos-*.sources even when the system already had
# the same Debian archives (for example debian.sources over https). Drop ours
# when it duplicates another source; the other one stays untouched.
prune_redundant_aidycos_sources() {
  local path
  for path in "${STANDARD_SOURCE}" "${BACKPORT_SOURCE}"; do
    [[ -f "${path}" ]] || continue
    apt_source_redundant "${path}" || continue
    sudo rm -f "${path}"
    if [[ -f /var/lib/aidycos/created-apt-sources ]]; then
      sudo sed -i "\\#^${path}\$#d" /var/lib/aidycos/created-apt-sources
    fi
    echo "Fuente APT duplicada quitada: ${path} (ya la da otra fuente del sistema)."
  done
}

ensure_source() {
  local path="$1" content="$2" candidate
  if [[ -e "${path}" ]]; then
    echo "El archivo ${path} ya existe, pero los paquetes requeridos siguen sin candidato APT. No se modificó; revisa ese archivo." >&2
    exit 1
  fi
  # The archive may already be configured and only its index be stale: then
  # the apt-get update that follows is enough, and a copy would duplicate it.
  candidate="$(mktemp --suffix=.sources)"
  printf '%s\n' "${content}" >"${candidate}"
  if apt_source_redundant "${candidate}"; then
    rm -f "${candidate}"
    echo "Las fuentes de Debian ya están configuradas; solo se actualiza el índice de APT."
    return 0
  fi
  rm -f "${candidate}"
  printf '%s\n' "${content}" | sudo tee "${path}" >/dev/null
  sudo install -d -m 0755 /var/lib/aidycos
  printf '%s\n' "${path}" | sudo tee -a /var/lib/aidycos/created-apt-sources >/dev/null
  echo "Fuente APT de AidyCOS añadida: ${path}"
}

# Re-applying an installed profile must not refresh APT twice and then
# reinstall every package that is already current.
PROFILE_REFRESH=0
if [[ -f /var/lib/aidycos/profile-installed ]]; then
  PROFILE_REFRESH=1
  echo "Actualizando AidyCOS: se omite lo que ya coincide."
fi

# shellcheck source=scripts/lib-actualizar.sh
source "${ROOT}/scripts/lib-actualizar.sh"
# Todo se descarga antes de tocar nada; si falla la red, el equipo queda igual.
# aidycos-update ya lo hizo con --preparar; aquí se cubre al actualizador viejo.
if [[ "${PROFILE_REFRESH}" == 1 || "${SOLO_PREPARAR}" == 1 ]]; then
  if [[ "${SOLO_PREPARAR}" == 1 ]] || ! aidycos_preparado "${AIDYCOS_PREPARADO:-}" "${ROOT}"; then
    AIDYCOS_PREPARADO="$(aidycos_cache_dir)"
    if ! nice -n 19 ionice -c 3 bash "${ROOT}/scripts/preparar-actualizacion.sh" "${AIDYCOS_PREPARADO}"; then
      echo "No se pudo descargar la actualización completa; no se cambió nada." >&2
      exit 1
    fi
  fi
  if [[ "${SOLO_PREPARAR}" == 1 ]]; then
    exit 0
  fi
  export AIDYCOS_PREPARADO
  aidycos_usar_copias "${AIDYCOS_PREPARADO}"
  # El escritorio va primero: apt, g++ o initramfs no deben trabar el equipo.
  renice -n 10 -p $$ >/dev/null 2>&1 || true
  ionice -c 2 -n 7 -p $$ >/dev/null 2>&1 || true
else
  unset AIDYCOS_PREPARADO
fi
export AIDYCOS_PIDE_FILE="${XDG_DATA_HOME:-${HOME}/.local/share}/aidycos/update-pide"
mkdir -p "$(dirname "${AIDYCOS_PIDE_FILE}")"
: >"${AIDYCOS_PIDE_FILE}"

# Antes del primer apt-get: una barra de Jugoo sin el arreglo de su círculo de
# descargas lanza apt-get sin fin hasta trabar el equipo. Vuelve al terminar,
# también si la actualización falla o se corta.
trap 'aidycos_barra_reabrir || true' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
aidycos_barra_cerrar_si_vieja

prune_redundant_aidycos_sources

sources_changed=0
indexes_ready=0
if apt_has_suite python3-venv trixie && apt_has_suite libonnxruntime1.21 trixie \
   && apt_has_suite hyprland trixie-backports && apt_has_suite xdg-desktop-portal-hyprland trixie-backports; then
  indexes_ready=1
fi
if [[ "${PROFILE_REFRESH}" != 1 || "${indexes_ready}" != 1 ]]; then
  sudo apt-get update
fi
if ! apt_has_suite python3-venv trixie || ! apt_has_suite libonnxruntime1.21 trixie; then
  ensure_source "${STANDARD_SOURCE}" 'Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg'
  sources_changed=1
fi
if ! apt_has_suite hyprland trixie-backports || ! apt_has_suite xdg-desktop-portal-hyprland trixie-backports; then
  ensure_source "${BACKPORT_SOURCE}" 'Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg'
  sources_changed=1
fi
if [[ "${sources_changed}" == 1 ]]; then
  sudo apt-get update
fi
if ! apt_has_suite python3-venv trixie || ! apt_has_candidate python3-venv; then
  echo "APT aún no encuentra python3-venv. Revisa la conectividad y las fuentes de Debian 13." >&2
  exit 1
fi
if ! apt_has_suite libonnxruntime1.21 trixie; then
  echo "APT no encuentra libonnxruntime1.21 en Debian 13, requerido por PipeWire de backports. Revisa las fuentes oficiales trixie/main." >&2
  exit 1
fi
if ! apt_has_suite hyprland trixie-backports || ! apt_has_suite xdg-desktop-portal-hyprland trixie-backports \
   || ! apt_has_candidate hyprland || ! apt_has_candidate xdg-desktop-portal-hyprland; then
  echo "APT aún no encuentra Hyprland en trixie-backports. Revisa las fuentes de Debian 13." >&2
  exit 1
fi

BOOTSTRAP=(ca-certificates curl git python3 python3-pip python3-venv python3-setuptools)
apt_install_missing "${BOOTSTRAP[@]}"

"${ROOT}/scripts/install-local.sh"
if [[ "${PROFILE_REFRESH}" == 1 ]] && desktop_packages_present; then
  :
else
  "${HOME}/.local/bin/aidycos" install aidyc-desktop --apply
fi
# Keep the per-user launcher/action present on clean installs and AidyCOS updates.
"${ROOT}/scripts/install-aidyc-explorer.sh" --preserve-modified
apt_install_missing -t trixie-backports \
  hyprland xdg-desktop-portal-hyprland hyprland-guiutils hyprpolkitagent
# Jugoo's Qt/QML bar runs on Wayland. Without Qt's QPA plugin the main shell
# starts but hides its GTK window, leaving no visible bar.
apt_install_missing qt6-wayland
apt_install_missing plymouth plymouth-themes
# Polkit agent is required so Synaptic/Flatpak can ask for the admin password in GUI.
POLKIT_AGENT=""
for candidate in \
  /usr/libexec/hyprpolkitagent \
  /usr/lib/x86_64-linux-gnu/libexec/hyprpolkitagent \
  /usr/bin/hyprpolkitagent
do
  if [[ -x "${candidate}" ]]; then
    POLKIT_AGENT="${candidate}"
    break
  fi
done
if [[ -z "${POLKIT_AGENT}" ]]; then
  if apt_has_candidate mate-polkit; then
    sudo apt-get install -y --no-install-recommends mate-polkit
  fi
  if [[ -x /usr/libexec/mate-polkit/polkit-mate-authentication-agent-1 ]]; then
    POLKIT_AGENT=/usr/libexec/mate-polkit/polkit-mate-authentication-agent-1
  fi
fi
if [[ -z "${POLKIT_AGENT}" ]]; then
  POLKIT_AGENT=/usr/libexec/hyprpolkitagent
fi

# Plymouth theme + quiet GRUB are applied together later by apply-aidycos-boot.sh
# (after packages/desktop pieces), so /usr/sbin tools are resolved by absolute path.

SDDM_THEME_DIR=/usr/share/sddm/themes/aidycos
sudo install -d -m 0755 "${SDDM_THEME_DIR}"
sudo install -m 0644 "${ROOT}/packaging/sddm/aidycos/Main.qml" "${SDDM_THEME_DIR}/Main.qml"
sudo install -m 0644 "${ROOT}/packaging/sddm/aidycos/metadata.desktop" "${SDDM_THEME_DIR}/metadata.desktop"
sudo install -m 0644 "${ROOT}/packaging/sddm/aidycos/theme.conf" "${SDDM_THEME_DIR}/theme.conf"
sudo install -m 0644 "${ROOT}/packaging/plymouth/AidyCOS.png" "${SDDM_THEME_DIR}/aidycos.png"

# shellcheck source=scripts/lib-jugoo-home.sh
source "${ROOT}/scripts/lib-jugoo-home.sh"

install_jugoo() {
  local config_home="${XDG_CONFIG_HOME:-${HOME}/.config}"
  # Ruta original de Jugoo, del usuario. Antes se instalaba en /opt/aidyc/jugoo
  # (de root) y convivía con esta: dos copias y carpetas sin permiso de escritura.
  local jugoo_dir="${config_home}/jugoo"
  local jugoo_source_file="${config_home}/aidycos/jugoo-source"
  local jugoo_source
  local staging_dir
  local source_dir configured_source="" jugoo_moved=0
  # La rama de integración sigue el fork de Carlos con los cambios de AidyCOS.
  local jugoo_ref="${AIDYCOS_JUGOO_REF:-main}"
  local data_home="${XDG_DATA_HOME:-${HOME}/.local/share}"
  local jugoo_stamp_file="${data_home}/aidycos/jugoo-deploy-stamp"
  # "<sha de GitHub> <motivo> <checkout>" when GitHub's Jugoo could not be merged
  # into the user's own checkout. aidycos-update and Configuración read it.
  local jugoo_pending_file="${data_home}/aidycos/jugoo-pendiente"
  rm -f "${jugoo_pending_file}"
  local jugoo_stamp=""
  local skip_jugoo_fetch=0

  if [[ -r "${jugoo_source_file}" ]]; then
    IFS= read -r configured_source <"${jugoo_source_file}" || true
  fi
  source_dir="$(jugoo_explicit_source "${AIDYCOS_JUGOO_SOURCE:-}" "${configured_source}" "${jugoo_dir}")"
  jugoo_remove_old_link "${data_home}"
  jugoo_clear_dest_link "${jugoo_dir}"
  if [[ -d "${jugoo_dir}" && -n "$(find "${jugoo_dir}/" ! -user "$(id -un)" -print -quit 2>/dev/null)" ]]; then
    sudo chown -R "$(id -u):$(id -g)" "${jugoo_dir}/"
  fi

  # The bar runs a user checkout somewhere else: bring the bar to ~/.config/jugoo.
  # A development folder stays where it is and the bar follows GitHub instead.
  local jugoo_user_data="${JUGOO_LEGACY_DIR}"
  if [[ -z "${source_dir}" ]] && jugoo_is_user_checkout "${configured_source}" \
    && ! jugoo_same_path "${configured_source}" "${jugoo_dir}" \
    && ! jugoo_same_path "${configured_source}" "${JUGOO_LEGACY_DIR}"; then
    jugoo_adopt_checkout "${configured_source}" "${jugoo_dir}" "${data_home}" "${jugoo_ref}"
    # Notes and profile photos the bar wrote in that folder come along.
    if jugoo_is_tree "${jugoo_dir}"; then
      python3 "${ROOT}/scripts/deploy-jugoo.py" --solo-datos "${configured_source}" "${jugoo_dir}"
    else
      jugoo_user_data="${configured_source}"
    fi
    configured_source="${jugoo_dir}"
    mkdir -p "$(dirname "${jugoo_source_file}")"
    printf '%s\n' "${jugoo_dir}" >"${jugoo_source_file}"
    jugoo_moved=1
    JUGOO_CHANGED=1
  fi

  # ~/.config/jugoo is the user's own checkout: merge GitHub into it. The copy
  # AidyCOS deploys carries a marker and is replaced further below instead.
  if [[ -z "${source_dir}" ]] && jugoo_same_path "${configured_source}" "${jugoo_dir}" \
    && jugoo_is_user_checkout "${jugoo_dir}"; then
    configured_source="${jugoo_dir}"
    local upstream_ref="refs/remotes/aidycos-update/${jugoo_ref}"
    # A checkout that cannot take GitHub's Jugoo on its own (local edits or
    # merge conflicts) is left exactly as it is and the rest of the profile
    # still applies. Returning 1 here used to abort the whole update under
    # set -e: the marker was never written, so Super+Shift+U offered the same
    # update again and again and the profile stayed half applied.
    if git -C "${configured_source}" fetch --quiet \
      https://github.com/aidycsolutions-ctrl/jugoo.git \
      "refs/heads/${jugoo_ref}:${upstream_ref}"; then
      if ! git -C "${configured_source}" merge-base --is-ancestor "${upstream_ref}" HEAD; then
        local upstream_sha pending_reason=""
        upstream_sha="$(git -C "${configured_source}" rev-parse "${upstream_ref}")"
        if [[ -n "$(git -C "${configured_source}" status --porcelain)" ]]; then
          pending_reason="cambios-locales"
          echo "Aviso: el checkout activo de Jugoo (${configured_source}) tiene cambios sin guardar;" >&2
          echo "no se mezcla Jugoo de GitHub (${upstream_sha:0:8}). El resto del perfil sigue." >&2
          echo "Para ponerla al día guardando esos cambios en una rama: aidycos-jugoo-al-dia" >&2
        elif ! git -C "${configured_source}" merge-tree --write-tree --name-only \
          --no-messages HEAD "${upstream_ref}" >/dev/null 2>&1; then
          pending_reason="conflictos"
          echo "Aviso: Jugoo de GitHub (${upstream_sha:0:8}) choca con la integración local en ${configured_source}." >&2
          echo "No se toca el checkout. El resto del perfil sigue. Para poner la barra en Jugoo de GitHub" >&2
          echo "guardando lo tuyo en una rama: aidycos-jugoo-al-dia (o fusiona a mano)." >&2
        elif ! git -C "${configured_source}" merge --no-edit "${upstream_ref}"; then
          git -C "${configured_source}" merge --abort >/dev/null 2>&1 || true
          pending_reason="conflictos"
          echo "Aviso: no se pudo fusionar Jugoo de GitHub (${upstream_sha:0:8}); el checkout quedó como estaba." >&2
          echo "Para ponerla al día guardando lo tuyo en una rama: aidycos-jugoo-al-dia" >&2
        else
          # Merged: the open bar still runs the old modules until it restarts.
          JUGOO_CHANGED=1
        fi
        if [[ -n "${pending_reason}" ]]; then
          mkdir -p "$(dirname "${jugoo_pending_file}")"
          printf '%s %s %s\n' "${upstream_sha}" "${pending_reason}" "${configured_source}" \
            >"${jugoo_pending_file}"
        fi
      fi
    fi
    source_dir="${jugoo_dir}"
    skip_jugoo_fetch=1
  fi

  # Same upstream commit and same overlay: do not clone, deploy, or reinstall.
  if [[ -z "${source_dir}" ]]; then
    local overlay_hash remote_sha
    overlay_hash="$(
      find "${ROOT}/packaging/jugoo-overlay" "${ROOT}/scripts/deploy-jugoo.py" \
        -type f ! -path '*/__pycache__/*' -print0 \
        | sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}'
    )"
    remote_sha="$(
      timeout 20 git ls-remote --heads \
        https://github.com/aidycsolutions-ctrl/jugoo.git "refs/heads/${jugoo_ref}" \
        | awk 'NR==1 {print $1}'
    )" || true
    if [[ -n "${remote_sha}" && -n "${overlay_hash}" ]]; then
      jugoo_stamp="${remote_sha} ${overlay_hash}"
      if [[ -f "${jugoo_dir}/shell/__main__.py" && -f "${jugoo_dir}/${JUGOO_MARKER}" \
         && -f "${jugoo_stamp_file}" \
         && "$(cat "${jugoo_stamp_file}")" == "${jugoo_stamp}" ]]; then
        skip_jugoo_fetch=1
      fi
    fi
  fi

  if [[ "${skip_jugoo_fetch}" == 1 ]]; then
    jugoo_source="${jugoo_dir}"
  else
  staging_dir="$(mktemp -d "${TMPDIR:-/tmp}/aidycos-jugoo.XXXXXX")"
  trap 'rm -rf "${staging_dir}"' RETURN
  jugoo_source="${staging_dir}/jugoo"

  if [[ -n "${source_dir}" ]]; then
    # Git worktrees store .git as a file pointing to the shared Git directory.
    # Accept both regular clones (.git directory) and valid worktrees (.git file).
    if [[ ! -e "${source_dir}/.git" || ! -f "${source_dir}/shell/__main__.py" ]] \
      || ! git -C "${source_dir}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      echo "El checkout configurado de Jugoo no está disponible o no es válido: ${source_dir}" >&2
      return 1
    fi
    source_dir="$(cd "${source_dir}" && pwd -P)"
    echo "AidyCOS usará este checkout solo para esta ejecución: ${source_dir}"
    echo "Se copia a un staging temporal; el overlay no modifica el checkout seleccionado."
    cp -a "${source_dir}" "${jugoo_source}"
  else
    mkdir -p "${config_home}"
    if ! git clone --depth 1 --branch "${jugoo_ref}" \
      https://github.com/aidycsolutions-ctrl/jugoo.git "${jugoo_source}"; then
      echo "No se pudo clonar la rama ${jugoo_ref}; se usa main." >&2
      rm -rf "${jugoo_source}"
      git clone --depth 1 https://github.com/aidycsolutions-ctrl/jugoo.git "${jugoo_source}"
    fi
  fi

  # El fork aidycsolutions-ctrl/jugoo ya trae integrado lo de AidyCOS (antes lo
  # aplicaba packaging/jugoo-overlay/install.py en cada actualización).
  python3 "${ROOT}/scripts/deploy-jugoo.py" --legacy "${jugoo_user_data}" \
    "${jugoo_source}" "${jugoo_dir}"
  JUGOO_CHANGED=1
  trap - RETURN
  rm -rf "${staging_dir}"
  fi

  jugoo_dir="$(cd "${jugoo_dir}" && pwd -P)"
  mkdir -p "${config_home}/aidycos"
  printf '%s\n' "${jugoo_dir}" >"${jugoo_source_file}"

  # Dependencias de Jugoo y de los binds de hyprConfig con el instalador de
  # Jugoo, sin preguntas y sin tocar ~/.config/hypr (eso lo hace
  # apply-hypr-config.py). instalar.sh siempre corre apt-get update y reinstala
  # toda la lista: en una actualización eso eran minutos de PC lento sin
  # instalar nada. Solo se ejecuta en la primera instalación, si instalar.sh
  # cambió o si su --dry-run pide un paquete que falta.
  if [[ -f "${jugoo_dir}/instalar.sh" ]]; then
    local deps_stamp_file="${data_home}/aidycos/jugoo-deps-stamp"
    local deps_stamp deps_reason=""
    deps_stamp="$(sha256sum "${jugoo_dir}/instalar.sh" | awk '{print $1}')"
    if [[ "${PROFILE_REFRESH}" != 1 ]]; then
      deps_reason="primera instalación"
    else
      local -a jugoo_pkgs=()
      local jugoo_line jugoo_word jugoo_missing=""
      # Install lines of the dry run ("$ sudo apt-get …"), colors stripped.
      while IFS= read -r jugoo_line; do
        for jugoo_word in ${jugoo_line#*apt-get install}; do
          [[ "${jugoo_word}" == -* ]] || jugoo_pkgs+=("${jugoo_word}")
        done
      done < <(
        bash "${jugoo_dir}/instalar.sh" --si --opcionales --sin-hypr --dry-run </dev/null 2>/dev/null \
          | sed 's/\x1b\[[0-9;]*m//g' | grep -E '^\$ .*apt-get install ' || true
      )
      if ((${#jugoo_pkgs[@]} == 0)); then
        deps_reason="no se pudo leer su lista de paquetes"
      else
        for jugoo_word in "${jugoo_pkgs[@]}"; do
          pkg_installed "${jugoo_word}" || jugoo_missing+=" ${jugoo_word}"
        done
        [[ -z "${jugoo_missing}" ]] || deps_reason="faltan:${jugoo_missing}"
      fi
      # A changed instalar.sh may enable new services. With no stamp yet (an
      # install from before this check) and nothing missing, just record it.
      if [[ -z "${deps_reason}" && -f "${deps_stamp_file}" \
         && "$(cat "${deps_stamp_file}")" != "${deps_stamp}" ]]; then
        deps_reason="instalar.sh cambió"
      fi
    fi
    if [[ -n "${deps_reason}" ]]; then
      echo "Dependencias de Jugoo y Hyprland (instalar.sh; ${deps_reason})…"
      local shims
      shims="$(mktemp -d)"
      aidycos_shims "${shims}"
      if PATH="${shims}:${PATH}" bash "${jugoo_dir}/instalar.sh" --si --opcionales --sin-hypr </dev/null; then
        mkdir -p "$(dirname "${deps_stamp_file}")"
        printf '%s\n' "${deps_stamp}" >"${deps_stamp_file}"
      else
        echo "Aviso: instalar.sh de Jugoo no pudo instalar todas las dependencias." >&2
      fi
      rm -rf "${shims}"
    else
      echo "Dependencias de Jugoo y Hyprland ya instaladas; se omite instalar.sh."
      mkdir -p "$(dirname "${deps_stamp_file}")"
      printf '%s\n' "${deps_stamp}" >"${deps_stamp_file}"
    fi
  fi

  if ! aidycos_reparar_barra; then
    echo "Aviso: a la barra de Jugoo le faltan dependencias; puede no aparecer." >&2
  fi

  # Parche de iconos AidyC/AidyChat en Jugoo sin tocar /opt si el overlay ya lo trajo.
  install -d "${HOME}/.local/share/aidycos/patches"
  install -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/icons.py" \
    "${HOME}/.local/share/aidycos/patches/icons.py"
  # Session menu (Cancel/Esc + short Alt+F4 grace) loads via boot without rewriting /opt.
  if [[ -f "${ROOT}/packaging/jugoo-overlay/shell/popup_handle.py" ]]; then
    install -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/popup_handle.py" \
      "${HOME}/.local/share/aidycos/patches/popup_handle.py"
  fi
  if [[ -f "${ROOT}/packaging/jugoo-overlay/shell/widgets/barra/power.py" ]]; then
    install -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/widgets/barra/power.py" \
      "${HOME}/.local/share/aidycos/patches/power.py"
  fi
  if [[ -f "${ROOT}/packaging/jugoo-overlay/shell/widgets/aplicaciones/launcher.py" ]]; then
    install -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/widgets/aplicaciones/launcher.py" \
      "${HOME}/.local/share/aidycos/patches/launcher.py"
  fi
  # ~/.config/jugoo es del usuario: nunca con sudo, o quedarían archivos de root.
  local overlay_file
  for overlay_file in bar_icons.py user_icon_paths.py; do
    if cmp -s "${ROOT}/packaging/jugoo-overlay/shell/${overlay_file}" \
      "${jugoo_dir}/shell/${overlay_file}"; then
      continue
    fi
    install -D -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/${overlay_file}" \
      "${jugoo_dir}/shell/${overlay_file}"
  done
  if [[ -f "${ROOT}/packaging/jugoo-overlay/patches/jugoo_aidycos_boot.py" ]]; then
    install -m 0644 "${ROOT}/packaging/jugoo-overlay/patches/jugoo_aidycos_boot.py" \
      "${HOME}/.local/share/aidycos/patches/jugoo_aidycos_boot.py"
  fi
  if [[ -f "${ROOT}/packaging/jugoo-overlay/shell/runtime_relaunch.py" ]]; then
    install -m 0644 "${ROOT}/packaging/jugoo-overlay/shell/runtime_relaunch.py" \
      "${HOME}/.local/share/aidycos/patches/runtime_relaunch.py"
  fi
  install -D -m 0644 "${ROOT}/packaging/jugoo-overlay/aidyc.desktop" "${HOME}/.local/share/applications/aidyc.desktop"
  # Logo AidyC en hicolor + lanzador que marca WM_CLASS/icono sin recompilar AidyC.
  sudo install -d -m 0755 /usr/local/libexec/aidycos /usr/share/pixmaps
  if [[ -f "${ROOT}/packaging/aidyc/aidyc.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidyc/aidyc.png" /usr/share/pixmaps/aidyc.png
  elif [[ -f /opt/aidyc/AidyC/Aidylogo.png ]]; then
    sudo install -D -m 0644 /opt/aidyc/AidyC/Aidylogo.png /usr/share/pixmaps/aidyc.png
  fi
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyc/icons/aidyc-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidyc/icons/aidyc-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyc.png"
      install -D -m 0644 \
        "${ROOT}/packaging/aidyc/icons/aidyc-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyc.png"
    fi
  done
  sudo install -m 0755 "${ROOT}/packaging/aidyc/aidyc-wrapper" /usr/local/bin/aidyc
  sudo install -m 0755 "${ROOT}/scripts/aidycos-aidyc-autostart" /usr/local/bin/aidycos-aidyc-autostart
  # Sonido de inicio de sesión: packaging/sounds/aidycsound.<ext> (reemplazable).
  sudo install -m 0755 "${ROOT}/scripts/aidycos-login-sound" /usr/local/bin/aidycos-login-sound
  sudo install -d -m 0755 /usr/share/sounds/aidycos
  sudo rm -f /usr/share/sounds/aidycos/aidycsound.*
  for sound_ext in oga ogg wav flac mp3; do
    if [[ -f "${ROOT}/packaging/sounds/aidycsound.${sound_ext}" ]]; then
      sudo install -m 0644 "${ROOT}/packaging/sounds/aidycsound.${sound_ext}" \
        "/usr/share/sounds/aidycos/aidycsound.${sound_ext}"
      break
    fi
  done
  sudo install -m 0755 "${ROOT}/packaging/aidyc/aidyc-window-brand.py" /usr/local/libexec/aidycos/aidyc-window-brand.py
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
  fi
  # shell --install writes ~/.local/bin/jugoo as the current user. A root-owned
  # leftover there (from an earlier privileged copy) aborts with PermissionError.
  install -d "${HOME}/.local/bin"
  if [[ -e "${HOME}/.local/bin/jugoo" || -L "${HOME}/.local/bin/jugoo" ]]; then
    if [[ ! -O "${HOME}/.local/bin/jugoo" || ! -w "${HOME}/.local/bin/jugoo" ]]; then
      echo "Se elimina ${HOME}/.local/bin/jugoo (no escribible por el usuario) antes de reinstalar Jugoo."
      sudo rm -f "${HOME}/.local/bin/jugoo"
    fi
  fi
  # The other apps still live there; the POS install often leaves it 0700.
  if [[ -d /opt/aidyc ]]; then
    sudo chmod a+rx /opt/aidyc
  fi
  if [[ "${skip_jugoo_fetch}" != 1 || "${jugoo_moved}" == 1 ]]; then
    (cd "${jugoo_dir}" && python3 -m shell --install)
    if [[ -n "${jugoo_stamp}" ]]; then
      install -D -m 0644 /dev/null "${jugoo_stamp_file}"
      printf '%s\n' "${jugoo_stamp}" >"${jugoo_stamp_file}"
    fi
  fi
  # Keep one user launcher for Hyprland, actions and the task watcher.
  local user_launcher="${HOME}/.local/bin/jugoo"
  install -m 0755 "${ROOT}/packaging/jugoo-launcher" "${user_launcher}"
  # Older profiles installed these as root and nothing removed them. When the
  # session PATH lacks ~/.local/bin, «jugoo» and «aidycos-update» ran those
  # copies: the old launcher starts the bar from /opt/aidyc/jugoo, which this
  # update deletes, so the bar did not come back. Only our own copies go.
  local stale stale_marker
  for stale in /usr/local/bin/jugoo /usr/local/bin/aidycos-update; do
    [[ -f "${stale}" ]] || continue
    case "${stale}" in
      */jugoo) stale_marker='JUGOO_BUS_NAME=com.jugoo.Shell' ;;
      *) stale_marker='aidycsolutions-ctrl/aidycos' ;;
    esac
    if grep -qF "${stale_marker}" "${stale}" 2>/dev/null; then
      sudo rm -f -- "${stale}"
      echo "Se quitó la copia vieja ${stale} (la vigente está en ~/.local/bin)."
    fi
  done
  local service_dir="${config_home}/systemd/user/jugoo-task-watcher.service.d"
  local service_dropin="${service_dir}/aidycos.conf"
  local service_src="${ROOT}/packaging/systemd/jugoo-task-watcher.service.d/aidycos.conf"
  local service_changed=0
  if [[ ! -f "${service_dropin}" ]] || ! cmp -s "${service_src}" "${service_dropin}"; then
    install -D -m 0644 "${service_src}" "${service_dropin}"
    service_changed=1
  fi
  # Retire previous per-user source overrides after preserving them outside
  # systemd's *.conf scan. The canonical drop-in and launcher now own routing.
  for legacy in aidycos-user-jugoo.conf zz-aidycos-source.conf; do
    if [[ -f "${service_dir}/${legacy}" ]]; then
      mkdir -p "${service_dir}/aidycos-legacy"
      mv -n "${service_dir}/${legacy}" "${service_dir}/aidycos-legacy/${legacy}"
      service_changed=1
    fi
  done
  # The bar runs as a user service that brings it back if it crashes. Not
  # enabled: ~/.local/bin/jugoo starts it when Hyprland runs it at login.
  local bar_unit="${config_home}/systemd/user/jugoo-barra.service"
  local bar_unit_changed=0
  if [[ ! -f "${bar_unit}" ]] || ! cmp -s "${ROOT}/packaging/systemd/jugoo-barra.service" "${bar_unit}"; then
    install -D -m 0644 "${ROOT}/packaging/systemd/jugoo-barra.service" "${bar_unit}"
    bar_unit_changed=1
  fi
  if [[ "${service_changed}" == 1 || "${bar_unit_changed}" == 1 ]]; then
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  fi
  if [[ "${service_changed}" == 1 ]]; then
    systemctl --user try-restart jugoo-task-watcher.service >/dev/null 2>&1 || true
  fi
  # hyprbars is owned by AidyCOS (packaging/hyprland/setup-hyprbars.sh) and runs
  # after the ventanas scripts are installed further below — Jugoo upstream does
  # not ship setup-hyprbars on the branches we clone.
}

# The running bar keeps the Python modules it imported at login. Updating the
# active Jugoo checkout (or new boot patches) changes nothing on screen until
# the bar restarts, so updates looked "not applied" until Super+Shift+J or a
# new session. Track it here and restart it hot after Hyprland reloads.
JUGOO_CHANGED=0
jugoo_patches_hash() {
  local dir="${XDG_DATA_HOME:-${HOME}/.local/share}/aidycos/patches"
  [[ -d "${dir}" ]] || return 0
  find "${dir}" -type f ! -path '*/__pycache__/*' -print0 \
    | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}'
}
_jugoo_patches_before="$(jugoo_patches_hash)"
install_jugoo
if [[ "$(jugoo_patches_hash)" != "${_jugoo_patches_before}" ]]; then
  JUGOO_CHANGED=1
fi
unset _jugoo_patches_before

# Voz de Jugoo (Super+I): Vosk + modelo español en ~/.local/share/waybar-shell.
# No es esencial para el escritorio: sin red, el perfil sigue y se avisa.
sudo install -m 0755 "${ROOT}/scripts/aidycos-voice-setup" /usr/local/bin/aidycos-voice-setup
sudo install -m 0755 "${ROOT}/scripts/aidycos-voz-aprender" /usr/local/bin/aidycos-voz-aprender
# En una actualización ya lo intentó la etapa de descarga.
if [[ -z "${AIDYCOS_PREPARADO:-}" ]] && ! "${ROOT}/scripts/aidycos-voice-setup"; then
  echo "Aviso: la voz (Super+I) no quedó lista; ejecuta aidycos-voice-setup con internet." >&2
fi

# Separate AidyC updater: the dock icon opens an installed copy, so updates
# need an explicit launcher that checks GitHub and compares Debian versions.
sudo install -m 0755 "${ROOT}/scripts/aidyc-update" /usr/local/bin/aidyc-update
# The Jugoo fork no longer carries the helper; ship our own.
sudo install -D -m 0644 \
  "${ROOT}/packaging/jugoo-overlay/shell/servicios/aplicaciones/aidyc_install.py" \
  /usr/local/libexec/aidycos/aidyc_install.py
sudo install -m 0755 "${ROOT}/scripts/aidycos-onlyoffice" /usr/local/bin/aidycos-onlyoffice
sudo install -m 0755 "${ROOT}/scripts/aidycos-cajon" /usr/local/bin/aidycos-cajon
# Solo se instala: en la caja se activa a mano (sudo aidycos-termica-rapida activar).
# No activarlo aquí hasta comprobar en una caja que el cajón abre siempre con la
# marca puesta y con el AidyC que antepone 64 ceros al pulso.
sudo install -m 0755 "${ROOT}/scripts/aidycos-termica-rapida" /usr/local/bin/aidycos-termica-rapida
install -D -m 0755 "${ROOT}/scripts/aidycos-cajon" "${HOME}/.local/bin/aidycos-cajon"
# Pone al día la barra cuando su checkout no aceptó Jugoo de GitHub solo.
install -D -m 0755 "${ROOT}/scripts/aidycos-jugoo-al-dia" "${HOME}/.local/bin/aidycos-jugoo-al-dia"

# Xprinter STMicro 0483:070b: CUPS/libusb dejan el endpoint en STALL.
# usblp + sin autosuspend permite escribir ESC/POS en /dev/usb/lp* sin sudo.
install_xprinter_cash_drawer() {
  local pos_user="${USER}"
  local modules_file=/etc/modules-load.d/usblp.conf
  local udev_file=/etc/udev/rules.d/99-xprinter-nosuspend.rules
  local rule='ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0483", ATTR{idProduct}=="070b", MODE="0666", TEST=="power/control", ATTR{power/control}="on"'

  if [[ ! -f "${modules_file}" ]] || ! grep -qx 'usblp' "${modules_file}"; then
    printf '%s\n' 'usblp' | sudo tee "${modules_file}" >/dev/null
  fi
  if ! sudo modprobe usblp; then
    echo "Aviso: no se pudo cargar el módulo usblp." >&2
  fi
  if [[ ! -f "${udev_file}" ]] || ! grep -qxF "${rule}" "${udev_file}"; then
    printf '%s\n' "${rule}" | sudo tee "${udev_file}" >/dev/null
    # Only this printer, and only when the rule is new: a bare "udevadm trigger"
    # replayed every device of the PC on each update.
    if ! sudo udevadm control --reload-rules \
      || ! sudo udevadm trigger --action=add --subsystem-match=usb \
        --attr-match=idVendor=0483 --attr-match=idProduct=070b; then
      echo "Aviso: no se pudieron recargar las reglas udev de la Xprinter." >&2
    fi
  fi
  if getent group lp >/dev/null 2>&1; then
    if ! id -nG "${pos_user}" 2>/dev/null | tr ' ' '\n' | grep -qx lp; then
      sudo usermod -aG lp "${pos_user}"
      echo "Usuario ${pos_user} añadido al grupo lp (cierra sesión para escribir /dev/usb/lp0)."
      aidycos_pide sesion "permiso para el cajón de dinero"
    fi
  else
    echo "Aviso: el grupo lp no existe; el cajón no podrá abrirse sin permisos." >&2
  fi
}
install_xprinter_cash_drawer
sudo install -m 0755 "${ROOT}/scripts/uninstall-debian-profile.sh" /usr/local/bin/aidycos-uninstall
install -D -m 0755 "${ROOT}/scripts/uninstall-debian-profile.sh" \
  "${HOME}/.local/bin/aidycos-uninstall"
install -D -m 0644 "${ROOT}/packaging/applications/aidyc-update.desktop" \
  "${HOME}/.local/share/applications/aidyc-update.desktop"
install -D -m 0644 "${ROOT}/packaging/applications/aidycos-uninstall.desktop" \
  "${HOME}/.local/share/applications/aidycos-uninstall.desktop"
# Friendly Spanish entry for the CUPS printer manager.
install -D -m 0644 "${ROOT}/packaging/applications/aidycos-impresoras.desktop" \
  "${HOME}/.local/share/applications/aidycos-impresoras.desktop"
install -D -m 0644 "${ROOT}/packaging/applications/aidycos-cajon.desktop" \
  "${HOME}/.local/share/applications/aidycos-cajon.desktop"
# Synaptic + OnlyOffice helpers so users can install office and other apps.
install -D -m 0644 "${ROOT}/packaging/applications/aidycos-paquetes.desktop" \
  "${HOME}/.local/share/applications/aidycos-paquetes.desktop"
install -D -m 0644 "${ROOT}/packaging/applications/aidycos-onlyoffice.desktop" \
  "${HOME}/.local/share/applications/aidycos-onlyoffice.desktop"
# Prefer the Flatpak OnlyOffice logo over the generic x-office-document icon.
install_onlyoffice_icons() {
  local src_root="" size src dest name
  for src_root in \
      "${HOME}/.local/share/flatpak/exports/share/icons/hicolor" \
      "/var/lib/flatpak/exports/share/icons/hicolor"; do
    if [[ -f "${src_root}/48x48/apps/org.onlyoffice.desktopeditors.png" ]]; then
      break
    fi
    src_root=""
  done
  [[ -n "${src_root}" ]] || return 0
  for size in 16 24 32 48 64 128 256; do
    src="${src_root}/${size}x${size}/apps/org.onlyoffice.desktopeditors.png"
    [[ -f "${src}" ]] || continue
    for name in org.onlyoffice.desktopeditors ONLYOFFICE aidycos-onlyoffice onlyoffice; do
      dest="${HOME}/.local/share/icons/hicolor/${size}x${size}/apps/${name}.png"
      install -D -m 0644 "${src}" "${dest}"
    done
  done
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
}
install_onlyoffice_icons
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
fi
# Ensure the GUI printer manager is present even on older installs.
if ! command -v system-config-printer >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends system-config-printer cups-client
fi
# Desktop user can add/share printers from Configuración → Impresoras (lpadmin).
if getent group lpadmin >/dev/null 2>&1; then
  if id -nG "${USER}" 2>/dev/null | tr ' ' '\n' | grep -qx lpadmin; then
    :
  else
    sudo usermod -aG lpadmin "${USER}"
    echo "Usuario ${USER} añadido al grupo lpadmin (cierra sesión para aplicarlo)."
    aidycos_pide sesion "permiso para administrar impresoras"
  fi
fi
# Seed + apply the shared printer catalog so other AidyCOS PCs get queues
# without running lpadmin by hand.
printer_catalog_src="${ROOT}/packaging/printers/shared-printers.json"
printer_catalog_dst="${HOME}/.local/share/aidycos/shared-printers.json"
printer_stamp="${HOME}/.local/share/aidycos/printers-stamp"
if [[ -f "${printer_catalog_src}" ]]; then
  printer_hash="$(sha256sum "${printer_catalog_src}" | awk '{print $1}')"
  # force=True rewrites every queue and prints them as "actualizadas" even
  # when the catalog file did not change.
  if [[ -f "${printer_stamp}" && "$(cat "${printer_stamp}")" == "${printer_hash}" \
     && -f "${printer_catalog_dst}" ]]; then
    :
  else
    install -D -m 0644 "${printer_catalog_src}" "${printer_catalog_dst}"
    docs_dir="$(xdg-user-dir DOCUMENTS 2>/dev/null || true)"
    if [[ -n "${docs_dir}" && -d "${docs_dir}" ]]; then
      install -D -m 0644 "${printer_catalog_src}" "${docs_dir}/shared-printers.json"
    fi
    echo "Catálogo de impresoras AidyCOS listo en ${printer_catalog_dst}"
    if [[ -f "${ROOT}/scripts/apply-shared-printers.py" ]]; then
      if python3 "${ROOT}/scripts/apply-shared-printers.py" "${printer_catalog_dst}"; then
        printf '%s\n' "${printer_hash}" >"${printer_stamp}"
        echo "Impresoras compartidas aplicadas desde el catálogo AidyCOS."
      else
        echo "Aviso: no se pudieron aplicar las impresoras del catálogo (¿CUPS/lpadmin?)." >&2
      fi
    fi
  fi
fi
# Raw ESC/POS queue for the cash drawer. No-op when this PC has no ticket printer.
escpos_src="${ROOT}/packaging/printers/escpos.json"
escpos_dst="${HOME}/.local/share/aidycos/escpos.json"
if [[ -f "${escpos_src}" && ! -f "${escpos_dst}" ]]; then
  install -D -m 0644 "${escpos_src}" "${escpos_dst}"
fi
if [[ -f "${ROOT}/scripts/apply-escpos-printer.py" ]]; then
  if ! python3 "${ROOT}/scripts/apply-escpos-printer.py"; then
    echo "Aviso: no se pudo preparar la cola raw del cajón (Tickets)." >&2
  fi
fi
# AidyC Print: servicio de impresión de AidyCOS (usuario de sistema aidyc-print).
# Solo lee CUPS y envía trabajos: no toca Tickets, el papel ni el cajón.
# Si falla, el perfil sigue; conserva configuración e historial al actualizar.
apt_install_missing cups cups-client python3-cups avahi-daemon avahi-utils openssl
aidyc_print_group_before=0
if id -nG "${USER}" 2>/dev/null | tr ' ' '\n' | grep -qx aidyc-print; then
  aidyc_print_group_before=1
fi
if ! bash "${ROOT}/scripts/install-aidyc-print.sh" --user "${USER}"; then
  echo "Aviso: AidyC Print no quedó activo. Revisa: journalctl -u aidyc-print -n 50" >&2
fi
if [[ "${aidyc_print_group_before}" == 0 ]] && getent group aidyc-print >/dev/null 2>&1; then
  aidycos_pide sesion "permiso para usar AidyC Print"
fi
# Keep Synaptic/Flatpak available on older profiles that predate the module list.
if ! command -v synaptic >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends synaptic pkexec polkitd
fi
if ! command -v flatpak >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends flatpak
fi
# Firefox ESR is the default browser; older profiles only seeded the desktop icon.
if ! command -v firefox-esr >/dev/null 2>&1 && ! command -v firefox >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends firefox-esr
fi
if ! dpkg-query -W -f='${db:Status-Status}' adwaita-icon-theme 2>/dev/null | grep -qx installed; then
  sudo apt-get install -y --no-install-recommends adwaita-icon-theme hicolor-icon-theme
fi
# Adwaita 48 moved fullcolor app icons (system-software-update / -install) to
# AdwaitaLegacy; apt only Suggests that package, so install it explicitly.
if ! dpkg-query -W -f='${db:Status-Status}' adwaita-icon-theme-legacy 2>/dev/null | grep -qx installed; then
  sudo apt-get install -y --no-install-recommends adwaita-icon-theme-legacy
fi
# --no-install-recommends skips Adwaita's SVG loader; Jugoo then shows empty rectangles.
for pkg in librsvg2-common gvfs-fuse python3-gi-cairo; do
  if ! dpkg-query -W -f='${db:Status-Status}' "${pkg}" 2>/dev/null | grep -qx installed; then
    sudo apt-get install -y --no-install-recommends "${pkg}"
  fi
done
aidycos_icon_source="${ROOT}/packaging/jugoo-overlay/shell/assets/bar-icons"
if [[ ! -f "${aidycos_icon_source}/index.theme" ]]; then
  echo "Falta el tema de iconos empaquetado por AidyCOS: ${aidycos_icon_source}" >&2
  exit 1
fi
sudo install -d -m 0755 /usr/share/icons/AidyCOS
sudo cp -a "${aidycos_icon_source}/." /usr/share/icons/AidyCOS/
refresh_icon_cache sudo /usr/share/icons/AidyCOS
# Wallpaper UI (Configuración → Tema → Escritorio) needs swaybg on Wayland.
if ! command -v swaybg >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends swaybg
fi
if command -v flatpak >/dev/null 2>&1; then
  if ! flatpak --system remotes --columns=name 2>/dev/null | grep -qx flathub; then
    sudo flatpak remote-add --if-not-exists flathub \
      https://dl.flathub.org/repo/flathub.flatpakrepo >/dev/null 2>&1 || true
  fi
  if ! flatpak --user remotes --columns=name 2>/dev/null | grep -qx flathub; then
    flatpak --user remote-add --if-not-exists flathub \
      https://dl.flathub.org/repo/flathub.flatpakrepo >/dev/null 2>&1 || true
  fi
fi
# Seed wallpaper/icons after .desktop helpers exist (OnlyOffice, Synaptic, AidyChat).
python3 "${ROOT}/scripts/seed-desktop-defaults.py" || true
# GTK apps need an explicit icon theme on minimal Hyprland sessions.
# Also force minimize/maximize/close: GNOME/libadwaita CSD often hides minimize
# under the default decoration layout, and those apps skip hyprbars.
GTK3_SETTINGS="${XDG_CONFIG_HOME:-${HOME}/.config}/gtk-3.0/settings.ini"
GTK4_SETTINGS="${XDG_CONFIG_HOME:-${HOME}/.config}/gtk-4.0/settings.ini"
ensure_gtk_setting() {
  local gtk_settings="$1" key="$2" value="$3"
  mkdir -p "$(dirname "${gtk_settings}")"
  if [[ ! -f "${gtk_settings}" ]]; then
    printf '[Settings]\n%s=%s\n' "${key}" "${value}" >"${gtk_settings}"
    return
  fi
  if grep -qE "^[[:space:]]*${key}[[:space:]]*=" "${gtk_settings}"; then
    sed -i -E "s|^[[:space:]]*${key}[[:space:]]*=.*|${key}=${value}|" "${gtk_settings}"
  elif grep -qE '^[[:space:]]*\[Settings\]' "${gtk_settings}"; then
    sed -i "/^[[:space:]]*\[Settings\]/a ${key}=${value}" "${gtk_settings}"
  else
    printf '\n[Settings]\n%s=%s\n' "${key}" "${value}" >>"${gtk_settings}"
  fi
}
for gtk_settings in "${GTK3_SETTINGS}" "${GTK4_SETTINGS}"; do
  ensure_gtk_setting "${gtk_settings}" "gtk-icon-theme-name" "AidyCOS"
  ensure_gtk_setting "${gtk_settings}" "gtk-theme-name" "Adwaita"
  ensure_gtk_setting "${gtk_settings}" "gtk-decoration-layout" "icon:minimize,maximize,close"
done
refresh_icon_cache sudo /usr/share/icons/Adwaita
refresh_icon_cache sudo /usr/share/icons/hicolor

# Jugoo's network and battery indicators use NetworkManager and UPower.
# wpasupplicant (+ iw/rfkill/wireless firmware) comes from the aidyc-desktop
# module packages list; do not install a conflicting wpa_supplicant stack here.
# Migrate Debian-installer ifupdown Wi-Fi into NM so the bar does not show "LAN".
bash "${ROOT}/packaging/network/apply-aidycos-network.sh"
sudo systemctl enable --now upower.service

# Bluetooth panel in Jugoo uses BlueZ (bluetoothd). Keep the daemon enabled so
# the control-center toggle / device list works without a separate Blueman UI.
if ! dpkg-query -W -f='${db:Status-Status}' bluez 2>/dev/null | grep -qx installed; then
  sudo apt-get install -y --no-install-recommends bluez rfkill
fi
sudo systemctl enable --now bluetooth.service >/dev/null 2>&1 || true
if command -v rfkill >/dev/null 2>&1; then
  rfkill unblock bluetooth >/dev/null 2>&1 || true
fi
# Seat access for non-root bluetoothctl / BlueZ agent operations.
if getent group bluetooth >/dev/null 2>&1; then
  if ! id -nG "${USER}" | tr ' ' '\n' | grep -qx bluetooth; then
    sudo usermod -aG bluetooth "${USER}" || true
    echo "Usuario ${USER} añadido al grupo bluetooth (hace falta cerrar sesión)."
    aidycos_pide sesion "permiso para Bluetooth"
  fi
fi

# The bar's pet types along by reading /dev/input, which only the input group may
# do. That also lets this user's programs see every key, so it is only for them.
# «id -nG USER» reads /etc/group; plain «id -nG», what this session really has.
# While they differ every update asks again, and for a reboot: after a logout
# systemd --user can stay alive and hand the bar its old groups.
if getent group input >/dev/null 2>&1; then
  input_dado=1
  if ! id -nG "${USER}" | tr ' ' '\n' | grep -qx input; then
    if sudo usermod -aG input "${USER}"; then
      echo "Usuario ${USER} añadido al grupo input: la mascota sigue el teclado (hace falta reiniciar el equipo)."
    else
      input_dado=0
      echo "Aviso: no se pudo añadir ${USER} al grupo input; la mascota no seguirá el teclado." >&2
    fi
  fi
  if [[ "${input_dado}" == 1 ]] && ! id -nG | tr ' ' '\n' | grep -qx input; then
    aidycos_pide reiniciar "permiso para que la mascota siga el teclado"
  fi
fi

# Jugoo volume reads prefer pactl (pipewire-pulse). Without it, the bar can still
# change volume via wpctl but used to show a permanent mute "x". Keep the Pulse
# compatibility socket enabled for the graphical user session.
if dpkg-query -W -f='${db:Status-Status}' pipewire-pulse 2>/dev/null | grep -qx installed; then
  sudo systemctl enable --global pipewire-pulse.socket >/dev/null 2>&1 || true
  systemctl --user enable --now pipewire-pulse.socket pipewire-pulse.service >/dev/null 2>&1 || true
fi

# USB sticks need udisks2 + gvfs + aidycos-archivos, which mounts them.
# A wireless mouse works without this stack (HID); removable storage does not.
sudo install -D -m 0755 \
  "${ROOT}/packaging/archivos/aidycos-archivos.py" \
  /usr/local/bin/aidycos-archivos
# Keep browser downloads on one folder (Descargas/Downloads) and refresh it
# when *.crdownload/*.part finalize so the final file shows up without F5.
sudo install -D -m 0755 \
  "${ROOT}/packaging/archivos/aidycos-download-dir.py" \
  /usr/local/bin/aidycos-download-dir
if ! command -v xdg-user-dirs-update >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends xdg-user-dirs
fi
/usr/local/bin/aidycos-download-dir ensure || true
if getent group plugdev >/dev/null 2>&1; then
  if ! id -nG "${USER}" | tr ' ' '\n' | grep -qx plugdev; then
    sudo usermod -aG plugdev "${USER}" || true
    echo "Se añadió ${USER} al grupo plugdev (hace falta cerrar sesión para USB)."
    aidycos_pide sesion "permiso para memorias USB"
  fi
fi
sudo systemctl enable --now udisks2.service >/dev/null 2>&1 || true

# Remove the previously installed, broken AidyC package once, on the first
# successful profile apply. Later AidyCOS updates must not remove AidyC again.
# `remove` leaves the user's application data in ~/.local/share/AidyC intact.
AIDYC_CLEANUP_MARKER=/var/lib/aidycos/legacy-aidyc-cleaned
if ! sudo test -e "${AIDYC_CLEANUP_MARKER}"; then
  if dpkg-query -W -f='${db:Status-Status}' aidyc 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get remove -y aidyc
    echo "Se quitó el paquete AidyC anterior; sus datos de usuario se conservaron."
  fi
  sudo install -D -m 0644 /dev/null "${AIDYC_CLEANUP_MARKER}"
fi

install_aidylink() {
  local aidylink_dir=/opt/aidyc/aidylink
  local config_home="${XDG_CONFIG_HOME:-${HOME}/.config}"
  local desktop_dir="${HOME}/.local/share/applications"
  local desktop_entry="${ROOT}/packaging/aidylink/aidylink.desktop"
  local user_desktop=""
  local service_dir="${config_home}/systemd/user"
  local wants_dir="${service_dir}/default.target.wants"
  # Llamadas, videollamadas e intercomunicador: webrtcbin necesita los
  # bindings GstWebRTC (gir1.2-gst-plugins-bad) y el transporte ICE de libnice
  # (gstreamer1.0-nice); sin ellos AidyChat no puede llamar. gtk3 muestra el
  # vídeo dentro de la ventana.
  apt_install_missing python3-gi gir1.2-gtk-3.0
  apt_install_missing gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
    gir1.2-gst-plugins-bad-1.0 gstreamer1.0-nice gstreamer1.0-gtk3 \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-pulseaudio \
    || echo "Aviso: faltan paquetes de llamadas; AidyChat abre, pero sin llamadas." >&2
  # adb instala AidyC_launcher en los celulares desde AidyChat.
  apt_install_missing adb python3-qrcode \
    || echo "Aviso: sin adb, AidyChat no podrá instalar AidyC en un celular." >&2
  sudo install -d -m 0755 "${aidylink_dir}/aidylink" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${ROOT}/packaging/aidylink/aidylink/"*.py "${aidylink_dir}/aidylink/"
  sudo install -m 0644 "${ROOT}/packaging/aidylink/README.md" "${aidylink_dir}/README.md"
  sudo install -D -m 0644 "${ROOT}/packaging/aidylink/launcher/AidyC_launcher.apk" "${aidylink_dir}/launcher/AidyC_launcher.apk"
  sudo install -m 0755 "${ROOT}/packaging/aidylink/aidylink-wrapper" /usr/local/bin/aidylink
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidychat.desktop
  # Un solo acceso en el menú: AidyChat. Quitar el .desktop viejo "AidyLink".
  sudo rm -f /usr/share/applications/aidylink.desktop
  # Logo AidyChat (PNG en tamaños hicolor; quitar SVG genérico anterior).
  sudo rm -f /usr/share/icons/hicolor/scalable/apps/aidychat.svg
  local icon_size
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidylink/icons/aidychat-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidylink/icons/aidychat-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidychat.png"
    fi
  done
  if [[ -f "${ROOT}/packaging/aidylink/aidychat.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidylink/aidychat.png" /usr/share/pixmaps/aidychat.png
  fi
  install -d "${desktop_dir}" "${service_dir}" "${wants_dir}"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidychat.desktop"
  rm -f "${desktop_dir}/aidylink.desktop"
  mkdir -p "${HOME}/.local/share/icons/hicolor"
  rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/aidychat.svg"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidylink/icons/aidychat-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${ROOT}/packaging/aidylink/icons/aidychat-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidychat.png"
    fi
  done
  install -m 0644 "${ROOT}/packaging/aidylink/aidylink.service" "${service_dir}/aidylink.service"
  install -m 0644 "${ROOT}/packaging/aidylink/aidylink.timer" "${service_dir}/aidylink.timer"
  # Migrate existing installs away from the old immediate-start service link.
  rm -f "${wants_dir}/aidylink.service"
  ln -sfn "${service_dir}/aidylink.timer" "${wants_dir}/aidylink.timer"
  if command -v xdg-user-dir >/dev/null 2>&1; then
    user_desktop="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
  fi
  if [[ -z "${user_desktop}" || "${user_desktop}" == "${HOME}" ]]; then
    user_desktop="${HOME}/Desktop"
  fi
  mkdir -p "${user_desktop}"
  install -m 0755 "${desktop_entry}" "${user_desktop}/AidyChat.desktop"
  rm -f "${user_desktop}/AidyLink.desktop" "${user_desktop}/aidylink.desktop"
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  systemctl --user enable --now aidylink.timer >/dev/null 2>&1 || true
  if systemctl --user is-active --quiet aidylink.service; then
    systemctl --user restart aidylink.service >/dev/null 2>&1 || true
  fi
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "AidyChat instalado. Abre el acceso del escritorio; la primera vez pide el nombre del PC y puedes emparejar otros con un código."
  fi
}
install_aidylink

install_aidyship() {
  local aidyship_dir=/opt/aidyc/aidyship
  local desktop_dir="${HOME}/.local/share/applications"
  local desktop_entry="${ROOT}/packaging/aidyship/aidyship.desktop"
  local icon_size
  # GitHub CLI is required for per-user login; git is already in the bootstrap set.
  if ! command -v gh >/dev/null 2>&1; then
    sudo apt-get install -y --no-install-recommends gh
  fi
  if ! dpkg-query -W -f='${db:Status-Status}' python3-gi 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
  fi
  if ! command -v notify-send >/dev/null 2>&1; then
    sudo apt-get install -y --no-install-recommends libnotify-bin
  fi
  sudo install -d -m 0755 "${aidyship_dir}/aidyship" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${ROOT}/packaging/aidyship/aidyship/"*.py "${aidyship_dir}/aidyship/"
  sudo install -m 0644 "${ROOT}/packaging/aidyship/README.md" "${aidyship_dir}/README.md"
  if [[ -f "${ROOT}/packaging/aidyship/aidyship.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidyship/aidyship.png" "${aidyship_dir}/aidyship.png"
    sudo install -D -m 0644 "${ROOT}/packaging/aidyship/aidyship.png" /usr/share/pixmaps/aidyship.png
  fi
  sudo install -m 0755 "${ROOT}/packaging/aidyship/aidyship-wrapper" /usr/local/bin/aidyship
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidyship.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyship/icons/aidyship-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidyship/icons/aidyship-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyship.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidyship.desktop"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyship/icons/aidyship-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${ROOT}/packaging/aidyship/icons/aidyship-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyship.png"
    fi
  done
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "AidyShip instalado. Abre el menú o Super+G; la primera vez pide conectar tu GitHub."
  fi
}
install_aidyship

install_aidyshare() {
  local aidyshare_dir=/opt/aidyc/aidyshare
  local desktop_dir="${HOME}/.local/share/applications"
  local desktop_entry="${ROOT}/packaging/aidyshare/aidyshare.desktop"
  local icon_size
  if ! dpkg-query -W -f='${db:Status-Status}' python3-gi 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
  fi
  if ! command -v notify-send >/dev/null 2>&1; then
    sudo apt-get install -y --no-install-recommends libnotify-bin
  fi
  sudo install -d -m 0755 "${aidyshare_dir}/aidyshare" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${ROOT}/packaging/aidyshare/aidyshare/"*.py "${aidyshare_dir}/aidyshare/"
  sudo install -m 0644 "${ROOT}/packaging/aidyshare/README.md" "${aidyshare_dir}/README.md"
  if [[ -f "${ROOT}/packaging/aidyshare/aidyshare.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidyshare/aidyshare.png" "${aidyshare_dir}/aidyshare.png"
    sudo install -D -m 0644 "${ROOT}/packaging/aidyshare/aidyshare.png" /usr/share/pixmaps/aidyshare.png
  fi
  sudo install -m 0755 "${ROOT}/packaging/aidyshare/aidyshare-wrapper" /usr/local/bin/aidyshare
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidyshare.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyshare/icons/aidyshare-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidyshare/icons/aidyshare-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyshare.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidyshare.desktop"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyshare/icons/aidyshare-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${ROOT}/packaging/aidyshare/icons/aidyshare-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyshare.png"
    fi
  done
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "AidyShare instalado. Login AidyC → respaldo en AidyCShare del negocio (500 MB)."
  fi
}
install_aidyshare

# AidyCExplorer vive en su propio repositorio, como Jugoo: se descarga de GitHub
# (o de la copia preparada por aidycos-update) en cada instalación. Se fija la
# v1.2.0, la última en Python: la 2.0 es un programa compilado en Rust y esta
# función todavía no sabe instalarlo. Al adaptarla, cambiar también
# preparar-actualizacion.sh y aidycos-update.
# AIDYCOS_AIDYCEXPLORER_SOURCE usa un checkout local; AIDYCOS_AIDYCEXPLORER_REF otra rama.
AIDYCEXPLORER_REPO=https://github.com/aidycsolutions-ctrl/aidycexplorer.git

install_aidycexplorer() {
  local explorer_dir=/opt/aidyc/aidycexplorer
  local desktop_dir="${HOME}/.local/share/applications"
  local ref="${AIDYCOS_AIDYCEXPLORER_REF:-v1.2.0}"
  local stamp_file="${XDG_DATA_HOME:-${HOME}/.local/share}/aidycos/aidycexplorer-commit"
  local staging="" src commit
  local icon_size
  if [[ -n "${AIDYCOS_AIDYCEXPLORER_SOURCE:-}" ]]; then
    src="$(cd "${AIDYCOS_AIDYCEXPLORER_SOURCE}" 2>/dev/null && pwd -P)" || src=""
    if [[ ! -f "${src}/aidycexplorer/__main__.py" ]]; then
      echo "AIDYCOS_AIDYCEXPLORER_SOURCE no es una copia de AidyCExplorer: ${AIDYCOS_AIDYCEXPLORER_SOURCE}" >&2
      return 1
    fi
    echo "AidyCExplorer se instala desde ${src}."
  else
    staging="$(mktemp -d "${TMPDIR:-/tmp}/aidycos-aidycexplorer.XXXXXX")"
    src="${staging}/aidycexplorer"
    if ! git clone --quiet --depth 1 --branch "${ref}" "${AIDYCEXPLORER_REPO}" "${src}" 2>/dev/null; then
      rm -rf "${src}"
      if [[ "${ref}" == main ]] \
        || ! git clone --quiet --depth 1 "${AIDYCEXPLORER_REPO}" "${src}"; then
        rm -rf "${staging}"
        if [[ -f "${explorer_dir}/aidycexplorer/__main__.py" ]]; then
          echo "Aviso: no se pudo descargar AidyCExplorer de GitHub; se mantiene el instalado." >&2
        else
          echo "Aviso: no se pudo descargar AidyCExplorer de GitHub; vuelve a aplicar el perfil con internet." >&2
        fi
        return 0
      fi
      echo "No se encontró ${ref} de AidyCExplorer; se usa main." >&2
    fi
    # Antes de borrar nada: sin el código en Python la copia fallaría a medias.
    if [[ ! -f "${src}/aidycexplorer/__main__.py" ]]; then
      rm -rf "${staging}"
      echo "Aviso: la versión descargada de AidyCExplorer no es compatible con este instalador; no se cambia el explorador." >&2
      return 0
    fi
  fi
  commit="$(git -C "${src}" rev-parse HEAD 2>/dev/null || true)"
  local desktop_entry="${src}/aidycexplorer.desktop"
  if ! dpkg-query -W -f='${db:Status-Status}' python3-gi 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
  fi
  # Reproductor integrado: GStreamer, su widget GTK y los códecs comunes.
  apt_install_missing gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
    gstreamer1.0-gtk3 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
    gstreamer1.0-libav
  # Extraer comprimidos: bsdtar, y 7z para los que tienen contraseña.
  apt_install_missing libarchive-tools 7zip
  # Sin restos de versiones anteriores: un módulo borrado arriba no debe quedar.
  sudo rm -rf "${explorer_dir}/aidycexplorer"
  sudo install -d -m 0755 "${explorer_dir}/aidycexplorer" /usr/local/bin /usr/share/applications /etc/xdg
  sudo install -m 0644 "${src}/aidycexplorer/"*.py "${explorer_dir}/aidycexplorer/"
  sudo install -m 0644 "${src}/README.md" "${explorer_dir}/README.md"
  if [[ -f "${src}/aidycexplorer.png" ]]; then
    sudo install -D -m 0644 "${src}/aidycexplorer.png" "${explorer_dir}/aidycexplorer.png"
    sudo install -D -m 0644 "${src}/aidycexplorer.png" /usr/share/pixmaps/aidycexplorer.png
  fi
  sudo install -m 0755 "${src}/aidycexplorer-wrapper" /usr/local/bin/aidycexplorer
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidycexplorer.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${src}/icons/aidycexplorer-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${src}/icons/aidycexplorer-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidycexplorer.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor" "${HOME}/.config"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidycexplorer.desktop"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${src}/icons/aidycexplorer-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${src}/icons/aidycexplorer-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidycexplorer.png"
    fi
  done
  python3 - "${src}" "${HOME}/.config/mimeapps.list" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from aidycexplorer.mime import set_directory_handler

set_directory_handler(Path(sys.argv[2]))
PY
  sudo python3 - "${src}" /etc/xdg/mimeapps.list <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from aidycexplorer.mime import set_directory_handler

set_directory_handler(Path(sys.argv[2]))
PY
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  # aidycos-update compara este commit con GitHub para avisar de versiones nuevas.
  if [[ -n "${commit}" ]]; then
    mkdir -p "$(dirname "${stamp_file}")"
    printf '%s\n' "${commit}" >"${stamp_file}"
  fi
  [[ -z "${staging}" ]] || rm -rf "${staging}"
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "AidyCExplorer instalado. Ábrelo desde el menú o con Super+E."
  fi
}

install_aidycalc() {
  local aidycalc_dir=/opt/aidyc/aidycalc
  local desktop_dir="${HOME}/.local/share/applications"
  local desktop_entry="${ROOT}/packaging/aidycalc/aidycalc.desktop"
  local icon_size
  if ! dpkg-query -W -f='${db:Status-Status}' python3-gi 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
  fi
  sudo install -d -m 0755 "${aidycalc_dir}/aidycalc" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${ROOT}/packaging/aidycalc/aidycalc/"*.py "${aidycalc_dir}/aidycalc/"
  sudo install -m 0644 "${ROOT}/packaging/aidycalc/README.md" "${aidycalc_dir}/README.md"
  if [[ -f "${ROOT}/packaging/aidycalc/aidycalc.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidycalc/aidycalc.png" "${aidycalc_dir}/aidycalc.png"
    sudo install -D -m 0644 "${ROOT}/packaging/aidycalc/aidycalc.png" /usr/share/pixmaps/aidycalc.png
  fi
  sudo install -m 0755 "${ROOT}/packaging/aidycalc/aidycalc-wrapper" /usr/local/bin/aidycalc
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidycalc.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidycalc/icons/aidycalc-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidycalc/icons/aidycalc-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidycalc.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidycalc.desktop"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidycalc/icons/aidycalc-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${ROOT}/packaging/aidycalc/icons/aidycalc-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidycalc.png"
    fi
  done
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "Calculadora instalada. Ábrela desde el menú o con Super+K."
  fi
}
install_aidycalc

install_aidyreloj() {
  local aidyreloj_dir=/opt/aidyc/aidyreloj
  local desktop_dir="${HOME}/.local/share/applications"
  local desktop_entry="${ROOT}/packaging/aidyreloj/aidyreloj.desktop"
  local icon_size
  local reloj_pkg reloj_missing=()
  # sound-theme-freedesktop: the alarm-clock-elapsed sound it rings with.
  for reloj_pkg in python3-gi gir1.2-gtk-3.0 sound-theme-freedesktop; do
    if ! dpkg-query -W -f='${db:Status-Status}' "${reloj_pkg}" 2>/dev/null | grep -qx 'installed'; then
      reloj_missing+=("${reloj_pkg}")
    fi
  done
  if ((${#reloj_missing[@]})); then
    sudo apt-get install -y --no-install-recommends "${reloj_missing[@]}"
  fi
  sudo install -d -m 0755 "${aidyreloj_dir}/aidyreloj" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${ROOT}/packaging/aidyreloj/aidyreloj/"*.py "${aidyreloj_dir}/aidyreloj/"
  sudo install -m 0644 "${ROOT}/packaging/aidyreloj/README.md" "${aidyreloj_dir}/README.md"
  if [[ -f "${ROOT}/packaging/aidyreloj/aidyreloj.png" ]]; then
    sudo install -D -m 0644 "${ROOT}/packaging/aidyreloj/aidyreloj.png" "${aidyreloj_dir}/aidyreloj.png"
    sudo install -D -m 0644 "${ROOT}/packaging/aidyreloj/aidyreloj.png" /usr/share/pixmaps/aidyreloj.png
  fi
  sudo install -m 0755 "${ROOT}/packaging/aidyreloj/aidyreloj-wrapper" /usr/local/bin/aidyreloj
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidyreloj.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyreloj/icons/aidyreloj-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${ROOT}/packaging/aidyreloj/icons/aidyreloj-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyreloj.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidyreloj.desktop"
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${ROOT}/packaging/aidyreloj/icons/aidyreloj-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${ROOT}/packaging/aidyreloj/icons/aidyreloj-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidyreloj.png"
    fi
  done
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "Reloj instalado. Ábrelo desde el menú o pide por voz (Super+I): «pon un temporizador de cinco minutos»."
  fi
}
install_aidyreloj

# shellcheck source=scripts/lib-aidypaint.sh
source "${ROOT}/scripts/lib-aidypaint.sh"

install_aidypaint() {
  local aidypaint_dir=/opt/aidyc/aidypaint
  local desktop_dir="${HOME}/.local/share/applications"
  local staging_dir source desktop_entry icon_size
  staging_dir="$(mktemp -d "${TMPDIR:-/tmp}/aidycos-aidypaint.XXXXXX")"
  source="${staging_dir}/aidypaint"
  desktop_entry="${source}/aidypaint.desktop"
  # AidyCPaint es una app más: sin ella el resto del perfil sigue. Sin sello,
  # aidycos-update la vuelve a ofrecer.
  if ! aidypaint_descargar "${source}"; then
    rm -rf "${staging_dir}"
    echo "Aviso: no se pudo descargar AidyCPaint de GitHub; se deja como estaba. Prueba luego con aidycos-update." >&2
    return 0
  fi
  if ! dpkg-query -W -f='${db:Status-Status}' python3-gi 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
  fi
  if ! dpkg-query -W -f='${db:Status-Status}' python3-cairo 2>/dev/null | grep -qx 'installed'; then
    sudo apt-get install -y --no-install-recommends python3-cairo python3-gi-cairo
  fi
  # Sin los módulos que la versión nueva ya no trae.
  sudo rm -rf "${aidypaint_dir}/aidypaint"
  sudo install -d -m 0755 "${aidypaint_dir}/aidypaint" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${source}/aidypaint/"*.py "${aidypaint_dir}/aidypaint/"
  sudo install -m 0644 "${source}/README.md" "${aidypaint_dir}/README.md"
  if [[ -f "${source}/aidypaint.png" ]]; then
    sudo install -D -m 0644 "${source}/aidypaint.png" "${aidypaint_dir}/aidypaint.png"
    sudo install -D -m 0644 "${source}/aidypaint.png" /usr/share/pixmaps/aidypaint.png
  fi
  sudo install -m 0755 "${source}/aidypaint-wrapper" /usr/local/bin/aidypaint
  sudo install -m 0644 "${desktop_entry}" /usr/share/applications/aidypaint.desktop
  sudo install -m 0644 "${source}/aidypaint-visor.desktop" /usr/share/applications/aidypaint-visor.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${source}/icons/aidypaint-${icon_size}.png" ]]; then
      sudo install -D -m 0644 \
        "${source}/icons/aidypaint-${icon_size}.png" \
        "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidypaint.png"
    fi
  done
  install -d "${desktop_dir}" "${HOME}/.local/share/icons/hicolor"
  install -m 0644 "${desktop_entry}" "${desktop_dir}/aidypaint.desktop"
  install -m 0644 "${source}/aidypaint-visor.desktop" "${desktop_dir}/aidypaint-visor.desktop"
  # Las imágenes se abren en el visor, no en el editor.
  python3 -B "${source}/aidypaint/mime.py" "${HOME}/.config/mimeapps.list"
  sudo python3 -B "${source}/aidypaint/mime.py" /etc/xdg/mimeapps.list
  # Con un umask cerrado quedaba solo para root y nadie leía los predeterminados.
  sudo chmod 0644 /etc/xdg/mimeapps.list
  for icon_size in 16 24 32 48 64 128 256 512; do
    if [[ -f "${source}/icons/aidypaint-${icon_size}.png" ]]; then
      install -D -m 0644 \
        "${source}/icons/aidypaint-${icon_size}.png" \
        "${HOME}/.local/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidypaint.png"
    fi
  done
  refresh_icon_cache sudo /usr/share/icons/hicolor
  refresh_icon_cache user "${HOME}/.local/share/icons/hicolor"
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
    update-desktop-database "${desktop_dir}" >/dev/null 2>&1 || true
  fi
  aidypaint_sellar "${source}"
  aidypaint_quitar_copia_usuario
  rm -rf "${staging_dir}"
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "AidyCPaint instalada. Ábrela desde el menú o con: aidypaint ui"
  fi
}
install_aidypaint
install_aidycexplorer

install_aidynotas() {
  local source="${ROOT}/packaging/aidynotas"
  local app_dir=/opt/aidyc/aidynotas
  local icon_size
  apt_install_missing python3-gi gir1.2-gtk-3.0
  sudo install -d -m 0755 "${app_dir}/aidynotas" /usr/local/bin /usr/share/applications
  sudo install -m 0644 "${source}/aidynotas/"*.py "${app_dir}/aidynotas/"
  sudo install -m 0644 "${source}/README.md" "${source}/aidynotas.png" "${app_dir}/"
  sudo install -D -m 0644 "${source}/aidynotas.png" /usr/share/pixmaps/aidynotas.png
  sudo install -m 0755 "${source}/aidynotas-wrapper" /usr/local/bin/aidynotas
  sudo install -m 0644 "${source}/aidynotas.desktop" /usr/share/applications/aidynotas.desktop
  for icon_size in 16 24 32 48 64 128 256 512; do
    sudo install -D -m 0644 "${source}/icons/aidynotas-${icon_size}.png" \
      "/usr/share/icons/hicolor/${icon_size}x${icon_size}/apps/aidynotas.png"
  done
  # Abre los .txt, salvo que la persona haya elegido otro programa.
  python3 -B "${source}/aidynotas/mime.py" "${HOME}/.config/mimeapps.list"
  sudo python3 -B "${source}/aidynotas/mime.py" /etc/xdg/mimeapps.list
  sudo chmod 0644 /etc/xdg/mimeapps.list
  refresh_icon_cache sudo /usr/share/icons/hicolor
  if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
  fi
}
install_aidynotas

# AidyCExplorer es el explorador de AidyCOS. aidycos-archivos ya monta las USB.
retirar_thunar() {
  local -a paquetes=()
  local simulacion otros
  sudo rm -f /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/thunar-volman.xml
  mapfile -t paquetes < <(dpkg-query -W -f='${db:Status-Status} ${Package}\n' 'thunar*' 2>/dev/null \
    | awk '$1 == "installed" { print $2 }')
  if ((${#paquetes[@]})); then
    if ! simulacion="$(LC_ALL=C apt-get -s remove "${paquetes[@]}" 2>/dev/null)"; then
      echo "Aviso: no se pudo comprobar qué usa Thunar; se deja instalado." >&2
      return 0
    fi
    # Nunca llevarse por delante otro escritorio.
    otros="$(awk '$1 == "Remv" && $2 !~ /^thunar/ { print $2 }' <<<"${simulacion}" | xargs)"
    if [[ -n "${otros}" ]]; then
      echo "Thunar se conserva: quitarlo también quitaría ${otros}."
    else
      /usr/bin/thunar --quit >/dev/null 2>&1 || true
      if sudo apt-get remove -y "${paquetes[@]}"; then
        echo "Se quitó Thunar; el explorador de archivos es AidyCExplorer."
      else
        echo "Aviso: no se pudo quitar Thunar." >&2
      fi
    fi
  fi
  # En una sesión abierta, que las USB se monten sin tener que volver a entrar.
  if [[ -n "${WAYLAND_DISPLAY:-}" && -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
    setsid -f /usr/local/bin/aidycos-archivos >/dev/null 2>&1 </dev/null || true
  fi
}
retirar_thunar
python3 "${ROOT}/scripts/seed-desktop-defaults.py" || true

CONFIG_HOME="${XDG_CONFIG_HOME:-${HOME}/.config}"
HYPR_DIR="${CONFIG_HOME}/hypr"
# Hyprland: ~/.config/hypr es un checkout de hyprConfig (CarlosJGO/hyprConfig,
# config Lua) y la capa AidyCOS va en config/aidycos.lua. El script respalda la
# configuración anterior, conserva la distribución de teclado y actualiza el
# checkout en cada pasada. Ajustes propios del equipo: config/local*.lua.
if ! python3 "${ROOT}/scripts/apply-hypr-config.py" --polkit-agent "${POLKIT_AGENT}"; then
  echo "ERROR: no se pudo instalar la configuración de Hyprland (hyprConfig)." >&2
  exit 1
fi
sudo install -m 0755 "${ROOT}/packaging/hyprland/aidycos-prefer-external-display" /usr/local/bin/aidycos-prefer-external-display
sudo install -m 0755 "${ROOT}/packaging/hyprland/aidycos-numlock" /usr/local/bin/aidycos-numlock
# Hyprland elige .lua o .conf solo al arrancar: una sesión abierta con la config
# clásica no debe recargarse (leería el hyprland.conf viejo del checkout).
HYPR_SESSION_PENDING=0
if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]] && command -v hyprctl >/dev/null 2>&1 \
   && ! hyprctl eval 'return 1' 2>/dev/null | grep -q '^ok'; then
  HYPR_SESSION_PENDING=1
  echo "La nueva configuración de Hyprland se aplicará al cerrar sesión y volver a entrar."
  aidycos_pide sesion "nueva configuración de Hyprland"
fi
export HYPR_SESSION_PENDING

# Title-bar buttons: compile hyprbars here (not via Jugoo). Sources are vendored
# so flaky GitHub/SSL on test laptops cannot leave windows without min/close.
# hyprland-dev still comes from backports.
# HYPRBARS_FORCE=1 rebuilds even when the version stamp matches (repair path).
# A missing plugin only costs the window buttons, so it warns and the profile
# goes on. Stopping here (exit 1) used to leave every update half applied:
# Jugoo and Hyprland already changed, the bar not restarted, the version not
# recorded, so the same update came back again and again, each time with g++.
plugin_warning() {
  echo "Aviso: $1" >&2
  shift
  local line
  for line in "$@"; do echo "  ${line}" >&2; done
  aidycos_pide sesion "botones de las ventanas (ver update.log)"
}
if ! bash "${ROOT}/packaging/hyprland/setup-hyprbars.sh"; then
  plugin_warning "no se pudieron instalar los botones de título (hyprbars)." \
    "Sin ~/.local/lib/jugoo/hyprbars.so las ventanas no muestran minimizar/cerrar." \
    "Revisa hyprland-dev (trixie-backports) y libhyprutils-dev (debe coincidir con version.h)." \
    "Reparación manual: HYPRBARS_FORCE=1 bash packaging/hyprland/setup-hyprbars.sh"
elif [[ ! -f "${HOME}/.local/lib/jugoo/hyprbars.so" ]]; then
  plugin_warning "hyprbars no quedó instalado tras setup-hyprbars.sh."
elif [[ "${HYPR_SESSION_PENDING}" != 1 && -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]] && command -v hyprctl >/dev/null 2>&1 \
  && ! hyprctl plugin list 2>/dev/null | grep -qi '^Plugin hyprbars'; then
  plugin_warning "hyprbars.so existe pero Hyprland no cargó el plugin." \
    "Prueba: HYPRBARS_FORCE=1 bash ${ROOT}/packaging/hyprland/setup-hyprbars.sh && hyprctl reload"
fi
# CSD minimize: Cursor/Chrome/Electron draw their own caption buttons; Hyprland
# ignores those minimize clicks unless csd-minimize routes them to ventanas.
if ! bash "${ROOT}/packaging/hyprland/setup-csd-minimize.sh"; then
  plugin_warning "no se pudo instalar csd-minimize (minimizar de Cursor/Chrome)." \
    "Reparación: CSD_MINIMIZE_FORCE=1 bash packaging/hyprland/setup-csd-minimize.sh"
elif [[ ! -f "${HOME}/.local/lib/jugoo/csd-minimize.so" ]]; then
  plugin_warning "csd-minimize no quedó instalado tras setup-csd-minimize.sh."
fi
# GNOME/IBus default Super+Space for input-source switch; free it for the launcher.
if command -v gsettings >/dev/null 2>&1; then
  gsettings set org.gnome.desktop.wm.keybindings switch-input-source "['XF86Keyboard']" >/dev/null 2>&1 || true
  gsettings set org.gnome.desktop.wm.keybindings switch-input-source-backward "['<Shift>XF86Keyboard']" >/dev/null 2>&1 || true
  gsettings set org.freedesktop.ibus.general.hotkey triggers "[]" >/dev/null 2>&1 || true
fi

# Hot-apply window manager bits so a normal aidycos-update does not need a
# manual hyprctl reload / daemon restart (or logout) for Alt+Tab and snaps.
reload_hypr_windows() {
  [[ "${HYPR_SESSION_PENDING}" == 1 ]] && return 0
  local runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  local pidfile="${runtime}/jugoo-ventanas.pid"
  local old_pid=""
  [[ -r "${pidfile}" ]] && old_pid="$(tr -d '[:space:]' <"${pidfile}" || true)"
  if [[ -n "${old_pid}" ]]; then
    kill "${old_pid}" 2>/dev/null || true
  fi
  # Clear stale FIFO/pid even if the old process already exited.
  rm -f "${runtime}/jugoo-ventanas.fifo" "${pidfile}"
  if command -v hyprctl >/dev/null 2>&1 && [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}${WAYLAND_DISPLAY:-}" ]]; then
    hyprctl reload >/dev/null 2>&1 || true
  fi
  # exec-once does not re-run on reload; start the daemon if Hyprland is up.
  # Hyprland launches it, as at login: started from here it would keep the low
  # priority of the update, and Alt+Tab would lag until the next session.
  if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    python3 - "${HYPR_DIR}/scripts" <<'PY' >/dev/null 2>&1 || true
import shlex, sys
sys.path.insert(0, sys.argv[1])
import ventanas
ventanas.dispatch("exec python3 " + shlex.quote(sys.argv[1] + "/ventanas.py") + " daemon")
PY
    local _try
    for _try in {1..20}; do
      if [[ -s "${pidfile}" ]]; then break; fi
      sleep 0.2
    done
  fi
  if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    if ! kill -0 "$(tr -d '[:space:]' 2>/dev/null <"${pidfile}" || true)" 2>/dev/null; then
      # Drop inherited fds (the updater flock) so this daemon cannot pin the lock.
      nohup python3 -c 'import os,sys
for fd in range(3, 256):
    try:
        os.close(fd)
    except OSError:
        pass
os.execvp("python3", ["python3", sys.argv[1], "daemon"])' \
        "${HYPR_DIR}/scripts/ventanas.py" >/dev/null 2>&1 &
      disown || true
    fi
    echo "Hyprland recargado y daemon de ventanas reiniciado (Alt+Tab listo sin cerrar sesión)."
  fi
}
reload_hypr_windows

# Same action as Super+Shift+J, sent over D-Bus so the bar restarts with its
# own session environment. Never start a bar here: with no running bar there
# is nothing stale, and a foreground shell would block the installer.
restart_jugoo_shell() {
  [[ "${JUGOO_CHANGED}" == 1 ]] || return 0
  systemctl --user try-restart jugoo-task-watcher.service >/dev/null 2>&1 || true
  if ! command -v gdbus >/dev/null 2>&1; then
    echo "Jugoo actualizado; reinicia la barra con Super+Shift+J para ver los cambios."
    return 0
  fi
  local owned
  owned="$(gdbus call --session --timeout 2 --dest org.freedesktop.DBus \
    --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.NameHasOwner \
    com.jugoo.Shell 2>/dev/null || true)"
  if [[ "${owned}" != *true* ]]; then
    return 0
  fi
  local old_owner
  old_owner="$(jugoo_bar_owner || true)"
  if ! gdbus call --session --timeout 3 --dest com.jugoo.Shell \
    --object-path /com/jugoo/Shell --method org.gtk.Actions.Activate \
    restart '[]' '{}' >/dev/null 2>&1; then
    echo "Jugoo actualizado; reinicia la barra con Super+Shift+J para ver los cambios."
    return 0
  fi
  # The bar relaunches itself, and nothing brought it back when the new one
  # failed to start: the desktop stayed without a bar until a reboot.
  if jugoo_bar_back "${old_owner}"; then
    echo "Barra de Jugoo reiniciada con la versión nueva."
    return 0
  fi
  echo "La barra de Jugoo no volvió sola; se arranca otra vez." >&2
  start_jugoo_bar
  if jugoo_bar_back "${old_owner}"; then
    echo "Barra de Jugoo arrancada con la versión nueva."
  else
    echo "Aviso: la barra de Jugoo no arrancó. Pulsa Super+Shift+J o cierra sesión." >&2
    aidycos_pide sesion "la barra Jugoo no volvió a arrancar"
  fi
}

# jugoo_bar_owner, jugoo_bar_back y start_jugoo_bar están en lib-actualizar.sh.
restart_jugoo_shell
# La barra vieja se cerró antes de apt. Vuelve ya si la Jugoo instalada trae el
# arreglo; si no (checkout con cambios), al final, después del último apt-get.
if [[ "${AIDYCOS_BARRA_CERRADA}" == 1 ]]; then
  barra_fuente=""
  if [[ -r "${CONFIG_HOME}/aidycos/jugoo-source" ]]; then
    IFS= read -r barra_fuente <"${CONFIG_HOME}/aidycos/jugoo-source" || true
  fi
  if aidycos_jugoo_con_arreglo "${barra_fuente:-${CONFIG_HOME}/jugoo}"; then
    aidycos_barra_reabrir
  fi
fi
# After the restart: the old bar imports modules from its folder until it exits.
jugoo_remove_legacy "${CONFIG_HOME}/jugoo"

# Quiet boot splash: GRUB logo + Plymouth. Absolute /usr/sbin paths matter on
# Debian user PATH (update-grub is not in /usr/bin).
bash "${ROOT}/packaging/boot/apply-aidycos-boot.sh"

if command -v systemctl >/dev/null && systemctl list-unit-files cups-browsed.service >/dev/null 2>&1; then
  override=/etc/systemd/system/cups-browsed.service.d/aidycos.conf
  cups_changed=0
  if [[ ! -e "${override}" ]]; then
    sudo install -d /etc/systemd/system/cups-browsed.service.d
    printf '[Unit]\nAfter=graphical.target\n' | sudo tee "${override}" >/dev/null
    cups_changed=1
  elif ! sudo grep -q '^After=graphical.target$' "${override}"; then
    echo "Se conserva el override existente de cups-browsed: ${override}"
  fi
  if [[ "${cups_changed}" == 1 ]]; then
    sudo systemctl daemon-reload
    sudo systemctl disable cups-browsed.service >/dev/null 2>&1 || true
    sudo systemctl add-wants graphical.target cups-browsed.service
    echo "cups-browsed quedó programado después del entorno gráfico."
  fi
fi

configure_login() {
  local dm_link=/etc/systemd/system/display-manager.service current_target old_unit
  if [[ -e "${dm_link}" && ! -L "${dm_link}" ]]; then
    echo "${dm_link} es un archivo regular; se conserva. No se puede seleccionar SDDM automáticamente." >&2
    return 1
  fi
  if [[ -L "${dm_link}" ]]; then
    current_target="$(readlink "${dm_link}")"
    if [[ "${current_target}" != *sddm.service ]]; then
      old_unit="$(basename "${current_target}")"
      sudo install -d /var/lib/aidycos
      if [[ ! -e /var/lib/aidycos/previous-display-manager ]]; then
        printf '%s\n' "${old_unit}" | sudo tee /var/lib/aidycos/previous-display-manager >/dev/null
      fi
      sudo systemctl disable "${old_unit}" >/dev/null 2>&1 || true
      sudo rm -f "${dm_link}"
    fi
  fi
  sudo systemctl enable sddm.service
  if [[ "$(systemctl get-default)" != graphical.target ]]; then
    sudo systemctl set-default graphical.target
  fi
  sudo install -d /etc/sddm.conf.d
  local sddm_conf=/etc/sddm.conf.d/99-aidycos.conf
  local sddm_needs_update=0
  if [[ ! -e "${sddm_conf}" ]] || ! sudo grep -qF 'Current=aidycos' "${sddm_conf}" \
     || ! sudo grep -qiE '^Numlock[[:space:]]*=[[:space:]]*on$' "${sddm_conf}" \
     || ! sudo grep -q '^InputMethod=$' "${sddm_conf}" \
     || sudo grep -q '^GreeterEnvironment=' "${sddm_conf}"; then
    sddm_needs_update=1
  fi
  if [[ -e "${sddm_conf}" && "${sddm_needs_update}" == 1 ]]; then
    sudo cp -a "${sddm_conf}" "${sddm_conf}.aidycos-backup-$(date +%Y%m%d%H%M%S)"
    echo "Se respaldó la configuración SDDM existente: ${sddm_conf}"
  fi
  if [[ "${sddm_needs_update}" == 1 ]]; then
    # InputMethod= disables qtvirtualkeyboard. Do not set QT_IM_MODULE=compose:
    # compose can swallow Enter on password submit on some keyboards/IME stacks.
    printf '[General]\nNumlock=on\nInputMethod=\n\n[Theme]\nCurrent=aidycos\n' | sudo tee "${sddm_conf}" >/dev/null
  fi

  # SDDM must not wait on pam_fprintd (common-auth) or password login freezes 10–30s.
  local sddm_pam=/etc/pam.d/sddm
  local sddm_pam_source="${ROOT}/packaging/pam/sddm"
  if [[ -f "${sddm_pam_source}" ]]; then
    if [[ ! -e "${sddm_pam}" ]] || ! sudo cmp -s "${sddm_pam_source}" "${sddm_pam}"; then
      if [[ -e "${sddm_pam}" ]] && ! sudo grep -q 'Managed by AidyCOS' "${sddm_pam}"; then
        sudo cp -a "${sddm_pam}" "${sddm_pam}.aidycos-backup-$(date +%Y%m%d%H%M%S)"
        echo "Se respaldó PAM de SDDM: ${sddm_pam}"
      fi
      sudo install -m 0644 "${sddm_pam_source}" "${sddm_pam}"
      echo "SDDM usa autenticación por contraseña sin espera de huella."
    fi
  fi
  if [[ "${PROFILE_REFRESH}" != 1 || "${sddm_needs_update}" == 1 ]]; then
    echo "SDDM usa el tema AidyCOS con logo y formulario de acceso en cada pantalla y NumLock activo."
  fi
}
configure_login

# Start the daily GitHub check only after the full profile install is complete.
systemctl --user daemon-reload >/dev/null 2>&1 || true
systemctl --user enable --now aidycos-update-check.timer >/dev/null 2>&1 || true

sudo install -d -m 0755 /var/lib/aidycos
printf '%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" | sudo tee /var/lib/aidycos/profile-installed >/dev/null

# Installed revision, shown in Configuración next to CPU/RAM and compared there
# with the last GitHub check (update-state.json). aidycos-update passes the
# GitHub commit; a run from a git checkout reads it from that checkout.
record_installed_version() {
  local data_dir="${XDG_DATA_HOME:-${HOME}/.local/share}/aidycos"
  local commit="${AIDYCOS_UPDATE_COMMIT:-}" date="${AIDYCOS_UPDATE_DATE:-}"
  local subject="${AIDYCOS_UPDATE_SUBJECT:-}" source="github" dirty=0
  if [[ -z "${commit}" ]] && git -C "${ROOT}" rev-parse --verify HEAD >/dev/null 2>&1; then
    commit="$(git -C "${ROOT}" rev-parse HEAD)"
    date="$(git -C "${ROOT}" log -1 --format=%cI HEAD)"
    subject="$(git -C "${ROOT}" log -1 --format=%s HEAD)"
    source="checkout"
    [[ -z "$(git -C "${ROOT}" status --porcelain --untracked-files=no)" ]] || dirty=1
  fi
  if [[ -z "${commit}" && "$(basename "${ROOT}")" =~ ^aidycos-([0-9a-f]{40})$ ]]; then
    commit="${BASH_REMATCH[1]}"
  fi
  mkdir -p "${data_dir}"
  python3 - "${data_dir}/version.json" "${commit}" "${date}" "${subject}" "${source}" "${dirty}" <<'PY'
import json, os, sys, time
path, commit, date, subject, source, dirty = sys.argv[1:]
data = {
    "commit": commit,
    "date": date,
    "subject": subject,
    "source": source,
    "dirty": dirty == "1",
    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as handle:
    json.dump(data, handle, ensure_ascii=False, indent=2)
    handle.write("\n")
os.replace(tmp, path)
PY
}
if [[ -e /run/reboot-required || ! -d "/lib/modules/$(uname -r)" ]]; then
  aidycos_pide reiniciar "el sistema tiene un núcleo o librerías nuevas"
fi
record_installed_version || echo "Aviso: no se pudo registrar la versión instalada de AidyCOS." >&2

if [[ "${PROFILE_REFRESH}" == 1 ]]; then
  echo "AidyCOS actualizado."
else
  cat <<EOF

AidyCOS quedó aplicado sobre Debian 13.
GRUB queda oculto en modo gráfico (con resoluciones de respaldo; prioriza el monitor externo si estaba conectado al aplicar el perfil). Plymouth muestra solo el logo AidyCOS y SDDM muestra logo y formulario de acceso en cada pantalla.
En SDDM selecciona la sesión Hyprland la primera vez; luego se recordará. NumLock queda activo en SDDM y Hyprland. Si se modificó tu configuración de Hyprland, revisa el respaldo indicado arriba.
Si el perfil no te sirve, quítalo con «Quitar AidyCOS» en el menú, \`aidycos-uninstall\` o \`aidycos uninstall\`.
EOF
fi

if [[ "${NO_REBOOT}" == 1 ]]; then
  if [[ "${PROFILE_REFRESH}" != 1 ]]; then
    echo "Reinicio omitido por --no-reboot."
  fi
  exit 0
fi

echo "La instalación terminó correctamente. El equipo se reiniciará en 15 segundos; pulsa Ctrl+C para cancelar."
sleep 15
sudo systemctl reboot
