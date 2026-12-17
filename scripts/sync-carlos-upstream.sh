#!/usr/bin/env bash
# Trae las novedades de los repos originales de Carlos (jugoo y hyprConfig)
# y muestra qué hay nuevo y qué chocaría con tus cambios.
#
# Es de solo lectura para tus configuraciones: solo actualiza las referencias
# remotas refs/remotes/upstream/* de cada checkout. No cambia de rama, no
# fusiona, no toca archivos de trabajo ni ~/.config/hypr ni /opt/aidyc/jugoo.
#
# Uso:
#   scripts/sync-carlos-upstream.sh            # resumen de ambos repos
#   scripts/sync-carlos-upstream.sh --log      # además lista los commits nuevos
#
# Rutas configurables:
#   AIDYC_PROYECTOS   (por defecto ~/Documentos/Proyectos_AidyC)
#   JUGOO_CHECKOUT    (por defecto $AIDYC_PROYECTOS/jugoo)
#   JUGOO_BRANCH      (por defecto origin/main: la rama publicada de tu fork,
#                      la que instala AidyCOS; AIDYCOS_JUGOO_REF en el instalador)
#   HYPR_CHECKOUT     (por defecto $AIDYC_PROYECTOS/hyprConfig)
#   HYPR_BRANCH       (por defecto main)
set -euo pipefail

PROYECTOS="${AIDYC_PROYECTOS:-${HOME}/Documentos/Proyectos_AidyC}"
SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
JUGOO_CHECKOUT="${JUGOO_CHECKOUT:-}"
if [[ -z "${JUGOO_CHECKOUT}" ]]; then
  source_file="${XDG_CONFIG_HOME:-${HOME}/.config}/aidycos/jugoo-source"
  if [[ -r "${source_file}" ]]; then
    IFS= read -r JUGOO_CHECKOUT <"${source_file}" || true
  fi
fi
JUGOO_CHECKOUT="${JUGOO_CHECKOUT:-${SCRIPT_ROOT}/jugoo}"
JUGOO_BRANCH="${JUGOO_BRANCH:-origin/main}"
HYPR_CHECKOUT="${HYPR_CHECKOUT:-${PROYECTOS}/hyprConfig}"
HYPR_BRANCH="${HYPR_BRANCH:-main}"

JUGOO_URL=https://github.com/CarlosJGO/jugoo.git
HYPR_URL=https://github.com/CarlosJGO/hyprConfig.git

show_log=0
[[ "${1:-}" == "--log" ]] && show_log=1

revisar() {
  local nombre="$1" dir="$2" url="$3" rama="$4"
  echo "== ${nombre}  (${dir}, rama ${rama})"
  if ! git -C "${dir}" rev-parse --git-dir >/dev/null 2>&1; then
    echo "   No es un checkout de git; se omite." >&2
    return 0
  fi
  if ! git -C "${dir}" fetch --quiet --prune "${url}" '+refs/heads/*:refs/remotes/upstream/*'; then
    echo "   No se pudo descargar ${url}" >&2
    return 0
  fi
  # Comparar con lo publicado: actualiza también origin/* (solo referencias).
  if [[ "${rama}" == origin/* ]]; then
    git -C "${dir}" fetch --quiet origin || echo "   No se pudo actualizar origin; se usa la copia local de ${rama}." >&2
  fi
  if ! git -C "${dir}" rev-parse --verify --quiet "${rama}^{commit}" >/dev/null; then
    echo "   No existe la rama ${rama} en este checkout; se omite." >&2
    return 0
  fi

  local base=upstream/main
  local nuevos propios
  nuevos="$(git -C "${dir}" rev-list --count "${rama}..${base}")"
  propios="$(git -C "${dir}" rev-list --count "${base}..${rama}")"
  echo "   Carlos tiene ${nuevos} commit(s) que tu rama no tiene; tu rama tiene ${propios} propio(s)."
  if [[ -n "$(git -C "${dir}" status --porcelain --untracked-files=no)" ]]; then
    echo "   Ojo: hay cambios sin commit en el checkout (no se tocan)."
  fi

  if [[ "${nuevos}" == 0 ]]; then
    echo "   Al día."
    return 0
  fi
  if [[ "${show_log}" == 1 ]]; then
    git -C "${dir}" log --oneline "${rama}..${base}" | sed 's/^/     /'
  fi

  # Fusión simulada en memoria: no escribe en el árbol de trabajo ni en ramas.
  local salida conflictos
  if salida="$(git -C "${dir}" merge-tree --write-tree --name-only --no-messages "${rama}" "${base}")"; then
    echo "   Fusión limpia posible: git -C '${dir}' merge ${base}"
  else
    conflictos="$(printf '%s\n' "${salida}" | sed -n '2,/^$/p' | sed '/^$/d')"
    echo "   La fusión chocaría en $(printf '%s\n' "${conflictos}" | wc -l) archivo(s):"
    printf '%s\n' "${conflictos}" | sed 's/^/     /'
  fi
}

revisar "jugoo"      "${JUGOO_CHECKOUT}" "${JUGOO_URL}" "${JUGOO_BRANCH}"
echo
revisar "hyprConfig" "${HYPR_CHECKOUT}"  "${HYPR_URL}"  "${HYPR_BRANCH}"
echo "   (AidyCOS no instala este repo: la config de Carlos es Lua y la tuya"
echo "    hyprland.conf. Lo nuevo de Carlos se traduce a mano.)"
echo
echo "Tu Hyprland activo sigue siendo: $(readlink -f "${HOME}/.config/hypr" 2>/dev/null || echo '~/.config/hypr')"
