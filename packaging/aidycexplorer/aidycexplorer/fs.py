"""Filesystem operations for AidyCExplorer.

The window imports GTK; this module stays free of it so the file actions can
be tested without a display.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
import unicodedata
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

TRASH_URI = "trash://"

IMAGE_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".bmp",
        ".tif",
        ".tiff",
        ".ico",
    }
)

_ICON_BY_SUFFIX = {
    ".png": "image-x-generic",
    ".jpg": "image-x-generic",
    ".jpeg": "image-x-generic",
    ".gif": "image-x-generic",
    ".webp": "image-x-generic",
    ".svg": "image-x-generic",
    ".bmp": "image-x-generic",
    ".tif": "image-x-generic",
    ".tiff": "image-x-generic",
    ".ico": "image-x-generic",
    ".mp3": "audio-x-generic",
    ".wav": "audio-x-generic",
    ".ogg": "audio-x-generic",
    ".flac": "audio-x-generic",
    ".mp4": "video-x-generic",
    ".mkv": "video-x-generic",
    ".webm": "video-x-generic",
    ".avi": "video-x-generic",
    ".pdf": "application-pdf",
    ".zip": "package-x-generic",
    ".tar": "package-x-generic",
    ".gz": "package-x-generic",
    ".7z": "package-x-generic",
    ".rar": "package-x-generic",
    ".tgz": "package-x-generic",
    ".bz2": "package-x-generic",
    ".tbz2": "package-x-generic",
    ".tbz": "package-x-generic",
    ".xz": "package-x-generic",
    ".txz": "package-x-generic",
    ".zst": "package-x-generic",
    ".tzst": "package-x-generic",
    ".deb": "package-x-generic",
    ".txt": "text-x-generic",
    ".md": "text-x-generic",
    ".py": "text-x-script",
    ".sh": "text-x-script",
    ".json": "text-x-generic",
    ".desktop": "application-x-desktop",
}


@dataclass(frozen=True)
class DirEntry:
    name: str
    path: Path
    is_dir: bool
    size: int | None
    mtime: float
    hidden: bool
    trash_name: str = ""
    origin: str = ""


def human_size(size: int | None) -> str:
    if size is None:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(size)} B"


def format_mtime(timestamp: float) -> str:
    if timestamp <= 0:
        return ""
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


@dataclass(frozen=True)
class FolderSize:
    size: int
    files: int
    folders: int
    complete: bool  # False if cancelled or some subfolder could not be read


def folder_size(path: Path, cancelled=None) -> FolderSize:
    """Total bytes under path, without following links or crossing mounts.

    cancelled is an optional callable checked every few hundred entries so a
    background thread can stop as soon as the user moves on. Hard links count
    once, like du.
    """
    root = Path(path)
    try:
        root_dev = root.stat().st_dev
    except OSError:
        return FolderSize(0, 0, 0, False)
    total = files = folders = 0
    complete = True
    seen: set[tuple[int, int]] = set()
    pending = [str(root)]
    checked = 0
    while pending:
        current = pending.pop()
        try:
            iterator = os.scandir(current)
        except OSError:
            complete = False
            continue
        with iterator:
            for entry in iterator:
                checked += 1
                if cancelled is not None and checked % 256 == 0 and cancelled():
                    return FolderSize(total, files, folders, False)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        info = entry.stat(follow_symlinks=False)
                        if info.st_dev != root_dev:
                            continue  # otro disco montado dentro
                        folders += 1
                        pending.append(entry.path)
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    complete = False
                    continue
                if info.st_nlink > 1:
                    key = (info.st_dev, info.st_ino)
                    if key in seen:
                        continue
                    seen.add(key)
                files += 1
                total += info.st_size
    return FolderSize(total, files, folders, complete)


def describe_folder_size(result: FolderSize) -> str:
    """«1.2 GB · 3 450 archivos» for the details panel."""
    files = f"{result.files:,}".replace(",", " ")
    noun = "archivo" if result.files == 1 else "archivos"
    text = f"{human_size(result.size)} · {files} {noun}"
    if not result.complete:
        text += " (sin acceso a todo)"
    return text


_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def friendly_mtime(timestamp: float, now: datetime | None = None) -> str:
    """Short date for the file list: «Hoy 18:11», «Ayer 09:02», «3 mar 2024»."""
    if timestamp <= 0:
        return ""
    when = datetime.fromtimestamp(timestamp)
    now = now or datetime.now()
    clock = when.strftime("%H:%M")
    days = (now.date() - when.date()).days
    if days == 0:
        return f"Hoy {clock}"
    if days == 1:
        return f"Ayer {clock}"
    month = _MONTHS[when.month - 1]
    if when.year == now.year:
        return f"{when.day} {month} {clock}"
    return f"{when.day} {month} {when.year}"


_KIND_BY_SUFFIX = {
    ".pdf": "Documento PDF",
    ".doc": "Documento",
    ".docx": "Documento",
    ".odt": "Documento",
    ".rtf": "Documento",
    ".xls": "Hoja de cálculo",
    ".xlsx": "Hoja de cálculo",
    ".ods": "Hoja de cálculo",
    ".csv": "Hoja de cálculo",
    ".ppt": "Presentación",
    ".pptx": "Presentación",
    ".odp": "Presentación",
    ".zip": "Archivo comprimido",
    ".tar": "Archivo comprimido",
    ".gz": "Archivo comprimido",
    ".tgz": "Archivo comprimido",
    ".xz": "Archivo comprimido",
    ".bz2": "Archivo comprimido",
    ".tbz2": "Archivo comprimido",
    ".tbz": "Archivo comprimido",
    ".txz": "Archivo comprimido",
    ".zst": "Archivo comprimido",
    ".tzst": "Archivo comprimido",
    ".7z": "Archivo comprimido",
    ".rar": "Archivo comprimido",
    ".deb": "Paquete",
    ".appimage": "Aplicación",
    ".desktop": "Lanzador",
    ".sh": "Script",
    ".py": "Script",
    ".md": "Texto",
    ".txt": "Texto",
    ".json": "Datos",
    ".xml": "Datos",
    ".html": "Página web",
    ".htm": "Página web",
    ".iso": "Imagen de disco",
}


def kind_label(path: Path, is_dir: bool = False) -> str:
    """Human file type for the list and preview, guessed from the name only."""
    if is_dir:
        return "Carpeta"
    path = Path(path)
    suffix = path.suffix.casefold()
    ext = suffix.lstrip(".").upper()
    if suffix in IMAGE_SUFFIXES:
        return f"Imagen {ext}"
    kind = media_kind(path)
    if kind == "audio":
        return f"Audio {ext}"
    if kind == "video":
        return f"Vídeo {ext}"
    if suffix in _KIND_BY_SUFFIX:
        return _KIND_BY_SUFFIX[suffix]
    guessed, _encoding = mimetypes.guess_type(path.name, strict=False)
    if guessed and guessed.startswith("text/"):
        return "Texto"
    if ext and len(ext) <= 5:
        return f"Archivo {ext}"
    return "Archivo"


AUDIO_SUFFIXES = frozenset(
    {".mp3", ".wav", ".ogg", ".oga", ".opus", ".flac", ".m4a", ".aac", ".wma", ".aiff", ".aif", ".mka"}
)
VIDEO_SUFFIXES = frozenset(
    {".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".flv", ".3gp", ".mpg", ".mpeg", ".ts", ".ogv"}
)


def media_kind(path: Path) -> str | None:
    """'audio' or 'video' for files the built-in player handles, else None."""
    suffix = Path(path).suffix.casefold()
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return None


def media_playlist(path: Path, *, show_hidden: bool = False) -> tuple[list[Path], int]:
    """The playable files next to path, in name order, and path's position."""
    path = Path(path)
    try:
        siblings = list_directory(path.parent, show_hidden=show_hidden)
    except OSError:
        return [path], 0
    playlist = [entry.path for entry in siblings if not entry.is_dir and media_kind(entry.path)]
    playlist.sort(key=lambda item: item.name.casefold())
    if path not in playlist:
        return [path], 0
    return playlist, playlist.index(path)


def format_clock(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def icon_name_for(entry: DirEntry) -> str:
    if entry.is_dir:
        return "folder"
    suffix = entry.path.suffix.casefold()
    if suffix in _ICON_BY_SUFFIX:
        return _ICON_BY_SUFFIX[suffix]
    kind = media_kind(entry.path)
    if kind:
        return f"{kind}-x-generic"
    return "text-x-generic"


def is_image_path(path: Path) -> bool:
    return Path(path).suffix.casefold() in IMAGE_SUFFIXES


def content_type_for(path: Path) -> str:
    """Best-effort MIME type for Open With. Folders use inode/directory."""
    path = Path(path)
    if path.is_dir():
        return "inode/directory"
    guessed, _encoding = mimetypes.guess_type(str(path), strict=False)
    if guessed:
        return guessed
    return "application/octet-stream"


def validate_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\x00" in cleaned:
        raise ValueError("El nombre no es válido")
    return cleaned


def list_directory(path: Path, *, show_hidden: bool = False) -> list[DirEntry]:
    path = Path(path)
    if not path.is_dir():
        raise NotADirectoryError(str(path))
    entries: list[DirEntry] = []
    for child in path.iterdir():
        hidden = child.name.startswith(".")
        if hidden and not show_hidden:
            continue
        entries.append(_entry_for(child, hidden=hidden))
    entries.sort(key=lambda item: (not item.is_dir, item.name.casefold()))
    return entries


def _entry_for(child: Path, *, hidden: bool, trash_name: str = "", origin: str = "") -> DirEntry:
    try:
        stat = child.stat()
        is_dir = child.is_dir()
        size = None if is_dir else int(stat.st_size)
        mtime = float(stat.st_mtime)
    except OSError:
        is_dir = False
        size = None
        mtime = 0
    return DirEntry(
        name=child.name if not origin else Path(origin).name,
        path=child,
        is_dir=is_dir,
        size=size,
        mtime=mtime,
        hidden=hidden,
        trash_name=trash_name,
        origin=origin,
    )


def _fold(text: str) -> str:
    """Ignore case and accents, but keep ñ apart from n."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    kept = "".join(char for char in decomposed if not unicodedata.combining(char) or char == "\u0303")
    return unicodedata.normalize("NFC", kept)


def starts_with(name: str, prefix: str) -> bool:
    return _fold(name).startswith(_fold(prefix))


def split_name(name: str) -> tuple[str, str]:
    if name.startswith(".") and name.count(".") == 1:
        return name, ""
    suffix = Path(name).suffix
    if suffix and not name.startswith("."):
        return name[: -len(suffix)], suffix
    return name, ""


def unique_destination(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem, suffix = split_name(name)
    number = 2
    while True:
        if number == 2:
            labeled = f"{stem} (copia){suffix}"
        else:
            labeled = f"{stem} (copia {number - 1}){suffix}"
        candidate = directory / labeled
        if not candidate.exists():
            return candidate
        number += 1


def _contains(parent: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except (OSError, ValueError):
        return False
    return True


def copy_entry(src: Path, dest_dir: Path) -> Path:
    src = Path(src)
    dest_dir = Path(dest_dir)
    if not src.exists() and not src.is_symlink():
        raise FileNotFoundError(str(src))
    if src.is_dir() and not src.is_symlink() and _contains(src, dest_dir):
        raise ValueError("No se puede copiar una carpeta dentro de sí misma")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = unique_destination(dest_dir, src.name)
    if src.is_dir() and not src.is_symlink():
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest, follow_symlinks=False)
    return dest


def move_entry(src: Path, dest_dir: Path) -> Path:
    src = Path(src)
    dest_dir = Path(dest_dir)
    if not src.exists() and not src.is_symlink():
        raise FileNotFoundError(str(src))
    if src.is_dir() and not src.is_symlink() and _contains(src, dest_dir):
        raise ValueError("No se puede mover una carpeta dentro de sí misma")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = unique_destination(dest_dir, src.name)
    shutil.move(str(src), str(dest))
    return dest


def paths_from_uris(uris: list[str]) -> list[Path]:
    """Local paths from a text/uri-list drop; other schemes are skipped."""
    paths: list[Path] = []
    for raw in uris:
        uri = raw.strip()
        if not uri or uri.startswith("#"):
            continue
        parsed = urllib.parse.urlparse(uri)
        if parsed.scheme == "file" and parsed.netloc in {"", "localhost"}:
            paths.append(Path(urllib.parse.unquote(parsed.path)))
        elif not parsed.scheme and uri.startswith("/"):
            paths.append(Path(uri))
    return paths


def file_uris(paths: list[Path]) -> list[str]:
    """file:// URIs for the system clipboard / drag payload."""
    return [Path(path).resolve().as_uri() for path in paths]


def gnome_copied_files_payload(paths: list[Path], mode: str) -> bytes:
    """GNOME clipboard body so Ctrl+C here pastes into other apps."""
    if mode not in {"copy", "cut"}:
        raise ValueError(f"clipboard mode desconocido: {mode}")
    uris = file_uris(paths)
    return (mode + "\n" + "\n".join(uris)).encode("utf-8")


def drop_sources(sources: list[Path], dest_dir: Path) -> list[Path]:
    """The dragged items worth moving or copying into dest_dir.

    Drops onto the folder an item already lives in, onto the item itself or
    into one of its own subfolders do nothing.
    """
    dest_dir = Path(dest_dir)
    kept: list[Path] = []
    for src in sources:
        src = Path(src)
        if src.parent == dest_dir or src == dest_dir:
            continue
        if src.is_dir() and not src.is_symlink() and _contains(src, dest_dir):
            continue
        kept.append(src)
    return kept


def rename_entry(src: Path, new_name: str) -> Path:
    src = Path(src)
    name = validate_name(new_name)
    if not src.exists() and not src.is_symlink():
        raise FileNotFoundError(str(src))
    dest = src.with_name(name)
    if dest.exists() and dest != src:
        raise ValueError("Ya existe un elemento con ese nombre")
    src.rename(dest)
    return dest


def make_directory(parent: Path, name: str) -> Path:
    parent = Path(parent)
    folder = parent / validate_name(name)
    folder.mkdir(parents=False, exist_ok=False)
    return folder


def assert_protected(path: Path) -> None:
    absolute = Path(path).absolute()
    if absolute == Path("/") or absolute == Path.home():
        raise ValueError("Esa carpeta no se puede borrar")


def delete_path(path: Path) -> None:
    path = Path(path)
    assert_protected(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    if path.is_dir():
        shutil.rmtree(path)
        return
    raise FileNotFoundError(str(path))


def trash_root_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "Trash"


def trash_files_path(root: Path | None = None) -> Path:
    files, _info = _trash_dirs(root)
    return files


def _trash_dirs(root: Path | None = None) -> tuple[Path, Path]:
    base = Path(root) if root is not None else trash_root_dir()
    files = base / "files"
    info = base / "info"
    files.mkdir(parents=True, exist_ok=True)
    info.mkdir(parents=True, exist_ok=True)
    return files, info


def move_to_trash(path: Path, trash_root: Path | None = None) -> Path:
    path = Path(path).absolute()
    assert_protected(path)
    if not path.exists() and not path.is_symlink():
        raise FileNotFoundError(str(path))
    files, info = _trash_dirs(trash_root)
    if _contains(files.parent, path):
        raise ValueError("Ese elemento ya está en la papelera")
    dest_name = path.name or "elemento"
    number = 1
    while (files / dest_name).exists() or (info / f"{dest_name}.trashinfo").exists():
        number += 1
        dest_name = f"{path.name}_{number}"
    dest = files / dest_name
    shutil.move(str(path), str(dest))
    stamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    encoded = urllib.parse.quote(str(path), safe="/")
    (info / f"{dest_name}.trashinfo").write_text(
        f"[Trash Info]\nPath={encoded}\nDeletionDate={stamp}\n",
        encoding="utf-8",
    )
    return dest


def _read_trashinfo(path: Path) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Path="):
            return urllib.parse.unquote(line.split("=", 1)[1].strip())
    return ""


def list_trash(trash_root: Path | None = None) -> list[DirEntry]:
    files, info = _trash_dirs(trash_root)
    entries: list[DirEntry] = []
    for child in files.iterdir():
        origin = _read_trashinfo(info / f"{child.name}.trashinfo")
        entry = _entry_for(child, hidden=False, trash_name=child.name, origin=origin)
        display = Path(origin).name if origin else child.name
        entries.append(
            DirEntry(
                name=display,
                path=entry.path,
                is_dir=entry.is_dir,
                size=entry.size,
                mtime=entry.mtime,
                hidden=entry.hidden,
                trash_name=child.name,
                origin=origin,
            )
        )
    entries.sort(key=lambda item: (not item.is_dir, item.name.casefold()))
    return entries


def restore_trash(trash_name: str, trash_root: Path | None = None) -> Path:
    files, info = _trash_dirs(trash_root)
    src = files / trash_name
    if not src.exists() and not src.is_symlink():
        raise FileNotFoundError(trash_name)
    meta = info / f"{trash_name}.trashinfo"
    origin = _read_trashinfo(meta)
    target = Path(origin) if origin else Path.home() / src.name
    target.parent.mkdir(parents=True, exist_ok=True)
    dest = target if not target.exists() else unique_destination(target.parent, target.name)
    shutil.move(str(src), str(dest))
    meta.unlink(missing_ok=True)
    return dest


def delete_trash_item(trash_name: str, trash_root: Path | None = None) -> None:
    files, info = _trash_dirs(trash_root)
    target = files / trash_name
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    (info / f"{trash_name}.trashinfo").unlink(missing_ok=True)


def user_places(home: Path | None = None) -> list[tuple[str, Path]]:
    home = Path(home) if home is not None else Path.home()
    mapping = _read_user_dirs(home)
    specs = (
        ("Inicio", home),
        ("Escritorio", mapping.get("DESKTOP", home / "Desktop")),
        ("Documentos", mapping.get("DOCUMENTS", home / "Documents")),
        ("Descargas", mapping.get("DOWNLOADS", home / "Downloads")),
        ("Imágenes", mapping.get("PICTURES", home / "Pictures")),
        ("Música", mapping.get("MUSIC", home / "Music")),
        ("Vídeos", mapping.get("VIDEOS", home / "Videos")),
    )
    places: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for label, path in specs:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            continue
        key = str(folder)
        if key in seen:
            continue
        seen.add(key)
        places.append((label, folder))
    return places


def _read_user_dirs(home: Path) -> dict[str, Path]:
    config = home / ".config" / "user-dirs.dirs"
    found: dict[str, Path] = {}
    if not config.is_file():
        return found
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip().strip('"').replace("${HOME}", str(home)).replace("$HOME", str(home))
        short = key.removeprefix("XDG_").removesuffix("_DIR")
        found[short] = Path(value)
    return found


def parse_location(text: str, *, home: Path, cwd: Path | None = None) -> tuple[str, Path]:
    raw = text.strip()
    if not raw:
        raise ValueError("Escribe una ruta")
    if raw.casefold() in {"trash://", "trash:", "papelera"}:
        return "trash", trash_root_dir() / "files"
    if raw.startswith("file:"):
        parsed = urllib.parse.urlparse(raw)
        raw = urllib.parse.unquote(parsed.path or "")
        if not raw:
            raise ValueError("La dirección no tiene ruta")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (cwd or home) / path
    return "path", path


def resolve_start(
    locations: list[str] | None,
    *,
    home: Path | None = None,
) -> tuple[str, Path, str | None]:
    """Return mode, directory, and the file name to select."""
    home = Path(home) if home is not None else Path.home()
    if not locations:
        return "path", home, None
    mode, path = parse_location(locations[0], home=home, cwd=home)
    if mode == "trash":
        return "trash", path, None
    if path.is_file():
        return "path", path.parent, path.name
    return "path", path, None
