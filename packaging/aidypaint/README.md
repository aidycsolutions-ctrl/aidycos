# AidyPaint

Visor de imágenes y editor de dibujo para Linux (GTK 3), con capas (estilo edición Photoshop ligera).

- Capas: crear, duplicar, ocultar, opacidad, reordenar y fusionar.
- Transformar selección/capa: escalar y rotar (menú Editar).
- Brillo / contraste sobre la selección o la capa activa.
- Cuadrícula guía (Opciones o menú Ver).
- Herramientas: selección, lápiz, pincel (con opacidad), borrador, relleno, gotero y texto.
- Formas: línea, rectángulo, redondeado, elipse, triángulo, rombo y flecha.
- Zoom: botones +/−, menú Ver, `Ctrl` + rueda, `Ctrl++` / `Ctrl+-` / `Ctrl+0`.
- Color 1 / Color 2, paleta inferior y «Editar colores…».
- Abrir / guardar PNG compuesto (también JPEG/BMP).
- **Aprende a dibujar** (botón 🖍️ en la cabecera o menú «Aprende a dibujar»): dibujos guiados
  figura a figura para niños — casa, carro, silla, árbol, sol, cohete, barco, flor, gato y muñeco de nieve.
  Cada paso muestra la figura punteada que toca y elige la herramienta sola; se arrastra del punto verde
  al rojo. Incluye «Hazlo por mí», «Saltar», «Atrás», 🧲 imán (acomoda la pieza si se acercan) y
  modo para colorear (solo contornos, luego el cubo de pintura).
- **Animación** (botón 🎞️ en la cabecera o menú «Animación»): simulador de movimiento.
  - *Crear*: pulsa 🎞️ y tu dibujo pasa a ser el fotograma 1; aparece la barra de fotogramas
    sobre el lienzo. «➕ Nuevo fotograma» guarda el dibujo y abre el siguiente: con
    «Copiar dibujo» empieza con una copia (solo cambias lo que se mueve); sin él empieza en
    blanco con 🧅 papel cebolla para calcar. ◀ ▶, las miniaturas o RePág/AvPág cambian de
    fotograma y **cada fotograma se guarda solo**. Deshacer no cruza de un fotograma a otro.
  - *Ver*: «▶ Ver animación» abre la ventana de reproducción (flotante). Ahí también se
    arrastran imágenes o carpetas, «➕ Añadir imágenes…», «🧩 Tira de sprites» (filas × columnas)
    o un GIF animado; se ordenan por nombre (frame2 antes que frame10). «✏️ Dibujar este» lleva
    cualquier fotograma al lienzo.
  - Velocidad 1–30 fps, modos repetir / ida y vuelta / una vez, «Pausa ×N» por fotograma,
    teclas espacio, ←, →, Inicio, Fin y Supr en la ventana de reproducción.
  - Exporta PNG numerados, hoja de sprites PNG o GIF animado (este necesita `python3-pil`).
    Al salir avisa si la animación no se ha exportado.
  - Las imágenes de más de 1280 px se reducen al importarlas para no llenar la RAM.
- AidyPaint usa siempre su tema claro (aunque el sistema esté en oscuro) y en Hyprland la
  ventana es opaca (`config/aidycos.lua`), para ver los colores tal cual. Las columnas de
  herramientas y opciones tienen scroll, así la paleta se ve también en pantallas de 768 px.

- **Recortar** (botón ✂️, menú Imagen o `Ctrl+Mayús+X`): libre, original, cuadrado 1:1, 4:5, 3:4, 4:3,
  2:3, 3:2, 16:9 y 9:16. Se arrastra el marco o sus bordes; `Intro` recorta, `Esc` cancela y
  `Ctrl+Z` deshace. También desde el visor, con su botón «Recortar».
- **Visor de imágenes** (`aidypaint ver`): es lo que se abre al hacer doble clic en una imagen.
  Solo mira, nunca cambia el archivo: zoom con la rueda, `+` / `−`, `0` ajustar, `1` tamaño real;
  arrastrar para moverse, `←` / `→` para las demás de la carpeta, `R` girar la vista, `F11` pantalla
  completa. **Editar** (`Ctrl+E`) abre la imagen en AidyPaint. El instalador lo deja como
  predeterminado sin pisar otro programa que hayas elegido tú.

```bash
aidypaint
aidypaint ver ~/imagen.png
aidypaint ui
aidypaint ~/imagen.png
```

## Instalar en otro equipo

Funciona en cualquier Linux de escritorio; no necesita AidyCOS ni AidyC. Instala para tu
usuario (solo pide la contraseña si faltan dependencias):

```bash
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidypaint/main/install.sh | bash
```

Para que además las imágenes se abran con el visor: `… | bash -s -- --default`.
También hay paquetes en [Releases](https://github.com/aidycsolutions-ctrl/aidypaint/releases):

- **Debian, Ubuntu, Linux Mint:** `sudo apt install ./aidypaint_<versión>_all.deb`.
  Se quita con `sudo apt remove aidypaint`.
- **Cualquier Linux** (Fedora, Arch, openSUSE…):

  ```bash
  tar xf aidypaint-<versión>.tar.gz
  cd aidypaint-<versión>
  ./install.sh            # solo tu usuario, en ~/.local
  ./install.sh --system   # todos los usuarios, en /opt/aidyc (pide sudo)
  ./install.sh --default  # además, abrir las imágenes con el visor
  ```

  Se quita con `./uninstall.sh` (o `./uninstall.sh --system`). Queda una copia en
  `~/.local/share/aidypaint/uninstall.sh`.

Requisitos: Python 3.9 o superior, PyGObject, pycairo y GTK 3. Con Pillow también exporta GIF
y abre WebP.

Los paquetes se construyen con `./build-dist.sh` y quedan en `dist/`.

Licencia MIT (ver `LICENSE`).
