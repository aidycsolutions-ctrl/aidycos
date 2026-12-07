"""aidyc-update runs the helper in Jugoo with --update; the overlay must install one that can."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "packaging" / "jugoo-overlay" / "shell" / "servicios" / "aplicaciones" / "aidyc_install.py"
RELATIVE = Path("shell/servicios/aplicaciones/aidyc_install.py")

# Jugoo's own copy: the dock install code, with no update entry point.
JUGOO_STALE_HELPER = '''"""Download AidyC when the dock button has nothing to launch."""

def aidyc_is_installed() -> bool:
    return False


def begin_aidyc_install() -> None:
    pass
'''

UPDATING_HELPER = JUGOO_STALE_HELPER + (
    "\n\ndef update_aidyc() -> int:\n    return 0\n\n\n"
    'if __name__ == "__main__":\n    raise SystemExit(update_aidyc())\n'
)


def load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install_aidyc_helper",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    overlay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(overlay)
    return overlay


class AidycUpdateHelperTests(unittest.TestCase):
    def test_repo_helper_has_update_entry_point(self) -> None:
        overlay = load_overlay()
        self.assertTrue(overlay.aidyc_helper_supports_update(HELPER))
        result = subprocess.run(
            [sys.executable, str(HELPER), "--bogus"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--update", result.stderr)

    def test_overlay_replaces_jugoo_helper_without_update(self) -> None:
        overlay = load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installed = root / RELATIVE
            installed.parent.mkdir(parents=True)
            installed.write_text(JUGOO_STALE_HELPER, encoding="utf-8")
            self.assertFalse(overlay.aidyc_helper_supports_update(installed))

            self.assertTrue(overlay.install_aidyc_helper(root, HELPER))
            self.assertEqual(HELPER.read_bytes(), installed.read_bytes())
            # The dock still imports these names from the helper.
            text = installed.read_text(encoding="utf-8")
            for name in ("def aidyc_is_installed(", "def begin_aidyc_install(", "def open_synaptic("):
                self.assertIn(name, text)
            # Idempotent: a helper that can update is left alone.
            self.assertFalse(overlay.install_aidyc_helper(root, HELPER))

    def test_overlay_installs_helper_when_missing(self) -> None:
        overlay = load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertTrue(overlay.install_aidyc_helper(root, HELPER))
            self.assertTrue(overlay.aidyc_helper_supports_update(root / RELATIVE))

    def test_overlay_keeps_helper_with_same_or_newer_revision(self) -> None:
        overlay = load_overlay()
        ours = overlay.aidyc_helper_revision(HELPER)
        self.assertGreaterEqual(ours, 2)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installed = root / RELATIVE
            installed.parent.mkdir(parents=True)
            newer = f"AIDYCOS_HELPER_REVISION = {ours + 1}\n" + UPDATING_HELPER
            installed.write_text(newer, encoding="utf-8")
            self.assertFalse(overlay.install_aidyc_helper(root, HELPER))
            self.assertEqual(newer, installed.read_text(encoding="utf-8"))

    def test_overlay_replaces_older_updating_helper(self) -> None:
        # The first updater had no revision: it downloaded the whole .deb to
        # compare versions and notified every 10%. It must not stay installed.
        overlay = load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installed = root / RELATIVE
            installed.parent.mkdir(parents=True)
            installed.write_text(UPDATING_HELPER, encoding="utf-8")
            self.assertEqual(overlay.aidyc_helper_revision(installed), 1)
            self.assertTrue(overlay.install_aidyc_helper(root, HELPER))
            self.assertEqual(HELPER.read_bytes(), installed.read_bytes())


if __name__ == "__main__":
    unittest.main()
