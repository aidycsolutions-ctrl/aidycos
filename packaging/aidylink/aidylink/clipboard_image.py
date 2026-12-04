"""Recognize a screenshot or image file sitting on the clipboard."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def target_includes_image(names: list[str]) -> bool:
    """True when the clipboard offers pixel data, not just text."""
    for name in names:
        base = str(name or "").split(";", 1)[0].strip().lower()
        if base.startswith("image/"):
            return True
        if base in {"application/x-qt-image"}:
            return True
    return False


def image_file_from_uris(uris: list[str]) -> str | None:
    """First file:// URI that points at an image, or None."""
    for uri in uris:
        parsed = urlparse(uri or "")
        if parsed.scheme != "file" or not parsed.path:
            continue
        path = unquote(parsed.path)
        if Path(path).suffix.lower() in IMAGE_SUFFIXES:
            return path
    return None


def uris_from_gnome_copied_files(raw: bytes | str) -> list[str]:
    """file:// lines from the GNOME clipboard body (copy/cut + URIs)."""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] in {"copy", "cut"}:
        lines = lines[1:]
    return [line for line in lines if line.startswith("file:")]
