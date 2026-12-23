"""Detección y normalización de formatos de documento."""

from __future__ import annotations

from .models import (
    FORMAT_ESCPOS,
    FORMAT_JPEG,
    FORMAT_OCTET,
    FORMAT_PDF,
    FORMAT_PNG,
    FORMAT_POSTSCRIPT,
    FORMAT_RAW,
    FORMAT_TEXT,
    KNOWN_FORMATS,
)

ALIASES = {
    "pdf": FORMAT_PDF,
    "ps": FORMAT_POSTSCRIPT,
    "postscript": FORMAT_POSTSCRIPT,
    "text": FORMAT_TEXT,
    "txt": FORMAT_TEXT,
    "texto": FORMAT_TEXT,
    "escpos": FORMAT_ESCPOS,
    "esc/pos": FORMAT_ESCPOS,
    "raw": FORMAT_RAW,
    "png": FORMAT_PNG,
    "jpg": FORMAT_JPEG,
    "jpeg": FORMAT_JPEG,
    "auto": FORMAT_OCTET,
}

# Formatos que van a CUPS sin filtro (bytes tal cual al dispositivo).
RAW_FORMATS = frozenset({FORMAT_ESCPOS, FORMAT_RAW})
# Formatos que CUPS sabe convertir para una impresora con controlador.
FILTERABLE_FORMATS = frozenset(
    {FORMAT_PDF, FORMAT_POSTSCRIPT, FORMAT_TEXT, FORMAT_PNG, FORMAT_JPEG, FORMAT_OCTET}
)


def normalize(value: str | None) -> str | None:
    """Devuelve el tipo MIME conocido, o None si no se indicó. Lanza ValueError si es desconocido."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    text = ALIASES.get(text, text)
    if text.startswith("text/plain"):
        return FORMAT_TEXT
    if text not in KNOWN_FORMATS:
        raise ValueError(text)
    return text


def detect(head: bytes) -> str:
    """Adivina el formato por los primeros bytes (bastan 4 KB)."""
    if head.startswith(b"%PDF-"):
        return FORMAT_PDF
    if head.startswith(b"%!"):
        return FORMAT_POSTSCRIPT
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return FORMAT_PNG
    if head.startswith(b"\xff\xd8\xff"):
        return FORMAT_JPEG
    sample = head[:4096]
    if b"\x1b" in sample or b"\x1d" in sample:
        # Un texto normal no lleva ESC ni GS; un ticket ESC/POS casi siempre sí.
        return FORMAT_ESCPOS
    if b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return FORMAT_TEXT
        except UnicodeDecodeError as error:
            # Un carácter multibyte cortado al final de la muestra no cuenta.
            if error.start >= len(sample) - 3:
                return FORMAT_TEXT
            try:
                sample.decode("cp1252")
                return FORMAT_TEXT
            except UnicodeDecodeError:
                pass
    return FORMAT_OCTET
