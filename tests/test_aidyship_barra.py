"""AidyShip: «Probar en la barra» y favoritos guardados por enlace (sin GTK)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidyship"))

from aidyship import barra  # noqa: E402
from aidyship.config import ShipConfig, load_config, remove_favorite  # noqa: E402
from aidyship.paths import config_path  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


class _Env(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        patcher = mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(self.root / "config"),
                "XDG_DATA_HOME": str(self.root / "data"),
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@t",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)


class ProbarEnBarraTest(_Env):
    def setUp(self) -> None:
        super().setUp()
        self.work = self.root / "work"
        self.work.mkdir()
        _git(self.work, "init", "-q", "-b", "main")
        (self.work / "shell").mkdir()
        (self.work / "shell" / "__main__.py").write_text("print('jugoo')\n")
        (self.work / "a.txt").write_text("base\n")
        _git(self.work, "add", ".")
        _git(self.work, "commit", "-qm", "base")
        _git(self.work, "checkout", "-qb", "feature/x")
        self.bar = self.root / "bar"
        _git(self.work, "worktree", "add", "-q", "-b", "barra", str(self.bar), "main")
        source = self.root / "config" / "aidycos" / "jugoo-source"
        source.parent.mkdir(parents=True)
        source.write_text(f"{self.bar}\n")
        restart = mock.patch.object(barra, "restart_bar", return_value=True)
        self.restart = restart.start()
        self.addCleanup(restart.stop)

    def _commit_work(self, text: str) -> None:
        (self.work / "a.txt").write_text(text)
        _git(self.work, "commit", "-qam", text.strip())

    def test_only_the_work_checkout_gets_the_button(self) -> None:
        self.assertEqual(barra.bar_for(self.work), self.bar)
        self.assertIsNone(barra.bar_for(self.bar))
        other = self.root / "other"
        other.mkdir()
        _git(other, "init", "-q")
        self.assertIsNone(barra.bar_for(other))

    def test_merges_commits_restarts_and_undoes(self) -> None:
        before = _git(self.bar, "rev-parse", "HEAD")
        self._commit_work("nuevo\n")
        ok, detail = barra.probar_en_barra(self.work)
        self.assertTrue(ok, detail)
        self.assertEqual((self.bar / "a.txt").read_text(), "nuevo\n")
        self.restart.assert_called()
        # The work branch is untouched.
        self.assertEqual(_git(self.work, "rev-parse", "--abbrev-ref", "HEAD"), "feature/x")

        # A second test keeps the original «before».
        self._commit_work("otra\n")
        ok, detail = barra.probar_en_barra(self.work)
        self.assertTrue(ok, detail)
        self.assertEqual(barra.load_prueba().before, before)

        ok, detail = barra.quitar_prueba()
        self.assertTrue(ok, detail)
        self.assertEqual(_git(self.bar, "rev-parse", "HEAD"), before)
        self.assertEqual((self.bar / "a.txt").read_text(), "base\n")
        self.assertIsNone(barra.load_prueba())

    def test_uncommitted_work_is_refused(self) -> None:
        (self.work / "a.txt").write_text("sin commit\n")
        ok, detail = barra.probar_en_barra(self.work)
        self.assertFalse(ok)
        self.assertIn("commit", detail)
        self.assertEqual((self.bar / "a.txt").read_text(), "base\n")

    def test_conflict_leaves_bar_untouched(self) -> None:
        (self.bar / "a.txt").write_text("barra\n")
        _git(self.bar, "commit", "-qam", "barra")
        bar_head = _git(self.bar, "rev-parse", "HEAD")
        self._commit_work("trabajo\n")
        ok, _detail = barra.probar_en_barra(self.work)
        self.assertFalse(ok)
        self.assertEqual(_git(self.bar, "rev-parse", "HEAD"), bar_head)
        self.assertEqual(_git(self.bar, "status", "--porcelain"), "")
        self.assertIsNone(barra.load_prueba())

    def test_undo_refuses_after_bar_moved_on(self) -> None:
        self._commit_work("nuevo\n")
        self.assertTrue(barra.probar_en_barra(self.work)[0])
        (self.bar / "b.txt").write_text("update\n")
        _git(self.bar, "add", "b.txt")
        _git(self.bar, "commit", "-qm", "actualización")
        head = _git(self.bar, "rev-parse", "HEAD")
        ok, _detail = barra.quitar_prueba()
        self.assertFalse(ok)
        self.assertEqual(_git(self.bar, "rev-parse", "HEAD"), head)


class FavoritoPorEnlaceTest(_Env):
    def test_symlinked_favorite_collapses_and_can_be_removed(self) -> None:
        real = self.root / "AidyCOS"
        real.mkdir()
        link = self.root / "outputs" / "AidyCOS"
        link.parent.mkdir()
        link.symlink_to(real)
        path = config_path()
        path.write_text(
            json.dumps({"favorites": [str(real), str(link)], "last_repo": str(link)}),
            encoding="utf-8",
        )
        cfg = load_config()
        self.assertEqual(cfg.favorites, [str(real.resolve())])
        self.assertEqual(cfg.last_repo, str(real.resolve()))

        cfg = ShipConfig(favorites=[str(link)])
        cfg = remove_favorite(cfg, str(link))
        self.assertEqual(cfg.favorites, [])


if __name__ == "__main__":
    unittest.main()
