"""AidyCExplorer en el perfil: se trae de su propio repositorio, como Jugoo."""

from __future__ import annotations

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

    def test_profile_installs_from_its_repository(self) -> None:
        installer = _read("install-debian-profile.sh")
        body = _function(installer, "install_aidycexplorer")
        self.assertIn("AIDYCEXPLORER_REPO=https://github.com/aidycsolutions-ctrl/aidycexplorer.git", installer)
        self.assertIn('git clone --quiet --depth 1 --branch "${ref}" "${AIDYCEXPLORER_REPO}"', body)
        self.assertIn("AIDYCOS_AIDYCEXPLORER_SOURCE", body)
        self.assertIn("AIDYCOS_AIDYCEXPLORER_REF", body)
        # Sin red no se cae todo el perfil: se queda el explorador instalado.
        self.assertIn("se mantiene el instalado", body)
        self.assertIn("aidycexplorer-commit", body)
        self.assertIn('sudo rm -rf "${explorer_dir}/aidycexplorer"', body)
        self.assertIn("set_directory_handler", body)
        self.assertIn("\ninstall_aidycexplorer\n", installer)

    def test_update_downloads_and_offers_new_versions(self) -> None:
        prepare = _read("preparar-actualizacion.sh")
        self.assertIn("aidycsolutions-ctrl/aidycexplorer.git", prepare)
        self.assertIn('"${CACHE}/repos/aidycexplorer.git"', prepare)
        lib = _read("lib-actualizar.sh")
        self.assertIn('"${repos}/aidycexplorer" https://github.com/aidycsolutions-ctrl/aidycexplorer', lib)
        updater = _read("aidycos-update")
        self.assertIn('EXPLORER_STAMP="${DATA_HOME}/aidycos/aidycexplorer-commit"', updater)
        self.assertIn("una versión nueva de AidyCExplorer", updater)
        self.assertIn('"${explorer_changed}" != 1', updater)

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


if __name__ == "__main__":
    unittest.main()
