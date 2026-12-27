#!/usr/bin/env bash
# Captura y grabación de pantalla de AidyCOS (la interfaz está en captura.py).
#   captura.sh            elegir zona, ventana o pantalla (foto)
#   captura.sh video      lo mismo, empezando en modo video
#   captura.sh pantalla   foto inmediata de la pantalla actual
# Si ya se está grabando, cualquiera de ellas detiene la grabación.
exec /usr/bin/python3 "$(dirname "$(readlink -f "$0")")/captura.py" "$@"
