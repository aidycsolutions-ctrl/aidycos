"""Cargar imágenes del disco: lo comparten el visor y el editor."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib  # noqa: E402

IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".jpe", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".svg", ".ico"}
)
# Formatos que el editor sabe escribir; el resto se guarda como un PNG nuevo.
WRITABLE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp"})


def load_pixbuf(path: Path) -> GdkPixbuf.Pixbuf:
    """Imagen ya derecha según su EXIF (las fotos de celular suelen venir giradas)."""
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except GLib.Error:
        # Debian no trae el cargador WebP de GdkPixbuf; Pillow sí lo lee.
        fallback = _load_with_pillow(path)
        if fallback is None:
            raise
        return fallback
    return pixbuf.apply_embedded_orientation() or pixbuf


def _load_with_pillow(path: Path) -> GdkPixbuf.Pixbuf | None:
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except Exception:  # noqa: BLE001 - sin Pillow o archivo ilegible: vale el error original
        return None
    width, height = image.size
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB, True, 8, width, height, width * 4
    )


def sibling_images(path: Path) -> list[Path]:
    """Imágenes de la misma carpeta, por nombre. Incluye siempre la actual."""
    from .animation import natural_key

    try:
        found = [
            item
            for item in path.parent.iterdir()
            if item.suffix.lower() in IMAGE_SUFFIXES and not item.name.startswith(".") and item.is_file()
        ]
    except OSError:
        found = []
    if path not in found:
        found.append(path)
    return sorted(found, key=lambda item: natural_key(item.name))
