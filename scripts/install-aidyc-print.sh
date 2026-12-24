#!/usr/bin/env bash
# Instala el servicio AidyC Print.
#
#   scripts/install-aidyc-print.sh                 # instala y activa (pide sudo)
#   scripts/install-aidyc-print.sh --no-start      # instala sin arrancar
#   scripts/install-aidyc-print.sh --destdir DIR   # solo copia archivos (para un .deb)
#
# Con --destdir solo se copian archivos bajo DIR, como haría debian/rules.
# Sin --destdir, además se crea el usuario, se activa el servicio y se
# comprueba, como haría postinst. Es la única lógica de instalación.
#
# No toca CUPS, la cola Tickets, el papel de 58 mm, aidycos-cajon ni la
# página Configuración → Impresoras. Conserva /etc/aidyc-print y
# /var/lib/aidyc-print (configuración e historial).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${ROOT}/packaging/aidyc-print"

DESTDIR=""
PREFIX="/usr/local"
START=1
TARGET_USER="${AIDYC_PRINT_USER:-${SUDO_USER:-${USER:-}}}"

usage() {
  sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --destdir) DESTDIR="${2:?falta DIR}"; shift 2 ;;
    --destdir=*) DESTDIR="${1#*=}"; shift ;;
    --prefix) PREFIX="${2:?falta PREFIX}"; shift 2 ;;
    --prefix=*) PREFIX="${1#*=}"; shift ;;
    --no-start) START=0; shift ;;
    --user) TARGET_USER="${2:?falta USUARIO}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
done

LIBDIR="${PREFIX}/lib/aidyc-print"
BINDIR="${PREFIX}/bin"
DOCDIR="${PREFIX}/share/doc/aidyc-print"
SHAREDIR="${PREFIX}/share/aidyc-print"
UNITDIR="${PREFIX}/lib/systemd/system"
SYSUSERSDIR="${PREFIX}/lib/sysusers.d"

SUDO=()
if [[ -z "${DESTDIR}" && "${EUID}" -ne 0 ]]; then
  SUDO=(sudo)
fi
run() { "${SUDO[@]}" "$@"; }

stage_files() {
  local dest="$1" tmp
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/aidyc-print.XXXXXX")"
  trap 'rm -rf "${tmp}"' RETURN

  # Lanzador y unidad con las rutas de este prefijo.
  cat >"${tmp}/aidyc-print" <<EOF
#!/usr/bin/python3
import sys
sys.path.insert(0, "${LIBDIR}")
from aidyc_print.cli import main
raise SystemExit(main())
EOF
  sed -e "s|@BINDIR@|${BINDIR}|g" -e "s|@DOCDIR@|${DOCDIR}|g" \
    "${SRC}/systemd/aidyc-print.service" >"${tmp}/aidyc-print.service"

  # El paquete se reemplaza entero para no dejar módulos viejos.
  run rm -rf "${dest}${LIBDIR}/aidyc_print"
  run install -d -m 0755 "${dest}${LIBDIR}/aidyc_print" "${dest}${BINDIR}" \
    "${dest}${DOCDIR}" "${dest}${SHAREDIR}" "${dest}${UNITDIR}" "${dest}${SYSUSERSDIR}"
  run install -m 0644 "${SRC}"/aidyc_print/*.py "${dest}${LIBDIR}/aidyc_print/"
  if [[ -z "${dest}" ]]; then
    # Arranque más rápido en equipos modestos; un .deb lo hace con sus herramientas.
    run python3 -m compileall -q "${LIBDIR}/aidyc_print"
  fi
  run install -m 0755 "${tmp}/aidyc-print" "${dest}${BINDIR}/aidyc-print"
  run install -m 0644 "${tmp}/aidyc-print.service" "${dest}${UNITDIR}/aidyc-print.service"
  run install -m 0644 "${SRC}/sysusers.d/aidyc-print.conf" "${dest}${SYSUSERSDIR}/aidyc-print.conf"
  run install -m 0644 "${SRC}/config.toml.example" "${dest}${SHAREDIR}/config.toml.example"
  run install -m 0644 "${SRC}/README.md" "${dest}${DOCDIR}/README.md"
  run install -m 0644 "${ROOT}/docs/aidyc-print/ARQUITECTURA.md" "${dest}${DOCDIR}/ARQUITECTURA.md"
}

ensure_packages() {
  local missing=() pkg
  for pkg in cups cups-client python3-cups avahi-daemon avahi-utils openssl; do
    dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null | grep -q "install ok installed" \
      || missing+=("${pkg}")
  done
  if [[ ${#missing[@]} -gt 0 ]]; then
    echo "Instalando ${missing[*]}…"
    run apt-get install -y --no-install-recommends "${missing[@]}"
  fi
}

activate() {
  run systemd-sysusers "${SYSUSERSDIR}/aidyc-print.conf"
  run install -d -m 0755 /etc/aidyc-print
  if [[ ! -e /etc/aidyc-print/config.toml ]]; then
    run install -m 0644 "${SHAREDIR}/config.toml.example" /etc/aidyc-print/config.toml
  fi
  if [[ -n "${TARGET_USER}" && "${TARGET_USER}" != root ]] && id "${TARGET_USER}" >/dev/null 2>&1; then
    if ! id -nG "${TARGET_USER}" | tr ' ' '\n' | grep -qx aidyc-print; then
      run usermod -aG aidyc-print "${TARGET_USER}"
      echo "Usuario ${TARGET_USER} añadido al grupo aidyc-print (cierra sesión para usar aidyc-print sin sudo)."
    fi
  fi
  run systemctl daemon-reload
  if [[ "${START}" -eq 1 ]]; then
    run systemctl enable aidyc-print.service >/dev/null
    # restart (no solo start) para cargar el código recién copiado.
    run systemctl restart aidyc-print.service
    verify
  else
    run systemctl enable aidyc-print.service >/dev/null
    echo "AidyC Print instalado; arrancará en el próximo inicio (--no-start)."
  fi
}

verify() {
  local i
  for i in $(seq 1 20); do
    if run "${BINDIR}/aidyc-print" status >/dev/null 2>&1; then
      run "${BINDIR}/aidyc-print" status
      return 0
    fi
    sleep 0.5
  done
  echo "Aviso: AidyC Print no responde. Revisa: journalctl -u aidyc-print -n 50" >&2
  return 1
}

if [[ -n "${DESTDIR}" ]]; then
  stage_files "${DESTDIR}"
  echo "Archivos de AidyC Print copiados en ${DESTDIR}${PREFIX}"
  exit 0
fi

ensure_packages
stage_files ""
activate
