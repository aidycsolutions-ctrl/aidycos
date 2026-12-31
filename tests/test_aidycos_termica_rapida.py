"""Marca unidir de CUPS para la térmica: detecta el USB y se puede deshacer."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    loader = SourceFileLoader(
        "aidycos_termica_rapida", str(ROOT / "scripts" / "aidycos-termica-rapida")
    )
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class TermicaRapidaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = _load()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "usb"
        self.root.mkdir()
        self.quirks = Path(temp.name) / "aidycos.usb-quirks"

    def add(self, port: str, vendor: str, product: str, cls: str = "07") -> None:
        for path, data in (
            (self.root / port, {"idVendor": vendor, "idProduct": product, "product": "POS-58"}),
            (self.root / f"{port}:1.0", {"bInterfaceClass": cls}),
        ):
            path.mkdir()
            for name, value in data.items():
                (path / name).write_text(value + "\n")

    def run_main(self, *args: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return self.module.main(list(args), root=self.root, quirks=self.quirks)

    def test_activates_only_the_thermal_and_can_be_undone(self) -> None:
        self.add("1-1", "03f0", "1234")
        self.add("1-2", "8087", "0aaa", cls="e0")
        self.add("1-3", "0483", "070b")
        self.assertEqual(self.run_main(), 0)
        self.assertFalse(self.quirks.exists())
        self.assertEqual(self.run_main("activar"), 0)
        self.assertEqual(self.quirks.read_text().splitlines()[-1], "0x0483 0x070b unidir")
        self.assertEqual(self.run_main("quitar"), 0)
        self.assertFalse(self.quirks.exists())

    def test_delay_close_and_several_printers(self) -> None:
        self.assertEqual(self.run_main("activar", "--id", "0483:070B"), 0)
        self.assertEqual(self.run_main("activar", "--id", "0x0416:0x5011", "--cerrar-lento"), 0)
        self.assertEqual(
            self.quirks.read_text().splitlines()[1:],
            ["0x0483 0x070b unidir", "0x0416 0x5011 unidir delay-close"],
        )
        # Volver a activar cambia la marca de esa térmica, sin repetirla.
        self.assertEqual(self.run_main("activar", "--id", "0416:5011"), 0)
        self.assertEqual(self.quirks.read_text().splitlines()[-1], "0x0416 0x5011 unidir")
        self.assertEqual(len(self.quirks.read_text().splitlines()), 3)
        self.add("1-1", "0416", "5011")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.module.main([], root=self.root, quirks=self.quirks)
        self.assertIn("Ya está activado (unidir).", out.getvalue())

    def test_does_not_guess(self) -> None:
        self.assertEqual(self.run_main("activar"), 1)
        self.add("1-1", "0483", "070b")
        self.add("1-2", "0416", "5011")
        self.assertEqual(self.run_main("activar"), 1)
        self.assertEqual(self.run_main("activar", "--id", "nada"), 2)
        self.assertFalse(self.quirks.exists())
        self.assertEqual(self.run_main("activar", "--id", "0416:5011"), 0)


if __name__ == "__main__":
    unittest.main()
