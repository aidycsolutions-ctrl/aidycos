"""GitHub session helpers via the official ``gh`` CLI (per-user)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class GitHubSession:
    logged_in: bool
    login: str = ""
    host: str = "github.com"
    detail: str = ""


def gh_bin() -> str | None:
    return shutil.which("gh")


def run_gh(args: list[str], *, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    return _run_gh(args, timeout=timeout)


def _run_gh(args: list[str], *, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    binary = gh_bin()
    if not binary:
        return subprocess.CompletedProcess(
            args=["gh", *args],
            returncode=127,
            stdout="",
            stderr="No se encontró el comando gh. Instálalo con: sudo apt install gh",
        )
    env = os.environ.copy()
    env.setdefault("GH_PROMPT_DISABLED", "1")
    env.setdefault("GH_NO_UPDATE_NOTIFIER", "1")
    env.setdefault("CI", "1")
    return subprocess.run(
        [binary, *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def auth_status() -> GitHubSession:
    if not gh_bin():
        return GitHubSession(logged_in=False, detail="Falta el paquete gh (GitHub CLI).")
    # Prefer a cheap token probe; falls back to `auth status` text.
    try:
        who = _run_gh(["api", "user", "--jq", ".login"], timeout=12.0)
    except subprocess.TimeoutExpired:
        who = None
    if who is not None and who.returncode == 0:
        login = (who.stdout or "").strip()
        if login:
            return GitHubSession(logged_in=True, login=login, detail=f"api user={login}")
    try:
        result = _run_gh(["auth", "status", "-h", "github.com"], timeout=12.0)
    except subprocess.TimeoutExpired:
        return GitHubSession(logged_in=False, detail="gh auth status tardó demasiado.")
    text = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
    if result.returncode != 0:
        return GitHubSession(logged_in=False, detail=text or "Sin sesión de GitHub.")
    login = ""
    for line in text.splitlines():
        lowered = line.lower()
        if "logged in to github.com account" in lowered:
            parts = line.split()
            for idx, part in enumerate(parts):
                if part.lower() == "account" and idx + 1 < len(parts):
                    login = parts[idx + 1].strip()
                    break
        if not login and " as " in lowered and "github.com" in lowered:
            login = line.split(" as ", 1)[1].split()[0].strip()
    return GitHubSession(logged_in=True, login=login or "github", detail=text)


def setup_git_credentials() -> tuple[bool, str]:
    try:
        result = _run_gh(["auth", "setup-git"])
    except subprocess.TimeoutExpired:
        return False, "gh auth setup-git tardó demasiado."
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "No se pudo configurar git.").strip()
    return True, "Credential helper de gh listo."


def logout() -> tuple[bool, str]:
    session = auth_status()
    args = ["auth", "logout", "-h", "github.com"]
    if session.login and session.login != "github":
        args.extend(["-u", session.login])
    try:
        result = _run_gh(args, timeout=30.0)
    except subprocess.TimeoutExpired:
        return False, "gh auth logout tardó demasiado."
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "No se pudo cerrar sesión.").strip()
    return True, "Sesión de GitHub cerrada."


_CODE_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b")
_URL_RE = re.compile(r"https://\S+")
DEVICE_URL = "https://github.com/login/device"


class DeviceLogin:
    """Run ``gh auth login --web`` without a terminal and report the one-time code.

    ``on_code(code, url)`` fires once gh prints the code; ``on_done(ok, text)``
    fires when gh exits. Both are called from a worker thread.
    """

    def __init__(
        self,
        on_code: Callable[[str, str], None],
        on_done: Callable[[bool, str], None],
    ) -> None:
        self._on_code = on_code
        self._on_done = on_done
        self._proc: subprocess.Popen[str] | None = None
        self._cancelled = False

    def start(self) -> tuple[bool, str]:
        binary = gh_bin()
        if not binary:
            return False, "Instala GitHub CLI (gh): https://cli.github.com"
        env = os.environ.copy()
        env["GH_NO_UPDATE_NOTIFIER"] = "1"
        env["BROWSER"] = "true"  # AidyShip opens the browser itself.
        try:
            self._proc = subprocess.Popen(
                [binary, "auth", "login", "-h", "github.com", "-p", "https", "-w"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            return False, f"No se pudo iniciar gh: {exc}"
        threading.Thread(target=self._read, daemon=True).start()
        return True, "Esperando el código de GitHub…"

    def _read(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        lines: list[str] = []
        code = ""
        url = DEVICE_URL
        for line in proc.stdout:
            lines.append(line.rstrip())
            found_url = _URL_RE.search(line)
            if found_url and "github.com" in found_url.group(0):
                url = found_url.group(0).rstrip(".,")
            if not code:
                match = _CODE_RE.search(line)
                if match and "code" in line.lower():
                    code = match.group(1)
                    # gh may wait for Enter before polling; feed it one.
                    try:
                        assert proc.stdin is not None
                        proc.stdin.write("\n")
                        proc.stdin.flush()
                    except (OSError, ValueError):
                        pass
                    self._on_code(code, url)
        rc = proc.wait()
        if self._cancelled:
            self._on_done(False, "Inicio de sesión cancelado.")
            return
        text = "\n".join(line for line in lines if line.strip())
        if rc == 0:
            setup_git_credentials()
            self._on_done(True, text)
        else:
            self._on_done(False, text or f"gh terminó con código {rc}.")

    def cancel(self) -> None:
        self._cancelled = True
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass


def login_in_this_terminal() -> tuple[bool, str]:
    """Interactive ``gh auth login`` in the current terminal (CLI use)."""
    binary = gh_bin()
    if not binary:
        return False, "Instala GitHub CLI (gh): https://cli.github.com"
    result = subprocess.run(
        [binary, "auth", "login", "-h", "github.com", "-p", "https", "-w"], check=False
    )
    if result.returncode != 0:
        return False, "No se completó el inicio de sesión."
    setup_git_credentials()
    session = auth_status()
    return True, f"Conectado como @{session.login}" if session.login else "Conectado a GitHub."


def _terminal_prefixes() -> list[list[str]]:
    mapping = (
        ("kitty", []),
        ("alacritty", ["-e"]),
        ("foot", []),
        ("wezterm", ["start", "--"]),
        ("konsole", ["-e"]),
        ("gnome-terminal", ["--"]),
        ("ptyxis", ["--"]),
        ("kgx", ["--"]),
        ("xfce4-terminal", ["-x"]),
        ("mate-terminal", ["-x"]),
        ("tilix", ["-e"]),
        ("terminator", ["-x"]),
        ("lxterminal", ["-e"]),
        ("qterminal", ["-e"]),
        ("x-terminal-emulator", ["-e"]),
        ("xterm", ["-e"]),
    )
    prefixes: list[list[str]] = []
    for name, args in mapping:
        path = shutil.which(name)
        if path:
            prefixes.append([path, *args])
    return prefixes


def start_login_flow() -> tuple[bool, str]:
    """Open a terminal running ``gh auth login`` (browser/device flow)."""
    if not gh_bin():
        return False, "Instala GitHub CLI: sudo apt install gh"
    script = (
        "set -e; "
        "echo 'AidyShip — conectar GitHub'; "
        "echo; "
        "gh auth login -h github.com -p https -w; "
        "gh auth setup-git; "
        "echo; "
        "gh auth status -h github.com || true; "
        "echo; "
        "read -r -p 'Listo. Pulsa Enter para cerrar…' _"
    )
    for prefix in _terminal_prefixes():
        cmd = [*prefix, "bash", "-lc", script]
        try:
            subprocess.Popen(
                cmd,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, "Se abrió una terminal para iniciar sesión en GitHub."
        except OSError:
            continue
    try:
        subprocess.Popen(
            [gh_bin() or "gh", "auth", "login", "-h", "github.com", "-p", "https", "-w"],
            start_new_session=True,
        )
        return True, "Se lanzó gh auth login. Completa el flujo en el navegador."
    except OSError as exc:
        return False, f"No se pudo abrir el login: {exc}"
