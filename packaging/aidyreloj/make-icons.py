#!/usr/bin/env python3
"""Draw the Reloj icon at the hicolor sizes."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

TEAL = (11, 61, 74, 255)
MINT = (61, 220, 151, 255)
WHITE = (255, 255, 255, 255)
PALE = (232, 238, 240, 255)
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
        if abs(x - cx) > radius or abs(y - cy) > radius:
            continue
    # Inside the corner square but outside the quarter circle.
    in_corner_square = (
        (x < left + radius and y < top + radius)
        or (x > right - radius and y < top + radius)
        or (x < left + radius and y > bottom - radius)
        or (x > right - radius and y > bottom - radius)
    )
    return not in_corner_square


def _sample(size: int, px: int, py: int) -> tuple[int, int, int, int]:
    # Supersample 3x so the small sizes stay readable.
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


def _segment_distance(x: float, y: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return ((x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2) ** 0.5


def _color_at(x: float, y: float) -> tuple[int, int, int, int]:
    if not _inside_round_rect(x, y, 0.06, 0.06, 0.94, 0.94, 0.18):
        return CLEAR
    cx, cy = 0.5, 0.53
    r = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
    # Bells on top (alarm clock).
    for bx in (0.30, 0.70):
        if ((x - bx) ** 2 + (y - 0.20) ** 2) ** 0.5 <= 0.09 and y < 0.26:
            return MINT
    if r > 0.33:
        return TEAL
    if r > 0.29:
        return MINT
    # Hands: 10:10 style, mint centre.
    if r <= 0.035:
        return MINT
    if _segment_distance(x, y, cx, cy, cx, cy - 0.21) <= 0.025:
        return TEAL
    if _segment_distance(x, y, cx, cy, cx + 0.15, cy + 0.06) <= 0.03:
        return TEAL
    # Hour ticks.
    for tx, ty in ((0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0)):
        if _segment_distance(x, y, cx + tx * 0.22, cy + ty * 0.22, cx + tx * 0.26, cy + ty * 0.26) <= 0.018:
            return TEAL
    return WHITE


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
        (icons / f"aidyreloj-{size}.png").write_bytes(render(size))
    (root / "aidyreloj.png").write_bytes((icons / "aidyreloj-256.png").read_bytes())


if __name__ == "__main__":
    main()
