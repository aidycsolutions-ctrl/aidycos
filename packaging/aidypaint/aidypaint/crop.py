"""Marco de recorte con proporción fija o libre. Solo cuentas, sin GTK."""

from __future__ import annotations

import math
from dataclasses import dataclass

# Etiqueta, proporción (None = libre, 0 = la de la imagen) y para qué sirve.
RATIOS: tuple[tuple[str, float | None, str], ...] = (
    ("Libre", None, "Cualquier tamaño"),
    ("Original", 0.0, "La misma proporción de la imagen"),
    ("Cuadrado 1:1", 1.0, "Foto de perfil, publicación cuadrada"),
    ("4:5", 4 / 5, "Publicación vertical de Instagram"),
    ("3:4", 3 / 4, "Foto vertical"),
    ("4:3", 4 / 3, "Foto horizontal, presentación clásica"),
    ("2:3", 2 / 3, "Foto impresa vertical"),
    ("3:2", 3 / 2, "Foto impresa horizontal"),
    ("16:9", 16 / 9, "Video, YouTube, pantalla"),
    ("9:16", 9 / 16, "Historias, estados, Reels y TikTok"),
)
MIN_SIDE = 16
HANDLES = {
    "nw": (-1, -1), "n": (0, -1), "ne": (1, -1), "e": (1, 0),
    "se": (1, 1), "s": (0, 1), "sw": (-1, 1), "w": (-1, 0),
}  # fmt: skip


@dataclass
class CropBox:
    """Marco dentro de una imagen de ``width`` × ``height``."""

    width: int
    height: int
    ratio: float | None = None

    def __post_init__(self) -> None:
        self.x = self.y = 0.0
        self.w, self.h = float(self.width), float(self.height)

    def set_ratio(self, ratio: float | None) -> None:
        """El marco más grande de esa proporción, centrado donde estaba."""
        self.ratio = (self.width / self.height) if ratio == 0 else ratio
        if self.ratio is None:
            return
        cx, cy = self.x + self.w / 2, self.y + self.h / 2
        self.w = min(self.width, self.height * self.ratio)
        self.h = self.w / self.ratio
        self._place(cx - self.w / 2, cy - self.h / 2)

    def _place(self, x: float, y: float) -> None:
        self.x = max(0.0, min(self.width - self.w, x))
        self.y = max(0.0, min(self.height - self.h, y))

    def handle_at(self, px: float, py: float, slop: float) -> str | None:
        for name, (sx, sy) in HANDLES.items():
            hx = self.x + self.w * (sx + 1) / 2
            hy = self.y + self.h * (sy + 1) / 2
            # Los lados se agarran por todo el borde; las esquinas van primero.
            if sx and sy and math.hypot(px - hx, py - hy) <= slop * 1.4:
                return name
        inside_x = self.x - slop <= px <= self.x + self.w + slop
        inside_y = self.y - slop <= py <= self.y + self.h + slop
        if inside_x and inside_y:
            for name, distance in (
                ("w", abs(px - self.x)),
                ("e", abs(px - self.x - self.w)),
                ("n", abs(py - self.y)),
                ("s", abs(py - self.y - self.h)),
            ):
                if distance <= slop:
                    return name
            return "move"
        return None

    def drag(self, handle: str, start: tuple[float, float, float, float], dx: float, dy: float) -> None:
        """Aplica un arrastre medido desde ``start`` (x, y, w, h al empezar)."""
        x0, y0, w0, h0 = start
        if handle == "move":
            self._place(x0 + dx, y0 + dy)
            return
        sx, sy = HANDLES[handle]
        room_w = self._room(sx, x0, w0, self.width)
        room_h = self._room(sy, y0, h0, self.height)
        w, h = w0 + sx * dx, h0 + sy * dy
        if self.ratio is None:
            w = max(min(MIN_SIDE, room_w), min(room_w, w))
            h = max(min(MIN_SIDE, room_h), min(room_h, h))
        else:
            if sx == 0:
                w = h * self.ratio
            elif sy != 0:
                w = max(w, h * self.ratio)
            largest = min(room_w, room_h * self.ratio)
            smallest = min(largest, max(MIN_SIDE, MIN_SIDE * self.ratio))
            w = max(smallest, min(largest, w))
            h = w / self.ratio
        self.w, self.h = w, h
        # El lado contrario al que se arrastra no se mueve.
        self._place(x0 + (w0 - w) * (1 - sx) / 2, y0 + (h0 - h) * (1 - sy) / 2)

    @staticmethod
    def _room(side: int, start: float, size: float, total: float) -> float:
        if side > 0:
            return total - start
        if side < 0:
            return start + size
        middle = start + size / 2
        return 2 * min(middle, total - middle)

    def rect(self) -> tuple[int, int, int, int]:
        """Marco en píxeles enteros, siempre dentro de la imagen."""
        w = max(1, min(self.width, round(self.w)))
        h = max(1, min(self.height, round(self.h)))
        return min(round(self.x), self.width - w), min(round(self.y), self.height - h), w, h
