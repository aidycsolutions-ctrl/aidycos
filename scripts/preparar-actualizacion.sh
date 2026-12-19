#!/usr/bin/env bash
# Descarga todo lo que necesita la actualización SIN cambiar nada del equipo.
# Si algo falla, termina con error y el sistema queda como estaba.
#
#   preparar-actualizacion.sh [CARPETA]     (por defecto ~/.cache/aidycos/actualizacion)
#
# AIDYCOS_PROGRESO_FILE: .json de Jugoo donde se escribe el avance (0 a 1).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib-actualizar.sh
source "${ROOT}/scripts/lib-actualizar.sh"
CACHE="${1:-$(aidycos_cache_dir)}"
JUGOO_REF="${AIDYCOS_JUGOO_REF:-main}"
HYPR_REPO="${AIDYCOS_HYPR_REPO:-https://github.com/CarlosJGO/hyprConfig.git}"
HYPR_REF="${AIDYCOS_HYPR_REF:-main}"

mkdir -p "${CACHE}/repos"
rm -f "${CACHE}/listo"
rm -rf "${CACHE}/wheel" "${CACHE}/tmp"
mkdir -p "${CACHE}/wheel" "${CACHE}/tmp"
trap 'rm -rf "${CACHE}/tmp"' EXIT

avance() {
  echo "[descarga] $2"
  [[ -n "${AIDYCOS_PROGRESO_FILE:-}" ]] || return 0
  printf '{"titulo":"Descargando AidyCOS","progreso":%s}\n' "$1" >"${AIDYCOS_PROGRESO_FILE}.tmp" 2>/dev/null \
    && mv -f "${AIDYCOS_PROGRESO_FILE}.tmp" "${AIDYCOS_PROGRESO_FILE}" 2>/dev/null || true
}

# Copia local de un repo. La primera vez baja completo; después, solo lo nuevo.
copiar_repo() {
  local url="$1" ref="$2" dest="$3" nuevo="${CACHE}/tmp/repo.git"
  local -a red=(-c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60)
  if [[ -d "${dest}" ]] \
    && git -C "${dest}" "${red[@]}" fetch --quiet "${url}" "+refs/heads/${ref}:refs/heads/${ref}"; then
    return 0
  fi
  rm -rf "${nuevo}"
  if ! git "${red[@]}" clone --quiet --bare --single-branch --branch "${ref}" "${url}" "${nuevo}"; then
    rm -rf "${nuevo}"
    [[ "${ref}" != main ]] || return 1
    git "${red[@]}" clone --quiet --bare --single-branch "${url}" "${nuevo}" || return 1
  fi
  rm -rf "${dest}"
  mv "${nuevo}" "${dest}"
}

avance 0.25 "Jugoo e Hyprland"
copiar_repo https://github.com/aidycsolutions-ctrl/jugoo.git "${JUGOO_REF}" "${CACHE}/repos/jugoo.git"
copiar_repo "${HYPR_REPO}" "${HYPR_REF}" "${CACHE}/repos/hyprConfig.git"

avance 0.45 "Herramienta aidycos"
# python3-setuptools ya está en el perfil: así pip no descarga nada.
if ! python3 -m pip wheel --quiet --disable-pip-version-check --no-deps --no-build-isolation \
  -w "${CACHE}/wheel" "${ROOT}"; then
  python3 -m pip wheel --quiet --disable-pip-version-check --no-deps -w "${CACHE}/wheel" "${ROOT}"
fi

avance 0.55 "Voz"
# Solo añade archivos propios de la voz; sin ella el escritorio funciona igual.
if ! sh "${ROOT}/scripts/aidycos-voice-setup"; then
  echo "Aviso: la voz (Super+I) no quedó lista; ejecuta aidycos-voice-setup con internet." >&2
fi

avance 0.7 "Paquetes"
lista="${CACHE}/tmp/paquetes"
printf '%s\n' "${AIDYCOS_APT_PERFIL[@]}" >"${lista}"
python3 - "${ROOT}/aidycos/modules" >>"${lista}" <<'PY'
import pathlib, sys, tomllib
root = pathlib.Path(sys.argv[1])
pending, seen = ["aidyc-desktop"], set()
while pending:
    name = pending.pop()
    if name in seen:
        continue
    seen.add(name)
    data = tomllib.loads((root / name / "module.toml").read_text(encoding="utf-8"))
    pending += data.get("depends_on", [])
    print(*data.get("packages", {}).get("apt", []), sep="\n")
PY
if git -C "${CACHE}/repos/jugoo.git" show HEAD:instalar.sh >"${CACHE}/tmp/instalar.sh" 2>/dev/null; then
  aidycos_shims "${CACHE}/tmp/bin"
  AIDYCOS_APT_LISTA="${lista}" PATH="${CACHE}/tmp/bin:${PATH}" \
    bash "${CACHE}/tmp/instalar.sh" --si --opcionales --sin-hypr </dev/null >/dev/null 2>&1 || true
fi

faltan=() faltan_backports=()
while IFS= read -r pkg; do
  [[ -n "${pkg}" ]] || continue
  aidycos_pkg_installed "${pkg}" && continue
  if [[ " ${AIDYCOS_APT_BACKPORTS[*]} " == *" ${pkg} "* ]]; then
    faltan_backports+=("${pkg}")
  else
    faltan+=("${pkg}")
  fi
done < <({ cat "${lista}"; printf '%s\n' "${AIDYCOS_APT_BACKPORTS[@]}"; } | sort -u)

# Deja en DISPONIBLES los que existen: un nombre desconocido anularía el resto.
disponibles() {
  local pkg
  DISPONIBLES=()
  for pkg in "$@"; do
    if [[ -n "$(LC_ALL=C apt-cache policy "${pkg}" 2>/dev/null \
      | awk '/Candidate:/ && $2 != "(none)" { print "si" }')" ]]; then
      DISPONIBLES+=("${pkg}")
    else
      echo "Aviso: ${pkg} no está en los repositorios de este equipo." >&2
    fi
  done
}

if ((${#faltan[@]} + ${#faltan_backports[@]})); then
  echo "Faltan paquetes: ${faltan[*]} ${faltan_backports[*]}"
  apt_opts=(-o DPkg::Lock::Timeout=300)
  sudo apt-get "${apt_opts[@]}" update
  disponibles "${faltan[@]}"
  if ((${#DISPONIBLES[@]})); then
    sudo apt-get "${apt_opts[@]}" install -y --download-only --no-install-recommends "${DISPONIBLES[@]}"
  fi
  disponibles "${faltan_backports[@]}"
  if ((${#DISPONIBLES[@]})); then
    sudo apt-get "${apt_opts[@]}" install -y --download-only --no-install-recommends \
      -t trixie-backports "${DISPONIBLES[@]}"
  fi
fi

printf '%s\n' "${ROOT}" >"${CACHE}/listo"
avance 1 "Todo descargado"
