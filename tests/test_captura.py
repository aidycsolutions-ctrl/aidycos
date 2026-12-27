"""Captura y grabación de pantalla: selección, orden de grabación e instalación."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "packaging" / "hyprland" / "scripts"


def _load():
    spec = importlib.util.spec_from_file_location("aidycos_captura", SCRIPTS / "captura.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # lo necesita dataclass
    spec.loader.exec_module(module)
    return module


c = _load()
SCREEN = c.Rect(0, 0, 1920, 1080)


class SelectionTests(unittest.TestCase):
    def test_monitor_uses_logical_size(self):
        data = [{"name": "A", "x": 0, "y": 0, "width": 2880, "height": 1800, "scale": 1.5, "transform": 1,
                 "focused": True, "activeWorkspace": {"id": 3}, "specialWorkspace": {"id": 0}},
                {"name": "B", "x": 0, "y": 0, "width": 1, "height": 1, "disabled": True}]
        self.assertEqual(c.parse_monitors(data), [c.Monitor("A", c.Rect(0, 0, 1200, 1920), True, (3,))])

    def test_windows_only_visible_and_topmost_first(self):
        def win(x, space, focus, floating=False, hidden=False):
            return {"at": [x, 0], "size": [100, 100], "workspace": {"id": space}, "focusHistoryID": focus,
                    "floating": floating, "hidden": hidden, "mapped": True}
        monitor = c.Monitor("A", c.Rect(1000, 0, 800, 600), True, (1,))
        clients = [win(1000, 1, 0), win(1100, 1, 5, floating=True), win(1200, 2, 1), win(1300, 1, 2, hidden=True)]
        self.assertEqual([r.x for r in c.visible_windows(clients, monitor)], [100, 0])

    def test_drag_in_any_direction_stays_on_screen(self):
        self.assertEqual(c.drag_rect(300, 200, -50, 100, SCREEN), c.Rect(0, 100, 300, 100))

    def test_video_rect_is_even_and_fits(self):
        self.assertEqual(c.video_rect(c.Rect(1915, 1075, 5, 5), SCREEN), c.Rect(1856, 1016, 64, 64))
        self.assertEqual(c.video_rect(c.Rect(10, 10, 301, 201), SCREEN), c.Rect(10, 10, 300, 200))


class RecordingTests(unittest.TestCase):
    monitor = c.Monitor("HDMI-A-1", c.Rect(1920, 0, 1920, 1080))

    def test_full_screen_always_names_the_output(self):
        cmd = c.record_command(Path("/x.mp4"), self.monitor, None, "", "")
        self.assertEqual(cmd[cmd.index("-o") + 1], "HDMI-A-1")
        self.assertIn("libx264", cmd)
        self.assertFalse([part for part in cmd if part.startswith("--audio")])

    def test_region_uses_desktop_coordinates_and_gpu(self):
        cmd = c.record_command(Path("/x.mp4"), self.monitor, c.Rect(10, 20, 300, 200), "mic", "/dev/dri/renderD128")
        self.assertEqual(cmd[cmd.index("-g") + 1], "1930,20 300x200")
        self.assertIn("h264_vaapi", cmd)
        self.assertIn("--audio=mic", cmd)

    def test_stop_button_stays_out_of_the_video_when_it_fits(self):
        for rect in (c.Rect(300, 200, 600, 400), c.Rect(300, 600, 600, 480), c.Rect(0, 0, 900, 1080)):
            x, y, inside = c.pill_position(rect, SCREEN, 190, 44)
            self.assertFalse(inside)
            self.assertIsNone(rect.intersect(c.Rect(x, y, 190, 44)))
        self.assertTrue(c.pill_position(None, SCREEN, 190, 44)[2])

    def test_audio_mix_is_undone(self):
        calls = []

        def fake(*args):
            calls.append(args)
            return {"get-default-source": "mic", "get-default-sink": "alt"}.get(args[0]) or (
                str(len(calls)) if args[0] == "load-module" else "")
        with mock.patch.object(c, "pactl", fake):
            audio = c.Audio()
            self.assertEqual(audio.open(True, True), f"{c.MIX_SINK}.monitor")
            loaded = list(audio.modules)
            audio.close()
            self.assertEqual(c.Audio().open(False, True), "alt.monitor")
        self.assertEqual(len(loaded), 3)
        self.assertEqual([a[1] for a in calls if a[0] == "unload-module"], loaded[::-1])


class OptionsTests(unittest.TestCase):
    def test_damaged_options_fall_back(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(c, "CONFIG", Path(folder) / "c.json"):
            for text in ("{", "[]", "null", json.dumps({"microfono": "si"})):
                c.CONFIG.write_text(text)
                self.assertEqual(c.load_options(), c.DEFAULTS)
            c.save_options({**c.DEFAULTS, "microfono": True})
            self.assertTrue(c.load_options()["microfono"])

    def test_installed_and_bound(self):
        installer = (ROOT / "scripts" / "apply-hypr-config.py").read_text(encoding="utf-8")
        self.assertIn('("captura.sh", "captura.py", "camera_bubble.py")', installer)
        lua = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        self.assertIn('bind_free("Print", exec(HOME .. "/.local/bin/captura.sh"))', lua)
        self.assertNotIn("zenity", (SCRIPTS / "captura.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
