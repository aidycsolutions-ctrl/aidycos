#!/usr/bin/env python3
"""Deploy the official Jugoo checkout (to ~/.config/jugoo) without losing user data.

A copy AidyCOS did not install is set aside, never deleted. The copy AidyCOS
manages is replaced on every update, but the user can now edit it: if it holds
local edits or commits, it is kept as ``jugoo.aidycos-cambios-<fecha>``.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

MARKER = ".aidycos-managed"

# Files Jugoo writes for this user inside its own tree (ignored by its git).
USER_DATA = ("notas", ".vendor", "shell/assets/usuario.*", "shell/assets/pc.*")

# Written by the profile on top of the deployed tree: not the user's edits.
PROFILE_FILES = {MARKER, "shell/bar_icons.py", "shell/user_icon_paths.py"}


def _git(root: Path, *args: str) -> str | None:
    if not (root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def publish_tree(root: Path) -> None:
    """Make the tree readable. Its parent (~/.config) keeps its own permissions."""
    for path in [root, *root.rglob("*")]:
        if path.is_symlink():
            continue
        mode = path.stat().st_mode
        if path.is_dir():
            path.chmod(mode | 0o755)
        elif path.is_file():
            path.chmod(mode | 0o644)


def has_local_changes(root: Path) -> bool:
    """True when a managed copy holds edits or commits that are not AidyCOS's."""
    status = _git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    if status is None:
        return False
    if any(entry[3:] not in PROFILE_FILES for entry in status.split("\0") if entry):
        return True
    deployed = ""
    for line in (root / MARKER).read_text(encoding="utf-8").splitlines():
        if line.startswith("commit "):
            deployed = line.split()[1]
    head = (_git(root, "rev-parse", "HEAD") or "").strip()
    return bool(deployed and head and deployed != head)


def carry_user_data(previous: Path, target: Path) -> None:
    """Copy Jugoo's per-user files; what ``target`` already has wins."""
    for pattern in USER_DATA:
        # One profile photo only: usuario.png and usuario.jpg must not coexist.
        if pattern.endswith(".*") and any(target.glob(pattern)):
            continue
        for item in sorted(previous.glob(pattern)):
            files = [item] if item.is_file() else [p for p in item.rglob("*") if p.is_file()]
            for path in files:
                destination = target / path.relative_to(previous)
                if destination.exists():
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)


def _free_name(path: Path) -> Path:
    return path if not (path.exists() or path.is_symlink()) else path.with_name(
        f"{path.name}-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    )


def deploy(source: Path, destination: Path, legacy: Path | None = None) -> None:
    """Replace ``destination``; ``legacy`` is the old /opt copy to take user data from."""
    source = source.resolve(strict=True)
    destination = destination.absolute()
    if destination.exists() and source == destination.resolve():
        raise SystemExit("La fuente y el destino de Jugoo no pueden ser la misma ruta.")
    if not (source / "shell" / "__main__.py").is_file():
        raise SystemExit(f"El checkout fuente no parece Jugoo: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(
            prefix=destination.name + ".aidycos-staging-",
            dir=destination.parent,
        )
    )
    staging.rmdir()
    try:
        shutil.copytree(source, staging, symlinks=True)
        commit = (_git(staging, "rev-parse", "HEAD") or "").strip()
        (staging / MARKER).write_text(
            "Instalación gestionada por AidyCOS.\n" + (f"commit {commit}\n" if commit else ""),
            encoding="utf-8",
        )
        # Only when moving out of /opt: later on the user's data here is newer.
        managed = (destination / MARKER).is_file()
        if legacy is not None and legacy.is_dir() and not managed:
            carry_user_data(legacy, staging)
        if destination.is_dir():
            carry_user_data(destination, staging)
        publish_tree(staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    if not destination.exists() and not destination.is_symlink():
        staging.rename(destination)
        return

    keep = ""
    if not managed:
        previous = _free_name(destination.with_name(destination.name + ".aidycos-preserved"))
        keep = "Se conservó la instalación anterior de Jugoo en"
    elif has_local_changes(destination):
        previous = _free_name(
            destination.with_name(f"{destination.name}.aidycos-cambios-{time.strftime('%Y%m%d%H%M%S')}")
        )
        keep = "Había cambios locales en Jugoo; copia en"
    else:
        previous = destination.with_name(destination.name + ".aidycos-old-" + uuid.uuid4().hex)
    destination.rename(previous)
    try:
        staging.rename(destination)
    except OSError:
        previous.rename(destination)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if keep:
        print(f"{keep} {previous}")
    else:
        shutil.rmtree(previous)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--legacy", type=Path, default=None, help="copia vieja de la que se traen los datos del usuario")
    parser.add_argument("--solo-datos", action="store_true",
                        help="solo copia los datos del usuario que falten en el destino")
    args = parser.parse_args()
    if args.solo_datos:
        if args.source.resolve() != args.destination.resolve():
            carry_user_data(args.source, args.destination)
        return
    deploy(args.source, args.destination, args.legacy)


if __name__ == "__main__":
    main()
