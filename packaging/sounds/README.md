# Sonidos de AidyCOS

`aidycsound.*` suena al iniciar sesión en todos los equipos con AidyCOS
(`scripts/aidycos-login-sound`, lanzado por Hyprland con `exec-once`).

El `aidycsound.wav` actual es el sonido oficial de AidyCOS. Para
cambiarlo:

1. Borra `aidycsound.wav` y pon aquí tu archivo como `aidycsound.<ext>`.
   Formatos admitidos: `.oga`, `.ogg`, `.wav`, `.flac`, `.mp3`.
   Deja solo un `aidycsound.*` en esta carpeta.
2. Haz commit y actualiza los equipos (`aidycos-update`). El instalador lo copia a
   `/usr/share/sounds/aidycos/`.

Recomendado: de 1 a 3 segundos y sin silencio al principio.

Probarlo sin cerrar sesión:

```bash
scripts/aidycos-login-sound --sound-dir packaging/sounds --delay 0
```

Cada usuario puede apagarlo en Configuraciones → General → "Sonido al iniciar sesión".
