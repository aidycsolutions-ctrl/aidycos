"""Cairo canvas with layers, tools and undo for AidyPaint."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Callable

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from .guide import GuideSession, GuideStep, GuideTemplate, fit_template, step_box  # noqa: E402

# Prefer a color-emoji capable stack when available (Debian: fonts-noto-color-emoji).
TEXT_FONT = "Sans, Noto Color Emoji, Symbola"
TEXT_FONT_CSS = 'Sans, "Noto Color Emoji", Symbola'


class Tool(str, Enum):
    SELECT = "select"
    PENCIL = "pencil"
    BRUSH = "brush"
    ERASER = "eraser"
    FILL = "fill"
    PICKER = "picker"
    TEXT = "text"
    LINE = "line"
    RECT = "rect"
    ROUNDED = "rounded"
    ELLIPSE = "ellipse"
    TRIANGLE = "triangle"
    DIAMOND = "diamond"
    ARROW = "arrow"


SHAPE_TOOLS = frozenset(
    {
        Tool.LINE,
        Tool.RECT,
        Tool.ROUNDED,
        Tool.ELLIPSE,
        Tool.TRIANGLE,
        Tool.DIAMOND,
        Tool.ARROW,
    }
)

DEFAULT_WIDTH = 800
DEFAULT_HEIGHT = 600
MAX_UNDO = 30
WHITE = (1.0, 1.0, 1.0, 1.0)


@dataclass
class PaintColor:
    r: float
    g: float
    b: float
    a: float = 1.0

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.r, self.g, self.b, self.a)

    def to_hex(self) -> str:
        return "#{:02X}{:02X}{:02X}".format(
            max(0, min(255, round(self.r * 255))),
            max(0, min(255, round(self.g * 255))),
            max(0, min(255, round(self.b * 255))),
        )

    @classmethod
    def from_hex(cls, value: str) -> "PaintColor":
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        if len(text) != 6:
            return cls(0.0, 0.0, 0.0)
        return cls(
            int(text[0:2], 16) / 255.0,
            int(text[2:4], 16) / 255.0,
            int(text[4:6], 16) / 255.0,
        )

    @classmethod
    def from_rgba8(cls, r: int, g: int, b: int, a: int = 255) -> "PaintColor":
        return cls(r / 255.0, g / 255.0, b / 255.0, a / 255.0)


PALETTE = (
    PaintColor.from_hex("#000000"),
    PaintColor.from_hex("#7F7F7F"),
    PaintColor.from_hex("#880015"),
    PaintColor.from_hex("#ED1C24"),
    PaintColor.from_hex("#FF7F27"),
    PaintColor.from_hex("#FFF200"),
    PaintColor.from_hex("#22B14C"),
    PaintColor.from_hex("#00A2E8"),
    PaintColor.from_hex("#3F48CC"),
    PaintColor.from_hex("#A349A4"),
    PaintColor.from_hex("#FFFFFF"),
    PaintColor.from_hex("#C3C3C3"),
    PaintColor.from_hex("#B97A57"),
    PaintColor.from_hex("#FFAEC9"),
    PaintColor.from_hex("#FFC90E"),
    PaintColor.from_hex("#EFE4B0"),
    PaintColor.from_hex("#B5E61D"),
    PaintColor.from_hex("#99D9EA"),
    PaintColor.from_hex("#7092BE"),
    PaintColor.from_hex("#C8BFE7"),
    PaintColor.from_hex("#0B3D4A"),
    PaintColor.from_hex("#3DDC97"),
    PaintColor.from_hex("#F4F7F8"),
    PaintColor.from_hex("#102027"),
    PaintColor.from_hex("#8B4513"),
    PaintColor.from_hex("#FFD700"),
    PaintColor.from_hex("#40E0D0"),
    PaintColor.from_hex("#800080"),
)


# Corner + edge handles for interactive selection resize.
_RESIZE_HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")


@dataclass
class Selection:
    x: int
    y: int
    w: int
    h: int
    floating: cairo.ImageSurface | None = None

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def handle_points(self) -> dict[str, tuple[float, float]]:
        mx = self.x + self.w / 2.0
        my = self.y + self.h / 2.0
        return {
            "nw": (float(self.x), float(self.y)),
            "n": (mx, float(self.y)),
            "ne": (float(self.right), float(self.y)),
            "e": (float(self.right), my),
            "se": (float(self.right), float(self.bottom)),
            "s": (mx, float(self.bottom)),
            "sw": (float(self.x), float(self.bottom)),
            "w": (float(self.x), my),
        }

    def handle_at(self, px: float, py: float, *, slop: float = 8.0) -> str | None:
        """Return resize handle id under the pointer, preferring corners."""
        best: str | None = None
        best_dist = slop
        for name in _RESIZE_HANDLES:
            hx, hy = self.handle_points()[name]
            dist = max(abs(px - hx), abs(py - hy))
            if dist <= best_dist:
                best = name
                best_dist = dist
        return best

    def normalized(self) -> "Selection":
        x, y, w, h = self.x, self.y, self.w, self.h
        if w < 0:
            x += w
            w = -w
        if h < 0:
            y += h
            h = -h
        return Selection(x, y, max(1, w), max(1, h), self.floating)


@dataclass
class Layer:
    name: str
    surface: cairo.ImageSurface
    visible: bool = True
    opacity: float = 1.0

    def clone(self) -> "Layer":
        return Layer(self.name, _clone_surface(self.surface), self.visible, self.opacity)


@dataclass
class DocSnapshot:
    layers: list[Layer]
    active: int
    # Guided-drawing progress at the time of the snapshot (so undo/redo rewinds steps too).
    guide_id: int | None = None
    guide_index: int = 0


def _clone_surface(surface: cairo.ImageSurface) -> cairo.ImageSurface:
    clone = cairo.ImageSurface(cairo.FORMAT_ARGB32, surface.get_width(), surface.get_height())
    ctx = cairo.Context(clone)
    ctx.set_source_surface(surface, 0, 0)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    return clone


def _blank_surface(width: int, height: int, *, opaque_white: bool = False) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    if opaque_white:
        ctx.set_source_rgba(*WHITE)
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        ctx.paint()
    else:
        ctx.set_operator(cairo.OPERATOR_CLEAR)
        ctx.paint()
    return surface


def _crop_surface(surface: cairo.ImageSurface, x: int, y: int, w: int, h: int) -> cairo.ImageSurface:
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(out)
    ctx.set_source_surface(surface, -x, -y)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    return out


def _clear_rect(surface: cairo.ImageSurface, x: int, y: int, w: int, h: int) -> None:
    ctx = cairo.Context(surface)
    ctx.set_operator(cairo.OPERATOR_CLEAR)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def _color_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def _make_color_transparent(
    surface: cairo.ImageSurface,
    key: PaintColor,
    *,
    tolerance: int = 18,
) -> cairo.ImageSurface:
    """Clone surface and punch pixels near key color to alpha 0."""
    out = _clone_surface(surface)
    data = out.get_data()
    stride = out.get_stride()
    key_rgb = (
        max(0, min(255, round(key.r * 255))),
        max(0, min(255, round(key.g * 255))),
        max(0, min(255, round(key.b * 255))),
    )
    width = out.get_width()
    height = out.get_height()
    for y in range(height):
        for x in range(width):
            r, g, b, a = _pixel_at(data, stride, x, y)
            if a == 0:
                continue
            if _color_distance((r, g, b), key_rgb) <= tolerance:
                _write_pixel(data, stride, x, y, (0, 0, 0, 0))
    out.mark_dirty()
    return out


def _opaque_bounds(surface: cairo.ImageSurface) -> tuple[int, int, int, int] | None:
    """Bounding box of pixels with alpha > 0, or None if empty."""
    data = surface.get_data()
    stride = surface.get_stride()
    width = surface.get_width()
    height = surface.get_height()
    min_x, min_y = width, height
    max_x, max_y = -1, -1
    for y in range(height):
        for x in range(width):
            if data[y * stride + x * 4 + 3] == 0:
                continue
            if x < min_x:
                min_x = x
            if y < min_y:
                min_y = y
            if x > max_x:
                max_x = x
            if y > max_y:
                max_y = y
    if max_x < 0:
        return None
    return (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)


def _clear_masked(dest: cairo.ImageSurface, x: int, y: int, mask: cairo.ImageSurface) -> None:
    """Clear dest pixels where mask has alpha > 0."""
    data_dest = dest.get_data()
    data_mask = mask.get_data()
    stride_d = dest.get_stride()
    stride_m = mask.get_stride()
    dw, dh = dest.get_width(), dest.get_height()
    mw, mh = mask.get_width(), mask.get_height()
    for my in range(mh):
        dy = y + my
        if dy < 0 or dy >= dh:
            continue
        for mx in range(mw):
            dx = x + mx
            if dx < 0 or dx >= dw:
                continue
            if data_mask[my * stride_m + mx * 4 + 3] == 0:
                continue
            _write_pixel(data_dest, stride_d, dx, dy, (0, 0, 0, 0))
    dest.mark_dirty()


def _stroke_setup(ctx: cairo.Context, color: PaintColor, width: float) -> None:
    ctx.set_operator(cairo.OPERATOR_OVER)
    ctx.set_source_rgba(*color.as_tuple())
    ctx.set_line_width(max(1.0, width))
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)


def _rounded_rect(ctx: cairo.Context, left: float, top: float, w: float, h: float, radius: float) -> None:
    radius = min(radius, w / 2.0, h / 2.0)
    right = left + w
    bottom = top + h
    ctx.new_sub_path()
    ctx.arc(right - radius, top + radius, radius, -math.pi / 2, 0)
    ctx.arc(right - radius, bottom - radius, radius, 0, math.pi / 2)
    ctx.arc(left + radius, bottom - radius, radius, math.pi / 2, math.pi)
    ctx.arc(left + radius, top + radius, radius, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def _draw_shape(
    ctx: cairo.Context,
    tool: Tool,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: PaintColor,
    width: float,
    *,
    filled: bool = False,
) -> None:
    _stroke_setup(ctx, color, width)
    if tool == Tool.LINE:
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
        ctx.stroke()
        return
    if tool == Tool.ARROW:
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
        ctx.stroke()
        angle = math.atan2(y1 - y0, x1 - x0)
        head = max(10.0, width * 3.0)
        ctx.move_to(x1, y1)
        ctx.line_to(x1 - head * math.cos(angle - 0.4), y1 - head * math.sin(angle - 0.4))
        ctx.move_to(x1, y1)
        ctx.line_to(x1 - head * math.cos(angle + 0.4), y1 - head * math.sin(angle + 0.4))
        ctx.stroke()
        return

    if not _box_shape_path(ctx, tool, x0, y0, x1, y1):
        return
    if filled:
        ctx.fill_preserve()
    ctx.stroke()


def _box_shape_path(ctx: cairo.Context, tool: str, x0: float, y0: float, x1: float, y1: float) -> bool:
    """Append the closed path of a box shape; False if the tool is not a box shape."""
    left, right = sorted((x0, x1))
    top, bottom = sorted((y0, y1))
    w = max(1.0, right - left)
    h = max(1.0, bottom - top)
    if tool == Tool.RECT:
        ctx.rectangle(left, top, w, h)
    elif tool == Tool.ROUNDED:
        _rounded_rect(ctx, left, top, w, h, min(18.0, min(w, h) / 4.0))
    elif tool == Tool.ELLIPSE:
        ctx.save()
        ctx.translate(left + w / 2.0, top + h / 2.0)
        ctx.scale(max(w / 2.0, 0.5), max(h / 2.0, 0.5))
        ctx.new_sub_path()
        ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
        ctx.close_path()
        ctx.restore()
    elif tool == Tool.TRIANGLE:
        ctx.move_to(left + w / 2.0, top)
        ctx.line_to(right, bottom)
        ctx.line_to(left, bottom)
        ctx.close_path()
    elif tool == Tool.DIAMOND:
        ctx.move_to(left + w / 2.0, top)
        ctx.line_to(right, top + h / 2.0)
        ctx.line_to(left + w / 2.0, bottom)
        ctx.line_to(left, top + h / 2.0)
        ctx.close_path()
    else:
        return False
    return True


GUIDE_INK = PaintColor.from_hex("#1B2428")
_GUIDE_BLUE = (0.0, 0.55, 0.85)
_GUIDE_START = (0.13, 0.69, 0.3)
_GUIDE_END = (0.93, 0.11, 0.14)


def _draw_guide_piece(
    ctx: cairo.Context,
    tool: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    fill: PaintColor | None,
    ink: PaintColor,
    outline: float,
    line_width: float,
) -> None:
    """Draw one finished guided piece: colored fill (optional) with a dark outline."""
    if tool in (Tool.LINE, Tool.ARROW):
        _draw_shape(ctx, Tool(tool), x0, y0, x1, y1, fill or ink, line_width)
        return
    ctx.save()
    ctx.new_path()
    if not _box_shape_path(ctx, tool, x0, y0, x1, y1):
        ctx.restore()
        return
    if fill is not None:
        ctx.set_source_rgba(*fill.as_tuple())
        ctx.fill_preserve()
    _stroke_setup(ctx, ink, outline)
    ctx.stroke()
    ctx.restore()


def _guide_dot(ctx: cairo.Context, x: float, y: float, rgb: tuple[float, float, float], radius: float) -> None:
    ctx.new_path()
    ctx.arc(x, y, radius + 2.5, 0, 2 * math.pi)
    ctx.set_source_rgb(1, 1, 1)
    ctx.fill()
    ctx.arc(x, y, radius, 0, 2 * math.pi)
    ctx.set_source_rgb(*rgb)
    ctx.fill()


def _draw_guide_overlay(ctx: cairo.Context, guide: GuideSession) -> None:
    """Ghost of the remaining pieces plus the pulsing piece the child must draw now."""
    step = guide.current
    if step is None:
        return
    pulse = max(0.0, min(1.0, guide.pulse))
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    # Upcoming pieces: faint dashes so the child sees the whole picture.
    ctx.set_dash([6.0, 6.0])
    ctx.set_line_width(2.0)
    for future in guide.template.steps[guide.index + 1 :]:
        fx0, fy0, fx1, fy1 = guide.to_canvas(future)
        ctx.new_path()
        if future.is_line:
            ctx.move_to(fx0, fy0)
            ctx.line_to(fx1, fy1)
        else:
            _box_shape_path(ctx, future.tool, fx0, fy0, fx1, fy1)
        ctx.set_source_rgba(0.35, 0.42, 0.47, 0.3)
        ctx.stroke()

    x0, y0, x1, y1 = guide.to_canvas(step)
    hint = PaintColor.from_hex(step.color)

    # Bounding box for shapes whose corners are not on the outline (circle, triangle…).
    if not step.is_line and step.tool != Tool.RECT:
        ctx.new_path()
        ctx.set_dash([3.0, 5.0])
        ctx.set_line_width(1.5)
        ctx.rectangle(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        ctx.set_source_rgba(*_GUIDE_BLUE, 0.45)
        ctx.stroke()

    # Current piece: soft colored fill + marching blue dashes.
    ctx.new_path()
    if step.is_line:
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
    else:
        _box_shape_path(ctx, step.tool, x0, y0, x1, y1)
        ctx.set_source_rgba(hint.r, hint.g, hint.b, 0.18 + 0.2 * pulse)
        ctx.fill_preserve()
    ctx.set_dash([12.0, 7.0], -19.0 * pulse)
    ctx.set_line_width(5.0 if step.is_line else 4.0)
    ctx.set_source_rgba(*_GUIDE_BLUE, 0.7 + 0.3 * pulse)
    ctx.stroke()

    # Drag direction: dotted line from the green start to the red end.
    if not step.is_line:
        ctx.new_path()
        ctx.set_dash([2.0, 6.0])
        ctx.set_line_width(2.0)
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
        ctx.set_source_rgba(*_GUIDE_BLUE, 0.5)
        ctx.stroke()
    ctx.set_dash([])
    radius = 8.0 + 3.0 * pulse
    _guide_dot(ctx, x0, y0, _GUIDE_START, radius)
    _guide_dot(ctx, x1, y1, _GUIDE_END, radius)
    ctx.restore()


def render_guide_preview(
    ctx: cairo.Context,
    template: GuideTemplate,
    width: float,
    height: float,
    *,
    current: int | None = None,
    colored: bool = True,
) -> None:
    """Draw the finished template scaled into width×height (thumbnails and step preview).

    With ``current`` set, pieces after it are faded and the current one is outlined in blue.
    """
    scale, ox, oy = fit_template(template, width, height, margin=0.06)
    outline = max(1.2, scale * 0.7)
    line_width = max(2.0, scale * 1.8)
    for index, piece in enumerate(template.steps):
        fade = current is not None and index > current
        if fade:
            ctx.push_group()
        box = step_box(piece, scale, ox, oy)
        fill = PaintColor.from_hex(piece.color) if colored or piece.is_line else None
        _draw_guide_piece(ctx, piece.tool, *box, fill=fill, ink=GUIDE_INK, outline=outline, line_width=line_width)
        if fade:
            ctx.pop_group_to_source()
            ctx.paint_with_alpha(0.25)
    if current is not None and 0 <= current < len(template.steps):
        piece = template.steps[current]
        x0, y0, x1, y1 = step_box(piece, scale, ox, oy)
        ctx.save()
        ctx.new_path()
        if piece.is_line:
            ctx.move_to(x0, y0)
            ctx.line_to(x1, y1)
        else:
            _box_shape_path(ctx, piece.tool, x0, y0, x1, y1)
        ctx.set_source_rgb(*_GUIDE_BLUE)
        ctx.set_line_width(3.0)
        ctx.set_dash([5.0, 3.0])
        ctx.stroke()
        ctx.restore()


def _pixel_offset(surface: cairo.ImageSurface, x: int, y: int) -> int:
    return y * surface.get_stride() + x * 4


def _read_pixel(surface: cairo.ImageSurface, x: int, y: int) -> tuple[int, int, int, int]:
    width = surface.get_width()
    height = surface.get_height()
    if x < 0 or y < 0 or x >= width or y >= height:
        return (255, 255, 255, 255)
    data = surface.get_data()
    offset = _pixel_offset(surface, x, y)
    b, g, r, a = data[offset], data[offset + 1], data[offset + 2], data[offset + 3]
    return (r, g, b, a)


def _write_pixel(data: memoryview, stride: int, x: int, y: int, rgba: tuple[int, int, int, int]) -> None:
    offset = y * stride + x * 4
    r, g, b, a = rgba
    data[offset] = b
    data[offset + 1] = g
    data[offset + 2] = r
    data[offset + 3] = a


def _pixel_at(data: memoryview, stride: int, x: int, y: int) -> tuple[int, int, int, int]:
    offset = y * stride + x * 4
    return (data[offset + 2], data[offset + 1], data[offset], data[offset + 3])


def _flood_fill(surface: cairo.ImageSurface, x: int, y: int, color: PaintColor) -> None:
    width = surface.get_width()
    height = surface.get_height()
    if x < 0 or y < 0 or x >= width or y >= height:
        return
    data = surface.get_data()
    stride = surface.get_stride()
    target = _pixel_at(data, stride, x, y)
    fill = (
        max(0, min(255, round(color.r * 255))),
        max(0, min(255, round(color.g * 255))),
        max(0, min(255, round(color.b * 255))),
        max(0, min(255, round(color.a * 255))),
    )
    if target == fill:
        return
    stack = [(x, y)]
    while stack:
        cx, cy = stack.pop()
        if cx < 0 or cy < 0 or cx >= width or cy >= height:
            continue
        if _pixel_at(data, stride, cx, cy) != target:
            continue
        left = cx
        while left > 0 and _pixel_at(data, stride, left - 1, cy) == target:
            left -= 1
        right = cx
        while right + 1 < width and _pixel_at(data, stride, right + 1, cy) == target:
            right += 1
        for px in range(left, right + 1):
            _write_pixel(data, stride, px, cy, fill)
            if cy > 0 and _pixel_at(data, stride, px, cy - 1) == target:
                stack.append((px, cy - 1))
            if cy + 1 < height and _pixel_at(data, stride, px, cy + 1) == target:
                stack.append((px, cy + 1))
    surface.mark_dirty()


def _scale_surface(surface: cairo.ImageSurface, width: int, height: int) -> cairo.ImageSurface:
    width = max(1, width)
    height = max(1, height)
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(out)
    ctx.scale(width / max(1, surface.get_width()), height / max(1, surface.get_height()))
    ctx.set_source_surface(surface, 0, 0)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    return out


def _rotate_surface(surface: cairo.ImageSurface, degrees: float) -> cairo.ImageSurface:
    radians = math.radians(degrees)
    w = surface.get_width()
    h = surface.get_height()
    cos_a = abs(math.cos(radians))
    sin_a = abs(math.sin(radians))
    new_w = max(1, int(math.ceil(w * cos_a + h * sin_a)))
    new_h = max(1, int(math.ceil(w * sin_a + h * cos_a)))
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, new_w, new_h)
    ctx = cairo.Context(out)
    ctx.translate(new_w / 2.0, new_h / 2.0)
    ctx.rotate(radians)
    ctx.set_source_surface(surface, -w / 2.0, -h / 2.0)
    ctx.paint()
    return out


def _adjust_surface(
    surface: cairo.ImageSurface,
    *,
    brightness: float = 0.0,
    contrast: float = 0.0,
    x: int = 0,
    y: int = 0,
    w: int | None = None,
    h: int | None = None,
) -> None:
    """In-place brightness/contrast. brightness/contrast in [-1, 1]."""
    width = surface.get_width()
    height = surface.get_height()
    rw = width if w is None else w
    rh = height if h is None else h
    data = surface.get_data()
    stride = surface.get_stride()
    contrast_factor = math.tan((contrast + 1.0) * math.pi / 4.0) if contrast > -1 else 0.0
    for py in range(max(0, y), min(height, y + rh)):
        for px in range(max(0, x), min(width, x + rw)):
            offset = py * stride + px * 4
            b, g, r, a = data[offset], data[offset + 1], data[offset + 2], data[offset + 3]
            if a == 0:
                continue
            channels = []
            for value in (r, g, b):
                normalized = value / 255.0
                normalized = (normalized - 0.5) * contrast_factor + 0.5 + brightness
                channels.append(max(0, min(255, int(round(normalized * 255)))))
            data[offset] = channels[2]
            data[offset + 1] = channels[1]
            data[offset + 2] = channels[0]
    surface.mark_dirty()


class CanvasModel:
    """Layered document with paint tools."""

    def __init__(self, width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT) -> None:
        self._width = width
        self._height = height
        self.layers: list[Layer] = [
            Layer("Fondo", _blank_surface(width, height, opaque_white=True)),
        ]
        self.active = 0
        self.tool = Tool.BRUSH
        self.color = PaintColor.from_hex("#000000")
        self.secondary = PaintColor.from_hex("#FFFFFF")
        self.brush_size = 8.0
        self.brush_opacity = 1.0
        self.text_size = 24.0
        self.filled_shapes = False
        self.select_include_background = True
        self.dirty = False
        self.path: str | None = None
        self.selection: Selection | None = None
        self.show_grid = False
        self.grid_size = 20
        self.snap_to_grid = True
        self._undo: list[DocSnapshot] = []
        self._redo: list[DocSnapshot] = []
        self._stroke_active = False
        self._last_point: tuple[float, float] | None = None
        self._shape_origin: tuple[float, float] | None = None
        self._preview: tuple[float, float, float, float] | None = None
        self._select_origin: tuple[float, float] | None = None
        self._moving_selection = False
        self._move_anchor: tuple[float, float] | None = None
        self._move_start_pos: tuple[int, int] | None = None
        self._resizing_selection = False
        self._resize_handle: str | None = None
        self._resize_origin_sel: tuple[int, int, int, int] | None = None
        self._resize_source: cairo.ImageSurface | None = None
        self.pointer_slop = 8.0
        self._layer_counter = 1
        self.guide: GuideSession | None = None
        self.changed_callbacks: list[Callable[[], None]] = []

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    @property
    def surface(self) -> cairo.ImageSurface:
        return self.layers[self.active].surface

    @property
    def active_layer(self) -> Layer:
        return self.layers[self.active]

    def notify(self) -> None:
        for callback in self.changed_callbacks:
            callback()

    def snap_enabled(self) -> bool:
        if self.guide_active():
            # The guide has its own targets; snapping would fight them.
            return False
        return self.show_grid and self.snap_to_grid and self.grid_size >= 2

    def snap_point(self, x: float, y: float) -> tuple[float, float]:
        """Snap a point to the nearest grid intersection when guides are active."""
        if not self.snap_enabled():
            return (x, y)
        step = float(max(2, int(self.grid_size)))
        sx = round(x / step) * step
        sy = round(y / step) * step
        return (
            max(0.0, min(float(self.width), sx)),
            max(0.0, min(float(self.height), sy)),
        )

    def _clone_layers(self) -> list[Layer]:
        return [layer.clone() for layer in self.layers]

    def _guide_marker(self) -> tuple[int | None, int]:
        if self.guide is None:
            return (None, 0)
        return (self.guide.id, self.guide.index)

    def _restore_guide_marker(self, snap: DocSnapshot) -> None:
        if self.guide is None:
            return
        index = snap.guide_index if snap.guide_id == self.guide.id else 0
        if index != self.guide.index:
            self.guide.set_index(index)
            self._apply_guide_step()

    def snapshot(self) -> None:
        self._commit_floating_selection()
        self._undo.append(DocSnapshot(self._clone_layers(), self.active, *self._guide_marker()))
        if len(self._undo) > MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()

    def reset_history(self) -> None:
        """Olvida deshacer/rehacer (al cambiar de fotograma en la animación:
        deshacer no debe traer el dibujo de otro fotograma)."""
        self._undo.clear()
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if not self._undo:
            return
        self._commit_floating_selection()
        self._redo.append(DocSnapshot(self._clone_layers(), self.active, *self._guide_marker()))
        snap = self._undo.pop()
        self.layers = snap.layers
        self.active = min(snap.active, len(self.layers) - 1)
        self._width = self.surface.get_width()
        self._height = self.surface.get_height()
        self.dirty = True
        self.selection = None
        self._preview = None
        self._restore_guide_marker(snap)
        self.notify()

    def redo(self) -> None:
        if not self._redo:
            return
        self._commit_floating_selection()
        self._undo.append(DocSnapshot(self._clone_layers(), self.active, *self._guide_marker()))
        snap = self._redo.pop()
        self.layers = snap.layers
        self.active = min(snap.active, len(self.layers) - 1)
        self._width = self.surface.get_width()
        self._height = self.surface.get_height()
        self.dirty = True
        self.selection = None
        self._preview = None
        self._restore_guide_marker(snap)
        self.notify()

    # ── Guided drawing ("Aprende a dibujar") ─────────────────────────────

    def guide_active(self) -> bool:
        return self.guide is not None and not self.guide.finished

    def start_guide(
        self,
        template: GuideTemplate,
        *,
        colored: bool = True,
        magnet: bool = True,
        new_sheet: bool = True,
    ) -> GuideSession:
        self._commit_floating_selection()
        self.selection = None
        self.guide = None
        if new_sheet:
            self.new_canvas(self.width, self.height)
        self.guide = GuideSession(template, self.width, self.height, colored=colored, magnet=magnet)
        self._apply_guide_step()
        self.notify()
        return self.guide

    def stop_guide(self) -> None:
        if self.guide is None:
            return
        self.guide = None
        self._preview = None
        self.notify()

    def set_guide_colored(self, colored: bool) -> None:
        if self.guide is None:
            return
        self.guide.colored = colored
        self._apply_guide_step()
        self.notify()

    def _apply_guide_step(self) -> None:
        """Pick the tool and suggested color for the step the child is on."""
        guide = self.guide
        if guide is None:
            return
        step = guide.current
        if step is None:
            # Done: hand over the paint bucket so they can color their drawing.
            self.tool = Tool.FILL
            self.color = PaintColor.from_hex(guide.template.steps[0].color)
            return
        self.tool = Tool(step.tool)
        if guide.colored or step.is_line:
            self.color = PaintColor.from_hex(step.color)
        else:
            self.color = GUIDE_INK

    def _guide_piece_fill(self, step: GuideStep) -> PaintColor | None:
        assert self.guide is not None
        if step.is_line:
            return self.color if self.guide.colored else GUIDE_INK
        return self.color if self.guide.colored else None

    def _paint_guide_piece(self, step: GuideStep, box: tuple[float, float, float, float]) -> None:
        assert self.guide is not None
        ctx = cairo.Context(self.surface)
        _draw_guide_piece(
            ctx,
            step.tool,
            *box,
            fill=self._guide_piece_fill(step),
            ink=GUIDE_INK,
            outline=self.guide.outline_width,
            line_width=self.guide.line_width,
        )

    def _guide_handles(self, tool: Tool) -> bool:
        return self.guide_active() and self.guide is not None and self.guide.current is not None and tool == self.guide.current.tool

    def _finish_guided_shape(self, ox: float, oy: float, x: float, y: float) -> None:
        guide = self.guide
        assert guide is not None
        step = guide.current
        assert step is not None
        drawn = (ox, oy, x, y)
        if math.hypot(x - ox, y - oy) < 6.0:
            self._drop_last_snapshot()
            guide.say_retry(tiny=True)
            return
        if not guide.matches(step, drawn):
            self._drop_last_snapshot()
            guide.say_retry()
            return
        box = guide.to_canvas(step) if guide.magnet else drawn
        self._paint_guide_piece(step, box)
        self.dirty = True
        guide.advance()
        self._apply_guide_step()

    def _drop_last_snapshot(self) -> None:
        """Forget the snapshot taken for a stroke that ended up drawing nothing."""
        if self._undo:
            self._undo.pop()

    def guide_draw_for_me(self) -> bool:
        """Draw the current piece exactly (the "help me" button)."""
        if not self.guide_active():
            return False
        assert self.guide is not None and self.guide.current is not None
        step = self.guide.current
        self.snapshot()
        self._paint_guide_piece(step, self.guide.to_canvas(step))
        self.dirty = True
        self.guide.advance(praise="¡Listo! ✨ Ahora te toca a ti.")
        self._apply_guide_step()
        self.notify()
        return True

    def guide_skip(self) -> bool:
        if not self.guide_active():
            return False
        assert self.guide is not None
        self.guide.advance(praise="Paso saltado. ¡Sigamos! ➡️")
        self._apply_guide_step()
        self.notify()
        return True

    def guide_back(self) -> bool:
        """Go back one step, erasing that piece if it was the last thing drawn."""
        guide = self.guide
        if guide is None or guide.index <= 0:
            return False
        last = self._undo[-1] if self._undo else None
        if last is not None and last.guide_id == guide.id and last.guide_index == guide.index - 1:
            self.undo()
            guide.set_index(guide.index, message="Volvimos un paso. ¡Inténtalo otra vez! 🙂")
        else:
            guide.set_index(guide.index - 1, message="Volvimos un paso. 🙂")
            self._apply_guide_step()
        self.notify()
        return True

    def clear_selection(self) -> None:
        self._commit_floating_selection()
        self.selection = None
        self.notify()

    def _commit_floating_selection(self) -> None:
        if self.selection is None or self.selection.floating is None:
            return
        ctx = cairo.Context(self.surface)
        ctx.set_source_surface(self.selection.floating, self.selection.x, self.selection.y)
        ctx.paint()
        self.selection = Selection(
            self.selection.x,
            self.selection.y,
            self.selection.w,
            self.selection.h,
            None,
        )
        self.dirty = True

    def composite(self, *, include_selection: bool = True) -> cairo.ImageSurface:
        out = _blank_surface(self.width, self.height, opaque_white=True)
        ctx = cairo.Context(out)
        for layer in self.layers:
            if not layer.visible:
                continue
            ctx.set_source_surface(layer.surface, 0, 0)
            ctx.paint_with_alpha(max(0.0, min(1.0, layer.opacity)))
        if include_selection and self.selection is not None and self.selection.floating is not None:
            ctx.set_source_surface(self.selection.floating, self.selection.x, self.selection.y)
            ctx.paint()
        return out

    def add_layer(self, name: str | None = None) -> None:
        self.snapshot()
        self._layer_counter += 1
        label = name or f"Capa {self._layer_counter}"
        self.layers.append(Layer(label, _blank_surface(self.width, self.height)))
        self.active = len(self.layers) - 1
        self.dirty = True
        self.notify()

    def duplicate_layer(self) -> None:
        self.snapshot()
        layer = self.active_layer.clone()
        layer.name = f"{layer.name} copia"
        self.layers.insert(self.active + 1, layer)
        self.active += 1
        self.dirty = True
        self.notify()

    def delete_layer(self) -> bool:
        if len(self.layers) <= 1:
            return False
        self.snapshot()
        del self.layers[self.active]
        self.active = min(self.active, len(self.layers) - 1)
        self.dirty = True
        self.selection = None
        self.notify()
        return True

    def set_active_layer(self, index: int) -> None:
        if index < 0 or index >= len(self.layers):
            return
        self._commit_floating_selection()
        self.active = index
        self.selection = None
        self.notify()

    def move_layer(self, delta: int) -> None:
        target = self.active + delta
        if target < 0 or target >= len(self.layers):
            return
        self.snapshot()
        self.layers[self.active], self.layers[target] = self.layers[target], self.layers[self.active]
        self.active = target
        self.dirty = True
        self.notify()

    def set_layer_visible(self, index: int, visible: bool) -> None:
        if index < 0 or index >= len(self.layers):
            return
        if self.layers[index].visible == visible:
            return
        self.layers[index].visible = visible
        self.dirty = True
        self.notify()

    def set_layer_opacity(self, index: int, opacity: float) -> None:
        if index < 0 or index >= len(self.layers):
            return
        value = max(0.0, min(1.0, opacity))
        if abs(self.layers[index].opacity - value) < 1e-6:
            return
        self.layers[index].opacity = value
        self.dirty = True
        self.notify()

    def rename_layer(self, index: int, name: str) -> None:
        name = name.strip()
        if not name or index < 0 or index >= len(self.layers):
            return
        self.layers[index].name = name
        self.notify()

    def merge_down(self) -> bool:
        if self.active <= 0:
            return False
        self.snapshot()
        below = self.layers[self.active - 1]
        current = self.layers[self.active]
        ctx = cairo.Context(below.surface)
        ctx.set_source_surface(current.surface, 0, 0)
        ctx.paint_with_alpha(current.opacity)
        del self.layers[self.active]
        self.active -= 1
        self.dirty = True
        self.selection = None
        self.notify()
        return True

    def new_canvas(self, width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT) -> None:
        self.snapshot()
        self._width = width
        self._height = height
        self.layers = [Layer("Fondo", _blank_surface(width, height, opaque_white=True))]
        self.active = 0
        self._layer_counter = 1
        self.path = None
        self.dirty = False
        self.selection = None
        self._preview = None
        self.notify()

    def resize_canvas(self, width: int, height: int) -> None:
        width = max(16, min(8000, int(width)))
        height = max(16, min(8000, int(height)))
        if width == self.width and height == self.height:
            return
        self.snapshot()
        new_layers: list[Layer] = []
        for index, layer in enumerate(self.layers):
            opaque = index == 0 and layer.name == "Fondo"
            surface = _blank_surface(width, height, opaque_white=opaque)
            ctx = cairo.Context(surface)
            ctx.set_source_surface(layer.surface, 0, 0)
            ctx.paint()
            new_layers.append(Layer(layer.name, surface, layer.visible, layer.opacity))
        self.layers = new_layers
        self._width = width
        self._height = height
        self.selection = None
        self.dirty = True
        self._preview = None
        self.notify()

    def crop_canvas(self, x: int, y: int, width: int, height: int) -> bool:
        """Recorta todas las capas a ese rectángulo. Se puede deshacer."""
        x, y = max(0, int(x)), max(0, int(y))
        width, height = min(int(width), self.width - x), min(int(height), self.height - y)
        if width < 1 or height < 1 or (width, height) == (self.width, self.height):
            return False
        self.snapshot()
        self.layers = [
            Layer(layer.name, _crop_surface(layer.surface, x, y, width, height), layer.visible, layer.opacity)
            for layer in self.layers
        ]
        self._width = width
        self._height = height
        self.selection = None
        self.dirty = True
        self._preview = None
        self.notify()
        return True

    def load_surface(self, surface: cairo.ImageSurface, path: str | None = None) -> None:
        self.snapshot()
        self._width = surface.get_width()
        self._height = surface.get_height()
        self.layers = [Layer("Fondo", surface)]
        self.active = 0
        self._layer_counter = 1
        self.path = path
        self.dirty = False
        self.selection = None
        self._preview = None
        self.notify()

    def delete_selection(self) -> bool:
        if self.selection is None:
            return False
        self.snapshot()
        if self.selection.floating is not None:
            self.selection = None
        else:
            _clear_rect(
                self.surface,
                self.selection.x,
                self.selection.y,
                self.selection.w,
                self.selection.h,
            )
            self.selection = None
        self.dirty = True
        self.notify()
        return True

    def copy_selection_surface(self) -> cairo.ImageSurface | None:
        if self.selection is None:
            return None
        if self.selection.floating is not None:
            copied = _clone_surface(self.selection.floating)
        else:
            copied = _crop_surface(
                self.surface,
                self.selection.x,
                self.selection.y,
                self.selection.w,
                self.selection.h,
            )
        if not self.select_include_background:
            copied = self._strip_background(copied)
            bounds = _opaque_bounds(copied)
            if bounds is None:
                return None
            bx, by, bw, bh = bounds
            copied = _crop_surface(copied, bx, by, bw, bh)
        return copied

    def cut_selection(self) -> cairo.ImageSurface | None:
        copied = self.copy_selection_surface()
        if copied is None:
            return None
        self.delete_selection()
        return copied

    def paste_surface(self, surface: cairo.ImageSurface, x: int = 0, y: int = 0) -> None:
        self.snapshot()
        self.selection = Selection(x, y, surface.get_width(), surface.get_height(), _clone_surface(surface))
        self.tool = Tool.SELECT
        self.dirty = True
        self.notify()

    def scale_selection(self, factor: float) -> bool:
        if self.selection is None or factor <= 0:
            return False
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        new_w = max(1, int(round(self.selection.w * factor)))
        new_h = max(1, int(round(self.selection.h * factor)))
        return self.resize_selection(new_w, new_h)

    def resize_selection(self, width: int, height: int, *, x: int | None = None, y: int | None = None) -> bool:
        """Resize the floating selection to an absolute size (keeps center if x/y omitted)."""
        if self.selection is None:
            return False
        new_w = max(1, int(width))
        new_h = max(1, int(height))
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        if x is None or y is None:
            cx = self.selection.x + self.selection.w / 2.0
            cy = self.selection.y + self.selection.h / 2.0
            nx = int(round(cx - new_w / 2.0)) if x is None else int(x)
            ny = int(round(cy - new_h / 2.0)) if y is None else int(y)
        else:
            nx, ny = int(x), int(y)
        scaled = _scale_surface(self.selection.floating, new_w, new_h)
        self.selection = Selection(nx, ny, new_w, new_h, scaled)
        self.dirty = True
        self.notify()
        return True

    def rotate_selection(self, degrees: float) -> bool:
        if self.selection is None:
            return False
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        rotated = _rotate_surface(self.selection.floating, degrees)
        cx = self.selection.x + self.selection.w / 2.0
        cy = self.selection.y + self.selection.h / 2.0
        new_w = rotated.get_width()
        new_h = rotated.get_height()
        self.selection = Selection(int(round(cx - new_w / 2)), int(round(cy - new_h / 2)), new_w, new_h, rotated)
        self.dirty = True
        self.notify()
        return True

    def nudge_selection(self, dx: int, dy: int) -> bool:
        """Move the current selection (lifts it if needed)."""
        if self.selection is None or (dx == 0 and dy == 0):
            return False
        self._lift_selection()
        assert self.selection is not None
        self.selection.x += int(dx)
        self.selection.y += int(dy)
        self.dirty = True
        self.notify()
        return True

    def extrude_selection(self, dx: int, dy: int, steps: int = 16) -> bool:
        """Pseudo-3D extrude: stamp the selection along an offset vector."""
        if self.selection is None:
            return False
        dx, dy = int(dx), int(dy)
        steps = max(1, min(64, int(steps)))
        if dx == 0 and dy == 0:
            return False
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        src = self.selection.floating
        w, h = self.selection.w, self.selection.h
        pad_left = max(0, -dx)
        pad_top = max(0, -dy)
        new_w = w + abs(dx)
        new_h = h + abs(dy)
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, new_w, new_h)
        ctx = cairo.Context(out)
        for i in range(steps, -1, -1):
            t = i / float(steps)
            ctx.set_source_surface(src, pad_left + dx * t, pad_top + dy * t)
            ctx.paint()
        self.selection = Selection(
            self.selection.x - pad_left,
            self.selection.y - pad_top,
            new_w,
            new_h,
            out,
        )
        self.dirty = True
        self.notify()
        return True

    def perforate_selection(self, *, through_all: bool = False) -> bool:
        """Punch the selection shape as a transparent hole in the layer(s)."""
        if self.selection is None:
            return False
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        # Do not snapshot/commit here: lift already snapshotted and cleared under the selection.
        # DEST_OUT with the floating pixels as mask; then discard the floating piece.
        targets = list(self.layers) if through_all else [self.active_layer]
        for layer in targets:
            ctx = cairo.Context(layer.surface)
            ctx.set_operator(cairo.OPERATOR_DEST_OUT)
            ctx.set_source_surface(self.selection.floating, self.selection.x, self.selection.y)
            ctx.paint()
        self.selection = None
        self.dirty = True
        self.notify()
        return True

    def scale_active_layer(self, factor: float) -> bool:
        if factor <= 0:
            return False
        self.snapshot()
        layer = self.active_layer
        new_w = max(1, int(round(self.width * factor)))
        new_h = max(1, int(round(self.height * factor)))
        scaled = _scale_surface(layer.surface, new_w, new_h)
        canvas = _blank_surface(self.width, self.height)
        ctx = cairo.Context(canvas)
        ox = (self.width - new_w) / 2.0
        oy = (self.height - new_h) / 2.0
        ctx.set_source_surface(scaled, ox, oy)
        ctx.paint()
        layer.surface = canvas
        self.dirty = True
        self.selection = None
        self.notify()
        return True

    def rotate_active_layer(self, degrees: float) -> bool:
        self.snapshot()
        rotated = _rotate_surface(self.active_layer.surface, degrees)
        canvas = _blank_surface(self.width, self.height)
        ctx = cairo.Context(canvas)
        ox = (self.width - rotated.get_width()) / 2.0
        oy = (self.height - rotated.get_height()) / 2.0
        ctx.set_source_surface(rotated, ox, oy)
        ctx.paint()
        self.active_layer.surface = canvas
        self.dirty = True
        self.selection = None
        self.notify()
        return True

    def adjust_brightness_contrast(self, brightness: float, contrast: float) -> None:
        if self.selection is not None:
            self._lift_selection()
            assert self.selection is not None and self.selection.floating is not None
            _adjust_surface(self.selection.floating, brightness=brightness, contrast=contrast)
        else:
            self.snapshot()
            _adjust_surface(self.surface, brightness=brightness, contrast=contrast)
        self.dirty = True
        self.notify()

    def render_text_surface(
        self,
        text: str,
        *,
        size: float | None = None,
        color: PaintColor | None = None,
    ) -> cairo.ImageSurface | None:
        """Rasterize text/emoji onto a transparent ARGB surface."""
        content = text.replace("\r\n", "\n").replace("\r", "\n")
        if not content.strip():
            return None
        paint = color or self.color
        point_size = max(6.0, float(size if size is not None else self.text_size))
        probe = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
        probe_ctx = cairo.Context(probe)
        layout = PangoCairo.create_layout(probe_ctx)
        desc = Pango.FontDescription()
        desc.set_family("Sans")
        desc.set_size(max(1, int(round(point_size * Pango.SCALE))))
        layout.set_font_description(desc)
        layout.set_text(content, -1)
        _ink, logical = layout.get_pixel_extents()
        width = max(1, int(logical.width) + 4)
        height = max(1, int(logical.height) + 4)
        surface = _blank_surface(width, height, opaque_white=False)
        ctx = cairo.Context(surface)
        layout = PangoCairo.create_layout(ctx)
        layout.set_font_description(desc)
        layout.set_text(content, -1)
        # Ink for letters; color emoji keep their own palette.
        ctx.set_source_rgba(*paint.as_tuple())
        ctx.move_to(2, 2)
        PangoCairo.show_layout(ctx, layout)
        return surface

    def add_text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        size: float | None = None,
        color: PaintColor | None = None,
        as_selection: bool = False,
    ) -> bool:
        content = text.replace("\r\n", "\n").replace("\r", "\n")
        if not content.strip():
            return False
        if as_selection:
            surface = self.render_text_surface(content, size=size, color=color)
            if surface is None:
                return False
            self.paste_surface(surface, int(round(x)), int(round(y)))
            return True
        surface = self.render_text_surface(content, size=size, color=color)
        if surface is None:
            return False
        self.snapshot()
        ctx = cairo.Context(self.surface)
        ctx.set_source_surface(surface, x, y)
        ctx.paint()
        self.dirty = True
        self.notify()
        return True

    def begin_stroke(self, x: float, y: float, *, secondary: bool = False) -> PaintColor | None:
        color = self.secondary if secondary else self.color

        if self.tool == Tool.TEXT:
            return None

        if self.tool == Tool.PICKER:
            sample = self.composite(include_selection=True)
            r, g, b, a = _read_pixel(sample, int(x), int(y))
            picked = PaintColor.from_rgba8(r, g, b, a)
            if secondary:
                self.secondary = picked
            else:
                self.color = picked
            return picked

        if self.tool == Tool.FILL:
            self.snapshot()
            _flood_fill(self.surface, int(x), int(y), color)
            self.dirty = True
            self.notify()
            return None

        if self.tool == Tool.SELECT:
            if self.selection is not None:
                handle = self.selection.handle_at(x, y, slop=self.pointer_slop)
                if handle is not None:
                    self._lift_selection()
                    assert self.selection is not None and self.selection.floating is not None
                    self._resizing_selection = True
                    self._resize_handle = handle
                    self._resize_origin_sel = (
                        self.selection.x,
                        self.selection.y,
                        self.selection.w,
                        self.selection.h,
                    )
                    self._resize_source = _clone_surface(self.selection.floating)
                    self._stroke_active = True
                    self.notify()
                    return None
                if self.selection.contains(x, y):
                    self._lift_selection()
                    self._moving_selection = True
                    self._move_anchor = (x, y)
                    self._move_start_pos = (self.selection.x, self.selection.y)
                    self._stroke_active = True
                    self.notify()
                    return None
            self._commit_floating_selection()
            self.selection = None
            sx, sy = self.snap_point(x, y)
            self._select_origin = (sx, sy)
            self._stroke_active = True
            self._preview = (sx, sy, sx, sy)
            self.notify()
            return None

        if self.tool in SHAPE_TOOLS:
            x, y = self.snap_point(x, y)

        self.snapshot()
        self._stroke_active = True
        self._last_point = (x, y)
        self._shape_origin = (x, y)
        self._preview = None
        self._active_color = color

        if self.tool in {Tool.BRUSH, Tool.ERASER, Tool.PENCIL}:
            self._paint_point(x, y, color)
            self.dirty = True
            self.notify()
        return None

    def _paint_point(self, x: float, y: float, color: PaintColor) -> None:
        width = 1.0 if self.tool == Tool.PENCIL else self.brush_size
        ctx = cairo.Context(self.surface)
        if self.tool == Tool.ERASER:
            ctx.set_operator(cairo.OPERATOR_DEST_OUT)
            ctx.set_source_rgba(0, 0, 0, 1)
            ctx.arc(x, y, max(0.5, width / 2.0), 0, 2 * math.pi)
            ctx.fill()
            return
        paint = PaintColor(color.r, color.g, color.b, color.a * self.brush_opacity)
        _stroke_setup(ctx, paint, width)
        ctx.arc(x, y, max(0.5, width / 2.0), 0, 2 * math.pi)
        ctx.fill()

    def _paint_line(self, x0: float, y0: float, x1: float, y1: float, color: PaintColor) -> None:
        width = 1.0 if self.tool == Tool.PENCIL else self.brush_size
        ctx = cairo.Context(self.surface)
        if self.tool == Tool.ERASER:
            ctx.set_operator(cairo.OPERATOR_DEST_OUT)
            ctx.set_source_rgba(0, 0, 0, 1)
            ctx.set_line_width(max(1.0, width))
            ctx.set_line_cap(cairo.LINE_CAP_ROUND)
            ctx.move_to(x0, y0)
            ctx.line_to(x1, y1)
            ctx.stroke()
            return
        paint = PaintColor(color.r, color.g, color.b, color.a * self.brush_opacity)
        _stroke_setup(ctx, paint, width)
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
        ctx.stroke()

    def continue_stroke(self, x: float, y: float, *, shift: bool = False) -> None:
        if not self._stroke_active:
            return
        if self.tool == Tool.SELECT:
            if self._resizing_selection and self.selection is not None and self._resize_handle and self._resize_origin_sel:
                self._apply_resize_drag(x, y, keep_aspect=shift)
                return
            if self._moving_selection and self.selection is not None and self._move_anchor and self._move_start_pos:
                dx = int(round(x - self._move_anchor[0]))
                dy = int(round(y - self._move_anchor[1]))
                self.selection.x = self._move_start_pos[0] + dx
                self.selection.y = self._move_start_pos[1] + dy
                self.notify()
                return
            if self._select_origin is not None:
                ox, oy = self._select_origin
                sx, sy = self.snap_point(x, y)
                self._preview = (ox, oy, sx, sy)
                self.notify()
            return

        if self.tool in {Tool.BRUSH, Tool.ERASER, Tool.PENCIL}:
            if self._last_point is None:
                self._last_point = (x, y)
            color = getattr(self, "_active_color", self.color)
            self._paint_line(self._last_point[0], self._last_point[1], x, y, color)
            self._last_point = (x, y)
            self.dirty = True
            self.notify()
            return

        if self.tool in SHAPE_TOOLS and self._shape_origin is not None:
            ox, oy = self._shape_origin
            sx, sy = self.snap_point(x, y)
            self._preview = (ox, oy, sx, sy)
            self.notify()

    def end_stroke(self, x: float, y: float) -> None:
        if not self._stroke_active:
            return

        if self.tool == Tool.SELECT:
            if self._resizing_selection:
                self._resizing_selection = False
                self._resize_handle = None
                self._resize_origin_sel = None
                self._resize_source = None
                self.dirty = True
            elif self._moving_selection:
                self._moving_selection = False
                self._move_anchor = None
                self._move_start_pos = None
                self.dirty = True
            elif self._select_origin is not None:
                ox, oy = self._select_origin
                sx, sy = self.snap_point(x, y)
                sel = Selection(int(round(ox)), int(round(oy)), int(round(sx - ox)), int(round(sy - oy))).normalized()
                if sel.w >= 2 and sel.h >= 2:
                    self.selection = sel
                else:
                    self.selection = None
            self._select_origin = None
            self._preview = None
            self._stroke_active = False
            self.notify()
            return

        if self.tool in SHAPE_TOOLS and self._shape_origin is not None and self._guide_handles(self.tool):
            ox, oy = self._shape_origin
            self._finish_guided_shape(ox, oy, x, y)
        elif self.tool in SHAPE_TOOLS and self._shape_origin is not None:
            if self.guide_active() and self.guide is not None:
                # Another shape is fine (it's their drawing), but remind them which one the step wants.
                self.guide.say_wrong_tool()
            ox, oy = self._shape_origin
            sx, sy = self.snap_point(x, y)
            color = getattr(self, "_active_color", self.color)
            paint = PaintColor(color.r, color.g, color.b, color.a * self.brush_opacity)
            ctx = cairo.Context(self.surface)
            _draw_shape(
                ctx,
                self.tool,
                ox,
                oy,
                sx,
                sy,
                paint,
                self.brush_size,
                filled=self.filled_shapes,
            )
            self.dirty = True

        self._stroke_active = False
        self._last_point = None
        self._shape_origin = None
        self._preview = None
        self.notify()

    def _strip_background(self, surface: cairo.ImageSurface) -> cairo.ImageSurface:
        return _make_color_transparent(surface, self.secondary, tolerance=18)

    def strip_selection_background(self) -> bool:
        """Make secondary-color pixels transparent in the current floating selection."""
        if self.selection is None:
            return False
        self._lift_selection()
        assert self.selection is not None and self.selection.floating is not None
        floating = self._strip_background(self.selection.floating)
        bounds = _opaque_bounds(floating)
        if bounds is None:
            self.selection = None
            self.dirty = True
            self.notify()
            return True
        bx, by, bw, bh = bounds
        floating = _crop_surface(floating, bx, by, bw, bh)
        self.selection = Selection(
            self.selection.x + bx,
            self.selection.y + by,
            bw,
            bh,
            floating,
        )
        self.dirty = True
        self.notify()
        return True

    def _lift_selection(self) -> None:
        if self.selection is None or self.selection.floating is not None:
            return
        self.snapshot()
        ox, oy, ow, oh = self.selection.x, self.selection.y, self.selection.w, self.selection.h
        floating = _crop_surface(self.surface, ox, oy, ow, oh)
        if self.select_include_background:
            _clear_rect(self.surface, ox, oy, ow, oh)
            self.selection = Selection(ox, oy, ow, oh, floating)
        else:
            floating = self._strip_background(floating)
            # Leave background pixels on the canvas; only cut the opaque subject.
            _clear_masked(self.surface, ox, oy, floating)
            bounds = _opaque_bounds(floating)
            if bounds is None:
                self.selection = None
            else:
                bx, by, bw, bh = bounds
                floating = _crop_surface(floating, bx, by, bw, bh)
                self.selection = Selection(ox + bx, oy + by, bw, bh, floating)
        self.dirty = True

    def _apply_resize_drag(self, x: float, y: float, *, keep_aspect: bool = False) -> None:
        if (
            self.selection is None
            or self._resize_handle is None
            or self._resize_origin_sel is None
            or self._resize_source is None
        ):
            return
        ox, oy, ow, oh = self._resize_origin_sel
        sx, sy = self.snap_point(x, y)
        left, top, right, bottom = float(ox), float(oy), float(ox + ow), float(oy + oh)
        handle = self._resize_handle
        if "w" in handle:
            left = sx
        if "e" in handle:
            right = sx
        if "n" in handle:
            top = sy
        if "s" in handle:
            bottom = sy
        if keep_aspect and ow > 0 and oh > 0:
            aspect = ow / float(oh)
            # Anchor the opposite corner/edge from the dragged handle.
            if handle in {"nw", "ne", "sw", "se"}:
                width = abs(right - left)
                height = abs(bottom - top)
                if width / max(height, 1e-6) > aspect:
                    height = width / aspect
                else:
                    width = height * aspect
                if "w" in handle:
                    left = right - width if right >= left else right + width
                else:
                    right = left + width if right >= left else left - width
                if "n" in handle:
                    top = bottom - height if bottom >= top else bottom + height
                else:
                    bottom = top + height if bottom >= top else top - height
            elif handle in {"e", "w"}:
                width = abs(right - left)
                height = width / aspect
                cy = oy + oh / 2.0
                top = cy - height / 2.0
                bottom = cy + height / 2.0
            elif handle in {"n", "s"}:
                height = abs(bottom - top)
                width = height * aspect
                cx = ox + ow / 2.0
                left = cx - width / 2.0
                right = cx + width / 2.0
        if right < left:
            left, right = right, left
        if bottom < top:
            top, bottom = bottom, top
        new_w = max(1, int(round(right - left)))
        new_h = max(1, int(round(bottom - top)))
        nx = int(round(left))
        ny = int(round(top))
        scaled = _scale_surface(self._resize_source, new_w, new_h)
        self.selection = Selection(nx, ny, new_w, new_h, scaled)
        self.dirty = True
        self.notify()

    def paint_to_context(self, ctx: cairo.Context) -> None:
        composed = self.composite(include_selection=True)
        ctx.set_source_surface(composed, 0, 0)
        ctx.paint()

        if self.guide is not None and self.guide_active():
            _draw_guide_overlay(ctx, self.guide)

        if self.tool in SHAPE_TOOLS and self._preview is not None and self._guide_handles(self.tool):
            assert self.guide is not None and self.guide.current is not None
            step = self.guide.current
            _draw_guide_piece(
                ctx,
                step.tool,
                *self._preview,
                fill=self._guide_piece_fill(step),
                ink=GUIDE_INK,
                outline=self.guide.outline_width,
                line_width=self.guide.line_width,
            )
        elif self.tool in SHAPE_TOOLS and self._preview is not None:
            x0, y0, x1, y1 = self._preview
            color = getattr(self, "_active_color", self.color)
            paint = PaintColor(color.r, color.g, color.b, color.a * self.brush_opacity)
            _draw_shape(
                ctx,
                self.tool,
                x0,
                y0,
                x1,
                y1,
                paint,
                self.brush_size,
                filled=self.filled_shapes,
            )

        if self.show_grid and self.grid_size > 1:
            step = max(2, int(self.grid_size))
            ctx.save()
            ctx.set_source_rgba(0.1, 0.15, 0.2, 0.28)
            ctx.set_line_width(1.0)
            for gx in range(0, self.width + 1, step):
                ctx.move_to(gx + 0.5, 0)
                ctx.line_to(gx + 0.5, self.height)
            for gy in range(0, self.height + 1, step):
                ctx.move_to(0, gy + 0.5)
                ctx.line_to(self.width, gy + 0.5)
            ctx.stroke()
            ctx.restore()

        rect = None
        draw_handles = False
        if self.tool == Tool.SELECT and self._preview is not None and not self._moving_selection and not self._resizing_selection:
            x0, y0, x1, y1 = self._preview
            left, right = sorted((x0, x1))
            top, bottom = sorted((y0, y1))
            rect = (left, top, right - left, bottom - top)
        elif self.selection is not None:
            rect = (self.selection.x, self.selection.y, self.selection.w, self.selection.h)
            draw_handles = self.tool == Tool.SELECT
        if rect is not None:
            x, y, w, h = rect
            ctx.save()
            ctx.set_source_rgb(0.05, 0.08, 0.1)
            ctx.set_line_width(1.0)
            ctx.set_dash([4.0, 3.0])
            ctx.rectangle(x + 0.5, y + 0.5, max(0, w - 1), max(0, h - 1))
            ctx.stroke()
            ctx.set_source_rgb(1, 1, 1)
            ctx.set_dash([4.0, 3.0], 4.0)
            ctx.rectangle(x + 0.5, y + 0.5, max(0, w - 1), max(0, h - 1))
            ctx.stroke()
            if draw_handles and self.selection is not None:
                half = 3.5
                ctx.set_dash([])
                for hx, hy in self.selection.handle_points().values():
                    ctx.set_source_rgb(1, 1, 1)
                    ctx.rectangle(hx - half, hy - half, half * 2, half * 2)
                    ctx.fill_preserve()
                    ctx.set_source_rgb(0.05, 0.24, 0.29)
                    ctx.set_line_width(1.0)
                    ctx.stroke()
            ctx.restore()

    def export_flat_surface(self) -> cairo.ImageSurface:
        self._commit_floating_selection()
        return self.composite(include_selection=False)
