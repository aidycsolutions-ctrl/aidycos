"""Dibujo guiado de AidyPaint: plantillas para aprender a dibujar figura a figura.

Cada plantilla (casa, carro, silla…) es una lista de pasos. Cada paso es una
forma de la caja de herramientas (rectángulo, círculo, triángulo, línea…) con
su caja en unidades de la plantilla. ``GuideSession`` coloca la plantilla en el
lienzo, sabe en qué paso va el niño y decide si lo que arrastró se parece lo
suficiente a la pieza que toca.

Este módulo no depende de GTK ni de cairo: los nombres de herramienta son los
mismos valores de texto que ``canvas.Tool`` (``"rect"``, ``"ellipse"``…).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

BOX_TOOLS = frozenset({"rect", "rounded", "ellipse", "triangle", "diamond"})
LINE_TOOLS = frozenset({"line", "arrow"})
GUIDE_TOOLS = BOX_TOOLS | LINE_TOOLS

TOOL_WORDS: dict[str, str] = {
    "rect": "el rectángulo ⬜",
    "rounded": "el rectángulo redondeado ▢",
    "ellipse": "el círculo ⚪",
    "triangle": "el triángulo 🔺",
    "diamond": "el rombo 🔷",
    "line": "la línea ✏️",
    "arrow": "la flecha ➡️",
}

PRAISE = (
    "¡Muy bien! 👏",
    "¡Genial! ⭐",
    "¡Excelente! 🎉",
    "¡Así se hace! 💪",
    "¡Perfecto! 🌟",
    "¡Qué bonito! 💖",
)

RETRY_MISS = "¡Casi! Empieza en el punto verde 🟢 y suelta en el punto rojo 🔴."
RETRY_TINY = "Mantén apretado el botón y arrastra hasta el punto rojo 🔴."

# Distancia mínima (px del lienzo) que se perdona al niño en cada esquina.
MIN_TOLERANCE = 28.0
# Además se perdona esta fracción del tamaño de la pieza.
TOLERANCE_FRACTION = 0.28


@dataclass(frozen=True)
class GuideStep:
    tool: str
    x0: float
    y0: float
    x1: float
    y1: float
    color: str
    name: str

    @property
    def is_line(self) -> bool:
        return self.tool in LINE_TOOLS

    def hint(self) -> str:
        return f"Dibuja {self.name} con {TOOL_WORDS.get(self.tool, self.tool)}"


@dataclass(frozen=True)
class GuideTemplate:
    key: str
    name: str
    emoji: str
    width: float
    height: float
    steps: tuple[GuideStep, ...]
    # Para el mensaje final: "¡Terminaste tu casa!"
    owner_phrase: str


def _step(tool: str, x0: float, y0: float, x1: float, y1: float, color: str, name: str) -> GuideStep:
    return GuideStep(tool, float(x0), float(y0), float(x1), float(y1), color, name)


def _sun_rays() -> tuple[GuideStep, ...]:
    names = (
        "un rayo hacia arriba",
        "un rayo a la derecha",
        "un rayo hacia abajo",
        "un rayo a la izquierda",
        "un rayo en diagonal",
        "otro rayo en diagonal",
        "otro rayo más",
        "el último rayo",
    )
    angles = (270, 0, 90, 180, 315, 45, 135, 225)
    rays = []
    for name, deg in zip(names, angles):
        rad = math.radians(deg)
        x0 = 50 + 31 * math.cos(rad)
        y0 = 50 + 31 * math.sin(rad)
        x1 = 50 + 47 * math.cos(rad)
        y1 = 50 + 47 * math.sin(rad)
        rays.append(_step("line", round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1), "#FF7F27", name))
    return tuple(rays)


GUIDE_TEMPLATES: tuple[GuideTemplate, ...] = (
    GuideTemplate(
        "casa",
        "Casa",
        "🏠",
        100,
        100,
        (
            _step("rect", 15, 45, 85, 95, "#FFC90E", "la pared"),
            _step("rect", 64, 14, 74, 34, "#B97A57", "la chimenea"),
            _step("triangle", 8, 12, 92, 46, "#ED1C24", "el techo"),
            _step("rect", 42, 66, 58, 95, "#8B4513", "la puerta"),
            _step("rect", 22, 55, 36, 68, "#99D9EA", "una ventana"),
            _step("rect", 64, 55, 78, 68, "#99D9EA", "la otra ventana"),
        ),
        "tu casa",
    ),
    GuideTemplate(
        "carro",
        "Carro",
        "🚗",
        140,
        80,
        (
            _step("rounded", 35, 8, 100, 45, "#ED1C24", "la cabina"),
            _step("rounded", 8, 32, 132, 62, "#ED1C24", "la carrocería"),
            _step("rect", 42, 15, 64, 32, "#99D9EA", "la ventana de atrás"),
            _step("rect", 70, 15, 93, 32, "#99D9EA", "la ventana de adelante"),
            _step("ellipse", 22, 48, 50, 76, "#102027", "la rueda de atrás"),
            _step("ellipse", 90, 48, 118, 76, "#102027", "la rueda de adelante"),
            _step("ellipse", 31, 57, 41, 67, "#C3C3C3", "el centro de la rueda"),
            _step("ellipse", 99, 57, 109, 67, "#C3C3C3", "el centro de la otra rueda"),
            _step("ellipse", 122, 38, 130, 46, "#FFF200", "el faro"),
        ),
        "tu carro",
    ),
    GuideTemplate(
        "silla",
        "Silla",
        "🪑",
        80,
        100,
        (
            _step("rect", 18, 5, 62, 50, "#B97A57", "el respaldo"),
            _step("rect", 25, 12, 55, 43, "#FFAEC9", "el cojín del respaldo"),
            _step("rect", 12, 50, 68, 60, "#8B4513", "el asiento"),
            _step("line", 26, 60, 26, 88, "#8B4513", "una pata de atrás"),
            _step("line", 54, 60, 54, 88, "#8B4513", "la otra pata de atrás"),
            _step("line", 16, 60, 16, 96, "#8B4513", "una pata de adelante"),
            _step("line", 64, 60, 64, 96, "#8B4513", "la otra pata de adelante"),
        ),
        "tu silla",
    ),
    GuideTemplate(
        "arbol",
        "Árbol",
        "🌳",
        100,
        110,
        (
            _step("rect", 42, 58, 58, 106, "#8B4513", "el tronco"),
            _step("ellipse", 12, 4, 88, 72, "#22B14C", "la copa"),
            _step("ellipse", 30, 26, 40, 36, "#ED1C24", "una manzana"),
            _step("ellipse", 58, 18, 68, 28, "#ED1C24", "otra manzana"),
            _step("ellipse", 55, 46, 65, 56, "#ED1C24", "la última manzana"),
        ),
        "tu árbol",
    ),
    GuideTemplate(
        "sol",
        "Sol",
        "☀️",
        100,
        100,
        (
            _step("ellipse", 26, 26, 74, 74, "#FFC90E", "el sol"),
            *_sun_rays(),
            _step("ellipse", 39, 39, 46, 48, "#102027", "un ojo"),
            _step("ellipse", 54, 39, 61, 48, "#102027", "el otro ojo"),
        ),
        "tu sol",
    ),
    GuideTemplate(
        "cohete",
        "Cohete",
        "🚀",
        80,
        120,
        (
            _step("rounded", 25, 25, 55, 95, "#F4F7F8", "el cuerpo"),
            _step("triangle", 25, 4, 55, 27, "#ED1C24", "la punta"),
            _step("ellipse", 31, 38, 49, 56, "#00A2E8", "la ventana"),
            _step("triangle", 8, 70, 28, 100, "#ED1C24", "un ala"),
            _step("triangle", 52, 70, 72, 100, "#ED1C24", "la otra ala"),
            _step("ellipse", 30, 93, 50, 118, "#FF7F27", "el fuego"),
        ),
        "tu cohete",
    ),
    GuideTemplate(
        "barco",
        "Barco",
        "⛵",
        120,
        100,
        (
            _step("line", 60, 4, 60, 68, "#8B4513", "el mástil"),
            _step("triangle", 62, 10, 100, 62, "#FFF200", "la vela grande"),
            _step("triangle", 22, 22, 58, 62, "#F4F7F8", "la vela pequeña"),
            _step("rounded", 14, 64, 106, 84, "#B97A57", "el barco"),
            _step("rect", 2, 82, 118, 98, "#00A2E8", "el mar"),
            _step("rect", 60, 4, 74, 13, "#ED1C24", "la bandera"),
        ),
        "tu barco",
    ),
    GuideTemplate(
        "flor",
        "Flor",
        "🌸",
        80,
        110,
        (
            _step("line", 40, 50, 40, 106, "#22B14C", "el tallo"),
            _step("ellipse", 40, 68, 62, 80, "#B5E61D", "una hoja"),
            _step("ellipse", 18, 82, 40, 94, "#B5E61D", "la otra hoja"),
            _step("ellipse", 31, 6, 49, 32, "#FFAEC9", "el pétalo de arriba"),
            _step("ellipse", 31, 32, 49, 58, "#FFAEC9", "el pétalo de abajo"),
            _step("ellipse", 14, 23, 40, 41, "#FFAEC9", "el pétalo de la izquierda"),
            _step("ellipse", 40, 23, 66, 41, "#FFAEC9", "el pétalo de la derecha"),
            _step("ellipse", 32, 24, 48, 40, "#FFC90E", "el centro"),
        ),
        "tu flor",
    ),
    GuideTemplate(
        "gato",
        "Gato",
        "🐱",
        100,
        90,
        (
            _step("triangle", 16, 4, 40, 36, "#FF7F27", "una oreja"),
            _step("triangle", 60, 4, 84, 36, "#FF7F27", "la otra oreja"),
            _step("ellipse", 10, 18, 90, 88, "#FF7F27", "la cabeza"),
            _step("ellipse", 28, 40, 42, 56, "#22B14C", "un ojo"),
            _step("ellipse", 58, 40, 72, 56, "#22B14C", "el otro ojo"),
            _step("diamond", 45, 58, 55, 67, "#FFAEC9", "la nariz"),
            _step("line", 40, 64, 8, 60, "#102027", "un bigote"),
            _step("line", 40, 68, 8, 72, "#102027", "otro bigote"),
            _step("line", 60, 64, 92, 60, "#102027", "un bigote del otro lado"),
            _step("line", 60, 68, 92, 72, "#102027", "el último bigote"),
        ),
        "tu gato",
    ),
    GuideTemplate(
        "muneco",
        "Muñeco de nieve",
        "⛄",
        80,
        110,
        (
            _step("ellipse", 12, 64, 68, 108, "#F4F7F8", "la bola de abajo"),
            _step("ellipse", 19, 38, 61, 70, "#F4F7F8", "la bola del medio"),
            _step("ellipse", 25, 14, 55, 42, "#F4F7F8", "la cabeza"),
            _step("rect", 29, 0, 51, 16, "#102027", "el sombrero"),
            _step("rect", 22, 14, 58, 19, "#102027", "el ala del sombrero"),
            _step("ellipse", 33, 23, 38, 28, "#102027", "un ojo"),
            _step("ellipse", 42, 23, 47, 28, "#102027", "el otro ojo"),
            _step("ellipse", 37, 46, 43, 52, "#ED1C24", "un botón"),
            _step("ellipse", 37, 56, 43, 62, "#ED1C24", "otro botón"),
        ),
        "tu muñeco de nieve",
    ),
)

TEMPLATES_BY_KEY: dict[str, GuideTemplate] = {tpl.key: tpl for tpl in GUIDE_TEMPLATES}


def fit_template(
    template: GuideTemplate,
    width: float,
    height: float,
    *,
    margin: float = 0.08,
) -> tuple[float, float, float]:
    """Return (scale, offset_x, offset_y) to center the template in a width×height area."""
    avail_w = max(1.0, width * (1.0 - 2.0 * margin))
    avail_h = max(1.0, height * (1.0 - 2.0 * margin))
    scale = min(avail_w / template.width, avail_h / template.height)
    ox = (width - template.width * scale) / 2.0
    oy = (height - template.height * scale) / 2.0
    return scale, ox, oy


def step_box(step: GuideStep, scale: float, ox: float, oy: float) -> tuple[float, float, float, float]:
    return (
        ox + step.x0 * scale,
        oy + step.y0 * scale,
        ox + step.x1 * scale,
        oy + step.y1 * scale,
    )


def _sorted_box(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = box
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def shape_error(tool: str, target: tuple[float, float, float, float], drawn: tuple[float, float, float, float]) -> float:
    """Largest corner/endpoint distance between the target piece and what was drawn."""
    if tool in LINE_TOOLS:
        ax0, ay0, ax1, ay1 = target
        bx0, by0, bx1, by1 = drawn
        same = max(math.hypot(ax0 - bx0, ay0 - by0), math.hypot(ax1 - bx1, ay1 - by1))
        flipped = max(math.hypot(ax0 - bx1, ay0 - by1), math.hypot(ax1 - bx0, ay1 - by0))
        return min(same, flipped)
    tl, tt, tr, tb = _sorted_box(target)
    dl, dt, dr, db = _sorted_box(drawn)
    return max(abs(tl - dl), abs(tt - dt), abs(tr - dr), abs(tb - db))


def shape_tolerance(tool: str, target: tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = target
    if tool in LINE_TOOLS:
        size = math.hypot(x1 - x0, y1 - y0)
    else:
        size = max(abs(x1 - x0), abs(y1 - y0))
    return max(MIN_TOLERANCE, TOLERANCE_FRACTION * size)


_session_ids = itertools.count(1)


class GuideSession:
    """Progress of one child drawing one template on one canvas."""

    def __init__(
        self,
        template: GuideTemplate,
        canvas_width: float,
        canvas_height: float,
        *,
        colored: bool = True,
        magnet: bool = True,
    ) -> None:
        self.template = template
        self.id = next(_session_ids)
        self.index = 0
        self.colored = colored
        self.magnet = magnet
        self.pulse = 0.0
        self.scale, self.ox, self.oy = fit_template(template, canvas_width, canvas_height)
        self.feedback = "¡Vamos a dibujar! Sigue la figura punteada azul."
        self.mood = "info"
        self._praise_count = 0

    @property
    def total(self) -> int:
        return len(self.template.steps)

    @property
    def finished(self) -> bool:
        return self.index >= self.total

    @property
    def current(self) -> GuideStep | None:
        if self.finished:
            return None
        return self.template.steps[self.index]

    @property
    def outline_width(self) -> float:
        return max(3.0, self.scale * 0.7)

    @property
    def line_width(self) -> float:
        return max(6.0, self.scale * 1.8)

    def to_canvas(self, step: GuideStep) -> tuple[float, float, float, float]:
        return step_box(step, self.scale, self.ox, self.oy)

    def matches(self, step: GuideStep, drawn: tuple[float, float, float, float]) -> bool:
        target = self.to_canvas(step)
        return shape_error(step.tool, target, drawn) <= shape_tolerance(step.tool, target)

    def title(self) -> str:
        tpl = self.template
        if self.finished:
            return f"{tpl.emoji} {tpl.name} — ¡Terminado!"
        return f"{tpl.emoji} {tpl.name} — Paso {self.index + 1} de {self.total}"

    def hint(self) -> str:
        step = self.current
        if step is None:
            return "Puedes pintarlo con el cubo de pintura 🪣 o elegir otro dibujo."
        return step.hint() + ".\nArrastra del punto verde 🟢 al punto rojo 🔴."

    def _say(self, text: str, mood: str) -> None:
        self.feedback = text
        self.mood = mood

    def say_retry(self, *, tiny: bool = False) -> None:
        self._say(RETRY_TINY if tiny else RETRY_MISS, "retry")

    def say_wrong_tool(self) -> None:
        step = self.current
        if step is None:
            return
        self._say(f"Para este paso usa {TOOL_WORDS.get(step.tool, step.tool)}.", "retry")

    def advance(self, *, praise: str | None = None) -> None:
        if self.finished:
            return
        self.index += 1
        if self.finished:
            self._say(f"¡Terminaste {self.template.owner_phrase}! 🎉🎉", "done")
            return
        if praise is None:
            praise = PRAISE[self._praise_count % len(PRAISE)]
            self._praise_count += 1
        self._say(praise, "ok")

    def set_index(self, index: int, *, message: str | None = None) -> None:
        self.index = max(0, min(self.total, int(index)))
        if self.finished:
            self._say(f"¡Terminaste {self.template.owner_phrase}! 🎉🎉", "done")
        else:
            self._say(message or "Vuelve a intentarlo con calma. 🙂", "info")
