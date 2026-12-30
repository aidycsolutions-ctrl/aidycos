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
# Versión fija: ver install_aidycexplorer en install-debian-profile.sh.
EXPLORER_REF="${AIDYCOS_AIDYCEXPLORER_REF:-v1.2.0}"
HYPR_REPO="${AIDYCOS_HYPR_REPO:-https://github.com/CarlosJGO/hyprConfig.git}"
HYPR_REF="${AIDYCOS_HYPR_REF:-main}"

mkdir -p "${CACHE}/repos"
rm -f "${CACHE}/listo"
rm -rf "${CACHE}/wheel" "${CACHE}/tmp"
mkdir -p "${CACHE}/wheel" "${CACHE}/tmp"
# La barra vuelve aunque la descarga falle o se corte (ver aidycos_barra_reabrir).
trap 'rm -rf "${CACHE}/tmp"; aidycos_barra_reabrir || true' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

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

avance 0.25 "Jugoo, Hyprland, AidyCExplorer y AidyCPaint"
copiar_repo https://github.com/aidycsolutions-ctrl/jugoo.git "${JUGOO_REF}" "${CACHE}/repos/jugoo.git"
copiar_repo "${HYPR_REPO}" "${HYPR_REF}" "${CACHE}/repos/hyprConfig.git"
# Sin la copia, el perfil lo descarga al aplicar (o deja el instalado).
copiar_repo https://github.com/aidycsolutions-ctrl/aidycexplorer.git "${EXPLORER_REF}" \
  "${CACHE}/repos/aidycexplorer.git" \
  || echo "Aviso: no se pudo descargar AidyCExplorer; se intentará al aplicar." >&2
copiar_repo https://github.com/aidycsolutions-ctrl/aidypaint.git "${AIDYCOS_AIDYPAINT_REF:-main}" \
  "${CACHE}/repos/aidypaint.git" \
  || echo "Aviso: no se pudo descargar AidyCPaint; se intentará al aplicar." >&2

avance 0.45 "Herramienta aidycos"
# python3-setuptools ya está en el perfil: así pip no descarga nada.
if ! python3 -m pip wheel --quiet --disable-pip-version-check --no-deps --no-build-isolation \
  -w "${CACHE}/wheel" "${ROOT}"; then
  # Sin wheel, install-local.sh lo construye al aplicar.
  python3 -m pip wheel --quiet --disable-pip-version-check --no-deps -w "${CACHE}/wheel" "${ROOT}" \
    || echo "Aviso: no se pudo preparar la herramienta aidycos; se hará al aplicar." >&2
fi

avance 0.55 "Voz"
# Solo añade archivos propios de la voz; sin ella el escritorio funciona igual.
if ! sh "${ROOT}/scripts/aidycos-voice-setup"; then
  echo "Aviso: la voz (Super+I) no quedó lista; ejecuta aidycos-voice-setup con internet." >&2
fi

avance 0.7 "Paquetes"
# Antes del primer apt-get: una barra de Jugoo sin el arreglo de su círculo de
# descargas lanza apt-get sin fin hasta trabar el equipo.
aidycos_barra_cerrar_si_vieja
# Una actualización cortada (equipo apagado a medias) deja APT bloqueado.
if [[ -n "$(dpkg --audit 2>/dev/null)" ]]; then
  echo "Se termina una instalación de paquetes que quedó a medias."
  sudo env DEBIAN_FRONTEND=noninteractive dpkg --force-confold --configure -a || true
  sudo env DEBIAN_FRONTEND=noninteractive apt-get -y -f install || true
fi
lista="${CACHE}/tmp/paquetes"
printf '%s\n' "${AIDYCOS_APT_PERFIL[@]}" "${AIDYCOS_APT_BARRA[@]}" >"${lista}"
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

# Baja los paquetes juntos; si chocan entre sí, uno por uno (con backports el
# que lo necesite). Un choque solo avisa; un fallo de red sí cancela.
bajar() {
  local -a opciones=("${apt_opts[@]}" -y --no-install-recommends)
  local pkg
  if [[ "$1" == backports ]]; then
    opciones+=(-t trixie-backports)
  fi
  shift
  (($#)) || return 0
  if apt-get install -s "${opciones[@]}" "$@" >/dev/null 2>&1; then
    sudo apt-get install --download-only "${opciones[@]}" "$@"
    return
  fi
  for pkg in "$@"; do
    if apt-get install -s "${opciones[@]}" "${pkg}" >/dev/null 2>&1; then
      sudo apt-get install --download-only "${opciones[@]}" "${pkg}" || return 1
    elif apt-get install -s "${opciones[@]}" -t trixie-backports "${pkg}" >/dev/null 2>&1; then
      sudo apt-get install --download-only "${opciones[@]}" -t trixie-backports "${pkg}" || return 1
    else
      echo "Aviso: ${pkg} choca con lo instalado; se deja para después." >&2
    fi
  done
}

if ((${#faltan[@]} + ${#faltan_backports[@]})); then
  echo "Faltan paquetes: ${faltan[*]} ${faltan_backports[*]}"
  apt_opts=(-o DPkg::Lock::Timeout=300)
  sudo apt-get "${apt_opts[@]}" update
  disponibles "${faltan[@]}"
  bajar normal "${DISPONIBLES[@]}"
  disponibles "${faltan_backports[@]}"
  bajar backports "${DISPONIBLES[@]}"
fi

printf '%s\n' "${ROOT}" >"${CACHE}/listo"
avance 1 "Todo descargado"
