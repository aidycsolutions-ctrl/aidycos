"""Abrir los archivos de texto con el Bloc de notas (mimeapps.list)."""

from __future__ import annotations

import sys
from pathlib import Path

HANDLER = "aidynotas.desktop"
SECTION = "[Default Applications]"
TEXT_TYPES = ("text/plain", "text/markdown", "text/x-log", "text/x-readme")


def render(text: str) -> str:
    """Añade los tipos sin programa elegido; nunca cambia una elección."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == SECTION), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(SECTION)
        start = len(lines) - 1
    chosen: set[str] = set()
    for line in lines[start + 1 :]:
        if line.strip().startswith("["):
            break
        mime, separator, apps = line.partition("=")
        if separator and apps.strip():
            chosen.add(mime.strip())
    lines[start + 1 : start + 1] = [
        f"{mime}={HANDLER}" for mime in TEXT_TYPES if mime not in chosen
    ]
    return "\n".join(lines).rstrip() + "\n"


def clear(text: str) -> str:
    ours = {f"{mime}={HANDLER}" for mime in TEXT_TYPES}
    return "".join(line for line in text.splitlines(keepends=True) if line.strip() not in ours)


def main(argv: list[str]) -> int:
    path = Path(argv[0])
    original = path.read_text(encoding="utf-8") if path.is_file() else ""
    updated = clear(original) if "--clear" in argv[1:] else render(original)
    if updated != original:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
