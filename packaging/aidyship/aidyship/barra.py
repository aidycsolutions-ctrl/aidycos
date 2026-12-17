"""Probar un checkout de trabajo de Jugoo en la barra de AidyCOS.

AidyCOS arranca la barra desde el checkout que indica
``~/.config/aidycos/jugoo-source`` (por ejemplo ``~/.local/share/aidycos/jugoo``).
El checkout de trabajo (``AidyCOS/jugoo``) es otro worktree del mismo
repositorio, en su propia rama. «Probar en la barra» fusiona los commits de la
rama de trabajo en el checkout de la barra y la reinicia; «Quitar prueba» lo
devuelve al commit que tenía antes de la primera prueba.

Solo se prueban cambios con commit: el árbol de trabajo nunca se copia.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .gitops import _run_git
from .paths import data_dir


@dataclass(frozen=True)
class PruebaBarra:
    bar: str
    before: str
    after: str
    branch: str


def jugoo_source_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "aidycos" / "jugoo-source"


def _state_path() -> Path:
    return data_dir() / "prueba-barra.json"


def bar_checkout() -> Path | None:
    """Checkout de Jugoo que usa la barra, si es un repo git."""
    try:
        text = jugoo_source_file().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    path = Path(text).expanduser()
    if not (path / "shell" / "__main__.py").is_file():
        return None
    return path


def _git_out(repo: Path, *args: str, timeout: float = 30.0) -> str | None:
    try:
        result = _run_git(repo, list(args), timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if result.returncode != 0:
        return None
    return (result.stdout or "").strip()


def _common_dir(repo: Path) -> Path | None:
    text = _git_out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(text).resolve() if text else None


def bar_for(repo: Path | str | None) -> Path | None:
    """La barra, si ``repo`` es otro checkout del mismo repo de Jugoo."""
    if repo is None:
        return None
    bar = bar_checkout()
    if bar is None:
        return None
    repo_path = Path(repo).expanduser()
    try:
        if repo_path.resolve() == bar.resolve():
            return None
    except OSError:
        return None
    common = _common_dir(repo_path)
    if common is None or common != _common_dir(bar):
        return None
    return bar


def _dirty(repo: Path) -> bool:
    text = _git_out(repo, "status", "--porcelain", "--untracked-files=no")
    return text is None or bool(text)


def load_prueba() -> PruebaBarra | None:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return PruebaBarra(
            bar=str(data["bar"]),
            before=str(data["before"]),
            after=str(data["after"]),
            branch=str(data.get("branch") or ""),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_prueba(prueba: PruebaBarra | None) -> None:
    path = _state_path()
    if prueba is None:
        path.unlink(missing_ok=True)
        return
    path.write_text(json.dumps(prueba.__dict__, indent=2) + "\n", encoding="utf-8")


def restart_bar() -> bool:
    jugoo = Path.home() / ".local" / "bin" / "jugoo"
    binary = str(jugoo) if jugoo.is_file() else shutil.which("jugoo")
    if not binary:
        return False
    try:
        subprocess.Popen(
            [binary, "action", "restart"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    return True


def _restarted(text: str) -> str:
    if restart_bar():
        return text + " Barra reiniciada."
    return text + " Reinicia la barra con Super+Shift+J."


def probar_en_barra(repo: Path | str) -> tuple[bool, str]:
    repo_path = Path(repo).expanduser()
    bar = bar_for(repo_path)
    if bar is None:
        return False, "Este repo no es un checkout de trabajo de la barra Jugoo."
    branch = _git_out(repo_path, "rev-parse", "--abbrev-ref", "HEAD") or ""
    head = _git_out(repo_path, "rev-parse", "HEAD")
    if not head or branch in ("", "HEAD"):
        return False, "El checkout de trabajo no está en una rama."
    if _dirty(repo_path):
        return False, "Haz commit primero: solo se prueban los cambios con commit."
    if _dirty(bar):
        return False, f"La barra tiene cambios sin commit en {bar}; no se toca."
    bar_head = _git_out(bar, "rev-parse", "HEAD")
    if not bar_head:
        return False, f"No se pudo leer el commit de la barra en {bar}."
    if _git_out(bar, "merge-base", "--is-ancestor", head, "HEAD") is not None:
        return True, _restarted(f"La barra ya tiene los commits de {branch}.")

    try:
        result = _run_git(
            bar,
            ["merge", "--no-edit", "-m", f"Prueba en la barra: {branch}", head],
            timeout=120.0,
        )
    except subprocess.TimeoutExpired:
        _run_git(bar, ["merge", "--abort"], timeout=30.0)
        return False, "La fusión tardó demasiado; la barra quedó como estaba."
    if result.returncode != 0:
        _run_git(bar, ["merge", "--abort"], timeout=30.0)
        detail = (result.stdout or result.stderr or "").strip().splitlines()
        conflict = next((line for line in detail if "CONFLICT" in line or "CONFLICTO" in line), "")
        text = f"{branch} choca con la barra; no se cambió nada."
        return False, f"{text} {conflict}".strip()
    after = _git_out(bar, "rev-parse", "HEAD") or ""

    previous = load_prueba()
    before = bar_head
    if previous and previous.bar == str(bar) and previous.after == bar_head:
        # Pruebas seguidas: «Quitar prueba» vuelve al estado de antes de la primera.
        before = previous.before
    _save_prueba(PruebaBarra(bar=str(bar), before=before, after=after, branch=branch))
    return True, _restarted(f"{branch} está en la barra.")


def quitar_prueba() -> tuple[bool, str]:
    prueba = load_prueba()
    if prueba is None:
        return False, "No hay ninguna prueba activa en la barra."
    bar = Path(prueba.bar)
    bar_head = _git_out(bar, "rev-parse", "HEAD")
    if bar_head is None:
        _save_prueba(None)
        return False, f"No se encontró la barra en {bar}."
    if bar_head != prueba.after:
        _save_prueba(None)
        return False, (
            "La barra cambió después de la prueba (por ejemplo, una actualización); "
            "no se deshace para no perder esos cambios."
        )
    if _dirty(bar):
        return False, f"La barra tiene cambios sin commit en {bar}; no se toca."
    try:
        result = _run_git(bar, ["reset", "--hard", prueba.before], timeout=60.0)
    except subprocess.TimeoutExpired:
        return False, "No se pudo deshacer la prueba (tiempo agotado)."
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "No se pudo deshacer la prueba.").strip()
    _save_prueba(None)
    return True, _restarted("La barra volvió a como estaba antes de la prueba.")
