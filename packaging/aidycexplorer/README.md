# AidyCExplorer

Explorador de archivos ligero y moderno para Linux (GTK 3). Nació en AidyCOS, pero
funciona en cualquier distribución y se distribuye por separado.

- Lugares habituales (inicio, escritorio, documentos, descargas) y discos montados.
- Copiar, cortar, pegar, renombrar, carpeta nueva (`Ctrl+Mayús+N`) y papelera.
- Arrastrar archivos a otra carpeta, a la barra de lugares o a otras apps (navegador, AidyChat…).
- Barra de ruta con migas: clic en cualquier carpeta para volver a ella; `Ctrl+L` o el lápiz
  para escribir una ruta.
- Vista de lista (nombre, tamaño, tipo, fecha) o iconos grandes (`Ctrl+1` / `Ctrl+2`);
  clic en una cabecera para ordenar.
- Pulsa una letra y solo se ve lo que empieza por ella; escribe varias seguidas para afinar
  («fac»). `Intro` abre la primera, `Retroceso` borra una letra y `Esc` vuelve a mostrar todo.
- Panel de detalles a la derecha con previsualización de imágenes, datos del archivo y
  botones Abrir / Abrir con… (`F9` lo muestra u oculta).
- Espacio libre del disco en la barra de estado y tamaño total de lo seleccionado.
- Tamaño de carpetas: al seleccionar una carpeta se calcula en segundo plano (la ventana
  no se congela); «Ver cuánto pesan las carpetas» llena la columna Tamaño de todas para
  poder ordenarlas. Se cancela solo al cambiar de carpeta; `F5` lo vuelve a medir.
- En ventanas angostas (pantalla dividida) se esconden solos los elementos accesorios.
- Reproductor integrado de audio y video: doble clic en el archivo. Sigue con los demás
  de la carpeta; `Espacio` pausa, `←`/`→` salta 5 s, `N`/`P` siguiente/anterior,
  `F` pantalla completa. Cerrar el explorador no corta la música.
- Extraer comprimidos: doble clic o clic derecho → «Extraer aquí» / «Extraer en…». Admite
  zip, 7z, rar, tar (gz, bz2, xz, zst), gz, bz2 y xz. Si trae varios elementos crea una carpeta con su
  nombre; nunca reemplaza archivos y se puede cancelar. Pide la contraseña de los zip y 7z
  protegidos (los rar con contraseña no se admiten).
- Abrir con… para elegir la aplicación (y, si quieres, dejarla como predeterminada).
- En AidyCOS, `Super+E` abre el explorador y las carpetas del sistema también lo usan.

```bash
aidycexplorer
aidycexplorer ~/Descargas
```

## Instalar en otro equipo

La forma más rápida, en cualquier Linux (instala para tu usuario, sin sudo):

```bash
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycexplorer/main/install.sh | bash
```

Añade opciones así: `… | bash -s -- --system --default`. En Debian/Ubuntu también puedes
descargar el `.deb` de la página de
[Releases](https://github.com/aidycsolutions-ctrl/aidycexplorer/releases).

### Construir los paquetes

Construye los paquetes desde esta carpeta (necesita `dpkg-deb`; `fakeroot` es opcional):

```bash
./build-dist.sh
```

Deja en `dist/`:

- `aidycexplorer_<versión>_all.deb` para Debian, Ubuntu, Linux Mint y derivadas:

  ```bash
  sudo apt install ./aidycexplorer_1.1.0_all.deb
  ```

  Instala también GTK, PyGObject y (recomendado) GStreamer para el reproductor.
  Se quita con `sudo apt remove aidycexplorer`.

- `aidycexplorer-<versión>.tar.gz` para cualquier Linux (Fedora, Arch, openSUSE…):

  ```bash
  tar xf aidycexplorer-1.1.0.tar.gz
  cd aidycexplorer-1.1.0
  ./install.sh            # solo tu usuario, en ~/.local (sin sudo)
  ./install.sh --system   # todos los usuarios, en /opt/aidyc (pide sudo)
  ./install.sh --default  # además, que abra las carpetas por defecto
  ```

  Se quita con `./uninstall.sh` (o `./uninstall.sh --system` si usaste `--system`).
  El instalador deja una copia en `~/.local/share/aidycexplorer/uninstall.sh`
  (o en `/opt/aidyc/aidycexplorer/` con `--system`).

Requisitos: Python 3.9 o superior, PyGObject y GTK 3. El reproductor integrado usa
GStreamer; sin él, los audios y videos se abren con la aplicación del sistema.
Para extraer usa `bsdtar` (paquete `libarchive-tools`) y, si hay contraseña, `7z` (paquete `7zip`).

Licencia MIT (ver `LICENSE`).
