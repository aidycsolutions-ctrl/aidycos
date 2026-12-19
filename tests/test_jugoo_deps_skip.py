"""An AidyCOS update must not run Jugoo's instalar.sh (apt-get update plus the
whole package list) when nothing it installs is missing: on an 8 GB / i3 PC
that was minutes of a slow desktop for no change."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
START = '  if [[ -f "${jugoo_dir}/instalar.sh" ]]; then\n'

FAKE_INSTALAR = """#!/usr/bin/env bash
# Stand-in for Jugoo's instalar.sh: a dry run lists packages like the real one.
if [[ " $* " == *" --dry-run "* ]]; then
  printf '\\033[2m$ sudo apt-get install -y pkg-a pkg-b\\033[0m\\n'
  printf '\\033[2m$ sudo apt-get install -y pkg-c\\033[0m\\n'
  exit 0
fi
echo run >>"${RAN_FILE}"
"""


def deps_block() -> str:
    text = INSTALLER.read_text(encoding="utf-8")
    start = text.index(START)
    end = text.index("\n  fi\n", start) + len("\n  fi\n")
    return text[start:end]


class JugooDepsSkipTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.jugoo = self.base / "jugoo"
        self.jugoo.mkdir()
        self.instalar = self.jugoo / "instalar.sh"
        self.instalar.write_text(FAKE_INSTALAR, encoding="utf-8")
        self.data = self.base / "data"
        self.ran = self.base / "ran"
        self.stamp = self.data / "aidycos" / "jugoo-deps-stamp"

    def apply(self, installed: str, refresh: int = 1) -> str:
        script = (
            "set -euo pipefail\n"
            'pkg_installed() { [[ " ${INSTALLED} " == *" $1 "* ]]; }\n'
            'aidycos_shims() { mkdir -p "$1"; }\n'
            "deps() {\n"
            f'  local jugoo_dir="{self.jugoo}" data_home="{self.data}"\n'
            f"{deps_block()}"
            "}\n"
            f"PROFILE_REFRESH={refresh}\n"
            "deps\n"
        )
        env = dict(os.environ, INSTALLED=installed, RAN_FILE=str(self.ran))
        result = subprocess.run(
            ["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def runs(self) -> int:
        return len(self.ran.read_text().splitlines()) if self.ran.exists() else 0

    def test_update_with_everything_installed_skips_instalar(self) -> None:
        out = self.apply("pkg-a pkg-b pkg-c")
        self.assertIn("se omite instalar.sh", out)
        self.assertEqual(self.runs(), 0)
        self.assertTrue(self.stamp.is_file())

    def test_missing_package_runs_instalar(self) -> None:
        out = self.apply("pkg-a pkg-b")
        self.assertIn("faltan: pkg-c", out)
        self.assertEqual(self.runs(), 1)

    def test_first_install_always_runs_instalar(self) -> None:
        self.apply("pkg-a pkg-b pkg-c", refresh=0)
        self.assertEqual(self.runs(), 1)

    def test_changed_instalar_runs_once_then_skips(self) -> None:
        self.apply("pkg-a pkg-b pkg-c")
        self.instalar.write_text(FAKE_INSTALAR + "# new service\n", encoding="utf-8")
        self.assertIn("instalar.sh cambió", self.apply("pkg-a pkg-b pkg-c"))
        self.assertEqual(self.runs(), 1)
        self.apply("pkg-a pkg-b pkg-c")
        self.assertEqual(self.runs(), 1)

    def test_unreadable_dry_run_falls_back_to_instalar(self) -> None:
        self.instalar.write_text(
            '#!/usr/bin/env bash\n[[ " $* " == *" --dry-run "* ]] && exit 0\n'
            'echo run >>"${RAN_FILE}"\n',
            encoding="utf-8",
        )
        self.assertIn("no se pudo leer", self.apply("pkg-a"))
        self.assertEqual(self.runs(), 1)


if __name__ == "__main__":
    unittest.main()
