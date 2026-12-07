"""Tests for the AidyCOS chat-list notification history overlay."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHAT_ROW = (
    ROOT
    / "packaging"
    / "jugoo-overlay"
    / "shell"
    / "widgets"
    / "notificaciones"
    / "notification_chat_row.py"
)

UPSTREAM_POPUP = '''class NotificationGroupRow:
    pass


class NotificationPopup:
    def __init__(self):
        title_row = Gtk.Box()
        actions_row = Gtk.Box()
        mark_all = Gtk.Button(label="Marcar todas leídas", relief=Gtk.ReliefStyle.NONE)
        header.pack_start(actions_row, False, False, 0)
        self._list_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=NOTIFICATION_POPUP_LIST_SPACING,
        )

    def _refresh_rows(self):
        for group in groups:
            row = NotificationGroupRow(
                group,
            )
'''


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_row_helpers() -> dict[str, object]:
    # Pure helpers only: the module itself needs GTK and the Jugoo package.
    source = CHAT_ROW.read_text(encoding="utf-8")
    start = source.index("def collapse_whitespace")
    end = source.index("def _add_classes")
    ns: dict[str, object] = {}
    exec(source[start:end], ns)
    return ns


class NotificationChatHelpersTests(unittest.TestCase):
    def test_summary_is_title_and_app_is_sender(self) -> None:
        split = _load_row_helpers()["chat_title_and_sender"]
        self.assertEqual(
            split("Claude", "Mensajes de Jugoo:  diseño"),
            ("Mensajes de Jugoo: diseño", "Claude"),
        )
        self.assertEqual(split("AidyShip", "aidyship"), ("aidyship", ""))
        self.assertEqual(split("AidyC", ""), ("AidyC", ""))

    def test_unread_badge(self) -> None:
        helpers = _load_row_helpers()
        group = [SimpleNamespace(read=False), SimpleNamespace(read=True), SimpleNamespace(read=False)]
        self.assertEqual(helpers["unread_count"](group), 2)
        self.assertEqual(helpers["badge_text"](0), "")
        self.assertEqual(helpers["badge_text"](7), "7")
        self.assertEqual(helpers["badge_text"](150), "99+")

    def test_uses_icons_that_exist_in_common_themes(self) -> None:
        source = CHAT_ROW.read_text(encoding="utf-8")
        # Missing from Adwaita/Papirus: rendered as the red "image-missing" box.
        self.assertNotIn('"notifications-symbolic"', source)


class NotificationChatInstallTests(unittest.TestCase):
    def _checkout(self, temp: str) -> Path:
        root = Path(temp)
        popup = root / "shell" / "widgets" / "notificaciones" / "notification_popup.py"
        popup.parent.mkdir(parents=True)
        popup.write_text(UPSTREAM_POPUP, encoding="utf-8")
        style = root / "shell" / "style.css"
        style.write_text("box.notification-group-row { padding: 10px; }\n", encoding="utf-8")
        return root

    def test_patches_popup_and_css_once(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = self._checkout(temp)
            overlay.install_notification_chat(root)
            overlay.install_notification_chat(root)

            folder = root / "shell" / "widgets" / "notificaciones"
            self.assertEqual(
                (folder / "notification_chat_row.py").read_bytes(), CHAT_ROW.read_bytes()
            )
            popup = (folder / "notification_popup.py").read_text(encoding="utf-8")
            self.assertIn("row = _AidyNotificationChatRow(", popup)
            self.assertNotIn("row = NotificationGroupRow(", popup)
            self.assertEqual(popup.count("_AidyNotificationChatRow = NotificationGroupRow"), 1)
            self.assertIn("title_row.pack_start(actions_row", popup)
            self.assertIn('label="Marcar leídas"', popup)
            self.assertIn("spacing=2,", popup)
            # The fallback import must come after the class it falls back to.
            self.assertGreater(
                popup.index("from .notification_chat_row import"),
                popup.index("class NotificationGroupRow"),
            )
            compile(popup, "notification_popup.py", "exec")

            css = (root / "shell" / "style.css").read_text(encoding="utf-8")
            self.assertEqual(css.count(overlay.NOTIFICATION_CHAT_CSS_MARKER), 1)
            # The mini-row class sits on a Box, not on its EventBox.
            self.assertIn("box.notification-mini-row {", overlay.NOTIFICATION_CHAT_CSS)
            self.assertNotRegex(overlay.NOTIFICATION_CHAT_CSS, r"font-size:\s*\d+\.\d+px")

    def test_skips_diverged_checkout(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = self._checkout(temp)
            popup = root / "shell" / "widgets" / "notificaciones" / "notification_popup.py"
            popup.write_text("class SomethingElse:\n    pass\n", encoding="utf-8")
            overlay.install_notification_chat(root)
            self.assertEqual(popup.read_text(encoding="utf-8"), "class SomethingElse:\n    pass\n")
            css = (root / "shell" / "style.css").read_text(encoding="utf-8")
            self.assertNotIn(overlay.NOTIFICATION_CHAT_CSS_MARKER, css)


if __name__ == "__main__":
    unittest.main()
