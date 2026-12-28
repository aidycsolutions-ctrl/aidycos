"""Extract compressed files. Free of GTK so it can be tested without a display.

bsdtar (libarchive-tools) does the work. Archives with a password go to 7z,
which reads it from stdin: bsdtar would need it in its arguments, visible to
other users with ps.

Everything is extracted into a hidden folder inside the destination and only
moved into place when it finished well, so a failure or a cancellation leaves
nothing behind and existing files are never overwritten.
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

_TAR_SUFFIXES = (
    ".tar",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tbz2",
    ".tbz",
    ".tar.xz",
    ".txz",
    ".tar.zst",
    ".tzst",
)
_SINGLE_OPENERS = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}
# Longest first: «.tar.gz» must win over «.gz».
ARCHIVE_SUFFIXES = tuple(sorted((".zip", ".7z", ".rar", *_TAR_SUFFIXES, *_SINGLE_OPENERS), key=len, reverse=True))

STAGING_PREFIX = ".aidycexplorer-extraer-"
_CHUNK = 1024 * 1024


class ArchiveError(Exception):
    """The message is ready to show to the user."""


class PasswordNeeded(ArchiveError):
    def __init__(self, wrong: bool = False) -> None:
        super().__init__("La contraseña no es correcta" if wrong else "El archivo tiene contraseña")
        self.wrong = wrong


class Cancelled(ArchiveError):
    pass


def archive_suffix(path: Path) -> str:
    """Known archive extension of path («.tar.gz»), or an empty string."""
    name = Path(path).name.casefold()
    for suffix in ARCHIVE_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return suffix
    return ""


def is_archive(path: Path) -> bool:
    return bool(archive_suffix(path))


def archive_stem(path: Path) -> str:
    """«fotos.tar.gz» -> «fotos»: the folder name for loose files."""
    name = Path(path).name
    return name[: len(name) - len(archive_suffix(path))]


def extract(
    archive: Path,
    dest_dir: Path,
    *,
    password: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Extract archive inside dest_dir and return the file or folder created."""
    archive = Path(archive).absolute()
    dest_dir = Path(dest_dir).absolute()
    suffix = archive_suffix(archive)
    if not suffix:
        raise ArchiveError("No es un archivo comprimido conocido")
    if not archive.is_file():
        raise ArchiveError("El archivo ya no existe")
    try:
        staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=dest_dir))
    except OSError as exc:
        raise ArchiveError(f"No se puede escribir en {dest_dir}. Prueba con «Extraer en…».") from exc
    try:
        if suffix in _SINGLE_OPENERS:
            _extract_single(archive, staging, suffix, cancelled)
        else:
            _extract_many(archive, staging, suffix, password, cancelled)
        if cancelled():
            raise Cancelled("Extracción cancelada")
        return _put_in_place(staging, dest_dir, archive_stem(archive))
    except OSError as exc:
        raise ArchiveError(f"No se pudo extraer: {exc.strerror or exc}") from exc
    finally:
        _remove_tree(staging)


def _extract_single(archive: Path, staging: Path, suffix: str, cancelled: Callable[[], bool]) -> None:
    try:
        with _SINGLE_OPENERS[suffix](archive, "rb") as source, open(staging / archive_stem(archive), "wb") as target:
            while chunk := source.read(_CHUNK):
                if cancelled():
                    raise Cancelled("Extracción cancelada")
                target.write(chunk)
    except (EOFError, lzma.LZMAError, gzip.BadGzipFile, ValueError) as exc:
        raise ArchiveError("El archivo está dañado o no es un comprimido válido") from exc
    except OSError as exc:
        if exc.errno is None:  # bz2 reports bad data as a plain OSError
            raise ArchiveError("El archivo está dañado o no es un comprimido válido") from exc
        raise


def _extract_many(
    archive: Path, staging: Path, suffix: str, password: str | None, cancelled: Callable[[], bool]
) -> None:
    bsdtar = shutil.which("bsdtar")
    seven = next(filter(None, map(shutil.which, ("7z", "7zz", "7za"))), None)
    if password is not None or (bsdtar is None and suffix in {".zip", ".7z"}):
        if seven is None:
            what = "archivos con contraseña" if password is not None else "este archivo"
            raise ArchiveError(f"Para extraer {what} falta el paquete 7zip")
        command = [seven, "x", "-y", "-bd", "-bso0", f"-o{staging}", "--", str(archive)]
        code, output = _run(command, (password or "") + "\n", cancelled)
        if code != 0 and re.search(r"wrong password", output, re.IGNORECASE):
            raise PasswordNeeded(wrong=password is not None)
    elif bsdtar is None:
        raise ArchiveError("Para extraer este archivo falta el paquete libarchive-tools (bsdtar)")
    else:
        # Without --passphrase, bsdtar asks for one forever on an encrypted zip.
        command = [bsdtar, "-x", "--no-same-owner", "--passphrase", "-", "-f", str(archive), "-C", str(staging)]
        if suffix == ".zip" and _has_dos_names(archive):
            command += ["--options", "zip:hdrcharset=CP850"]
        code, output = _run(command, "", cancelled)
        if code != 0 and re.search(r"passphrase|encrypt", output, re.IGNORECASE):
            if suffix not in {".zip", ".7z"}:
                raise ArchiveError("Los RAR con contraseña todavía no se pueden extraer")
            raise PasswordNeeded()
    if code != 0:
        raise ArchiveError(_explain(output))


def _run(command: list[str], text: str, cancelled: Callable[[], bool]) -> tuple[int, str]:
    # A UTF-8 locale is needed for names with accents; C keeps messages in English.
    env = dict(os.environ, LC_ALL="C.UTF-8")
    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as answers:
        answers.write(text.encode("utf-8"))
        answers.seek(0)
        # A session of its own has no terminal, so 7z reads the password from stdin.
        process = subprocess.Popen(
            command, stdin=answers, stdout=subprocess.DEVNULL, stderr=log, env=env, start_new_session=True
        )
        while True:
            try:
                code = process.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise Cancelled("Extracción cancelada") from None
        log.seek(0)
        return code, log.read(65536).decode("utf-8", "replace")


def _has_dos_names(archive: Path) -> bool:
    """True for zips made by old Windows tools, whose ñ and accents are CP850."""
    try:
        with zipfile.ZipFile(archive) as opened:
            for item in opened.infolist():
                if item.flag_bits & 0x800 or item.orig_filename.isascii():
                    continue
                try:
                    item.orig_filename.encode("cp437").decode("utf-8")
                except UnicodeError:
                    return True
    except (OSError, ValueError, zipfile.BadZipFile, NotImplementedError):
        pass
    return False


def _explain(output: str) -> str:
    if re.search(r"no space left|disk full", output, re.IGNORECASE):
        return "No hay espacio suficiente en el disco"
    if "Path contains '..'" in output or "through symlink" in output:
        return "El archivo intenta escribir fuera de su carpeta. No se extrajo nada por seguridad."
    lines = [line.strip() for line in output.splitlines() if line.strip() and "delayed from previous" not in line]
    detail = f"\n\nDetalle: {lines[0][:300]}" if lines else ""
    return "El archivo está dañado o no es un comprimido válido" + detail


def _put_in_place(staging: Path, dest_dir: Path, stem: str) -> Path:
    children = list(staging.iterdir())
    if not children:
        raise ArchiveError("El archivo comprimido está vacío")
    source = children[0] if len(children) == 1 else staging
    name = source.name if len(children) == 1 else stem
    is_dir = source.is_dir() and not source.is_symlink()
    if source is staging:
        umask = os.umask(0)
        os.umask(umask)
        _chmod(staging, 0o777 & ~umask)  # mkdtemp creates it private
    elif is_dir:
        _chmod(source, stat.S_IMODE(source.stat().st_mode) | 0o700)  # a read-only folder cannot be moved
    target = _free_target(dest_dir, name, is_dir)
    os.rename(source, target)
    return target


def _free_target(dest_dir: Path, name: str, is_dir: bool) -> Path:
    stem, suffix = (name, "") if is_dir else os.path.splitext(name)
    target = dest_dir / name
    number = 1
    while os.path.lexists(target):
        label = "copia" if number == 1 else f"copia {number}"
        target = dest_dir / f"{stem} ({label}){suffix}"
        number += 1
    return target


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass  # FAT and similar have no permissions


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for folder, _dirs, _files in os.walk(path):  # does not follow links
        _chmod(Path(folder), 0o700)
    shutil.rmtree(path, ignore_errors=True)


class Extraction:
    """One extraction in a background thread.

    done(result, error) is called from that thread. The thread is not a daemon:
    closing the window cancels it, and Python waits for its cleanup.
    """

    def __init__(
        self,
        archive: Path,
        dest_dir: Path,
        done: Callable[[Path | None, ArchiveError | None], None],
        password: str | None = None,
    ) -> None:
        self.archive = Path(archive)
        self.dest_dir = Path(dest_dir)
        self.password = password
        self._done = done
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._work, name="aidycexplorer-extract")

    def start(self) -> None:
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def _work(self) -> None:
        result: Path | None = None
        error: ArchiveError | None = None
        try:
            result = extract(self.archive, self.dest_dir, password=self.password, cancelled=self._cancel.is_set)
        except ArchiveError as exc:
            error = exc
        except Exception as exc:  # the window must always hear back
            error = ArchiveError(f"No se pudo extraer: {exc}")
        self._done(result, error)
