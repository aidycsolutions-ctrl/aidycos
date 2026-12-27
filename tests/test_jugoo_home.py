"""Jugoo lives in ~/.config/jugoo: old installs move there on the next update."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
LIB = ROOT / "scripts" / "lib-jugoo-home.sh"
LAUNCHER = ROOT / "packaging" / "jugoo-launcher"
UNINSTALL = ROOT / "scripts" / "uninstall-debian-profile.sh"
UPSTREAM_URL = "https://github.com/aidycsolutions-ctrl/jugoo.git"

_spec = importlib.util.spec_from_file_location("deploy_jugoo_home", ROOT / "scripts" / "deploy-jugoo.py")
assert _spec and _spec.loader
deploy_jugoo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deploy_jugoo)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git no instalado")
class JugooHomeTests(unittest.TestCase):
    """Runs the real install_jugoo with GitHub, sudo and systemctl replaced."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.config = self.home / ".config"
        self.data = self.home / ".local" / "share"
        self.dest = self.config / "jugoo"
        self.source_file = self.config / "aidycos" / "jugoo-source"
        self.legacy = self.root / "opt" / "aidyc" / "jugoo"
        self.source_file.parent.mkdir(parents=True)
        self.data.mkdir(parents=True)

        self.upstream = self.root / "upstream"
        (self.upstream / "shell").mkdir(parents=True)
        git(self.upstream, "init", "-q", "-b", "main")
        (self.upstream / "shell" / "__main__.py").write_text("print('v1')\n", encoding="utf-8")
        for name in ("bar_icons.py", "user_icon_paths.py"):
            shutil.copy(ROOT / "packaging" / "jugoo-overlay" / "shell" / name, self.upstream / "shell" / name)
        (self.upstream / ".gitignore").write_text("__pycache__/\n/notas/\nshell/assets/usuario.*\n", encoding="utf-8")
        self.commit("uno")

        self.bin = self.root / "bin"
        self.bin.mkdir()
        # System writes of install_jugoo must not reach the real machine.
        sudo = (
            "#!/bin/sh\n"
            'for arg in "$@"; do case "$arg" in /usr/*|/etc/*|/opt/*) exit 0 ;; esac; done\n'
            'exec "$@"\n'
        )
        for name, body in (("sudo", sudo), ("systemctl", "#!/bin/sh\nexit 0\n"),
                           ("update-desktop-database", "#!/bin/sh\nexit 0\n")):
            tool = self.bin / name
            tool.write_text(body, encoding="utf-8")
            tool.chmod(0o755)
        (self.home / ".gitconfig").write_text(
            f'[url "{self.upstream}"]\n\tinsteadOf = {UPSTREAM_URL}\n[user]\n\tname = t\n\temail = t@t\n',
            encoding="utf-8",
        )

    def commit(self, message: str) -> str:
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", message)
        return git(self.upstream, "rev-parse", "HEAD")

    def env(self, **extra: str) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("XDG_", "AIDYCOS_", "GIT_"))}
        env.update(HOME=str(self.home), PATH=f"{self.bin}:{os.environ['PATH']}",
                   JUGOO_LEGACY_DIR=str(self.legacy), GIT_CONFIG_NOSYSTEM="1", **extra)
        return env

    def update(self, **extra: str) -> str:
        text = INSTALLER.read_text(encoding="utf-8")
        start = text.index("install_jugoo() {")
        function = text[start:text.index("\n}\n", start) + 3]
        script = (
            f"set -euo pipefail\nROOT='{ROOT}'\nJUGOO_CHANGED=0\nrefresh_icon_cache() {{ :; }}\n"
            f"source '{LIB}'\n{function}\ninstall_jugoo\n"
            'jugoo_remove_legacy "${HOME}/.config/jugoo" 0\necho "changed=${JUGOO_CHANGED}"\n'
        )
        result = subprocess.run(["bash", "-c", script], env=self.env(**extra),
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.source_file.read_text(encoding="utf-8").strip(), str(self.dest))
        self.assertFalse(self.dest.is_symlink())
        self.assertEqual(list(self.config.glob("jugoo.aidycos-staging-*")), [])
        self.assertEqual(list(self.config.glob("jugoo.aidycos-old-*")), [])
        return result.stdout

    def make_legacy(self) -> None:
        self.legacy.parent.mkdir(parents=True)
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(self.legacy)], check=True)
        (self.legacy / ".aidycos-managed").write_text("x\n", encoding="utf-8")
        (self.legacy / "notas").mkdir()
        (self.legacy / "notas" / "a.json").write_text("{}", encoding="utf-8")
        self.source_file.write_text(f"{self.legacy}\n", encoding="utf-8")

    def test_opt_install_moves_and_keeps_updating_in_config(self) -> None:
        self.make_legacy()
        # The updater opened from the bar inherits the bar's path.
        out = self.update(AIDYCOS_JUGOO_SOURCE=str(self.legacy))
        self.assertIn("changed=1", out)
        self.assertTrue((self.dest / ".aidycos-managed").is_file())
        self.assertTrue((self.dest / "notas" / "a.json").is_file())
        self.assertFalse(self.legacy.exists())

        self.assertIn("changed=0", self.update(AIDYCOS_JUGOO_SOURCE=str(self.dest)))

        (self.dest / "notas" / "b.json").write_text("{}", encoding="utf-8")
        (self.upstream / "shell" / "__main__.py").write_text("print('v2')\n", encoding="utf-8")
        head = self.commit("dos")
        self.assertIn("changed=1", self.update())
        self.assertEqual(git(self.dest, "rev-parse", "HEAD"), head)
        self.assertTrue((self.dest / "notas" / "b.json").is_file())
        self.assertEqual(list(self.config.glob("jugoo.*")), [])

    def test_existing_config_copy_is_set_aside_not_lost(self) -> None:
        self.make_legacy()
        (self.dest / "shell").mkdir(parents=True)
        (self.dest / "shell" / "__main__.py").write_text("mío\n", encoding="utf-8")
        self.update()
        kept = self.config / "jugoo.aidycos-preserved"
        self.assertEqual((kept / "shell" / "__main__.py").read_text(encoding="utf-8"), "mío\n")
        self.assertIn("v1", (self.dest / "shell" / "__main__.py").read_text(encoding="utf-8"))

    def test_link_to_opt_is_replaced_by_a_folder(self) -> None:
        self.make_legacy()
        self.dest.symlink_to(self.legacy)
        self.update()
        self.assertTrue((self.dest / "shell" / "__main__.py").is_file())
        self.assertFalse(self.legacy.exists())

    def test_checkout_in_aidycos_data_is_moved_with_its_commits(self) -> None:
        work = self.root / "trabajo"
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(work)], check=True)
        old = self.data / "aidycos" / "jugoo"
        old.parent.mkdir(parents=True)
        git(work, "worktree", "add", "-q", "-b", "barra", str(old))
        (old / "propio.py").write_text("x = 1\n", encoding="utf-8")
        git(old, "add", ".")
        git(old, "commit", "-q", "-m", "propio")
        self.source_file.write_text(f"{old}\n", encoding="utf-8")
        state = self.data / "aidyship" / "prueba-barra.json"
        state.parent.mkdir()
        state.write_text(json.dumps({"bar": str(old), "before": "a", "after": "b"}), encoding="utf-8")
        (self.upstream / "nuevo.py").write_text("y = 1\n", encoding="utf-8")
        self.commit("dos")

        self.assertIn("changed=1", self.update(AIDYCOS_JUGOO_SOURCE=str(old)))
        self.assertTrue((self.dest / "propio.py").is_file())
        self.assertTrue((self.dest / "nuevo.py").is_file())
        # Still a worktree of the same repository: AidyShip tests branches in it.
        self.assertIn(str(self.dest), git(work, "worktree", "list"))
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["bar"], str(self.dest))
        self.assertTrue(old.is_symlink())
        self.update()
        self.assertFalse(old.is_symlink())

    def make_sibling_worktrees(self) -> tuple[Path, Path]:
        """~/.config/jugoo y otra carpeta de pruebas, worktrees del mismo repositorio."""
        work = self.root / "trabajo"
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(work)], check=True)
        git(work, "worktree", "add", "-q", "-b", "barra", str(self.dest), "main")
        sibling = self.home / "Documentos" / "jugoo-prueba"
        sibling.parent.mkdir()
        git(work, "worktree", "add", "-q", "-b", "prueba", str(sibling), "main")
        (sibling / "prueba.py").write_text("p = 1\n", encoding="utf-8")
        git(sibling, "add", ".")
        git(sibling, "commit", "-q", "-m", "prueba")
        self.source_file.write_text(f"{sibling}\n", encoding="utf-8")
        return work, sibling

    def assert_bar_follows_github(self, work: Path, sibling: Path) -> None:
        self.assertEqual(git(self.dest, "rev-parse", "HEAD"), git(self.upstream, "rev-parse", "main"))
        self.assertIn(f"worktree {self.dest}\n", git(work, "worktree", "list", "--porcelain"))
        self.assertFalse((self.data / "aidycos" / "jugoo-pendiente").exists())
        # La carpeta de desarrollo sigue en su rama y con su commit.
        self.assertEqual(git(sibling, "rev-parse", "--abbrev-ref", "HEAD"), "prueba")
        self.assertTrue((sibling / "prueba.py").is_file())

    def test_development_commit_reworked_upstream_does_not_block_the_bar(self) -> None:
        # 2026-12-26: la barra copió el commit de jugoo-crono y chocó con el main
        # de GitHub, que ya traía ese mismo trabajo retocado.
        work, sibling = self.make_sibling_worktrees()
        (self.upstream / "prueba.py").write_text("p = 2\n", encoding="utf-8")
        self.commit("prueba, retocada")
        self.update(AIDYCOS_JUGOO_SOURCE=str(sibling))
        self.assert_bar_follows_github(work, sibling)
        (self.upstream / "prueba.py").write_text("p = 3\n", encoding="utf-8")
        self.commit("otra")
        self.update()
        self.assert_bar_follows_github(work, sibling)

    def test_clean_main_in_config_is_kept_when_leaving_a_development_folder(self) -> None:
        work, sibling = self.make_sibling_worktrees()
        git(work, "switch", "-q", "--detach")
        git(self.dest, "switch", "-q", "main")
        (sibling / "notas").mkdir()
        (sibling / "notas" / "a.json").write_text("{}", encoding="utf-8")
        (self.upstream / "nuevo.py").write_text("y = 1\n", encoding="utf-8")
        self.commit("dos")
        self.update(AIDYCOS_JUGOO_SOURCE=str(sibling))
        self.assert_bar_follows_github(work, sibling)
        self.assertEqual(git(self.dest, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertTrue((self.dest / "notas" / "a.json").is_file())
        self.assertEqual(list(self.config.glob("jugoo.*")), [])

    def test_bar_in_a_sibling_worktree_takes_over_config(self) -> None:
        work, sibling = self.make_sibling_worktrees()
        self.update(AIDYCOS_JUGOO_SOURCE=str(sibling))
        self.assert_bar_follows_github(work, sibling)
        kept = self.config / "jugoo.aidycos-preserved"
        listed = git(work, "worktree", "list", "--porcelain")
        # La copia apartada sigue siendo un worktree válido, en su nueva ruta.
        self.assertIn(f"worktree {kept}\n", listed + "\n")
        self.assertEqual(git(kept, "rev-parse", "--abbrev-ref", "HEAD"), "barra")
        self.assertNotIn("prunable", listed)

    def test_update_recovers_from_an_earlier_failed_set_aside(self) -> None:
        work, sibling = self.make_sibling_worktrees()
        # Así lo dejaba la versión anterior: apartado a mano y aún registrado.
        kept = self.config / "jugoo.aidycos-preserved"
        self.dest.rename(kept)
        self.update(AIDYCOS_JUGOO_SOURCE=str(sibling))
        self.assert_bar_follows_github(work, sibling)
        self.assertEqual(git(kept, "rev-parse", "--abbrev-ref", "HEAD"), "barra")
        self.assertNotIn("prunable", git(work, "worktree", "list", "--porcelain"))

    def test_development_checkout_elsewhere_is_left_alone(self) -> None:
        dev = self.home / "Documentos" / "jugoo"
        dev.parent.mkdir()
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(dev)], check=True)
        (dev / "a-medias.py").write_text("z = 1\n", encoding="utf-8")
        (dev / "notas").mkdir()
        (dev / "notas" / "a.json").write_text("{}", encoding="utf-8")
        self.source_file.write_text(f"{dev}\n", encoding="utf-8")
        self.update(AIDYCOS_JUGOO_SOURCE=str(dev))
        self.assertTrue((dev / "a-medias.py").is_file())
        self.assertFalse((self.dest / "a-medias.py").exists())
        self.assertTrue((self.dest / ".aidycos-managed").is_file())
        self.assertTrue((self.dest / "notas" / "a.json").is_file())

    def test_merging_github_into_the_users_checkout_restarts_the_bar(self) -> None:
        # 2026-12-27: la fusión traía Jugoo nuevo y la barra seguía con el viejo.
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(self.dest)], check=True)
        (self.dest / "propio.py").write_text("x = 1\n", encoding="utf-8")
        git(self.dest, "add", ".")
        git(self.dest, "commit", "-q", "-m", "propio")
        self.source_file.write_text(f"{self.dest}\n", encoding="utf-8")
        (self.upstream / "nuevo.py").write_text("y = 1\n", encoding="utf-8")
        self.commit("dos")
        self.assertIn("changed=1", self.update())
        self.assertTrue((self.dest / "nuevo.py").is_file())
        self.assertTrue((self.dest / "propio.py").is_file())
        # Sin nada nuevo, o si no se pudo fusionar, la barra no se reinicia.
        self.assertIn("changed=0", self.update())
        (self.upstream / "propio.py").write_text("x = 2\n", encoding="utf-8")
        self.commit("choca")
        self.assertIn("changed=0", self.update())
        self.assertTrue((self.data / "aidycos" / "jugoo-pendiente").is_file())

    def test_new_machine_installs_in_config(self) -> None:
        self.update()
        self.assertTrue((self.dest / "shell" / "__main__.py").is_file())

    def test_local_edits_survive_the_next_update(self) -> None:
        self.update()
        (self.dest / "shell" / "__main__.py").write_text("editado\n", encoding="utf-8")
        (self.upstream / "nuevo.py").write_text("y = 1\n", encoding="utf-8")
        self.commit("dos")
        self.update()
        kept = list(self.config.glob("jugoo.aidycos-cambios-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0] / "shell" / "__main__.py").read_text(encoding="utf-8"), "editado\n")

    def test_legacy_copy_stays_while_a_bar_runs_from_it(self) -> None:
        self.make_legacy()
        self.update_dest_only()
        bar = subprocess.Popen(
            ["python3", "-c", "import ctypes,sys; ctypes.CDLL(None).prctl(15, b'jugoo', 0, 0, 0);"
                              "print('ok', flush=True); sys.stdin.read()"],
            cwd=self.legacy, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            assert bar.stdout and bar.stdin
            bar.stdout.readline()
            self.remove_legacy()
            self.assertTrue(self.legacy.is_dir())
        finally:
            bar.communicate("")
        self.remove_legacy()
        self.assertFalse(self.legacy.exists())

    def update_dest_only(self) -> None:
        deploy_jugoo.deploy(self.upstream, self.dest)

    def remove_legacy(self) -> None:
        subprocess.run(["bash", "-c", f"set -euo pipefail; source '{LIB}'; jugoo_remove_legacy '{self.dest}' 0"],
                       env=self.env(), check=True, capture_output=True, timeout=30)

    def test_launcher_prefers_the_file_over_the_inherited_path(self) -> None:
        self.make_legacy()
        self.update_dest_only()
        self.source_file.write_text(f"{self.dest}\n", encoding="utf-8")
        python = self.bin / "python3"
        python.write_text('#!/bin/sh\necho "$AIDYCOS_JUGOO_SOURCE|$PWD"\n', encoding="utf-8")
        python.chmod(0o755)
        result = subprocess.run(["sh", str(LAUNCHER)], env=self.env(AIDYCOS_JUGOO_SOURCE=str(self.legacy)),
                                capture_output=True, text=True, check=True, timeout=10)
        self.assertEqual(result.stdout.strip(), f"{self.dest}|{self.dest}")

    def test_legacy_is_removed_after_the_bar_restarts(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertLess(text.index("\nrestart_jugoo_shell\n"), text.index("\njugoo_remove_legacy "))


class UninstallUserJugooTests(unittest.TestCase):
    def run_function(self, sysroot: Path) -> None:
        text = UNINSTALL.read_text(encoding="utf-8")
        helpers = text[text.index("sys() {"):text.index("oldest_backup() {")]
        remove = text[text.index("remove_path() {"):]
        remove = remove[:remove.index("\n}\n") + 3]
        start = text.index("restore_or_remove_user_jugoo() {")
        function = text[start:text.index("\n}\n", start) + 3]
        subprocess.run(
            ["bash", "-c", f"set -euo pipefail\nSYSROOT='{sysroot}'\nDRY_RUN=0\n{helpers}\n{remove}\n"
                           f"{function}\nrestore_or_remove_user_jugoo\n"],
            check=True, capture_output=True, text=True)

    def test_only_the_managed_copy_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "home/testuser/.config"
            (config / "jugoo").mkdir(parents=True)
            self.run_function(Path(temp))
            self.assertTrue((config / "jugoo").is_dir())

            (config / "jugoo" / ".aidycos-managed").touch()
            (config / "jugoo.aidycos-preserved").mkdir()
            (config / "jugoo.aidycos-preserved" / "mio").touch()
            self.run_function(Path(temp))
            self.assertTrue((config / "jugoo" / "mio").is_file())
            self.assertFalse((config / "jugoo.aidycos-preserved").exists())

    @unittest.skipUnless(shutil.which("git"), "git no instalado")
    def test_own_commits_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "home/testuser/.config"
            source = Path(temp) / "source"
            (source / "shell").mkdir(parents=True)
            (source / "shell" / "__main__.py").touch()
            git(source, "init", "-q", "-b", "main")
            git(source, "add", ".")
            git(source, "commit", "-q", "-m", "uno")
            dest = config / "jugoo"
            deploy_jugoo.deploy(source, dest)
            (dest / "propio.py").touch()
            git(dest, "add", "propio.py")
            git(dest, "commit", "-q", "-m", "propio")
            self.run_function(Path(temp))
            self.assertFalse(dest.exists())
            self.assertEqual(len(list(config.glob("jugoo.aidycos-cambios-*/propio.py"))), 1)

            deploy_jugoo.deploy(source, dest)
            self.run_function(Path(temp))
            self.assertFalse(dest.exists())
            self.assertEqual(len(list(config.glob("jugoo.aidycos-cambios-*"))), 1)


if __name__ == "__main__":
    unittest.main()
