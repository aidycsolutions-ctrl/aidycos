"""Desktop wallpaper via swaybg (preferred) or hyprpaper — applied from Settings.

AidyCOS overlay: each chosen image gets its own ``current.<hash>.<ext>`` name,
so picking another picture always changes the stored path (Settings re-applies
it even when the extension matches) and hyprpaper never serves a cached copy.
swaybg is swapped by starting the new process first and retiring the old one
a moment later, so changing the wallpaper does not flash the bare compositor.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..runtime_paths import wallpaper_dir, xdg_runtime_dir

BackendName = str
FillMode = str

ALLOWED_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
SWAYBG_MODES = {"crop": "fill", "fit": "fit", "stretch": "stretch"}
FILL_CHOICES = ("crop", "fit", "stretch")

Which = Callable[[str], str | None]
PopenFactory = Callable[..., subprocess.Popen]
HyprctlRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]
Defer = Callable[[float, Callable[[], None]], None]

# Time for the new swaybg surface to map before the old one is closed.
SWAP_GRACE_SECONDS = 0.6


@dataclass(frozen=True)
class WallpaperStatus:
    path: str
    fill: str
    backend: BackendName | None
    active: bool
    message: str


class WallpaperService:
    """Copy the chosen image into XDG data and keep one wallpaper process running."""

    def __init__(
        self,
        *,
        dest_dir: Path | None = None,
        pid_file: Path | None = None,
        which: Which | None = None,
        popen: PopenFactory | None = None,
        hyprctl: HyprctlRunner | None = None,
        on_status: Callable[[WallpaperStatus], None] | None = None,
        defer: Defer | None = None,
    ) -> None:
        self._dest_dir = dest_dir or wallpaper_dir()
        self._pid_file = pid_file or (xdg_runtime_dir() / "wallpaper.pid")
        self._which = which or shutil.which
        self._popen = popen or subprocess.Popen
        self._hyprctl = hyprctl or _default_hyprctl
        self._on_status = on_status
        self._defer = defer or _defer_in_thread
        self._process: subprocess.Popen | None = None
        self._path = ""
        self._fill: FillMode = "crop"
        self._backend = detect_backend(self._which)
        self._status = WallpaperStatus(
            path="",
            fill="crop",
            backend=self._backend,
            active=False,
            message="Sin fondo personalizado.",
        )

    @property
    def backend(self) -> BackendName | None:
        return self._backend

    @property
    def status(self) -> WallpaperStatus:
        return self._status

    def configure(self, *, path: str, fill: str) -> WallpaperStatus:
        self._path = str(path or "").strip()
        fill_name = str(fill or "crop").strip()
        self._fill = fill_name if fill_name in FILL_CHOICES else "crop"
        return self.apply()

    def apply(self) -> WallpaperStatus:
        if not self._path:
            ok, message = self._clear()
            return self._emit(active=False, message=message if ok else message)

        image = self._resolve_image(self._path)
        if image is None:
            return self._emit(
                active=False,
                message=f"No se encontró la imagen: {self._path}",
            )

        try:
            installed = install_wallpaper(image, self._dest_dir)
        except (OSError, ValueError) as error:
            return self._emit(active=False, message=f"No se pudo copiar el fondo: {error}")

        if self._backend is None:
            self._backend = detect_backend(self._which)
        if self._backend is None:
            return self._emit(
                active=False,
                message=(
                    "No hay herramienta de fondo. Instala swaybg "
                    "(recomendado) o hyprpaper."
                ),
            )

        if self._backend == "swaybg":
            ok, message = self._swap_swaybg(installed)
        else:
            self._stop_owned()
            ok, message = self._start_hyprpaper(installed)
        if ok:
            self._prepare_hyprland_surface()
        return self._emit(active=ok, message=message)

    def close(self) -> None:
        """Keep the wallpaper process; only drop the in-memory handle."""
        self._process = None

    def _clear(self) -> tuple[bool, str]:
        self._stop_owned()
        clear_installed_wallpapers(self._dest_dir)
        return True, "Sin fondo personalizado."

    def _resolve_image(self, raw: str) -> Path | None:
        path = Path(raw).expanduser()
        if path.is_file():
            return path
        installed = current_installed_wallpaper(self._dest_dir)
        if installed is not None:
            return installed
        return None

    def _swap_swaybg(self, image: Path) -> tuple[bool, str]:
        """Start the new swaybg, then close the previous one once it is up."""
        previous = self._process
        previous_pid = _read_pid(self._pid_file)
        self._process = None
        ok, message = self._start_swaybg(image)
        if not ok:
            # Keep showing whatever wallpaper was already on screen.
            self._process = previous
            return ok, message
        new_pid = getattr(self._process, "pid", None)
        previous_own_pid = getattr(previous, "pid", None)

        def retire() -> None:
            if previous is not None and previous is not self._process:
                _terminate(previous)
            if previous_pid is not None and previous_pid not in (new_pid, previous_own_pid):
                _kill_pid(previous_pid)

        if previous is not None or previous_pid is not None:
            self._defer(SWAP_GRACE_SECONDS, retire)
        return ok, message

    def _start_swaybg(self, image: Path) -> tuple[bool, str]:
        mode = SWAYBG_MODES.get(self._fill, "fill")
        command = ["swaybg", "-i", str(image), "-m", mode]
        try:
            process = self._popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            return False, f"No se pudo iniciar swaybg: {error}"
        self._remember(process)
        return True, f"swaybg ({mode}) → {image.name}"

    def _start_hyprpaper(self, image: Path) -> tuple[bool, str]:
        if not self._hyprpaper_is_alive():
            try:
                process = self._popen(
                    ["hyprpaper"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as error:
                return False, f"No se pudo iniciar hyprpaper: {error}"
            self._remember(process)
        preload = self._hyprctl(["hyprpaper", "preload", str(image)])
        wallpaper = self._hyprctl(["hyprpaper", "wallpaper", f",{image}"])
        if wallpaper.returncode != 0:
            detail = (wallpaper.stderr or wallpaper.stdout or "").strip()
            return False, detail or "hyprpaper no aplicó el fondo"
        # Free images from earlier choices; each pick has its own path now.
        self._hyprctl(["hyprpaper", "unload", "unused"])
        if preload.returncode != 0:
            # Preload can fail when the image is already cached; wallpaper succeeded.
            return True, f"hyprpaper → {image.name}"
        return True, f"hyprpaper → {image.name}"

    def _hyprpaper_is_alive(self) -> bool:
        probe = self._hyprctl(["hyprpaper", "listloaded"])
        return probe.returncode == 0

    def _prepare_hyprland_surface(self) -> None:
        self._hyprctl(["keyword", "misc:disable_hyprland_logo", "true"])
        self._hyprctl(["keyword", "misc:force_default_wallpaper", "0"])

    def _remember(self, process: subprocess.Popen) -> None:
        self._process = process
        pid = getattr(process, "pid", None)
        if not isinstance(pid, int) or pid <= 0:
            return
        try:
            self._pid_file.parent.mkdir(parents=True, exist_ok=True)
            self._pid_file.write_text(f"{pid}\n", encoding="utf-8")
        except OSError:
            pass

    def _stop_owned(self) -> None:
        process = self._process
        self._process = None
        if process is not None:
            _terminate(process)
        pid = _read_pid(self._pid_file)
        if pid is not None and (process is None or pid != getattr(process, "pid", None)):
            _kill_pid(pid)
        try:
            self._pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    def _emit(self, *, active: bool, message: str) -> WallpaperStatus:
        self._status = WallpaperStatus(
            path=self._path,
            fill=self._fill,
            backend=self._backend,
            active=active,
            message=message,
        )
        if self._on_status is not None:
            self._on_status(self._status)
        return self._status


def detect_backend(which: Which | None = None) -> BackendName | None:
    finder = which or shutil.which
    for name in ("swaybg", "hyprpaper"):
        if finder(name):
            return name
    return None


def install_wallpaper(source: Path, dest_dir: Path) -> Path:
    """Copy ``source`` to ``dest_dir/current.<hash>.<ext>`` and drop older copies.

    The name depends on the image content: a different picture always gets a
    different path, and re-applying the installed copy is a no-op.
    """
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(str(source))
    suffix = source.suffix.casefold()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError(f"unsupported wallpaper type: {suffix or '(none)'}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    if source.parent == dest_dir.resolve() and source.name.startswith("current."):
        # Already the installed copy (e.g. applied again at startup).
        clear_installed_wallpapers(dest_dir, keep=source)
        return dest_dir / source.name
    dest = dest_dir / f"current.{_content_digest(source)}{suffix}"
    if not dest.is_file():
        partial = dest_dir / f".{dest.name}.partial"
        shutil.copy2(source, partial)
        os.replace(partial, dest)
    clear_installed_wallpapers(dest_dir, keep=dest)
    return dest


def _content_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:12]


def clear_installed_wallpapers(dest_dir: Path, *, keep: Path | None = None) -> None:
    if not dest_dir.is_dir():
        return
    kept = keep.resolve() if keep is not None else None
    for path in dest_dir.glob("current.*"):
        if kept is not None and path.resolve() == kept:
            continue
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def current_installed_wallpaper(dest_dir: Path) -> Path | None:
    if not dest_dir.is_dir():
        return None
    matches = sorted(
        path
        for path in dest_dir.glob("current.*")
        if path.is_file() and path.suffix.casefold() in ALLOWED_SUFFIXES
    )
    return matches[0] if matches else None


def _defer_in_thread(delay: float, callback: Callable[[], None]) -> None:
    timer = threading.Timer(delay, callback)
    timer.daemon = True
    timer.start()


def _default_hyprctl(args: list[str]) -> subprocess.CompletedProcess[str]:
    command = ["hyprctl", *args]
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(command, 1, "", str(error))


def _read_pid(pid_file: Path) -> int | None:
    try:
        text = pid_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.isdigit():
        return None
    pid = int(text)
    return pid if pid > 0 else None


def _kill_pid(pid: int) -> None:
    if not _pid_is_wallpaper(pid):
        return
    try:
        os.kill(pid, 15)
    except OSError:
        return


def _pid_is_wallpaper(pid: int) -> bool:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    text = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
    return "swaybg" in text or "hyprpaper" in text


def _terminate(process: subprocess.Popen) -> None:
    try:
        process.terminate()
        process.wait(timeout=2)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
