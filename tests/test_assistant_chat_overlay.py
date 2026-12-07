"""Tests for the AidyCOS Jugoo assistant card (chat bubbles) overlay."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CARD = (
    ROOT
    / "packaging"
    / "jugoo-overlay"
    / "shell"
    / "widgets"
    / "notificaciones"
    / "assistant_card.py"
)


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_card_helpers() -> dict[str, object]:
    # Pure helpers only: the module itself needs GTK and the Jugoo package.
    source = CARD.read_text(encoding="utf-8")
    start = source.index("def collapse_whitespace")
    end = source.index("def _load_chat_turns")
    ns: dict[str, object] = {"time": time, "DEFAULT_STATUS": "te está hablando"}
    exec(source[start:end], ns)
    return ns


def _turn(role: str, content: str) -> SimpleNamespace:
    return SimpleNamespace(role=role, content=content)


class AssistantChatHelpersTests(unittest.TestCase):
    def test_question_shown_only_for_matching_reply(self) -> None:
        helpers = _load_card_helpers()
        question_for_reply = helpers["question_for_reply"]
        turns = (
            _turn("user", "¿Cómo  abro\nmis apps?"),
            _turn("assistant", "Usa Super+R para abrir la rueda."),
        )
        self.assertEqual(
            question_for_reply(turns, "Usa Super+R\npara abrir la rueda."),
            "¿Cómo abro mis apps?",
        )
        # A briefing or another reply must not reuse a stale question.
        self.assertEqual(question_for_reply(turns, "Buenos días, tienes 2 tareas."), "")
        self.assertEqual(question_for_reply(turns[:1], "Usa Super+R"), "")
        self.assertEqual(
            question_for_reply(tuple(reversed(turns)), "Usa Super+R para abrir la rueda."),
            "",
        )

    def test_status_and_time(self) -> None:
        helpers = _load_card_helpers()
        self.assertEqual(helpers["header_status"](""), "te está hablando")
        self.assertEqual(helpers["header_status"](" 3 pendientes "), "3 pendientes")
        stamp = time.mktime((2026, 12, 7, 9, 5, 0, 0, 0, -1))
        self.assertEqual(helpers["message_time"](stamp), "09:05")
        self.assertEqual(helpers["message_time"](0), "")
        self.assertEqual(helpers["message_time"]("x"), "")

    def test_leave_handler_uses_single_argument_helper(self) -> None:
        source = CARD.read_text(encoding="utf-8")
        self.assertIn("is_pointer_leaving_surface(event)", source)
        self.assertNotIn("is_pointer_leaving_surface(self, event)", source)


class AssistantChatInstallTests(unittest.TestCase):
    def test_installs_card_and_css_before_desktop_block_once(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            card = root / "shell" / "widgets" / "notificaciones" / "assistant_card.py"
            card.parent.mkdir(parents=True)
            card.write_text("# upstream card\n", encoding="utf-8")
            style = root / "shell" / "style.css"
            style.write_text(
                "label.assistant-card-title { font-size: 13.5px; }\n\n"
                f"{overlay.DESKTOP_LAYER_LAST_MARKER} (must stay last). */\n"
                "window.desktop-layer { background-color: transparent; }\n",
                encoding="utf-8",
            )

            overlay.install_assistant_chat(root)
            overlay.install_assistant_chat(root)

            self.assertEqual(card.read_bytes(), CARD.read_bytes())
            self.assertEqual(
                card.with_suffix(".py.aidycos-backup").read_text(encoding="utf-8"),
                "# upstream card\n",
            )
            text = style.read_text(encoding="utf-8")
            self.assertEqual(text.count(overlay.ASSISTANT_CHAT_CSS_MARKER), 1)
            self.assertLess(
                text.index(overlay.ASSISTANT_CHAT_CSS_MARKER),
                text.index(overlay.DESKTOP_LAYER_LAST_MARKER),
            )
            self.assertIn("box.assistant-bubble-in", text)
            # Whole-pixel font sizes keep GTK text crisp.
            chat_css = overlay.ASSISTANT_CHAT_CSS
            self.assertNotRegex(chat_css, r"font-size:\s*\d+\.\d+px")

    def test_skips_checkout_without_notifications_module(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            style = root / "shell" / "style.css"
            style.parent.mkdir(parents=True)
            style.write_text("/* base */\n", encoding="utf-8")
            overlay.install_assistant_chat(root)
            self.assertEqual(style.read_text(encoding="utf-8"), "/* base */\n")


if __name__ == "__main__":
    unittest.main()
