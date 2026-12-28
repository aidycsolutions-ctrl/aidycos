"""aidypaint CLI."""

from __future__ import annotations

import argparse

from . import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aidypaint",
        description="AidyPaint: dibujo de AidyCOS",
    )
    parser.add_argument("--version", action="version", version=f"aidypaint {__version__}")
    parser.add_argument(
        "args",
        nargs="*",
        help="Opcional: 'ui' (editar), 'recortar' o 'ver' (solo mirar) y/o ruta a una imagen",
    )

    parsed = parser.parse_args(argv)
    tokens = list(parsed.args)
    open_path: str | None = None
    if tokens and tokens[0] == "ver":
        from .viewer import run as run_viewer

        return run_viewer(open_path=tokens[1] if len(tokens) > 1 else None)
    if tokens:
        if tokens[0] in ("ui", "recortar"):
            open_path = tokens[1] if len(tokens) > 1 else None
        else:
            open_path = tokens[0]

    from .ui import run

    return run(open_path=open_path, crop=tokens[:1] == ["recortar"])
