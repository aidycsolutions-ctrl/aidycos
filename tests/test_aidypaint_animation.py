"""Simulador de animación de AidyPaint. No necesita ventana GTK."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidypaint"))

from aidypaint.animation import (  # noqa: E402
    MODE_LOOP,
    MODE_ONCE,
    MODE_PINGPONG,
    AnimationModel,
    fit_size,
    gif_supported,
    load_gif_frames,
    natural_key,
    split_sheet,
)
from aidypaint.canvas import _read_pixel  # noqa: E402


def solid(width: int, height: int, rgb: tuple[float, float, float]) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*rgb)
    ctx.paint()
    surface.flush()
    return surface


RED = (1.0, 0.0, 0.0)
GREEN = (0.0, 1.0, 0.0)
BLUE = (0.0, 0.0, 1.0)


def model_with(*colors: tuple[float, float, float], size: int = 8) -> AnimationModel:
    model = AnimationModel()
    for i, color in enumerate(colors):
        model.add(solid(size, size, color), f"f{i + 1}")
    return model


class AnimationModelTests(unittest.TestCase):
    def test_add_move_duplicate_remove(self) -> None:
        model = model_with(RED, GREEN, BLUE)
        self.assertEqual([f.name for f in model.frames], ["f1", "f2", "f3"])
        self.assertEqual(model.current, 2)

        model.select(0)
        model.move(1)
        self.assertEqual([f.name for f in model.frames], ["f2", "f1", "f3"])
        self.assertEqual(model.current, 1)

        model.duplicate()
        self.assertEqual(len(model), 4)
        self.assertEqual(model.current, 2)
        self.assertIsNot(model.frames[2].surface, model.frames[1].surface)

        model.remove()
        self.assertEqual([f.name for f in model.frames], ["f2", "f1", "f3"])
        model.select(2)
        model.remove()
        self.assertEqual(model.current, 1)
        model.clear()
        self.assertEqual(len(model), 0)
        self.assertEqual(model.playback_order(), [])

    def test_playback_order_modes_and_holds(self) -> None:
        model = model_with(RED, GREEN, BLUE)
        model.mode = MODE_LOOP
        self.assertEqual(model.playback_order(), [0, 1, 2])
        model.mode = MODE_PINGPONG
        self.assertEqual(model.playback_order(), [0, 1, 2, 1])
        model.set_hold(3, 2)
        self.assertEqual(model.playback_order(), [0, 1, 2, 2, 2, 1])

        model.mode = MODE_LOOP
        model.set_hold(1, 2)
        self.assertEqual(model.step_position(2), 0)
        model.mode = MODE_ONCE
        self.assertIsNone(model.step_position(2))
        self.assertEqual(model.step_position(0), 1)

    def test_fps_is_clamped_and_duration(self) -> None:
        model = model_with(RED, GREEN, BLUE, GREEN)
        model.set_fps(100)
        self.assertEqual(model.fps, 30)
        model.set_fps(0)
        self.assertEqual(model.fps, 1)
        model.set_fps(2)
        self.assertAlmostEqual(model.duration_seconds(), 2.0)

    def test_render_onion_shows_previous_frame(self) -> None:
        model = model_with(RED, BLUE)
        target = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
        model.render(cairo.Context(target), 8, 8, 1, onion=False, checker=False)
        target.flush()
        self.assertEqual(_read_pixel(target, 4, 4), (0, 0, 255, 255))

        # Fotograma 2 transparente: con papel cebolla se ve el rojo del 1.
        model.replace(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8), 1)
        target = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
        model.render(cairo.Context(target), 8, 8, 1, onion=True, checker=False)
        target.flush()
        r, g, b, a = _read_pixel(target, 4, 4)
        self.assertGreater(r, 0)
        self.assertLess(a, 255)

    def test_stage_uses_largest_frame_and_centers(self) -> None:
        model = AnimationModel()
        model.add(solid(10, 10, RED))
        model.add(solid(4, 4, BLUE))
        self.assertEqual(model.size(), (10, 10))
        stage = model.stage_surface(1)
        self.assertEqual((stage.get_width(), stage.get_height()), (10, 10))
        self.assertEqual(_read_pixel(stage, 5, 5)[2], 255)
        self.assertEqual(_read_pixel(stage, 0, 0)[3], 0)

    def test_split_sheet(self) -> None:
        sheet = cairo.ImageSurface(cairo.FORMAT_ARGB32, 30, 10)
        ctx = cairo.Context(sheet)
        for i, color in enumerate((RED, GREEN, BLUE)):
            ctx.set_source_rgb(*color)
            ctx.rectangle(i * 10, 0, 10, 10)
            ctx.fill()
        sheet.flush()
        cells = split_sheet(sheet, 3, 1)
        self.assertEqual(len(cells), 3)
        self.assertEqual(_read_pixel(cells[1], 5, 5), (0, 255, 0, 255))
        self.assertEqual(_read_pixel(cells[2], 5, 5), (0, 0, 255, 255))

    def test_exports(self) -> None:
        model = model_with(RED, GREEN, BLUE)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            written = model.export_png_sequence(folder / "seq")
            self.assertEqual([p.name for p in written], ["fotograma_001.png", "fotograma_002.png", "fotograma_003.png"])
            cols, rows = model.export_spritesheet(folder / "sheet.png", columns=2)
            self.assertEqual((cols, rows), (2, 2))
            sheet = cairo.ImageSurface.create_from_png(str(folder / "sheet.png"))
            self.assertEqual((sheet.get_width(), sheet.get_height()), (16, 16))

            if gif_supported():
                model.set_fps(10)
                model.export_gif(folder / "anim.gif")
                frames, fps = load_gif_frames(folder / "anim.gif")
                self.assertEqual(len(frames), 3)
                self.assertEqual(fps, 10)
                r, g, b, _a = _read_pixel(frames[2][0], 4, 4)
                self.assertGreater(b, 200)
                self.assertLess(r, 60)

    def test_dirty_until_exported_and_index_of(self) -> None:
        model = AnimationModel()
        self.assertFalse(model.dirty)
        model.add(solid(8, 8, RED))
        model.add(solid(8, 8, GREEN))
        self.assertTrue(model.dirty)
        frame = model.frames[1]
        model.move(-1)
        self.assertEqual(model.index_of(frame), 0)
        self.assertIsNone(model.index_of(None))
        with tempfile.TemporaryDirectory() as tmp:
            model.export_png_sequence(Path(tmp))
        self.assertFalse(model.dirty)
        model.select(1)
        self.assertFalse(model.dirty)
        model.set_hold(2)
        self.assertTrue(model.dirty)
        model.clear()
        self.assertFalse(model.dirty)

    def test_canvas_reset_history(self) -> None:
        from aidypaint.canvas import CanvasModel, PaintColor, Tool

        canvas = CanvasModel(width=16, height=16)
        canvas.tool = Tool.BRUSH
        canvas.color = PaintColor.from_hex("#000000")
        canvas.begin_stroke(4, 4)
        canvas.end_stroke(4, 4)
        self.assertTrue(canvas.can_undo())
        canvas.reset_history()
        self.assertFalse(canvas.can_undo())
        self.assertFalse(canvas.can_redo())

    def test_helpers(self) -> None:
        self.assertEqual(fit_size(100, 50), (100, 50))
        self.assertEqual(fit_size(2560, 1280), (1280, 640))
        names = ["f10.png", "f2.png", "f1.png"]
        self.assertEqual(sorted(names, key=natural_key), ["f1.png", "f2.png", "f10.png"])


if __name__ == "__main__":
    unittest.main()
