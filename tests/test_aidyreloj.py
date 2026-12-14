"""Reloj (aidyreloj): state logic, CLI and voice commands. No GTK, no display."""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidyreloj"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from aidyreloj import cli, core  # noqa: E402
from test_voice_commands import FAKE_FILES  # noqa: E402

OVERLAY = ROOT / "packaging" / "jugoo-overlay"

# Upstream shape: match_transcript returns a MatchResult (the clock hook builds one).
UPSTREAM_MATCH = """
    from dataclasses import dataclass
    from difflib import SequenceMatcher
    from .normalize import normalize_voice_text
    from .phrases import VoiceCommand, build_voice_catalog

    @dataclass(frozen=True, slots=True)
    class MatchResult:
        command: VoiceCommand
        phrase: str
        score: float
        transcript: str

    def match_transcript(transcript, commands=None, *, min_fuzzy=0.78):
        cleaned = normalize_voice_text(transcript)
        if not cleaned:
            return None
        catalog = commands if commands is not None else build_voice_catalog()
        best = None

        for command in catalog:
            for phrase in command.normalized_phrases:
                score = 1.0 if phrase == cleaned else SequenceMatcher(None, cleaned, phrase).ratio()
                if best is None or score > best.score:
                    best = MatchResult(command, phrase, score, cleaned)
        if best is None or best.score < min_fuzzy:
            return None
        return best
"""

# Monday 2026-12-07, 10:00 local time.
MONDAY_10 = datetime(2026, 12, 7, 10, 0).timestamp()


def at(hour: int, minute: int = 0, second: int = 0, day: int = 7) -> float:
    return datetime(2026, 12, day, hour, minute, second).timestamp()


class StopwatchTimerTests(unittest.TestCase):
    def test_stopwatch_runs_pauses_laps_and_resets(self) -> None:
        state = core.empty_state()
        core.stopwatch_start(state, 100.0)
        self.assertEqual(core.stopwatch_elapsed(state, 110.0), 10.0)
        self.assertEqual(core.stopwatch_lap(state, 112.5), "Vuelta 1")
        core.stopwatch_pause(state, 120.0)
        self.assertEqual(core.stopwatch_elapsed(state, 500.0), 20.0)
        self.assertEqual(state["stopwatch"]["laps"], [12.5])
        core.stopwatch_start(state, 600.0)
        self.assertEqual(core.stopwatch_elapsed(state, 605.0), 25.0)
        core.stopwatch_reset(state, 700.0, keep_running=True)
        self.assertEqual(core.stopwatch_elapsed(state, 703.0), 3.0)
        self.assertEqual(state["stopwatch"]["laps"], [])

    def test_timer_pause_resume_and_ring(self) -> None:
        state = core.empty_state()
        timer = core.add_timer(state, 60, 1000.0)
        core.timer_pause(timer, 1020.0)
        self.assertEqual(core.timer_remaining(timer, 5000.0), 40.0)
        core.timer_resume(timer, 2000.0)
        self.assertEqual(core.collect_due(state, 2039.0), [])
        rung = core.collect_due(state, 2040.5)
        self.assertEqual([item["title"] for item in rung], ["Temporizador de 1 minuto"])
        self.assertEqual(state["timers"], [])
        self.assertTrue(core.needs_background(state))  # still ringing

    def test_long_missed_timer_is_dropped_silently(self) -> None:
        state = core.empty_state()
        core.add_timer(state, 60, 0.0)
        self.assertEqual(core.collect_due(state, 60 + core.MISSED_GRACE_SECONDS + 1), [])
        self.assertEqual(state["timers"], [])

    def test_cancel_silences_first_then_cancels(self) -> None:
        state = core.empty_state()
        core.add_timer(state, 10, 0.0)
        core.add_timer(state, 999, 0.0, "Horno")
        core.collect_due(state, 10.0)
        self.assertEqual(core.cancel_timers(state), "Temporizador detenido")
        self.assertEqual(len(state["timers"]), 1)  # «Horno» keeps counting
        self.assertEqual(core.cancel_timers(state), "Temporizador cancelado")
        self.assertEqual(core.cancel_timers(state), "No hay temporizadores")


class AlarmTests(unittest.TestCase):
    def test_one_shot_alarm_rings_once_and_turns_off(self) -> None:
        state = core.empty_state()
        core.add_alarm(state, 10, 1)
        state["checked_at"] = at(10, 0, 30)
        self.assertEqual(core.collect_due(state, at(10, 0, 59)), [])
        rung = core.collect_due(state, at(10, 1, 0))
        self.assertEqual([item["title"] for item in rung], ["Alarma de las 10:01"])
        self.assertFalse(state["alarms"][0]["enabled"])
        self.assertEqual(core.collect_due(state, at(10, 1, 1)), [])
        self.assertFalse(core.needs_background({**state, "ringing": []}))

    def test_weekday_alarm_skips_weekend(self) -> None:
        state = core.empty_state()
        alarm = core.add_alarm(state, 7, 30, days=range(5))
        # Friday 2026-12-11 after 7:30 → next is Monday 14.
        nxt = core.next_alarm_time(alarm, at(8, 0, day=11))
        self.assertEqual((nxt.day, nxt.hour, nxt.minute), (14, 7, 30))
        state["checked_at"] = at(7, 29, 59, day=12)  # Saturday
        self.assertEqual(core.collect_due(state, at(7, 30, 1, day=12)), [])
        self.assertTrue(state["alarms"][0]["enabled"])

    def test_alarm_missed_while_off_rings_within_grace(self) -> None:
        state = core.empty_state()
        core.add_alarm(state, 7, 0)
        state["checked_at"] = at(6, 0)  # app last ran at 6:00
        self.assertEqual(len(core.collect_due(state, at(7, 5))), 1)
        state = core.empty_state()
        core.add_alarm(state, 7, 0)
        state["checked_at"] = at(6, 0)
        self.assertEqual(core.collect_due(state, at(7, 30)), [])

    def test_disable_silences_ringing_first_and_twelve_hour(self) -> None:
        state = core.empty_state()
        core.add_alarm(state, 7, 0)
        core.add_alarm(state, 19, 0)
        state["ringing"].append({"kind": "alarm", "title": "x", "since": 0.0, "alarm_id": ""})
        self.assertEqual(core.disable_alarms(state), "Alarma apagada")
        self.assertTrue(all(alarm["enabled"] for alarm in state["alarms"]))
        self.assertEqual(core.disable_alarms(state, 7, 0), "Alarma desactivada")
        self.assertEqual([a["enabled"] for a in state["alarms"]], [False, True])
        self.assertEqual(core.disable_alarms(state, 7, 0, twelve_hour=True), "Alarma desactivada")
        self.assertFalse(any(alarm["enabled"] for alarm in state["alarms"]))

    def test_snooze_turns_ringing_alarm_into_timer(self) -> None:
        state = core.empty_state()
        state["ringing"].append({"kind": "alarm", "title": "Trabajo", "since": 0.0, "alarm_id": "a"})
        self.assertEqual(core.snooze(state, 100.0), "Alarma pospuesta 5 minutos")
        self.assertEqual(state["ringing"], [])
        self.assertEqual(state["timers"][0]["ends_at"], 100.0 + core.SNOOZE_SECONDS)

    def test_ringing_stops_by_itself(self) -> None:
        state = core.empty_state()
        state["ringing"].append({"kind": "timer", "title": "x", "since": 0.0, "alarm_id": ""})
        self.assertFalse(core.expire_ringing(state, core.RING_LIMIT_SECONDS - 1))
        self.assertTrue(core.expire_ringing(state, core.RING_LIMIT_SECONDS))
        self.assertEqual(state["ringing"], [])


class StateFileTests(unittest.TestCase):
    def test_garbage_file_and_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as data:
            path = Path(data) / "reloj.json"
            path.write_text('{"timers": [{"duration": "x"}, 5], "alarms": [{"hour": 99}], "stopwatch": 3}')
            self.assertEqual(core.load_state(path), core.empty_state())
            state, message = core.update_state(lambda s: core.add_timer(s, 30, 0.0, "Té")["label"], path)
            self.assertEqual(message, "Té")
            self.assertEqual(core.load_state(path), state)

    def test_describe(self) -> None:
        self.assertEqual(core.describe_duration(5400), "1 hora y 30 minutos")
        self.assertEqual(core.describe_duration(3725), "1 hora, 2 minutos y 5 segundos")
        self.assertEqual(core.format_clock(3725.47, tenths=True), "1:02:05,4")
        self.assertEqual(core.describe_days([0, 1, 2, 3, 4]), "de lunes a viernes")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": self._tmp.name})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_durations_times_days(self) -> None:
        for text, seconds in (("300", 300), ("5m", 300), ("1h30m", 5400), ("90s", 90), ("10:00", 600), ("1,5m", 90)):
            self.assertEqual(cli.parse_duration(text), seconds, text)
        for bad in ("", "0", "abc", "1:2:3:4"):
            with self.assertRaises(ValueError):
                cli.parse_duration(bad)
        self.assertEqual(cli.parse_time("7:05"), (7, 5))
        self.assertEqual(cli.parse_time("18"), (18, 0))
        with self.assertRaises(ValueError):
            cli.parse_time("24:00")
        self.assertEqual(cli.parse_days("laborables"), [0, 1, 2, 3, 4])
        self.assertEqual(cli.parse_days("6,0"), [0, 6])

    def test_commands_that_cannot_ring_do_not_start_gtk(self) -> None:
        with mock.patch.dict(sys.modules, {"aidyreloj.app": None}):  # importing it would fail
            self.assertEqual(cli.main(["fondo"]), 0)
            self.assertEqual(cli.main(["--sin-ventana", "cronometro", "iniciar"]), 0)
            self.assertEqual(cli.main(["estado"]), 0)
        self.assertTrue(core.stopwatch_running(core.load_state()))

    def test_timer_hands_over_to_the_running_app(self) -> None:
        run = mock.Mock(return_value=0)
        with mock.patch.dict(sys.modules, {"aidyreloj.app": mock.Mock(run=run)}):
            self.assertEqual(cli.main(["temporizador", "2m", "--nombre", "Té"]), 0)
            run.assert_called_once_with(["aidyreloj", "--mostrar", "temporizador"])
            self.assertEqual(cli.main(["--sin-ventana", "alarma", "07:30", "--dias", "laborables"]), 0)
            run.assert_called_with(["aidyreloj", "--fondo"])
        state = core.load_state()
        self.assertEqual(state["timers"][0]["label"], "Té")
        self.assertEqual(state["alarms"][0]["days"], [0, 1, 2, 3, 4])

    def test_bad_input_is_an_error_not_a_crash(self) -> None:
        self.assertEqual(cli.main(["temporizador", "mucho"]), 2)


class VoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "jugoo"
        files = dict(FAKE_FILES)
        files["shell/servicios/voz/match.py"] = UPSTREAM_MATCH
        for relative, body in files.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
        spec = importlib.util.spec_from_file_location("jugoo_overlay_install_reloj", OVERLAY / "install.py")
        install = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(install)
        install.install_voice_commands(self.root)
        install.install_voice_commands(self.root)  # idempotent
        self._saved = {k: v for k, v in sys.modules.items() if k == "shell" or k.startswith("shell.")}
        for name in list(self._saved):
            del sys.modules[name]
        sys.path.insert(0, str(self.root))
        self.reloj = importlib.import_module("shell.servicios.voz.aidycos_reloj")
        self.match = importlib.import_module("shell.servicios.voz.match")
        self.comandos = importlib.import_module("shell.servicios.voz.aidycos_comandos")
        models = importlib.import_module("shell.models")
        self.apps = (models.DesktopApplication(id="firefox-esr", name="Firefox ESR", generic_name="Navegador web"),)

    def tearDown(self) -> None:
        sys.path.remove(str(self.root))
        for name in [k for k in sys.modules if k == "shell" or k.startswith("shell.")]:
            del sys.modules[name]
        sys.modules.update(self._saved)
        self._tmp.cleanup()

    def target(self, text: str, now: datetime | None = None) -> str | None:
        command = self.reloj.clock_voice_command(text, now or datetime(2026, 12, 7, 10, 0))
        return None if command is None else command.target

    def test_install_hooks_matcher_once(self) -> None:
        match = (self.root / "shell/servicios/voz/match.py").read_text(encoding="utf-8")
        self.assertEqual(match.count("clock_voice_command(cleaned)"), 1)
        self.assertTrue((self.root / "shell/servicios/voz/aidycos_reloj.py").is_file())

    def test_spoken_numbers_and_durations(self) -> None:
        duration = lambda text: self.reloj.parse_duration(text.split())  # noqa: E731
        self.assertEqual(duration("cinco minutos"), 300)
        self.assertEqual(duration("veinticinco minutos"), 1500)
        self.assertEqual(duration("treinta y cinco segundos"), 35)
        self.assertEqual(duration("hora y media"), 5400)
        self.assertEqual(duration("media hora"), 1800)
        self.assertEqual(duration("un cuarto de hora"), 900)
        self.assertEqual(duration("tres cuartos de hora"), 2700)
        self.assertEqual(duration("dos minutos y medio"), 150)
        self.assertEqual(duration("un minuto y treinta segundos"), 90)
        self.assertEqual(duration("una hora y veinte"), 4800)
        self.assertEqual(duration("ciento veinte segundos"), 120)
        self.assertEqual(duration("10 minutos"), 600)
        self.assertIsNone(duration("pon un temporizador"))

    def test_times_of_day(self) -> None:
        def when(text: str, hour: int = 10, **kwargs):
            return self.reloj.parse_time_of_day(text.split(), datetime(2026, 12, 7, hour, 0), **kwargs)

        self.assertEqual(when("a las siete y media de la manana"), (7, 30))
        self.assertEqual(when("a las ocho menos cuarto de la tarde"), (19, 45))
        self.assertEqual(when("a las siete"), (19, 0))  # at 10:00, 19:00 comes first
        self.assertEqual(when("a las siete", hour=23), (7, 0))
        self.assertEqual(when("a las siete", prefer_morning=True), (7, 0))
        self.assertEqual(when("a la una del mediodia"), (13, 0))
        self.assertEqual(when("a las doce de la noche"), (0, 0))
        self.assertEqual(when("a las 18 30"), (18, 30))
        self.assertEqual(when("a las seis cuarenta y cinco de la manana"), (6, 45))
        self.assertIsNone(when("pon una alarma"))

    def test_intents(self) -> None:
        cases = {
            "pon un temporizador de cinco minutos": "reloj:temporizador 300",
            "temporizador de hora y media": "reloj:temporizador 5400",
            "pon un temporizador para diez minutos": "reloj:temporizador 600",
            "avisame en veinte minutos": "reloj:temporizador 1200 --nombre Aviso",
            "alarma en media hora": "reloj:temporizador 1800 --nombre Alarma",
            "para el temporizador": "reloj:temporizador cancelar",
            "cancela el temporizador": "reloj:temporizador cancelar",
            "cuanto falta del temporizador": "reloj:temporizador ver",
            "inicia el cronometro": "reloj:cronometro iniciar",
            "cronometro": "reloj:cronometro iniciar",
            "pausa el cronometro": "reloj:cronometro pausar",
            "para el cronometro": "reloj:cronometro pausar",
            "reinicia el cronometro": "reloj:cronometro reiniciar",
            "pon el cronometro a cero": "reloj:cronometro cero",
            "marca una vuelta": "reloj:cronometro vuelta",
            "abre el cronometro": "reloj:cronometro ver",
            "pon una alarma a las siete y media de la manana": "reloj:alarma 07:30",
            "alarma para las ocho de la noche": "reloj:alarma 20:00",
            "despiertame a las seis": "reloj:alarma 06:00",
            "alarma de lunes a viernes a las siete de la manana": "reloj:alarma 07:00 --dias laborables",
            "pon una alarma todos los dias a las nueve de la noche": "reloj:alarma 21:00 --dias diario",
            "alarma los sabados a las diez de la manana": "reloj:alarma 10:00 --dias 5",
            "apaga la alarma": "reloj:alarma apagar",
            "para la alarma": "reloj:alarma apagar",
            "quita la alarma de las siete": "reloj:alarma apagar 19:00 --12h",
            "quita la alarma de las siete de la manana": "reloj:alarma apagar 07:00",
            "pospon la alarma": "reloj:alarma posponer",
            "muestra las alarmas": "reloj:alarma ver",
        }
        for text, expected in cases.items():
            self.assertEqual(self.target(text), expected, text)

    def test_leaves_other_commands_alone(self) -> None:
        for text in ("abre el navegador", "cierra el cronometro", "sube el volumen", "silencia", "abre reloj", ""):
            self.assertIsNone(self.target(text), text)

    def test_every_voice_target_is_a_valid_aidyreloj_command(self) -> None:
        texts = [
            "pon un temporizador de cinco minutos", "avisame en veinte minutos", "para el temporizador",
            "inicia el cronometro", "marca una vuelta", "reinicia el cronometro", "pon el cronometro a cero",
            "despiertame a las seis", "alarma de lunes a viernes a las siete de la manana",
            "alarma los sabados a las diez de la manana", "quita la alarma de las siete", "pospon la alarma",
            "muestra las alarmas", "apaga la alarma", "cuanto falta del temporizador",
        ]
        for text in texts:
            argv = self.reloj.clock_argv(self.target(text))
            args = cli.build_parser().parse_args(argv)
            cli.apply_command(args, MONDAY_10)  # raises on anything aidyreloj rejects

    def test_matcher_goes_through_the_clock_first(self) -> None:
        catalog = tuple(self.comandos.aidycos_voice_commands(self.apps))
        result = self.match.match_transcript("Pon un temporizador de cinco minutos, por favor", catalog)
        self.assertEqual((result.command.kind, result.command.target), ("system", "reloj:temporizador 300"))
        self.assertEqual(result.command.confirm, "Temporizador de 5 minutos")
        result = self.match.match_transcript("abre el navegador", catalog)
        self.assertEqual(result.command.target, "firefox-esr")

    def test_execution_launches_aidyreloj_detached(self) -> None:
        popen = mock.Mock()
        with mock.patch.object(self.reloj.shutil, "which", return_value="/usr/local/bin/aidyreloj"):
            with mock.patch.object(self.reloj.subprocess, "Popen", popen):
                self.comandos.run_system_voice_command("reloj:temporizador 300", shell=mock.Mock())
        argv = popen.call_args.args[0]
        self.assertEqual(argv, ["/usr/local/bin/aidyreloj", "temporizador", "300"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_missing_app_is_reported(self) -> None:
        with mock.patch.object(self.reloj.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "falta la app Reloj"):
                self.reloj.run_clock_command("reloj:cronometro iniciar")


class PackagingTests(unittest.TestCase):
    def test_profile_installs_autostarts_and_uninstalls(self) -> None:
        install = (ROOT / "scripts/install-debian-profile.sh").read_text(encoding="utf-8")
        self.assertIn("install_aidyreloj() {", install)
        self.assertIn("\ninstall_aidyreloj\n", install)
        self.assertIn('hl.exec_cmd("/usr/local/bin/aidyreloj fondo")', (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8"))
        uninstall = (ROOT / "scripts/uninstall-debian-profile.sh").read_text(encoding="utf-8")
        for path in ("/usr/local/bin/aidyreloj", "/opt/aidyc/aidyreloj", "aidyreloj.desktop"):
            self.assertIn(path, uninstall)

    def test_desktop_entry_and_icons(self) -> None:
        entry = (ROOT / "packaging/aidyreloj/aidyreloj.desktop").read_text(encoding="utf-8")
        self.assertIn("Exec=aidyreloj ui\n", entry)
        self.assertIn("StartupWMClass=aidyreloj\n", entry)
        for size in (16, 24, 32, 48, 64, 128, 256, 512):
            self.assertTrue((ROOT / f"packaging/aidyreloj/icons/aidyreloj-{size}.png").is_file())
        self.assertTrue(os.access(ROOT / "packaging/aidyreloj/aidyreloj-wrapper", os.X_OK))

    def test_module_manifest_loads(self) -> None:
        from aidycos.modules import load_modules

        module = load_modules(ROOT / "aidycos/modules")["aidyreloj"]
        self.assertIn("sound-theme-freedesktop", module.packages["apt"])


if __name__ == "__main__":
    unittest.main()
