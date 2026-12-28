"""Dejar el visor como programa que abre las imágenes (mimeapps.list)."""

from __future__ import annotations

import sys
from pathlib import Path

VIEWER = "aidypaint-visor.desktop"
EDITOR = "aidypaint.desktop"
SECTION = "[Default Applications]"
IMAGE_TYPES = (
    "image/png",
    "image/jpeg",
    "image/bmp",
    "image/gif",
    "image/webp",
    "image/tiff",
    "image/svg+xml",
    "image/x-icon",
    "image/vnd.microsoft.icon",
)


def render_image_handlers(text: str, *, force: bool = False) -> str:
    """Asigna el visor a los tipos sin dueño o que abría el editor.

    Si la persona eligió otro programa para un tipo, se respeta: esto corre en
    cada actualización. Con ``force`` (pedido a mano) se reemplaza también.
    """
    lines = text.splitlines()
    pending = list(IMAGE_TYPES)
    out: list[str] = []
    insert_at: int | None = None
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_section = stripped == SECTION
            out.append(line)
            if in_section and insert_at is None:
                insert_at = len(out)
            continue
        mime, separator, apps = stripped.partition("=")
        mime = mime.strip()
        if in_section and separator and mime in IMAGE_TYPES:
            first = apps.strip().split(";")[0].strip()
            if force or first in ("", EDITOR):
                line = f"{mime}={VIEWER}"
            if mime in pending:
                pending.remove(mime)
        out.append(line)
    new = [f"{mime}={VIEWER}" for mime in pending]
    if insert_at is None:
        if out and out[-1] != "":
            out.append("")
        out.extend([SECTION, *new])
    else:
        out[insert_at:insert_at] = new
    return "\n".join(out).rstrip() + "\n"


def set_image_handlers(path: Path, *, force: bool = False) -> bool:
    """Devuelve True si el archivo cambió."""
    path = Path(path)
    original = path.read_text(encoding="utf-8") if path.is_file() else ""
    updated = render_image_handlers(original, force=force)
    if updated == original:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated, encoding="utf-8")
    return True


def clear_image_handlers(path: Path) -> bool:
    """Quita solo las líneas que apuntan al visor (al desinstalar)."""
    path = Path(path)
    if not path.is_file():
        return False
    original = path.read_text(encoding="utf-8")
    ours = {f"{mime}={VIEWER}" for mime in IMAGE_TYPES}
    updated = "".join(line for line in original.splitlines(keepends=True) if line.strip() not in ours)
    if updated == original:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


if __name__ == "__main__":
    # mime.py RUTA [--force | --clear]
    if "--clear" in sys.argv[2:]:
        clear_image_handlers(Path(sys.argv[1]))
    else:
        set_image_handlers(Path(sys.argv[1]), force="--force" in sys.argv[2:])
