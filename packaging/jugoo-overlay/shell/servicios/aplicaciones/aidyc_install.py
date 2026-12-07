"""Download AidyC when the dock button has nothing to launch, and open Synaptic visibly."""

from __future__ import annotations

import http.client
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

# install.py replaces an installed helper whose revision is lower than this one.
AIDYCOS_HELPER_REVISION = 2

PUBLIC_REPO = "aidycsolutions-ctrl/Aidyc-Updates"
PRIVATE_REPO = "aidycsolutions-ctrl/Aidyc"
_INSTALL_PATHS = (
    Path("/usr/bin/aidyc"),
    Path("/opt/aidyc/AidyC/AidyC"),
)
_TERMINALS = (
    "foot",
    "kitty",
    "alacritty",
    "gnome-terminal",
    "kgx",
    "xfce4-terminal",
    "x-terminal-emulator",
    "xterm",
)
_lock = threading.Lock()
_busy = False

# A single GitHub connection can stall for minutes; several ranges in parallel
# keep the total moving and a stalled one resumes instead of starting over.
_SEGMENTS = 4
_SEGMENT_MIN_BYTES = 16 * 1024 * 1024
_READ_TIMEOUT_SEC = 20
_RETRIES = 6
_CHUNK = 256 * 1024


def aidyc_is_installed() -> bool:
    return any(path.is_file() and os.access(path, os.X_OK) for path in _INSTALL_PATHS)


def begin_aidyc_install() -> None:
    """Start a background download. A second click while it runs only notifies."""
    global _busy
    with _lock:
        if _busy:
            _notify("AidyC", "La descarga ya está en curso")
            return
        _busy = True
    threading.Thread(target=_install_worker, name="aidyc-install", daemon=True).start()


def open_synaptic(executor, *, agent_running: bool | None = None, terminal: str | None = None) -> bool:
    """Open Synaptic. Return True when the normal desktop launch must not run.

    ``synaptic-pkexec`` exits immediately when the session has no Polkit agent,
    and Jugoo hides that error. A terminal keeps the password prompt on screen.
    """
    if agent_running if agent_running is not None else _polkit_agent_running():
        return False
    chosen = terminal if terminal is not None else _find_terminal()
    if not chosen:
        _notify(
            "Paquetes",
            "Synaptic no puede pedir la contraseña: falta un agente de Polkit y una terminal",
        )
        return True
    _notify("Paquetes", "Synaptic está pidiendo la contraseña en la terminal")
    executor(_terminal_command(chosen, "sudo", "synaptic"))
    return True


def relaxed_depends(depends: str) -> str:
    """Replace the Debian 12 package ``policykit-1`` with the Debian 13 names."""
    seen: set[str] = set()
    parts: list[str] = []
    for raw in depends.split(","):
        item = raw.strip()
        if not item:
            continue
        name = item.split("|", 1)[0].strip().split()[0]
        if name == "policykit-1":
            for replacement in ("pkexec", "polkitd"):
                if replacement not in seen:
                    seen.add(replacement)
                    parts.append(replacement)
            continue
        if name in seen:
            continue
        seen.add(name)
        parts.append(item)
    return ", ".join(parts)


def _install_worker() -> None:
    note = _ProgressNote()
    try:
        note.update("AidyC", "Buscando el paquete…")
        package = _find_package()
        if not _progress_window_available():
            note.update("AidyC", f"Descargando AidyC{_size_text(package.size)}…")
        destination = _fetch_package(package)
        ready = _relax_policykit(destination)
        _install_deb(ready, note)
    except Exception as error:
        print(f"shell: aidyc install: {error}", flush=True)
        note.update("AidyC", f"No se pudo instalar: {error}")
    finally:
        global _busy
        with _lock:
            _busy = False


def update_aidyc() -> int:
    """Check the latest Linux release and update an existing AidyC package."""
    note = _ProgressNote()
    try:
        installed = _installed_deb_version()
        if not installed:
            note.update("AidyC", "AidyC no está instalada como paquete Debian. Instálala desde su icono del dock.")
            return 1

        note.update("AidyC", "Buscando actualizaciones…")
        package = _find_package()

        # The file name carries the version: decide before pulling ~100 MB.
        candidate = package.version
        if candidate and not _version_is_newer(candidate, installed):
            note.update("AidyC", f"AidyC ya está actualizada ({installed}).")
            return 0

        if candidate:
            if not _confirm_update(_update_question(installed, candidate, package.size)):
                note.update("AidyC", f"Actualización pospuesta. AidyC {candidate} está disponible.")
                return 0
            if not _progress_window_available():
                note.update("AidyC", f"Descargando AidyC {candidate}{_size_text(package.size)}…")

        destination = _fetch_package(package)

        actual = _deb_version(destination)
        if not actual:
            raise RuntimeError("no se pudo leer la versión del paquete descargado")
        if not _version_is_newer(actual, installed):
            note.update("AidyC", f"AidyC ya está actualizada ({installed}).")
            return 0
        if not candidate and not _confirm_update(_update_question(installed, actual, package.size)):
            note.update("AidyC", f"Actualización pospuesta. AidyC {actual} está disponible.")
            return 0

        _install_deb(_relax_policykit(destination), note)
        return 0
    except Exception as error:
        print(f"aidyc-update: {error}", file=sys.stderr, flush=True)
        note.update("AidyC", f"No se pudo actualizar: {error}")
        return 1


def _installed_deb_version() -> str:
    result = subprocess.run(
        ["dpkg-query", "-W", "-f=${db:Status-Status}\t${Version}", "aidyc"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return ""
    status, _, version = result.stdout.strip().partition("\t")
    return version if status == "installed" else ""


def _deb_version(path: Path) -> str:
    if shutil.which("dpkg-deb") is None:
        raise RuntimeError("falta dpkg-deb para comprobar la versión")
    result = subprocess.run(
        ["dpkg-deb", "-f", str(path), "Version"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _version_is_newer(candidate: str, installed: str) -> bool:
    result = subprocess.run(
        ["dpkg", "--compare-versions", candidate, "gt", installed],
        check=False,
        capture_output=True,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError("dpkg no pudo comparar las versiones")
    return result.returncode == 0


def _confirm_update(message: str) -> bool:
    if shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return subprocess.run(
            ["zenity", "--question", "--title=Actualizar AidyC", f"--text={message}", "--width=460"],
            check=False,
        ).returncode == 0
    if sys.stdin.isatty():
        print(message)
        try:
            return input("Escribe S para actualizar: ").strip().casefold() in {"s", "si", "sí"}
        except EOFError:
            return False
    _notify("Actualización disponible", message.replace("\n", " "))
    return False


def _update_question(installed: str, candidate: str, size: int) -> str:
    return (
        "Hay una actualización de AidyC disponible.\n\n"
        f"Instalada: {installed}\nNueva: {candidate}{_size_text(size)}\n\n"
        "¿Quieres descargarla e instalarla ahora?"
    )


def _size_text(size: int) -> str:
    return f" ({size / 1_000_000:.0f} MB)" if size > 0 else ""


def version_from_name(name: str) -> str:
    """``aidyc_37.2_amd64.deb`` → ``37.2``; empty when the name has another shape."""
    match = re.fullmatch(r"aidyc_(.+)_amd64\.deb", name)
    return match.group(1) if match else ""


class _Package:
    def __init__(
        self,
        name: str,
        url: str,
        sha256: str,
        repo: str,
        tag: str,
        size: int = 0,
    ) -> None:
        self.name = name
        self.url = url
        self.sha256 = sha256
        self.repo = repo
        self.tag = tag
        self.size = size
        self.version = version_from_name(name)


def _find_package() -> _Package:
    public = _package_from_api(PUBLIC_REPO)
    if public is not None:
        return public
    private = _package_from_gh(PRIVATE_REPO)
    if private is not None:
        return private
    raise RuntimeError(
        "no hay un paquete Linux publicado. "
        "El release público todavía no incluye el .deb"
    )


def _package_from_api(repo: str) -> _Package | None:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "jugoo"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return None
    return _package_from_release(repo, payload, require_url=True)


def _package_from_gh(repo: str) -> _Package | None:
    if shutil.which("gh") is None:
        return None
    result = subprocess.run(
        ["gh", "release", "view", "--repo", repo, "--json", "tagName,assets"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return _package_from_release(repo, payload, require_url=False)


def _package_from_release(repo: str, payload: dict, *, require_url: bool) -> _Package | None:
    assets = payload.get("assets") or []
    by_name: dict[str, str] = {}
    sizes: dict[str, int] = {}
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        if isinstance(name, str):
            by_name[name] = str(asset.get("browser_download_url") or asset.get("url") or "")
            size = asset.get("size")
            sizes[name] = size if isinstance(size, int) and size > 0 else 0
    names = sorted(name for name in by_name if name.startswith("aidyc_") and name.endswith("_amd64.deb"))
    if not names:
        return None
    name = names[-1]
    url = by_name.get(name, "")
    if require_url and not url:
        return None
    digest = ""
    sidecar = by_name.get(name + ".sha256", "")
    if sidecar:
        digest = _read_sha_url(sidecar)
    tag = str(payload.get("tag_name") or payload.get("tagName") or "")
    return _Package(name, url, digest, repo, tag, sizes.get(name, 0))


def _read_sha_url(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "jugoo"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read(128).decode("ascii", "replace")
    except (OSError, urllib.error.URLError):
        return ""
    return text.split()[0].strip() if text.split() else ""


def _fetch_package(package: _Package) -> Path:
    """Return the verified .deb in the cache, downloading it only when missing."""
    cache = _cache_dir()
    destination = cache / package.name
    if not cached_package_ok(destination, package.sha256, package.size):
        if package.url:
            progress = _DownloadProgress(f"Descargando AidyC {package.version}".rstrip())
            try:
                download(package.url, destination, package.size, progress)
            finally:
                progress.close()
        else:
            _gh_download(package, destination)
        if package.sha256 and _sha256(destination) != package.sha256:
            destination.unlink(missing_ok=True)
            raise RuntimeError("el SHA-256 del paquete no coincide")
    prune_cache(cache, keep=destination)
    return destination


def cached_package_ok(path: Path, sha256: str, size: int) -> bool:
    if not path.is_file():
        return False
    if sha256:
        return _sha256(path) == sha256
    return size > 0 and path.stat().st_size == size


def prune_cache(cache: Path, *, keep: Path) -> None:
    """Drop older AidyC packages: each one is ~100 MB."""
    for path in cache.iterdir():
        if path.name.startswith("aidyc_") and not path.name.startswith(keep.stem) and path.is_file():
            path.unlink(missing_ok=True)


class _NoRanges(Exception):
    """The server answered a Range request with the whole file."""


class _Counter:
    def __init__(self, value: int = 0) -> None:
        self._lock = threading.Lock()
        self.value = value

    def add(self, amount: int) -> None:
        with self._lock:
            self.value += amount


def download(url: str, destination: Path, size: int, progress, *, segments: int = _SEGMENTS) -> None:
    """Download ``url`` to ``destination``; parts survive a failure so a retry resumes."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".partial")
    count = max(1, segments) if size >= _SEGMENT_MIN_BYTES else 1
    if size <= 0:
        _download_whole(url, partial, progress)
    else:
        try:
            _download_ranges(url, destination, partial, size, count, progress)
        except _NoRanges:
            _download_whole(url, partial, progress)
    partial.replace(destination)


def _download_ranges(url: str, destination: Path, partial: Path, size: int, count: int, progress) -> None:
    bounds = [(i * size // count, (i + 1) * size // count - 1) for i in range(count)]
    parts = [destination.with_name(f"{destination.name}.part{i}") for i in range(count)]
    for part, (start, end) in zip(parts, bounds):
        if _size_of(part) > end - start + 1:
            part.unlink()
    counter = _Counter(sum(_size_of(part) for part in parts))
    stop = threading.Event()
    errors: list[BaseException] = []

    def run(part: Path, start: int, end: int) -> None:
        try:
            _fetch_range(url, part, start, end, counter, stop)
        except BaseException as error:  # noqa: BLE001 - reported by the caller
            errors.append(error)
            stop.set()

    threads = [
        threading.Thread(target=run, args=(part, start, end), name=f"aidyc-download-{index}", daemon=True)
        for index, (part, (start, end)) in enumerate(zip(parts, bounds))
    ]
    for thread in threads:
        thread.start()
    cancelled = False
    while any(thread.is_alive() for thread in threads):
        stop.wait(0.5)
        progress.update(counter.value, size)
        if progress.cancelled and not cancelled:
            cancelled = True
            stop.set()
    for thread in threads:
        thread.join()

    if any(isinstance(error, _NoRanges) for error in errors):
        for part in parts:
            part.unlink(missing_ok=True)
        raise _NoRanges()
    if cancelled:
        raise RuntimeError("descarga cancelada")
    if errors:
        raise RuntimeError(str(errors[0]))
    with partial.open("wb") as output:
        for part in parts:
            with part.open("rb") as source:
                shutil.copyfileobj(source, output, 1024 * 1024)
    if _size_of(partial) != size:
        partial.unlink(missing_ok=True)
        raise RuntimeError("el paquete descargado está incompleto")
    for part in parts:
        part.unlink(missing_ok=True)


def _fetch_range(url: str, part: Path, start: int, end: int, counter: _Counter, stop: threading.Event) -> None:
    """Fill ``part`` with bytes start..end. A stalled connection times out and resumes."""
    want = end - start + 1
    failures = 0
    last_error: BaseException | None = None
    while not stop.is_set():
        have = _size_of(part)
        if have >= want:
            return
        before = have
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "jugoo", "Range": f"bytes={start + have}-{end}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=_READ_TIMEOUT_SEC) as response:
                if response.status != 206:
                    raise _NoRanges()
                with part.open("ab") as output:
                    while have < want and not stop.is_set():
                        chunk = response.read(min(_CHUNK, want - have))
                        if not chunk:
                            break
                        output.write(chunk)
                        have += len(chunk)
                        counter.add(len(chunk))
        except (OSError, http.client.HTTPException) as error:
            last_error = error
        if have >= want:
            return
        # Only consecutive attempts that brought nothing count as failures.
        failures = 0 if have > before else failures + 1
        if failures >= _RETRIES:
            detail = last_error or "la conexión se cerró"
            raise RuntimeError(f"la descarga se cortó: {detail}")
        stop.wait(min(2 ** failures, 10))


def _download_whole(url: str, partial: Path, progress) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "jugoo"})
    with urllib.request.urlopen(request, timeout=_READ_TIMEOUT_SEC) as response, partial.open("wb") as output:
        total = int(response.headers.get("Content-Length") or 0)
        got = 0
        shown = 0.0
        while True:
            chunk = response.read(_CHUNK)
            if not chunk:
                break
            output.write(chunk)
            got += len(chunk)
            now = time.monotonic()
            if now - shown >= 0.5:
                shown = now
                progress.update(got, total)
                if progress.cancelled:
                    raise RuntimeError("descarga cancelada")


def _size_of(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class _DownloadProgress:
    """Download progress in one zenity window (or the terminal), never one notification per step.

    Jugoo's notifier plays its sound for every Notify call, replacements
    included, so a notification every 10% rang ten times.
    """

    def __init__(self, title: str) -> None:
        self._title = title
        self._started = time.monotonic()
        self._base: int | None = None
        self._closing = False
        self._tty = sys.stderr.isatty()
        self._window: subprocess.Popen | None = None
        self.cancelled = False
        if _progress_window_available():
            try:
                self._window = subprocess.Popen(
                    [
                        "zenity", "--progress",
                        "--title=Actualizar AidyC",
                        f"--text={title}…",
                        "--percentage=0",
                        "--auto-close",
                        "--width=440",
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
            except OSError:
                self._window = None

    def update(self, got: int, total: int) -> None:
        if self._base is None:
            # Bytes kept from an interrupted download do not count for the speed.
            self._base = got
            self._started = time.monotonic()
        line = progress_line(self._title, got, total, time.monotonic() - self._started, got - self._base)
        if self._tty:
            print(f"\r{line}   ", end="", file=sys.stderr, flush=True)
        if self._window is None:
            return
        if self._window.poll() is not None:
            self.cancelled = True
            return
        # Never send 100 here: --auto-close would shut the window mid-download.
        percent = min(99, got * 100 // total) if total else 0
        self._write(f"{percent}\n# {line}\n")

    def close(self) -> None:
        self._closing = True
        if self._tty:
            print(file=sys.stderr, flush=True)
        if self._window is None:
            return
        self._write("100\n")
        try:
            if self._window.stdin:
                self._window.stdin.close()
            self._window.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self._window.kill()

    def _write(self, text: str) -> None:
        try:
            if self._window and self._window.stdin:
                self._window.stdin.write(text)
                self._window.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            if not self._closing:
                self.cancelled = True


def _progress_window_available() -> bool:
    return bool(shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")))


def progress_line(title: str, got: int, total: int, elapsed: float, fresh: int | None = None) -> str:
    fresh = got if fresh is None else fresh
    speed = fresh / elapsed / 1_000_000 if elapsed > 0 else 0.0
    done = f"{got / 1_000_000:.0f}"
    if total:
        percent = min(100, got * 100 // total)
        return f"{title}… {percent} % ({done} de {total / 1_000_000:.0f} MB, {speed:.1f} MB/s)"
    return f"{title}… {done} MB ({speed:.1f} MB/s)"


def _gh_download(package: _Package, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tag = package.tag or "latest"
    result = subprocess.run(
        [
            "gh", "release", "download", tag,
            "--repo", package.repo,
            "--pattern", package.name,
            "--dir", str(destination.parent),
            "--clobber",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not destination.is_file():
        detail = (result.stderr or result.stdout or "gh no pudo bajar el paquete").strip()
        raise RuntimeError(detail.splitlines()[-1])


def _relax_policykit(deb_path: Path) -> Path:
    if shutil.which("dpkg-deb") is None:
        return deb_path
    depends = subprocess.run(
        ["dpkg-deb", "-f", str(deb_path), "Depends"],
        check=False,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if "policykit-1" not in depends or not _policykit_legacy_missing():
        return deb_path
    updated = relaxed_depends(depends)
    with tempfile.TemporaryDirectory(prefix="aidyc-deb-") as raw:
        root = Path(raw)
        extracted = subprocess.run(
            ["dpkg-deb", "-R", str(deb_path), str(root)],
            check=False,
            capture_output=True,
            text=True,
        )
        control_path = root / "DEBIAN" / "control"
        if extracted.returncode != 0 or not control_path.is_file():
            return deb_path
        lines = []
        for line in control_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("Depends:"):
                lines.append(f"Depends: {updated}")
            else:
                lines.append(line)
        control_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        rebuilt = deb_path.with_name(deb_path.stem + "-debian13.deb")
        built = subprocess.run(
            ["dpkg-deb", "--root-owner-group", "-b", str(root), str(rebuilt)],
            check=False,
            capture_output=True,
            text=True,
        )
        if built.returncode != 0 or not rebuilt.is_file():
            return deb_path
        return rebuilt


def _policykit_legacy_missing() -> bool:
    result = subprocess.run(
        ["apt-cache", "policy", "policykit-1"],
        check=False,
        capture_output=True,
        text=True,
    )
    text = result.stdout.casefold()
    return "(none)" in text or "(ninguno)" in text


def _install_deb(deb_path: Path, note: _ProgressNote) -> None:
    if _polkit_agent_running() and shutil.which("pkexec"):
        note.update("AidyC", "Instalando AidyC…")
        result = subprocess.run(
            ["pkexec", "apt-get", "install", "-y", str(deb_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "apt no pudo instalar el paquete").strip()
            raise RuntimeError(detail.splitlines()[-1])
        note.update("AidyC", _installed_message(deb_path))
        return
    terminal = _find_terminal()
    if terminal is None:
        raise RuntimeError("falta una terminal para pedir la contraseña de instalación")
    note.update("AidyC", "Escribe tu contraseña en la terminal para terminar de instalar AidyC")
    command = _terminal_command(terminal, "sudo", "apt-get", "install", "-y", str(deb_path))
    subprocess.Popen(list(command), start_new_session=True)


def _installed_message(deb_path: Path) -> str:
    version = ""
    if shutil.which("dpkg-deb"):
        result = subprocess.run(
            ["dpkg-deb", "-f", str(deb_path), "Version"],
            check=False,
            capture_output=True,
            text=True,
        )
        version = result.stdout.strip()
    if version.startswith("33.3"):
        return (
            "AidyC 33.3 instalado. Esta compilación se cierra al abrir el login; "
            "la siguiente debería abrir"
        )
    return "AidyC instalado. Pulsa el botón otra vez para abrirlo"


def _terminal_command(terminal: str, *args: str) -> tuple[str, ...]:
    name = Path(terminal).name
    if name in {"gnome-terminal", "kgx"}:
        return (terminal, "--", *args)
    # -e solo toma el siguiente argumento; el resto lo interpreta como opciones.
    if name == "xfce4-terminal":
        return (terminal, "-x", *args)
    if name == "x-terminal-emulator":
        return (terminal, "-e", " ".join(shlex.quote(arg) for arg in args))
    if name in {"alacritty", "wezterm", "xterm", "uxterm"}:
        return (terminal, "-e", *args)
    return (terminal, *args)


def _find_terminal() -> str | None:
    for name in _TERMINALS:
        found = shutil.which(name)
        if found:
            return found
    return None


def _polkit_agent_running() -> bool:
    uid = str(os.getuid())
    names = (
        "hyprpolkitagent",
        "polkit-gnome-authentication-agent-1",
        "polkit-kde-authentication-agent-1",
    )
    for name in names:
        result = subprocess.run(
            ["pgrep", "-u", uid, "-x", name],
            check=False,
            capture_output=True,
        )
        if result.returncode == 0 and result.stdout.strip():
            return True
    return False


def _cache_dir() -> Path:
    path = Path.home() / ".cache" / "jugoo" / "aidyc-install"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _ProgressNote:
    def __init__(self) -> None:
        self._id: int | None = None

    def update(self, summary: str, body: str) -> None:
        self._id = _notify(summary, body, replace_id=self._id)


def _notify(summary: str, body: str, *, replace_id: int | None = None) -> int | None:
    notify = shutil.which("notify-send")
    if notify is None:
        print(f"shell: {summary}: {body}", flush=True)
        return replace_id
    command = [notify, "-a", "AidyC", "-i", "aidyc", summary, body, "-t", "12000"]
    if replace_id:
        command.extend(["--replace-id", str(replace_id)])
    command.append("--print-id")
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    text = result.stdout.strip()
    if text.isdigit():
        return int(text)
    return replace_id


if __name__ == "__main__":
    if sys.argv[1:] != ["--update"]:
        raise SystemExit("Uso: aidyc_install.py --update")
    raise SystemExit(update_aidyc())
