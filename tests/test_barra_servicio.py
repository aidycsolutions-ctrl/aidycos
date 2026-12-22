"""The Jugoo bar runs as jugoo-barra.service, which reopens it if it crashes."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "packaging" / "jugoo-launcher"
UNIT = ROOT / "packaging" / "systemd" / "jugoo-barra.service"
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
UNINSTALL = ROOT / "scripts" / "uninstall-debian-profile.sh"
BOOT = ROOT / "packaging" / "jugoo-overlay" / "patches" / "jugoo_aidycos_boot.py"


def unit_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "[")) and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


class UnitTests(unittest.TestCase):
    def test_restarts_on_crash_but_not_when_closed_on_purpose(self) -> None:
        unit = unit_values(UNIT)
        self.assertEqual(unit["Restart"], "on-failure")
        self.assertEqual(unit["ExecStart"], "%h/.local/bin/jugoo --en-servicio")
        self.assertEqual(unit["EnvironmentFile"], "-%t/jugoo/barra.env")
        # A bar that keeps crashing stops being reopened.
        self.assertEqual(unit["StartLimitBurst"], "5")
        self.assertEqual(unit["StartLimitIntervalSec"], "120")
        # Apps opened from the bar live in its cgroup: a restart must not close them.
        self.assertEqual(unit["KillMode"], "process")
        # Not enabled in default.target: the launcher starts it inside Hyprland.
        self.assertNotIn("WantedBy", unit)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze no instalado")
    def test_unit_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(UNIT, Path(tmp) / UNIT.name)
            result = subprocess.run(["systemd-analyze", "--user", "verify", UNIT.name], cwd=tmp,
                                    env={**os.environ, "SYSTEMD_UNIT_PATH": f"{tmp}:"},
                                    capture_output=True, text=True, timeout=60)
        output = result.stdout + result.stderr
        # Only the launcher, which is not installed in the test, may be missing.
        lines = [line for line in output.splitlines() if line.strip() and "jugoo" not in line.split(":")[-1]
                 and ".local/bin/jugoo" not in line]
        self.assertEqual(lines, [], output)

    def test_installer_copies_it_and_uninstall_removes_it(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('install -D -m 0644 "${ROOT}/packaging/systemd/jugoo-barra.service" "${bar_unit}"', text)
        self.assertNotIn("enable jugoo-barra", text)
        self.assertIn('"${config_home}/systemd/user/jugoo-barra.service"', UNINSTALL.read_text(encoding="utf-8"))


class LauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.run_dir = self.root / "run"
        self.run_dir.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        self.calls.touch()
        jugoo = self.home / ".config" / "jugoo"
        (jugoo / "shell").mkdir(parents=True)
        (jugoo / "shell" / "__main__.py").touch()
        self.unit = self.home / ".config" / "systemd" / "user" / "jugoo-barra.service"
        self.unit.parent.mkdir(parents=True)
        self.unit.touch()
        self.active = False
        self.tool("python3", f'''
if [ "$1" = - ]; then exec {shutil.which("python3")} "$@"; fi
echo "python3 $*" >>"{self.calls}"''')
        self.tool("systemctl", f'''echo "systemctl $*" >>"{self.calls}"
case "$*" in *is-active*) [ "$ACTIVE" = 1 ] ;; *start*) [ "$START_OK" = 1 ] ;; esac''')
        # A live Wayland socket and Hyprland instance for this "session".
        self.wayland = socket.socket(socket.AF_UNIX)
        self.wayland.bind(str(self.run_dir / "wayland-1"))
        self.addCleanup(self.wayland.close)
        (self.run_dir / "hypr" / "abc").mkdir(parents=True)

    def tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def run_launcher(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.run_dir),
               "WAYLAND_DISPLAY": "wayland-1", "HYPRLAND_INSTANCE_SIGNATURE": "abc", "ACTIVE": "0",
               "START_OK": "1", "INVOCATION_ID": "no-debe-pasar", "LANG": "es_CO.UTF-8", **extra}
        return subprocess.run(["sh", str(LAUNCHER), *args], env=env, capture_output=True, text=True, timeout=30)

    def log(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()

    def test_login_starts_the_service_with_the_session_environment(self) -> None:
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemctl --user start jugoo-barra.service", self.log())
        self.assertFalse(any(line.startswith("python3 ") for line in self.log()))
        env = (self.run_dir / "jugoo" / "barra.env").read_text(encoding="utf-8").splitlines()
        self.assertIn('WAYLAND_DISPLAY="wayland-1"', env)
        self.assertIn('HYPRLAND_INSTANCE_SIGNATURE="abc"', env)
        self.assertIn('LANG="es_CO.UTF-8"', env)
        self.assertFalse(any(line.startswith("INVOCATION_ID=") for line in env))

    def test_a_running_bar_is_left_alone(self) -> None:
        self.run_launcher()
        self.calls.write_text("")
        self.run_launcher(ACTIVE="1")
        self.assertFalse(any(" start " in line or "restart" in line for line in self.log()))

    def test_a_bar_from_the_previous_hyprland_is_moved_to_this_one(self) -> None:
        self.run_launcher()
        (self.run_dir / "hypr" / "nueva").mkdir()
        self.calls.write_text("")
        self.run_launcher(ACTIVE="1", HYPRLAND_INSTANCE_SIGNATURE="nueva")
        self.assertIn("systemctl --user restart jugoo-barra.service", self.log())

    def test_a_unit_that_gave_up_can_start_again(self) -> None:
        self.run_launcher()
        log = self.log()
        self.assertLess(log.index("systemctl --user reset-failed jugoo-barra.service"),
                        log.index("systemctl --user start jugoo-barra.service"))

    def test_without_the_unit_or_systemd_the_bar_starts_directly(self) -> None:
        self.unit.unlink()
        self.run_launcher()
        self.assertEqual([line for line in self.log() if line.startswith("python3")], ["python3 -m shell"])
        self.unit.touch()
        self.calls.write_text("")
        self.run_launcher(START_OK="0")
        self.assertIn("python3 -m shell", self.log())

    def test_other_arguments_never_go_through_the_service(self) -> None:
        self.run_launcher("--task-watcher")
        self.assertEqual(self.log(), ["python3 -m shell --task-watcher"])

    def test_inside_the_service_the_bar_runs_itself(self) -> None:
        result = self.run_launcher("--en-servicio")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log(), ["python3 -m shell"])

    def test_after_logout_the_service_stops_instead_of_crashing(self) -> None:
        self.wayland.close()
        (self.run_dir / "wayland-1").unlink()
        result = self.run_launcher("--en-servicio")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.log(), [])
        # Same with a Hyprland that is gone, even if the socket name came back.
        self.wayland = socket.socket(socket.AF_UNIX)
        self.wayland.bind(str(self.run_dir / "wayland-1"))
        result = self.run_launcher("--en-servicio", HYPRLAND_INSTANCE_SIGNATURE="vieja")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.log(), [])


class RelaunchTests(unittest.TestCase):
    """«Reiniciar Jugoo» exits with 75 under the service, and spawns a copy outside."""

    def run_relaunch(self, main_pid: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            systemctl = root / "bin" / "systemctl"
            systemctl.write_text(f'#!/bin/sh\n[ "{main_pid}" = self ] && echo "$PPID" || echo 0\n')
            systemctl.chmod(0o755)
            spawned = root / "spawned"
            (root / "shell").mkdir()
            (root / "shell" / "__init__.py").touch()
            (root / "shell" / "runtime_relaunch.py").write_text(
                "def relaunch_shell():\n    raise SystemExit('original')\n")
            text = BOOT.read_text(encoding="utf-8")
            helpers = text[text.index("def _main_process_of"):text.index("def _apply_workspace_strip_defaults")]
            code = (
                "import importlib.util, os, sys\nfrom pathlib import Path\n"
                f"sys.path.insert(0, {str(root)!r})\n"
                f"PATCHES = Path({str(root / 'no-patches')!r})\n"
                "BAR_UNIT = 'jugoo-barra.service'\nSUPERVISED_RELAUNCH_EXIT = 75\n"
                + helpers +
                "import subprocess\n"
                "real_popen = subprocess.Popen\n"
                "def fake_popen(args, *a, **k):\n"
                "    if args[0] != 'bash':\n"
                "        return real_popen(args, *a, **k)\n"
                f"    open({str(spawned)!r}, 'w').write(repr(args))\n"
                "subprocess.Popen = fake_popen\n"
                "_apply_quiet_relaunch()\n"
                "import shell.runtime_relaunch as r\nr.relaunch_shell()\n"
            )
            result = subprocess.run([shutil.which("python3"), "-c", code], capture_output=True, text=True,
                                    env={**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}"},
                                    timeout=30)
            result.spawned = spawned.exists()  # type: ignore[attr-defined]
            return result

    def test_under_the_service_it_exits_for_systemd(self) -> None:
        result = self.run_relaunch("self")
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertFalse(result.spawned)  # type: ignore[attr-defined]

    def test_outside_the_service_it_spawns_a_delayed_copy(self) -> None:
        result = self.run_relaunch("other")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.spawned)  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
