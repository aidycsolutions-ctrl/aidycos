"""AidyCPaint comes from its own GitHub repo, like Jugoo; AidyCOS keeps no copy."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
LIB = SCRIPTS / "lib-aidypaint.sh"
URL = "https://github.com/aidycsolutions-ctrl/aidypaint"
FILES = ("aidypaint/__main__.py", "aidypaint/mime.py", "aidypaint-wrapper", "aidypaint.desktop",
         "aidypaint-visor.desktop", "aidypaint.png", "README.md", "install.sh")


class AidyPaintRepoTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "github"
        for name in FILES:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(name, encoding="utf-8")
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("XDG_", "AIDYCOS_"))}
        self.env.update(
            HOME=str(self.root / "home"), GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file",
            GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
            GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.file://{self.repo}.insteadOf", GIT_CONFIG_VALUE_0=f"{URL}.git",
        )
        self.stamp = self.root / "home/.local/share/aidycos/aidypaint-commit"
        self.commit()

    def commit(self) -> None:
        subprocess.run(["bash", "-c", "git init -q -b main . && git add -A && git commit -qm x"],
                       cwd=self.repo, env=self.env, check=True)

    def fetch(self, **extra: str) -> subprocess.CompletedProcess[str]:
        code = f"set -euo pipefail; source '{LIB}'; d='{self.root}/dest'; aidypaint_descargar \"$d\"; aidypaint_sellar \"$d\""
        return subprocess.run(["bash", "-c", code], env={**self.env, **extra}, capture_output=True, text=True, timeout=30)

    def test_downloads_from_github_and_stamps_the_commit(self) -> None:
        result = self.fetch()
        self.assertEqual(result.returncode, 0, result.stderr)
        head = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], env=self.env,
                              capture_output=True, text=True, check=True).stdout
        self.assertEqual(self.stamp.read_text(encoding="utf-8"), head)

    def test_unknown_branch_falls_back_to_main(self) -> None:
        self.assertEqual(self.fetch(AIDYCOS_AIDYPAINT_REF="no-existe").returncode, 0)
        self.assertTrue((self.root / "dest/aidypaint/__main__.py").is_file())

    def test_incomplete_code_is_not_installed(self) -> None:
        (self.repo / "aidypaint-visor.desktop").unlink()
        self.commit()
        result = self.fetch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("aidypaint-visor.desktop", result.stderr)
        self.assertFalse(self.stamp.exists())

    def test_local_checkout_is_used_instead_of_github(self) -> None:
        result = self.fetch(AIDYCOS_AIDYPAINT_SOURCE=str(self.repo), GIT_ALLOW_PROTOCOL="none")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "dest/aidypaint/__main__.py").is_file())

    def clean_user_copy(self, launcher: str) -> tuple[Path, Path]:
        home = self.root / "home"
        program = home / ".local/bin/aidypaint"
        code = home / ".local/share/aidypaint/aidypaint/ui.py"
        for path, text in ((program, launcher), (code, "viejo")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        subprocess.run(["bash", "-c", f"set -euo pipefail; source '{LIB}'; aidypaint_quitar_copia_usuario"],
                       env=self.env, check=True, capture_output=True, timeout=30)
        return program, code

    def test_old_user_copy_does_not_hide_the_new_version(self) -> None:
        program, code = self.clean_user_copy('#!/bin/sh\nexec python3 -m aidypaint "$@"\n')
        self.assertFalse(program.exists())
        self.assertFalse(code.parents[1].exists())
        for name in ("install-debian-profile.sh", "actualizar-aidypaint.sh"):
            self.assertIn("  aidypaint_quitar_copia_usuario\n", (SCRIPTS / name).read_text(encoding="utf-8"))

    def test_someone_elses_program_is_kept(self) -> None:
        program, code = self.clean_user_copy("#!/bin/sh\necho otro\n")
        self.assertTrue(program.exists() and code.exists())

    def test_there_is_only_one_copy_and_updates_follow_it(self) -> None:
        self.assertFalse((ROOT / "packaging/aidypaint").exists())
        for path in SCRIPTS.iterdir():
            if path.is_file():
                self.assertNotIn("packaging/aidypaint", path.read_text(encoding="utf-8"), path.name)
        self.assertIn(f"{URL}.git", (SCRIPTS / "preparar-actualizacion.sh").read_text(encoding="utf-8"))
        self.assertIn(f'aidypaint" {URL}\n', (SCRIPTS / "lib-actualizar.sh").read_text(encoding="utf-8"))
        for name in ("install-debian-profile.sh", "actualizar-aidypaint.sh", "uninstall-debian-profile.sh"):
            self.assertIn("aidypaint-visor.desktop", (SCRIPTS / name).read_text(encoding="utf-8"))

    def offered(self, installed: str | None) -> str:
        """Message of aidycos-update when AidyCOS itself is current."""
        fake = self.root / "bin"
        fake.mkdir(exist_ok=True)
        data = self.stamp.parent
        data.mkdir(parents=True, exist_ok=True)
        (data / "github-commit").write_text("a" * 40 + "\n", encoding="utf-8")
        if installed is not None:
            self.stamp.write_text(installed + "\n", encoding="utf-8")
        body = {
            "curl": 'echo \'{"sha":"%s","commit":{"message":"m","committer":{"date":"d"}}}\'' % ("a" * 40),
            "git": '[[ "$1" == ls-remote && "$*" == *aidypaint.git* ]] && echo "%s refs/heads/main" || exit 1' % ("b" * 40),
            "notify-send": "exit 0", "systemctl": "exit 1", "pgrep": "exit 1",
        }
        for name, text in body.items():
            (fake / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
            (fake / name).chmod(0o755)
        env = {key: value for key, value in self.env.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env["PATH"] = f"{fake}:{env['PATH']}"
        done = subprocess.run(["bash", str(SCRIPTS / "aidycos-update")], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout + done.stderr

    def test_a_push_to_aidypaint_alone_is_offered(self) -> None:
        # The notification replaces the question when there is no screen.
        self.assertNotIn("está actualizado", self.offered("c" * 40))
        self.stamp.unlink()
        self.assertNotIn("está actualizado", self.offered(None))
        self.assertIn("está actualizado", self.offered("b" * 40))


if __name__ == "__main__":
    unittest.main()
