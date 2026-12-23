"""ESC/POS mínimo para térmicas de 58 y 80 mm.

Solo se usa cuando hace falta: para convertir **texto** en un ticket o para
añadir corte/cajón a un ESC/POS que lo pida. Un ESC/POS que llega sin
opciones se envía byte a byte, sin tocarlo.
"""

from __future__ import annotations

import textwrap

ESC = b"\x1b"
GS = b"\x1d"

INIT = ESC + b"@"
# GS V 66 n: avanzar n puntos y corte parcial (lo soportan casi todas las térmicas).
CUT = GS + b"V" + bytes((66, 0))
# ESC p m t1 t2: el mismo pulso que usa aidycos-cajon (pin 2, 25×2 ms / 250×2 ms).
DRAWER_PULSE = ESC + b"p" + bytes((0x00, 0x19, 0xFA))

COLUMNS = {58: 32, 80: 48}
# ESC t n: tabla de caracteres del firmware Epson y compatibles.
CODEPAGES = {"cp437": 0, "cp850": 2, "cp858": 19, "cp1252": 16}
DEFAULT_CODEPAGE = "cp850"


def columns_for(width_mm: int | None) -> int:
    return COLUMNS.get(int(width_mm or 58), COLUMNS[58])


def wrap_text(text: str, width_mm: int | None) -> list[str]:
    cols = columns_for(width_mm)
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.expandtabs(4).rstrip()
        if not line:
            lines.append("")
            continue
        lines.extend(
            textwrap.wrap(line, cols, break_long_words=True, replace_whitespace=False) or [""]
        )
    return lines


def text_to_escpos(
    text: str,
    *,
    width_mm: int | None = 58,
    codepage: str | None = None,
    cut: bool = True,
    drawer: bool = False,
    feed_lines: int = 4,
) -> bytes:
    """Convierte texto plano en un ticket ESC/POS."""
    page = (codepage or DEFAULT_CODEPAGE).lower()
    if page not in CODEPAGES:
        page = DEFAULT_CODEPAGE
    body = "\n".join(wrap_text(text, width_mm)) + "\n"
    out = bytearray(INIT)
    out += ESC + b"t" + bytes((CODEPAGES[page],))
    out += body.encode(page, errors="replace")
    return bytes(out) + finish(cut=cut, drawer=drawer, feed_lines=feed_lines)


def finish(*, cut: bool, drawer: bool, feed_lines: int = 4) -> bytes:
    """Bytes de cierre: avance, corte y pulso del cajón, solo si se piden."""
    out = bytearray()
    if cut or feed_lines:
        out += b"\n" * max(0, int(feed_lines))
    if cut:
        out += CUT
    if drawer:
        out += DRAWER_PULSE
    return bytes(out)


def looks_like_escpos(data: bytes) -> bool:
    """ESC/POS empieza casi siempre con ESC @ (inicializar) o con otro ESC/GS."""
    head = data[:2]
    return head[:1] in (ESC, GS) or head == b"\x10\x04"
