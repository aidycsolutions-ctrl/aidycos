"""Relaunch the Jugoo shell process without racing the old layer-shell surface."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys


def _jugoo_launcher() -> str | None:
    """The launcher AidyCOS keeps in ~/.local/bin, then whatever PATH finds.

    Without ~/.local/bin in the session PATH, ``which`` found an old root copy
    in /usr/local/bin that started the bar from /opt/aidyc/jugoo, a folder the
    update deletes: the bar did not come back after an update.
    """
    bin_home = os.environ.get("XDG_BIN_HOME") or os.path.expanduser("~/.local/bin")
    own = os.path.join(bin_home, "jugoo")
    if os.access(own, os.X_OK):
        return own
    return shutil.which("jugoo")


def relaunch_argv() -> list[str]:
    """Build argv for replacing this process with a fresh Jugoo instance."""
    jugoo = _jugoo_launcher()
    if jugoo:
        return [jugoo]
    return [sys.executable, "-m", "shell", *sys.argv[1:]]


def relaunch_shell() -> None:
    """Spawn a delayed Jugoo and exit this process.

    A bare ``os.execv`` keeps the same PID and swaps the image while Hyprland
    still holds the previous GtkLayerShell exclusive zone. On cold login that
    race never happens. On ``Reiniciar Jugoo`` (especially Yurle's 2.5 GB
    machine) the new bar paints with missing fonts/icons — orange tofu for
    ⏮/⏭ and blank workspace icons. Detach, wait, then start clean.
    """
    argv = relaunch_argv()
    subprocess.Popen(
        ["bash", "-c", 'sleep 0.45; exec "$@"', "jugoo-relaunch", *argv],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    # Hard exit so the Wayland connection drops before the child starts.
    os._exit(0)
