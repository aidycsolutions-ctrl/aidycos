"""Responsiveness: `jugoo action` over D-Bus and short Hyprland animations."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "packaging" / "jugoo-launcher"
ANIMATIONS = ROOT / "packaging" / "hyprland" / "config" / "aidycos_animaciones.conf"
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"

FAKE_GDBUS = """#!/bin/sh
printf 'gdbus %s\\n' "$*" >>"$FAKE_LOG"
case "$*" in
  *org.gtk.Actions.List*)
    [ "$FAKE_GDBUS_MODE" = "down" ] && { echo "ServiceUnknown" >&2; exit 1; }
    echo "(['launcher', 'app-wheel', 'session'],)"
    ;;
  *org.gtk.Actions.Activate*)
    [ "$FAKE_GDBUS_MODE" = "activate-fails" ] && exit 1
    echo "()"
    ;;
esac
"""

FAKE_PYTHON = """#!/bin/sh
printf 'python3 %s\\n' "$*" >>"$FAKE_LOG"
"""


class JugooFastActionTest(unittest.TestCase):
    def run_launcher(self, *args: str, mode: str = "up") -> tuple[int, list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            for name, body in (("gdbus", FAKE_GDBUS), ("python3", FAKE_PYTHON)):
                tool = bin_dir / name
                tool.write_text(body, encoding="utf-8")
                tool.chmod(0o755)
            home = tmp_path / "home"
            (home / ".local" / "share" / "aidycos" / "jugoo" / "shell").mkdir(parents=True)
            log = tmp_path / "log"
            log.touch()
            env = {
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "HOME": str(home),
                "FAKE_LOG": str(log),
                "FAKE_GDBUS_MODE": mode,
            }
            result = subprocess.run(
                ["sh", str(LAUNCHER), *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            return result.returncode, log.read_text(encoding="utf-8").splitlines()

    def test_known_action_goes_over_dbus_without_python(self) -> None:
        code, calls = self.run_launcher("action", "launcher")
        self.assertEqual(code, 0)
        self.assertTrue(any("org.gtk.Actions.Activate launcher [] {}" in c for c in calls), calls)
        self.assertFalse(any(c.startswith("python3") for c in calls), calls)

    def test_unknown_action_falls_back_to_python_before_activating(self) -> None:
        code, calls = self.run_launcher("action", "restart")
        self.assertEqual(code, 0)
        self.assertFalse(any("Activate" in c for c in calls), calls)
        self.assertTrue(calls[-1].startswith("python3") and calls[-1].endswith("action restart"), calls)

    def test_shell_not_running_falls_back_to_python(self) -> None:
        code, calls = self.run_launcher("action", "launcher", mode="down")
        self.assertEqual(code, 0)
        self.assertTrue(calls[-1].endswith("action launcher"), calls)

    def test_action_list_and_other_commands_use_python(self) -> None:
        for args in (("action", "list"), ("--task-watcher",), ()):
            _code, calls = self.run_launcher(*args)
            self.assertFalse(any("gdbus" in c for c in calls), (args, calls))
            self.assertTrue(calls and calls[-1].startswith("python3"), (args, calls))

    def test_failed_activation_does_not_retry_in_python(self) -> None:
        # A retry could toggle the popup twice (open, then close).
        code, calls = self.run_launcher("action", "session", mode="activate-fails")
        self.assertEqual(code, 1)
        self.assertFalse(any(c.startswith("python3") for c in calls), calls)


class HyprlandAnimationsTest(unittest.TestCase):
    def test_animations_are_short(self) -> None:
        text = ANIMATIONS.read_text(encoding="utf-8")
        self.assertIn("animations {", text)
        speeds = {
            match.group(1): float(match.group(2))
            for match in re.finditer(
                r"^\s*animation\s*=\s*(\w+)\s*,\s*1\s*,\s*([\d.]+)", text, re.M
            )
        }
        for name in ("global", "windowsIn", "windowsOut", "layers", "workspaces"):
            self.assertIn(name, speeds)
            # 1 = 100 ms; Hyprland's default (8) is what made AidyCOS feel slow.
            self.assertLessEqual(speeds[name], 3, name)

    def test_installer_installs_and_sources_animations(self) -> None:
        installer = INSTALLER.read_text(encoding="utf-8")
        self.assertIn(
            'install -m 0644 "${ROOT}/packaging/hyprland/config/aidycos_animaciones.conf" '
            '"${HYPR_ANIMATIONS_CONF}"',
            installer,
        )
        self.assertIn(
            "HYPR_ANIMATIONS_SOURCE='source = ~/.config/hypr/config/aidycos_animaciones.conf'",
            installer,
        )


if __name__ == "__main__":
    unittest.main()
