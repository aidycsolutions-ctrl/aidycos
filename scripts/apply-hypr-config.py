#!/usr/bin/env python3
"""Install Carlos' hyprConfig in ~/.config/hypr and the AidyCOS layer on top.

    python3 scripts/apply-hypr-config.py [--polkit-agent PATH] [--dry-run]

~/.config/hypr becomes a git checkout of hyprConfig (AIDYCOS_HYPR_REPO, branch
AIDYCOS_HYPR_REF). Every run fast-forwards it; local edits to tracked files are
saved to a backup and discarded, because hyprConfig is the source of truth.
Per-machine settings belong in config/local_variables.lua and config/local.lua,
which git ignores and this script never touches.

The first run moves the old ~/.config/hypr (classic hyprland.conf) aside to
~/.config/hypr.aidycos-backup-<fecha> and keeps its keyboard layout.

On top of the checkout it installs (outside git, via .git/info/exclude):
config/aidycos.lua, the ventanas scripts, confirmar-apagar and the keymap.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging" / "hyprland"
HYPR_REPO = os.environ.get("AIDYCOS_HYPR_REPO", "https://github.com/CarlosJGO/hyprConfig.git")
HYPR_REF = os.environ.get("AIDYCOS_HYPR_REF", "main")
HOME = Path.home()
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
HYPR_DIR = CONFIG_HOME / "hypr"
LAYOUT_FILE = DATA_HOME / "aidycos" / "teclado"
LOCAL_BIN = HOME / ".local" / "bin"

# Installed by AidyCOS inside the checkout; never committed there.
EXCLUDES = (
    "config/aidycos.lua",
    "config/jugoo_hyprbars_csd.lua",
    "config/jugoo_hyprbars*.conf",
    "config/jugoo_csd_minimize.conf",
    "config/jugoo_ventanas.conf",
    "config/aidycos_animaciones.conf",
    "aidycos.conf",
    "aidycos-keymap.xkb",
    "scripts/ventanas",
    "scripts/ventanas.py",
    "scripts/decoraciones.py",
    "scripts/hypr_lua.py",
    "scripts/confirmar-apagar",
    "*.aidycos-backup*",
)

DRY_RUN = False


def log(message: str) -> None:
    print(f"hypr: {message}", flush=True)


def run(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    if DRY_RUN and args[0] == "git" and args[1] not in {"rev-parse", "remote", "status", "config"}:
        log("(prueba) " + " ".join(args))
        return subprocess.CompletedProcess(args, 0, "", "")
    return subprocess.run(args, cwd=cwd, check=check, text=True, capture_output=True)


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run("git", "-C", str(HYPR_DIR), *args, check=check)


def stamp() -> str:
    return time.strftime("%Y%m%d%H%M%S")


def _same_repo(url: str) -> bool:
    def key(value: str) -> str:
        value = value.strip().rstrip("/")
        value = re.sub(r"\.git$", "", value)
        return re.sub(r"^(https?://|git@)", "", value).replace(":", "/").lower()

    return key(url) == key(HYPR_REPO)


def is_hyprconfig_checkout() -> bool:
    if not (HYPR_DIR / ".git").exists():
        return False
    origin = git("remote", "get-url", "origin", check=False)
    return origin.returncode == 0 and _same_repo(origin.stdout)


# ----------------------------------------------------------------- keyboard

_LAYOUT_RE = re.compile(r"(?m)^[ \t]*kb_layout[ \t]*=[ \t]*(\S+)[ \t]*$")
_VARIANT_RE = re.compile(r"(?m)^[ \t]*kb_variant[ \t]*=[ \t]*(\S*)[ \t]*$")


def layout_from_classic(hypr_dir: Path) -> tuple[str, str] | None:
    """kb_layout / kb_variant of an old hyprland.conf + aidycos.conf, if any."""
    text = ""
    for name in ("hyprland.conf", "aidycos.conf"):
        path = hypr_dir / name
        if path.is_file():
            text += "\n" + path.read_text(encoding="utf-8", errors="replace")
    layouts = _LAYOUT_RE.findall(text)
    if not layouts:
        return None
    variants = _VARIANT_RE.findall(text)
    variant = (variants[-1] if variants else "").strip("'\"")
    return layouts[-1].strip("'\""), variant


def remember_layout(layout: tuple[str, str]) -> None:
    if DRY_RUN:
        log(f"(prueba) teclado {layout}")
        return
    LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    LAYOUT_FILE.write_text(f"{layout[0]} {layout[1]}".strip() + "\n", encoding="utf-8")


def saved_layout() -> tuple[str, str]:
    sys.path.insert(0, str(PACKAGING))
    import keymap  # noqa: WPS433

    try:
        parts = LAYOUT_FILE.read_text(encoding="utf-8").split()
    except OSError:
        parts = []
    layout = keymap.layout_token(parts[0]) if parts else keymap.DEFAULT_LAYOUT
    variant = keymap.layout_token(parts[1], "") if len(parts) > 1 else ""
    return layout, variant


# --------------------------------------------------------------- checkout


def adopt_checkout() -> None:
    """Replace a non-hyprConfig ~/.config/hypr by a fresh clone (old one kept)."""
    if HYPR_DIR.exists() or HYPR_DIR.is_symlink():
        if not LAYOUT_FILE.exists():
            layout = layout_from_classic(HYPR_DIR)
            if layout:
                remember_layout(layout)
        backup = HYPR_DIR.with_name(f"hypr.aidycos-backup-{stamp()}")
        log(f"la configuración anterior pasa a {backup}")
        if not DRY_RUN:
            HYPR_DIR.rename(backup)
    log(f"clonando {HYPR_REPO} ({HYPR_REF})")
    run("git", "clone", "--branch", HYPR_REF, HYPR_REPO, str(HYPR_DIR))


def update_checkout() -> None:
    git("fetch", "--prune", "origin", HYPR_REF)
    target = f"origin/{HYPR_REF}"
    changed = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
    if changed:
        backup = HYPR_DIR.with_name(f"hypr.aidycos-cambios-{stamp()}")
        log(f"había cambios locales en archivos de hyprConfig: copia en {backup}")
        if not DRY_RUN:
            shutil.copytree(HYPR_DIR, backup, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    current = git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
    if current != HYPR_REF:
        git("checkout", "-B", HYPR_REF, target)
    git("reset", "--hard", target)


def write_excludes() -> None:
    exclude = HYPR_DIR / ".git" / "info" / "exclude"
    if DRY_RUN or not exclude.parent.is_dir():
        return
    current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    missing = [line for line in EXCLUDES if line not in current.splitlines()]
    if missing:
        with exclude.open("a", encoding="utf-8") as stream:
            stream.write("\n# AidyCOS\n" + "\n".join(missing) + "\n")


# ------------------------------------------------------------------ layer


def install(source: Path, destination: Path, mode: int) -> None:
    if DRY_RUN:
        log(f"(prueba) instalar {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    shutil.copyfile(source, temporary)
    temporary.chmod(mode)
    temporary.replace(destination)


def install_layer(polkit_agent: str) -> None:
    scripts = PACKAGING / "scripts"
    for name, mode in (("ventanas", 0o755), ("ventanas.py", 0o644), ("decoraciones.py", 0o644),
                       ("hypr_lua.py", 0o644), ("confirmar-apagar", 0o755)):
        install(scripts / name, HYPR_DIR / "scripts" / name, mode)
    for name in ("captura.sh", "camera_bubble.py"):
        install(scripts / name, LOCAL_BIN / name, 0o755)
    install(PACKAGING / "aidycos-medios", LOCAL_BIN / "aidycos-medios", 0o755)

    text = (PACKAGING / "aidycos.lua").read_text(encoding="utf-8")
    text = text.replace("@POLKIT_AGENT@", polkit_agent)
    target = HYPR_DIR / "config" / "aidycos.lua"
    if not DRY_RUN:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    # Old hyprlang ventanas rules are not read by a Lua session: drop them.
    for stale in ("config/jugoo_hyprbars_csd.conf",):
        path = HYPR_DIR / stale
        if path.is_file() and not DRY_RUN:
            path.unlink()

    sys.path.insert(0, str(PACKAGING))
    import keymap  # noqa: WPS433

    layout, variant = saved_layout()
    if not DRY_RUN:
        (HYPR_DIR / keymap.KEYMAP_NAME).write_text(keymap.render_keymap(layout, variant), encoding="utf-8")
    log(f"teclado {layout}{' ' + variant if variant else ''} (Intro del numérico = Enter)")

    # hyprConfig starts Jugoo from ~/.local/bin/jugoo; AidyCOS ships it in /usr/local/bin.
    shim = LOCAL_BIN / "jugoo"
    system_jugoo = Path("/usr/local/bin/jugoo")
    if system_jugoo.exists() and not DRY_RUN:
        if shim.is_symlink() or not shim.exists():
            if shim.is_symlink():
                shim.unlink()
            shim.parent.mkdir(parents=True, exist_ok=True)
            shim.symlink_to(system_jugoo)


def main(argv: list[str]) -> int:
    global DRY_RUN
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--polkit-agent", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    DRY_RUN = args.dry_run
    if shutil.which("git") is None:
        print("hypr: falta git", file=sys.stderr)
        return 1
    try:
        if is_hyprconfig_checkout():
            update_checkout()
        else:
            adopt_checkout()
        write_excludes()
        install_layer(args.polkit_agent)
    except subprocess.CalledProcessError as error:
        print(f"hypr: falló {' '.join(error.cmd)}\n{error.stderr}", file=sys.stderr)
        return 1
    head = git("rev-parse", "--short", "HEAD", check=False).stdout.strip() or "?"
    log(f"hyprConfig en {HYPR_DIR} ({HYPR_REF} @ {head})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
