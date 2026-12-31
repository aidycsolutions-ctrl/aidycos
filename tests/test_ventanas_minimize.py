"""Minimize/focus/placement helpers for Hyprland windows (ventanas.py)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

_SCRIPTS = Path(__file__).resolve().parents[1] / "packaging" / "hyprland" / "scripts"
sys.path.insert(0, str(_SCRIPTS))
_SPEC = importlib.util.spec_from_file_location("aidycos_ventanas", _SCRIPTS / "ventanas.py")
ventanas = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(ventanas)


def _window(
    address: str,
    *,
    focus: int = 0,
    workspace: str = "1",
    workspace_id: int = 1,
    mapped: bool = True,
    hidden: bool = False,
    class_name: str = "foot",
    title: str = "term",
) -> dict:
    return {
        "address": address,
        "focusHistoryID": focus,
        "workspace": {"id": workspace_id, "name": workspace},
        "mapped": mapped,
        "hidden": hidden,
        "class": class_name,
        "title": title,
        "at": [10, 10],
        "size": [400, 300],
        "floating": True,
        "pinned": False,
        "fullscreen": 0,
        "monitor": 0,
    }


class MinimizeFocusTests(unittest.TestCase):
    def test_find_window_skips_minimized_active(self) -> None:
        minimized = _window("0xmin", workspace="special:minimizados", workspace_id=-98, focus=0)
        visible = _window("0xvis", focus=1)

        def fake_query(name: str):
            if name == "activewindow":
                return minimized
            if name == "clients":
                return [minimized, visible]
            if name == "cursorpos":
                return {"x": 0, "y": 0}
            raise AssertionError(name)

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "window_bar_height", return_value=0),
        ):
            self.assertEqual(ventanas.find_window(None)["address"], "0xvis")

    def test_find_window_prefers_titlebar_hit(self) -> None:
        other = _window("0xother", focus=0)
        other["at"] = [0, 100]
        other["size"] = [400, 300]
        target = _window("0xtarget", focus=1)
        target["at"] = [500, 100]
        target["size"] = [400, 300]

        def fake_query(name: str):
            if name == "cursorpos":
                # Inside hyprbars strip of target (bar_height=28 → y in [72, 100)).
                return {"x": 700, "y": 80}
            if name == "activewindow":
                return other
            if name == "clients":
                return [other, target]
            raise AssertionError(name)

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "window_bar_height", return_value=28),
        ):
            self.assertEqual(ventanas.find_window(None)["address"], "0xtarget")

    def test_find_window_unknown_address_uses_titlebar(self) -> None:
        target = _window("0xoffice", focus=0)
        target["at"] = [100, 80]
        target["size"] = [800, 600]

        def fake_query(name: str):
            if name == "cursorpos":
                return {"x": 200, "y": 60}
            if name == "clients":
                return [target]
            raise AssertionError(name)

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "window_bar_height", return_value=28),
        ):
            self.assertEqual(ventanas.find_window("0xdead")["address"], "0xoffice")

    def test_find_window_falls_back_when_active_is_empty(self) -> None:
        recent = _window("0xabc", focus=0)
        other = _window("0xdef", focus=1)
        with mock.patch.object(
            ventanas,
            "query",
            side_effect=lambda name: (
                {"address": ""}
                if name == "activewindow"
                else [recent, other]
            ),
        ):
            found = ventanas.find_window(None)
        self.assertEqual(found["address"], "0xabc")

    def test_effectively_focused_when_layer_bar_stole_focus(self) -> None:
        recent = _window("0xabc", focus=0)
        other = _window("0xdef", focus=1)
        with mock.patch.object(
            ventanas,
            "query",
            side_effect=lambda name: (
                {"address": ""}
                if name == "activewindow"
                else [recent, other]
            ),
        ):
            self.assertTrue(ventanas.is_effectively_focused(recent, {"address": ""}))
            self.assertFalse(ventanas.is_effectively_focused(other, {"address": ""}))

    def test_effectively_focused_false_when_another_client_is_active(self) -> None:
        recent = _window("0xabc", focus=1)
        other = _window("0xdef", focus=0)
        with mock.patch.object(
            ventanas,
            "query",
            side_effect=lambda name: [recent, other] if name == "clients" else {},
        ):
            self.assertFalse(ventanas.is_effectively_focused(recent, other))
            self.assertTrue(ventanas.is_effectively_focused(other, other))

    def test_cmd_focus_minimizes_after_bar_steals_focus(self) -> None:
        recent = _window("0xabc", focus=0)
        calls: list[tuple] = []

        def fake_query(name: str):
            if name == "activewindow":
                return {"address": ""}
            if name == "activeworkspace":
                return {"id": 1, "name": "1"}
            if name == "clients":
                return [recent]
            if name == "monitors":
                return [{"specialWorkspace": {"id": 0, "name": ""}}]
            return {}

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "load_state", return_value={"snaps": {}, "minimized": []}),
            mock.patch.object(ventanas, "save_state"),
            mock.patch.object(ventanas, "dispatch", side_effect=lambda *args: calls.append(args)),
        ):
            ventanas.cmd_focus("0xabc")

        self.assertTrue(calls)
        self.assertTrue(
            any(
                any(str(part).startswith("movetoworkspacesilent special:minimizados") for part in group)
                for group in calls
            )
        )

    def test_alt_tab_candidates_stay_on_active_desktop(self) -> None:
        here = _window("0xaaa", workspace="1", workspace_id=1)
        other = _window("0xbbb", workspace="2", workspace_id=2)
        with mock.patch.object(
            ventanas,
            "query",
            side_effect=lambda name: (
                {"id": 1, "name": "1"}
                if name == "activeworkspace"
                else [here, other]
            ),
        ):
            candidates = ventanas._alt_tab_candidates()
        self.assertEqual([window["address"] for window in candidates], ["0xaaa"])

    def _alt_tab_scene(self, *windows: dict, active: str) -> list[str]:
        """Run cmd_alt_tab over ``windows``; return the address it focused."""
        requests: list[str] = []

        def fake_query(name: str):
            if name == "activewindow":
                return {"address": active}
            if name == "activeworkspace":
                return {"id": 1, "name": "1"}
            if name == "clients":
                return list(windows)
            return {}

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "request", side_effect=lambda cmd: requests.append(cmd)),
            mock.patch.object(ventanas, "_executable", return_value="/usr/bin/python3"),
        ):
            ventanas.cmd_alt_tab()
        return [cmd.rsplit(":", 1)[1] for cmd in requests if cmd.startswith("dispatch focuswindow")]

    def test_alt_tab_from_aidyc_dialog_leaves_the_app(self) -> None:
        # Claude < Retiro < AidyC by address: Alt+Tab from the dialog used to
        # land on AidyC's own main window (which sends focus back to the dialog).
        other = dict(_window("0xa00", focus=2, class_name="claude"), pid=10)
        dialog = dict(_window("0xb00", focus=0, class_name="Toplevel", title="Retirar Efectivo"), pid=20)
        main = dict(_window("0xc00", focus=1, class_name="Tk", title="AidyC"), pid=20)
        self.assertEqual(self._alt_tab_scene(other, dialog, main, active="0xb00"), ["0xa00"])

    def test_alt_tab_back_to_aidyc_lands_on_its_dialog(self) -> None:
        other = dict(_window("0xa00", focus=0, class_name="claude"), pid=10)
        dialog = dict(_window("0xc00", focus=1, class_name="Toplevel", title="Contraseña"), pid=20)
        main = dict(_window("0xb00", focus=2, class_name="Tk", title="AidyC"), pid=20)
        self.assertEqual(self._alt_tab_scene(other, dialog, main, active="0xa00"), ["0xc00"])

    def test_alt_tab_keeps_each_browser_window(self) -> None:
        # Two Chrome windows share a process but are both real windows.
        first = dict(_window("0xa00", focus=0, class_name="google-chrome"), pid=30)
        second = dict(_window("0xb00", focus=1, class_name="google-chrome"), pid=30)
        self.assertEqual(self._alt_tab_scene(first, second, active="0xa00"), ["0xb00"])

    def _unfullscreened(self, target: str, *windows: dict) -> list[str]:
        requests: list[str] = []
        with (
            mock.patch.object(ventanas, "query", return_value=list(windows)),
            mock.patch.object(ventanas, "request", side_effect=requests.append),
            mock.patch.object(ventanas, "_executable", return_value="/usr/bin/python3"),
            mock.patch.object(ventanas, "_dispatch_text", side_effect=lambda text: text),
        ):
            ventanas.focus_and_raise(target)
        return [cmd.rsplit(":", 1)[1] for cmd in requests if "fullscreenstate" in cmd]

    def test_focus_keeps_aidyc_fullscreen_in_its_space(self) -> None:
        aidyc = dict(_window("0xa", class_name="Tk", title="AidyC", workspace="special:aidyc",
                             workspace_id=-98), fullscreen=2)
        video = dict(_window("0xb", class_name="mpv"), fullscreen=2)
        term = _window("0xc", class_name="foot")
        self.assertEqual(self._unfullscreened("0xc", aidyc, video, term), ["0xb"])

        # On a normal desktop, or over a window opened inside its space, it does cover.
        self.assertEqual(
            self._unfullscreened("0xc", dict(aidyc, workspace={"id": 1, "name": "1"}), term), ["0xa"]
        )
        pdf = _window("0xd", class_name="evince", workspace="special:aidyc", workspace_id=-98)
        self.assertEqual(self._unfullscreened("0xd", aidyc, pdf), ["0xa"])

    def test_cmd_alt_tab_does_not_switch_workspace(self) -> None:
        first = _window("0xaaa", workspace="1", workspace_id=1)
        second = _window("0xbbb", workspace="1", workspace_id=1)
        requests: list[str] = []

        def fake_query(name: str):
            if name == "activewindow":
                return {"address": "0xaaa"}
            if name == "activeworkspace":
                return {"id": 1, "name": "1"}
            if name == "clients":
                return [first, second]
            return {}

        with (
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "request", side_effect=lambda cmd: requests.append(cmd)),
            mock.patch.object(ventanas, "dispatch", side_effect=AssertionError("alt-tab must not batch")),
        ):
            ventanas.cmd_alt_tab()

        joined = "\n".join(requests)
        self.assertIn("dispatch focuswindow address:0xbbb", joined)
        self.assertIn("dispatch bringactivetotop", joined)
        self.assertIn("dispatch alterzorder top,address:0xbbb", joined)
        self.assertNotIn("workspace", joined)
        # Raise must run after focus as a separate request (not one [[BATCH]]).
        focus_i = next(i for i, cmd in enumerate(requests) if "focuswindow address:0xbbb" in cmd)
        bring_i = next(i for i, cmd in enumerate(requests) if cmd == "dispatch bringactivetotop")
        self.assertLess(focus_i, bring_i)


_MONITOR = {"x": 0, "y": 0, "width": 1920, "height": 1080, "reserved": [0, 57, 0, 0]}


class AidyCWindowTests(unittest.TestCase):
    """AidyC only floats and opens centered; everything else is its own call."""

    def test_is_aidyc_window_matches_class_not_chat(self) -> None:
        self.assertTrue(ventanas.is_aidyc_window(_window("0x1", class_name="aidyc", title="AidyC")))
        self.assertTrue(ventanas.is_aidyc_window(_window("0x2", class_name="AidyC", title="AidyC")))
        self.assertFalse(ventanas.is_aidyc_window(_window("0x3", class_name="aidychat", title="AidyChat")))
        self.assertFalse(ventanas.is_aidyc_window(_window("0x4", class_name="aidycai", title="AIDYCAI")))
        chrome = _window(
            "0xch",
            class_name="google-chrome",
            title="AidyC Solution — Gestión empresarial integral - Google Chrome",
        )
        self.assertFalse(ventanas.is_aidyc_window(chrome))

    def test_is_aidyc_window_matches_title_when_class_unbranded(self) -> None:
        self.assertTrue(ventanas.is_aidyc_window(_window("0x5", class_name="Tk", title="AidyC 33.3")))
        self.assertFalse(ventanas.is_aidyc_window(_window("0x6", class_name="Tk", title="AidyChat")))
        self.assertFalse(
            ventanas.is_aidyc_window(_window("0x7", class_name="Tk", title="AidyC Solution"))
        )

    def test_no_fullscreen_machinery_left(self) -> None:
        for name in ("present_aidyc_window", "ensure_true_fullscreen", "on_aidyc_hint",
                     "_schedule_aidyc_followup", "is_aidyc_login_window"):
            self.assertFalse(hasattr(ventanas, name), name)

    def _center(self, window: dict) -> list[str]:
        sent: list[str] = []
        with (
            mock.patch.object(ventanas, "monitor_by_id", return_value=_MONITOR),
            mock.patch.object(ventanas, "dispatch", side_effect=lambda *cmds: sent.extend(cmds)),
        ):
            ventanas.center_aidyc_window(window)
        return sent

    def test_center_keeps_size(self) -> None:
        window = _window("0xa", class_name="aidyc", title="AidyC")
        window["at"], window["size"] = [0, 57], [800, 600]
        # Work area 1920x1023 at y=57 → x=(1920-800)/2, y=57+(1023-600)/2.
        self.assertEqual(self._center(window), ["movewindowpixel exact 560 268,address:0xa"])

    def test_center_taller_than_work_area_keeps_top_visible(self) -> None:
        window = _window("0xa", class_name="aidyc", title="AidyC")
        window["at"], window["size"] = [0, 0], [1920, 1080]
        self.assertEqual(self._center(window), ["movewindowpixel exact 0 57,address:0xa"])

    def test_center_leaves_dialogs_aidyc_already_centered(self) -> None:
        window = _window("0xa", class_name="Toplevel", title="Retiro")
        # Centered on the whole monitor, not on the work area below the bar.
        window["at"], window["size"] = [660, 290], [600, 500]
        self.assertEqual(self._center(window), [])
        window["at"] = [0, 0]
        self.assertEqual(self._center(window), ["movewindowpixel exact 660 318,address:0xa"])

    def test_center_skips_already_centered_and_fullscreen(self) -> None:
        window = _window("0xa", class_name="aidyc", title="AidyC")
        window["at"], window["size"] = [561, 267], [800, 600]
        self.assertEqual(self._center(window), [])
        window["at"] = [0, 0]
        window["fullscreen"] = 3
        self.assertEqual(self._center(window), [])

    def test_on_open_window_only_centers_aidyc(self) -> None:
        # Already in its space (the move there is covered in test_ventanas_aidyc).
        aidyc = _window("0xaidyc", class_name="aidyc", title="AidyC", workspace="special:aidyc", workspace_id=-98)
        with (
            mock.patch.object(ventanas, "sync_titlebars"),
            mock.patch.object(ventanas, "find_window", return_value=aidyc),
            mock.patch.object(ventanas, "is_managed", return_value=True),
            mock.patch.object(ventanas, "center_aidyc_window") as center,
            mock.patch.object(ventanas, "fit_to_work_area", side_effect=AssertionError("no work-area")),
            mock.patch.object(ventanas, "clamp_title_visible", side_effect=AssertionError("no clamp")),
            mock.patch.object(ventanas, "request", side_effect=AssertionError("no fullscreen")),
        ):
            ventanas.on_open_window("0xaidyc")
        center.assert_called_once_with(aidyc)

    def test_on_open_window_other_apps_unchanged(self) -> None:
        firefox = _window("0xff", class_name="firefox-esr", title="Mozilla Firefox")
        with (
            mock.patch.object(ventanas, "sync_titlebars"),
            mock.patch.object(ventanas, "find_window", return_value=firefox),
            mock.patch.object(ventanas, "is_managed", return_value=True),
            mock.patch.object(ventanas, "covers_shell_bar", return_value=False),
            mock.patch.object(ventanas, "fit_to_work_area") as fit,
            mock.patch.object(ventanas, "_schedule_auto_max"),
            mock.patch.object(ventanas, "clamp_title_visible") as clamp,
            mock.patch.object(ventanas, "center_aidyc_window", side_effect=AssertionError("not aidyc")),
        ):
            ventanas.on_open_window("0xff")
        fit.assert_called_once_with(firefox)
        clamp.assert_not_called()

        foot = _window("0xfoot", class_name="foot", title="term")
        with (
            mock.patch.object(ventanas, "sync_titlebars"),
            mock.patch.object(ventanas, "find_window", return_value=foot),
            mock.patch.object(ventanas, "is_managed", return_value=True),
            mock.patch.object(ventanas, "covers_shell_bar", return_value=False),
            mock.patch.object(ventanas, "fit_to_work_area", side_effect=AssertionError("no auto-max")),
            mock.patch.object(ventanas, "clamp_title_visible") as clamp,
            mock.patch.object(ventanas, "center_aidyc_window", side_effect=AssertionError("not aidyc")),
        ):
            ventanas.on_open_window("0xfoot")
        clamp.assert_called_once_with(foot)

    def test_reveal_leaves_aidyc_alone(self) -> None:
        for fullscreen, at, size in ((0, [0, 0], [1920, 1080]), (1, [0, 57], [1920, 1023]),
                                     (3, [0, 0], [1920, 1080])):
            aidyc = _window("0xaidyc", class_name="aidyc", title="AidyC")
            aidyc["fullscreen"], aidyc["at"], aidyc["size"] = fullscreen, at, size
            with (
                mock.patch.object(ventanas, "query", return_value=[aidyc]),
                mock.patch.object(ventanas, "is_managed", return_value=True),
                mock.patch.object(ventanas, "fit_to_work_area", side_effect=AssertionError("no snap")),
                mock.patch.object(ventanas, "clamp_title_visible", side_effect=AssertionError("no clamp")),
                mock.patch.object(ventanas, "request", side_effect=AssertionError("no fullscreen")),
            ):
                ventanas.reveal_covered_windows()

    def test_taskbar_focus_on_aidyc_is_plain_focus(self) -> None:
        aidyc = _window("0xaidyc", class_name="aidyc", title="AidyC")
        other = _window("0xother", focus=1)

        def fake_query(name: str):
            if name == "activewindow":
                return other
            if name == "activeworkspace":
                return {"id": 1, "name": "1"}
            raise AssertionError(name)

        with (
            mock.patch.object(ventanas, "find_window", return_value=aidyc),
            mock.patch.object(ventanas, "load_state", return_value={"minimized": [], "snaps": {}}),
            mock.patch.object(ventanas, "query", side_effect=fake_query),
            mock.patch.object(ventanas, "goto_workspace", return_value=[]),
            mock.patch.object(ventanas, "focus_and_raise") as raise_,
        ):
            ventanas.cmd_focus("0xaidyc")
        raise_.assert_called_once_with("0xaidyc")

    def test_is_true_fullscreen_modes(self) -> None:
        maximized = _window("0xmax", class_name="foot")
        maximized["fullscreen"] = 1
        maximized["at"] = [0, 57]
        maximized["size"] = [1920, 1023]
        covered = _window("0xfull", class_name="foot")
        covered["fullscreen"] = 3
        covered["at"] = [0, 0]
        covered["size"] = [1920, 1080]
        with mock.patch.object(ventanas, "monitor_by_id", return_value=_MONITOR):
            self.assertFalse(ventanas.is_true_fullscreen(maximized))
            self.assertTrue(ventanas.is_true_fullscreen(covered))


class ZoneRectTests(unittest.TestCase):
    def test_max_has_no_outer_gap(self) -> None:
        area = (0, 57, 1920, 1023)
        self.assertEqual(ventanas.zone_rect("max", area), area)

    def test_halves_flush_outer_edges(self) -> None:
        area = (0, 57, 1920, 1023)
        left = ventanas.zone_rect("left", area)
        right = ventanas.zone_rect("right", area)
        self.assertEqual(left[0], 0)
        self.assertEqual(left[1], 57)
        self.assertEqual(left[3], 1023)
        self.assertEqual(right[0] + right[2], 1920)
        self.assertEqual(right[1] + right[3], 57 + 1023)
        self.assertEqual(right[0] - (left[0] + left[2]), ventanas.GAP)

    def test_chrome_auto_max_class(self) -> None:
        self.assertTrue(ventanas._AUTO_MAX_CLASS.match("google-chrome"))
        # Sus ventanas flotantes son diálogos: maximizarlos los sacaba de la pantalla.
        self.assertFalse(ventanas._AUTO_MAX_CLASS.match("thunar"))
        self.assertFalse(ventanas._AUTO_MAX_CLASS.match("aidycexplorer"))
        self.assertTrue(ventanas._AUTO_MAX_CLASS.match("firefox"))


class CoversShellBarTests(unittest.TestCase):
    def test_mode1_maximize_is_not_covering(self) -> None:
        window = {
            "floating": True,
            "fullscreen": 1,
            "monitor": 0,
            "at": [0, 57],
            "size": [1920, 1023],
            "class": "google-chrome",
        }
        with mock.patch.object(ventanas, "monitor_by_id", return_value={"x": 0, "y": 0, "width": 1920, "height": 1080, "reserved": [0, 57, 0, 0]}):
            self.assertFalse(ventanas.covers_shell_bar(window))

    def test_full_monitor_float_is_covering(self) -> None:
        window = {
            "floating": True,
            "fullscreen": 0,
            "monitor": 0,
            "at": [0, 0],
            "size": [1920, 1080],
            "class": "xfce4-terminal",
        }
        with mock.patch.object(ventanas, "monitor_by_id", return_value={"x": 0, "y": 0, "width": 1920, "height": 1080, "reserved": [0, 57, 0, 0]}):
            with mock.patch.object(ventanas, "window_bar_height", return_value=28):
                self.assertTrue(ventanas.covers_shell_bar(window))



class TiledWindowsStayTiledTests(unittest.TestCase):
    """Normal windows tile: ventanas.py must never float them on its own."""

    def _tiled(self, class_name: str, fullscreen: int = 0) -> dict:
        window = _window("0xtile", class_name=class_name, title="Página")
        window["floating"] = False
        window["fullscreen"] = fullscreen
        return window

    def test_open_tiled_browser_is_not_floated(self) -> None:
        browser = self._tiled("google-chrome")
        with mock.patch.object(ventanas, "find_window", return_value=browser), \
                mock.patch.object(ventanas, "sync_titlebars"), \
                mock.patch.object(ventanas, "_schedule_auto_max"), \
                mock.patch.object(ventanas, "dispatch") as dispatch, \
                mock.patch.object(ventanas, "request") as request, \
                mock.patch.object(ventanas, "cmd_snap") as snap:
            ventanas.on_open_window("0xtile")
        snap.assert_not_called()
        dispatch.assert_not_called()
        request.assert_not_called()

    def test_maximized_tiled_browser_is_not_demoted_to_float(self) -> None:
        browser = self._tiled("firefox", fullscreen=1)
        with mock.patch.object(ventanas, "request") as request, \
                mock.patch.object(ventanas, "cmd_snap") as snap:
            ventanas.demote_browser_compositor_max(browser)
        request.assert_not_called()
        snap.assert_not_called()

    def test_fit_to_work_area_ignores_tiled_windows(self) -> None:
        with mock.patch.object(ventanas, "cmd_snap") as snap:
            ventanas.fit_to_work_area(self._tiled("thunar"))
        snap.assert_not_called()

    def test_only_terminal_and_popups_float_in_lua_layer(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "packaging" / "hyprland" / "aidycos.lua").read_text(
            encoding="utf-8"
        )
        self.assertNotIn('class = ".*"', text)
        self.assertNotIn("aidycos-flotantes-por-defecto", text)
        self.assertIn("aidycos-terminal-flotante", text)
        self.assertIn("com\\\\.aidycos\\\\.update-question", text)
        conf = (Path(__file__).resolve().parents[1] / "packaging" / "hyprland" / "config" / "jugoo_ventanas.conf").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("match:class = .*\n", conf)
        self.assertNotIn("aidycos-firefox-float", conf)


if __name__ == "__main__":
    unittest.main()
