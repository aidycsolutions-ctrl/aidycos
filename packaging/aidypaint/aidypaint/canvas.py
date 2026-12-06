"""Cairo canvas, tools and undo stack for AidyPaint."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Callable

import cairo


class Tool(str, Enum):
    SELECT = "select"
    PENCIL = "pencil"
    BRUSH = "brush"
    ERASER = "eraser"
    FILL = "fill"
    PICKER = "picker"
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
MAX_UNDO = 40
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


# Classic Paint-style dual-row palette.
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

    def normalized(self) -> "Selection":
        x, y, w, h = self.x, self.y, self.w, self.h
        if w < 0:
            x += w
            w = -w
        if h < 0:
            y += h
            h = -h
        return Selection(x, y, max(1, w), max(1, h), self.floating)


def _clone_surface(surface: cairo.ImageSurface) -> cairo.ImageSurface:
    clone = cairo.ImageSurface(cairo.FORMAT_ARGB32, surface.get_width(), surface.get_height())
    ctx = cairo.Context(clone)
    ctx.set_source_surface(surface, 0, 0)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    return clone


def _blank_surface(width: int, height: int) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgba(*WHITE)
    ctx.paint()
    return surface


def _crop_surface(surface: cairo.ImageSurface, x: int, y: int, w: int, h: int) -> cairo.ImageSurface:
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(out)
    ctx.set_source_surface(surface, -x, -y)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    return out


def _fill_rect_white(surface: cairo.ImageSurface, x: int, y: int, w: int, h: int) -> None:
    ctx = cairo.Context(surface)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.set_source_rgba(*WHITE)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def _stroke_setup(ctx: cairo.Context, color: PaintColor, width: float, *, erase: bool = False) -> None:
    if erase:
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        ctx.set_source_rgba(*WHITE)
    else:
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
        ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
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
        return
    if filled:
        ctx.fill_preserve()
    ctx.stroke()


def _pixel_offset(surface: cairo.ImageSurface, x: int, y: int) -> int:
    return y * surface.get_stride() + x * 4


def _read_pixel(surface: cairo.ImageSurface, x: int, y: int) -> tuple[int, int, int, int]:
    width = surface.get_width()
    height = surface.get_height()
    if x < 0 or y < 0 or x >= width or y >= height:
        return (255, 255, 255, 255)
    data = surface.get_data()
    offset = _pixel_offset(surface, x, y)
    b = data[offset]
    g = data[offset + 1]
    r = data[offset + 2]
    a = data[offset + 3]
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


class CanvasModel:
    """Offscreen ARGB surface plus tool state."""

    def __init__(self, width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT) -> None:
        self.surface = _blank_surface(width, height)
        self.tool = Tool.BRUSH
        self.color = PaintColor.from_hex("#000000")
        self.secondary = PaintColor.from_hex("#FFFFFF")
        self.brush_size = 8.0
        self.filled_shapes = False
        self.dirty = False
        self.path: str | None = None
        self.selection: Selection | None = None
        self._undo: list[cairo.ImageSurface] = []
        self._redo: list[cairo.ImageSurface] = []
        self._stroke_active = False
        self._last_point: tuple[float, float] | None = None
        self._shape_origin: tuple[float, float] | None = None
        self._preview: tuple[float, float, float, float] | None = None
        self._select_origin: tuple[float, float] | None = None
        self._moving_selection = False
        self._move_anchor: tuple[float, float] | None = None
        self._move_start_pos: tuple[int, int] | None = None
        self.changed_callbacks: list[Callable[[], None]] = []

    @property
    def width(self) -> int:
        return self.surface.get_width()

    @property
    def height(self) -> int:
        return self.surface.get_height()

    def notify(self) -> None:
        for callback in self.changed_callbacks:
            callback()

    def snapshot(self) -> None:
        self._commit_floating_selection()
        self._undo.append(_clone_surface(self.surface))
        if len(self._undo) > MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if not self._undo:
            return
        self._commit_floating_selection()
        self._redo.append(_clone_surface(self.surface))
        self.surface = self._undo.pop()
        self.dirty = True
        self.selection = None
        self._preview = None
        self.notify()

    def redo(self) -> None:
        if not self._redo:
            return
        self._commit_floating_selection()
        self._undo.append(_clone_surface(self.surface))
        self.surface = self._redo.pop()
        self.dirty = True
        self.selection = None
        self._preview = None
        self.notify()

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

    def new_canvas(self, width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT) -> None:
        self.snapshot()
        self.surface = _blank_surface(width, height)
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
        new_surface = _blank_surface(width, height)
        ctx = cairo.Context(new_surface)
        ctx.set_source_surface(self.surface, 0, 0)
        ctx.paint()
        self.surface = new_surface
        self.selection = None
        self.dirty = True
        self._preview = None
        self.notify()

    def load_surface(self, surface: cairo.ImageSurface, path: str | None = None) -> None:
        self.snapshot()
        self.surface = surface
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
            _fill_rect_white(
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
            return _clone_surface(self.selection.floating)
        return _crop_surface(
            self.surface,
            self.selection.x,
            self.selection.y,
            self.selection.w,
            self.selection.h,
        )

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

    def begin_stroke(self, x: float, y: float, *, secondary: bool = False) -> PaintColor | None:
        color = self.secondary if secondary else self.color

        if self.tool == Tool.PICKER:
            r, g, b, a = _read_pixel(self.surface, int(x), int(y))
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
            if self.selection is not None and self.selection.contains(x, y):
                self._lift_selection()
                self._moving_selection = True
                self._move_anchor = (x, y)
                self._move_start_pos = (self.selection.x, self.selection.y)
                self._stroke_active = True
                self.notify()
                return None
            self._commit_floating_selection()
            self.selection = None
            self._select_origin = (x, y)
            self._stroke_active = True
            self._preview = (x, y, x, y)
            self.notify()
            return None

        self.snapshot()
        self._stroke_active = True
        self._last_point = (x, y)
        self._shape_origin = (x, y)
        self._preview = None
        self._active_color = color

        if self.tool in {Tool.BRUSH, Tool.ERASER, Tool.PENCIL}:
            width = 1.0 if self.tool == Tool.PENCIL else self.brush_size
            paint = self.secondary if self.tool == Tool.ERASER else color
            ctx = cairo.Context(self.surface)
            _stroke_setup(ctx, paint, width, erase=self.tool == Tool.ERASER)
            if self.tool == Tool.ERASER:
                ctx.set_source_rgba(*self.secondary.as_tuple())
            ctx.arc(x, y, max(0.5, width / 2.0), 0, 2 * math.pi)
            ctx.fill()
            self.dirty = True
            self.notify()
        return None

    def continue_stroke(self, x: float, y: float) -> None:
        if not self._stroke_active:
            return
        if self.tool == Tool.SELECT:
            if self._moving_selection and self.selection is not None and self._move_anchor and self._move_start_pos:
                dx = int(round(x - self._move_anchor[0]))
                dy = int(round(y - self._move_anchor[1]))
                self.selection.x = self._move_start_pos[0] + dx
                self.selection.y = self._move_start_pos[1] + dy
                self.notify()
                return
            if self._select_origin is not None:
                ox, oy = self._select_origin
                self._preview = (ox, oy, x, y)
                self.notify()
            return

        if self.tool in {Tool.BRUSH, Tool.ERASER, Tool.PENCIL}:
            if self._last_point is None:
                self._last_point = (x, y)
            width = 1.0 if self.tool == Tool.PENCIL else self.brush_size
            color = self.secondary if self.tool == Tool.ERASER else getattr(self, "_active_color", self.color)
            ctx = cairo.Context(self.surface)
            _stroke_setup(ctx, color, width, erase=self.tool == Tool.ERASER)
            if self.tool == Tool.ERASER:
                ctx.set_source_rgba(*self.secondary.as_tuple())
            ctx.move_to(*self._last_point)
            ctx.line_to(x, y)
            ctx.stroke()
            self._last_point = (x, y)
            self.dirty = True
            self.notify()
            return

        if self.tool in SHAPE_TOOLS and self._shape_origin is not None:
            ox, oy = self._shape_origin
            self._preview = (ox, oy, x, y)
            self.notify()

    def end_stroke(self, x: float, y: float) -> None:
        if not self._stroke_active:
            return

        if self.tool == Tool.SELECT:
            if self._moving_selection:
                self._moving_selection = False
                self._move_anchor = None
                self._move_start_pos = None
                self.dirty = True
            elif self._select_origin is not None:
                ox, oy = self._select_origin
                sel = Selection(int(round(ox)), int(round(oy)), int(round(x - ox)), int(round(y - oy))).normalized()
                if sel.w >= 2 and sel.h >= 2:
                    self.selection = sel
                else:
                    self.selection = None
            self._select_origin = None
            self._preview = None
            self._stroke_active = False
            self.notify()
            return

        if self.tool in SHAPE_TOOLS and self._shape_origin is not None:
            ox, oy = self._shape_origin
            color = getattr(self, "_active_color", self.color)
            ctx = cairo.Context(self.surface)
            _draw_shape(
                ctx,
                self.tool,
                ox,
                oy,
                x,
                y,
                color,
                self.brush_size,
                filled=self.filled_shapes,
            )
            self.dirty = True

        self._stroke_active = False
        self._last_point = None
        self._shape_origin = None
        self._preview = None
        self.notify()

    def _lift_selection(self) -> None:
        if self.selection is None or self.selection.floating is not None:
            return
        self.snapshot()
        floating = _crop_surface(
            self.surface,
            self.selection.x,
            self.selection.y,
            self.selection.w,
            self.selection.h,
        )
        _fill_rect_white(
            self.surface,
            self.selection.x,
            self.selection.y,
            self.selection.w,
            self.selection.h,
        )
        self.selection = Selection(
            self.selection.x,
            self.selection.y,
            self.selection.w,
            self.selection.h,
            floating,
        )
        self.dirty = True

    def paint_to_context(self, ctx: cairo.Context) -> None:
        ctx.set_source_surface(self.surface, 0, 0)
        ctx.paint()

        if self.selection is not None and self.selection.floating is not None:
            ctx.set_source_surface(self.selection.floating, self.selection.x, self.selection.y)
            ctx.paint()

        if self.tool in SHAPE_TOOLS and self._preview is not None:
            x0, y0, x1, y1 = self._preview
            color = getattr(self, "_active_color", self.color)
            _draw_shape(
                ctx,
                self.tool,
                x0,
                y0,
                x1,
                y1,
                color,
                self.brush_size,
                filled=self.filled_shapes,
            )

        # Selection marquee (marching ants simplified as dashed rect).
        rect = None
        if self.tool == Tool.SELECT and self._preview is not None and not self._moving_selection:
            x0, y0, x1, y1 = self._preview
            left, right = sorted((x0, x1))
            top, bottom = sorted((y0, y1))
            rect = (left, top, right - left, bottom - top)
        elif self.selection is not None:
            rect = (self.selection.x, self.selection.y, self.selection.w, self.selection.h)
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
            ctx.restore()
