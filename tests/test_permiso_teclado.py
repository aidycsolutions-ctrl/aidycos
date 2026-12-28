"""La mascota lee /dev/input: sin el grupo input no teclea, y el usuario no se entera."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

INSTALLER = Path(__file__).resolve().parents[1] / "scripts" / "install-debian-profile.sh"


def bloque() -> str:
    text = INSTALLER.read_text(encoding="utf-8")
    start = text.index("if getent group input ")
    return text[start:text.index("\nfi\n", start) + 4]


class PermisoTecladoTests(unittest.TestCase):
    def correr(self, grupos: str, sudo: str = "exit 0", sesion: str = "ana sudo") -> tuple[str, str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for nombre, cuerpo in {
                "getent": "exit 0",
                "id": f'if [ $# -gt 1 ]; then echo {grupos}; else echo {sesion}; fi',
                "sudo": f'echo "$*" >>"{base}/ordenes"; {sudo}',
            }.items():
                (base / nombre).write_text(f"#!/bin/sh\n{cuerpo}\n")
                (base / nombre).chmod(0o755)
            guion = f'set -euo pipefail\naidycos_pide() {{ echo "$1" >>"{base}/pide"; }}\n{bloque()}'
            r = subprocess.run(["bash", "-c", guion], text=True, capture_output=True, check=True,
                               env={"PATH": f"{base}:{os.environ['PATH']}", "USER": "ana"})
            lee = lambda n: (base / n).read_text().strip() if (base / n).exists() else ""
            return lee("ordenes"), lee("pide"), r.stderr

    def test_se_da_una_vez_y_pide_reiniciar(self) -> None:
        self.assertEqual(self.correr("ana sudo")[:2], ("usermod -aG input ana", "reiniciar"))

    def test_sigue_pidiendo_reiniciar_mientras_la_sesion_no_lo_tenga(self) -> None:
        self.assertEqual(self.correr("ana input sudo"), ("", "reiniciar", ""))

    def test_quien_ya_lo_tiene_no_nota_nada(self) -> None:
        self.assertEqual(self.correr("ana input sudo", sesion="ana input sudo"), ("", "", ""))

    def test_si_falla_avisa_y_la_actualizacion_sigue(self) -> None:
        _sudo, pide, error = self.correr("ana inputs", "exit 1")
        self.assertEqual(pide, "")
        self.assertIn("no seguirá el teclado", error)


if __name__ == "__main__":
    unittest.main()
