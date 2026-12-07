"""Draw classic Paint-style tool and shape icons."""

from __future__ import annotations

import math

import cairo

from .canvas import Tool

INK = (0.12, 0.16, 0.18)
MUTED = (0.35, 0.42, 0.46)
ACCENT = (0.04, 0.24, 0.29)


def draw_tool_icon(ctx: cairo.Context, tool: Tool, size: float = 28.0) -> None:
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    pad = 4.0
    box = size - pad * 2
    ox = pad
    oy = pad

    def ink(width: float = 1.6) -> None:
        ctx.set_source_rgb(*INK)
        ctx.set_line_width(width)

    if tool == Tool.SELECT:
        ink(1.4)
        ctx.set_dash([3.0, 2.0])
        ctx.rectangle(ox + 2, oy + 2, box - 4, box - 4)
        ctx.stroke()
        ctx.set_dash([])
    elif tool == Tool.PENCIL:
        ink(1.5)
        ctx.move_to(ox + 4, oy + box - 4)
        ctx.line_to(ox + box * 0.35, oy + box * 0.55)
        ctx.line_to(ox + box * 0.55, oy + box * 0.35)
        ctx.line_to(ox + box - 4, oy + 4)
        ctx.stroke()
        ctx.move_to(ox + box * 0.35, oy + box * 0.55)
        ctx.line_to(ox + box * 0.55, oy + box * 0.35)
        ctx.stroke()
        ctx.rectangle(ox + 3, oy + box - 7, 5, 4)
        ctx.fill()
    elif tool == Tool.BRUSH:
        ink(1.5)
        ctx.move_to(ox + box * 0.72, oy + 3)
        ctx.line_to(ox + box * 0.42, oy + box * 0.45)
        ctx.stroke()
        ctx.arc(ox + box * 0.32, oy + box * 0.62, 5.5, 0, 2 * math.pi)
        ctx.set_source_rgb(*ACCENT)
        ctx.fill_preserve()
        ink(1.2)
        ctx.stroke()
    elif tool == Tool.ERASER:
        ink(1.4)
        ctx.translate(ox + box / 2, oy + box / 2)
        ctx.rotate(-0.4)
        ctx.rectangle(-7, -4.5, 14, 9)
        ctx.set_source_rgb(1, 0.72, 0.78)
        ctx.fill_preserve()
        ink(1.3)
        ctx.stroke()
    elif tool == Tool.FILL:
        ink(1.4)
        ctx.move_to(ox + 6, oy + box * 0.55)
        ctx.curve_to(ox + 10, oy + box * 0.2, ox + box - 6, oy + box * 0.2, ox + box - 5, oy + box * 0.55)
        ctx.line_to(ox + box - 8, oy + box - 4)
        ctx.line_to(ox + 8, oy + box - 4)
        ctx.close_path()
        ctx.set_source_rgb(0.15, 0.55, 0.85)
        ctx.fill_preserve()
        ink(1.3)
        ctx.stroke()
        ctx.arc(ox + box - 5, oy + 6, 2.2, 0, 2 * math.pi)
        ctx.fill()
    elif tool == Tool.PICKER:
        ink(1.5)
        ctx.move_to(ox + 5, oy + box - 5)
        ctx.line_to(ox + box * 0.55, oy + box * 0.4)
        ctx.stroke()
        ctx.arc(ox + box * 0.68, oy + box * 0.28, 4.2, 0, 2 * math.pi)
        ctx.set_source_rgb(0.9, 0.25, 0.2)
        ctx.fill_preserve()
        ink(1.2)
        ctx.stroke()
    elif tool == Tool.TEXT:
        ink(1.5)
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(box * 0.72)
        ctx.move_to(ox + 5, oy + box * 0.78)
        ctx.show_text("A")
        ctx.set_line_width(1.4)
        ctx.move_to(ox + 4, oy + box - 2)
        ctx.line_to(ox + box - 4, oy + box - 2)
        ctx.stroke()
    elif tool == Tool.LINE:
        ink(2.0)
        ctx.move_to(ox + 3, oy + box - 4)
        ctx.line_to(ox + box - 3, oy + 4)
        ctx.stroke()
    elif tool == Tool.RECT:
        ink(1.6)
        ctx.rectangle(ox + 3, oy + 5, box - 6, box - 10)
        ctx.stroke()
    elif tool == Tool.ROUNDED:
        ink(1.6)
        r = 4.0
        left, top, w, h = ox + 3, oy + 5, box - 6, box - 10
        ctx.new_sub_path()
        ctx.arc(left + w - r, top + r, r, -math.pi / 2, 0)
        ctx.arc(left + w - r, top + h - r, r, 0, math.pi / 2)
        ctx.arc(left + r, top + h - r, r, math.pi / 2, math.pi)
        ctx.arc(left + r, top + r, r, math.pi, 3 * math.pi / 2)
        ctx.close_path()
        ctx.stroke()
    elif tool == Tool.ELLIPSE:
        ink(1.6)
        ctx.save()
        ctx.translate(ox + box / 2, oy + box / 2)
        ctx.scale((box - 8) / 2, (box - 12) / 2)
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        ctx.stroke()
    elif tool == Tool.TRIANGLE:
        ink(1.6)
        ctx.move_to(ox + box / 2, oy + 4)
        ctx.line_to(ox + box - 4, oy + box - 4)
        ctx.line_to(ox + 4, oy + box - 4)
        ctx.close_path()
        ctx.stroke()
    elif tool == Tool.DIAMOND:
        ink(1.6)
        ctx.move_to(ox + box / 2, oy + 3)
        ctx.line_to(ox + box - 3, oy + box / 2)
        ctx.line_to(ox + box / 2, oy + box - 3)
        ctx.line_to(ox + 3, oy + box / 2)
        ctx.close_path()
        ctx.stroke()
    elif tool == Tool.ARROW:
        ink(1.8)
        ctx.move_to(ox + 3, oy + box - 5)
        ctx.line_to(ox + box - 5, oy + 6)
        ctx.stroke()
        ctx.move_to(ox + box - 5, oy + 6)
        ctx.line_to(ox + box - 12, oy + 7)
        ctx.move_to(ox + box - 5, oy + 6)
        ctx.line_to(ox + box - 7, oy + 13)
        ctx.stroke()
    else:
        ctx.set_source_rgb(*MUTED)
        ctx.arc(ox + box / 2, oy + box / 2, 4, 0, 2 * math.pi)
        ctx.fill()
    ctx.restore()
