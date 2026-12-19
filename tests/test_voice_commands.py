"""Voice commands for Jugoo Super+I: overlay wiring, catalog matching, execution."""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "packaging" / "jugoo-overlay"

# Smallest Jugoo checkout with the exact upstream anchors the overlay patches.
FAKE_FILES: dict[str, str] = {
    "shell/__init__.py": "",
    "shell/controllers/__init__.py": "",
    "shell/servicios/__init__.py": "",
    "shell/servicios/aplicaciones/__init__.py": "",
    "shell/servicios/aplicaciones/desktop.py": """
        def scan_desktop_applications():
            return ()
    """,
    "shell/servicios/voz/__init__.py": "",
    "shell/models.py": """
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class Window:
            address: str
            app_class: str
            title: str
            workspace_id: int
            application_name: str = ""
            icon: str = ""
            pid: int | None = None

        @dataclass(frozen=True)
        class DesktopApplication:
            id: str
            name: str
            icon: str = ""
            wm_class: str = ""
            generic_name: str = ""

        def windows_for_application(application, windows):
            keys = {application.id.casefold(), application.wm_class.casefold()}
            return tuple(w for w in windows if w.app_class.casefold() in keys)
    """,
    "shell/servicios/voz/normalize.py": """
        import unicodedata

        def normalize_voice_text(text):
            raw = unicodedata.normalize("NFD", text or "")
            raw = "".join(c for c in raw if unicodedata.category(c) != "Mn").casefold()
            return " ".join("".join(c if c.isalnum() else " " for c in raw).split())
    """,
    "shell/servicios/voz/phrases.py": """
        from dataclasses import dataclass
        from .normalize import normalize_voice_text

        @dataclass(frozen=True, slots=True)
        class VoiceCommand:
            id: str
            phrases: tuple
            kind: str
            target: str
            confirm: str

            @property
            def normalized_phrases(self):
                return tuple(dict.fromkeys(normalize_voice_text(p) for p in self.phrases))

        def builtin_voice_commands():
            return (
                VoiceCommand("app:firefox", ("abre el navegador",), "app", "firefox", "Abriendo"),
                VoiceCommand("app:files", ("abre archivos",), "app", "thunar", "Abriendo"),
                VoiceCommand(
                    "action:notifications", ("abre notificaciones",), "action", "notifications", "Ok"
                ),
            )

        def build_voice_catalog(*, include_user_shortcuts=True, extra=()):
            ordered: list[VoiceCommand] = list(builtin_voice_commands())
            ordered.extend(extra)
            by_id = {}
            for command in ordered:
                by_id[command.id] = command
            return tuple(by_id.values())
    """,
    "shell/servicios/voz/match.py": """
        from difflib import SequenceMatcher
        from .normalize import normalize_voice_text
        from .phrases import build_voice_catalog

        def match_transcript(transcript, commands=None):
            cleaned = normalize_voice_text(transcript)
            catalog = commands if commands is not None else build_voice_catalog()
            best = None

            for command in catalog:
                for phrase in command.normalized_phrases:
                    score = 1.0 if phrase == cleaned else SequenceMatcher(None, cleaned, phrase).ratio()
                    if best is None or score > best[0]:
                        best = (score, command)
            if best is None or best[0] < 0.78:
                return None
            return best[1]
    """,
    "shell/controllers/voice_listen.py": """
        class VoiceListenController:
            def _execute(self, kind, target):
                if kind == "action":
                    return
                raise RuntimeError(f"Tipo de comando desconocido: {kind}")
    """,
    "shell/actions.py": """
        ACTIONS = (
            ShellAction(
                "notifications",
                "Toggle notifications history panel",
                legacy_flags=("--toggle-notifications",),
            ),
        )

        def dispatch_action(name, shell):
            handlers = {
                "notifications": lambda: shell.toggle_notifications(),
            }
    """,
}

FIREFOX = {"id": "firefox-esr", "name": "Firefox ESR", "generic_name": "Navegador web"}
EXPLORER = {"id": "aidycexplorer", "name": "AidyCExplorer", "generic_name": ""}
CALC = {"id": "aidycalc", "name": "Calculadora", "generic_name": ""}
AIDYC = {"id": "aidyc", "name": "AidyC", "generic_name": ""}
CHAT = {"id": "aidychat", "name": "AidyChat", "generic_name": "Chat"}
SHIP = {"id": "aidyship", "name": "AidyShip", "generic_name": "GitHub"}


def _load_install():
    spec = importlib.util.spec_from_file_location("jugoo_overlay_install_voice", OVERLAY / "install.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VoiceCommandsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "jugoo"
        for relative, body in FAKE_FILES.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
        _load_install().install_voice_commands(self.root)
        self._saved = {k: v for k, v in sys.modules.items() if k == "shell" or k.startswith("shell.")}
        for name in list(self._saved):
            del sys.modules[name]
        sys.path.insert(0, str(self.root))
        self.models = importlib.import_module("shell.models")
        self.ac = importlib.import_module("shell.servicios.voz.aidycos_comandos")
        self.match = importlib.import_module("shell.servicios.voz.match")
        self.phrases = importlib.import_module("shell.servicios.voz.phrases")
        self.apps = tuple(
            self.models.DesktopApplication(**data) for data in (FIREFOX, EXPLORER, CALC, AIDYC, CHAT, SHIP)
        )
        self._env = mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(Path(self._tmp.name) / "cfg")})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        sys.path.remove(str(self.root))
        for name in [k for k in sys.modules if k == "shell" or k.startswith("shell.")]:
            del sys.modules[name]
        sys.modules.update(self._saved)
        self._tmp.cleanup()

    def _catalog(self):
        base = self.phrases.build_voice_catalog(include_user_shortcuts=False)
        by_id = {command.id: command for command in base}
        for command in self.ac.aidycos_voice_commands(self.apps):
            by_id[command.id] = command
        return tuple(by_id.values())

    def _hit(self, text: str):
        command = self.match.match_transcript(text, self._catalog())
        return None if command is None else (command.kind, command.target)

    # --- install wiring -------------------------------------------------------

    def test_install_patches_every_hook_once(self) -> None:
        _load_install().install_voice_commands(self.root)  # second run: no duplicates
        shell = self.root / "shell"
        self.assertTrue((shell / "servicios/voz/aidycos_comandos.py").is_file())
        phrases = (shell / "servicios/voz/phrases.py").read_text(encoding="utf-8")
        self.assertEqual(phrases.count("aidycos_voice_commands_safe()"), 1)
        match = (shell / "servicios/voz/match.py").read_text(encoding="utf-8")
        self.assertEqual(match.count("command_allowed(command, cleaned)"), 1)
        listen = (shell / "controllers/voice_listen.py").read_text(encoding="utf-8")
        self.assertEqual(listen.count('if kind == "system"'), 1)
        actions = (shell / "actions.py").read_text(encoding="utf-8")
        self.assertEqual(actions.count('"wifi",\n'), 1)
        self.assertIn('"bluetooth": lambda: shell.control_center_controller.toggle_bluetooth_panel()', actions)

    def test_missing_voice_module_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            (Path(other) / "shell").mkdir()
            _load_install().install_voice_commands(Path(other))
            self.assertFalse((Path(other) / "shell/servicios/voz/aidycos_comandos.py").exists())

    def test_overlay_controller_can_open_panels_without_toggling(self) -> None:
        text = (OVERLAY / "shell/controllers/control_center.py").read_text(encoding="utf-8")
        self.assertIn("def open_network_panel(self)", text)
        self.assertIn("def open_bluetooth_panel(self)", text)

    # --- matching -------------------------------------------------------------

    def test_open_and_close_installed_apps(self) -> None:
        self.assertEqual(self._hit("abre el navegador"), ("app", "firefox-esr"))
        self.assertEqual(self._hit("abre calculadora"), ("app", "aidycalc"))
        self.assertEqual(self._hit("abre archivos"), ("app", "aidycexplorer"))
        self.assertEqual(self._hit("cierra el navegador"), ("system", "app:close:firefox-esr"))
        self.assertEqual(self._hit("cierra calculadora"), ("system", "app:close:aidycalc"))
        self.assertEqual(self._hit("cierra la ventana"), ("system", "window:close-active"))

    def test_open_and_close_never_mix(self) -> None:
        heard_close = self.ac.command_allowed
        catalog = {command.id: command for command in self._catalog()}
        close = catalog["cerrar:firefox-esr"]
        open_ = catalog["app:firefox"]
        self.assertFalse(heard_close(close, "abre el navegador"))
        self.assertFalse(heard_close(open_, "cierra el navegador"))
        self.assertTrue(heard_close(close, "cierra el navegador"))
        self.assertTrue(heard_close(open_, "abre el navegador"))

    def test_volume_panels_and_messages(self) -> None:
        self.assertEqual(self._hit("sube el volumen"), ("system", "volume:up"))
        self.assertEqual(self._hit("silencia"), ("system", "volume:mute"))
        self.assertEqual(self._hit("quita el silencio"), ("system", "volume:unmute"))
        self.assertEqual(self._hit("volumen al cuarenta"), ("system", "volume:set:40"))
        self.assertEqual(self._hit("volumen al máximo"), ("system", "volume:set:100"))
        self.assertEqual(self._hit("muestra las redes wifi"), ("system", "panel:wifi"))
        self.assertEqual(self._hit("abre el bluetooth"), ("system", "panel:bluetooth"))
        self.assertEqual(self._hit("muestra mis mensajes"), ("action", "notifications"))

    def test_aidyc_apps_have_spanish_names(self) -> None:
        self.assertEqual(self._hit("abre el chat"), ("app", "aidychat"))
        self.assertEqual(self._hit("abre el sistema"), ("app", "aidyc"))
        self.assertEqual(self._hit("abre el publicador"), ("app", "aidyship"))
        self.assertEqual(self._hit("cierra el chat"), ("system", "app:close:aidychat"))

    def test_learned_phrases_open_their_app(self) -> None:
        self.assertIsNone(self._hit("habrá sí"))
        self.assertEqual(self.ac.save_learned_alias("¡Habrá sí!", "aidyc"), "habra si")
        self.ac.save_learned_alias("sí hay bici", "aidyc")
        self.ac.save_learned_alias("algo raro", "no-instalada")
        self.assertEqual(self._hit("habrá sí"), ("app", "aidyc"))
        self.assertEqual(self._hit("si hay bici"), ("app", "aidyc"))
        self.assertIsNone(self._hit("algo raro"))
        self.assertTrue(self.ac.forget_learned_alias("habrá sí"))
        self.assertFalse(self.ac.forget_learned_alias("habrá sí"))
        self.assertEqual(self.ac.load_learned_aliases(), {"si hay bici": "aidyc", "algo raro": "no-instalada"})

    def test_broken_alias_file_is_ignored(self) -> None:
        path = self.ac.learned_aliases_path()
        path.parent.mkdir(parents=True)
        path.write_text("{no es json", encoding="utf-8")
        self.assertEqual(self.ac.load_learned_aliases(), {})
        self.assertEqual(self._hit("abre el chat"), ("app", "aidychat"))

    # --- execution ------------------------------------------------------------

    def _runner(self, clients: list[dict] | None = None):
        calls: list[tuple[str, ...]] = []

        def run(argv):
            argv = tuple(argv)
            calls.append(argv)
            stdout = json.dumps(clients or []) if argv[:3] == ("hyprctl", "-j", "clients") else ""
            return subprocess.CompletedProcess(argv, 0, stdout, "")

        return run, calls

    def test_volume_uses_wpctl(self) -> None:
        run, calls = self._runner()
        with mock.patch.object(self.ac.shutil, "which", return_value="/usr/bin/x"):
            self.ac.set_volume("set:40", run)
        self.assertEqual(
            calls,
            [
                ("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"),
                ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.40"),
            ],
        )

    def test_volume_falls_back_to_pactl(self) -> None:
        run, calls = self._runner()
        with mock.patch.object(self.ac.shutil, "which", side_effect=lambda n: None if n == "wpctl" else "/x"):
            self.ac.set_volume("down", run)
        self.assertEqual(calls, [("pactl", "set-sink-volume", "@DEFAULT_SINK@", "-10%")])

    def test_close_application_closes_only_its_windows(self) -> None:
        clients = [
            {"address": "0x1", "class": "firefox-esr", "title": "a", "workspace": {"id": 1}},
            {"address": "0x2", "class": "aidychat", "title": "b", "workspace": {"id": 1}},
            {"address": "0x3", "class": "firefox-esr", "title": "c", "workspace": {"id": 2}},
        ]
        run, calls = self._runner(clients)
        with mock.patch.object(self.ac.shutil, "which", return_value="/usr/bin/hyprctl"):
            closed = self.ac.close_application(self.apps[0], run)
        self.assertEqual(closed, 2)
        self.assertEqual(
            calls[1:],
            [
                ("hyprctl", "dispatch", "closewindow", "address:0x1"),
                ("hyprctl", "dispatch", "closewindow", "address:0x3"),
            ],
        )

    def test_close_application_without_windows_reports_it(self) -> None:
        run, _calls = self._runner([])
        with mock.patch.object(self.ac.shutil, "which", return_value="/usr/bin/hyprctl"):
            with self.assertRaisesRegex(RuntimeError, "no tiene ventanas abiertas"):
                self.ac.close_application(self.apps[2], run)

    def test_panels_prefer_open_over_toggle(self) -> None:
        controller = mock.Mock()
        shell = mock.Mock(control_center_controller=controller)
        self.ac.run_system_voice_command("panel:wifi", shell)
        self.ac.run_system_voice_command("panel:bluetooth", shell)
        controller.open_network_panel.assert_called_once_with()
        controller.open_bluetooth_panel.assert_called_once_with()
        controller.toggle_network_panel.assert_not_called()


class VoiceSetupScriptTest(unittest.TestCase):
    def test_profile_installs_and_uninstalls_voice_scripts(self) -> None:
        install = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        uninstall = (ROOT / "scripts" / "uninstall-debian-profile.sh").read_text(encoding="utf-8")
        self.assertIn('! "${ROOT}/scripts/aidycos-voice-setup"; then', install)
        # Updates download it in their first stage, before applying anything.
        prepare = (ROOT / "scripts" / "preparar-actualizacion.sh").read_text(encoding="utf-8")
        self.assertIn('"${ROOT}/scripts/aidycos-voice-setup"', prepare)
        for name in ("aidycos-voice-setup", "aidycos-voz-aprender"):
            self.assertTrue((ROOT / "scripts" / name).stat().st_mode & 0o111, name)
            self.assertIn(f"/usr/local/bin/{name}", install)
            self.assertIn(f"/usr/local/bin/{name}", uninstall)

    def test_teach_script_compiles_and_has_help(self) -> None:
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "aidycos-voz-aprender"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--frase", done.stdout)

    def test_check_mode_reports_missing_pieces(self) -> None:
        with tempfile.TemporaryDirectory() as data:
            done = subprocess.run(
                [str(ROOT / "scripts" / "aidycos-voice-setup"), "--check"],
                env={"XDG_DATA_HOME": data, "HOME": data, "PATH": "/usr/bin:/bin"},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(done.returncode, 1)
        self.assertIn("Falta Vosk", done.stdout)
        self.assertIn("Falta el modelo", done.stdout)


if __name__ == "__main__":
    unittest.main()
