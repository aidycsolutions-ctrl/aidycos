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



class GuidedDrawingTests(unittest.TestCase):
    """«Aprende a dibujar»: plantillas figura a figura."""

    @staticmethod
    def _drag(model: CanvasModel, box: tuple[float, float, float, float], jitter: float = 0.0) -> None:
        x0, y0, x1, y1 = box
        model.begin_stroke(x0 + jitter, y0 - jitter)
        model.continue_stroke(x1, y1)
        model.end_stroke(x1 - jitter, y1 + jitter)

    def test_templates_are_well_formed(self) -> None:
        from aidypaint.guide import GUIDE_TEMPLATES, GUIDE_TOOLS

        keys = [tpl.key for tpl in GUIDE_TEMPLATES]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue({"casa", "carro", "silla"} <= set(keys))
        for tpl in GUIDE_TEMPLATES:
            self.assertGreaterEqual(len(tpl.steps), 3, tpl.key)
            for step in tpl.steps:
                self.assertIn(step.tool, GUIDE_TOOLS, (tpl.key, step.name))
                Tool(step.tool)  # every guide tool exists in the toolbox
                for value, limit in ((step.x0, tpl.width), (step.x1, tpl.width), (step.y0, tpl.height), (step.y1, tpl.height)):
                    self.assertGreaterEqual(value, 0, (tpl.key, step.name))
                    self.assertLessEqual(value, limit, (tpl.key, step.name))
                if not step.is_line:
                    self.assertLess(step.x0, step.x1, (tpl.key, step.name))
                    self.assertLess(step.y0, step.y1, (tpl.key, step.name))
                self.assertEqual(PaintColor.from_hex(step.color).to_hex(), step.color.upper())

    def test_every_template_can_be_completed_by_dragging(self) -> None:
        from aidypaint.guide import GUIDE_TEMPLATES

        for tpl in GUIDE_TEMPLATES:
            model = CanvasModel(width=400, height=300)
            guide = model.start_guide(tpl)
            while not guide.finished:
                step = guide.current
                assert step is not None
                self.assertEqual(model.tool, step.tool)
                before = guide.index
                self._drag(model, guide.to_canvas(step), jitter=3.0)
                self.assertEqual(guide.index, before + 1, (tpl.key, step.name))
            self.assertEqual(model.tool, Tool.FILL)
            self.assertFalse(model.guide_active())
            self.assertEqual(guide.mood, "done")

    def test_house_first_piece_paints_wall_color(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        guide = model.start_guide(TEMPLATES_BY_KEY["casa"])
        x0, y0, x1, y1 = guide.to_canvas(guide.current)
        self._drag(model, (x0, y0, x1, y1))
        r, g, b, _a = _read_pixel(model.surface, int((x0 + x1) / 2), int((y0 + y1) / 2))
        self.assertEqual("#{:02X}{:02X}{:02X}".format(r, g, b), "#FFC90E")

    def test_coloring_book_mode_leaves_inside_white(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        guide = model.start_guide(TEMPLATES_BY_KEY["casa"], colored=False)
        x0, y0, x1, y1 = guide.to_canvas(guide.current)
        self._drag(model, (x0, y0, x1, y1))
        self.assertEqual(guide.index, 1)
        self.assertEqual(_read_pixel(model.surface, int((x0 + x1) / 2), int((y0 + y1) / 2)), (255, 255, 255, 255))
        self.assertNotEqual(_read_pixel(model.surface, int(x0), int((y0 + y1) / 2)), (255, 255, 255, 255))

    def test_far_drag_is_rejected_without_drawing(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        guide = model.start_guide(TEMPLATES_BY_KEY["casa"])
        undo_depth = len(model._undo)
        model.begin_stroke(2, 2)
        model.end_stroke(30, 30)
        self.assertEqual(guide.index, 0)
        self.assertEqual(guide.mood, "retry")
        self.assertEqual(len(model._undo), undo_depth)
        self.assertEqual(_read_pixel(model.surface, 15, 15), (255, 255, 255, 255))

        model.begin_stroke(100, 100)
        model.end_stroke(101, 101)  # a click, not a drag
        self.assertEqual(guide.index, 0)
        self.assertIn("arrastra", guide.feedback)

    def test_undo_redo_and_back_follow_the_steps(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        guide = model.start_guide(TEMPLATES_BY_KEY["carro"])
        self._drag(model, guide.to_canvas(guide.current))
        self._drag(model, guide.to_canvas(guide.current))
        self.assertEqual(guide.index, 2)

        model.undo()
        self.assertEqual(guide.index, 1)
        self.assertEqual(model.tool, guide.current.tool)
        model.redo()
        self.assertEqual(guide.index, 2)

        self.assertTrue(model.guide_back())
        self.assertEqual(guide.index, 1)
        self.assertTrue(model.can_redo())  # the piece was undone, not just skipped

    def test_help_skip_and_magnet(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        guide = model.start_guide(TEMPLATES_BY_KEY["silla"])
        self.assertTrue(model.guide_draw_for_me())
        self.assertEqual(guide.index, 1)
        self.assertTrue(model.guide_skip())
        self.assertEqual(guide.index, 2)

        # Magnet on: a sloppy drag lands exactly on the target.
        x0, y0, x1, y1 = guide.to_canvas(guide.current)
        model.begin_stroke(x0 + 6, y0 + 6)
        model.end_stroke(x1 - 6, y1 - 6)
        self.assertEqual(guide.index, 3)
        self.assertNotEqual(_read_pixel(model.surface, int(x0) + 2, int((y0 + y1) / 2)), (255, 255, 255, 255))

    def test_snap_is_off_while_guiding(self) -> None:
        from aidypaint.guide import TEMPLATES_BY_KEY

        model = CanvasModel(width=200, height=200)
        model.show_grid = True
        model.grid_size = 20
        self.assertTrue(model.snap_enabled())
        model.start_guide(TEMPLATES_BY_KEY["arbol"])
        self.assertFalse(model.snap_enabled())
        model.stop_guide()
        self.assertTrue(model.snap_enabled())

    def test_preview_and_overlay_render(self) -> None:
        import cairo

        from aidypaint.canvas import render_guide_preview
        from aidypaint.guide import GUIDE_TEMPLATES

        for tpl in GUIDE_TEMPLATES:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 120, 110)
            render_guide_preview(cairo.Context(surface), tpl, 120, 110, current=1)
        model = CanvasModel(width=200, height=200)
        model.start_guide(GUIDE_TEMPLATES[0])
        model.guide.pulse = 0.7
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
        model.paint_to_context(cairo.Context(surface))
        self.assertNotEqual(_read_pixel(surface, 1, 1)[3], 0)


if __name__ == "__main__":
    unittest.main()
