"""Leer y guardar texto sin cambiarle la codificación ni los saltos de línea."""

from __future__ import annotations

import codecs
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 20 * 1024 * 1024


class DocumentError(Exception):
    """Mensaje listo para mostrar."""


@dataclass
class Document:
    text: str = ""
    encoding: str = "utf-8"
    newline: str = "\n"
    # (mtime_ns, tamaño) al leer o guardar; None si aún no existe en disco.
    stamp: tuple[int, int] | None = None


def file_stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _decode(data: bytes) -> tuple[str, str]:
    if data.startswith(codecs.BOM_UTF8):
        candidates = ("utf-8-sig",)
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        candidates = ("utf-16",)
    elif b"\0" in data:
        raise DocumentError("No es un archivo de texto.")
    else:
        # latin-1 acepta cualquier byte: siempre se puede leer algo.
        candidates = ("utf-8", "cp1252", "latin-1")
    for encoding in candidates:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" in text:
            break
        return text, encoding
    raise DocumentError("No es un archivo de texto.")


def load(path: Path) -> Document:
    try:
        if path.is_dir():
            raise DocumentError("Es una carpeta, no un archivo.")
        stamp = file_stamp(path)
        if stamp is not None and stamp[1] > MAX_BYTES:
            raise DocumentError("El archivo pesa más de 20 MB.")
        data = path.read_bytes()
    except OSError as error:
        raise DocumentError(error.strerror or str(error)) from error
    text, encoding = _decode(data)
    crlf = text.count("\r\n")
    newline = "\r\n" if crlf * 2 > text.count("\n") else "\n"
    return Document(text.replace("\r\n", "\n"), encoding, newline, stamp)


def save(path: Path, document: Document) -> None:
    """Guarda sin dejar el archivo a medias; actualiza encoding y stamp."""
    text = document.text.replace("\n", document.newline)
    try:
        data = text.encode(document.encoding)
    except UnicodeEncodeError:
        # Un emoji en un archivo de Windows antiguo: pasa a UTF-8.
        document.encoding = "utf-8"
        data = text.encode("utf-8")
    target = Path(os.path.realpath(path))
    try:
        _write(target, data)
    except OSError as error:
        raise DocumentError(error.strerror or str(error)) from error
    document.stamp = file_stamp(target)


def _write(target: Path, data: bytes) -> None:
    existing = target.stat() if target.exists() else None
    if existing is not None and not os.access(target, os.W_OK):
        raise PermissionError(13, "No tienes permiso para guardar en este archivo")
    try:
        fd, name = tempfile.mkstemp(prefix=".aidynotas-", dir=target.parent)
    except OSError:
        if existing is None:
            raise
        # La carpeta es de solo lectura pero el archivo sí se puede escribir.
        target.write_bytes(data)
        return
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if existing is not None:
            mode = existing.st_mode & 0o7777
        else:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        try:
            os.chmod(temporary, mode)
        except OSError:
            pass  # Memorias FAT: no guardan permisos.
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
