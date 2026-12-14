"""AidyC session autostart setting + launcher script."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_autostart():
    path = ROOT / "scripts" / "aidycos-aidyc-autostart"
    loader = importlib.machinery.SourceFileLoader("aidycos_aidyc_autostart", str(path))
    spec = importlib.util.spec_from_loader("aidycos_aidyc_autostart", loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AidycAutostartTests(unittest.TestCase):
    def test_overlay_registers_general_setting(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            schema = root / "shell" / "settings" / "schema.py"
            schema.parent.mkdir(parents=True, exist_ok=True)
            schema.write_text(
                "SETTINGS = (\n"
                "        SettingDef(\n"
                '            key="general.language",\n'
                "        ),\n"
                "    )\n\n\n"
                "def settings_by_key():\n"
                "    return {}\n",
                encoding="utf-8",
            )
            overlay.install_aidyc_autostart(root)
            text = schema.read_text(encoding="utf-8")
            self.assertIn('key="aplicaciones.aidyc_autostart"', text)
            self.assertIn("Abrir AidyC al iniciar sesión", text)
            self.assertIn("CategoryId.GENERAL", text)
            overlay.install_aidyc_autostart(root)
            self.assertEqual(
                1,
                schema.read_text(encoding="utf-8").count(
                    'key="aplicaciones.aidyc_autostart"'
                ),
            )

    def test_autostart_reads_setting_and_launches(self) -> None:
        autostart = _load_autostart()
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            settings = home / "waybar-shell" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "values": {"aplicaciones.aidyc_autostart": True},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            launcher = home / "aidyc"
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            launcher.chmod(0o755)

            self.assertTrue(autostart.autostart_enabled(settings))
            with mock.patch.object(autostart, "resolve_launcher", return_value=launcher):
                with mock.patch.object(autostart, "aidyc_already_running", return_value=False):
                    with mock.patch.object(autostart, "launch_aidyc") as launch:
                        code = autostart.main(
                            ["--settings", str(settings), "--delay", "0"]
                        )
            self.assertEqual(0, code)
            launch.assert_called_once_with(launcher)

    def test_autostart_skips_when_disabled(self) -> None:
        autostart = _load_autostart()
        with tempfile.TemporaryDirectory() as temp:
            settings = Path(temp) / "settings.json"
            settings.write_text(
                json.dumps({"version": 1, "values": {"aplicaciones.aidyc_autostart": False}})
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.object(autostart, "launch_aidyc") as launch:
                code = autostart.main(["--settings", str(settings), "--delay", "0"])
            self.assertEqual(0, code)
            launch.assert_not_called()

    def test_profile_wires_exec_once_and_binary(self) -> None:
        installer = (ROOT / "scripts" / "install-debian-profile.sh").read_text(
            encoding="utf-8"
        )
        uninstaller = (ROOT / "scripts" / "uninstall-debian-profile.sh").read_text(
            encoding="utf-8"
        )
        overlay = (ROOT / "packaging" / "jugoo-overlay" / "install.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("install_aidyc_autostart(root)", overlay)
        self.assertIn("aidycos-aidyc-autostart", installer)
        self.assertIn(
            'hl.exec_cmd("/usr/local/bin/aidycos-aidyc-autostart")', (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        )
        self.assertIn("/usr/local/bin/aidycos-aidyc-autostart", uninstaller)


if __name__ == "__main__":
    unittest.main()
