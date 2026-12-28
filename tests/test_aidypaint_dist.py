"""Instalador y paquetes de AidyPaint para equipos sin AidyCOS."""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "packaging" / "aidypaint"


class DistTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.home = self.temp / "casa con espacio"
        self.home.mkdir()
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key not in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "PYTHONPATH")
        }
        self.env.update(HOME=str(self.home), OUT=str(self.temp / "dist"))

    def run_ok(self, *command: object, cwd: Path | None = None) -> str:
        done = subprocess.run(
            [str(part) for part in command], env=self.env, cwd=cwd, capture_output=True, text=True, timeout=60
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_tarball_installs_runs_and_uninstalls_clean(self) -> None:
        tarball = Path(self.run_ok(APP / "build-dist.sh", "--tar-only").strip())
        with tarfile.open(tarball) as archive:
            archive.extractall(self.temp, filter="data")
        source = self.temp / tarball.name.removesuffix(".tar.gz")

        mimeapps = self.home / ".config" / "mimeapps.list"
        mimeapps.parent.mkdir()
        mimeapps.write_text("[Default Applications]\nimage/png=gimp.desktop\ntext/plain=foot.desktop\n")
        self.run_ok(source / "install.sh", "--user", "--no-deps", "--default")
        self.assertIn("image/png=aidypaint-visor.desktop", mimeapps.read_text())

        # Un cairo.py en la carpeta de las fotos no debe colarse en el programa.
        photos = self.temp / "fotos"
        photos.mkdir()
        (photos / "argparse.py").write_text("raise SystemExit(9)\n")
        program = self.home / ".local/bin/aidypaint"
        self.assertIn("aidypaint 1.", self.run_ok(program, "--version", cwd=photos))
        share = self.home / ".local/share"
        for entry, mode in (("aidypaint", "ui"), ("aidypaint-visor", "ver")):
            text = (share / f"applications/{entry}.desktop").read_text(encoding="utf-8")
            self.assertIn(f"/.local/bin/aidypaint {mode} %f", text)

        self.run_ok(share / "aidypaint" / "uninstall.sh")
        self.assertEqual(mimeapps.read_text(), "[Default Applications]\ntext/plain=foot.desktop\n")
        left = [path for path in self.home.rglob("*aidypaint*")]
        self.assertEqual(left, [])

    @unittest.skipUnless(shutil.which("dpkg-deb"), "sin dpkg-deb")
    def test_deb_contents(self) -> None:
        deb = self.run_ok(APP / "build-dist.sh", "--deb-only").strip()
        names = self.run_ok("dpkg-deb", "--contents", deb)
        for name in ("/usr/bin/aidypaint", "aidypaint-visor.desktop", "aidypaint/viewer.py", "aidypaint/crop.py"):
            self.assertIn(name, names)
        self.assertNotIn("__pycache__", names)
        self.assertIn("python3-gi-cairo", self.run_ok("dpkg-deb", "--field", deb, "Depends"))


if __name__ == "__main__":
    unittest.main()
