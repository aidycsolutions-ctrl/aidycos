"""Loop an alarm sound with pw-play/paplay while something rings. No GTK."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

SOUND_CANDIDATES = (
    Path("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/phone-incoming-call.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/complete.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/bell.oga"),
)


def find_sound() -> Path | None:
    for path in SOUND_CANDIDATES:
        if path.is_file():
            return path
    return None


def player_command(sound: Path) -> list[str] | None:
    if shutil.which("pw-play"):
        return ["pw-play", str(sound)]
    if shutil.which("paplay"):
        return ["paplay", str(sound)]
    if shutil.which("canberra-gtk-play"):
        return ["canberra-gtk-play", "-f", str(sound)]
    return None


class Ringer:
    """Call :meth:`poll` from the tick; it restarts the sound when it ends."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._command: list[str] | None = None
        self.active = False

    def start(self) -> bool:
        """Begin ringing. False when there is no player (caller should beep)."""
        if self._command is None:
            sound = find_sound()
            self._command = player_command(sound) if sound is not None else None
        self.active = True
        self.poll()
        return self._command is not None

    def poll(self) -> None:
        if not self.active or self._command is None:
            return
        if self._process is not None and self._process.poll() is None:
            return
        try:
            self._process = subprocess.Popen(
                self._command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            self._command = None

    def stop(self) -> None:
        self.active = False
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None


def notify(title: str, body: str) -> None:
    if shutil.which("notify-send") is None:
        return
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Reloj", "-i", "aidyreloj", "-u", "critical", title, body],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass
