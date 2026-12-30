#!/usr/bin/env bash
# Instala en este PC el AidyCPaint de github.com/aidycsolutions-ctrl/aidypaint,
# sin esperar a la actualización completa de AidyCOS.
#
#   scripts/actualizar-aidypaint.sh          # /opt/aidyc/aidypaint (pide la contraseña de sudo)
#   scripts/actualizar-aidypaint.sh --user   # ~/.local, sin sudo
#
# Para probar cambios sin publicar: AIDYCOS_AIDYPAINT_SOURCE=~/aidypaint scripts/actualizar-aidypaint.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib-aidypaint.sh
source "${ROOT}/scripts/lib-aidypaint.sh"

mode=--system
[[ "${1:-}" != "--user" ]] || mode=--user

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
aidypaint_descargar "${work}/aidypaint"
bash "${work}/aidypaint/install.sh" "${mode}" --no-deps
# Las imágenes se abren en el visor, salvo que la persona haya elegido otro programa.
python3 -B "${work}/aidypaint/aidypaint/mime.py" "${XDG_CONFIG_HOME:-${HOME}/.config}/mimeapps.list"
if [[ "${mode}" == --system ]]; then
  # La copia del usuario tapa a la del sistema en el menú: debe ser la misma.
  for entry in aidypaint.desktop aidypaint-visor.desktop; do
    install -D -m 0644 "/usr/share/applications/${entry}" "${HOME}/.local/share/applications/${entry}"
  done
  aidypaint_sellar "${work}/aidypaint"
  aidypaint_quitar_copia_usuario
fi
