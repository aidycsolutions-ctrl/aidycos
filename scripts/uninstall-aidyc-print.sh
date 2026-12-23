#!/usr/bin/env bash
# Quita el servicio AidyC Print.
#
#   scripts/uninstall-aidyc-print.sh           # conserva configuración e historial
#   scripts/uninstall-aidyc-print.sh --purge   # borra también /etc y /var/lib de AidyC Print
#
# No toca CUPS ni sus colas: los trabajos que ya estén en CUPS siguen ahí.
set -euo pipefail

PREFIX="/usr/local"
PURGE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --prefix) PREFIX="${2:?falta PREFIX}"; shift 2 ;;
    -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
done

SUDO=()
[[ "${EUID}" -ne 0 ]] && SUDO=(sudo)
run() { "${SUDO[@]}" "$@"; }

if systemctl list-unit-files aidyc-print.service >/dev/null 2>&1; then
  run systemctl disable --now aidyc-print.service >/dev/null 2>&1 || true
fi
run rm -f "${PREFIX}/lib/systemd/system/aidyc-print.service"
run rm -f "${PREFIX}/bin/aidyc-print"
run rm -rf "${PREFIX}/lib/aidyc-print" "${PREFIX}/share/aidyc-print" "${PREFIX}/share/doc/aidyc-print"
run systemctl daemon-reload || true

if [[ "${PURGE}" -eq 1 ]]; then
  run rm -rf /etc/aidyc-print /var/lib/aidyc-print
  run rm -f "${PREFIX}/lib/sysusers.d/aidyc-print.conf"
  if id aidyc-print >/dev/null 2>&1; then
    run userdel aidyc-print >/dev/null 2>&1 || true
  fi
  if getent group aidyc-print >/dev/null 2>&1; then
    run groupdel aidyc-print >/dev/null 2>&1 || true
  fi
  echo "AidyC Print quitado, con su configuración e historial."
else
  echo "AidyC Print quitado. Se conservan /etc/aidyc-print y /var/lib/aidyc-print."
fi
