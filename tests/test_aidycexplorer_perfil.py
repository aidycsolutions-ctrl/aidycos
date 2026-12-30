"""AidyCExplorer en el perfil: se trae de su propio repositorio, como Jugoo."""

from __future__ import annotations

import os
import platform
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _read(name: str) -> str:
    return (SCRIPTS / name).read_text(encoding="utf-8")


def _function(text: str, name: str) -> str:
    start = text.index(f"{name}() {{")
    return text[start:text.index("\n}\n", start)]


class AidyCExplorerProfileTests(unittest.TestCase):
    def test_code_is_not_embedded(self) -> None:
        self.assertFalse((ROOT / "packaging" / "aidycexplorer").exists())
        installer = _read("install-debian-profile.sh")
        self.assertNotIn("packaging/aidycexplorer", installer)

    def test_profile_installs_the_compiled_release(self) -> None:
        installer = _read("install-debian-profile.sh")
        body = _function(installer, "install_aidycexplorer")
        self.assertIn('source "${ROOT}/scripts/lib-aidycexplorer.sh"', installer)
        # La versión en Python que quedaba en /opt se retira.
        self.assertIn('sudo rm -rf "${explorer_dir}/aidycexplorer"', body)
        self.assertIn("sudo env XDG_CONFIG_HOME=/etc/xdg /usr/local/bin/aidycexplorer --set-default", body)
        self.assertIn("aidycexplorer-commit", body)
        self.assertIn("\ninstall_aidycexplorer\n", installer)

    def test_update_downloads_and_offers_new_versions(self) -> None:
        prepare = _read("preparar-actualizacion.sh")
        self.assertIn('aidycexplorer_bajar "${CACHE}/aidycexplorer"', prepare)
        updater = _read("aidycos-update")
        self.assertIn('EXPLORER_STAMP="${DATA_HOME}/aidycos/aidycexplorer-commit"', updater)
        self.assertIn("una versión nueva de AidyCExplorer", updater)
        self.assertIn('"${explorer_changed}" != 1', updater)
        self.assertIn("releases/latest", updater)

    def test_profile_ships_explorer_to_every_machine(self) -> None:
        installer = _read("install-debian-profile.sh")
        uninstaller = _read("uninstall-debian-profile.sh")
        updater = _read("aidycos-update")
        self.assertIn('FILE_MANAGER = "aidycexplorer"',
                      (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8"))
        self.assertIn("/usr/local/bin/aidycexplorer", uninstaller)
        self.assertIn("aidycexplorer.desktop", uninstaller)
        self.assertIn("clear_explorer_mime", uninstaller)
        self.assertIn('if [[ ! -f "\\${INSTALLER}" ]]; then', updater)
        self.assertNotIn('if [[ ! -x "\\${INSTALLER}" ]]; then', updater)
        for package in ("gstreamer1.0-gtk3", "gstreamer1.0-libav", "gir1.2-gstreamer-1.0"):
            self.assertIn(package, installer)

    def test_installers_bring_the_extract_programs(self) -> None:
        for name in ("install-debian-profile.sh", "lib-actualizar.sh"):
            text = _read(name)
            self.assertIn("libarchive-tools", text)
            self.assertIn("7zip", text)


class InstallTests(unittest.TestCase):
    """install_aidycexplorer de verdad, con las rutas del sistema en una carpeta temporal."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sys = self.root / "sys"
        self.binary = self.sys / "usr/local/bin/aidycexplorer"
        self.old = self.sys / "opt/aidyc/aidycexplorer/aidycexplorer/__main__.py"
        self.stamp = self.root / "home/.local/share/aidycos/aidycexplorer-commit"
        for path, text in ((self.binary, "viejo"), (self.old, "viejo"), (self.stamp, "a" * 40)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.binary.chmod(0o755)

    def release(self, version: str, program: str) -> None:
        name = f"aidycexplorer-{version}-{platform.machine()}"
        source = self.root / name
        (source / "icons").mkdir(parents=True)
        (source / "aidycexplorer").write_text(f"#!/bin/bash\n{program}\n", encoding="utf-8")
        for file in ("aidycexplorer.desktop", "aidycexplorer.png", "README.md", "icons/aidycexplorer-16.png"):
            (source / file).write_text(file, encoding="utf-8")
        folder = self.root / f"web/releases/download/v{version}"
        folder.mkdir(parents=True)
        with tarfile.open(folder / f"{name}.tar.gz", "w:gz") as tar:
            tar.add(source, arcname=name)

    def install(self, before: str = "", **extra: str) -> subprocess.CompletedProcess[str]:
        body = _function(_read("install-debian-profile.sh"), "install_aidycexplorer") + "\n}\n"
        for path in ("/opt/aidyc", "/usr/local/bin", "/usr/share", "/etc/xdg"):
            body = body.replace(path, f"{self.sys}{path}")
        script = (
            "set -euo pipefail\nPROFILE_REFRESH=0\n"
            'sudo() { "$@"; }\napt_install_missing() { :; }\nrefresh_icon_cache() { :; }\n'
            f"source '{SCRIPTS}/lib-aidycexplorer.sh'\n{body}{before}\ninstall_aidycexplorer\n"
        )
        env = {key: value for key, value in os.environ.items() if not key.startswith(("AIDYCOS_", "XDG_"))}
        env.update(HOME=str(self.root / "home"), TMPDIR=str(self.root),
                   AIDYCEXPLORER_URL=f"file://{self.root}/web", **extra)
        result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.glob("aidycos-aidycexplorer.*")), [])
        return result

    def assert_untouched(self) -> None:
        self.assertEqual(self.binary.read_text(encoding="utf-8"), "viejo")
        self.assertTrue(self.old.exists())
        self.assertEqual(self.stamp.read_text(encoding="utf-8"), "a" * 40)

    def test_replaces_the_python_version(self) -> None:
        self.release("2.0.0", 'echo "$XDG_CONFIG_HOME $*" >>"$HOME/llamadas"')
        self.install(AIDYCOS_AIDYCEXPLORER_REF="v2.0.0")
        self.assertIn("llamadas", self.binary.read_text(encoding="utf-8"))
        self.assertTrue(os.access(self.binary, os.X_OK))
        self.assertFalse(self.old.parent.exists())
        self.assertEqual(self.stamp.read_text(encoding="utf-8"), "v2.0.0\n")
        self.assertTrue((self.sys / "usr/share/icons/hicolor/16x16/apps/aidycexplorer.png").exists())
        calls = (self.root / "home/llamadas").read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls[1:], [f"{self.root}/home/.config --set-default", f"{self.sys}/etc/xdg --set-default"])

    def test_uses_what_the_download_stage_left(self) -> None:
        self.release("2.0.0", "exit 0")
        cache = self.root / "cache"
        self.install(f"AIDYCOS_AIDYCEXPLORER_REF=v2.0.0 aidycexplorer_bajar '{cache}/aidycexplorer'\nrm -r '{self.root}/web'",
                     AIDYCOS_PREPARADO=str(cache))
        self.assertEqual(self.stamp.read_text(encoding="utf-8"), "v2.0.0\n")

    def test_failed_download_keeps_the_installed_one(self) -> None:
        result = self.install(AIDYCOS_AIDYCEXPLORER_REF="v9.9.9")
        self.assertIn("se mantiene el instalado", result.stderr)
        self.assert_untouched()

    def test_program_that_does_not_start_keeps_the_installed_one(self) -> None:
        self.release("2.0.0", "exit 1")
        result = self.install(AIDYCOS_AIDYCEXPLORER_REF="v2.0.0")
        self.assertIn("no arranca en este equipo", result.stderr)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
