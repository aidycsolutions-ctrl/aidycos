# AidyPaint

Editor de dibujo de AidyCOS con capas (estilo edición Photoshop ligera).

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

```bash
aidypaint
aidypaint ui
aidypaint ~/imagen.png
```
