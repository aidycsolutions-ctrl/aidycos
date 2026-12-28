"""Miniaturas de las imágenes del chat: se hacen una vez y se guardan.

Una foto de móvil ocupa decenas de MB al abrirla; el chat, el aviso y el
teléfono solo necesitan una copia pequeña.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from pathlib import Path

LOGGER = logging.getLogger("aidylink.thumbs")
SIDE = 480
KEEP = 400
SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def is_image(kind: str = "", mime: str = "", filename: str = "") -> bool:
    if kind == "image" or (mime or "").startswith("image/"):
        return True
    return (kind or "text") in ("text", "file") and Path(filename or "").suffix.lower() in SUFFIXES


def _folder() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    folder = Path(base) / "aidylink" / "thumbs"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def _target(source: Path) -> Path:
    info = source.stat()
    key = f"{source.resolve()}|{info.st_mtime_ns}|{info.st_size}|{SIDE}"
    return _folder() / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.img"


def cached(source: Path) -> Path | None:
    try:
        target = _target(source)
        return target if target.is_file() else None
    except OSError:
        return None


def thumbnail(source: Path) -> Path | None:
    """Miniatura de ``source``, o None si no es una imagen que se pueda abrir."""
    partial: Path | None = None
    try:
        target = _target(source)
        if target.is_file():
            return target
        partial = target.with_name(f".{uuid.uuid4().hex}.part")
        try:
            _with_pillow(source, partial)
        except ImportError:
            _with_gdk(source, partial)
        partial.replace(target)
        _prune(target.parent)
        return target
    except Exception as exc:  # cada formato roto falla a su manera
        LOGGER.info("sin miniatura de %s: %s", source.name, exc)
        return None
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def _with_pillow(source: Path, target: Path) -> None:
    from PIL import Image, ImageOps

    with Image.open(source) as image:
        if image.width * image.height > 120_000_000:
            raise ValueError("imagen demasiado grande")
        # En JPEG se lee ya reducida: mucha menos memoria.
        image.draft("RGB", (SIDE * 2, SIDE * 2))
        image.thumbnail((SIDE * 2, SIDE * 2))
        small = ImageOps.exif_transpose(image)
        small.thumbnail((SIDE, SIDE))
        if small.mode in ("RGBA", "LA", "PA") or "transparency" in small.info:
            small.convert("RGBA").save(target, "PNG")
        else:
            small.convert("RGB").save(target, "JPEG", quality=82)


def _with_gdk(source: Path, target: Path) -> None:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    _format, width, height = GdkPixbuf.Pixbuf.get_file_info(str(source))
    if not width or width * height > 120_000_000:
        raise ValueError("no es una imagen que se pueda abrir")
    if max(width, height) > SIDE:
        small = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), SIDE, SIDE, True)
    else:
        small = GdkPixbuf.Pixbuf.new_from_file(str(source))
    small = small.apply_embedded_orientation() or small
    if small.get_has_alpha():
        small.savev(str(target), "png", [], [])
    else:
        small.savev(str(target), "jpeg", ["quality"], ["82"])


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("*.img"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP:]:
        old.unlink(missing_ok=True)
