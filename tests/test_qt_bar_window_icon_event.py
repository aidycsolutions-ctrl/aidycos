from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLED_JUGOO = Path("/opt/aidyc/jugoo")


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install_window_icon",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class QtBarWindowIconEventTest(unittest.TestCase):
    def test_patch_accepts_window_icon_and_is_idempotent(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            protocol = Path(temp) / "shell/qt/bridge/protocol.py"
            protocol.parent.mkdir(parents=True)
            protocol.write_text(
                "    if op == \"bar.event\":\n"
                "        kind = payload.get(\"kind\")\n"
                + overlay.QT_BAR_EVENT_KINDS_OLD
                + "            raise BridgeError(\"invalid bar event\")\n"
                "        else:\n"
                + overlay.QT_BAR_TARGET_CHECK,
                encoding="utf-8",
            )
            overlay.install_qt_bar_window_icon_event(Path(temp))
            text = protocol.read_text(encoding="utf-8")
            self.assertIn('"window_icon"', text)
            self.assertIn("invalid bar window address", text)
            overlay.install_qt_bar_window_icon_event(Path(temp))
            self.assertEqual(text, protocol.read_text(encoding="utf-8"))

    @unittest.skipUnless(
        (INSTALLED_JUGOO / "shell/qt/bridge/protocol.py").is_file(),
        "Jugoo Qt no está instalado",
    )
    def test_installed_protocol_accepts_window_icon(self) -> None:
        # The fork aidycsolutions-ctrl/jugoo integrates the overlay: AidyCOS no
        # longer patches the installed Jugoo, so its protocol must accept the
        # click WorkspaceStrip.qml sends for a window icon.
        protocol = INSTALLED_JUGOO / "shell/qt/bridge/protocol.py"
        spec = importlib.util.spec_from_file_location("_jugoo_bridge_protocol", protocol)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            click = {"kind": "window_icon", "target": "workspace:1", "button": 1}
            module.encode_message(
                module.Message(op="bar.event", payload={**click, "address": "0x55d4c8a0b2f0"})
            )
            with self.assertRaises(module.BridgeError):
                module.encode_message(module.Message(op="bar.event", payload=click))
        finally:
            sys.modules.pop(spec.name, None)


if __name__ == "__main__":
    unittest.main()
