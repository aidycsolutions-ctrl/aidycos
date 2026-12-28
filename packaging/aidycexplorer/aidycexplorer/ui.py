"""GTK file manager window."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .archives import ArchiveError, Cancelled, Extraction, PasswordNeeded, is_archive
from .branding import apply_branding, load_logo_pixbuf
from .sizes import FolderSizer
from .fs import (
    DirEntry,
    FolderSize,
    content_type_for,
    copy_entry,
    describe_folder_size,
    delete_path,
    delete_trash_item,
    drop_sources,
    file_uris,
    friendly_mtime,
    gnome_copied_files_payload,
    human_size,
    icon_name_for,
    is_image_path,
    kind_label,
    list_directory,
    list_trash,
    make_directory,
    media_kind,
    move_entry,
    move_to_trash,
    parse_location,
    paths_from_uris,
    rename_entry,
    resolve_start,
    restore_trash,
    starts_with,
    user_places,
)

# Paleta: fondo azul petróleo muy oscuro con el cian de la marca como acento.
# Los pares texto/fondo superan 7:1 de contraste (4.5:1 en lo secundario).
BG = "#0F171C"  # zona de archivos
SURFACE = "#152129"  # barra, lateral, panel de detalles
RAISED = "#1D2C36"  # botones
HOVER = "#263A47"
PRESSED = "#0C1418"
BORDER = "#263744"
FIELD = "#0B1216"  # entradas y barra de ruta
INK = "#E8F2F6"
MUTED = "#9DB0B9"
FAINT = "#5E727C"
CYAN = "#19D3F5"
CYAN_HOVER = "#55E0F8"
CYAN_INK = "#03222B"  # texto sobre cian
SELECT = "#0F4C5C"
SELECT_FOCUS = "#11627A"
DANGER = "#D64545"
DANGER_HOVER = "#E25B5B"

# ListStore columns
COL_ICON = 0
COL_NAME = 1
COL_SIZE = 2
COL_MTIME = 3
COL_PATH = 4
COL_IS_DIR = 5
COL_TRASH = 6
COL_ORIGIN = 7
COL_PIXBUF = 8
COL_KIND = 9
COL_BYTES = 10

ICON_VIEW_SIZE = 64
THUMB_SIZE = 80
LIST_ICON_SIZE = 24
PREVIEW_MAX = 232
PREVIEW_ICON = 96
TYPING_PAUSE = 1.0  # segundos; después, otra letra empieza un filtro nuevo

_CLIP_URIS, _CLIP_GNOME, _CLIP_TEXT = 0, 1, 2
_CLIPBOARD_TARGETS = [
    Gtk.TargetEntry.new("text/uri-list", 0, _CLIP_URIS),
    Gtk.TargetEntry.new("x-special/gnome-copied-files", 0, _CLIP_GNOME),
    Gtk.TargetEntry.new("text/plain", 0, _CLIP_TEXT),
    Gtk.TargetEntry.new("text/plain;charset=utf-8", 0, _CLIP_TEXT),
    Gtk.TargetEntry.new("UTF8_STRING", 0, _CLIP_TEXT),
]

PLACE_ICONS = {
    "Inicio": "user-home-symbolic",
    "Escritorio": "user-desktop-symbolic",
    "Documentos": "folder-documents-symbolic",
    "Descargas": "folder-download-symbolic",
    "Imágenes": "folder-pictures-symbolic",
    "Música": "folder-music-symbolic",
    "Vídeos": "folder-videos-symbolic",
}


def _install_style() -> None:
    _prefer_aidycos_icons()
    css = Gtk.CssProvider()
    css.load_from_data(
        f"""
        .aidycexplorer {{ background-color: {BG}; color: {INK}; }}
        .aidycexplorer label {{ color: {INK}; }}
        .aidycexplorer .titlebar, .aidycexplorer headerbar {{
            background: {SURFACE};
            color: {INK};
            border-bottom: 1px solid {BORDER};
            box-shadow: none;
        }}

        /* Barra superior */
        .explorer-toolbar {{
            background: {SURFACE};
            border-bottom: 1px solid {BORDER};
            padding: 8px 10px;
        }}
        .aidycexplorer button {{
            background-image: none;
            background-color: {RAISED};
            color: {INK};
            border: 1px solid {BORDER};
            border-radius: 8px;
            box-shadow: none;
            text-shadow: none;
            -gtk-icon-shadow: none;
            min-height: 30px;
            min-width: 30px;
            padding: 0 7px;
            transition: background-color 120ms ease-out, border-color 120ms ease-out;
        }}
        .aidycexplorer button label, .aidycexplorer button image {{ color: inherit; }}
        .aidycexplorer button:hover {{ background-color: {HOVER}; border-color: #35505F; }}
        .aidycexplorer button:active {{ background-color: {PRESSED}; }}
        .aidycexplorer button:disabled {{
            background-color: {SURFACE};
            color: {FAINT};
            border-color: {BORDER};
        }}
        .aidycexplorer button:checked {{
            background-color: {CYAN};
            border-color: {CYAN};
            color: {CYAN_INK};
        }}
        .aidycexplorer button:checked:hover {{ background-color: {CYAN_HOVER}; border-color: {CYAN_HOVER}; }}
        .aidycexplorer button:focus {{ border-color: {CYAN}; }}
        .aidycexplorer .linked > button {{ border-radius: 0; border-right-width: 0; }}
        .aidycexplorer .linked > button:first-child {{ border-radius: 8px 0 0 8px; }}
        .aidycexplorer .linked > button:last-child {{ border-radius: 0 8px 8px 0; border-right-width: 1px; }}

        .aidycexplorer button.suggested-action {{
            background-color: {CYAN};
            border-color: {CYAN};
            color: {CYAN_INK};
            font-weight: bold;
        }}
        .aidycexplorer button.suggested-action:hover {{ background-color: {CYAN_HOVER}; border-color: {CYAN_HOVER}; }}
        .aidycexplorer button.destructive-action {{
            background-color: {DANGER};
            border-color: {DANGER};
            color: #FFFFFF;
            font-weight: bold;
        }}
        .aidycexplorer button.destructive-action:hover {{ background-color: {DANGER_HOVER}; border-color: {DANGER_HOVER}; }}

        .aidycexplorer entry {{
            background-image: none;
            background-color: {FIELD};
            color: {INK};
            border: 1px solid {BORDER};
            border-radius: 8px;
            box-shadow: none;
            min-height: 30px;
            padding: 0 10px;
            caret-color: {CYAN};
        }}
        .aidycexplorer entry image {{ color: {MUTED}; }}
        .aidycexplorer entry:focus {{ border-color: {CYAN}; box-shadow: inset 0 0 0 1px {CYAN}; }}
        .aidycexplorer entry selection {{ background-color: {SELECT_FOCUS}; color: #FFFFFF; }}

        /* Barra de ruta con migas */
        .explorer-pathbar {{
            background-color: {FIELD};
            border: 1px solid {BORDER};
            border-radius: 8px;
            padding: 0 2px;
        }}
        .explorer-pathbar button.crumb {{
            background-color: transparent;
            border-color: transparent;
            color: {MUTED};
            min-height: 26px;
            margin: 2px 0;
            padding: 0 8px;
            border-radius: 6px;
        }}
        .explorer-pathbar button.crumb:hover {{ background-color: {HOVER}; color: {INK}; }}
        .explorer-pathbar button.crumb.current {{ color: {INK}; font-weight: bold; }}
        .explorer-pathbar label.crumb-sep {{ color: {FAINT}; }}
        .explorer-pathbar button.crumb-edit {{
            background-color: transparent;
            border-color: transparent;
            color: {FAINT};
            min-height: 26px;
            margin: 2px 0;
        }}
        .explorer-pathbar button.crumb-edit:hover {{ background-color: {HOVER}; color: {INK}; }}

        /* Barra lateral */
        .explorer-sidebar, .explorer-sidebar list {{ background-color: {SURFACE}; }}
        .explorer-sidebar {{ border-right: 1px solid {BORDER}; }}
        .explorer-sidebar list {{ padding: 4px 0 10px; }}
        .explorer-sidebar row {{
            margin: 1px 8px;
            padding: 7px 10px;
            border-radius: 8px;
            color: {INK};
            outline: none;
        }}
        .explorer-sidebar row image {{ color: {MUTED}; }}
        .explorer-sidebar row:hover {{ background-color: {HOVER}; }}
        .explorer-sidebar row:selected {{ background-color: {SELECT}; }}
        .explorer-sidebar row:selected image {{ color: {CYAN}; }}
        .explorer-sidebar row:selected label {{ color: #FFFFFF; font-weight: bold; }}
        .explorer-sidebar row:drop(active) {{ box-shadow: inset 0 0 0 2px {CYAN}; }}
        .explorer-sidebar .places-header {{
            color: {MUTED};
            font-size: 0.8em;
            font-weight: bold;
            letter-spacing: 1px;
            padding: 14px 18px 6px;
        }}

        /* Lista e iconos */
        .aidycexplorer treeview.view, .aidycexplorer iconview.view {{
            background-color: {BG};
            color: {INK};
        }}
        .aidycexplorer treeview.view:selected,
        .aidycexplorer iconview.view:selected {{
            background-color: {SELECT};
            color: #FFFFFF;
        }}
        .aidycexplorer treeview.view:selected:focus,
        .aidycexplorer iconview.view:selected:focus {{ background-color: {SELECT_FOCUS}; }}
        .aidycexplorer iconview.view:selected {{ border-radius: 10px; }}
        .aidycexplorer treeview.view.dnd {{ border: 2px solid {CYAN}; }}
        .aidycexplorer treeview header button {{
            background-color: {BG};
            color: {MUTED};
            border: none;
            border-bottom: 1px solid {BORDER};
            border-radius: 0;
            min-height: 0;
            padding: 6px 10px;
            font-weight: bold;
        }}
        .aidycexplorer treeview header button:hover {{ background-color: {SURFACE}; color: {INK}; }}
        .aidycexplorer treeview header button:not(:last-child) {{ border-right: 1px solid {BORDER}; }}

        /* Estado vacío */
        .explorer-empty {{ background-color: {BG}; }}
        .explorer-empty image {{ color: {FAINT}; }}
        .explorer-empty .empty-title {{ font-size: 1.25em; font-weight: bold; }}
        .explorer-empty .empty-hint {{ color: {MUTED}; }}

        /* Panel de detalles */
        .explorer-preview {{
            background-color: {SURFACE};
            border-left: 1px solid {BORDER};
            padding: 16px;
        }}
        .explorer-preview-frame {{
            background-color: {BG};
            border: 1px solid {BORDER};
            border-radius: 12px;
            padding: 12px;
        }}
        .explorer-preview-title {{ font-size: 1.15em; font-weight: bold; }}
        .aidycexplorer label.explorer-preview-kind {{ color: {CYAN}; font-weight: bold; font-size: 0.9em; }}
        .aidycexplorer label.explorer-preview-meta {{ color: {MUTED}; }}
        .explorer-preview .meta-key {{ color: {MUTED}; font-size: 0.9em; }}
        .explorer-preview .meta-value {{ color: {INK}; font-size: 0.9em; }}

        /* Barra de estado */
        .explorer-statusbar {{
            background-color: {SURFACE};
            border-top: 1px solid {BORDER};
            padding: 5px 12px;
        }}
        .explorer-statusbar label {{ color: {MUTED}; font-size: 0.9em; }}
        .explorer-statusbar label.explorer-free {{ color: {MUTED}; }}
        .aidycexplorer levelbar trough {{
            background-color: {FIELD};
            border: 1px solid {BORDER};
            border-radius: 4px;
            min-height: 6px;
            padding: 0;
        }}
        .aidycexplorer levelbar block.filled {{ background-color: {CYAN}; border: none; border-radius: 3px; }}
        .aidycexplorer levelbar block.filled.full {{ background-color: {DANGER}; }}
        .aidycexplorer levelbar block.empty {{ background-color: transparent; border: none; }}

        /* Separadores, barras de desplazamiento y deslizadores */
        .aidycexplorer paned > separator {{ background-color: {BORDER}; background-image: none; }}
        .aidycexplorer scrollbar {{ background-color: transparent; border: none; }}
        .aidycexplorer scrollbar slider {{
            background-color: #3A4E5A;
            border: 2px solid transparent;
            border-radius: 8px;
            min-width: 6px;
            min-height: 6px;
        }}
        .aidycexplorer scrollbar slider:hover {{ background-color: #50697A; }}
        .aidycexplorer scale trough {{ background-color: {RAISED}; border: none; border-radius: 4px; min-height: 6px; }}
        .aidycexplorer scale highlight {{ background-color: {CYAN}; border: none; border-radius: 4px; }}
        .aidycexplorer scale slider {{
            background-image: none;
            background-color: {INK};
            border: 2px solid {CYAN};
            border-radius: 50%;
            min-width: 14px;
            min-height: 14px;
            box-shadow: none;
        }}

        /* Diálogos */
        .aidycexplorer.explorer-dialog box.dialog-vbox {{ padding: 4px; }}
        .aidycexplorer checkbutton check {{
            background-image: none;
            background-color: {FIELD};
            border: 1px solid #3A4E5A;
            border-radius: 4px;
            color: {CYAN_INK};
        }}
        .aidycexplorer checkbutton check:checked {{ background-color: {CYAN}; border-color: {CYAN}; }}
        .aidycexplorer.explorer-dialog treeview.view {{ background-color: {FIELD}; padding: 6px 8px; }}
        .aidycexplorer.explorer-dialog scrolledwindow {{ border: 1px solid {BORDER}; border-radius: 8px; }}

        /* Menú contextual */
        menu.explorer-menu, .explorer-menu menu {{
            background-color: {SURFACE};
            border: 1px solid {BORDER};
            padding: 6px;
        }}
        menu.explorer-menu menuitem {{
            color: {INK};
            padding: 6px 14px;
            min-height: 20px;
            border-radius: 6px;
        }}
        menu.explorer-menu menuitem label {{ color: {INK}; }}
        menu.explorer-menu menuitem accelerator {{ color: {MUTED}; }}
        menu.explorer-menu menuitem:hover {{ background-color: {SELECT}; }}
        menu.explorer-menu menuitem:hover label {{ color: #FFFFFF; }}
        menu.explorer-menu menuitem.danger label {{ color: #FF8A8A; }}
        menu.explorer-menu menuitem.danger:hover {{ background-color: {DANGER}; }}
        menu.explorer-menu menuitem.danger:hover label {{ color: #FFFFFF; }}
        menu.explorer-menu menuitem:disabled label {{ color: {FAINT}; }}
        menu.explorer-menu separator {{ background-color: {BORDER}; margin: 4px 6px; min-height: 1px; }}
        """.encode()
    )
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen,
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )


def _prefer_aidycos_icons() -> None:
    """Use the AidyCOS icon theme when the session still points at an old one.

    The profile installs AidyCOS (modern folders and file types) but GSettings
    may still say Tango or hicolor; a user-picked modern theme is respected.
    """
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    current = (settings.get_property("gtk-icon-theme-name") or "").casefold()
    if current not in {"", "tango", "hicolor", "gnome", "locolor"}:
        return
    for base in (Path.home() / ".local/share/icons", Path("/usr/share/icons")):
        if (base / "AidyCOS" / "index.theme").is_file():
            settings.set_property("gtk-icon-theme-name", "AidyCOS")
            return


_PIXBUF_CACHE: dict[tuple[str, int], GdkPixbuf.Pixbuf | None] = {}


def _load_theme_pixbuf(icon_name: str, size: int) -> GdkPixbuf.Pixbuf | None:
    """Theme icon at size; cached because a folder repeats the same few icons."""
    key = (icon_name, size)
    if key not in _PIXBUF_CACHE:
        _PIXBUF_CACHE[key] = _lookup_theme_pixbuf(icon_name, size)
    return _PIXBUF_CACHE[key]


def _lookup_theme_pixbuf(icon_name: str, size: int) -> GdkPixbuf.Pixbuf | None:
    theme = Gtk.IconTheme.get_default()
    try:
        return theme.load_icon(icon_name, size, Gtk.IconLookupFlags.USE_BUILTIN)
    except GLib.Error:
        try:
            return theme.load_icon("text-x-generic", size, Gtk.IconLookupFlags.USE_BUILTIN)
        except GLib.Error:
            return None


def _thumb_pixbuf(path: Path, size: int = THUMB_SIZE) -> GdkPixbuf.Pixbuf | None:
    if not is_image_path(path) or not path.is_file():
        return None
    try:
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
    except GLib.Error:
        return None


def _preview_pixbuf(path: Path, max_side: int = PREVIEW_MAX) -> GdkPixbuf.Pixbuf | None:
    if not is_image_path(path) or not path.is_file():
        return None
    try:
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), max_side, max_side, True)
    except GLib.Error:
        return None


def _apps_for_path(path: Path) -> list[Gio.AppInfo]:
    content = content_type_for(path)
    seen: set[str] = set()
    seen_names: set[str] = set()
    apps: list[Gio.AppInfo] = []

    def add(candidates) -> None:
        for app in candidates or []:
            key = app.get_id() or app.get_executable() or app.get_name()
            label = (app.get_display_name() or app.get_name() or "").casefold()
            if not key or key in seen or (label and label in seen_names):
                continue
            seen.add(key)
            if label:
                seen_names.add(label)
            apps.append(app)

    for getter in (Gio.AppInfo.get_recommended_for_type, Gio.AppInfo.get_all_for_type):
        try:
            add(getter(content))
        except GLib.Error:
            pass
    if not apps:
        # Minimal installs may not advertise MIME handlers; still offer apps
        # that claim the type or any URI-capable launcher (Firefox, AidyChat…).
        try:
            everyone = Gio.AppInfo.get_all() or []
        except GLib.Error:
            everyone = []
        typed = []
        for app in everyone:
            try:
                supported = list(app.get_supported_types() or [])
            except (AttributeError, GLib.Error):
                supported = []
            if content in supported:
                typed.append(app)
        add(typed)
        if not apps:
            add(
                [
                    app
                    for app in everyone
                    if app.supports_uris() and not app.get_nodisplay()
                ]
            )
    return apps


class ExplorerWindow(Gtk.Window):
    def __init__(self, start: Path, *, mode: str = "path", select: str | None = None) -> None:
        super().__init__(title="AidyCExplorer")
        self.set_default_size(1180, 700)
        self.get_style_context().add_class("aidycexplorer")
        apply_branding(self)

        self.mode = "path"
        self.current = start
        self.show_hidden = False
        self.view_mode = "list"
        self.history: list[tuple[str, Path]] = []
        self.history_index = -1
        self.clipboard: list[Path] = []
        self.clipboard_mode: str | None = None
        self._pending_select = select
        self._sort = "name"
        self._sort_desc = False
        self._press_path: Gtk.TreePath | None = None
        self._drop_dest: Path | str | None = None
        self._syncing_selection = False
        self._columns: dict[str, Gtk.TreeViewColumn] = {}
        # Tamaño de carpetas: se calcula en un hilo y llega por GLib.idle_add.
        self.sizer = FolderSizer(lambda path, result: GLib.idle_add(self._on_folder_size, path, result))
        self.connect("destroy", lambda *_a: self.sizer.close())
        # Letras pulsadas sobre la lista: solo se muestra lo que empieza por ellas.
        self._prefix = ""
        self._prefix_time = 0.0
        # Extracción de comprimidos: una a la vez, en un hilo; el resto espera aquí.
        self._extraction: Extraction | None = None
        self._extract_queue: list[tuple[Path, Path, str | None]] = []
        self._closed = False
        self.connect("destroy", self._on_destroy_extractions)
        self._details_wanted = True
        self._details_forced = False
        self._layout_width = 0

        self.store = Gtk.ListStore(str, str, str, str, str, bool, str, str, GdkPixbuf.Pixbuf, str, GObject.TYPE_INT64)
        self.list_view = Gtk.TreeView(model=self.store)
        self.list_view.set_headers_clickable(True)
        self.list_view.set_enable_search(False)
        self.list_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.list_view.connect("row-activated", self._on_list_activated)
        self.list_view.connect("button-press-event", self._on_list_button_press)
        self.list_view.connect("button-release-event", self._on_button_release)
        self.list_view.get_selection().connect("changed", self._on_selection_changed)

        for title, column_id, sort_key, expand, width in (
            ("Nombre", COL_NAME, "name", True, 200),
            ("Tamaño", COL_SIZE, "size", False, 84),
            ("Tipo", COL_KIND, "kind", False, 120),
            ("Modificado", COL_MTIME, "mtime", False, 110),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_padding(8, 7)
            column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            if column_id == COL_NAME:
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
                icon = Gtk.CellRendererPixbuf()
                icon.set_padding(10, 4)
                icon.set_property("stock-size", Gtk.IconSize.LARGE_TOOLBAR)
                column.pack_start(icon, False)
                column.add_attribute(icon, "icon_name", COL_ICON)
                column.reorder(icon, 0)
            else:
                renderer.set_property("foreground", MUTED)
                if column_id == COL_SIZE:
                    renderer.set_property("xalign", 1.0)
            column.set_resizable(True)
            column.set_expand(expand)
            column.set_min_width(width)
            column.set_clickable(True)
            column.connect("clicked", self._on_sort, sort_key)
            self._columns[sort_key] = column
            self.list_view.append_column(column)

        self.icon_view = Gtk.IconView(model=self.store)
        self.icon_view.set_pixbuf_column(COL_PIXBUF)
        self.icon_view.set_text_column(COL_NAME)
        self.icon_view.set_item_width(104)
        self.icon_view.set_item_padding(8)
        self.icon_view.set_column_spacing(6)
        self.icon_view.set_row_spacing(6)
        self.icon_view.set_margin(14)
        self.icon_view.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        self.icon_view.set_activate_on_single_click(False)
        self.icon_view.connect("item-activated", self._on_icon_activated)
        self.icon_view.connect("selection-changed", self._on_selection_changed)
        self.icon_view.connect("button-press-event", self._on_icon_button_press)

        self._setup_drag_on(self.list_view)
        self._setup_drag_on(self.icon_view)
        self.list_view.drag_dest_set(0, [], Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        self.list_view.drag_dest_add_uri_targets()
        self.list_view.connect("drag-motion", self._on_list_drag_motion)
        self.list_view.connect("drag-drop", self._on_list_drag_drop)
        self.list_view.connect("drag-data-received", self._on_drop_received)
        self.icon_view.drag_dest_set(0, [], Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        self.icon_view.drag_dest_add_uri_targets()
        self.icon_view.connect("drag-motion", self._on_icon_drag_motion)
        self.icon_view.connect("drag-drop", self._on_icon_drag_drop)
        self.icon_view.connect("drag-data-received", self._on_drop_received)

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        list_scroll.add(self.list_view)
        icon_scroll = Gtk.ScrolledWindow()
        icon_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        icon_scroll.add(self.icon_view)

        self.view_stack = Gtk.Stack()
        self.view_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.view_stack.add_named(list_scroll, "list")
        self.view_stack.add_named(icon_scroll, "icons")
        self.view_stack.add_named(self._build_empty_state(), "empty")
        # Un Gtk.Stack ignora páginas ocultas; se muestran ya para poder cambiar antes de show_all().
        for page in self.view_stack.get_children():
            page.show_all()

        self.places = Gtk.ListBox()
        self.places.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.places.set_activate_on_single_click(True)
        self.places.set_header_func(self._place_header)
        self.places.connect("row-activated", self._on_place)
        self.places.drag_dest_set(0, [], Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        self.places.drag_dest_add_uri_targets()
        self.places.connect("drag-motion", self._on_places_drag_motion)
        self.places.connect("drag-leave", lambda *_a: self.places.drag_unhighlight_row())
        self.places.connect("drag-drop", self._on_places_drag_drop)
        self.places.connect("drag-data-received", self._on_drop_received)
        side_scroll = Gtk.ScrolledWindow()
        side_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        side_scroll.add(self.places)
        side_scroll.set_size_request(190, -1)
        side_scroll.get_style_context().add_class("explorer-sidebar")

        self.preview_box = self._build_preview()

        center = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        center.pack1(self.view_stack, True, True)
        center.pack2(self.preview_box, False, False)
        center.set_position(690)

        pane = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        pane.pack1(side_scroll, False, False)
        pane.pack2(center, True, False)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.pack_start(self._build_toolbar(), False, False, 0)
        root.pack_start(pane, True, True, 0)
        root.pack_start(self._build_statusbar(), False, False, 0)
        self.add(root)

        self.connect("key-press-event", self._on_key)
        self.connect("size-allocate", self._on_size_allocate)
        # La ventana es la dueña del portapapeles del sistema cuando se copian archivos.
        self._system_clip: dict[str, object] | None = None
        self.connect("selection-get", self._on_clipboard_get)
        self.connect("selection-clear-event", self._on_clipboard_clear)
        self._refresh_places()
        # Las memorias aparecen y desaparecen del panel al montarlas o expulsarlas.
        self._volume_monitor = Gio.VolumeMonitor.get()
        for signal in ("mount-added", "mount-removed"):
            self._volume_monitor.connect(signal, lambda *_: self._refresh_places())
        self._set_view_mode("list")
        self._navigate(mode, start, select=select)

    @property
    def view(self) -> Gtk.Widget:
        return self.list_view if self.view_mode == "list" else self.icon_view

    # --- Construcción de la interfaz ----------------------------------------

    def _build_toolbar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.get_style_context().add_class("explorer-toolbar")
        self.logo_image = Gtk.Image()
        logo = load_logo_pixbuf(30)
        if logo is not None:
            self.logo_image.set_from_pixbuf(logo)
            self.logo_image.set_margin_end(2)
        bar.pack_start(self.logo_image, False, False, 0)

        self.back_button = self._tool("go-previous-symbolic", "Atrás (Alt+←)", self._back)
        self.forward_button = self._tool("go-next-symbolic", "Adelante (Alt+→)", self._forward)
        self.up_button = self._tool("go-up-symbolic", "Carpeta superior (Alt+↑)", self._up)
        bar.pack_start(self._linked(self.back_button, self.forward_button, self.up_button), False, False, 0)
        self.home_group = self._linked(
            self._tool("go-home-symbolic", "Carpeta personal", self._home),
            self._tool("view-refresh-symbolic", "Actualizar (F5)", lambda *_a: self._refresh()),
        )
        bar.pack_start(self.home_group, False, False, 0)

        bar.pack_start(self._build_pathbar(), True, True, 0)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Buscar en esta carpeta")
        self.search.set_tooltip_text("Buscar (Ctrl+F)")
        self.search.set_width_chars(8)
        self.search.set_max_width_chars(18)
        self.search.connect("search-changed", lambda *_a: self._reload())
        bar.pack_start(self.search, False, False, 0)

        self.list_mode_button = Gtk.ToggleButton()
        self.list_mode_button.set_image(Gtk.Image.new_from_icon_name("view-list-symbolic", Gtk.IconSize.BUTTON))
        self.list_mode_button.set_tooltip_text("Vista de lista (Ctrl+1)")
        self.list_mode_button.connect("toggled", self._on_list_mode_toggled)
        self.icons_mode_button = Gtk.ToggleButton()
        self.icons_mode_button.set_image(Gtk.Image.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.BUTTON))
        self.icons_mode_button.set_tooltip_text("Iconos grandes (Ctrl+2)")
        self.icons_mode_button.connect("toggled", self._on_icons_mode_toggled)
        for button in (self.list_mode_button, self.icons_mode_button):
            button.get_style_context().add_class("explorer-btn")
        bar.pack_start(self._linked(self.list_mode_button, self.icons_mode_button), False, False, 0)

        self.hidden_button = Gtk.ToggleButton()
        self.hidden_button.set_image(Gtk.Image.new_from_icon_name("view-reveal-symbolic", Gtk.IconSize.BUTTON))
        self.hidden_button.set_tooltip_text("Mostrar archivos ocultos (Ctrl+H)")
        self.hidden_button.get_style_context().add_class("explorer-btn")
        self.hidden_button.connect("toggled", self._toggle_hidden)
        bar.pack_start(self.hidden_button, False, False, 0)

        self.new_folder_button = Gtk.Button()
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        content.pack_start(Gtk.Image.new_from_icon_name("folder-new-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        self.new_folder_label = Gtk.Label(label="Nueva carpeta")
        content.pack_start(self.new_folder_label, False, False, 0)
        self.new_folder_button.add(content)
        self.new_folder_button.set_tooltip_text("Crear una carpeta aquí (Ctrl+Mayús+N)")
        self.new_folder_button.get_style_context().add_class("explorer-btn")
        self.new_folder_button.connect("clicked", lambda *_a: self._new_folder())
        bar.pack_start(self.new_folder_button, False, False, 0)

        self.details_button = Gtk.ToggleButton()
        self.details_button.set_image(Gtk.Image.new_from_icon_name("view-dual-symbolic", Gtk.IconSize.BUTTON))
        self.details_button.set_tooltip_text("Panel de detalles (F9)")
        self.details_button.set_active(True)
        self.details_button.get_style_context().add_class("explorer-btn")
        self.details_button.connect("toggled", self._on_details_toggled)
        bar.pack_start(self.details_button, False, False, 0)
        return bar

    # Ventanas angostas (pantalla dividida en 1366×768): se esconde lo accesorio.
    def _on_size_allocate(self, _widget, allocation) -> None:
        if allocation.width != self._layout_width:
            self._layout_width = allocation.width
            GLib.idle_add(self._apply_compact_layout)

    def _apply_compact_layout(self) -> bool:
        width = self._layout_width
        narrow = width < 900
        if not narrow:
            self._details_forced = False
        self.new_folder_label.set_visible(width >= 1080)
        self.logo_image.set_visible(not narrow)
        self.free_bar.set_visible(not narrow and self.free_label.get_visible())
        self.home_group.set_visible(width >= 760)
        self._show_details(self._details_wanted and (not narrow or self._details_forced))
        return GLib.SOURCE_REMOVE

    def _show_details(self, visible: bool) -> None:
        self.preview_box.set_visible(visible)
        self.details_button.handler_block_by_func(self._on_details_toggled)
        try:
            self.details_button.set_active(visible)
        finally:
            self.details_button.handler_unblock_by_func(self._on_details_toggled)

    def _on_details_toggled(self, button: Gtk.ToggleButton) -> None:
        self._details_wanted = button.get_active()
        # Pedido a mano en una ventana angosta: se respeta hasta que vuelva a ensancharse.
        self._details_forced = self._details_wanted and 0 < self._layout_width < 900
        self.preview_box.set_visible(self._details_wanted)

    def _linked(self, *buttons: Gtk.Widget) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        box.get_style_context().add_class("linked")
        for button in buttons:
            box.pack_start(button, False, False, 0)
        return box

    def _build_pathbar(self) -> Gtk.Stack:
        """Clickable folder crumbs; Ctrl+L or the pencil turns it into a text entry."""
        self.crumbs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        crumbs_holder = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        crumbs_holder.get_style_context().add_class("explorer-pathbar")
        # Las migas pueden encogerse: se recortan por la izquierda y la actual sigue visible.
        self.crumbs_scroll = Gtk.ScrolledWindow()
        self.crumbs_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.crumbs_scroll.set_propagate_natural_width(True)
        self.crumbs_scroll.set_min_content_width(60)
        self.crumbs_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        self.crumbs_scroll.add(self.crumbs)
        self.crumbs_scroll.get_hadjustment().connect("changed", self._scroll_crumbs_end)
        crumbs_holder.pack_start(self.crumbs_scroll, False, True, 0)
        filler = Gtk.EventBox()
        filler.set_visible_window(False)
        filler.connect("button-press-event", lambda *_a: self._edit_path() or True)
        crumbs_holder.pack_start(filler, True, True, 0)
        edit = Gtk.Button()
        edit.set_image(Gtk.Image.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.MENU))
        edit.set_tooltip_text("Escribir una ruta (Ctrl+L)")
        edit.set_relief(Gtk.ReliefStyle.NONE)
        edit.get_style_context().add_class("crumb-edit")
        edit.connect("clicked", lambda *_a: self._edit_path())
        crumbs_holder.pack_end(edit, False, False, 0)

        self.path_entry = Gtk.Entry()
        self.path_entry.set_hexpand(True)
        self.path_entry.set_width_chars(6)
        self.path_entry.set_placeholder_text("Escribe una ruta y pulsa Intro")
        self.path_entry.connect("activate", self._on_path)
        self.path_entry.connect("focus-out-event", lambda *_a: self._show_crumbs() or False)

        self.pathbar = Gtk.Stack()
        self.pathbar.set_hexpand(True)
        self.pathbar.add_named(crumbs_holder, "crumbs")
        self.pathbar.add_named(self.path_entry, "entry")
        return self.pathbar

    def _scroll_crumbs_end(self, adjustment: Gtk.Adjustment) -> None:
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())

    def _edit_path(self) -> None:
        self.path_entry.set_text("trash://" if self.mode == "trash" else str(self.current))
        self.pathbar.set_visible_child_name("entry")
        self.path_entry.grab_focus()
        self.path_entry.select_region(0, -1)

    def _show_crumbs(self) -> None:
        self.pathbar.set_visible_child_name("crumbs")

    def _update_pathbar(self) -> None:
        for child in list(self.crumbs.get_children()):
            self.crumbs.remove(child)
        if self.mode == "trash":
            parts: list[tuple[str, Path | None, str | None]] = [("Papelera", None, "user-trash-symbolic")]
        else:
            home = Path.home()
            current = self.current
            parts = []
            try:
                relative = current.relative_to(home)
            except ValueError:
                relative = None
            if relative is not None:
                parts.append(("Inicio", home, "user-home-symbolic"))
                base = home
                segments = relative.parts
            else:
                parts.append(("Equipo", Path("/"), "drive-harddisk-symbolic"))
                base = Path("/")
                segments = current.relative_to("/").parts
            for segment in segments:
                base = base / segment
                parts.append((segment, base, None))
        # Muchas carpetas: se conserva la raíz y las dos últimas.
        if len(parts) > 4:
            parts = [parts[0], ("…", None, None)] + parts[-2:]
        for index, (label, target, icon) in enumerate(parts):
            if index:
                sep = Gtk.Label(label="›")
                sep.get_style_context().add_class("crumb-sep")
                self.crumbs.pack_start(sep, False, False, 2)
            button = Gtk.Button()
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.get_style_context().add_class("crumb")
            content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            if icon:
                content.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
            text = Gtk.Label(label=label)
            last = index == len(parts) - 1
            if index and not last:
                # Solo las carpetas intermedias se recortan; la raíz y la actual se leen enteras.
                text.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                text.set_width_chars(min(len(label), 6))
                text.set_max_width_chars(18)
            content.pack_start(text, False, False, 0)
            button.add(content)
            if last:
                button.get_style_context().add_class("current")
            if label == "…" and target is None:
                button.set_tooltip_text("Ver la ruta completa")
                button.connect("clicked", lambda *_a: self._edit_path())
            elif target is not None:
                button.set_tooltip_text(str(target))
                button.connect("clicked", lambda _b, where=target: self._navigate("path", where))
            self.crumbs.pack_start(button, False, False, 0)
        self.crumbs.show_all()
        self._show_crumbs()

    def _build_empty_state(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        self.empty_icon = Gtk.Image.new_from_icon_name("folder-symbolic", Gtk.IconSize.DIALOG)
        self.empty_icon.set_pixel_size(72)
        self.empty_title = Gtk.Label(label="Esta carpeta está vacía")
        self.empty_title.get_style_context().add_class("empty-title")
        self.empty_hint = Gtk.Label(label="Arrastra archivos aquí o crea una carpeta nueva.")
        self.empty_hint.get_style_context().add_class("empty-hint")
        self.empty_hint.set_justify(Gtk.Justification.CENTER)
        self.empty_hint.set_line_wrap(True)
        box.pack_start(self.empty_icon, False, False, 0)
        box.pack_start(self.empty_title, False, False, 0)
        box.pack_start(self.empty_hint, False, False, 0)
        # Se puede soltar archivos y abrir el menú aunque no haya nada.
        events = Gtk.EventBox()
        events.get_style_context().add_class("explorer-empty")
        events.add(box)
        events.connect("button-press-event", self._on_empty_button_press)
        events.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        events.drag_dest_add_uri_targets()
        events.connect("drag-motion", self._on_empty_drag_motion)
        events.connect("drag-data-received", self._on_empty_drop)
        return events

    def _build_preview(self) -> Gtk.Box:
        self.preview_image = Gtk.Image()
        self.preview_image.set_halign(Gtk.Align.CENTER)
        self.preview_image.set_valign(Gtk.Align.CENTER)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        frame.get_style_context().add_class("explorer-preview-frame")
        frame.set_size_request(-1, 200)
        frame.pack_start(self.preview_image, True, True, 0)

        self.preview_kind = Gtk.Label()
        self.preview_kind.set_xalign(0)
        self.preview_kind.get_style_context().add_class("explorer-preview-kind")
        self.preview_title = Gtk.Label(label="Sin selección")
        self.preview_title.set_line_wrap(True)
        self.preview_title.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.preview_title.set_max_width_chars(26)
        self.preview_title.set_xalign(0)
        self.preview_title.set_selectable(True)
        self.preview_title.set_can_focus(False)
        self.preview_title.get_style_context().add_class("explorer-preview-title")
        self.preview_meta = Gtk.Label(label="")
        self.preview_meta.set_line_wrap(True)
        self.preview_meta.set_max_width_chars(28)
        self.preview_meta.set_xalign(0)
        self.preview_meta.get_style_context().add_class("explorer-preview-meta")

        self.preview_grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        self._meta_values: dict[str, Gtk.Label] = {}
        self._meta_keys: dict[str, Gtk.Label] = {}
        for row, key in enumerate(("Tamaño", "Contenido", "Modificado", "Ubicación")):
            name = Gtk.Label(label=key)
            name.set_xalign(0)
            name.set_yalign(0)
            name.get_style_context().add_class("meta-key")
            value = Gtk.Label()
            value.set_xalign(0)
            value.set_hexpand(True)
            value.set_line_wrap(True)
            value.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            value.set_max_width_chars(22)
            value.set_selectable(True)
            value.set_can_focus(False)
            value.get_style_context().add_class("meta-value")
            self.preview_grid.attach(name, 0, row, 1, 1)
            self.preview_grid.attach(value, 1, row, 1, 1)
            self._meta_values[key] = value
            self._meta_keys[key] = name
            # Cada fila se muestra u oculta según lo seleccionado; show_all() no la toca.
            name.set_no_show_all(True)
            value.set_no_show_all(True)

        self.preview_open = Gtk.Button(label="Abrir")
        self.preview_open.get_style_context().add_class("suggested-action")
        self.preview_open.connect("clicked", lambda *_a: self._open_selected())
        self.preview_open_with = Gtk.Button(label="Abrir con…")
        self.preview_open_with.connect("clicked", lambda *_a: self._open_with_selected())
        self.preview_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.preview_actions.set_homogeneous(True)
        self.preview_actions.pack_start(self.preview_open, True, True, 0)
        self.preview_actions.pack_start(self.preview_open_with, True, True, 0)

        preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        preview.get_style_context().add_class("explorer-preview")
        preview.set_size_request(270, -1)
        preview.pack_start(frame, False, False, 0)
        preview.pack_start(self.preview_kind, False, False, 6)
        preview.pack_start(self.preview_title, False, False, 0)
        preview.pack_start(self.preview_meta, False, False, 0)
        preview.pack_start(self.preview_grid, False, False, 6)
        preview.pack_end(self.preview_actions, False, False, 0)
        self.sizes_button = Gtk.Button()
        sizes_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sizes_box.set_halign(Gtk.Align.CENTER)
        sizes_box.pack_start(Gtk.Image.new_from_icon_name("drive-harddisk-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        sizes_box.pack_start(Gtk.Label(label="Ver cuánto pesan las carpetas"), False, False, 0)
        self.sizes_button.add(sizes_box)
        self.sizes_button.set_tooltip_text("Calcula el tamaño de cada carpeta de aquí, sin bloquear la ventana")
        self.sizes_button.connect("clicked", lambda *_a: self._measure_all_folders())
        sizes_box.show_all()
        preview.pack_end(self.sizes_button, False, False, 0)
        # Su visibilidad depende de la selección: show_all() no debe tocarlos.
        self.preview_open.show()
        self.preview_open_with.show()
        for widget in (self.preview_actions, self.preview_meta, self.sizes_button):
            widget.set_no_show_all(True)
        return preview

    def _build_statusbar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.get_style_context().add_class("explorer-statusbar")
        self.status = Gtk.Label(label="")
        self.status.set_xalign(0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.free_label = Gtk.Label(label="")
        self.free_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.free_label.get_style_context().add_class("explorer-free")
        self.free_bar = Gtk.LevelBar()
        self.free_bar.set_size_request(110, -1)
        self.free_bar.set_valign(Gtk.Align.CENTER)
        self.free_bar.set_min_value(0)
        self.free_bar.set_max_value(1)
        self.free_bar.remove_offset_value(Gtk.LEVEL_BAR_OFFSET_LOW)
        self.free_bar.remove_offset_value(Gtk.LEVEL_BAR_OFFSET_HIGH)
        self.free_bar.add_offset_value("full", 0.92)
        self.free_label.set_no_show_all(True)
        self.free_bar.set_no_show_all(True)
        bar.pack_start(self.status, True, True, 0)

        self.prefix_button = Gtk.Button(label="")
        self.prefix_button.get_style_context().add_class("explorer-btn")
        self.prefix_button.set_tooltip_text("Quitar el filtro (Esc)")
        self.prefix_button.set_focus_on_click(False)
        self.prefix_button.connect("clicked", lambda *_a: self._filter_prefix(""))
        self.prefix_button.set_no_show_all(True)
        bar.pack_start(self.prefix_button, False, False, 0)

        self.extract_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.extract_spinner = Gtk.Spinner()
        self.extract_label = Gtk.Label(label="")
        self.extract_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.extract_label.set_max_width_chars(36)
        cancel = Gtk.Button(label="Cancelar")
        cancel.get_style_context().add_class("explorer-btn")
        cancel.set_tooltip_text("Cancelar la extracción")
        cancel.connect("clicked", lambda *_a: self._cancel_extractions())
        self.extract_box.pack_start(self.extract_spinner, False, False, 0)
        self.extract_box.pack_start(self.extract_label, False, False, 0)
        self.extract_box.pack_start(cancel, False, False, 0)
        self.extract_box.show_all()
        self.extract_box.set_no_show_all(True)
        self.extract_box.hide()
        bar.pack_end(self.free_bar, False, False, 0)
        bar.pack_end(self.free_label, False, False, 0)
        bar.pack_end(self.extract_box, False, False, 0)
        return bar

    def _tool(self, icon: str, tooltip: str, handler) -> Gtk.Button:
        button = Gtk.Button()
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        button.set_tooltip_text(tooltip)
        button.get_style_context().add_class("explorer-btn")
        button.connect("clicked", handler)
        return button

    def _on_list_mode_toggled(self, button: Gtk.ToggleButton) -> None:
        if button.get_active():
            self._set_view_mode("list")
        elif self.view_mode == "list":
            button.set_active(True)

    def _on_icons_mode_toggled(self, button: Gtk.ToggleButton) -> None:
        if button.get_active():
            self._set_view_mode("icons")
        elif self.view_mode == "icons":
            button.set_active(True)

    def _set_view_mode(self, mode: str) -> None:
        if mode not in {"list", "icons"}:
            return
        selected = {str(row["path"]) for row in self._selected_rows()}
        self.view_mode = mode
        self._sync_view_page()
        self.list_mode_button.handler_block_by_func(self._on_list_mode_toggled)
        self.icons_mode_button.handler_block_by_func(self._on_icons_mode_toggled)
        try:
            self.list_mode_button.set_active(mode == "list")
            self.icons_mode_button.set_active(mode == "icons")
        finally:
            self.list_mode_button.handler_unblock_by_func(self._on_list_mode_toggled)
            self.icons_mode_button.handler_unblock_by_func(self._on_icons_mode_toggled)
        if selected:
            self._select_paths(selected)
        self.view.grab_focus()

    def _navigate(self, mode: str, path: Path, *, record: bool = True, select: str | None = None) -> None:
        path = Path(path)
        if record:
            self.history = self.history[: self.history_index + 1]
            item = (mode, path)
            if not self.history or self.history[-1] != item:
                self.history.append(item)
            self.history_index = len(self.history) - 1
        self.mode = mode
        self.current = path
        self._prefix = ""
        self._pending_select = select
        self._setup_drag_source()
        self.sizer.reset()
        self._reload()
        self._update_nav_buttons()

    def _refresh(self) -> None:
        self.sizer.forget()
        self._refresh_places()
        self._reload()

    def _files_changed(self) -> None:
        """After copying, moving or deleting: sizes measured before may be wrong."""
        self.sizer.forget()
        self._reload()

    # --- Tamaño de carpetas ---------------------------------------------------

    def _dir_size_cell(self, path: Path) -> tuple[str, int]:
        known = self.sizer.get(path)
        if known is not None:
            return human_size(known.size), known.size
        if self.sizer.is_pending(path):
            return "Calculando…", -1
        return "—", -1

    def _set_row_size(self, path: str) -> None:
        iterator = self.store.get_iter_first()
        while iterator is not None:
            if self.store.get_value(iterator, COL_PATH) == path:
                text, size = self._dir_size_cell(Path(path))
                self.store.set(iterator, {COL_SIZE: text, COL_BYTES: size})
                return
            iterator = self.store.iter_next(iterator)

    def _listed_folders(self) -> list[str]:
        folders: list[str] = []
        iterator = self.store.get_iter_first()
        while iterator is not None:
            if self.store.get_value(iterator, COL_IS_DIR):
                folders.append(self.store.get_value(iterator, COL_PATH))
            iterator = self.store.iter_next(iterator)
        return folders

    def _measure_all_folders(self) -> None:
        if self.mode == "trash":
            return
        for path in self.sizer.queue_all(self._listed_folders()):
            self._set_row_size(path)
        self._update_sizes_button()

    def _measure(self, paths: list[str]) -> None:
        for path in self.sizer.queue_all(paths):
            self._set_row_size(path)

    def _on_folder_size(self, path: str, _result: FolderSize) -> bool:
        self._set_row_size(path)
        selected = self._selected_rows()
        if any(str(row["path"]) == path for row in selected):
            self._update_status()
            self._update_preview(selected)
        self._update_sizes_button()
        return GLib.SOURCE_REMOVE

    def _update_sizes_button(self) -> None:
        if self.mode == "trash" or self._selected_rows():
            self.sizes_button.hide()
            return
        missing = [path for path in self._listed_folders() if self.sizer.get(path) is None]
        self.sizes_button.set_visible(bool(missing))
        self.sizes_button.set_sensitive(not all(self.sizer.is_pending(path) for path in missing))

    def _sync_view_page(self) -> None:
        """Show the list/icons, or a friendly message when nothing is listed."""
        if len(self.store):
            self.view_stack.set_visible_child_name(self.view_mode)
            return
        if self._prefix:
            icon, title, hint = (
                "system-search-symbolic",
                f"Nada empieza por «{self._prefix}»",
                "Pulsa Esc para volver a ver todo.",
            )
        elif self.search.get_text().strip():
            icon, title, hint = (
                "system-search-symbolic",
                "Sin resultados",
                "Ningún archivo de esta carpeta coincide con la búsqueda.",
            )
        elif self.mode == "trash":
            icon, title, hint = ("user-trash-symbolic", "La papelera está vacía", "Lo que borres aparecerá aquí.")
        else:
            icon, title, hint = (
                "folder-symbolic",
                "Esta carpeta está vacía",
                "Arrastra archivos aquí o crea una carpeta nueva.",
            )
        self.empty_icon.set_from_icon_name(icon, Gtk.IconSize.DIALOG)
        self.empty_icon.set_pixel_size(72)
        self.empty_title.set_text(title)
        self.empty_hint.set_text(hint)
        self.view_stack.set_visible_child_name("empty")

    def _update_sort_indicators(self) -> None:
        order = Gtk.SortType.DESCENDING if self._sort_desc else Gtk.SortType.ASCENDING
        for key, column in self._columns.items():
            column.set_sort_indicator(key == self._sort)
            column.set_sort_order(order)

    def _update_free_space(self) -> None:
        if self.mode == "trash":
            self.free_label.hide()
            self.free_bar.hide()
            return
        try:
            usage = shutil.disk_usage(self.current)
        except OSError:
            self.free_label.hide()
            self.free_bar.hide()
            return
        self.free_label.set_text(f"{human_size(usage.free)} libres de {human_size(usage.total)}")
        self.free_bar.set_value(usage.used / usage.total if usage.total else 0)
        self.free_label.show()
        self.free_bar.set_visible(not self._layout_width or self._layout_width >= 900)

    def _reload(self) -> None:
        # Al vaciarse, la lista avisa de cambios de selección con filas que ya no existen.
        self._syncing_selection = True
        try:
            self.store.clear()
        finally:
            self._syncing_selection = False
        if self.mode == "trash":
            self.path_entry.set_text("trash://")
            self.set_title("AidyCExplorer — Papelera")
        else:
            self.path_entry.set_text(str(self.current))
            self.set_title(f"AidyCExplorer — {self.current.name or self.current}")
        self._update_pathbar()
        self._update_sort_indicators()
        self._update_free_space()
        try:
            if self.mode == "trash":
                entries = list_trash()
            else:
                entries = list_directory(self.current, show_hidden=self.show_hidden)
        except OSError as exc:
            self._error(f"No se puede abrir:\n{exc}")
            self._update_status()
            self._update_preview([])
            self._sync_view_page()
            return
        query = self.search.get_text().strip().casefold()
        if query:
            entries = [entry for entry in entries if query in entry.name.casefold()]
        if self._prefix and self._pending_select and not starts_with(self._pending_select, self._prefix):
            self._prefix = ""  # lo recién creado o renombrado tiene que verse
        if self._prefix:
            entries = [entry for entry in entries if starts_with(entry.name, self._prefix)]
        self.prefix_button.set_label(f"Empieza por «{self._prefix}»  ✕")
        self.prefix_button.set_visible(bool(self._prefix))
        entries = self._sorted(entries)
        for entry in entries:
            size_text, size_bytes = (
                self._dir_size_cell(entry.path) if entry.is_dir else (human_size(entry.size), entry.size or 0)
            )
            pixbuf = None if entry.is_dir else _thumb_pixbuf(entry.path)
            if pixbuf is None:
                pixbuf = _load_theme_pixbuf(icon_name_for(entry), ICON_VIEW_SIZE)
            if pixbuf is None:
                pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, ICON_VIEW_SIZE, ICON_VIEW_SIZE)
                pixbuf.fill(0x00000000)
            self.store.append(
                [
                    icon_name_for(entry),
                    entry.name,
                    size_text,
                    friendly_mtime(entry.mtime),
                    str(entry.path),
                    entry.is_dir,
                    entry.trash_name,
                    entry.origin,
                    pixbuf,
                    kind_label(entry.path, entry.is_dir),
                    size_bytes,
                ]
            )
        self._sync_view_page()
        if self._pending_select:
            self._select_named(self._pending_select)
            self._pending_select = None
        self._update_status()
        self._update_preview(self._selected_rows())
        self._mark_place()

    def _sorted(self, entries: list[DirEntry]) -> list[DirEntry]:
        def key(entry: DirEntry):
            if self._sort == "size":
                if entry.is_dir:
                    known = self.sizer.get(entry.path)
                    return known.size if known is not None else -1
                return entry.size or 0
            if self._sort == "mtime":
                return entry.mtime
            if self._sort == "kind":
                return (kind_label(entry.path, entry.is_dir).casefold(), entry.name.casefold())
            return entry.name.casefold()

        folders = sorted((entry for entry in entries if entry.is_dir), key=key, reverse=self._sort_desc)
        files = sorted((entry for entry in entries if not entry.is_dir), key=key, reverse=self._sort_desc)
        return folders + files

    def _on_sort(self, _column: Gtk.TreeViewColumn, key: str) -> None:
        if self._sort == key:
            self._sort_desc = not self._sort_desc
        else:
            self._sort = key
            self._sort_desc = False
        self._reload()

    def _selected_rows(self) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        iterators: list = []
        if self.view_mode == "list":
            selection = self.list_view.get_selection()
            if selection is None:
                return rows
            _model, paths = selection.get_selected_rows()
            iterators = [self.store.get_iter(path) for path in paths]
        else:
            for path in self.icon_view.get_selected_items() or []:
                iterators.append(self.store.get_iter(path))
        for iterator in iterators:
            if iterator is None:
                continue
            rows.append(
                {
                    "name": self.store.get_value(iterator, COL_NAME),
                    "path": Path(self.store.get_value(iterator, COL_PATH)),
                    "is_dir": bool(self.store.get_value(iterator, COL_IS_DIR)),
                    "trash_name": self.store.get_value(iterator, COL_TRASH) or "",
                    "origin": self.store.get_value(iterator, COL_ORIGIN) or "",
                    "bytes": self.store.get_value(iterator, COL_BYTES),
                    "mtime": self.store.get_value(iterator, COL_MTIME) or "",
                    "kind": self.store.get_value(iterator, COL_KIND) or "",
                }
            )
        return rows

    def _select_named(self, name: str) -> None:
        iterator = self.store.get_iter_first()
        while iterator is not None:
            if self.store.get_value(iterator, COL_NAME) == name:
                self._select_paths({self.store.get_value(iterator, COL_PATH)})
                return
            iterator = self.store.iter_next(iterator)

    def _select_paths(self, targets: set[str]) -> None:
        self._syncing_selection = True
        try:
            if self.view_mode == "list":
                selection = self.list_view.get_selection()
                if selection is None:
                    return
                selection.unselect_all()
                iterator = self.store.get_iter_first()
                first = None
                while iterator is not None:
                    if self.store.get_value(iterator, COL_PATH) in targets:
                        path = self.store.get_path(iterator)
                        selection.select_path(path)
                        if first is None:
                            first = path
                    iterator = self.store.iter_next(iterator)
                if first is not None:
                    self.list_view.scroll_to_cell(first, None, True, 0.3, 0)
            else:
                self.icon_view.unselect_all()
                iterator = self.store.get_iter_first()
                first = None
                while iterator is not None:
                    if self.store.get_value(iterator, COL_PATH) in targets:
                        path = self.store.get_path(iterator)
                        self.icon_view.select_path(path)
                        if first is None:
                            first = path
                    iterator = self.store.iter_next(iterator)
                if first is not None:
                    self.icon_view.scroll_to_path(first, True, 0.3, 0.0)
        finally:
            self._syncing_selection = False
        self._update_status()
        self._update_preview(self._selected_rows())

    def _on_selection_changed(self, *_args) -> None:
        if self._syncing_selection:
            return
        rows = self._selected_rows()
        self._update_status()
        self._update_preview(rows)

    def _update_status(self) -> None:
        selected = self._selected_rows()
        total = len(self.store)
        noun = "elemento" if total == 1 else "elementos"
        if len(selected) == 1 and selected[0]["origin"]:
            self.status.set_text(f"1 seleccionado · {selected[0]['origin']}")
            return
        if selected:
            size = sum(int(row["bytes"]) for row in selected if int(row["bytes"]) > 0)
            extra = f" ({human_size(size)})" if size else ""
            if any(row["is_dir"] and self.sizer.get(row["path"]) is None for row in selected):
                extra = f" ({human_size(size)} + carpetas)" if size else ""
            word = "seleccionado" if len(selected) == 1 else "seleccionados"
            self.status.set_text(f"{len(selected)} {word}{extra} de {total} {noun}")
            return
        self.status.set_text(f"{total} {noun}")

    def _set_meta(
        self,
        *,
        size: str | None = None,
        content: str | None = None,
        mtime: str | None = None,
        where: str | None = None,
    ) -> None:
        """Fill the details grid; a row given None is hidden."""
        values = {"Tamaño": size, "Contenido": content, "Modificado": mtime, "Ubicación": where}
        for key, value in values.items():
            label = self._meta_values[key]
            visible = value is not None
            self._meta_keys[key].set_visible(visible)
            label.set_visible(visible)
            label.set_text(value or "—")
            label.set_tooltip_text(value or None)
        self.preview_grid.show()

    def _preview_icon(self, icon_name: str) -> None:
        pixbuf = _load_theme_pixbuf(icon_name, PREVIEW_ICON)
        if pixbuf is not None:
            self.preview_image.set_from_pixbuf(pixbuf)
        else:
            self.preview_image.set_from_icon_name(icon_name, Gtk.IconSize.DIALOG)

    def _update_preview(self, rows: list[dict[str, object]]) -> None:
        trash = self.mode == "trash"
        if len(rows) != 1:
            self.preview_actions.hide()
            self.preview_meta.hide()
            if not rows:
                if trash:
                    self._preview_icon("user-trash")
                    self.preview_kind.set_text("PAPELERA")
                    self.preview_title.set_text("Papelera")
                else:
                    self._preview_icon("folder")
                    self.preview_kind.set_text("CARPETA ACTUAL")
                    self.preview_title.set_text(self.current.name or str(self.current))
                count = len(self.store)
                self._set_meta(
                    content=(f"{count} elemento" + ("" if count == 1 else "s")) if count else "Vacía",
                    mtime=None if trash else _folder_mtime(self.current),
                    where=None if trash else str(self.current.parent if self.current.parent != self.current else self.current),
                )
                self._update_sizes_button()
                return
            self._preview_icon("folder-documents")
            self.preview_kind.set_text("SELECCIÓN")
            self.preview_title.set_text(f"{len(rows)} elementos seleccionados")
            self.sizes_button.hide()
            size = sum(int(row["bytes"]) for row in rows if int(row["bytes"]) > 0)
            folders = [str(row["path"]) for row in rows if row["is_dir"]]
            waiting = [path for path in folders if self.sizer.get(path) is None]
            if waiting and not trash:
                self._measure(waiting)
            total = human_size(size)
            if waiting:
                total = f"Calculando… ({total} hasta ahora)" if size else "Calculando…"
            files = len(rows) - len(folders)
            parts = []
            if folders:
                parts.append(f"{len(folders)} carpeta" + ("" if len(folders) == 1 else "s"))
            if files:
                parts.append(f"{files} archivo" + ("" if files == 1 else "s"))
            self._set_meta(size=total, content=" y ".join(parts), where=None if trash else str(self.current))
            return
        row = rows[0]
        path = Path(str(row["path"]))
        self.preview_title.set_text(str(row["name"]))
        self.preview_kind.set_text(str(row["kind"] or "Archivo").upper())
        where = str(row["origin"] or path.parent)
        self.sizes_button.hide()
        self.preview_actions.show()
        self.preview_open_with.set_visible(not row["is_dir"])
        if row["is_dir"]:
            self._preview_icon("folder")
            self.preview_open.set_label("Abrir carpeta")
            self.preview_meta.hide()
            known = self.sizer.get(path)
            if known is None and not trash:
                self.sizer.focus(path)
                self._set_row_size(str(path))
            size = describe_folder_size(known) if known is not None else ("Calculando…" if not trash else None)
            self._set_meta(size=size, content=_folder_count(path), mtime=str(row["mtime"]), where=where)
            return
        self.sizer.focus(None)
        size = human_size(int(row["bytes"])) if int(row["bytes"]) >= 0 else "—"
        self._set_meta(size=size, mtime=str(row["mtime"]), where=where)
        is_media = media_kind(path) is not None and not trash
        self.preview_open.set_label("Reproducir" if is_media else "Abrir")
        pixbuf = _preview_pixbuf(path)
        if pixbuf is not None:
            self.preview_image.set_from_pixbuf(pixbuf)
            self.preview_meta.hide()
            return
        self._preview_icon(
            icon_name_for(
                DirEntry(name=str(row["name"]), path=path, is_dir=False, size=None, mtime=0, hidden=False)
            )
        )
        if is_media:
            self.preview_meta.set_text("Doble clic para reproducirlo aquí mismo.")
            self.preview_meta.show()
            return
        self.preview_meta.hide()

    def _update_nav_buttons(self) -> None:
        self.back_button.set_sensitive(self.history_index > 0)
        self.forward_button.set_sensitive(self.history_index < len(self.history) - 1)
        parent = self.current.parent
        self.up_button.set_sensitive(self.mode == "trash" or parent != self.current)

    def _back(self, *_args) -> None:
        if self.history_index <= 0:
            return
        self.history_index -= 1
        mode, path = self.history[self.history_index]
        self._navigate(mode, path, record=False)

    def _forward(self, *_args) -> None:
        if self.history_index >= len(self.history) - 1:
            return
        self.history_index += 1
        mode, path = self.history[self.history_index]
        self._navigate(mode, path, record=False)

    def _up(self, *_args) -> None:
        if self.mode == "trash":
            self._home()
            return
        parent = self.current.parent
        if parent != self.current:
            self._navigate("path", parent)

    def _home(self, *_args) -> None:
        self._navigate("path", Path.home())

    def _toggle_hidden(self, button: Gtk.ToggleButton) -> None:
        self.show_hidden = button.get_active()
        self._reload()

    def _on_path(self, entry: Gtk.Entry) -> None:
        try:
            mode, path = parse_location(entry.get_text(), home=Path.home(), cwd=self.current)
        except ValueError as exc:
            self._error(str(exc))
            return
        if mode == "path" and path.is_file():
            self._navigate("path", path.parent, select=path.name)
            return
        self._navigate(mode, path)

    def _on_list_activated(self, _view, tree_path, _column) -> None:
        self._activate_path(tree_path)

    def _on_icon_activated(self, _view, tree_path) -> None:
        self._activate_path(tree_path)

    def _activate_path(self, tree_path: Gtk.TreePath) -> None:
        iterator = self.store.get_iter(tree_path)
        path = Path(self.store.get_value(iterator, COL_PATH))
        is_dir = bool(self.store.get_value(iterator, COL_IS_DIR))
        if is_dir:
            self._navigate("path", path)
            return
        self._open_file(path)

    def _open_file(self, path: Path, app: Gio.AppInfo | None = None) -> None:
        if app is None and self.mode != "trash" and media_kind(path):
            from . import player  # GStreamer loads only when something plays

            if player.available():
                player.play(path, show_hidden=self.show_hidden)
                return
        if app is None and self.mode != "trash" and is_archive(path):
            self._ask_archive(path)
            return
        try:
            if app is not None:
                launched = app.launch_uris([path.as_uri()], None)
            else:
                launched = Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
        except GLib.Error as exc:
            self._error(str(exc))
            return
        if not launched:
            self._error(f"No hay una aplicación para abrir {path.name}")

    def _on_place(self, _box, row: Gtk.ListBoxRow) -> None:
        kind = str(getattr(row, "place_kind", ""))
        if kind == "trash":
            self._navigate("trash", Path.home() / ".local" / "share" / "Trash" / "files")
            return
        if kind.startswith("path:"):
            self._navigate("path", Path(kind.removeprefix("path:")))

    def _refresh_places(self) -> None:
        for child in list(self.places.get_children()):
            self.places.remove(child)
        for label, path in user_places():
            self._add_place(label, f"path:{path}", PLACE_ICONS.get(label, "folder-symbolic"), "Lugares", str(path))
        self._add_place("Papelera", "trash", "user-trash-symbolic", "Lugares", "Archivos borrados")
        self._add_place("Equipo", "path:/", "drive-harddisk-symbolic", "Dispositivos", "Sistema de archivos")
        for label, path, mount in _mounted_places():
            removable = str(path).startswith(("/media/", "/run/media/", "/mnt/"))
            icon = "drive-removable-media-symbolic" if removable else "drive-harddisk-symbolic"
            self._add_place(label, f"path:{path}", icon, "Dispositivos", str(path), mount=mount)
        self.places.show_all()
        self._mark_place()

    def _add_place(self, label: str, kind: str, icon: str, section: str, tooltip: str = "", mount: Gio.Mount | None = None) -> None:
        row = Gtk.ListBoxRow()
        row.place_kind = kind  # type: ignore[attr-defined]
        row.place_section = section  # type: ignore[attr-defined]
        if tooltip:
            row.set_tooltip_text(tooltip)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
        text = Gtk.Label(label=label)
        text.set_xalign(0)
        text.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(text, True, True, 0)
        if mount is not None and (mount.can_eject() or mount.can_unmount()):
            eject = Gtk.Button.new_from_icon_name("media-eject-symbolic", Gtk.IconSize.MENU)
            eject.set_relief(Gtk.ReliefStyle.NONE)
            eject.set_tooltip_text(f"Expulsar {label}")
            eject.connect("clicked", lambda *_: self._eject(mount, label))
            box.pack_end(eject, False, False, 0)
        row.add(box)
        self.places.add(row)

    def _eject(self, mount: Gio.Mount, label: str) -> None:
        """Expulsa la memoria; al terminar, se puede desconectar sin perder datos."""
        location = mount.get_root().get_path()
        if location and self.mode == "path" and self.current.is_relative_to(location):
            self._navigate("path", Path.home())
        operation = Gtk.MountOperation(parent=self)
        ejecting = mount.can_eject()

        def done(source: Gio.Mount, result: Gio.AsyncResult) -> None:
            try:
                if ejecting:
                    source.eject_with_operation_finish(result)
                else:
                    source.unmount_with_operation_finish(result)
            except GLib.Error as error:
                if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.FAILED_HANDLED):
                    self._error(f"No se pudo expulsar {label}: {error.message}")
                return
            self.status.set_text(f"Ya puedes desconectar {label}")

        start = mount.eject_with_operation if ejecting else mount.unmount_with_operation
        start(Gio.MountUnmountFlags.NONE, operation, None, done)

    def _place_header(self, row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None) -> None:
        section = getattr(row, "place_section", "")
        if before is not None and getattr(before, "place_section", "") == section:
            row.set_header(None)
            return
        if row.get_header() is None:
            header = Gtk.Label(label=section.upper())
            header.set_xalign(0)
            header.get_style_context().add_class("places-header")
            header.show()
            row.set_header(header)

    def _mark_place(self) -> None:
        target = "trash" if self.mode == "trash" else f"path:{self.current}"
        for row in self.places.get_children():
            if getattr(row, "place_kind", "") == target:
                self.places.select_row(row)
                return
        self.places.unselect_all()

    def _on_list_button_press(self, widget: Gtk.TreeView, event: Gdk.EventButton) -> bool:
        self._press_path = None
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS and not (event.state & modifiers):
            found = widget.get_path_at_pos(int(event.x), int(event.y))
            selection = widget.get_selection()
            if found is not None and selection.count_selected_rows() > 1 and selection.path_is_selected(found[0]):
                self._press_path = found[0]
                return True
        if event.button != 3:
            return False
        found = widget.get_path_at_pos(int(event.x), int(event.y))
        if found is not None:
            tree_path = found[0]
            selection = widget.get_selection()
            if not selection.path_is_selected(tree_path):
                selection.unselect_all()
                selection.select_path(tree_path)
        self._popup(event)
        return True

    def _on_icon_button_press(self, widget: Gtk.IconView, event: Gdk.EventButton) -> bool:
        if event.button != 3:
            return False
        path = widget.get_path_at_pos(int(event.x), int(event.y))
        if path is not None and not widget.path_is_selected(path):
            widget.unselect_all()
            widget.select_path(path)
        self._popup(event)
        return True

    # --- Arrastrar y soltar -------------------------------------------------

    def _setup_drag_on(self, widget: Gtk.Widget) -> None:
        widget.connect("drag-begin", self._on_drag_begin)
        widget.connect("drag-data-get", self._on_drag_data_get)
        widget.connect("drag-end", self._on_drag_end)

    def _setup_drag_source(self) -> None:
        actions = Gdk.DragAction.COPY
        if self.mode != "trash":
            actions |= Gdk.DragAction.MOVE | Gdk.DragAction.LINK
        for widget in (self.list_view, self.icon_view):
            widget.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [], actions)
            widget.drag_source_add_uri_targets()

    def _on_button_release(self, widget: Gtk.TreeView, event: Gdk.EventButton) -> bool:
        if self._press_path is None or event.button != 1:
            return False
        selection = widget.get_selection()
        selection.unselect_all()
        selection.select_path(self._press_path)
        widget.set_cursor(self._press_path, None, False)
        self._press_path = None
        return True

    def _on_drag_begin(self, _widget, context: Gdk.DragContext) -> None:
        self._press_path = None
        rows = self._selected_rows()
        if len(rows) == 1:
            iterator = self.store.get_iter_first()
            icon = "text-x-generic"
            while iterator is not None:
                if Path(self.store.get_value(iterator, COL_PATH)) == rows[0]["path"]:
                    icon = self.store.get_value(iterator, COL_ICON)
                    break
                iterator = self.store.iter_next(iterator)
        else:
            icon = "edit-copy"
        Gtk.drag_set_icon_name(context, icon, 0, 0)

    def _on_drag_data_get(self, widget, _context, data: Gtk.SelectionData, _info, _time) -> None:
        uris = [Path(str(row["path"])).as_uri() for row in self._selected_rows()]
        data.set_uris(uris)
        widget.stop_emission_by_name("drag-data-get")

    def _on_drag_end(self, _widget, context: Gdk.DragContext) -> None:
        if context.get_selected_action() == Gdk.DragAction.MOVE:
            self._files_changed()

    def _drop_action(self, context: Gdk.DragContext, *, move_only: bool = False) -> Gdk.DragAction:
        offered = context.get_actions()
        if move_only:
            return Gdk.DragAction.MOVE if offered & Gdk.DragAction.MOVE else Gdk.DragAction(0)
        if Gtk.drag_get_source_widget(context) is not None:
            wanted = Gdk.DragAction.COPY if self._ctrl_held(context) else Gdk.DragAction.MOVE
        else:
            wanted = context.get_suggested_action() or Gdk.DragAction.COPY
        if offered & wanted:
            return wanted
        for fallback in (Gdk.DragAction.COPY, Gdk.DragAction.MOVE):
            if offered & fallback:
                return fallback
        return Gdk.DragAction(0)

    def _ctrl_held(self, context: Gdk.DragContext) -> bool:
        window = self.get_window()
        device = context.get_device()
        if window is None or device is None:
            return False
        try:
            mask = window.get_device_position(device)[3]
        except Exception:
            return False
        return bool(mask & Gdk.ModifierType.CONTROL_MASK)

    def _list_drop_target(self, x: int, y: int) -> tuple[Path, Gtk.TreePath | None]:
        found = self.list_view.get_dest_row_at_pos(x, y)
        if found is not None:
            tree_path = found[0]
            iterator = self.store.get_iter(tree_path)
            if self.store.get_value(iterator, COL_IS_DIR):
                return Path(self.store.get_value(iterator, COL_PATH)), tree_path
        return self.current, None

    def _icon_drop_target(self, x: int, y: int) -> Path:
        path = self.icon_view.get_dest_item_at_pos(x, y)
        if path is not None:
            tree_path = path[0]
            iterator = self.store.get_iter(tree_path)
            if self.store.get_value(iterator, COL_IS_DIR):
                return Path(self.store.get_value(iterator, COL_PATH))
        return self.current

    def _on_list_drag_motion(self, widget: Gtk.TreeView, context, x: int, y: int, time: int) -> bool:
        action = Gdk.DragAction(0)
        tree_path = None
        if self.mode != "trash":
            _dest, tree_path = self._list_drop_target(x, y)
            internal = Gtk.drag_get_source_widget(context) is widget
            if internal and (tree_path is None or widget.get_selection().path_is_selected(tree_path)):
                tree_path = None
            else:
                action = self._drop_action(context)
        if tree_path is not None:
            widget.set_drag_dest_row(tree_path, Gtk.TreeViewDropPosition.INTO_OR_AFTER)
        else:
            widget.set_drag_dest_row(None, Gtk.TreeViewDropPosition.BEFORE)
        Gdk.drag_status(context, action, time)
        return True

    def _on_icon_drag_motion(self, widget: Gtk.IconView, context, x: int, y: int, time: int) -> bool:
        action = Gdk.DragAction(0) if self.mode == "trash" else self._drop_action(context)
        Gdk.drag_status(context, action, time)
        return True

    def _request_drop_data(self, widget: Gtk.Widget, context, time: int) -> bool:
        target = widget.drag_dest_find_target(context, None)
        if self._drop_dest is None or target is None or target.name() == "NONE":
            Gtk.drag_finish(context, False, False, time)
            return True
        widget.drag_get_data(context, target, time)
        return True

    def _on_list_drag_drop(self, widget: Gtk.TreeView, context, x: int, y: int, time: int) -> bool:
        self._drop_dest = None if self.mode == "trash" else self._list_drop_target(x, y)[0]
        return self._request_drop_data(widget, context, time)

    def _on_icon_drag_drop(self, widget: Gtk.IconView, context, x: int, y: int, time: int) -> bool:
        self._drop_dest = None if self.mode == "trash" else self._icon_drop_target(x, y)
        return self._request_drop_data(widget, context, time)

    def _place_drop_target(self, y: int) -> Path | str | None:
        row = self.places.get_row_at_y(y)
        kind = str(getattr(row, "place_kind", "")) if row is not None else ""
        if kind == "trash":
            return "trash"
        if kind.startswith("path:"):
            return Path(kind.removeprefix("path:"))
        return None

    def _on_places_drag_motion(self, widget: Gtk.ListBox, context, _x: int, y: int, time: int) -> bool:
        target = self._place_drop_target(y)
        action = Gdk.DragAction(0)
        if target is not None:
            action = self._drop_action(context, move_only=target == "trash")
        row = widget.get_row_at_y(y)
        if action and row is not None:
            widget.drag_highlight_row(row)
        else:
            widget.drag_unhighlight_row()
        Gdk.drag_status(context, action, time)
        return True

    def _on_places_drag_drop(self, widget: Gtk.ListBox, context, _x: int, y: int, time: int) -> bool:
        widget.drag_unhighlight_row()
        self._drop_dest = self._place_drop_target(y)
        return self._request_drop_data(widget, context, time)

    def _on_drop_received(self, widget, context, _x, _y, data: Gtk.SelectionData, _info, time: int) -> None:
        widget.stop_emission_by_name("drag-data-received")
        dest, self._drop_dest = self._drop_dest, None
        paths = paths_from_uris(list(data.get_uris() or []))
        move = context.get_selected_action() == Gdk.DragAction.MOVE
        Gtk.drag_finish(context, bool(paths) and dest is not None, False, time)
        if paths and dest is not None:
            GLib.idle_add(self._transfer, paths, dest, move)

    def _transfer(self, paths: list[Path], dest: Path | str, move: bool) -> bool:
        errors: list[str] = []
        done = 0
        if dest == "trash":
            for src in paths:
                try:
                    move_to_trash(src)
                    done += 1
                except (OSError, ValueError) as exc:
                    errors.append(f"{src.name}: {exc}")
            summary = f"{done} enviado(s) a la papelera"
        else:
            dest_dir = Path(dest)
            for src in drop_sources(paths, dest_dir):
                try:
                    if move:
                        move_entry(src, dest_dir)
                    else:
                        copy_entry(src, dest_dir)
                    done += 1
                except (OSError, ValueError) as exc:
                    errors.append(f"{src.name}: {exc}")
            verb = "movido(s)" if move else "copiado(s)"
            summary = f"{done} {verb} a {dest_dir.name or dest_dir}"
        self._files_changed()
        if done:
            self.status.set_text(summary)
        if errors:
            self._error("\n".join(errors))
        return GLib.SOURCE_REMOVE

    def _popup(self, event: Gdk.EventButton) -> None:
        menu = Gtk.Menu()
        menu.get_style_context().add_class("explorer-menu")
        menu.attach_to_widget(self, None)
        rows = self._selected_rows()
        trash = self.mode == "trash"
        is_media = (
            len(rows) == 1
            and not rows[0]["is_dir"]
            and not trash
            and media_kind(Path(str(rows[0]["path"]))) is not None
        )
        ctrl = Gdk.ModifierType.CONTROL_MASK
        shift = Gdk.ModifierType.SHIFT_MASK
        none = Gdk.ModifierType(0)
        # (texto, acción, tecla, modificadores, peligroso); None separa grupos.
        groups: list[list[tuple[str, object, str, Gdk.ModifierType, bool]]] = []
        if rows:
            first = [("Reproducir" if is_media else "Abrir", self._open_selected, "Return", none, False)]
            if len(rows) == 1 and not rows[0]["is_dir"]:
                first.append(("Abrir con…", self._open_with_selected, "", none, False))
            groups.append(first)
        if rows and not trash and all(not row["is_dir"] and is_archive(Path(str(row["path"]))) for row in rows):
            groups.append(
                [
                    ("Extraer aquí", self._extract_here, "", none, False),
                    ("Extraer en…", self._extract_to, "", none, False),
                ]
            )
        if trash:
            if rows:
                groups.append([("Restaurar", self._restore_selected, "", none, False)])
        else:
            edit = []
            if rows:
                edit += [
                    ("Copiar", self._copy, "c", ctrl, False),
                    ("Cortar", self._cut, "x", ctrl, False),
                ]
            if self.clipboard:
                edit.append(("Pegar", self._paste, "v", ctrl, False))
            if len(rows) == 1:
                edit.append(("Renombrar…", self._rename, "F2", none, False))
            if edit:
                groups.append(edit)
            groups.append([("Nueva carpeta…", self._new_folder, "n", ctrl | shift, False)])
        if rows:
            danger = []
            if not trash:
                danger.append(("Mover a la papelera", self._trash_selected, "Delete", none, False))
            danger.append(("Eliminar definitivamente…", self._delete_selected, "Delete", shift, True))
            groups.append(danger)
            if len(rows) == 1:
                groups.append([("Propiedades", self._properties, "", none, False)])
        else:
            tail = [("Actualizar", self._refresh, "F5", none, False)]
            if not trash and self._listed_folders():
                tail.insert(0, ("Calcular tamaño de las carpetas", self._measure_all_folders, "", none, False))
            groups.append(tail)

        for index, group in enumerate(groups):
            if index:
                menu.append(Gtk.SeparatorMenuItem())
            for label, handler, key, mods, dangerous in group:
                item = Gtk.MenuItem(label=label)
                if key:
                    child = item.get_child()
                    if isinstance(child, Gtk.AccelLabel):
                        child.set_accel(Gdk.keyval_from_name(key), mods)
                if dangerous:
                    item.get_style_context().add_class("danger")
                item.connect("activate", lambda _item, callback=handler: callback())
                menu.append(item)
        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_empty_button_press(self, _widget, event: Gdk.EventButton) -> bool:
        if event.button == 3:
            self._popup(event)
            return True
        return False

    def _on_empty_drag_motion(self, _widget, context, _x: int, _y: int, time: int) -> bool:
        action = Gdk.DragAction(0) if self.mode == "trash" else self._drop_action(context)
        Gdk.drag_status(context, action, time)
        return True

    def _on_empty_drop(self, widget, context, _x, _y, data: Gtk.SelectionData, _info, _time: int) -> None:
        widget.stop_emission_by_name("drag-data-received")
        if self.mode == "trash":
            return
        paths = paths_from_uris(list(data.get_uris() or []))
        move = context.get_selected_action() == Gdk.DragAction.MOVE
        if paths:
            GLib.idle_add(self._transfer, paths, self.current, move)

    def _open_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        path = Path(str(rows[0]["path"]))
        if rows[0]["is_dir"]:
            self._navigate("path", path)
            return
        self._open_file(path)

    # --- Extraer comprimidos ----------------------------------------------------

    def _ask_archive(self, path: Path) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=f"¿Extraer «{path.name}»?",
        )
        self._style_dialog(dialog)
        dialog.format_secondary_text("Se extraerá en esta misma carpeta, sin reemplazar nada.")
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Abrir con…", Gtk.ResponseType.NO)
        dialog.add_button("Extraer aquí", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            self._queue_extractions([path], path.parent)
        elif response == Gtk.ResponseType.NO:
            self._open_with_selected()

    def _extract_here(self) -> None:
        self._queue_extractions([Path(str(row["path"])) for row in self._selected_rows()], self.current)

    def _extract_to(self) -> None:
        paths = [Path(str(row["path"])) for row in self._selected_rows()]
        dialog = Gtk.FileChooserDialog(
            title="Extraer en…", transient_for=self, action=Gtk.FileChooserAction.SELECT_FOLDER
        )
        self._style_dialog(dialog)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Extraer", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_current_folder(str(self.current))
        response = dialog.run()
        chosen = dialog.get_filename()
        dialog.destroy()
        if response == Gtk.ResponseType.OK and chosen:
            self._queue_extractions(paths, Path(chosen))

    def _queue_extractions(self, paths: list[Path], dest: Path) -> None:
        self._extract_queue += [(path, dest, None) for path in paths]
        if self._extraction is None:
            self._next_extraction()
        else:
            self._update_extract_box()

    def _next_extraction(self) -> None:
        if self._extract_queue and not self._closed:
            path, dest, password = self._extract_queue.pop(0)
            job = Extraction(
                path,
                dest,
                lambda result, error: GLib.idle_add(self._on_extracted, result, error),
                password,
            )
            self._extraction = job
            job.start()
        self._update_extract_box()

    def _update_extract_box(self) -> None:
        if self._closed:
            return
        if self._extraction is None:
            self.extract_spinner.stop()
            self.extract_box.hide()
            return
        waiting = f" (faltan {len(self._extract_queue)})" if self._extract_queue else ""
        self.extract_label.set_text(f"Extrayendo {self._extraction.archive.name}…{waiting}")
        self.extract_spinner.start()
        self.extract_box.show()

    def _cancel_extractions(self) -> None:
        self._extract_queue.clear()
        if self._extraction is not None:
            self._extraction.cancel()
            self.extract_label.set_text("Cancelando…")

    def _on_destroy_extractions(self, *_args) -> None:
        self._closed = True
        self._extract_queue.clear()
        if self._extraction is not None:
            self._extraction.cancel()

    def _on_extracted(self, result: Path | None, error: ArchiveError | None) -> bool:
        job = self._extraction
        if self._closed or job is None:
            return GLib.SOURCE_REMOVE
        if result is not None:
            if self.mode != "trash" and result.parent == self.current:
                self._pending_select = result.name
                self._files_changed()
            self.status.set_text(f"Extraído: {result.name}")
        elif isinstance(error, Cancelled):
            self.status.set_text("Extracción cancelada")
        elif isinstance(error, PasswordNeeded):
            label = f"Contraseña de «{job.archive.name}»"
            if error.wrong:
                label = f"La contraseña no es correcta. {label}"
            password = self._prompt("Archivo con contraseña", label, "", secret=True)
            if password:
                self._extract_queue.insert(0, (job.archive, job.dest_dir, password))
        else:
            self._error(f"{job.archive.name}\n\n{error}")
        # Hasta aquí _extraction sigue puesto: lo que se pida con un diálogo abierto espera su turno.
        self._extraction = None
        self._next_extraction()
        return GLib.SOURCE_REMOVE

    def _open_with_selected(self) -> None:
        rows = self._selected_rows()
        if len(rows) != 1 or rows[0]["is_dir"]:
            return
        path = Path(str(rows[0]["path"]))
        apps = _apps_for_path(path)
        if not apps:
            self._error(f"No hay aplicaciones conocidas para {content_type_for(path)}")
            return
        dialog = Gtk.Dialog(title="Abrir con…", transient_for=self, flags=0)
        self._style_dialog(dialog)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Abrir", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_default_size(420, 360)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        label = Gtk.Label(label=f"Abrir «{path.name}» con:")
        label.set_xalign(0)
        box.pack_start(label, False, False, 0)

        store = Gtk.ListStore(str, object)
        for app in apps:
            store.append([app.get_display_name() or app.get_name() or "Aplicación", app])
        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(False)
        app_cell = Gtk.CellRendererText()
        app_cell.set_padding(8, 6)
        tree.append_column(Gtk.TreeViewColumn("Aplicación", app_cell, text=0))
        tree.connect("row-activated", lambda *_a: dialog.response(Gtk.ResponseType.OK))
        tree.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
        if store.get_iter_first() is not None:
            tree.get_selection().select_iter(store.get_iter_first())
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(220)
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)

        remember = Gtk.CheckButton(label="Usar siempre para este tipo de archivo")
        box.pack_start(remember, False, False, 0)
        dialog.show_all()
        response = dialog.run()
        _model, iterator = tree.get_selection().get_selected()
        chosen = store.get_value(iterator, 1) if iterator is not None else None
        use_default = remember.get_active()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or chosen is None:
            return
        if use_default:
            try:
                chosen.set_as_default_for_type(content_type_for(path))
            except GLib.Error as exc:
                self._error(str(exc))
        self._open_file(path, app=chosen)

    def _copy(self) -> None:
        rows = self._selected_rows()
        if rows:
            self.clipboard = [Path(str(row["path"])) for row in rows]
            self.clipboard_mode = "copy"
            self._publish_system_clipboard(self.clipboard, "copy")

    def _cut(self) -> None:
        rows = self._selected_rows()
        if rows:
            self.clipboard = [Path(str(row["path"])) for row in rows]
            self.clipboard_mode = "cut"
            self._publish_system_clipboard(self.clipboard, "cut")

    def _publish_system_clipboard(self, paths: list[Path], mode: str) -> None:
        """Expose Ctrl+C/X to AidyChat and other apps via text/uri-list."""
        uris = file_uris(paths)
        if not uris:
            return
        # Keep payload alive for the clipboard owner callbacks.
        self._system_clip = {
            "uris": uris,
            "gnome": gnome_copied_files_payload(paths, mode),
            "text": "\n".join(uris),
        }
        # Gtk.Clipboard.set_with_data no existe en PyGObject; la API de selecciones
        # sí, y en Wayland y X11 deja a las otras apps pedir cada formato.
        clipboard = Gdk.SELECTION_CLIPBOARD
        Gtk.selection_clear_targets(self, clipboard)
        Gtk.selection_add_targets(self, clipboard, _CLIPBOARD_TARGETS)
        if not Gtk.selection_owner_set(self, clipboard, Gtk.get_current_event_time()):
            self._system_clip = None
            self.status.set_text("No se pudo usar el portapapeles del sistema")
            return
        count = len(uris)
        verb = "copiado" if mode == "copy" else "cortado"
        self.status.set_text(f"{count} {verb}{'' if count == 1 else 's'} al portapapeles")

    def _on_clipboard_get(self, _widget, selection_data: Gtk.SelectionData, info: int, _time: int) -> None:
        payload = self._system_clip or {}
        uris = list(payload.get("uris") or [])
        if not uris:
            return
        if info == _CLIP_URIS:
            selection_data.set_uris(uris)
        elif info == _CLIP_GNOME:
            selection_data.set(
                Gdk.Atom.intern("x-special/gnome-copied-files", False),
                8,
                bytes(payload.get("gnome") or b""),
            )
        else:
            selection_data.set_text(str(payload.get("text") or ""), -1)

    def _on_clipboard_clear(self, _widget, _event) -> bool:
        # Otra aplicación copió algo: el portapapeles del sistema ya no es nuestro.
        self._system_clip = None
        return False

    def _paste(self) -> None:
        if self.mode == "trash":
            self._error("No se puede pegar en la papelera")
            return
        if not self.clipboard or not self.clipboard_mode:
            return
        errors: list[str] = []
        for src in list(self.clipboard):
            try:
                if self.clipboard_mode == "cut":
                    move_entry(src, self.current)
                else:
                    copy_entry(src, self.current)
            except (OSError, ValueError) as exc:
                errors.append(f"{src.name}: {exc}")
        if self.clipboard_mode == "cut":
            self.clipboard = []
            self.clipboard_mode = None
        self._files_changed()
        if errors:
            self._error("\n".join(errors))

    def _rename(self) -> None:
        rows = self._selected_rows()
        if len(rows) != 1 or self.mode == "trash":
            return
        current = str(rows[0]["name"])
        name = self._prompt("Renombrar", "Nombre nuevo", current)
        if name is None or name == current:
            return
        try:
            renamed = rename_entry(Path(str(rows[0]["path"])), name)
        except (OSError, ValueError) as exc:
            self._error(str(exc))
            return
        self._pending_select = renamed.name
        self._files_changed()

    def _new_folder(self) -> None:
        if self.mode == "trash":
            self._error("No se pueden crear carpetas en la papelera")
            return
        name = self._prompt("Nueva carpeta", "Nombre de la carpeta", "Carpeta nueva")
        if name is None:
            return
        try:
            created = make_directory(self.current, name)
        except (OSError, ValueError) as exc:
            self._error(str(exc))
            return
        self._pending_select = created.name
        self._files_changed()

    def _trash_selected(self) -> None:
        rows = self._selected_rows()
        if not rows or self.mode == "trash":
            return
        errors: list[str] = []
        for row in rows:
            try:
                move_to_trash(Path(str(row["path"])))
            except (OSError, ValueError) as exc:
                errors.append(f"{row['name']}: {exc}")
        self._files_changed()
        if errors:
            self._error("\n".join(errors))

    def _restore_selected(self) -> None:
        rows = self._selected_rows()
        errors: list[str] = []
        for row in rows:
            trash_name = str(row["trash_name"])
            if not trash_name:
                continue
            try:
                restore_trash(trash_name)
            except (OSError, ValueError) as exc:
                errors.append(f"{row['name']}: {exc}")
        self._files_changed()
        if errors:
            self._error("\n".join(errors))

    def _delete_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        names = ", ".join(str(row["name"]) for row in rows[:6])
        if len(rows) > 6:
            names += "…"
        count = "1 elemento" if len(rows) == 1 else f"{len(rows)} elementos"
        if not self._confirm(
            f"¿Eliminar {count} para siempre?",
            secondary=f"{names}\n\nNo se podrá recuperar desde la papelera.",
            action="Eliminar",
            danger=True,
        ):
            return
        errors: list[str] = []
        for row in rows:
            try:
                if self.mode == "trash" and row["trash_name"]:
                    delete_trash_item(str(row["trash_name"]))
                else:
                    delete_path(Path(str(row["path"])))
            except (OSError, ValueError) as exc:
                errors.append(f"{row['name']}: {exc}")
        self._files_changed()
        if errors:
            self._error("\n".join(errors))

    def _properties(self) -> None:
        rows = self._selected_rows()
        if len(rows) != 1:
            return
        row = rows[0]
        path = Path(str(row["path"]))
        kind = "Carpeta" if row["is_dir"] else content_type_for(path)
        origin = f"\nOrigen: {row['origin']}" if row["origin"] else ""
        size = "—" if row["is_dir"] else human_size(path.stat().st_size if path.exists() else None)
        self._info(f"{row['name']}\nTipo: {kind}\nTamaño: {size}\nRuta: {path}{origin}")

    def _filter_prefix(self, prefix: str) -> None:
        self._prefix = prefix
        self._prefix_time = time.monotonic()
        self._reload()
        self.view.grab_focus()
        first = self.store.get_iter_first()
        if prefix and first is not None:  # Intro abre la primera coincidencia
            self._select_paths({self.store.get_value(first, COL_PATH)})

    def _type_prefix(self, event: Gdk.EventKey) -> bool:
        """A plain character over the list filters by how names start."""
        blocked = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
        code = Gdk.keyval_to_unicode(event.keyval)
        char = chr(code) if code else ""
        if event.state & blocked or not char.isprintable() or not char:
            return False
        typing = bool(self._prefix) and time.monotonic() - self._prefix_time < TYPING_PAUSE
        if char.isspace() and not typing:
            return False
        self._filter_prefix(self._prefix + char if typing else char)
        return True

    def _on_key(self, _widget, event: Gdk.EventKey) -> bool:
        key = Gdk.keyval_name(event.keyval) or ""
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(event.state & Gdk.ModifierType.MOD1_MASK)
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        focus = self.get_focus()
        editing = focus in {self.path_entry, self.search}
        if editing:
            if key == "Escape":
                if focus is self.search and self.search.get_text():
                    self.search.set_text("")
                    return True
                self._show_crumbs()
                self.view.grab_focus()
                return True
            return False
        if alt and key == "Left":
            self._back()
            return True
        if alt and key == "Right":
            self._forward()
            return True
        if alt and key == "Up":
            self._up()
            return True
        if self._prefix and key == "Escape":
            self._filter_prefix("")
            return True
        if self._prefix and key == "BackSpace":
            self._filter_prefix(self._prefix[:-1])
            return True
        if key in {"BackSpace", "Back"}:
            self._up()
            return True
        if ctrl and key in {"1"}:
            self._set_view_mode("list")
            return True
        if ctrl and key in {"2"}:
            self._set_view_mode("icons")
            return True
        if ctrl and key in {"l", "L"}:
            self._edit_path()
            return True
        if ctrl and shift and key in {"n", "N"}:
            self._new_folder()
            return True
        if ctrl and key in {"f", "F"}:
            self.search.grab_focus()
            return True
        if ctrl and key in {"h", "H"}:
            self.hidden_button.set_active(not self.hidden_button.get_active())
            return True
        if ctrl and key in {"c", "C"}:
            self._copy()
            return True
        if ctrl and key in {"x", "X"}:
            self._cut()
            return True
        if ctrl and key in {"v", "V"}:
            self._paste()
            return True
        if key == "F2":
            self._rename()
            return True
        if key == "F5":
            self._refresh()
            return True
        if key == "F9":
            self.details_button.set_active(not self.details_button.get_active())
            return True
        if key in {"Return", "KP_Enter"}:
            self._open_selected()
            return True
        if key in {"Delete", "KP_Delete"} and shift:
            self._delete_selected()
            return True
        if key in {"Delete", "KP_Delete"}:
            if self.mode == "trash":
                self._delete_selected()
            else:
                self._trash_selected()
            return True
        return self._type_prefix(event)

    def _prompt(self, title: str, label: str, text: str, *, secret: bool = False) -> str | None:
        dialog = Gtk.Dialog(title=title, transient_for=self, flags=0)
        self._style_dialog(dialog)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Aceptar", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        dialog.set_default_response(Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(16)
        box.set_spacing(10)
        caption = Gtk.Label(label=label)
        caption.set_xalign(0)
        box.add(caption)
        entry = Gtk.Entry()
        entry.set_text(text)
        entry.set_visibility(not secret)
        entry.set_activates_default(True)
        box.add(entry)
        dialog.set_default_size(380, 130)
        dialog.show_all()
        # Al renombrar se selecciona el nombre sin la extensión.
        stem = Path(text).stem if "." in text.strip(".") else text
        entry.select_region(0, len(stem))
        response = dialog.run()
        value = entry.get_text()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return None
        return value

    def _style_dialog(self, dialog: Gtk.Dialog) -> None:
        dialog.get_style_context().add_class("aidycexplorer")
        dialog.get_style_context().add_class("explorer-dialog")

    def _confirm(self, text: str, *, secondary: str = "", action: str = "Aceptar", danger: bool = False) -> bool:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text=text,
        )
        self._style_dialog(dialog)
        if secondary:
            dialog.format_secondary_text(secondary)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        confirm = dialog.add_button(action, Gtk.ResponseType.OK)
        confirm.get_style_context().add_class("destructive-action" if danger else "suggested-action")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def _error(self, text: str) -> None:
        self._message(text, Gtk.MessageType.ERROR)

    def _info(self, text: str) -> None:
        self._message(text, Gtk.MessageType.INFO)

    def _message(self, text: str, kind: Gtk.MessageType) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=kind,
            buttons=Gtk.ButtonsType.CLOSE,
            text=text,
        )
        self._style_dialog(dialog)
        dialog.run()
        dialog.destroy()


def _folder_mtime(path: Path) -> str:
    try:
        return friendly_mtime(path.stat().st_mtime)
    except OSError:
        return ""


def _folder_count(path: Path, limit: int = 5000) -> str:
    """«12 elementos» for the details panel; stops counting at limit."""
    count = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                count += 1
                if count >= limit:
                    return f"Más de {limit} elementos"
    except OSError:
        return "Sin acceso"
    if count == 0:
        return "Vacía"
    return f"{count} elemento" + ("" if count == 1 else "s")


def _mounted_places() -> list[tuple[str, Path, Gio.Mount]]:
    places: list[tuple[str, Path, Gio.Mount]] = []
    try:
        monitor = Gio.VolumeMonitor.get()
        mounts = monitor.get_mounts()
    except Exception:
        return places
    home = str(Path.home())
    for mount in mounts:
        root = mount.get_root()
        if root is None:
            continue
        location = root.get_path()
        if not location or location in {"/", home, "/home"}:
            continue
        name = mount.get_name() or location
        places.append((name, Path(location), mount))
    return places


def _quit_when_player_closes(*_args) -> None:
    """Closing the explorer leaves an open player (music) running."""
    import sys

    player = sys.modules.get(f"{__package__}.player")
    current = getattr(player, "_player", None) if player else None
    if current is None:
        Gtk.main_quit()
    else:
        current.connect("destroy", lambda *_a: Gtk.main_quit())


def run(locations: list[str] | None = None) -> int:
    _install_style()
    mode, path, select = resolve_start(locations)
    if mode == "path" and not path.is_dir():
        path = Path.home()
        select = None
    window = ExplorerWindow(path, mode=mode, select=select)
    window.connect("destroy", _quit_when_player_closes)
    window.show_all()
    Gtk.main()
    return 0
