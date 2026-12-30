# shellcheck shell=bash
# AidyCExplorer vive en su propio repositorio. Desde la 2.0 es un programa en
# Rust: aquí se descarga ya compilado de su última release, no se compila.
# Lo cargan install-debian-profile.sh y preparar-actualizacion.sh.
#
#   AIDYCOS_AIDYCEXPLORER_REF=v2.0.0     otra release (por defecto: la última)
#   AIDYCOS_AIDYCEXPLORER_SOURCE=carpeta usa el .tar.gz ya descomprimido o un
#                                        checkout compilado con cargo build --release

AIDYCEXPLORER_URL="${AIDYCEXPLORER_URL:-https://github.com/aidycsolutions-ctrl/aidycexplorer}"

# Etiqueta de la última release: releases/latest redirige a releases/tag/<etiqueta>.
aidycexplorer_ultima() {
  local url
  url="$(curl -fsSL --connect-timeout 20 --max-time 60 -o /dev/null -w '%{url_effective}' \
    "${AIDYCEXPLORER_URL}/releases/latest")" || return 1
  [[ "${url}" == */releases/tag/v[0-9]* ]] || return 1
  printf '%s\n' "${url##*/}"
}

aidycexplorer_es_valido() {
  local file
  for file in aidycexplorer aidycexplorer.desktop aidycexplorer.png README.md; do
    [[ -f "$1/${file}" ]] || { echo "Al paquete de AidyCExplorer le falta ${file}." >&2; return 1; }
  done
}

# Deja en CARPETA el paquete compilado y su etiqueta en CARPETA/version. Si algo
# falla no queda nada a medias.
aidycexplorer_bajar() {
  local dest="$1" ref="${AIDYCOS_AIDYCEXPLORER_REF:-}" arch name
  arch="$(uname -m)"
  rm -rf -- "${dest}"
  [[ -n "${ref}" ]] || ref="$(aidycexplorer_ultima)" || return 1
  name="aidycexplorer-${ref#v}-${arch}"
  mkdir -p "${dest}"
  if curl -fsSL --retry 2 --connect-timeout 20 --speed-limit 1000 --speed-time 60 \
      -o "${dest}/paquete.tar.gz" "${AIDYCEXPLORER_URL}/releases/download/${ref}/${name}.tar.gz" \
    && tar -xzf "${dest}/paquete.tar.gz" -C "${dest}" --no-same-owner \
    && mv -- "${dest}/${name}" "${dest}/programa" \
    && aidycexplorer_es_valido "${dest}/programa"; then
    rm -f -- "${dest}/paquete.tar.gz"
    printf '%s\n' "${ref}" >"${dest}/version"
    return 0
  fi
  rm -rf -- "${dest}"
  echo "No se pudo descargar AidyCExplorer ${ref} para ${arch}." >&2
  return 1
}

# Deja en DESTINO (que no debe existir) lo que se instala: SOURCE, lo que ya
# descargó preparar-actualizacion.sh o, si no, la release de GitHub.
aidycexplorer_obtener() {
  local dest="$1" src="${AIDYCOS_AIDYCEXPLORER_SOURCE:-}"
  local lista="${AIDYCOS_PREPARADO:+${AIDYCOS_PREPARADO}/aidycexplorer}"
  if [[ -n "${src}" ]]; then
    echo "AidyCExplorer se instala desde ${src}."
    mkdir -p "${dest}/programa/icons"
    if [[ -f "${src}/target/release/aidycexplorer" ]]; then
      cp -- "${src}/target/release/aidycexplorer" "${dest}/programa/aidycexplorer" || return 1
    else
      cp -- "${src}/aidycexplorer" "${dest}/programa/aidycexplorer" || return 1
    fi
    cp -- "${src}/aidycexplorer.desktop" "${src}/aidycexplorer.png" "${src}/README.md" "${dest}/programa/" || return 1
    cp -- "${src}"/icons/aidycexplorer-*.png "${dest}/programa/icons/" || return 1
  elif [[ -n "${lista}" && -f "${lista}/version" ]]; then
    cp -a -- "${lista}" "${dest}" || return 1
  else
    aidycexplorer_bajar "${dest}" || return 1
  fi
  aidycexplorer_es_valido "${dest}/programa"
}
