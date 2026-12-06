#!/usr/bin/env python3
"""Draw the AidyPaint icon at the hicolor sizes."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

TEAL = (11, 61, 74, 255)
MINT = (61, 220, 151, 255)
WHITE = (255, 255, 255, 255)
CREAM = (244, 247, 248, 255)
RED = (237, 28, 36, 255)
BLUE = (0, 162, 232, 255)
YELLOW = (255, 242, 0, 255)
CLEAR = (0, 0, 0, 0)


def _png(width: int, height: int, rows: list[bytes]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _inside_round_rect(x: float, y: float, left: float, top: float, right: float, bottom: float, radius: float) -> bool:
    if x < left or y < top or x > right or y > bottom:
        return False
    if left + radius <= x <= right - radius or top + radius <= y <= bottom - radius:
        return True
    corners = (
        (left + radius, top + radius),
        (right - radius, top + radius),
        (left + radius, bottom - radius),
        (right - radius, bottom - radius),
    )
    for cx, cy in corners:
        if (x - cx) ** 2 + (y - cy) ** 2 <= radius**2:
            return True
    return False


def _dist(x: float, y: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx = x1 - x0
    dy = y1 - y0
    if dx == 0 and dy == 0:
        return math.hypot(x - x0, y - y0)
    t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - (x0 + t * dx), y - (y0 + t * dy))


def _color_at(x: float, y: float) -> tuple[int, int, int, int]:
    if not _inside_round_rect(x, y, 0.06, 0.06, 0.94, 0.94, 0.18):
        return CLEAR
    # Canvas sheet.
    if _inside_round_rect(x, y, 0.18, 0.20, 0.78, 0.82, 0.05):
        if _inside_round_rect(x, y, 0.24, 0.26, 0.42, 0.44, 0.04):
            return RED
        if _inside_round_rect(x, y, 0.40, 0.36, 0.58, 0.54, 0.04):
            return BLUE
        if (x - 0.58) ** 2 + (y - 0.62) ** 2 <= 0.07**2:
            return YELLOW
        return CREAM
    # Brush handle.
    if _dist(x, y, 0.62, 0.22, 0.86, 0.46) < 0.045:
        return WHITE
    # Brush tip.
    if (x - 0.58) ** 2 + (y - 0.18) ** 2 <= 0.055**2:
        return MINT
    return TEAL


def _sample(size: int, px: int, py: int) -> tuple[int, int, int, int]:
    hits = [0, 0, 0, 0]
    total = 0
    for oy in range(3):
        for ox in range(3):
            x = (px + (ox + 0.5) / 3) / size
            y = (py + (oy + 0.5) / 3) / size
            color = _color_at(x, y)
            for channel in range(4):
                hits[channel] += color[channel]
            total += 1
    return tuple(channel // total for channel in hits)  # type: ignore[return-value]


def render(size: int) -> bytes:
    rows = []
    for py in range(size):
        pixels = bytearray()
        for px in range(size):
            pixels.extend(_sample(size, px, py))
        rows.append(bytes(pixels))
    return _png(size, size, rows)


def main() -> None:
    root = Path(__file__).resolve().parent
    icons = root / "icons"
    icons.mkdir(exist_ok=True)
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        (icons / f"aidypaint-{size}.png").write_bytes(render(size))
    (root / "aidypaint.png").write_bytes((icons / "aidypaint-256.png").read_bytes())


if __name__ == "__main__":
    main()
