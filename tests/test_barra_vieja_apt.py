"""The update closes a Jugoo bar that follows its own apt queries, and brings it back.

That bar launched apt-get without end (451 processes, load 401, 223 MB free)
while the installer ran apt-get. The tests use a fake /proc whose entries point
to throwaway ``sleep`` processes: the real bar of this computer is never seen.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "lib-actualizar.sh"
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
PREPARE = ROOT / "scripts" / "preparar-actualizacion.sh"

CON_ARREGLO = "def _apt_solo_consulta(argv):\n    return False\n"
SIN_ARREGLO = "def orden_apt(argv):\n    return None\n"


def vivo(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rpartition(") ")[2][:1] != "Z"


class OldBarTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.log = self.root / "log"
        self.log.touch()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        notify = self.bin / "notify-send"
        notify.write_text(f'#!/bin/sh\necho "notify $*" >>"{self.log}"\n', encoding="utf-8")
        notify.chmod(0o755)
        self.jugoo = self.root / "jugoo"
        self.paquetes(SIN_ARREGLO)

    def paquetes(self, text: str | None) -> None:
        path = self.jugoo / "shell" / "servicios" / "descargas" / "paquetes.py"
        if text is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def proceso(self, comm: str, argv: list[str], ppid: int = 1, fuente: Path | None = None) -> int:
        """A real process to kill, described by an entry of the fake /proc."""
        child = subprocess.Popen(["sleep", "300"], start_new_session=True)
        self.addCleanup(lambda: (child.kill(), child.wait()))
        entry = self.proc / str(child.pid)
        entry.mkdir()
        (entry / "comm").write_text(comm + "\n")
        (entry / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (entry / "stat").write_text(f"{child.pid} ({comm}) S {ppid} 1 1 0 -1\n")
        environ = f"PATH=/usr/bin\0AIDYCOS_JUGOO_SOURCE={fuente}\0" if fuente else "PATH=/usr/bin\0"
        (entry / "environ").write_text(environ)
        return child.pid

    def barra(self) -> dict[str, int]:
        boot = "/home/u/.local/share/aidycos/patches/jugoo_aidycos_boot.py"
        principal = self.proceso("jugoo", ["python3", boot], fuente=self.jugoo)
        return {
            "principal": principal,
            "qt": self.proceso("python3", ["/usr/bin/python3", "-m", "shell.qt"], ppid=principal),
            "consulta": self.proceso("apt-get", ["apt-get", "-s", "install", "curl"], ppid=principal),
            "fondo": self.proceso("hyprpaper", ["hyprpaper", "-c", "x.conf"], ppid=principal),
            "vigia": self.proceso("jugoo", ["python3", boot, "--task-watcher"]),
        }

    def bash(self, code: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.root),
            "AIDYCOS_PROC": str(self.proc), "AIDYCOS_PIDE_FILE": str(self.log), **extra,
        }
        # The bar is started by the test, never the real launcher.
        prelude = (
            f"set -euo pipefail\nsource '{LIB}'\n"
            f"start_jugoo_bar() {{ echo start >>'{self.log}'; }}\n"
            "jugoo_bar_back() { [[ \"${VUELVE:-1}\" == 1 ]]; }\n"
        )
        return subprocess.run(["bash", "-c", prelude + code], env=env, capture_output=True,
                              text=True, timeout=30)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_closes_the_old_bar_and_its_qt_process(self) -> None:
        pids = self.barra()
        result = self.bash("aidycos_barra_cerrar_si_vieja\necho \"cerrada=$AIDYCOS_BARRA_CERRADA\"")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cerrada=1", result.stdout)
        self.assertIn("vuelve sola", result.stdout.lower())
        for name in ("principal", "qt", "consulta"):
            self.assertFalse(vivo(pids[name]), name)
        # The task watcher does not follow apt; hyprpaper is the wallpaper.
        self.assertTrue(vivo(pids["vigia"]))
        self.assertTrue(vivo(pids["fondo"]))
        self.assertTrue(any(line.startswith("notify ") for line in self.calls()))

    def test_bar_started_with_python_m_shell_is_also_found(self) -> None:
        pid = self.proceso("python3", ["python3", "-m", "shell"], fuente=self.jugoo)
        result = self.bash("aidycos_barra_cerrar_si_vieja")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(vivo(pid))

    def test_a_bar_with_the_fix_stays_open(self) -> None:
        self.paquetes(CON_ARREGLO)
        pids = self.barra()
        result = self.bash("aidycos_barra_cerrar_si_vieja\necho \"cerrada=$AIDYCOS_BARRA_CERRADA\"")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cerrada=0", result.stdout)
        self.assertTrue(all(vivo(pid) for pid in pids.values()))
        self.assertEqual(self.calls(), [])

    def test_a_bar_older_than_the_download_ring_stays_open(self) -> None:
        self.paquetes(None)
        pids = self.barra()
        result = self.bash("aidycos_barra_cerrar_si_vieja")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(vivo(pids["principal"]))

    def test_the_bar_comes_back_when_the_update_ends(self) -> None:
        self.barra()
        result = self.bash("trap 'aidycos_barra_reabrir || true' EXIT\naidycos_barra_cerrar_si_vieja\nexit 0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count("start"), 1)

    def test_the_bar_comes_back_when_the_update_fails(self) -> None:
        self.barra()
        result = self.bash("trap 'aidycos_barra_reabrir || true' EXIT\naidycos_barra_cerrar_si_vieja\nfalse\necho no")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("no", result.stdout.split())
        self.assertEqual(self.calls().count("start"), 1)

    def test_the_bar_comes_back_when_the_update_is_killed(self) -> None:
        self.barra()
        ready = self.root / "ready"
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.root),
            "AIDYCOS_PROC": str(self.proc), "AIDYCOS_PIDE_FILE": str(self.log),
        }
        code = (
            f"set -euo pipefail\nsource '{LIB}'\n"
            f"start_jugoo_bar() {{ echo start >>'{self.log}'; }}\njugoo_bar_back() {{ return 0; }}\n"
            "trap 'aidycos_barra_reabrir || true' EXIT\n"
            "trap 'exit 143' TERM\n"
            f"aidycos_barra_cerrar_si_vieja\ntouch '{ready}'\n"
            "while true; do sleep 0.1; done\n"
        )
        runner = subprocess.Popen(["bash", "-c", code], env=env)
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 15
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists())
        runner.send_signal(signal.SIGTERM)
        self.assertEqual(runner.wait(timeout=10), 143)
        self.assertEqual(self.calls().count("start"), 1)

    def test_nothing_is_started_when_nothing_was_closed(self) -> None:
        self.paquetes(CON_ARREGLO)
        self.barra()
        result = self.bash("trap 'aidycos_barra_reabrir || true' EXIT\naidycos_barra_cerrar_si_vieja\nfalse")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("start", self.calls())

    def test_a_bar_that_does_not_come_back_asks_for_a_new_session(self) -> None:
        self.barra()
        result = self.bash("aidycos_barra_cerrar_si_vieja\ngdbus() { :; }\naidycos_barra_reabrir", VUELVE="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("start", self.calls())
        self.assertTrue(any(line.startswith("sesion\t") for line in self.calls()))
        self.assertIn("Super+Shift+J", result.stderr)

    def test_a_bar_reopened_meanwhile_is_not_duplicated(self) -> None:
        self.barra()
        result = self.bash(
            "aidycos_barra_cerrar_si_vieja\n"
            f"sleep 300 & mkdir '{self.proc}'/$!; echo jugoo >'{self.proc}'/$!/comm\n"
            f"printf 'python3\\0-m\\0shell\\0' >'{self.proc}'/$!/cmdline\n"
            "aidycos_barra_reabrir\nkill $!"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("start", self.calls())


class WiringTests(unittest.TestCase):
    def test_installer_closes_the_old_bar_before_its_first_apt_get(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        body = text[text.index("PROFILE_REFRESH=0\n"):]
        closing = body.index("\naidycos_barra_cerrar_si_vieja\n")
        self.assertLess(body.index("trap 'aidycos_barra_reabrir || true' EXIT"), closing)
        self.assertLess(body.index("trap 'exit 143' TERM"), closing)
        # The download stage closes it by itself; this one covers the rest.
        self.assertLess(body.index("scripts/preparar-actualizacion.sh"), closing)
        first_apt = min(i for i in (body.find("\nsudo apt-get"), body.find("  sudo apt-get")) if i >= 0)
        self.assertLess(closing, first_apt)
        self.assertLess(closing, body.index("\nprune_redundant_aidycos_sources\n"))

    def test_installer_reopens_after_the_jugoo_update_when_it_has_the_fix(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        restart = text.index("\nrestart_jugoo_shell\n")
        reopen = text.index("    aidycos_barra_reabrir\n", restart)
        self.assertLess(reopen, text.index("\njugoo_remove_legacy "))
        self.assertIn("aidycos_jugoo_con_arreglo", text[restart:reopen])

    def test_download_stage_closes_the_old_bar_before_apt(self) -> None:
        text = PREPARE.read_text(encoding="utf-8")
        closing = text.index("\naidycos_barra_cerrar_si_vieja\n")
        self.assertLess(closing, text.index("dpkg --audit"))
        self.assertLess(closing, text.index("apt-get -y -f install"))
        self.assertLess(closing, text.index('bash "${CACHE}/tmp/instalar.sh"'))
        trap = text.index("aidycos_barra_reabrir || true' EXIT")
        self.assertLess(trap, closing)
        self.assertIn('rm -rf "${CACHE}/tmp"', text[text.rindex("\n", 0, trap):trap])


if __name__ == "__main__":
    unittest.main()
