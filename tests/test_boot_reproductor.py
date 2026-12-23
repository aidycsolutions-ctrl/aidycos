"""El botón de reproducir vale con Rustica y con los Jugoo que aún usan Strawberry."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "packaging" / "jugoo-overlay" / "patches" / "jugoo_aidycos_boot.py"


def _patched_widget(**player_check):
    """Apply only the active-window patch (importing the boot starts Jugoo)."""
    tree = ast.parse(BOOT.read_text(encoding="utf-8"))
    tree.body = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_apply_active_window_icons"
    ]
    namespace: dict = {}
    exec(compile(tree, str(BOOT), "exec"), namespace)

    class ActiveWindowWidget:
        _make_transport_button = _render_window = _render_media = None
        _render_player_idle = _sync_play_glyph = None

    painted: list[str] = []
    bar_icons = ModuleType("shell.bar_icons")
    bar_icons.set_bar_icon = lambda _image, name, _size: painted.append(name)
    active_window = ModuleType("shell.widgets.barra.active_window")
    active_window.ActiveWindowWidget = ActiveWindowWidget
    for name, check in player_check.items():
        setattr(active_window, name, check)
    barra = ModuleType("shell.widgets.barra")
    barra.active_window = active_window
    widgets = ModuleType("shell.widgets")
    widgets.barra = barra
    shell = ModuleType("shell")
    shell.bar_icons, shell.widgets = bar_icons, widgets
    gi = ModuleType("gi")
    gi.require_version = lambda *_args: None
    repository = ModuleType("gi.repository")
    repository.Gtk = SimpleNamespace(Image=mock.MagicMock, Button=mock.MagicMock)
    with mock.patch.dict(sys.modules, {
        "gi": gi, "gi.repository": repository, "shell": shell,
        "shell.bar_icons": bar_icons, "shell.widgets": widgets,
        "shell.widgets.barra": barra, "shell.widgets.barra.active_window": active_window,
    }):
        namespace["_apply_active_window_icons"]()
    return ActiveWindowWidget, painted


def _glyph(player, **player_check) -> str:
    widget, painted = _patched_widget(**player_check)
    widget._sync_play_glyph(SimpleNamespace(
        _media_snapshot=SimpleNamespace(active=player), _play_button=mock.MagicMock(),
    ))
    return painted[-1]


class BootReproductorTests(unittest.TestCase):
    def test_play_button_with_new_and_old_jugoo(self) -> None:
        for name in ("is_rustica_player", "is_strawberry_player"):
            check = {name: lambda player: player.mine}
            with self.subTest(name):
                for mine, status, icon in (
                    (True, "playing", "media-playback-pause"),
                    (True, "paused", "media-playback-start"),
                    (False, "playing", "media-playback-start"),
                ):
                    player = SimpleNamespace(mine=mine, status=status)
                    self.assertEqual(_glyph(player, **check), icon)
                self.assertEqual(_glyph(None, **check), "media-playback-start")

    def test_unknown_player_does_not_break_the_bar(self) -> None:
        self.assertEqual(
            _glyph(SimpleNamespace(status="playing")), "media-playback-start")


if __name__ == "__main__":
    unittest.main()
