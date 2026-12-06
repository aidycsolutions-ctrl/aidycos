"""AidyPaint canvas tests. No GTK window required."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidypaint"))

from aidypaint.canvas import CanvasModel, PaintColor, Tool, _read_pixel  # noqa: E402


class CanvasModelTests(unittest.TestCase):
    def test_brush_marks_canvas_and_undo_restores(self) -> None:
        model = CanvasModel(width=64, height=64)
        before = _read_pixel(model.surface, 10, 10)
        self.assertEqual(before, (255, 255, 255, 255))

        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#ED1C24")
        model.brush_size = 6
        model.begin_stroke(10, 10)
        model.end_stroke(10, 10)
        painted = _read_pixel(model.surface, 10, 10)
        self.assertNotEqual(painted, (255, 255, 255, 255))
        self.assertTrue(model.dirty)
        self.assertTrue(model.can_undo())

        model.undo()
        restored = _read_pixel(model.surface, 10, 10)
        self.assertEqual(restored, (255, 255, 255, 255))
        self.assertTrue(model.can_redo())

        model.redo()
        again = _read_pixel(model.surface, 10, 10)
        self.assertEqual(again, painted)

    def test_shapes_and_fill(self) -> None:
        model = CanvasModel(width=40, height=40)
        model.tool = Tool.RECT
        model.color = PaintColor.from_hex("#00A2E8")
        model.brush_size = 2
        model.filled_shapes = True
        model.begin_stroke(5, 5)
        model.end_stroke(20, 20)
        self.assertNotEqual(_read_pixel(model.surface, 12, 12), (255, 255, 255, 255))

        model.tool = Tool.TRIANGLE
        model.filled_shapes = False
        model.begin_stroke(22, 5)
        model.end_stroke(38, 22)
        self.assertTrue(model.dirty)

        model.tool = Tool.FILL
        model.color = PaintColor.from_hex("#22B14C")
        model.begin_stroke(30, 30)
        green = _read_pixel(model.surface, 30, 30)
        self.assertEqual(green[:3], (0x22, 0xB1, 0x4C))

    def test_selection_move_and_delete(self) -> None:
        model = CanvasModel(width=50, height=50)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#000000")
        model.brush_size = 10
        model.begin_stroke(10, 10)
        model.end_stroke(10, 10)
        self.assertNotEqual(_read_pixel(model.surface, 10, 10), (255, 255, 255, 255))

        model.tool = Tool.SELECT
        model.begin_stroke(5, 5)
        model.continue_stroke(20, 20)
        model.end_stroke(20, 20)
        self.assertIsNotNone(model.selection)
        assert model.selection is not None
        self.assertGreaterEqual(model.selection.w, 2)

        copied = model.copy_selection_surface()
        self.assertIsNotNone(copied)
        self.assertTrue(model.delete_selection())
        self.assertIsNone(model.selection)

    def test_resize_canvas(self) -> None:
        model = CanvasModel(width=80, height=60)
        model.tool = Tool.PENCIL
        model.begin_stroke(5, 5)
        model.end_stroke(5, 5)
        model.resize_canvas(120, 90)
        self.assertEqual(model.width, 120)
        self.assertEqual(model.height, 90)
        self.assertNotEqual(_read_pixel(model.surface, 5, 5), (255, 255, 255, 255))

    def test_png_roundtrip(self) -> None:
        model = CanvasModel(width=32, height=32)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#0B3D4A")
        model.begin_stroke(8, 8)
        model.continue_stroke(20, 20)
        model.end_stroke(20, 20)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stroke.png"
            model.surface.write_to_png(str(path))
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
