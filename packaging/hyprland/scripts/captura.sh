#!/usr/bin/env bash
# Ask full screen vs region, capture → clipboard, then ask whether to save.
# Losing focus on the save dialog counts as “No guardar”.
set -euo pipefail

tmp="$(mktemp --suffix=.png)"
trap 'rm -f "${tmp}"' EXIT

_clients_json() {
  hyprctl -j clients 2>/dev/null || true
}

_active_window_json() {
  hyprctl -j activewindow 2>/dev/null || true
}

_has_capture_dialog() {
  local json="$1"
  [[ -n "${json}" ]] || return 1
  printf '%s' "${json}" | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)
if not isinstance(data, list):
    data = [data]
for win in data:
    if not isinstance(win, dict):
        continue
    title = str(win.get("title") or "")
    if "Captura de pantalla" in title:
        raise SystemExit(0)
raise SystemExit(1)
'
}

# Wait until the mode dialog is gone and the compositor has redrawn.
wait_dialog_gone() {
  local i
  for i in $(seq 1 50); do
    if ! _has_capture_dialog "$(_clients_json)"; then
      # One more frame so grim does not catch the closing animation.
      sleep 0.25
      return 0
    fi
    sleep 0.05
  done
  sleep 0.25
}

choose_mode() {
  # OK → full screen; extra button → region; Cancel → abort.
  local choice status
  set +e
  choice="$(
    zenity --question \
      --title="Captura de pantalla" \
      --text="¿Qué quieres capturar?" \
      --ok-label="Pantalla completa" \
      --extra-button="Seleccionar región" \
      --cancel-label="Cancelar" 2>/dev/null
  )"
  status=$?
  set -e
  if [[ "${status}" -eq 0 ]]; then
    printf '%s\n' "full"
  elif [[ "${choice}" == "Seleccionar región" ]]; then
    printf '%s\n' "region"
  else
    return 1
  fi
}

mode="$(choose_mode)" || exit 0
wait_dialog_gone

if [[ "${mode}" == "region" ]]; then
  geometry="$(slurp)" || exit 0
  grim -g "${geometry}" "${tmp}"
else
  grim "${tmp}"
fi
wl-copy --type image/png <"${tmp}"

_is_save_dialog() {
  local json="$1"
  [[ -n "${json}" ]] || return 1
  printf '%s' "${json}" | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)
title = str(data.get("title") or "")
klass = str(data.get("class") or data.get("initialClass") or "")
ok = (
    "Captura de pantalla" in title
    or "zenity" in klass.casefold()
    or "Zenity" in klass
)
raise SystemExit(0 if ok else 1)
'
}

ask_to_save() {
  zenity --question \
    --title="Captura de pantalla" \
    --text="¿Quieres guardar esta captura?" \
    --ok-label="Guardar" \
    --cancel-label="No guardar" &
  dialog_pid=$!
  focused_once=0
  while kill -0 "${dialog_pid}" 2>/dev/null; do
    active="$(_active_window_json)"
    if _is_save_dialog "${active}"; then
      focused_once=1
    elif [[ "${focused_once}" == 1 ]]; then
      # Clicked elsewhere / switched away → same as “No guardar”.
      kill "${dialog_pid}" 2>/dev/null || true
      wait "${dialog_pid}" 2>/dev/null || true
      return 1
    fi
    sleep 0.1
  done
  if wait "${dialog_pid}"; then
    return 0
  fi
  return 1
}

if ask_to_save; then
  capture_dir="${HOME}/Imágenes/Capturas"
  mkdir -p "${capture_dir}"
  stamp="$(date +%Y-%m-%d_%H-%M-%S)"
  cp "${tmp}" "${capture_dir}/captura-${stamp}.png"
  zenity --notification --text="Captura guardada en Imágenes/Capturas" || true
fi
