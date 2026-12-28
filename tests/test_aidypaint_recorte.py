"""Recorte de AidyPaint. No abre ventanas."""

from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidypaint"))

from aidypaint import cli  # noqa: E402
from aidypaint.canvas import CanvasModel, _read_pixel, _write_pixel  # noqa: E402
from aidypaint.crop import HANDLES, RATIOS, CropBox  # noqa: E402


class CropBoxTests(unittest.TestCase):
    def test_presets_use_the_largest_centered_box(self) -> None:
        box = CropBox(1920, 1000)
        box.set_ratio(1.0)
        self.assertEqual(box.rect(), (460, 0, 1000, 1000))
        box.set_ratio(16 / 9)
        self.assertEqual(box.rect()[2:], (1778, 1000))
        box.set_ratio(0)
        self.assertEqual(box.rect(), (0, 0, 1920, 1000))

    def test_any_drag_stays_inside_and_keeps_ratio(self) -> None:
        moves = (-5000, -120, 0, 90, 5000)
        for (_label, ratio, _tip), handle, dx, dy in itertools.product(RATIOS, [*HANDLES, "move"], moves, moves):
            box = CropBox(1200, 700)
            box.set_ratio(ratio)
            box.drag("se", (100, 100, box.w / 2, box.h / 2), 0, 0)
            box.drag(handle, (box.x, box.y, box.w, box.h), dx, dy)
            with self.subTest(ratio=ratio, handle=handle, dx=dx, dy=dy):
                self.assertGreaterEqual(min(box.x, box.y), 0)
                self.assertLessEqual(box.x + box.w, 1200.001)
                self.assertLessEqual(box.y + box.h, 700.001)
                self.assertGreaterEqual(min(box.w, box.h), 15.999)
                if box.ratio:
                    self.assertAlmostEqual(box.w / box.h, box.ratio)

    def test_opposite_corner_does_not_move(self) -> None:
        box = CropBox(1000, 1000)
        box.set_ratio(1.0)
        box.drag("nw", (200, 200, 400, 400), 100, 100)
        self.assertEqual(box.rect(), (300, 300, 300, 300))

    def test_handles(self) -> None:
        box = CropBox(100, 100)
        self.assertEqual(box.handle_at(1, 1, 5), "nw")
        self.assertEqual(box.handle_at(99, 40, 5), "e")
        self.assertEqual(box.handle_at(50, 50, 5), "move")
        self.assertIsNone(box.handle_at(150, 50, 5))


class CropCanvasTests(unittest.TestCase):
    def test_crops_every_layer_and_undoes(self) -> None:
        model = CanvasModel(width=60, height=40)
        model.add_layer()
        surface = model.surface
        surface.flush()
        _write_pixel(surface.get_data(), surface.get_stride(), 25, 12, (255, 0, 0, 255))
        surface.mark_dirty()
        self.assertTrue(model.crop_canvas(20, 10, 16, 16))
        self.assertEqual((model.width, model.height), (16, 16))
        self.assertEqual({(la.surface.get_width(), la.surface.get_height()) for la in model.layers}, {(16, 16)})
        self.assertEqual(_read_pixel(model.surface, 5, 2), (255, 0, 0, 255))
        self.assertTrue(model.dirty)
        model.undo()
        self.assertEqual((model.width, model.height), (60, 40))
        self.assertFalse(model.crop_canvas(0, 0, 60, 40))

    def test_cli_opens_the_editor_cropping(self) -> None:
        with mock.patch("aidypaint.ui.run", return_value=0) as run:
            cli.main(["recortar", "/tmp/a.png"])
            run.assert_called_with(open_path="/tmp/a.png", crop=True)
            cli.main(["ui", "/tmp/a.png"])
            run.assert_called_with(open_path="/tmp/a.png", crop=False)


if __name__ == "__main__":
    unittest.main()
