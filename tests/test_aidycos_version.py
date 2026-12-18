"""AidyCOS version in Configuración and an update that survives Jugoo conflicts."""

from __future__ import annotations

import ast
import json
import os
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
UPDATER = ROOT / "scripts" / "aidycos-update"
BOOT = ROOT / "packaging" / "jugoo-overlay" / "patches" / "jugoo_aidycos_boot.py"

_VERSION_NAMES = {
    "_MONTHS",
    "_read_json",
    "_first_word",
    "_short_date",
    "_jugoo_revision",
    "aidycos_version_rows",
}


def load_version_rows(data_dir: Path, jugoo_dir: Path):
    """Pull only the version helpers out of the boot patch (the module itself
    starts Jugoo when imported)."""
    tree = ast.parse(BOOT.read_text(encoding="utf-8"))
    body = []
    for node in tree.body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign):
            name = next((t.id for t in node.targets if isinstance(t, ast.Name)), None)
        if name in _VERSION_NAMES:
            body.append(node)
    module = ast.Module(body=body, type_ignores=[])
    namespace = {"Path": Path, "os": os, "AIDYCOS_DATA": data_dir, "JUGOO_DIR": jugoo_dir}
    exec(compile(module, str(BOOT), "exec"), namespace)
    return namespace["aidycos_version_rows"]


class VersionRowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.data = base / "aidycos"
        self.data.mkdir()
        self.jugoo = base / "jugoo"  # not a git repo: falls back to the stamp
        self.jugoo.mkdir()
        self.rows = load_version_rows(self.data, self.jugoo)

    def write(self, name: str, value: object) -> None:
        text = json.dumps(value) if isinstance(value, dict) else str(value)
        (self.data / name).write_text(text, encoding="utf-8")

    def as_dict(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self.rows()}

    def test_current_install_says_actualizado(self) -> None:
        sha = "a" * 40
        self.write("version.json", {"commit": sha, "date": "2026-12-17T18:15:43-05:00"})
        self.write("update-state.json", {"latest": sha})
        self.write("jugoo-deploy-stamp", "b" * 40 + " overlay\n")
        rows = self.as_dict()
        self.assertTrue(rows["AidyCOS"].startswith("aaaaaaa"))
        self.assertIn("dic", rows["AidyCOS"])
        self.assertEqual(rows["Estado"], "Actualizado")
        self.assertEqual(rows["Jugoo"], "bbbbbbb")

    def test_newer_commit_on_github_is_shown(self) -> None:
        self.write("version.json", {"commit": "a" * 40})
        self.write("update-state.json", {"latest": "c" * 40})
        self.assertEqual(self.as_dict()["Estado"], "Nueva: ccccccc")

    def test_falls_back_to_marker_and_unchecked_state(self) -> None:
        self.write("github-commit", "d" * 40 + "\n")
        rows = self.as_dict()
        self.assertEqual(rows["AidyCOS"], "ddddddd")
        self.assertEqual(rows["Estado"], "Sin comprobar")

    def test_unmerged_jugoo_is_flagged(self) -> None:
        self.write("version.json", {"commit": "a" * 40})
        self.write("jugoo-deploy-stamp", "b" * 40 + " overlay\n")
        self.write("jugoo-pendiente", "e" * 40 + " conflictos /home/x/jugoo\n")
        self.assertEqual(self.as_dict()["Jugoo"], "bbbbbbb · pendiente")

    def test_boot_wraps_serializer_before_controller_import(self) -> None:
        text = BOOT.read_text(encoding="utf-8")
        self.assertIn("import shell.qt.bridge.serialize as serialize", text)
        self.assertIn("serialize.serialize_user_profile = serialize_user_profile", text)
        self.assertLess(text.index("_apply_version_in_settings()\nexcept"),
                        text.index('runpy.run_module("shell"'))


class UpdateSurvivesJugooConflictTests(unittest.TestCase):
    def jugoo_block(self) -> str:
        text = INSTALLER.read_text(encoding="utf-8")
        start = text.index("install_jugoo() {")
        return text[start:text.index("  # Same upstream commit and same overlay", start)]

    def test_conflicting_checkout_does_not_abort_the_profile(self) -> None:
        block = self.jugoo_block()
        # Under set -e a "return 1" here stopped the whole profile and the
        # marker was never written, so Super+Shift+U kept failing.
        self.assertNotIn("return 1", block)
        self.assertIn('pending_reason="conflictos"', block)
        self.assertIn('pending_reason="cambios-locales"', block)
        self.assertIn("merge --abort", block)
        self.assertIn('>"${jugoo_pending_file}"', block)

    def test_installer_records_installed_version(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("record_installed_version", text)
        self.assertIn('"${data_dir}/version.json"', text)
        self.assertIn("AIDYCOS_UPDATE_COMMIT", text)

    def test_updater_passes_commit_and_skips_known_pending_jugoo(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn('AIDYCOS_UPDATE_COMMIT="\\${LATEST}"', text)
        self.assertIn('UPDATE_STATE="${DATA_HOME}/aidycos/update-state.json"', text)
        self.assertIn('JUGOO_PENDING="${DATA_HOME}/aidycos/jugoo-pendiente"', text)
        self.assertIn('"${jugoo_latest}" == "${jugoo_pending}"', text)
        # The state must be saved before the "up to date" early exit.
        self.assertLess(text.index('"${UPDATE_STATE}"'), text.index("AidyCOS está actualizado"))

    def test_slow_download_is_not_cut_at_three_minutes(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertNotIn("--max-time 180 ", text)
        self.assertIn("--speed-limit 1024 --speed-time 60", text)


if __name__ == "__main__":
    unittest.main()
