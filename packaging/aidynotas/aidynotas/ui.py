"""Ventana del Bloc de notas."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from .branding import APP_NAME, apply_branding
from .document import Document, DocumentError, file_stamp, load, save
from .history import Edit, History
from .state import DEFAULT_SIZE, MAX_SIZE, MIN_SIZE, load_state, save_state

ENCODING_NAMES = {
    "utf-8": "UTF-8",
    "utf-8-sig": "UTF-8",
    "utf-16": "UTF-16",
    "cp1252": "Windows",
    "latin-1": "Latin-1",
}
_windows: list["NotesWindow"] = []


def _install_style() -> None:
    css = Gtk.CssProvider()
    css.load_from_data(
        b"""
        window.aidynotas, window.aidynotas label { color: #102027; }
        window.aidynotas { background: #F4F7F8; }
        .notes-header { background: #0B3D4A; padding: 6px 8px; }
        .notes-header button, .notes-header button label, .notes-header button image {
            background: transparent; color: #ffffff; border: none; box-shadow: none; text-shadow: none;
        }
        .notes-header button { padding: 4px 10px; border-radius: 6px; }
        .notes-header button:hover, .notes-header button:checked { background: rgba(255,255,255,0.18); }
        .notes-find, .notes-status { padding: 4px 8px; }
        .notes-status label { color: #5b6b73; font-size: 12px; }
        .notes-text, .notes-text text { background: #ffffff; color: #102027; caret-color: #0B3D4A; }
        .notes-text text selection { background: #3DDC97; color: #102027; }
        """
    )
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER
    )


class NotesWindow(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title=APP_NAME)
        self.set_default_size(820, 600)
        self.get_style_context().add_class("aidynotas")
        apply_branding(self)
        self.path: Path | None = None
        self.document = Document()
        self.history = History()
        self._replaying = False
        self.font_size, wrap = load_state()

        self.view = Gtk.TextView(left_margin=14, right_margin=14, top_margin=10, bottom_margin=10)
        self.view.set_monospace(True)
        self.view.get_style_context().add_class("notes-text")
        self._font_css = Gtk.CssProvider()
        self.view.get_style_context().add_provider(
            self._font_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        )
        self.buffer = self.view.get_buffer()

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        root.pack_start(self._build_header(wrap), False, False, 0)
        root.pack_start(self._build_find(), False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.add(self.view)
        root.pack_start(scroller, True, True, 0)
        root.pack_start(self._build_status(), False, False, 0)

        self.buffer.connect("insert-text", self._on_insert)
        self.buffer.connect("delete-range", self._on_delete)
        self.buffer.connect("begin-user-action", lambda *_: self.history.begin())
        self.buffer.connect("end-user-action", lambda *_: self.history.end())
        self.buffer.connect("modified-changed", lambda *_: self._refresh_title())
        self.buffer.connect("notify::cursor-position", lambda *_: self._refresh_status())
        self.buffer.connect("changed", lambda *_: self._refresh_status())
        self.view.connect("scroll-event", self._on_scroll)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", lambda *_: not self._may_discard())
        self.connect("destroy", self._on_destroy)
        self._set_wrap(wrap)
        self._set_size(self.font_size)
        self._refresh_title()
        self._refresh_status()
        _windows.append(self)
        self.show_all()
        self.find_bar.hide()
        self.view.grab_focus()

    # ------------------------------------------------------------- interfaz
    def _build_header(self, wrap: bool) -> Gtk.Box:
        header = Gtk.Box(spacing=2)
        header.get_style_context().add_class("notes-header")
        for label, tooltip, action in (
            ("Nuevo", "Ctrl+N", self.new),
            ("Abrir", "Ctrl+O", self.open_dialog),
            ("Guardar", "Ctrl+S", self.save),
            ("Guardar como", "Ctrl+Mayús+S", self.save_as),
            ("Buscar", "Ctrl+F", self.show_find),
        ):
            button = Gtk.Button(label=label, tooltip_text=tooltip, can_focus=False)
            button.connect("clicked", lambda _button, run=action: run())
            header.pack_start(button, False, False, 0)
        self.wrap_button = Gtk.ToggleButton(
            label="Ajustar línea", active=wrap, can_focus=False,
            tooltip_text="Partir las líneas largas para que quepan en la ventana",
        )
        self.wrap_button.connect("toggled", lambda button: self._set_wrap(button.get_active()))
        header.pack_end(self.wrap_button, False, False, 0)
        for label, tooltip, delta in (("A+", "Letra más grande", 1), ("A−", "Letra más pequeña", -1)):
            button = Gtk.Button(label=label, tooltip_text=tooltip, can_focus=False)
            button.connect("clicked", lambda _b, d=delta: self._set_size(self.font_size + d))
            header.pack_end(button, False, False, 0)
        return header

    def _build_find(self) -> Gtk.Box:
        self.find_bar = Gtk.Box(spacing=6)
        self.find_bar.get_style_context().add_class("notes-find")
        self.find_entry = Gtk.SearchEntry(placeholder_text="Buscar")
        self.find_entry.connect("activate", lambda *_: self.find())
        self.replace_entry = Gtk.Entry(placeholder_text="Reemplazar con")
        self.replace_entry.connect("activate", lambda *_: self.replace())
        self.find_bar.pack_start(self.find_entry, True, True, 0)
        for label, action in (("Anterior", lambda: self.find(forward=False)), ("Siguiente", self.find)):
            self._find_button(label, action)
        self.find_bar.pack_start(self.replace_entry, True, True, 0)
        for label, action in (
            ("Reemplazar", self.replace), ("Todo", self.replace_all), ("✕", self.hide_find)
        ):
            self._find_button(label, action)
        return self.find_bar

    def _find_button(self, label: str, action) -> None:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda *_: action())
        self.find_bar.pack_start(button, False, False, 0)

    def _build_status(self) -> Gtk.Box:
        bar = Gtk.Box(spacing=12)
        bar.get_style_context().add_class("notes-status")
        self.message = Gtk.Label(xalign=0)
        self.position = Gtk.Label(xalign=1)
        bar.pack_start(self.message, True, True, 0)
        bar.pack_end(self.position, False, False, 0)
        return bar

    def _refresh_title(self) -> None:
        name = self.path.name if self.path else "Sin título"
        mark = "• " if self.buffer.get_modified() else ""
        self.set_title(f"{mark}{name} — {APP_NAME}")

    def _refresh_status(self) -> None:
        cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        encoding = ENCODING_NAMES.get(self.document.encoding, self.document.encoding)
        self.position.set_text(
            f"Línea {cursor.get_line() + 1}, columna {cursor.get_line_offset() + 1}"
            f"   ·   {self.buffer.get_char_count()} caracteres   ·   {encoding}"
        )
        self.message.set_text("")

    def _set_wrap(self, wrap: bool) -> None:
        self.wrap = wrap
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if wrap else Gtk.WrapMode.NONE)

    def _set_size(self, size: int) -> None:
        self.font_size = max(MIN_SIZE, min(MAX_SIZE, size))
        self._font_css.load_from_data(f"textview {{ font-size: {self.font_size}pt; }}".encode())

    def _error(self, title: str, detail: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK, text=title,
        )
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    def _ask(self, title: str, detail: str, *buttons: tuple[str, int]) -> int:
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, text=title
        )
        dialog.format_secondary_text(detail)
        for label, response in buttons:
            dialog.add_button(label, response)
        dialog.set_default_response(buttons[-1][1])
        response = dialog.run()
        dialog.destroy()
        return response

    # ------------------------------------------------------------- archivos
    def text(self) -> str:
        return self.buffer.get_text(*self.buffer.get_bounds(), True)

    def _show(self, document: Document, path: Path | None) -> None:
        self.document = document
        self.path = path
        self._replaying = True
        self.buffer.set_text(document.text)
        self._replaying = False
        document.text = ""  # El texto vive en el buffer; no guardarlo dos veces.
        self.history.clear()
        self.buffer.set_modified(False)
        self.buffer.place_cursor(self.buffer.get_start_iter())
        self._refresh_title()
        self._refresh_status()

    def _is_blank(self) -> bool:
        return self.path is None and not self.buffer.get_modified()

    def new(self) -> None:
        NotesWindow()

    def open_path(self, path: Path) -> bool:
        if not path.exists():
            # «aidynotas lista.txt» con un nombre nuevo: se crea al guardar.
            self._show(Document(), path)
            return True
        try:
            document = load(path)
        except DocumentError as error:
            self._error(f"No se pudo abrir {path.name}", str(error))
            return False
        self._show(document, path)
        return True

    def open_dialog(self) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Abrir", transient_for=self, action=Gtk.FileChooserAction.OPEN, select_multiple=True
        )
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Abrir", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        if self.path:
            dialog.set_current_folder(str(self.path.parent))
        names = dialog.get_filenames() if dialog.run() == Gtk.ResponseType.OK else []
        dialog.destroy()
        open_files([Path(name) for name in names], self)

    def save(self) -> bool:
        return self._save_to(self.path) if self.path else self.save_as()

    def save_as(self) -> bool:
        dialog = Gtk.FileChooserDialog(
            title="Guardar como", transient_for=self, action=Gtk.FileChooserAction.SAVE
        )
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Guardar", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_do_overwrite_confirmation(True)
        if self.path:
            dialog.set_current_folder(str(self.path.parent))
        dialog.set_current_name(self.path.name if self.path else "Sin título.txt")
        name = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        return self._save_to(Path(name), chosen=True) if name else False

    def _save_to(self, path: Path, *, chosen: bool = False) -> bool:
        if not chosen and file_stamp(path) not in (None, self.document.stamp):
            answer = self._ask(
                f"{path.name} cambió en el disco",
                "Otro programa lo modificó después de abrirlo. Si guardas, se pierden esos cambios.",
                ("Cancelar", Gtk.ResponseType.CANCEL),
                ("Guardar de todos modos", Gtk.ResponseType.OK),
            )
            if answer != Gtk.ResponseType.OK:
                return False
        self.document.text = self.text()
        try:
            save(path, self.document)
        except DocumentError as error:
            self._error(f"No se pudo guardar {path.name}", str(error))
            return False
        finally:
            self.document.text = ""
        self.path = path
        self.buffer.set_modified(False)
        self._refresh_title()
        self._refresh_status()
        self.message.set_text("Guardado")
        return True

    def _may_discard(self) -> bool:
        if not self.buffer.get_modified():
            return True
        answer = self._ask(
            "¿Guardar los cambios?",
            f"Si no guardas, se pierde lo que escribiste en {self.path.name if self.path else 'esta nota'}.",
            ("No guardar", Gtk.ResponseType.NO),
            ("Cancelar", Gtk.ResponseType.CANCEL),
            ("Guardar", Gtk.ResponseType.YES),
        )
        return self.save() if answer == Gtk.ResponseType.YES else answer == Gtk.ResponseType.NO

    def _on_destroy(self, *_args) -> None:
        save_state(self.font_size, self.wrap)
        _windows.remove(self)
        if not _windows:
            Gtk.main_quit()

    # ------------------------------------------------------ deshacer / buscar
    def _on_insert(self, _buffer, location, text: str, _length: int) -> None:
        if not self._replaying:
            self.history.record(Edit(True, location.get_offset(), text))

    def _on_delete(self, buffer, start, end) -> None:
        if not self._replaying:
            self.history.record(Edit(False, start.get_offset(), buffer.get_text(start, end, True)))

    def _replay(self, edits: list[Edit]) -> None:
        self._replaying = True
        for edit in edits:
            start = self.buffer.get_iter_at_offset(edit.offset)
            if edit.insert:
                self.buffer.insert(start, edit.text)
                cursor = edit.offset + len(edit.text)
            else:
                end = self.buffer.get_iter_at_offset(edit.offset + len(edit.text))
                self.buffer.delete(start, end)
                cursor = edit.offset
            self.buffer.place_cursor(self.buffer.get_iter_at_offset(cursor))
        self._replaying = False
        self.view.scroll_mark_onscreen(self.buffer.get_insert())

    def undo(self) -> None:
        self._replay(self.history.undo())

    def redo(self) -> None:
        self._replay(self.history.redo())

    def show_find(self, *, replace: bool = False) -> None:
        self.find_bar.show()
        bounds = self.buffer.get_selection_bounds()
        if bounds and bounds[0].get_line() == bounds[1].get_line():
            self.find_entry.set_text(self.buffer.get_text(*bounds, True))
        (self.replace_entry if replace and self.find_entry.get_text() else self.find_entry).grab_focus()

    def hide_find(self) -> None:
        self.find_bar.hide()
        self.view.grab_focus()

    def _search(self, start, forward: bool):
        flags = Gtk.TextSearchFlags.CASE_INSENSITIVE | Gtk.TextSearchFlags.TEXT_ONLY
        search = start.forward_search if forward else start.backward_search
        return search(self.find_entry.get_text(), flags, None)

    def find(self, *, forward: bool = True) -> bool:
        if not self.find_entry.get_text():
            return False
        bounds = self.buffer.get_selection_bounds()
        cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        start = (bounds[1] if forward else bounds[0]) if bounds else cursor
        match = self._search(start, forward) or self._search(
            self.buffer.get_start_iter() if forward else self.buffer.get_end_iter(), forward
        )
        if not match:
            self.message.set_text("No se encontró")
            return False
        self.buffer.select_range(match[1], match[0])
        self.view.scroll_to_mark(self.buffer.get_insert(), 0.1, False, 0, 0)
        return True

    def replace(self) -> None:
        bounds = self.buffer.get_selection_bounds()
        wanted = self.find_entry.get_text()
        if wanted and bounds and self.buffer.get_text(*bounds, True).casefold() == wanted.casefold():
            self.buffer.begin_user_action()
            self.buffer.delete(*bounds)
            self.buffer.insert_at_cursor(self.replace_entry.get_text())
            self.buffer.end_user_action()
        self.find()

    def replace_all(self) -> None:
        if not self.find_entry.get_text():
            return
        count = 0
        replacement = self.replace_entry.get_text()
        self.buffer.begin_user_action()
        position = self.buffer.get_start_iter()
        while match := self._search(position, True):
            offset = match[0].get_offset()
            self.buffer.delete(*match)
            self.buffer.insert(self.buffer.get_iter_at_offset(offset), replacement)
            position = self.buffer.get_iter_at_offset(offset + len(replacement))
            count += 1
        self.buffer.end_user_action()
        self.message.set_text(f"{count} reemplazo{'' if count == 1 else 's'}")

    # -------------------------------------------------------------- teclado
    def _on_scroll(self, _view, event) -> bool:
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        _ok, _dx, dy = event.get_scroll_deltas()
        if event.direction == Gdk.ScrollDirection.UP or dy < 0:
            self._set_size(self.font_size + 1)
        elif event.direction == Gdk.ScrollDirection.DOWN or dy > 0:
            self._set_size(self.font_size - 1)
        return True

    def _on_key(self, _window, event) -> bool:
        if event.keyval == Gdk.KEY_Escape and self.find_bar.get_visible():
            self.hide_find()
            return True
        if event.keyval == Gdk.KEY_F3:
            self.find(forward=not event.state & Gdk.ModifierType.SHIFT_MASK)
            return True
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        shift = bool(modifiers & Gdk.ModifierType.SHIFT_MASK)
        if modifiers & ~Gdk.ModifierType.SHIFT_MASK != Gdk.ModifierType.CONTROL_MASK:
            return False
        key = Gdk.keyval_name(Gdk.keyval_to_lower(event.keyval)) or ""
        in_text = self.view.is_focus()
        actions = {
            "n": self.new,
            "o": self.open_dialog,
            "s": self.save_as if shift else self.save,
            "f": self.show_find,
            "h": lambda: self.show_find(replace=True),
            "w": self.close,
            "plus": lambda: self._set_size(self.font_size + 1),
            "equal": lambda: self._set_size(self.font_size + 1),
            "KP_Add": lambda: self._set_size(self.font_size + 1),
            "minus": lambda: self._set_size(self.font_size - 1),
            "KP_Subtract": lambda: self._set_size(self.font_size - 1),
            "0": lambda: self._set_size(DEFAULT_SIZE),
        }
        if in_text:
            actions["z"] = self.redo if shift else self.undo
            actions["y"] = self.redo
        action = actions.get(key)
        if action is None:
            return False
        action()
        return True


def open_files(paths: list[Path], window: NotesWindow | None = None) -> None:
    """Un archivo por ventana, aprovechando una ventana en blanco."""
    for path in paths:
        if window is not None and window._is_blank():
            window.open_path(path)
            continue
        fresh = NotesWindow()
        if not fresh.open_path(path) and len(_windows) > 1:
            fresh.destroy()


def run(paths: list[Path]) -> int:
    apply_branding()
    _install_style()
    open_files(paths, NotesWindow())
    Gtk.main()
    return 0
