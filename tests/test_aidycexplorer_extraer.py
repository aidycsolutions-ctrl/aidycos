"""AidyCExplorer: extracción de archivos comprimidos."""

from __future__ import annotations

import gzip
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidycexplorer"))

from aidycexplorer import archives  # noqa: E402
from aidycexplorer.archives import (  # noqa: E402
    ArchiveError,
    Cancelled,
    Extraction,
    PasswordNeeded,
    archive_stem,
    extract,
    is_archive,
)

needs_bsdtar = unittest.skipUnless(shutil.which("bsdtar"), "falta bsdtar")
needs_7z = unittest.skipUnless(shutil.which("7z"), "falta 7z")
needs_any = unittest.skipUnless(shutil.which("bsdtar") or shutil.which("7z"), "falta bsdtar o 7z")


class ExtractTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "destino"
        self.dest.mkdir()

    def zip(self, name: str, files: dict[str, str]) -> Path:
        path = self.root / name
        with zipfile.ZipFile(path, "w") as target:
            for item, text in files.items():
                target.writestr(item, text)
        return path

    def assert_clean(self, *expected: str) -> None:
        self.assertEqual(sorted(os.listdir(self.dest)), sorted(expected))

    def test_names(self) -> None:
        for name in ("a.zip", "a.TAR.GZ", "a.tgz", "a.7z", "a.rar", "a.tar.zst", "nota.txt.gz"):
            self.assertTrue(is_archive(Path(name)), name)
        for name in ("a.txt", "a.docx", "a.deb", ".zip", "zip"):
            self.assertFalse(is_archive(Path(name)), name)
        self.assertEqual(archive_stem(Path("fotos.tar.gz")), "fotos")
        self.assertEqual(archive_stem(Path("v1.2.zip")), "v1.2")

    @needs_any
    def test_loose_files_get_a_folder_and_nothing_is_replaced(self) -> None:
        archive = self.zip("cosas v1.2.zip", {"a.txt": "a", "año/ñ.txt": "ñ"})
        first = extract(archive, self.dest)
        self.assertEqual(first, self.dest / "cosas v1.2")
        self.assertEqual((first / "año" / "ñ.txt").read_text(encoding="utf-8"), "ñ")
        self.assertEqual(extract(archive, self.dest).name, "cosas v1.2 (copia)")
        self.assertEqual(extract(archive, self.dest).name, "cosas v1.2 (copia 2)")
        self.assert_clean("cosas v1.2", "cosas v1.2 (copia)", "cosas v1.2 (copia 2)")

    @needs_any
    def test_single_folder_stays_as_is(self) -> None:
        archive = self.zip("descarga.zip", {"proyecto/a.txt": "a", "proyecto/b.txt": "b"})
        self.assertEqual(extract(archive, self.dest), self.dest / "proyecto")
        self.assert_clean("proyecto")

    def test_single_compressed_file(self) -> None:
        path = self.root / "nota.txt.gz"
        path.write_bytes(gzip.compress(b"hola"))
        self.assertEqual(extract(path, self.dest).read_bytes(), b"hola")
        self.assertEqual(extract(path, self.dest).name, "nota (copia).txt")
        path.write_bytes(b"basura")
        with self.assertRaisesRegex(ArchiveError, "dañado"):
            extract(path, self.dest)
        self.assert_clean("nota.txt", "nota (copia).txt")

    @needs_bsdtar
    def test_tar_with_read_only_folder(self) -> None:
        path = self.root / "ro.tar.xz"
        with tarfile.open(path, "w:xz") as target:
            folder = tarfile.TarInfo("ro")
            folder.type, folder.mode = tarfile.DIRTYPE, 0o555
            target.addfile(folder)
            info = tarfile.TarInfo("ro/a")
            info.size = 1
            target.addfile(info, io.BytesIO(b"a"))
        self.assertEqual((extract(path, self.dest) / "a").read_text(), "a")

    @needs_bsdtar
    def test_malicious_archives_cannot_escape(self) -> None:
        up = self.zip("sube.zip", {"../../fuera.txt": "x", "ok.txt": "x"})
        link = self.root / "enlace.tar"
        with tarfile.open(link, "w") as target:
            info = tarfile.TarInfo("l")
            info.type, info.linkname = tarfile.SYMTYPE, str(self.root)
            target.addfile(info)
            info = tarfile.TarInfo("l/fuera.txt")
            info.size = 1
            target.addfile(info, io.BytesIO(b"x"))
        for path in (up, link):
            with self.assertRaisesRegex(ArchiveError, "seguridad"):
                extract(path, self.dest)
        self.assert_clean()
        self.assertFalse((self.root / "fuera.txt").exists())

    @needs_any
    def test_damaged_archive_leaves_nothing(self) -> None:
        path = self.root / "roto.zip"
        path.write_bytes(self.zip("bien.zip", {"a.txt": "a" * 5000, "b.txt": "b"}).read_bytes()[:900])
        with self.assertRaises(ArchiveError):
            extract(path, self.dest)
        self.assert_clean()

    @needs_bsdtar
    def test_old_windows_names(self) -> None:
        path = self.zip("windows.zip", {"d/aXo.txt": "x"})
        path.write_bytes(path.read_bytes().replace(b"aXo", b"a\xa4o"))  # ñ en CP850
        self.assertTrue((extract(path, self.dest) / "año.txt").is_file())

    @needs_7z
    def test_passwords(self) -> None:
        (self.root / "secreto.txt").write_text("datos", encoding="utf-8")
        for name, extra in (("a.zip", []), ("b.zip", ["-mem=AES256"]), ("c.7z", []), ("d.7z", ["-mhe=on"])):
            # 7z no crea zip con contraseñas fuera de ASCII; en 7z sí valen.
            secret = "clave ñ" if name.endswith(".7z") else "clave 1"
            with self.subTest(name):
                subprocess.run(
                    ["7z", "a", f"-p{secret}", *extra, name, "secreto.txt"],
                    cwd=self.root, check=True, stdout=subprocess.DEVNULL, env=dict(os.environ, LC_ALL="C.UTF-8"),
                )
                path = self.root / name
                with self.assertRaises(PasswordNeeded) as caught:
                    extract(path, self.dest)
                self.assertFalse(caught.exception.wrong)
                with self.assertRaises(PasswordNeeded) as caught:
                    extract(path, self.dest, password="otra")
                self.assertTrue(caught.exception.wrong)
                self.assert_clean()
                result = extract(path, self.dest, password=secret)
                self.assertEqual(result.read_text(encoding="utf-8"), "datos")
                result.unlink()

    def test_cancel_kills_the_program_and_cleans(self) -> None:
        fake = self.root / "bsdtar"
        fake.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
        fake.chmod(0o755)
        archive = self.zip("a.zip", {"a": "a"})
        finished = threading.Event()
        got: list[object] = []

        def done(result, error) -> None:
            got.extend((result, error))
            finished.set()

        with mock.patch.object(archives.shutil, "which", lambda name: str(fake) if name == "bsdtar" else None):
            job = Extraction(archive, self.dest, done)
            job.start()
            job.cancel()
            self.assertTrue(finished.wait(5))
        self.assertIsNone(got[0])
        self.assertIsInstance(got[1], Cancelled)
        self.assert_clean()

    def test_missing_programs_are_explained(self) -> None:
        archive = self.zip("a.zip", {"a": "a"})
        rar = self.root / "a.rar"
        rar.write_bytes(b"x")
        with mock.patch.object(archives.shutil, "which", lambda _name: None):
            with self.assertRaisesRegex(ArchiveError, "7zip"):
                extract(archive, self.dest)
            with self.assertRaisesRegex(ArchiveError, "libarchive-tools"):
                extract(rar, self.dest)
        self.assert_clean()

    def test_installers_bring_the_programs(self) -> None:
        for name in ("scripts/install-debian-profile.sh", "scripts/lib-actualizar.sh",
                     "packaging/aidycexplorer/install.sh", "packaging/aidycexplorer/build-dist.sh"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("libarchive-tools", text)
            self.assertIn("7zip", text)


if __name__ == "__main__":
    unittest.main()
