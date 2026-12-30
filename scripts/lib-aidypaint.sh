# shellcheck shell=bash
# AidyCPaint vive en su propio repositorio, igual que Jugoo. Aquí se descarga
# para que lo instalen install-debian-profile.sh y actualizar-aidypaint.sh.
#
#   AIDYCOS_AIDYPAINT_REF=rama       otra rama o tag (por defecto: main)
#   AIDYCOS_AIDYPAINT_SOURCE=carpeta usa esa carpeta en vez de GitHub (para desarrollar)

AIDYPAINT_URL=https://github.com/aidycsolutions-ctrl/aidypaint.git

aidypaint_es_valido() {
  local file
  for file in aidypaint/__main__.py aidypaint/mime.py aidypaint-wrapper aidypaint.desktop \
    aidypaint-visor.desktop aidypaint.png README.md install.sh; do
    [[ -f "$1/${file}" ]] || { echo "Al código de AidyCPaint le falta ${file}." >&2; return 1; }
  done
}

# Deja en DESTINO (que no debe existir) el código de AidyCPaint.
aidypaint_descargar() {
  local dest="$1" ref="${AIDYCOS_AIDYPAINT_REF:-main}"
  if [[ -n "${AIDYCOS_AIDYPAINT_SOURCE:-}" ]]; then
    echo "AidyCPaint se instala desde ${AIDYCOS_AIDYPAINT_SOURCE}, no desde GitHub."
    cp -a -- "${AIDYCOS_AIDYPAINT_SOURCE}" "${dest}" || return 1
  elif ! git clone --quiet --depth 1 --branch "${ref}" "${AIDYPAINT_URL}" "${dest}"; then
    rm -rf -- "${dest}"
    [[ "${ref}" != main ]] || return 1
    echo "No se pudo descargar la rama ${ref} de AidyCPaint; se usa main." >&2
    git clone --quiet --depth 1 --branch main "${AIDYPAINT_URL}" "${dest}" || return 1
  fi
  aidypaint_es_valido "${dest}"
}

# Anota el commit instalado: aidycos-update lo compara con el de GitHub.
aidypaint_sellar() {
  local stamp="${XDG_DATA_HOME:-${HOME}/.local/share}/aidycos/aidypaint-commit" sha
  sha="$(git -C "$1" rev-parse HEAD 2>/dev/null)" || return 0
  mkdir -p "$(dirname "${stamp}")"
  printf '%s\n' "${sha}" >"${stamp}"
}
