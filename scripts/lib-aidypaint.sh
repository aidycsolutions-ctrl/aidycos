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

# Una copia en ~/.local (de «actualizar-aidypaint.sh --user» o install.sh) va
# antes en el PATH: tras actualizar se seguía abriendo la versión vieja. Quita
# solo los archivos del programa; un enlace o un checkout de git no se tocan.
aidypaint_quitar_copia_usuario() {
  local bin="${HOME}/.local/bin/aidypaint" dir="${XDG_DATA_HOME:-${HOME}/.local/share}/aidypaint"
  if [[ -L "${bin}" || -L "${dir}" || -e "${dir}/.git" ]]; then
    echo "Aviso: tu copia de AidyCPaint en ~/.local es un enlace o un checkout; se abrirá esa y no la de AidyCOS." >&2
    return 0
  fi
  if [[ -f "${bin}" ]]; then
    if ! grep -q 'python3 -m aidypaint' "${bin}"; then
      echo "Aviso: ${bin} no es de AidyCPaint; se abrirá ese programa y no el de AidyCOS." >&2
      return 0
    fi
    rm -f -- "${bin}"
    echo "Se quitó la copia antigua de AidyCPaint en ~/.local; se usa la de AidyCOS."
  fi
  [[ -d "${dir}" ]] || return 0
  rm -rf -- "${dir}/aidypaint/__pycache__"
  rm -f -- "${dir}"/aidypaint/*.py "${dir}"/{README.md,LICENSE,aidypaint.png,uninstall.sh}
  rmdir -- "${dir}/aidypaint" "${dir}" 2>/dev/null || true
}
