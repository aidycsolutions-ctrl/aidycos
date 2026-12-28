"""AidyCExplorer file operations and profile wiring."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidycexplorer"))

from aidycexplorer.fs import (  # noqa: E402
    content_type_for,
    copy_entry,
    drop_sources,
    format_clock,
    describe_folder_size,
    file_uris,
    folder_size,
    friendly_mtime,
    gnome_copied_files_payload,
    human_size,
    is_image_path,
    kind_label,
    list_directory,
    list_trash,
    make_directory,
    media_kind,
    media_playlist,
    move_to_trash,
    parse_location,
    paths_from_uris,
    rename_entry,
    resolve_start,
    restore_trash,
    starts_with,
    user_places,
    validate_name,
)
from aidycexplorer.sizes import FolderSizer  # noqa: E402
from aidycexplorer.mime import clear_directory_handler, set_directory_handler  # noqa: E402


class ExplorerFsTests(unittest.TestCase):
    def test_image_helpers(self) -> None:
        self.assertTrue(is_image_path(Path("foto.JPG")))
        self.assertTrue(is_image_path(Path("/tmp/a.webp")))
        self.assertFalse(is_image_path(Path("nota.txt")))
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "docs"
            folder.mkdir()
            self.assertEqual(content_type_for(folder), "inode/directory")
            note = folder / "hola.txt"
            note.write_text("x", encoding="utf-8")
            self.assertTrue(content_type_for(note).startswith("text/"))
            photo = folder / "foto.png"
            photo.write_bytes(b"\x89PNG\r\n\x1a\n")
            self.assertEqual(content_type_for(photo), "image/png")

    def test_lists_folders_first_and_hides_dotfiles(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "b.txt").write_text("hola", encoding="utf-8")
            (root / "A").mkdir()
            (root / ".secret").write_text("x", encoding="utf-8")
            visible = [entry.name for entry in list_directory(root)]
            self.assertEqual(visible, ["A", "b.txt"])
            hidden = [entry.name for entry in list_directory(root, show_hidden=True)]
            self.assertIn(".secret", hidden)
            self.assertEqual(human_size(1536), "1.5 KB")

    def test_starts_with_ignores_case_and_accents_but_not_enye(self) -> None:
        self.assertTrue(starts_with("Álbum", "a"))
        self.assertTrue(starts_with("factura.pdf", "FAC"))
        self.assertTrue(starts_with("Ñandú", "ñ"))
        self.assertFalse(starts_with("Ñandú", "n"))
        self.assertFalse(starts_with("mi factura.pdf", "f"))

    def test_friendly_dates_for_the_list(self) -> None:
        now = datetime(2026, 12, 25, 18, 30)
        self.assertEqual(friendly_mtime(datetime(2026, 12, 25, 9, 5).timestamp(), now), "Hoy 09:05")
        self.assertEqual(friendly_mtime(datetime(2026, 12, 24, 23, 59).timestamp(), now), "Ayer 23:59")
        self.assertEqual(friendly_mtime(datetime(2026, 3, 3, 8, 0).timestamp(), now), "3 mar 08:00")
        self.assertEqual(friendly_mtime(datetime(2024, 11, 7, 8, 0).timestamp(), now), "7 nov 2024")
        self.assertEqual(friendly_mtime(0, now), "")

    def test_kind_labels_are_readable(self) -> None:
        self.assertEqual(kind_label(Path("Fotos"), True), "Carpeta")
        self.assertEqual(kind_label(Path("playa.JPG")), "Imagen JPG")
        self.assertEqual(kind_label(Path("tema.mp3")), "Audio MP3")
        self.assertEqual(kind_label(Path("clase.mkv")), "Vídeo MKV")
        self.assertEqual(kind_label(Path("factura.pdf")), "Documento PDF")
        self.assertEqual(kind_label(Path("ventas.xlsx")), "Hoja de cálculo")
        self.assertEqual(kind_label(Path("respaldo.tar.gz")), "Archivo comprimido")
        self.assertEqual(kind_label(Path("Makefile")), "Archivo")
        self.assertEqual(kind_label(Path("datos.qzx")), "Archivo QZX")

    def test_folder_size_counts_everything_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Proyecto"
            (root / "src" / "deep").mkdir(parents=True)
            (root / "a.bin").write_bytes(b"x" * 1000)
            (root / ".oculto").write_bytes(b"x" * 24)
            (root / "src" / "deep" / "b.bin").write_bytes(b"x" * 3000)
            os.link(root / "a.bin", root / "src" / "enlace-duro.bin")
            (root / "atajo").symlink_to(Path(temp))  # no se sigue
            result = folder_size(root)
            self.assertEqual(result.size, 4024 + len(os.readlink(root / "atajo").encode()))
            self.assertEqual(result.files, 4)  # a, .oculto, b y el symlink
            self.assertEqual(result.folders, 2)
            self.assertTrue(result.complete)
            self.assertIn("4 archivos", describe_folder_size(result))

    def test_folder_size_stops_when_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for index in range(600):
                (root / f"f{index}").write_bytes(b"x")
            result = folder_size(root, cancelled=lambda: True)
            self.assertFalse(result.complete)
            self.assertLess(result.files, 600)
            self.assertFalse(folder_size(root / "no-existe").complete)

    def test_folder_sizer_reports_in_background_and_resets(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, size in (("uno", 10), ("dos", 20)):
                (root / name).mkdir()
                (root / name / "f").write_bytes(b"x" * size)
            done = threading.Event()
            got: dict[str, int] = {}

            def notify(path: str, result) -> None:
                got[Path(path).name] = result.size
                if len(got) == 2:
                    done.set()

            sizer = FolderSizer(notify)
            sizer.queue_all([root / "uno", root / "dos"])
            self.assertTrue(done.wait(5))
            self.assertEqual(got, {"uno": 10, "dos": 20})
            self.assertEqual(sizer.get(root / "dos").size, 20)
            self.assertEqual(sizer.queue_all([root / "uno"]), [])  # ya medida
            sizer.forget()
            self.assertIsNone(sizer.get(root / "uno"))

            # Una medición abandonada (cambio de carpeta) no se publica.
            gate = threading.Event()
            started = threading.Event()

            def slow(path, cancelled):
                started.set()
                gate.wait(5)
                return folder_size(path, cancelled=cancelled)

            reported: list[str] = []
            slow_sizer = FolderSizer(lambda path, _r: reported.append(path), compute=slow)
            slow_sizer.focus(root / "uno")
            self.assertTrue(started.wait(5))
            slow_sizer.reset()
            gate.set()
            slow_sizer.queue_all([root / "dos"])
            deadline = threading.Event()
            for _ in range(50):
                if reported:
                    break
                deadline.wait(0.1)
            self.assertEqual(reported, [str(root / "dos")])
            slow_sizer.close()
            sizer.close()

    def test_drag_uris_become_local_paths(self) -> None:
        uris = [
            "file:///home/ana/Mis%20fotos/playa.jpg",
            "file://localhost/tmp/a.txt",
            "https://example.com/x.png",
            "# comentario",
            "",
        ]
        self.assertEqual(
            paths_from_uris(uris),
            [Path("/home/ana/Mis fotos/playa.jpg"), Path("/tmp/a.txt")],
        )

    def test_clipboard_payload_for_other_apps(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            photo = root / "foto.png"
            note = root / "nota.txt"
            photo.write_bytes(b"\x89PNG\r\n\x1a\n")
            note.write_text("hola", encoding="utf-8")
            uris = file_uris([photo, note])
            self.assertEqual(uris, [photo.resolve().as_uri(), note.resolve().as_uri()])
            body = gnome_copied_files_payload([photo, note], "copy").decode("utf-8")
            self.assertTrue(body.startswith("copy\n"))
            self.assertIn(photo.resolve().as_uri(), body)
            cut = gnome_copied_files_payload([note], "cut").decode("utf-8")
            self.assertTrue(cut.startswith("cut\n"))
            with self.assertRaises(ValueError):
                gnome_copied_files_payload([note], "paste")

    def test_drop_skips_same_folder_and_own_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "carpeta"
            (folder / "dentro").mkdir(parents=True)
            note = root / "nota.txt"
            note.write_text("x", encoding="utf-8")
            other = root / "otra"
            other.mkdir()
            self.assertEqual(drop_sources([note, folder], other), [note, folder])
            self.assertEqual(drop_sources([note], root), [])
            self.assertEqual(drop_sources([folder], folder), [])
            self.assertEqual(drop_sources([folder], folder / "dentro"), [])

    def test_media_files_and_playlist(self) -> None:
        self.assertEqual(media_kind(Path("cancion.MP3")), "audio")
        self.assertEqual(media_kind(Path("peli.mkv")), "video")
        self.assertIsNone(media_kind(Path("nota.txt")))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("b.mp3", "a.ogg", "c.mp4", "nota.txt", ".oculto.mp3"):
                (root / name).write_bytes(b"")
            (root / "carpeta.mp3").mkdir()
            playlist, index = media_playlist(root / "b.mp3")
            self.assertEqual([item.name for item in playlist], ["a.ogg", "b.mp3", "c.mp4"])
            self.assertEqual(index, 1)
        self.assertEqual(format_clock(65), "1:05")
        self.assertEqual(format_clock(3725), "1:02:05")
        self.assertEqual(format_clock(None), "--:--")

    def test_installer_brings_player_codecs(self) -> None:
        installer = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        for package in ("gstreamer1.0-gtk3", "gstreamer1.0-libav", "gir1.2-gstreamer-1.0"):
            self.assertIn(package, installer)

    def test_copy_rename_and_refuse_invalid_names(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "nota.txt"
            source.write_text("abc", encoding="utf-8")
            other = root / "otra"
            other.mkdir()
            copied = copy_entry(source, other)
            self.assertEqual(copied.read_text(encoding="utf-8"), "abc")
            again = copy_entry(source, root)
            self.assertEqual(again.name, "nota (copia).txt")
            renamed = rename_entry(copied, "final.txt")
            self.assertTrue(renamed.is_file())
            with self.assertRaises(ValueError):
                validate_name("../etc")
            with self.assertRaises(ValueError):
                make_directory(root, "")

    def test_trash_roundtrip_restores_original_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trash = root / "Trash"
            folder = root / "docs"
            folder.mkdir()
            original = folder / "informe.txt"
            original.write_text("datos", encoding="utf-8")
            move_to_trash(original, trash)
            self.assertFalse(original.exists())
            items = list_trash(trash)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].name, "informe.txt")
            self.assertEqual(items[0].origin, str(original))
            restored = restore_trash(items[0].trash_name, trash)
            self.assertEqual(restored, original)
            self.assertEqual(restored.read_text(encoding="utf-8"), "datos")

    def test_locations_and_places(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "Escritorio").mkdir()
            (home / ".config").mkdir()
            (home / ".config" / "user-dirs.dirs").write_text(
                'XDG_DESKTOP_DIR="$HOME/Escritorio"\n',
                encoding="utf-8",
            )
            labels = [label for label, _path in user_places(home)]
            self.assertEqual(labels[0], "Inicio")
            self.assertIn("Escritorio", labels)
            mode, path = parse_location(f"file://{home}/Escritorio", home=home)
            self.assertEqual(mode, "path")
            self.assertEqual(path, home / "Escritorio")
            self.assertEqual(parse_location("papelera", home=home)[0], "trash")
            note = home / "nota.txt"
            note.write_text("x", encoding="utf-8")
            start_mode, start, selected = resolve_start([str(note)], home=home)
            self.assertEqual(start_mode, "path")
            self.assertEqual(start, home)
            self.assertEqual(selected, "nota.txt")

    def test_mime_handler_replaces_previous_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "mimeapps.list"
            path.write_text(
                "[Default Applications]\ninode/directory=thunar.desktop\ntext/plain=foot.desktop\n",
                encoding="utf-8",
            )
            self.assertTrue(set_directory_handler(path))
            text = path.read_text(encoding="utf-8")
            self.assertIn("inode/directory=aidycexplorer.desktop", text)
            self.assertNotIn("thunar.desktop", text)
            self.assertIn("text/plain=foot.desktop", text)
            self.assertFalse(set_directory_handler(path))
            self.assertTrue(clear_directory_handler(path))
            cleared = path.read_text(encoding="utf-8")
            self.assertNotIn("aidycexplorer.desktop", cleared)
            self.assertIn("text/plain=foot.desktop", cleared)

    def test_profile_ships_explorer_to_every_machine(self) -> None:
        installer = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        uninstaller = (ROOT / "scripts" / "uninstall-debian-profile.sh").read_text(encoding="utf-8")
        updater = (ROOT / "scripts" / "aidycos-update").read_text(encoding="utf-8")
        icon = ROOT / "packaging" / "aidycexplorer" / "aidycexplorer.png"
        self.assertIn("install_aidycexplorer", installer)
        self.assertIn('FILE_MANAGER = "aidycexplorer"', (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8"))
        self.assertIn("set_directory_handler", installer)
        self.assertIn("/usr/local/bin/aidycexplorer", uninstaller)
        self.assertIn("aidycexplorer.desktop", uninstaller)
        self.assertIn("clear_explorer_mime", uninstaller)
        self.assertIn('if [[ ! -f "\\${INSTALLER}" ]]; then', updater)
        self.assertNotIn('if [[ ! -x "\\${INSTALLER}" ]]; then', updater)
        self.assertEqual(icon.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


if __name__ == "__main__":
    unittest.main()
