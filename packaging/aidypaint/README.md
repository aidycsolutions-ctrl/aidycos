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
  - *Ver*: arrastra varias imágenes (o una carpeta) a la ventana, usa «➕ Añadir imágenes…»,
    corta una «🧩 Tira de sprites» en filas × columnas, o abre un GIF animado. Se ordenan por
    nombre (frame2 antes que frame10).
  - *Crear*: dibuja en el lienzo y pulsa «🖌️ Añadir el lienzo»; cambia un poco el dibujo y
    vuelve a añadirlo. «✏️ Editar en el lienzo» lleva un fotograma al lienzo y
    «⬅️ Guardar del lienzo» lo devuelve. 🧅 Papel cebolla muestra el fotograma anterior
    transparente, en la vista previa y sobre el lienzo.
  - Velocidad 1–30 fps, modos repetir / ida y vuelta / una vez, «Pausa ×N» por fotograma,
    teclas espacio, ←, →, Inicio, Fin y Supr.
  - Exporta PNG numerados, hoja de sprites PNG o GIF animado (este necesita `python3-pil`).
  - Las imágenes de más de 1280 px se reducen al importarlas para no llenar la RAM.

```bash
aidypaint
aidypaint ui
aidypaint ~/imagen.png
```
