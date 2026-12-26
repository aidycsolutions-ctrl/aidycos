# shellcheck shell=bash
# Jugoo vive en ~/.config/jugoo (su ruta original), no en /opt/aidyc ni dentro
# de los datos de AidyCOS. Estas funciones llevan allí las instalaciones viejas.
# Lo carga install-debian-profile.sh; las pruebas lo cargan por separado.

JUGOO_LEGACY_DIR="${JUGOO_LEGACY_DIR:-/opt/aidyc/jugoo}"
JUGOO_MARKER=.aidycos-managed

jugoo_same_path() {
  [[ -n "$1" && -n "$2" ]] || return 1
  [[ "$(readlink -m -- "$1")" == "$(readlink -m -- "$2")" ]]
}

jugoo_is_tree() {
  [[ -n "$1" && -f "$1/shell/__main__.py" ]]
}

# Checkout de git del usuario (no la copia que despliega AidyCOS).
jugoo_is_user_checkout() {
  jugoo_is_tree "$1" && [[ -e "$1/.git" && ! -e "$1/${JUGOO_MARKER}" ]] \
    && git -C "$1" rev-parse --is-inside-work-tree >/dev/null 2>&1
}

# La barra exporta AIDYCOS_JUGOO_SOURCE a todo lo que abre: una actualización
# lanzada desde ella lo hereda. Solo cuenta como elección si es otra ruta.
jugoo_explicit_source() {
  local requested="$1" configured="$2" dest="$3"
  [[ -n "${requested}" ]] || return 0
  if jugoo_same_path "${requested}" "${JUGOO_LEGACY_DIR}" \
    || jugoo_same_path "${requested}" "${dest}" \
    || jugoo_same_path "${requested}" "${configured}"; then
    return 0
  fi
  printf '%s\n' "${requested}"
}

# Enlaces que impedirían crear la carpeta real: rotos o hacia la copia de /opt.
jugoo_clear_dest_link() {
  local dest="$1"
  [[ -L "${dest}" ]] || return 0
  if [[ ! -e "${dest}" ]] || jugoo_same_path "${dest}" "${JUGOO_LEGACY_DIR}"; then
    rm -f -- "${dest}"
  fi
}

jugoo_set_aside() {
  local dest="$1" target
  [[ -e "${dest}" || -L "${dest}" ]] || return 0
  target="${dest}.aidycos-preserved"
  if [[ -e "${target}" || -L "${target}" ]]; then
    target="${dest}.aidycos-preserved-$(date +%Y%m%d%H%M%S)-$$"
  fi
  mv -- "${dest}" "${target}"
  jugoo_repair_moved_worktree "${target}"
  echo "La copia anterior de ${dest} se conserva en ${target}"
}

# Un worktree enlazado movido con mv sigue registrado en su ruta vieja: git no
# deja crear otro allí y la copia apartada queda "prunable". repair lo apunta a
# la carpeta nueva.
jugoo_repair_moved_worktree() {
  [[ -f "$1/.git" ]] || return 0
  git -C "$1" worktree repair >/dev/null 2>&1 || true
}

# Lleva a DEST el checkout que usa la barra. El que está entre los datos de
# AidyCOS se mueve; uno de otra carpeta (desarrollo) se copia y no se toca.
jugoo_adopt_checkout() {
  local src="$1" dest="$2" data_home="$3" old="$1" real state
  real="$(readlink -f -- "${src}")"
  jugoo_set_aside "${dest}"
  mkdir -p "$(dirname "${dest}")"
  if [[ "${real}" == "$(readlink -m -- "${data_home}/aidycos")"/* ]]; then
    mv -- "${real}" "${dest}"
    git -C "${dest}" worktree repair >/dev/null 2>&1 || true
    # La barra abierta sigue importando de la ruta vieja hasta que se reinicie;
    # jugoo_remove_old_link quita el enlace en la siguiente actualización.
    ln -s -- "${dest}" "${real}"
  elif [[ -f "${real}/.git" ]]; then
    # Worktree enlazado: copiar .git haría que dos carpetas compartan índice.
    # Las copias apartadas por versiones anteriores siguen registradas en DEST.
    local kept
    for kept in "${dest}".aidycos-preserved*; do
      jugoo_repair_moved_worktree "${kept}"
    done
    git -C "${real}" worktree add --detach "${dest}" HEAD
  else
    cp -a -- "${real}" "${dest}"
  fi
  state="${data_home}/aidyship/prueba-barra.json"
  if [[ -f "${state}" ]]; then
    python3 - "${state}" "${old}" "${real}" "${dest}" <<'PY' || true
import json, pathlib, sys
path = pathlib.Path(sys.argv[1])
data = json.loads(path.read_text(encoding="utf-8"))
if data.get("bar") in sys.argv[2:4]:
    data["bar"] = sys.argv[4]
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
  fi
  echo "Jugoo pasó de ${old} a ${dest}"
}

jugoo_remove_old_link() {
  local link="$1/aidycos/jugoo"
  if [[ -L "${link}" ]]; then
    rm -f -- "${link}"
  fi
}

# ¿Queda una barra (o su vigilante) trabajando desde DIR? Se mira el nombre del
# proceso porque las apps abiertas desde la barra heredan su carpeta de trabajo.
jugoo_running_from() {
  local dir proc cwd
  dir="$(readlink -m -- "$1")"
  for proc in /proc/[0-9]*; do
    [[ "$(cat "${proc}/comm" 2>/dev/null || true)" == jugoo ]] || continue
    cwd="$(readlink "${proc}/cwd" 2>/dev/null || true)"
    if [[ "${cwd}" == "${dir}" || "${cwd}" == "${dir}"/* ]]; then
      return 0
    fi
  done
  return 1
}

# Quita la copia de /opt cuando la nueva ya está en uso. Si la barra vieja no
# se cerró, se deja y lo intenta la siguiente actualización.
jugoo_remove_legacy() {
  local dest="$1" wait_steps="${2:-30}"
  [[ -d "${JUGOO_LEGACY_DIR}" && ! -L "${JUGOO_LEGACY_DIR}" ]] || return 0
  jugoo_is_tree "${dest}" || return 0
  if jugoo_same_path "${dest}" "${JUGOO_LEGACY_DIR}"; then
    return 0
  fi
  if [[ ! -e "${JUGOO_LEGACY_DIR}/${JUGOO_MARKER}" ]]; then
    echo "Aviso: ${JUGOO_LEGACY_DIR} no la instaló AidyCOS; se conserva, pero ya no se usa." >&2
    return 0
  fi
  while jugoo_running_from "${JUGOO_LEGACY_DIR}"; do
    if ((wait_steps <= 0)); then
      echo "La barra aún usa ${JUGOO_LEGACY_DIR}; esa copia se quitará en la próxima actualización."
      return 0
    fi
    wait_steps=$((wait_steps - 1))
    sleep 0.5
  done
  if sudo rm -rf -- "${JUGOO_LEGACY_DIR}"; then
    echo "Se quitó la copia duplicada de Jugoo en ${JUGOO_LEGACY_DIR}."
  else
    echo "Aviso: no se pudo quitar ${JUGOO_LEGACY_DIR}." >&2
  fi
}
