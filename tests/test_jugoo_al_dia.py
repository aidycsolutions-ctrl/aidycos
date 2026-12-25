"""aidycos-jugoo-al-dia: la barra vuelve al main de GitHub sin perder nada."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "aidycos-jugoo-al-dia"
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git no instalado")
class JugooAlDiaTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.config = self.home / ".config"
        self.data = self.home / ".local" / "share"
        self.bar = self.config / "jugoo"
        self.pending = self.data / "aidycos" / "jugoo-pendiente"
        self.pending.parent.mkdir(parents=True)
        (self.home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@t\n", encoding="utf-8")

        self.upstream = self.root / "upstream"
        (self.upstream / "shell").mkdir(parents=True)
        git(self.upstream, "init", "-q", "-b", "main")
        self.write(self.upstream, "shell/__main__.py", "v1\n")
        self.write(self.upstream, "shell/bar.py", "reloj = 'nada'\n")
        self.commit(self.upstream, "uno")
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(self.bar)], check=True,
                       env=self.env())
        # Carlos publica algo nuevo que toca la misma línea.
        self.write(self.upstream, "shell/bar.py", "reloj = 'crono de Carlos'\n")
        self.new = self.commit(self.upstream, "crono")

        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.restarts = self.root / "reinicios"
        tool = self.bin / "systemctl"
        tool.write_text(f"#!/bin/sh\necho \"$@\" >> '{self.restarts}'\n", encoding="utf-8")
        tool.chmod(0o755)
        self.pending.write_text(f"{self.new} cambios-locales {self.bar}\n", encoding="utf-8")

    def write(self, repo: Path, name: str, text: str) -> None:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, repo: Path, message: str) -> str:
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", message)
        return git(repo, "rev-parse", "HEAD")

    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "AIDYCOS_", "GIT_"))}
        env.update(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                   AIDYCOS_JUGOO_URL=str(self.upstream))
        if hasattr(self, "bin"):
            env["PATH"] = f"{self.bin}:{os.environ['PATH']}"
        return env

    def run_script(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run([str(SCRIPT), *args], env=self.env(), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=60)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def saved(self) -> list[str]:
        return git(self.bar, "branch", "--list", "guardado/*", "--format=%(refname:short)").split()

    def assert_on_new_main(self) -> None:
        self.assertEqual(git(self.bar, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(git(self.bar, "rev-parse", "HEAD"), self.new)
        self.assertEqual(git(self.bar, "status", "--porcelain"), "")
        self.assertFalse(self.pending.exists())
        self.assertIn("jugoo-barra.service", self.restarts.read_text(encoding="utf-8"))

    def test_unsaved_work_on_a_feature_branch_is_kept_in_its_own_branch(self) -> None:
        git(self.bar, "switch", "-q", "-c", "feature/reloj")
        feature = git(self.bar, "rev-parse", "HEAD")
        self.write(self.bar, "shell/bar.py", "reloj = 'AidyReloj'\n")
        self.write(self.bar, "shell/reloj.py", "nuevo = 1\n")

        self.run_script("--si")

        self.assert_on_new_main()
        self.assertEqual(git(self.bar, "rev-parse", "feature/reloj"), feature)
        [branch] = self.saved()
        self.assertEqual(git(self.bar, "show", f"{branch}:shell/bar.py"), "reloj = 'AidyReloj'")
        self.assertEqual(git(self.bar, "show", f"{branch}:shell/reloj.py"), "nuevo = 1")

    def test_main_open_in_another_clean_worktree_is_released(self) -> None:
        git(self.bar, "switch", "-q", "-c", "feature/x")
        other = self.root / "jugoo-integracion"
        git(self.bar, "worktree", "add", "-q", str(other), "main")

        self.run_script("--si")

        self.assert_on_new_main()
        self.assertEqual(git(other, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")

    def test_main_open_in_a_dirty_worktree_stops_without_touching_anything(self) -> None:
        git(self.bar, "switch", "-q", "-c", "feature/x")
        self.write(self.bar, "shell/a-medias.py", "x = 1\n")
        other = self.root / "jugoo-integracion"
        git(self.bar, "worktree", "add", "-q", str(other), "main")
        self.write(other, "shell/bar.py", "sin guardar\n")

        result = self.run_script("--si", ok=False)

        self.assertEqual(result.returncode, 1)
        self.assertEqual(git(self.bar, "symbolic-ref", "--short", "HEAD"), "feature/x")
        self.assertTrue((self.bar / "shell" / "a-medias.py").is_file())
        self.assertEqual(self.saved(), [])

    def test_own_commits_on_main_that_clash_are_kept_before_aligning(self) -> None:
        self.write(self.bar, "shell/bar.py", "reloj = 'integración local'\n")
        own = self.commit(self.bar, "propio")

        self.run_script("--si")

        self.assert_on_new_main()
        [branch] = self.saved()
        self.assertEqual(git(self.bar, "rev-parse", branch), own)

    def test_already_up_to_date_changes_nothing(self) -> None:
        git(self.bar, "pull", "-q", "--ff-only")
        result = self.run_script()
        self.assertIn("ya está al día", result.stdout)
        self.assertEqual(self.saved(), [])
        self.assertFalse(self.pending.exists())

    def test_without_a_terminal_it_asks_for_si(self) -> None:
        self.write(self.bar, "shell/a-medias.py", "x = 1\n")
        result = self.run_script(ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--si", result.stderr)
        self.assertTrue((self.bar / "shell" / "a-medias.py").is_file())
        self.assertEqual(self.saved(), [])

    def test_managed_copy_is_left_to_the_update(self) -> None:
        (self.bar / ".aidycos-managed").write_text("x\n", encoding="utf-8")
        result = self.run_script("--si")
        self.assertIn("gestiona AidyCOS", result.stdout)
        self.assertEqual(self.saved(), [])

    def test_profile_installs_it_and_the_warnings_name_it(self) -> None:
        installer = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('"${HOME}/.local/bin/aidycos-jugoo-al-dia"', installer)
        self.assertGreaterEqual(installer.count("aidycos-jugoo-al-dia"), 4)
        update = (ROOT / "scripts" / "aidycos-update").read_text(encoding="utf-8")
        self.assertEqual(update.count("aidycos-jugoo-al-dia"), 2)


if __name__ == "__main__":
    unittest.main()
