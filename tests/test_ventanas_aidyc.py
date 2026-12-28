"""AidyC's own space (special:aidyc): ``ventanas aidyc``."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = ROOT / "packaging" / "hyprland" / "scripts"
sys.path.insert(0, str(_SCRIPTS))
_SPEC = importlib.util.spec_from_file_location("aidycos_ventanas_aidyc", _SCRIPTS / "ventanas.py")
ventanas = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(ventanas)


def _window(address: str, class_name: str, workspace: str = "1", focus: int = 0, title: str = "x") -> dict:
    return {
        "address": address,
        "class": class_name,
        "title": title,
        "workspace": {"name": workspace},
        "focusHistoryID": focus,
        "mapped": True,
        "hidden": False,
        "pid": 0,
    }


def _monitors(special: str = "") -> list[dict]:
    return [
        {"focused": False, "specialWorkspace": {"name": "special:aidyc"}},
        {"focused": True, "specialWorkspace": {"name": special}},
    ]


class AidycSpaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        state = Path(self._tmp.name) / "state.json"
        patcher = mock.patch.object(ventanas, "STATE_FILE", state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, clients: list[dict], special: str = "", launcher: str | None = "/usr/local/bin/aidyc") -> list[str]:
        def fake_query(name: str):
            if name == "monitors":
                return _monitors(special)
            if name == "clients":
                return clients
            raise AssertionError(name)

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "dispatch") as dispatch,
            mock.patch.object(ventanas, "_aidyc_launcher", return_value=launcher),
            mock.patch.object(ventanas, "notify"),
        ):
            ventanas.run_command(["aidyc"])
        dispatch.assert_called_once()
        return list(dispatch.call_args.args)

    def test_hides_the_space_when_it_is_open(self) -> None:
        commands = self._run([_window("0xa", "aidyc", "special:aidyc")], special="special:aidyc")
        self.assertEqual(commands, ["togglespecialworkspace aidyc"])

    def test_opens_the_space_and_focuses_aidyc(self) -> None:
        clients = [
            _window("0xa", "aidyc", "special:aidyc", focus=3),
            _window("0xb", "aidyc", "special:aidyc", focus=1),
            _window("0xf", "firefox", "1", focus=0),
        ]
        commands = self._run(clients)
        self.assertEqual(commands, ["togglespecialworkspace aidyc", "focuswindow address:0xb"])

    def test_gathers_stray_aidyc_windows(self) -> None:
        ventanas.save_state({"snaps": {}, "minimized": [{"address": "0xm", "workspace": "1"}]})
        clients = [
            _window("0xd", "aidyc", "2", focus=0),
            _window("0xm", "com.aidyc.aidyc", "special:minimizados", focus=4),
            _window("0xc", "aidychat", "1", focus=1),
        ]
        commands = self._run(clients)
        self.assertEqual(
            commands,
            [
                "movetoworkspacesilent special:aidyc,address:0xd",
                "movetoworkspacesilent special:aidyc,address:0xm",
                "togglespecialworkspace aidyc",
                "focuswindow address:0xd",
            ],
        )
        self.assertEqual(ventanas.load_state()["minimized"], [])

    def test_launches_aidyc_inside_the_space_when_not_running(self) -> None:
        commands = self._run([_window("0xf", "firefox")])
        self.assertEqual(commands, ["togglespecialworkspace aidyc", "exec /usr/local/bin/aidyc"])

    def test_without_aidyc_installed_only_opens_the_space(self) -> None:
        commands = self._run([], launcher=None)
        self.assertEqual(commands, ["togglespecialworkspace aidyc"])


class AidycOpenTests(unittest.TestCase):
    def _open(self, window: dict) -> list[str]:
        sent: list[str] = []
        with (
            mock.patch.object(ventanas, "find_window", return_value=window),
            mock.patch.object(ventanas, "dispatch", side_effect=lambda *c: sent.extend(c)),
            mock.patch.object(ventanas, "center_aidyc_window"),
            mock.patch.object(ventanas, "sync_titlebars"),
        ):
            ventanas.on_open_window(window["address"])
        return sent

    def test_tk_menus_are_left_next_to_the_pointer(self) -> None:
        for class_name in ("Menu", "ComboboxPopdown"):
            with (
                self.subTest(class_name),
                mock.patch.object(ventanas, "_executable", return_value="/opt/aidyc/AidyC/AidyC"),
                mock.patch.object(ventanas, "find_window", return_value=_window("0xa", class_name, title="!menu5")),
                mock.patch.object(ventanas, "dispatch") as dispatch,
                mock.patch.object(ventanas, "center_aidyc_window") as center,
                mock.patch.object(ventanas, "sync_titlebars"),
            ):
                ventanas.on_open_window("0xa")
                dispatch.assert_not_called()
                center.assert_not_called()

    def test_aidyc_opened_on_a_desktop_moves_into_its_space(self) -> None:
        sent = self._open(_window("0xw", "aidyc", "2"))
        self.assertEqual(sent, ["movetoworkspace special:aidyc,address:0xw"])

    def test_aidyc_already_in_its_space_stays(self) -> None:
        self.assertEqual(self._open(_window("0xw", "aidyc", "special:aidyc")), [])

    def test_other_windows_are_not_moved(self) -> None:
        with mock.patch.object(ventanas, "covers_shell_bar", return_value=False), \
                mock.patch.object(ventanas, "clamp_title_visible"):
            self.assertEqual(self._open(_window("0xf", "foot", "2")), [])


class AidycSpaceConfigTests(unittest.TestCase):
    def test_lua_layer_binds_key_and_sends_aidyc_to_its_space(self) -> None:
        text = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        self.assertIn('bind_own("SUPER + CTRL + A", exec(JV .. " aidyc"))', text)
        self.assertIn('workspace = "special:aidyc"', text)

    def test_classic_conf_binds_key_and_sends_aidyc_to_its_space(self) -> None:
        text = (ROOT / "packaging" / "hyprland" / "config" / "jugoo_ventanas.conf").read_text(encoding="utf-8")
        self.assertIn("bind = SUPER CTRL, A, exec, $jv aidyc", text)
        self.assertIn("workspace = special:aidyc", text)


if __name__ == "__main__":
    unittest.main()
