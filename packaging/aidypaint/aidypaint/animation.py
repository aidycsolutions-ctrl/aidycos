"""Simulador de animación de AidyPaint: lista de fotogramas y reproducción.

Sirve para dos cosas:

* **Ver** una animación hecha con varias imágenes (o con una tira de sprites
  o un GIF): se ponen en orden y se reproducen a los fotogramas por segundo
  que se quiera.
* **Crear** una animación: cada fotograma se puede mandar al lienzo para
  dibujarlo, traerlo de vuelta y comparar con el anterior (papel cebolla).

Este módulo no depende de GTK, solo de cairo, para poder probarlo sin ventana.
Pensado para equipos modestos: los fotogramas son superficies cairo (pintar
una ya escalada es trabajo de C, no de Python) y las imágenes grandes se
reducen al importarlas (``MAX_FRAME_SIDE``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cairo

# Lado máximo (px) de un fotograma importado: 100 fotogramas de 1280×1280
# ya son ~650 MB de RAM, así que más grande no tiene sentido en 8 GB.
MAX_FRAME_SIDE = 1280
FPS_MIN = 1
FPS_MAX = 30
DEFAULT_FPS = 8
HOLD_MAX = 12

MODE_LOOP = "loop"
MODE_PINGPONG = "pingpong"
MODE_ONCE = "once"
MODES: tuple[tuple[str, str], ...] = (
    (MODE_LOOP, "🔁 Repetir"),
    (MODE_PINGPONG, "↔️ Ida y vuelta"),
    (MODE_ONCE, "▶️ Una vez"),
)


@dataclass
class Frame:
    surface: cairo.ImageSurface
    name: str
    # Cuántos tics dura este fotograma (para hacer pausas sin duplicarlo).
    hold: int = 1


def clone_surface(surface: cairo.ImageSurface) -> cairo.ImageSurface:
    copy = cairo.ImageSurface(cairo.FORMAT_ARGB32, surface.get_width(), surface.get_height())
    ctx = cairo.Context(copy)
    ctx.set_source_surface(surface, 0, 0)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    copy.flush()
    return copy


def fit_size(width: int, height: int, max_side: int = MAX_FRAME_SIDE) -> tuple[int, int]:
    """Tamaño reducido para que el lado mayor no pase de ``max_side``."""
    if width <= max_side and height <= max_side:
        return width, height
    scale = max_side / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def natural_key(name: str) -> list[object]:
    """Orden «humano»: frame2 va antes que frame10."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def split_sheet(surface: cairo.ImageSurface, columns: int, rows: int) -> list[cairo.ImageSurface]:
    """Corta una tira u hoja de sprites en fotogramas, fila por fila."""
    columns = max(1, columns)
    rows = max(1, rows)
    cell_w = surface.get_width() // columns
    cell_h = surface.get_height() // rows
    if cell_w < 1 or cell_h < 1:
        return []
    cells: list[cairo.ImageSurface] = []
    for row in range(rows):
        for col in range(columns):
            cell = cairo.ImageSurface(cairo.FORMAT_ARGB32, cell_w, cell_h)
            ctx = cairo.Context(cell)
            ctx.set_source_surface(surface, -col * cell_w, -row * cell_h)
            ctx.set_operator(cairo.OPERATOR_SOURCE)
            ctx.paint()
            cell.flush()
            cells.append(cell)
    return cells


def paint_checker(ctx: cairo.Context, width: float, height: float, size: float = 10.0) -> None:
    """Fondo de cuadritos para que se note lo transparente."""
    ctx.save()
    ctx.rectangle(0, 0, width, height)
    ctx.clip()
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    ctx.set_source_rgb(0.85, 0.87, 0.89)
    rows = int(height // size) + 1
    cols = int(width // size) + 1
    for row in range(rows):
        for col in range(cols):
            if (row + col) % 2:
                ctx.rectangle(col * size, row * size, size, size)
    ctx.fill()
    ctx.restore()


class AnimationModel:
    def __init__(self) -> None:
        self.frames: list[Frame] = []
        self.current = 0
        self.fps = DEFAULT_FPS
        self.mode = MODE_LOOP
        self.onion = False
        # Hay cambios sin exportar (para avisar al cerrar).
        self.dirty = False
        self.changed_callbacks: list[Callable[[], None]] = []

    # ── avisos ───────────────────────────────────────────────────────────

    def notify(self, *, edited: bool = False) -> None:
        if edited:
            self.dirty = True
        for callback in list(self.changed_callbacks):
            callback()

    # ── edición de la lista ──────────────────────────────────────────────

    def __len__(self) -> int:
        return len(self.frames)

    def _clamp_current(self) -> None:
        if not self.frames:
            self.current = 0
        else:
            self.current = max(0, min(self.current, len(self.frames) - 1))

    def add(self, surface: cairo.ImageSurface, name: str | None = None, index: int | None = None) -> int:
        frame = Frame(surface, name or f"Fotograma {len(self.frames) + 1}")
        if index is None or index >= len(self.frames):
            self.frames.append(frame)
            index = len(self.frames) - 1
        else:
            index = max(0, index)
            self.frames.insert(index, frame)
        self.current = index
        self.notify(edited=True)
        return index

    def add_many(self, items: list[tuple[cairo.ImageSurface, str]]) -> None:
        if not items:
            return
        for surface, name in items:
            self.frames.append(Frame(surface, name))
        self.current = len(self.frames) - len(items)
        self.notify(edited=True)

    def duplicate(self, index: int | None = None) -> None:
        index = self.current if index is None else index
        if not 0 <= index < len(self.frames):
            return
        src = self.frames[index]
        self.frames.insert(index + 1, Frame(clone_surface(src.surface), src.name + " (copia)", src.hold))
        self.current = index + 1
        self.notify(edited=True)

    def remove(self, index: int | None = None) -> None:
        index = self.current if index is None else index
        if not 0 <= index < len(self.frames):
            return
        del self.frames[index]
        self.current = index if index < len(self.frames) else index - 1
        self._clamp_current()
        self.notify(edited=True)

    def clear(self) -> None:
        self.frames.clear()
        self.current = 0
        self.dirty = False
        self.notify()

    def move(self, delta: int, index: int | None = None) -> None:
        index = self.current if index is None else index
        target = index + delta
        if not (0 <= index < len(self.frames) and 0 <= target < len(self.frames)):
            return
        self.frames[index], self.frames[target] = self.frames[target], self.frames[index]
        self.current = target
        self.notify(edited=True)

    def reverse(self) -> None:
        self.frames.reverse()
        self.current = len(self.frames) - 1 - self.current
        self._clamp_current()
        self.notify(edited=True)

    def replace(self, surface: cairo.ImageSurface, index: int | None = None) -> None:
        index = self.current if index is None else index
        if not 0 <= index < len(self.frames):
            return
        self.frames[index].surface = surface
        self.notify(edited=True)

    def set_hold(self, hold: int, index: int | None = None) -> None:
        index = self.current if index is None else index
        if not 0 <= index < len(self.frames):
            return
        self.frames[index].hold = max(1, min(HOLD_MAX, int(hold)))
        self.notify(edited=True)

    def index_of(self, frame: Frame | None) -> int | None:
        """Índice de un fotograma por identidad (el índice cambia al reordenar)."""
        if frame is None:
            return None
        for i, item in enumerate(self.frames):
            if item is frame:
                return i
        return None

    def select(self, index: int) -> None:
        if not self.frames:
            return
        index = max(0, min(index, len(self.frames) - 1))
        if index != self.current:
            self.current = index
            self.notify()

    def set_fps(self, fps: int) -> None:
        self.fps = max(FPS_MIN, min(FPS_MAX, int(fps)))

    # ── reproducción ─────────────────────────────────────────────────────

    def size(self) -> tuple[int, int]:
        """Tamaño del escenario: el del fotograma más grande."""
        if not self.frames:
            return 0, 0
        return (
            max(f.surface.get_width() for f in self.frames),
            max(f.surface.get_height() for f in self.frames),
        )

    def playback_order(self) -> list[int]:
        """Índices tal como se ven, un elemento por tic (con pausas y modo)."""
        if not self.frames:
            return []
        indices = list(range(len(self.frames)))
        if self.mode == MODE_PINGPONG and len(indices) > 2:
            indices = indices + indices[-2:0:-1]
        elif self.mode == MODE_PINGPONG and len(indices) == 2:
            indices = [0, 1]
        order: list[int] = []
        for index in indices:
            order.extend([index] * self.frames[index].hold)
        return order

    def duration_seconds(self) -> float:
        return len(self.playback_order()) / self.fps if self.frames else 0.0

    def step_position(self, position: int) -> int | None:
        """Siguiente posición en ``playback_order``; ``None`` si terminó (modo una vez)."""
        order = self.playback_order()
        if not order:
            return None
        nxt = position + 1
        if nxt < len(order):
            return nxt
        return None if self.mode == MODE_ONCE else 0

    def position_of(self, index: int) -> int:
        order = self.playback_order()
        try:
            return order.index(index)
        except ValueError:
            return 0

    # ── dibujo ───────────────────────────────────────────────────────────

    def render(
        self,
        ctx: cairo.Context,
        width: float,
        height: float,
        index: int | None = None,
        *,
        onion: bool | None = None,
        checker: bool = True,
    ) -> tuple[float, float, float] | None:
        """Pinta el fotograma centrado y ajustado a ``width``×``height``.

        Devuelve (escala, x, y) del escenario o ``None`` si no hay fotogramas.
        """
        if not self.frames:
            return None
        index = self.current if index is None else index
        index = max(0, min(index, len(self.frames) - 1))
        onion = self.onion if onion is None else onion
        stage_w, stage_h = self.size()
        scale = min(width / stage_w, height / stage_h)
        ox = (width - stage_w * scale) / 2
        oy = (height - stage_h * scale) / 2
        ctx.save()
        ctx.translate(ox, oy)
        ctx.scale(scale, scale)
        if checker:
            paint_checker(ctx, stage_w, stage_h, max(4.0, 10.0 / scale))
        # Ampliado ×2 o más: pixeles nítidos (pixel art); si no, suave.
        filt = cairo.FILTER_NEAREST if scale >= 2 else cairo.FILTER_GOOD
        if onion and index > 0:
            self._paint_frame(ctx, index - 1, stage_w, stage_h, filt, alpha=0.3)
        self._paint_frame(ctx, index, stage_w, stage_h, filt)
        ctx.restore()
        return scale, ox, oy

    def _paint_frame(
        self, ctx: cairo.Context, index: int, stage_w: int, stage_h: int, filt: int, alpha: float = 1.0
    ) -> None:
        surface = self.frames[index].surface
        x = (stage_w - surface.get_width()) / 2
        y = (stage_h - surface.get_height()) / 2
        ctx.set_source_surface(surface, x, y)
        ctx.get_source().set_filter(filt)
        if alpha >= 1.0:
            ctx.paint()
        else:
            ctx.paint_with_alpha(alpha)

    def stage_surface(self, index: int, *, background: tuple[float, float, float] | None = None) -> cairo.ImageSurface:
        """El fotograma en el tamaño del escenario (todos iguales al exportar)."""
        stage_w, stage_h = self.size()
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, stage_w, stage_h)
        ctx = cairo.Context(out)
        if background is not None:
            ctx.set_source_rgb(*background)
            ctx.paint()
        self._paint_frame(ctx, index, stage_w, stage_h, cairo.FILTER_GOOD)
        out.flush()
        return out

    # ── exportar ─────────────────────────────────────────────────────────

    def export_png_sequence(self, folder: Path, prefix: str = "fotograma") -> list[Path]:
        folder.mkdir(parents=True, exist_ok=True)
        digits = max(3, len(str(len(self.frames))))
        written: list[Path] = []
        for i in range(len(self.frames)):
            path = folder / f"{prefix}_{i + 1:0{digits}d}.png"
            self.stage_surface(i).write_to_png(str(path))
            written.append(path)
        self.dirty = False
        return written

    def export_spritesheet(self, path: Path, columns: int | None = None) -> tuple[int, int]:
        """Guarda una hoja de sprites PNG; devuelve (columnas, filas)."""
        count = len(self.frames)
        if count == 0:
            raise ValueError("No hay fotogramas")
        columns = count if not columns else max(1, min(columns, count))
        rows = (count + columns - 1) // columns
        stage_w, stage_h = self.size()
        sheet = cairo.ImageSurface(cairo.FORMAT_ARGB32, stage_w * columns, stage_h * rows)
        ctx = cairo.Context(sheet)
        for i in range(count):
            ctx.save()
            ctx.translate((i % columns) * stage_w, (i // columns) * stage_h)
            self._paint_frame(ctx, i, stage_w, stage_h, cairo.FILTER_GOOD)
            ctx.restore()
        sheet.flush()
        path.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_to_png(str(path))
        self.dirty = False
        return columns, rows

    def export_gif(self, path: Path) -> None:
        """GIF animado (necesita python3-pil). Fondo blanco: el GIF no tiene alfa real."""
        from PIL import Image  # noqa: PLC0415 — opcional

        if not self.frames:
            raise ValueError("No hay fotogramas")
        images = []
        durations = []
        base = 1000 / self.fps
        indices = list(range(len(self.frames)))
        if self.mode == MODE_PINGPONG and len(indices) > 2:
            indices = indices + indices[-2:0:-1]
        for index in indices:
            surface = self.stage_surface(index, background=(1.0, 1.0, 1.0))
            image = Image.frombuffer(
                "RGBA",
                (surface.get_width(), surface.get_height()),
                bytes(surface.get_data()),
                "raw",
                "BGRA",
                surface.get_stride(),
                1,
            ).convert("RGB")
            images.append(image)
            durations.append(max(20, round(base * self.frames[index].hold)))
        path.parent.mkdir(parents=True, exist_ok=True)
        images[0].save(
            str(path),
            save_all=True,
            append_images=images[1:],
            duration=durations,
            loop=1 if self.mode == MODE_ONCE else 0,
            disposal=2,
            optimize=False,
        )
        self.dirty = False


def gif_supported() -> bool:
    try:
        import PIL.Image  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def load_gif_frames(path: Path) -> tuple[list[tuple[cairo.ImageSurface, int]], int | None]:
    """Fotogramas de un GIF animado con su duración (ms). Necesita python3-pil.

    Devuelve (fotogramas, fps sugerido).
    """
    from PIL import Image, ImageSequence  # noqa: PLC0415

    frames: list[tuple[cairo.ImageSurface, int]] = []
    with Image.open(str(path)) as image:
        for frame in ImageSequence.Iterator(image):
            rgba = frame.convert("RGBA")
            w, h = fit_size(*rgba.size)
            if (w, h) != rgba.size:
                rgba = rgba.resize((w, h))
            # cairo quiere BGRA premultiplicado.
            r, g, b, a = rgba.split()
            premul = Image.merge("RGBA", (b, g, r, a)).convert("RGBa")
            data = bytearray(premul.tobytes("raw", "RGBa"))
            stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            target = surface.get_data()
            row = w * 4
            for y in range(h):
                target[y * stride : y * stride + row] = data[y * row : (y + 1) * row]
            surface.mark_dirty()
            frames.append((surface, int(frame.info.get("duration", 100) or 100)))
    if not frames:
        return [], None
    shortest = min(ms for _s, ms in frames) or 100
    fps = max(FPS_MIN, min(FPS_MAX, round(1000 / shortest)))
    return frames, fps
