"""aidycsound: sonido al iniciar sesión (script, instalador y Configuraciones)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    path = ROOT / "scripts" / "aidycos-login-sound"
    loader = importlib.machinery.SourceFileLoader("aidycos_login_sound", str(path))
    spec = importlib.util.spec_from_loader("aidycos_login_sound", loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings(path: Path, values: dict) -> Path:
    path.write_text(json.dumps({"version": 1, "values": values}) + "\n", encoding="utf-8")
    return path


class LoginSoundTests(unittest.TestCase):
    def test_repo_ships_exactly_one_aidycsound(self) -> None:
        script = _load_script()
        sounds = [
            p for p in (ROOT / "packaging" / "sounds").glob("aidycsound.*")
            if p.suffix in script.SOUND_EXTENSIONS
        ]
        self.assertEqual(1, len(sounds), sounds)
        self.assertGreater(sounds[0].stat().st_size, 0)

    def test_enabled_by_default(self) -> None:
        script = _load_script()
        with tempfile.TemporaryDirectory() as temp:
            missing = Path(temp) / "settings.json"
            self.assertTrue(script.sound_enabled(missing))
            self.assertTrue(script.sound_enabled(_settings(missing, {})))
            self.assertFalse(
                script.sound_enabled(_settings(missing, {script.SETTING_KEY: False}))
            )

    def test_find_sound_accepts_any_supported_extension(self) -> None:
        script = _load_script()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self.assertIsNone(script.find_sound(folder))
            (folder / "aidycsound.mp3").write_bytes(b"x")
            self.assertEqual(folder / "aidycsound.mp3", script.find_sound(folder))

    def test_main_plays_once_when_enabled(self) -> None:
        script = _load_script()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            sound = folder / "aidycsound.wav"
            sound.write_bytes(b"x")
            settings = _settings(folder / "settings.json", {})
            with mock.patch.object(script, "player_command", return_value=["true"]):
                with mock.patch.object(script, "play", return_value=True) as play:
                    code = script.main(
                        ["--settings", str(settings), "--sound-dir", str(folder), "--delay", "0"]
                    )
            self.assertEqual(0, code)
            play.assert_called_once_with(["true"])

    def test_main_skips_when_disabled(self) -> None:
        script = _load_script()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "aidycsound.wav").write_bytes(b"x")
            settings = _settings(folder / "settings.json", {script.SETTING_KEY: False})
            with mock.patch.object(script, "play") as play:
                code = script.main(
                    ["--settings", str(settings), "--sound-dir", str(folder), "--delay", "0"]
                )
            self.assertEqual(0, code)
            play.assert_not_called()

    def test_overlay_registers_setting_once(self) -> None:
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
            overlay.install_login_sound(root)
            overlay.install_login_sound(root)
            text = schema.read_text(encoding="utf-8")
            self.assertEqual(1, text.count('key="general.sonido_inicio_sesion"'))
            self.assertIn("Sonido al iniciar sesión", text)
            self.assertIn("default=True", text)

    def test_profile_wires_exec_once_sound_and_uninstall(self) -> None:
        installer = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        uninstaller = (ROOT / "scripts" / "uninstall-debian-profile.sh").read_text(encoding="utf-8")
        overlay = (ROOT / "packaging" / "jugoo-overlay" / "install.py").read_text(encoding="utf-8")
        self.assertIn("install_login_sound(root)", overlay)
        self.assertIn("/usr/local/bin/aidycos-login-sound", installer)
        self.assertIn("/usr/share/sounds/aidycos/aidycsound.", installer)
        # Jugoo (fork) plays /usr/share/sounds/aidycos/aidycsound.* once per
        # session; Hyprland must not start a second player.
        self.assertNotIn("aidycos-login-sound", (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8"))
        self.assertIn("/usr/local/bin/aidycos-login-sound", uninstaller)
        self.assertIn("/usr/share/sounds/aidycos", uninstaller)


if __name__ == "__main__":
    unittest.main()
