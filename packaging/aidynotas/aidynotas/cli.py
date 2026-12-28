"""aidynotas CLI."""

from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import __version__


def to_path(value: str) -> Path:
    if value.startswith("file://"):
        value = unquote(urlparse(value).path)
    return Path(value).absolute()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aidynotas", description="Bloc de notas de AidyCOS")
    parser.add_argument("--version", action="version", version=f"aidynotas {__version__}")
    parser.add_argument("files", nargs="*", help="Archivos de texto a abrir")
    args = parser.parse_args(argv)

    from .ui import run

    return run([to_path(value) for value in args.files])
