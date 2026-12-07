from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "packaging" / "jugoo-overlay"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WallpaperOverlayTests(unittest.TestCase):
    def test_installer_copies_wallpaper_module_and_tests(self) -> None:
        overlay = _load("jugoo_overlay_install_wallpaper", OVERLAY / "install.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "shell" / "settings" / "wallpaper.py"
            tests = root / "shell" / "tests" / "test_wallpaper.py"
            target.parent.mkdir(parents=True)
            tests.parent.mkdir(parents=True)
            target.write_text("# upstream\n", encoding="utf-8")
            tests.write_text("# upstream\n", encoding="utf-8")
            overlay.install_wallpaper_fix(root)
            overlay.install_wallpaper_fix(root)  # idempotent
            self.assertEqual(
                target.read_bytes(),
                (OVERLAY / "shell" / "settings" / "wallpaper.py").read_bytes(),
            )
            self.assertIn("_swap_swaybg", target.read_text(encoding="utf-8"))
            self.assertIn("same_extension", tests.read_text(encoding="utf-8"))

    def test_installer_skips_checkout_without_wallpaper(self) -> None:
        overlay = _load("jugoo_overlay_install_wallpaper_skip", OVERLAY / "install.py")
        with tempfile.TemporaryDirectory() as temp:
            overlay.install_wallpaper_fix(Path(temp))
            self.assertFalse((Path(temp) / "shell" / "settings" / "wallpaper.py").exists())


if __name__ == "__main__":
    unittest.main()
