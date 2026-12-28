"""Visor de imágenes de AidyPaint. No abre ventanas."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidypaint"))

from aidypaint import cli, viewer  # noqa: E402
from aidypaint.loader import WRITABLE_SUFFIXES, load_pixbuf, sibling_images  # noqa: E402
from aidypaint.mime import IMAGE_TYPES, VIEWER, render_image_handlers, set_image_handlers  # noqa: E402


class MimeTests(unittest.TestCase):
    def test_empty_file_gets_every_type(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config" / "mimeapps.list"
            self.assertTrue(set_image_handlers(path))
            text = path.read_text(encoding="utf-8")
            for mime in IMAGE_TYPES:
                self.assertIn(f"{mime}={VIEWER}\n", text)
            self.assertFalse(set_image_handlers(path))

    def test_replaces_editor_but_respects_the_user_choice(self) -> None:
        text = render_image_handlers(
            "[Added Associations]\nimage/png=gimp.desktop;\n\n"
            "[Default Applications]\nimage/png=aidypaint.desktop;\nimage/jpeg=gimp.desktop\ntext/html=x.desktop\n"
        )
        added, defaults = text.split("[Default Applications]")
        self.assertIn("image/png=gimp.desktop;", added)
        self.assertIn(f"image/png={VIEWER}\n", defaults)
        self.assertIn("image/jpeg=gimp.desktop\n", defaults)
        self.assertEqual(defaults.count("image/jpeg="), 1)
        self.assertIn("text/html=x.desktop", defaults)

    def test_desktop_entry_covers_the_default_types(self) -> None:
        entry = (ROOT / "packaging/aidypaint/aidypaint-visor.desktop").read_text(encoding="utf-8")
        self.assertIn("Exec=aidypaint ver %f\n", entry)
        declared = next(line for line in entry.splitlines() if line.startswith("MimeType="))
        self.assertEqual(set(declared[9:].strip(";").split(";")), set(IMAGE_TYPES))

    def test_installers_ship_the_viewer(self) -> None:
        for script in ("install-debian-profile.sh", "actualizar-aidypaint.sh", "uninstall-debian-profile.sh"):
            self.assertIn("aidypaint-visor.desktop", (ROOT / "scripts" / script).read_text(encoding="utf-8"))


class ViewerTests(unittest.TestCase):
    def test_cli_separates_view_and_edit(self) -> None:
        with mock.patch("aidypaint.viewer.run", return_value=0) as run:
            cli.main(["ver", "/tmp/a.png"])
        run.assert_called_once_with(open_path="/tmp/a.png")
        self.assertEqual(viewer.edit_command(Path("/tmp/a b.png"))[-2:], ["ui", "/tmp/a b.png"])

    def test_zoom_and_pan_limits(self) -> None:
        self.assertEqual(viewer.fit_zoom((2000, 1000), (1000, 1000)), 0.5)
        self.assertEqual(viewer.fit_zoom((10, 10), (1000, 1000)), 1.0)
        self.assertEqual(viewer.fit_zoom((10, 10), (0, 0)), 1.0)
        self.assertEqual(viewer.clamp_zoom(1000), viewer.MAX_ZOOM)
        self.assertEqual(viewer.clamp_pan(50, 100, 200), 0)
        self.assertEqual(viewer.clamp_pan(-500, 400, 200), -100)

    def test_siblings_in_natural_order(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in ("foto10.png", "foto2.PNG", "nota.txt", ".oculta.png"):
                (folder / name).write_bytes(b"")
            names = [item.name for item in sibling_images(folder / "foto2.PNG")]
            self.assertEqual(names, ["foto2.PNG", "foto10.png"])

    def test_loads_webp_and_exif_rotation(self) -> None:
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("sin Pillow")
        with tempfile.TemporaryDirectory() as temp:
            webp = Path(temp) / "a.webp"
            Image.new("RGB", (8, 4), "red").save(webp)
            self.assertEqual(load_pixbuf(webp).get_width(), 8)
            self.assertNotIn(".webp", WRITABLE_SUFFIXES)
            jpeg = Path(temp) / "a.jpg"
            exif = Image.Exif()
            exif[0x0112] = 6
            Image.new("RGB", (8, 4), "red").save(jpeg, exif=exif)
            self.assertEqual(load_pixbuf(jpeg).get_width(), 4)


if __name__ == "__main__":
    unittest.main()
