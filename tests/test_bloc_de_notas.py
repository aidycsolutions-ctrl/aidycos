import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidynotas"))

from aidynotas import mime  # noqa: E402
from aidynotas.cli import to_path  # noqa: E402
from aidynotas.document import Document, DocumentError, load, save  # noqa: E402
from aidynotas.history import Edit, History  # noqa: E402


class DocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def test_unchanged_files_are_saved_byte_for_byte(self) -> None:
        for data in (
            "año\nñandú\n".encode(),
            "año\r\nñandú\r\n".encode("cp1252"),
            b"\xef\xbb\xbfhola\r\n",
            "hola €\n".encode("utf-16"),
            b"",
        ):
            path = self.dir / "a.txt"
            path.write_bytes(data)
            document = load(path)
            self.assertNotIn("\r\n", document.text)
            save(path, document)
            self.assertEqual(path.read_bytes(), data)

    def test_character_outside_the_encoding_moves_to_utf8(self) -> None:
        path = self.dir / "a.txt"
        path.write_bytes("año".encode("cp1252"))
        document = load(path)
        document.text = "año 🎉"
        save(path, document)
        self.assertEqual(path.read_text(encoding="utf-8"), "año 🎉")

    def test_binary_files_and_folders_are_refused(self) -> None:
        path = self.dir / "a.bin"
        path.write_bytes(b"\x7fELF\0\0\1")
        for bad in (path, self.dir):
            with self.assertRaises(DocumentError):
                load(bad)

    def test_save_keeps_permissions_and_symlinks_and_leaves_no_temporaries(self) -> None:
        real = self.dir / "real.sh"
        real.write_text("a")
        real.chmod(0o750)
        link = self.dir / "link.sh"
        link.symlink_to(real)
        save(link, Document("b"))
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_text(), "b")
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o750)
        self.assertEqual(sorted(os.listdir(self.dir)), ["link.sh", "real.sh"])

    @unittest.skipIf(os.geteuid() == 0, "root ignora los permisos")
    def test_read_only_file_is_not_replaced(self) -> None:
        path = self.dir / "a.txt"
        path.write_text("a")
        path.chmod(0o444)
        with self.assertRaises(DocumentError):
            save(path, Document("b"))
        self.assertEqual(path.read_text(), "a")

    def test_file_uris(self) -> None:
        self.assertEqual(to_path("file:///tmp/mi%20nota.txt"), Path("/tmp/mi nota.txt"))


def _apply(text: str, edits: list[Edit]) -> str:
    for edit in edits:
        end = edit.offset if edit.insert else edit.offset + len(edit.text)
        text = text[: edit.offset] + (edit.text if edit.insert else "") + text[end:]
    return text


class HistoryTests(unittest.TestCase):
    def test_typing_is_undone_word_by_word(self) -> None:
        history = History()
        for offset, char in enumerate("hola mundo"):
            history.record(Edit(True, offset, char))
        text = _apply("hola mundo", history.undo())
        self.assertEqual(text, "hola ")
        self.assertEqual(_apply(text, history.redo()), "hola mundo")

    def test_backspace_and_groups(self) -> None:
        history = History()
        history.record(Edit(False, 2, "c"))
        history.record(Edit(False, 1, "b"))
        self.assertEqual(_apply("a", history.undo()), "abc")
        history.begin()
        history.record(Edit(False, 0, "uno"))
        history.record(Edit(True, 0, "dos"))
        history.end()
        self.assertEqual(_apply("dos", history.undo()), "uno")
        self.assertEqual(history.undo(), [])


class ProfileTests(unittest.TestCase):
    def test_mime_respects_the_chosen_program(self) -> None:
        text = "[Default Applications]\ntext/plain=code.desktop\n\n[Added Associations]\ntext/markdown=x.desktop\n"
        updated = mime.render(text)
        self.assertIn("text/plain=code.desktop", updated)
        self.assertNotIn("text/plain=aidynotas.desktop", updated)
        self.assertLess(updated.index("text/markdown=aidynotas"), updated.index("[Added"))
        self.assertEqual(mime.render(updated), updated)
        self.assertEqual(mime.clear(updated), text)

    def test_profile_wires_the_app(self) -> None:
        installer = (ROOT / "scripts/install-debian-profile.sh").read_text(encoding="utf-8")
        uninstaller = (ROOT / "scripts/uninstall-debian-profile.sh").read_text(encoding="utf-8")
        self.assertIn("\ninstall_aidynotas\n", installer)
        for item in ("/usr/local/bin/aidynotas", "aidynotas.desktop", "/opt/aidyc/aidynotas", "clear_notes_mime"):
            self.assertIn(item, uninstaller)


if __name__ == "__main__":
    unittest.main()
