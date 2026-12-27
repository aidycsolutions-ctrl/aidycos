#!/usr/bin/env bash
# Diagnóstico de la actualización de AidyCOS. SOLO LEE: no cambia nada.
#   bash aidycos-diagnostico.sh > diagnostico-$(hostname).txt 2>&1
set -u

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/aidycos"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
t() { printf '\n===== %s =====\n' "$1"; }

t "Equipo"
hostname; uptime; free -m | head -2; nproc
grep -m1 'model name' /proc/cpuinfo

t "Copias de aidycos-update y jugoo en el PATH (debe haber UNA de cada uno)"
type -a aidycos-update jugoo 2>&1 | sort -u
for f in /usr/local/bin/aidycos-update /usr/local/bin/jugoo; do
  [[ -e "$f" ]] && echo "SOBRA $f ($(stat -c '%U %y' "$f")): copia vieja que ya no se instala"
done
grep -q 'OPT_JUGOO=/opt/aidyc/jugoo' /usr/local/bin/jugoo 2>/dev/null \
  && echo "  -> /usr/local/bin/jugoo es el lanzador viejo: arranca la barra desde /opt/aidyc/jugoo"
echo "PATH de esta terminal: $PATH"
# Hyprland no deja leer su entorno; la barra sí y lo heredó de él.
for pid in $(pgrep -f 'jugoo_aidycos_boot.py$|-m shell$' | head -1); do
  echo "PATH de la barra (sesión gráfica): $(tr '\0' '\n' </proc/$pid/environ | sed -n 's/^PATH=//p')"
done

t "Dónde vive Jugoo (debe ser solo ~/.config/jugoo)"
echo "jugoo-source: $(cat "$CONF/aidycos/jugoo-source" 2>&1)"
for d in "$CONF/jugoo" /opt/aidyc/jugoo "$DATA/jugoo"; do
  if [[ -e "$d" || -L "$d" ]]; then
    printf '%s -> %s  marcador=%s  git=%s\n' "$d" "$(readlink -f "$d")" \
      "$([[ -e $d/.aidycos-managed ]] && echo si || echo no)" \
      "$(git -C "$d" rev-parse --short HEAD 2>/dev/null || echo no)"
  fi
done
ls -d "$CONF"/jugoo.aidycos-preserved* 2>/dev/null
echo "Archivos de root dentro de ~/.config/jugoo: $(find "$CONF/jugoo/" ! -user "$(id -un)" 2>/dev/null | wc -l)"

t "Barra Jugoo en ejecución (desde qué carpeta)"
for p in $(pgrep -x jugoo; pgrep -f 'jugoo_aidycos_boot|python3 -m shell'); do
  echo "pid $p cwd=$(readlink /proc/$p/cwd) cmd=$(tr '\0' ' ' </proc/$p/cmdline)"
done | sort -u

t "Mascota y teclado (necesita el grupo input, también en la barra que corre)"
id -nG "$(id -un)" | tr ' ' '\n' | grep -qx input && echo "usuario en el grupo input: si" || echo "usuario en el grupo input: NO"
gid="$(getent group input | cut -d: -f3)"
for p in $(pgrep -f 'jugoo_aidycos_boot.py$|-m shell$'); do
  grep '^Groups:' "/proc/$p/status" | tr '\t ' '\n\n' | grep -qx "${gid:-x}" \
    && echo "barra $p con permiso: si" || echo "barra $p con permiso: NO (cerrar sesión o reiniciar)"
done
ls -l /dev/input/by-id /dev/input/by-path 2>/dev/null | grep -- '-event-kbd' || echo "sin teclados en /dev/input/by-*"

t "Versión instalada vs. GitHub"
echo "github-commit: $(cat "$DATA/github-commit" 2>&1)"
cat "$DATA/version.json" "$DATA/update-state.json" 2>&1
echo "jugoo-pendiente: $(cat "$DATA/jugoo-pendiente" 2>/dev/null || echo ninguno)"
echo "update-pide:"; cat "$DATA/update-pide" 2>/dev/null

t "Bloqueo de la actualización (quién lo tiene)"
ls -l "$DATA/update-check.lock" 2>&1
command -v fuser >/dev/null && fuser -v "$DATA/update-check.lock" 2>&1
pgrep -af 'aidycos-update|install-debian-profile|/apply\.sh|preparar-actualizacion|apt-get|dpkg|g\+\+' || echo "nada corriendo"
ls -d "${TMPDIR:-/tmp}"/aidycos-update.* 2>/dev/null && echo "^ restos de actualizaciones cortadas (pueden contener sudo-pass)"

t "Temporizador diario (si mató actualizaciones aceptadas desde su ventana)"
systemctl --user status aidycos-update-check.timer aidycos-update-check.service --no-pager 2>&1 | head -20
journalctl --user -u aidycos-update-check.service --since -14d --no-pager 2>&1 | tail -40

t "APT/dpkg a medias"
dpkg --audit 2>&1 | head; ls /run/reboot-required 2>/dev/null

t "Plugins de Hyprland (se recompilan con g++ si no cargan)"
cat "$HOME/.local/lib/jugoo/"*.hyprland-version 2>&1
hyprctl version 2>/dev/null | head -1
hyprctl plugin list 2>&1 | grep -i plugin

t "Últimas 80 líneas de update.log"
tail -n 80 "$DATA/update.log" 2>&1
