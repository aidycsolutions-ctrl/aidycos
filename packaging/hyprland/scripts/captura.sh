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

record_video() {
  command -v wf-recorder >/dev/null 2>&1 || {
    zenity --error --title="Grabación de pantalla" --text="Falta wf-recorder. Instala las actualizaciones de AidyCOS e inténtalo de nuevo." || true
    return 1
  }
  local geometry outfile options audio camera device recorder_pid bubble_pid="" rec_log
  local area_choice
  area_choice="$(zenity --list --radiolist --title="Grabar video" --text="Elige el área de grabación" \
    --column="" --column="Área" TRUE "Toda la pantalla" FALSE "Seleccionar región" --hide-header --width=360 --height=220)" || return 0
  if [[ "${area_choice}" == "Seleccionar región" ]]; then
    geometry="$(slurp)" || return 0
  else
    geometry=""
  fi

  local -a devices=()
  shopt -s nullglob
  devices=(/dev/video*)
  shopt -u nullglob
  local -a form_args=(--forms --title="Opciones de grabación" --text="Configura el audio y la cámara"
    --add-checkbox="Grabar audio (entrada predeterminada)")
  if ((${#devices[@]})); then form_args+=(--add-checkbox="Usar cámara en círculo flotante"); fi
  options="$(zenity "${form_args[@]}" --width=420)" || return 0
  IFS='|' read -r audio camera <<<"${options}"
  if [[ "${camera}" == TRUE && ${#devices[@]} -gt 0 ]]; then
    local -a rows=()
    for device in "${devices[@]}"; do rows+=(FALSE "${device}"); done
    # Select the first available camera by default.
    rows[0]=TRUE
    device="$(zenity --list --radiolist --title="Seleccionar cámara" --text="Elige la cámara" \
      --column="" --column="Dispositivo" "${rows[@]}" --hide-header --width=360 --height=260)" || return 0
    [[ -n "${device}" ]] || return 0
  fi

  mkdir -p "${HOME}/Videos"
  outfile="$(zenity --file-selection --save --confirm-overwrite --title="Guardar grabación" \
    --filename="${HOME}/Videos/grabacion-$(date +%Y-%m-%d_%H-%M-%S).mp4")" || return 0
  [[ "${outfile}" == *.mp4 ]] || outfile="${outfile}.mp4"
  mkdir -p "$(dirname "${outfile}")"
  local -a cmd=(wf-recorder --file "${outfile}")
  [[ -n "${geometry}" ]] && cmd+=(--geometry "${geometry}")
  [[ "${audio}" == TRUE ]] && cmd+=(--audio)

  if [[ "${camera}" == TRUE && -n "${device:-}" ]]; then
    python3 "$(dirname "$0")/camera_bubble.py" "${device}" &
    bubble_pid=$!
    # Give the floating preview a moment to open before the first frame is captured.
    sleep 0.8
  fi
  rec_log="$(mktemp --suffix=.log)"
  "${cmd[@]}" >"${rec_log}" 2>&1 &
  recorder_pid=$!
  local recorder_ready=0
  for _ in $(seq 1 30); do
    if ! kill -0 "${recorder_pid}" 2>/dev/null; then break; fi
    if [[ -s "${outfile}" ]]; then recorder_ready=1; break; fi
    sleep 0.2
  done
  if [[ "${recorder_ready}" != 1 ]]; then
    kill -INT "${recorder_pid}" 2>/dev/null || true
    wait "${recorder_pid}" || true
    [[ -n "${bubble_pid}" ]] && kill "${bubble_pid}" 2>/dev/null || true
    local error_text
    error_text="$(tail -n 12 "${rec_log}" 2>/dev/null || true)"
    rm -f "${rec_log}"
    zenity --error --title="No se inició la grabación" \
      --text="$(printf 'wf-recorder no pudo iniciar la captura.\n\n%s' "${error_text:-No se recibió video del compositor. Comprueba que estás en Hyprland.}")" \
      --width=520 || true
    return 1
  fi
  zenity --info --title="🔴 Grabando pantalla" \
    --text="$(printf '🔴 GRABANDO\n\nLa grabación está activa.\nDestino: %s\n\nPulsa el botón para detener y guardar el video.' "${outfile}")" \
    --ok-label="Detener y guardar" --width=420 || true
  kill -INT "${recorder_pid}" 2>/dev/null || true
  wait "${recorder_pid}" || true
  if [[ -n "${bubble_pid}" ]]; then kill "${bubble_pid}" 2>/dev/null || true; wait "${bubble_pid}" 2>/dev/null || true; fi
  if [[ ! -s "${outfile}" ]]; then
    local error_text
    error_text="$(tail -n 12 "${rec_log}" 2>/dev/null || true)"
    rm -f "${rec_log}"
    zenity --error --title="No se guardó el video" \
      --text="$(printf 'La grabación terminó sin datos de video.\n\n%s' "${error_text:-Revisa la configuración de wf-recorder y vuelve a intentarlo.}")" \
      --width=520 || true
    return 1
  fi
  rm -f "${rec_log}"
  zenity --notification --text="Video guardado en $(basename "${outfile}")" || true
}

action="$(zenity --list --radiolist --title="Captura de pantalla" --text="¿Qué quieres hacer?" \
  --column="" --column="Acción" TRUE "Capturar pantalla" FALSE "Grabar video" --hide-header --width=380 --height=220)" || exit 0
if [[ "${action}" == "Grabar video" ]]; then
  record_video
  exit 0
fi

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
