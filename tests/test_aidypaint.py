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

    def test_layers_and_composite(self) -> None:
        model = CanvasModel(width=40, height=40)
        model.add_layer("Dibujo")
        self.assertEqual(len(model.layers), 2)
        self.assertEqual(model.active_layer.name, "Dibujo")
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#FF0000")
        model.brush_size = 8
        model.begin_stroke(10, 10)
        model.end_stroke(10, 10)
        flat = model.export_flat_surface()
        self.assertNotEqual(_read_pixel(flat, 10, 10)[:3], (255, 255, 255))
        model.set_layer_visible(1, False)
        flat_hidden = model.export_flat_surface()
        self.assertEqual(_read_pixel(flat_hidden, 10, 10)[:3], (255, 255, 255))
        model.set_layer_visible(1, True)
        model.set_layer_opacity(1, 0.5)
        self.assertAlmostEqual(model.layers[1].opacity, 0.5)
        self.assertTrue(model.merge_down())
        self.assertEqual(len(model.layers), 1)

    def test_transform_and_adjust(self) -> None:
        model = CanvasModel(width=60, height=60)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#0000FF")
        model.brush_size = 12
        model.begin_stroke(20, 20)
        model.end_stroke(20, 20)
        model.tool = Tool.SELECT
        model.begin_stroke(10, 10)
        model.end_stroke(35, 35)
        self.assertTrue(model.scale_selection(1.5))
        self.assertIsNotNone(model.selection)
        model.adjust_brightness_contrast(0.2, 0.1)
        self.assertTrue(model.dirty)

    def test_resize_canvas(self) -> None:
        model = CanvasModel(width=80, height=60)
        model.tool = Tool.PENCIL
        model.begin_stroke(5, 5)
        model.end_stroke(5, 5)
        model.resize_canvas(120, 90)
        self.assertEqual(model.width, 120)
        self.assertEqual(model.height, 90)
        self.assertNotEqual(_read_pixel(model.surface, 5, 5), (255, 255, 255, 255))

    def test_add_text_marks_canvas(self) -> None:
        model = CanvasModel(width=120, height=80)
        self.assertTrue(model.add_text(8, 8, "Hola", size=28, color=PaintColor.from_hex("#000000")))
        marked = False
        for y in range(8, 40):
            for x in range(8, 70):
                if _read_pixel(model.surface, x, y) != (255, 255, 255, 255):
                    marked = True
                    break
            if marked:
                break
        self.assertTrue(marked)
        self.assertFalse(model.add_text(10, 10, "   "))

    def test_add_emoji_marks_canvas(self) -> None:
        model = CanvasModel(width=160, height=120)
        self.assertTrue(model.add_text(20, 20, "🔥😀", size=48, color=PaintColor.from_hex("#000000")))
        marked = False
        for y in range(10, 90):
            for x in range(10, 140):
                if _read_pixel(model.surface, x, y) != (255, 255, 255, 255):
                    marked = True
                    break
            if marked:
                break
        self.assertTrue(marked)

    def test_text_as_movable_selection_is_transparent(self) -> None:
        model = CanvasModel(width=200, height=120)
        self.assertTrue(
            model.add_text(30, 20, "Hola", size=36, color=PaintColor.from_hex("#000000"), as_selection=True)
        )
        self.assertIsNotNone(model.selection)
        assert model.selection is not None and model.selection.floating is not None
        # Corner of the floating surface should stay transparent (no black box).
        corner = _read_pixel(model.selection.floating, 0, 0)
        self.assertEqual(corner[3], 0)
        self.assertTrue(model.nudge_selection(8, 4))
        self.assertEqual(model.selection.x, 38)
        self.assertEqual(model.selection.y, 24)

    def test_selection_without_background(self) -> None:
        model = CanvasModel(width=80, height=80)
        model.secondary = PaintColor.from_hex("#FFFFFF")
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#00AA00")
        model.brush_size = 10
        model.begin_stroke(40, 40)
        model.end_stroke(40, 40)
        model.select_include_background = False
        model.tool = Tool.SELECT
        model.begin_stroke(20, 20)
        model.end_stroke(60, 60)
        # Drag to lift.
        model.begin_stroke(40, 40)
        model.continue_stroke(50, 45)
        model.end_stroke(50, 45)
        assert model.selection is not None and model.selection.floating is not None
        # Floating should have transparent corners (former white background).
        corner = _read_pixel(model.selection.floating, 0, 0)
        self.assertEqual(corner[3], 0)
        # Canvas corner of the original rect should keep white background.
        self.assertEqual(_read_pixel(model.surface, 21, 21)[:3], (255, 255, 255))

    def test_selection_resize_handles(self) -> None:
        model = CanvasModel(width=120, height=120)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#FF0000")
        model.brush_size = 16
        model.begin_stroke(40, 40)
        model.end_stroke(40, 40)
        model.tool = Tool.SELECT
        model.begin_stroke(20, 20)
        model.end_stroke(70, 70)
        assert model.selection is not None
        self.assertEqual(model.selection.handle_at(20, 20, slop=6), "nw")
        self.assertEqual(model.selection.handle_at(70, 70, slop=6), "se")
        old_w, old_h = model.selection.w, model.selection.h
        # Drag SE handle outward.
        model.pointer_slop = 8.0
        model.begin_stroke(70, 70)
        model.continue_stroke(90, 95)
        model.end_stroke(90, 95)
        assert model.selection is not None
        self.assertGreater(model.selection.w, old_w)
        self.assertGreater(model.selection.h, old_h)
        self.assertTrue(model.resize_selection(30, 24))
        self.assertEqual(model.selection.w, 30)
        self.assertEqual(model.selection.h, 24)

    def test_nudge_extrude_perforate(self) -> None:
        model = CanvasModel(width=80, height=80)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#112233")
        model.brush_size = 14
        model.begin_stroke(30, 30)
        model.end_stroke(30, 30)
        model.tool = Tool.SELECT
        model.begin_stroke(20, 20)
        model.end_stroke(50, 50)
        self.assertTrue(model.nudge_selection(5, -3))
        assert model.selection is not None
        self.assertEqual(model.selection.x, 25)
        self.assertEqual(model.selection.y, 17)
        self.assertTrue(model.extrude_selection(10, -8, steps=8))
        assert model.selection is not None
        self.assertGreater(model.selection.w, 30)
        self.assertTrue(model.perforate_selection(through_all=False))
        self.assertIsNone(model.selection)

    def test_shape_snaps_to_grid(self) -> None:
        model = CanvasModel(width=100, height=100)
        model.show_grid = True
        model.snap_to_grid = True
        model.grid_size = 20
        self.assertEqual(model.snap_point(14, 26), (20.0, 20.0))
        self.assertEqual(model.snap_point(31, 49), (40.0, 40.0))

        model.tool = Tool.RECT
        model.color = PaintColor.from_hex("#000000")
        model.brush_size = 2
        model.filled_shapes = False
        model.begin_stroke(14, 14)
        model.continue_stroke(53, 53)
        model.end_stroke(53, 53)
        # Corners should land on 20 and 60 grid lines.
        self.assertNotEqual(_read_pixel(model.surface, 20, 20)[:3], (255, 255, 255))

    def test_png_roundtrip(self) -> None:
        model = CanvasModel(width=32, height=32)
        model.tool = Tool.BRUSH
        model.color = PaintColor.from_hex("#0B3D4A")
        model.begin_stroke(8, 8)
        model.continue_stroke(20, 20)
        model.end_stroke(20, 20)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stroke.png"
            model.export_flat_surface().write_to_png(str(path))
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
