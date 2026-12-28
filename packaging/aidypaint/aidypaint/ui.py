"""GTK paint window styled after classic Paint."""

from __future__ import annotations

from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
import math  # noqa: E402

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from .animation import AnimationModel, Frame, clone_surface
from .animation_ui import AnimatorWindow, surface_from_pixbuf_fast
from .animation_ui import _install_css as _install_animation_css
from .branding import apply_branding, load_logo_pixbuf
from .canvas import PALETTE, TEXT_FONT_CSS, CanvasModel, PaintColor, Tool, render_guide_preview
from .crop import HANDLES, RATIOS, CropBox
from .guide import GUIDE_TEMPLATES, GuideTemplate
from .icons import draw_tool_icon
from .loader import WRITABLE_SUFFIXES, load_pixbuf

# Categorized emoji picker (Noto Color Emoji / fontconfig fallback).
EMOJI_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Caras",
        (
            "😀", "😁", "😂", "🤣", "😃", "😄", "😅", "😆",
            "😉", "😊", "😍", "🥰", "😘", "😎", "🤔", "🙄",
            "😴", "😮", "😢", "😭", "😤", "😡", "🤯", "🤗",
            "🤩", "🥳", "😇", "🙃", "😋", "😜", "🤪", "😏",
        ),
    ),
    (
        "Gestos",
        (
            "👍", "👎", "👏", "🙏", "💪", "✌️", "🤞", "🤝",
            "👋", "🖐️", "👌", "🤙", "👈", "👉", "👆", "👇",
            "💯", "🔥", "⭐", "✨", "🎉", "🎊", "✅", "❌",
        ),
    ),
    (
        "Frutas",
        (
            "🍎", "🍏", "🍐", "🍊", "🍋", "🍌", "🍉", "🍇",
            "🍓", "🫐", "🍈", "🍒", "🍑", "🥭", "🍍", "🥥",
            "🥝", "🍅", "🫒", "🥑", "🌶️", "🌽", "🥕", "🥦",
        ),
    ),
    (
        "Comida",
        (
            "🍔", "🍟", "🍕", "🌭", "🥪", "🌮", "🌯", "🥙",
            "🍝", "🍜", "🍣", "🍤", "🥗", "🍿", "🍩", "🍪",
            "🎂", "🧁", "🍦", "🍫", "🍬", "🍭", "☕", "🧃",
        ),
    ),
    (
        "Animales",
        (
            "🐶", "🐱", "🐭", "🐹", "🐰", "🦊", "🐻", "🐼",
            "🐨", "🐯", "🦁", "🐮", "🐷", "🐸", "🐵", "🦄",
            "🐔", "🐧", "🐦", "🐤", "🦆", "🦅", "🦉", "🐝",
            "🦋", "🐞", "🐢", "🐍", "🐙", "🐠", "🐬", "🐳",
        ),
    ),
    (
        "Naturaleza",
        (
            "🌸", "🌺", "🌻", "🌹", "🌷", "🌼", "🍀", "🌿",
            "🌵", "🌴", "🌲", "🌳", "🌈", "☀️", "🌙", "⭐",
            "⚡", "❄️", "💧", "🔥", "🌊", "⛰️", "🌋", "🌍",
        ),
    ),
    (
        "Corazones",
        (
            "❤️", "🧡", "💛", "💚", "💙", "💜", "🖤", "🤍",
            "🤎", "💔", "❣️", "💕", "💞", "💓", "💗", "💖",
        ),
    ),
    (
        "Objetos",
        (
            "💡", "📌", "📎", "🖊️", "✏️", "📘", "📦", "🎁",
            "🎈", "🧸", "🎮", "🎧", "📷", "💻", "⌚", "🔑",
            "🚗", "✈️", "🚀", "🏠", "⚽", "🏀", "🎯", "🧩",
        ),
    ),
)

EMOJI_PICKER = tuple(emoji for _label, items in EMOJI_CATEGORIES for emoji in items)

TEAL = "#0B3D4A"
MINT = "#3DDC97"
BG = "#F0F2F4"
INK = "#1B2428"
PANEL = "#ECEFF1"
CANVAS_BG = "#9AA7AD"

IMAGE_FILTER_NAMES = ("*.png", "*.jpg", "*.jpeg", "*.bmp")

TOOL_META: dict[Tool, tuple[str, str]] = {
    Tool.SELECT: ("Selección", "Seleccionar; arrastra los cuadritos para redimensionar"),
    Tool.PENCIL: ("Lápiz", "Trazo fino de 1 px"),
    Tool.BRUSH: ("Pincel", "Pincel redondo"),
    Tool.ERASER: ("Borrador", "Borrar al color de fondo"),
    Tool.FILL: ("Relleno", "Cubo de pintura"),
    Tool.PICKER: ("Gotero", "Tomar color del lienzo"),
    Tool.TEXT: ("Texto", "Escribir letras en el lienzo"),
    Tool.LINE: ("Línea", "Línea recta"),
    Tool.RECT: ("Rectángulo", "Rectángulo"),
    Tool.ROUNDED: ("Redondeado", "Rectángulo redondeado"),
    Tool.ELLIPSE: ("Elipse", "Elipse / óvalo"),
    Tool.TRIANGLE: ("Triángulo", "Triángulo"),
    Tool.DIAMOND: ("Rombo", "Rombo / diamante"),
    Tool.ARROW: ("Flecha", "Flecha"),
}

ZOOM_MIN = 0.05
ZOOM_MAX = 8.0
ZOOM_STEP = 1.25
CANVAS_PAD = 18


def _install_style() -> None:
    css = Gtk.CssProvider()
    css.load_from_data(
        f"""
        window.aidypaint {{ background: {BG}; color: {INK}; }}
        window.aidypaint label {{ color: {INK}; }}
        .paint-header {{ background: {TEAL}; padding: 6px 10px; }}
        window.aidypaint .paint-header label {{ color: #ffffff; }}
        menubar {{
            background: #f7f8f9;
            border-bottom: 1px solid #d5dbe0;
            padding: 0 4px;
        }}
        /* Menús desplegables y listas de opciones: fondo sólido y borde, para
           que no se confundan con lo que hay detrás. */
        menu, .menu, .context-menu {{
            background-color: #ffffff;
            border: 1px solid #b8c2c8;
            border-radius: 6px;
            padding: 4px 0;
        }}
        menu menuitem {{ padding: 6px 16px; color: {INK}; }}
        menu menuitem label {{ color: {INK}; }}
        menu menuitem:hover {{ background-color: #FFE9A8; }}
        menu menuitem:disabled label {{ color: #9aa5ab; }}
        menu separator {{ background-color: #dfe4e7; margin: 4px 0; }}
        window.aidypaint entry, window.aidypaint spinbutton {{
            background-color: #ffffff;
            color: {INK};
        }}
        .paint-toolbox, .paint-options, .paint-layers {{
            background: {PANEL};
            border-right: 1px solid #cfd6da;
        }}
        .paint-layers {{
            border-right: none;
            border-left: 1px solid #cfd6da;
            padding: 8px;
        }}
        .paint-colors {{
            background: {PANEL};
            border-top: 1px solid #cfd6da;
            padding: 8px 10px;
        }}
        .paint-toolbox {{ padding: 8px 6px; }}
        .paint-options {{ padding: 8px; }}
        .paint-layer-row {{
            background: #ffffff;
            border: 1px solid #d5dbe0;
            border-radius: 4px;
            padding: 2px 4px;
        }}
        .paint-layer-row.active {{
            background: #d7f5e8;
            border-color: {TEAL};
        }}
        .paint-section-title {{
            font-size: 11px;
            font-weight: 700;
            color: #4a5a62;
        }}
        button.paint-icon {{
            background: #ffffff;
            background-image: none;
            border: 1px solid #c5ced3;
            border-radius: 4px;
            min-width: 34px;
            min-height: 34px;
            padding: 2px;
            color: {INK};
            box-shadow: none;
        }}
        button.paint-icon:hover {{
            background: #e8f6ef;
            border-color: {MINT};
        }}
        button.paint-icon.active {{
            background: #d7f5e8;
            border-color: {TEAL};
        }}
        button.paint-soft {{
            background: #ffffff;
            background-image: none;
            border: 1px solid #c5ced3;
            border-radius: 4px;
            padding: 4px 10px;
            color: {INK};
        }}
        button.paint-soft:hover {{ background: #eef3f5; }}
        button.paint-header-btn, button.paint-header-btn label {{
            background: transparent;
            color: #ffffff;
            border: 1px solid rgba(255,255,255,0.35);
            border-radius: 6px;
        }}
        button.paint-swatch {{
            min-width: 20px;
            min-height: 20px;
            border-radius: 2px;
            border: 1px solid rgba(16,32,39,0.28);
            padding: 0;
            background-image: none;
        }}
        .paint-canvas-frame {{ background: {CANVAS_BG}; }}
        .paint-status {{
            background: #e6ebef;
            border-top: 1px solid #cfd6da;
            padding: 3px 10px;
        }}
        frame.paint-textbox {{
            background-color: transparent;
            background-image: none;
            border: 1px dashed rgba(11, 61, 74, 0.45);
            border-radius: 2px;
            padding: 0;
            box-shadow: none;
        }}
        frame.paint-textbox border {{
            border-style: none;
            border-width: 0;
        }}
        frame.paint-textbox textview,
        frame.paint-textbox textview text {{
            background-color: transparent;
            background-image: none;
            color: {INK};
        }}
        .paint-textbox-grip {{
            background-color: rgba(255, 255, 255, 0.01);
            background-image: none;
            border: none;
            color: {TEAL};
            font-size: 11px;
            padding: 0 4px;
            min-height: 16px;
        }}
        .paint-textbox-grip label {{
            color: {TEAL};
            background-color: transparent;
        }}
        .paint-guide {{
            background: #FFF8E1;
            border-bottom: 3px solid #FFC90E;
            padding: 8px 12px;
        }}
        .paint-guide label, .paint-guide checkbutton label {{ color: {INK}; }}
        .paint-guide-title {{ font-size: 19px; font-weight: 800; color: {TEAL}; }}
        .paint-guide-hint {{ font-size: 16px; color: {INK}; }}
        .paint-guide-feedback {{ font-size: 16px; font-weight: 700; }}
        .paint-guide-feedback.ok {{ color: #1E8E3E; }}
        .paint-guide-feedback.retry {{ color: #D35400; }}
        .paint-guide-feedback.done {{ color: #A349A4; }}
        .paint-guide-feedback.info {{ color: #4a5a62; }}
        button.paint-guide-btn {{
            background: #ffffff;
            background-image: none;
            border: 2px solid #FFC90E;
            border-radius: 10px;
            padding: 6px 12px;
            font-size: 15px;
            font-weight: 700;
            color: {INK};
        }}
        button.paint-guide-btn:hover {{ background: #FFF2C2; }}
        button.paint-guide-btn:disabled {{ opacity: 0.4; border-color: #d5dbe0; }}
        .paint-anim {{
            background: #E6F4FB;
            border-bottom: 2px solid #9fd0e8;
            padding: 6px 10px;
        }}
        .paint-anim label, .paint-anim checkbutton label {{ color: {INK}; }}
        .paint-anim flowboxchild {{ padding: 0; background: transparent; }}
        .paint-anim-title {{ font-size: 16px; color: {TEAL}; margin-right: 6px; }}
        button.paint-anim-btn {{
            background: #ffffff;
            border: 1px solid #b8c9d2;
            border-radius: 8px;
            padding: 4px 10px;
        }}
        button.paint-anim-btn:hover {{ background: #FFF2C2; }}
        button.paint-anim-btn:disabled {{ opacity: 0.4; }}
        button.paint-anim-primary {{ background: {MINT}; border-color: #23b179; font-weight: 800; }}
        button.paint-anim-primary:hover {{ background: #5fe6ab; }}
        button.paint-anim-play {{ font-weight: 800; }}
        button.paint-guide-card {{
            background: #ffffff;
            background-image: none;
            border: 2px solid #d5dbe0;
            border-radius: 14px;
            padding: 8px;
        }}
        button.paint-guide-card:hover {{ border-color: #FFC90E; background: #FFF8E1; }}
        .paint-guide-card-name {{ font-size: 16px; font-weight: 800; color: {INK}; }}
        .paint-guide-picker-title {{ font-size: 22px; font-weight: 800; color: {TEAL}; }}
        """.encode()
    )
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(),
        css,
        Gtk.STYLE_PROVIDER_PRIORITY_USER,
    )


def _pixbuf_from_surface(surface: cairo.ImageSurface) -> GdkPixbuf.Pixbuf:
    width = surface.get_width()
    height = surface.get_height()
    stride = surface.get_stride()
    data = bytes(surface.get_data())
    rgba = bytearray(width * height * 4)
    for y in range(height):
        src_row = y * stride
        dst_row = y * width * 4
        for x in range(width):
            i = src_row + x * 4
            o = dst_row + x * 4
            b, g, r, a = data[i], data[i + 1], data[i + 2], data[i + 3]
            rgba[o] = r
            rgba[o + 1] = g
            rgba[o + 2] = b
            rgba[o + 3] = a
    return GdkPixbuf.Pixbuf.new_from_data(
        bytes(rgba),
        GdkPixbuf.Colorspace.RGB,
        True,
        8,
        width,
        height,
        width * 4,
        None,
        None,
    )


class PaintWindow(Gtk.Window):
    def __init__(self, open_path: str | None = None, *, crop: bool = False) -> None:
        super().__init__(title="AidyPaint")
        self.set_default_size(1180, 780)
        self.set_border_width(0)
        self.get_style_context().add_class("aidypaint")
        apply_branding(self)

        self.model = CanvasModel()
        self.model.changed_callbacks.append(self._on_model_changed)
        self.zoom = 1.0
        self._zoom_scroll_acc = 0.0
        self._tool_buttons: dict[Tool, Gtk.Button] = {}
        self._swatch_buttons: list[Gtk.Button] = []
        self._color_providers: dict[Gtk.Widget, Gtk.CssProvider] = {}
        self._clipboard_surface: cairo.ImageSurface | None = None
        self._inline_text: dict[str, object] | None = None
        self._committing_text = False
        self._text_box_gen = 0
        self._text_drag: dict[str, float] | None = None
        self._suppress_text_focus_commit = False
        self._guide_timer: int | None = None
        self._guide_phase = 0.0
        self._guide_colored_default = True
        self._animator: AnimatorWindow | None = None
        self._canvas_onion: cairo.ImageSurface | None = None
        # Recorte: marco activo, arrastre en curso y copia reducida del dibujo.
        self._crop: CropBox | None = None
        self._crop_drag: tuple[str, float, float, tuple[float, float, float, float]] | None = None
        self._crop_backdrop: cairo.ImageSurface | None = None
        self._crop_autofit = False
        # Animación: la lista de fotogramas y cuál está ahora en el lienzo.
        self.anim = AnimationModel()
        self.anim.changed_callbacks.append(self._on_anim_changed)
        self._anim_mode = False
        self._anim_frame: Frame | None = None
        self._anim_thumbs: list[Gtk.Button] = []
        _install_animation_css()

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)
        root.pack_start(self._build_header(), False, False, 0)
        root.pack_start(self._build_menubar(), False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.pack_start(body, True, True, 0)
        body.pack_start(self._vscroll(self._build_toolbox()), False, False, 0)
        body.pack_start(self._vscroll(self._build_options()), False, False, 0)
        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        center.pack_start(self._build_guide_bar(), False, False, 0)
        center.pack_start(self._build_anim_bar(), False, False, 0)
        center.pack_start(self._build_crop_bar(), False, False, 0)
        center.pack_start(self._build_canvas_area(), True, True, 0)
        body.pack_start(center, True, True, 0)
        body.pack_start(self._build_layers_panel(), False, False, 0)

        root.pack_start(self._build_colors(), False, False, 0)
        root.pack_start(self._build_status(), False, False, 0)

        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("scroll-event", self._on_scroll_zoom)
        self.connect("delete-event", self._on_close)
        self.connect("key-press-event", self._on_key)
        self._refresh_chrome()

        if open_path:
            self._open_file(Path(open_path))
            if crop and self.model.path:
                self._crop_start()

    @staticmethod
    def _vscroll(child: Gtk.Widget) -> Gtk.Widget:
        """Columna con scroll vertical: en pantallas bajas (768 px) la ventana
        puede encogerse y la paleta de colores de abajo sigue a la vista."""
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_width(True)
        scroll.set_overlay_scrolling(True)
        scroll.add(child)
        return scroll

    def _build_header(self) -> Gtk.Box:
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.get_style_context().add_class("paint-header")
        logo = load_logo_pixbuf(24)
        if logo is not None:
            header.pack_start(Gtk.Image.new_from_pixbuf(logo), False, False, 0)
        title = Gtk.Label()
        title.set_markup("<b>AidyPaint</b>")
        title.set_xalign(0)
        header.pack_start(title, False, False, 0)
        header.pack_start(Gtk.Label(label=""), True, True, 0)
        about = Gtk.Button(label="Acerca de")
        about.get_style_context().add_class("paint-header-btn")
        about.connect("clicked", lambda *_: self._show_about())
        header.pack_end(about, False, False, 0)
        learn = Gtk.Button(label="🖍️ Aprende a dibujar")
        learn.get_style_context().add_class("paint-header-btn")
        learn.set_tooltip_text("Dibujos guiados figura a figura (casa, carro, silla…)")
        learn.connect("clicked", lambda *_: self._open_guide_picker())
        header.pack_end(learn, False, False, 0)
        animate = Gtk.Button(label="🎞️ Animación")
        animate.get_style_context().add_class("paint-header-btn")
        animate.set_tooltip_text("Simulador de movimiento: junta varias imágenes y míralas animadas")
        animate.connect("clicked", lambda *_: self._anim_start())
        header.pack_end(animate, False, False, 0)
        crop = Gtk.Button(label="✂️ Recortar")
        crop.get_style_context().add_class("paint-header-btn")
        crop.set_tooltip_text("Recortar en cuadrado, 16:9, 9:16, 4:3… o libre (Ctrl+Mayús+X)")
        crop.connect("clicked", lambda *_: self._crop_start())
        header.pack_end(crop, False, False, 0)
        return header

    def _build_menubar(self) -> Gtk.MenuBar:
        bar = Gtk.MenuBar()

        def add_menu(title: str, items: list[tuple[str, object]]) -> None:
            menu = Gtk.Menu()
            item = Gtk.MenuItem(label=title)
            item.set_submenu(menu)
            bar.append(item)
            for label, handler in items:
                if label == "-":
                    menu.append(Gtk.SeparatorMenuItem())
                    continue
                entry = Gtk.MenuItem(label=label)
                entry.connect("activate", lambda _i, cb=handler: cb())
                menu.append(entry)

        add_menu(
            "Archivo",
            [
                ("Nuevo", self._new_document),
                ("Abrir…", self._open_dialog),
                ("Guardar", self._save),
                ("Guardar como…", self._save_as),
                ("-", lambda: None),
                ("Salir", self._request_quit),
            ],
        )
        add_menu(
            "Editar",
            [
                ("Deshacer", self.model.undo),
                ("Rehacer", self.model.redo),
                ("-", lambda: None),
                ("Cortar", self._cut),
                ("Copiar", self._copy),
                ("Pegar", self._paste),
                ("Eliminar selección", self._delete_selection),
                ("Seleccionar todo", self._select_all),
                ("-", lambda: None),
                ("Transformar → Escalar 110%", lambda: self._transform_scale(1.1)),
                ("Transformar → Escalar 90%", lambda: self._transform_scale(0.9)),
                ("Transformar → Rotar 90°", lambda: self._transform_rotate(90)),
                ("Transformar → Rotar -90°", lambda: self._transform_rotate(-90)),
                ("Rotar…", self._rotate_dialog),
                ("Extruir…", self._extrude_dialog),
                ("Perforar selección", lambda: self._perforate(False)),
                ("Perforar en todas las capas", lambda: self._perforate(True)),
                ("Brillo / contraste…", self._brightness_dialog),
            ],
        )
        add_menu(
            "Capa",
            [
                ("Nueva capa", self.model.add_layer),
                ("Duplicar capa", self.model.duplicate_layer),
                ("Eliminar capa", lambda: self.model.delete_layer()),
                ("Fusionar hacia abajo", lambda: self.model.merge_down()),
                ("-", lambda: None),
                ("Subir capa", lambda: self.model.move_layer(1)),
                ("Bajar capa", lambda: self.model.move_layer(-1)),
            ],
        )
        add_menu(
            "Imagen",
            [
                ("Recortar…", self._crop_start),
                ("Atributos del lienzo…", self._resize_dialog),
                ("Limpiar imagen", self._clear_image),
            ],
        )
        add_menu(
            "Ver",
            [
                ("Acercar", lambda: self._set_zoom(self.zoom * ZOOM_STEP)),
                ("Alejar", lambda: self._set_zoom(self.zoom / ZOOM_STEP)),
                ("Zoom 100%", lambda: self._set_zoom(1.0)),
                ("-", lambda: None),
                ("Zoom 50%", lambda: self._set_zoom(0.5)),
                ("Zoom 200%", lambda: self._set_zoom(2.0)),
                ("Zoom 400%", lambda: self._set_zoom(4.0)),
                ("-", lambda: None),
                ("Mostrar cuadrícula", self._toggle_grid),
            ],
        )
        guide_items: list[tuple[str, object]] = [("Elegir dibujo…", self._open_guide_picker), ("-", lambda: None)]
        for template in GUIDE_TEMPLATES:
            guide_items.append(
                (f"{template.emoji} {template.name}", lambda t=template: self._begin_guide(t))
            )
        guide_items += [("-", lambda: None), ("Terminar dibujo guiado", self._stop_guide)]
        add_menu("Aprende a dibujar", guide_items)
        add_menu(
            "Animación",
            [
                ("Empezar / seguir animando", self._anim_start),
                ("➕ Nuevo fotograma", lambda: self._anim_new()),
                ("Fotograma anterior (RePág)", lambda: self._anim_step(-1)),
                ("Fotograma siguiente (AvPág)", lambda: self._anim_step(1)),
                ("-", lambda: None),
                ("▶ Ver la animación…", self._anim_play),
                ("Importar imágenes, sprites o GIF…", self._open_animator),
                ("-", lambda: None),
                ("Terminar de animar", self._anim_leave),
            ],
        )
        return bar

    def _icon_button(self, tool: Tool) -> Gtk.Button:
        button = Gtk.Button()
        button.get_style_context().add_class("paint-icon")
        label, tip = TOOL_META[tool]
        button.set_tooltip_text(label + " — " + tip)
        area = Gtk.DrawingArea()
        area.set_size_request(28, 28)
        area.connect("draw", lambda _w, ctx, t=tool: (draw_tool_icon(ctx, t, 28.0), False)[1])
        button.add(area)
        button.connect("clicked", lambda _b, t=tool: self._set_tool(t))
        self._tool_buttons[tool] = button
        return button

    def _build_toolbox(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_size_request(92, -1)
        box.get_style_context().add_class("paint-toolbox")

        title = Gtk.Label(label="Herramientas", xalign=0)
        title.get_style_context().add_class("paint-section-title")
        box.pack_start(title, False, False, 0)

        tools_grid = Gtk.Grid()
        tools_grid.set_row_spacing(4)
        tools_grid.set_column_spacing(4)
        main_tools = (
            Tool.SELECT,
            Tool.PENCIL,
            Tool.BRUSH,
            Tool.ERASER,
            Tool.FILL,
            Tool.PICKER,
            Tool.TEXT,
        )
        for index, tool in enumerate(main_tools):
            tools_grid.attach(self._icon_button(tool), index % 2, index // 2, 1, 1)
        box.pack_start(tools_grid, False, False, 0)

        shapes_title = Gtk.Label(label="Formas", xalign=0)
        shapes_title.get_style_context().add_class("paint-section-title")
        box.pack_start(shapes_title, False, False, 0)

        shapes_grid = Gtk.Grid()
        shapes_grid.set_row_spacing(4)
        shapes_grid.set_column_spacing(4)
        shapes = (
            Tool.LINE,
            Tool.RECT,
            Tool.ROUNDED,
            Tool.ELLIPSE,
            Tool.TRIANGLE,
            Tool.DIAMOND,
            Tool.ARROW,
        )
        for index, tool in enumerate(shapes):
            shapes_grid.attach(self._icon_button(tool), index % 2, index // 2, 1, 1)
        box.pack_start(shapes_grid, False, False, 0)
        return box

    def _build_options(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_size_request(160, -1)
        box.get_style_context().add_class("paint-options")

        title = Gtk.Label(label="Opciones", xalign=0)
        title.get_style_context().add_class("paint-section-title")
        box.pack_start(title, False, False, 0)

        box.pack_start(Gtk.Label(label="Grosor", xalign=0), False, False, 0)
        self.size_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 64, 1)
        self.size_scale.set_value(self.model.brush_size)
        self.size_scale.set_draw_value(True)
        self.size_scale.connect("value-changed", self._on_size_changed)
        box.pack_start(self.size_scale, False, False, 0)

        box.pack_start(Gtk.Label(label="Opacidad pincel", xalign=0), False, False, 0)
        self.opacity_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 100, 1)
        self.opacity_scale.set_value(self.model.brush_opacity * 100)
        self.opacity_scale.set_draw_value(True)
        self.opacity_scale.connect("value-changed", self._on_opacity_changed)
        box.pack_start(self.opacity_scale, False, False, 0)

        # Classic paint line-width presets.
        presets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for width in (1, 3, 5, 8, 12):
            btn = Gtk.Button()
            btn.get_style_context().add_class("paint-soft")
            btn.set_tooltip_text(f"{width} px")
            area = Gtk.DrawingArea()
            area.set_size_request(22, 18)

            def draw_preset(_w: Gtk.DrawingArea, ctx: cairo.Context, w: int = width) -> bool:
                alloc = _w.get_allocation()
                ctx.set_source_rgb(0.12, 0.16, 0.18)
                ctx.set_line_width(w)
                ctx.set_line_cap(cairo.LINE_CAP_ROUND)
                mid = alloc.height / 2
                ctx.move_to(4, mid)
                ctx.line_to(alloc.width - 4, mid)
                ctx.stroke()
                return False

            area.connect("draw", draw_preset)
            btn.add(area)
            btn.connect("clicked", lambda _b, w=width: self.size_scale.set_value(w))
            presets.pack_start(btn, False, False, 0)
        box.pack_start(presets, False, False, 0)

        self.fill_toggle = Gtk.CheckButton(label="Rellenar formas")
        self.fill_toggle.set_active(self.model.filled_shapes)
        self.fill_toggle.connect("toggled", self._on_fill_toggled)
        box.pack_start(self.fill_toggle, False, False, 0)

        self.bg_select_toggle = Gtk.CheckButton(label="Selección con fondo")
        self.bg_select_toggle.set_active(self.model.select_include_background)
        self.bg_select_toggle.set_tooltip_text(
            "Activado: mueve el rectángulo completo.\n"
            "Desactivado: quita el color de fondo (2.º color) y deja transparente."
        )
        self.bg_select_toggle.connect("toggled", self._on_bg_select_toggled)
        box.pack_start(self.bg_select_toggle, False, False, 0)

        box.pack_start(Gtk.Label(label="Tamaño de texto", xalign=0), False, False, 0)
        self.text_size_spin = Gtk.SpinButton.new_with_range(8, 200, 1)
        self.text_size_spin.set_value(self.model.text_size)
        self.text_size_spin.connect("value-changed", self._on_text_size_changed)
        box.pack_start(self.text_size_spin, False, False, 0)

        emoji_btn = Gtk.Button(label="Emojis…")
        emoji_btn.get_style_context().add_class("paint-soft")
        emoji_btn.set_tooltip_text("Insertar emoji (frutas, caras, comida…)")
        emoji_btn.connect("clicked", self._on_emoji_button)
        box.pack_start(emoji_btn, False, False, 0)
        self._emoji_popover = Gtk.Popover.new(emoji_btn)
        self._emoji_popover.set_position(Gtk.PositionType.RIGHT)
        emoji_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        emoji_box.set_border_width(8)
        emoji_box.pack_start(Gtk.Label(label="Clic para insertar", xalign=0), False, False, 0)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(280)
        scrolled.set_max_content_height(360)
        scrolled.set_propagate_natural_width(True)
        categories = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for cat_label, items in EMOJI_CATEGORIES:
            categories.pack_start(Gtk.Label(label=cat_label, xalign=0), False, False, 0)
            grid = Gtk.Grid()
            grid.set_column_spacing(2)
            grid.set_row_spacing(2)
            for index, emoji in enumerate(items):
                btn = Gtk.Button(label=emoji)
                btn.set_relief(Gtk.ReliefStyle.NONE)
                btn.set_tooltip_text(emoji)
                btn.connect("clicked", self._on_emoji_picked, emoji)
                grid.attach(btn, index % 8, index // 8, 1, 1)
            categories.pack_start(grid, False, False, 0)
        scrolled.add(categories)
        emoji_box.pack_start(scrolled, True, True, 0)
        emoji_box.show_all()
        self._emoji_popover.add(emoji_box)

        box.pack_start(Gtk.Label(label="Tamaño selección", xalign=0), False, False, 0)
        sel_scale_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sel_smaller = Gtk.Button(label="−")
        sel_smaller.get_style_context().add_class("paint-soft")
        sel_smaller.set_tooltip_text("Hacer la selección más pequeña (90%)")
        sel_smaller.connect("clicked", lambda *_: self._transform_scale(0.9))
        sel_larger = Gtk.Button(label="+")
        sel_larger.get_style_context().add_class("paint-soft")
        sel_larger.set_tooltip_text("Hacer la selección más grande (110%)")
        sel_larger.connect("clicked", lambda *_: self._transform_scale(1.1))
        sel_scale_row.pack_start(sel_smaller, False, False, 0)
        sel_scale_row.pack_start(sel_larger, False, False, 0)
        sel_scale_row.pack_start(Gtk.Label(label="o arrastra los cuadritos", xalign=0), False, False, 0)
        box.pack_start(sel_scale_row, False, False, 0)

        box.pack_start(Gtk.Label(label="Zoom", xalign=0), False, False, 0)
        zoom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        zoom_out = Gtk.Button(label="−")
        zoom_out.get_style_context().add_class("paint-soft")
        zoom_out.set_tooltip_text("Alejar (Ctrl+-)")
        zoom_out.connect("clicked", lambda *_: self._set_zoom(self.zoom / ZOOM_STEP))
        zoom_in = Gtk.Button(label="+")
        zoom_in.get_style_context().add_class("paint-soft")
        zoom_in.set_tooltip_text("Acercar (Ctrl++)")
        zoom_in.connect("clicked", lambda *_: self._set_zoom(self.zoom * ZOOM_STEP))
        zoom_reset = Gtk.Button(label="100%")
        zoom_reset.get_style_context().add_class("paint-soft")
        zoom_reset.connect("clicked", lambda *_: self._set_zoom(1.0))
        self.zoom_label = Gtk.Label(label="100%")
        zoom_row.pack_start(zoom_out, False, False, 0)
        zoom_row.pack_start(zoom_in, False, False, 0)
        zoom_row.pack_start(zoom_reset, False, False, 0)
        zoom_row.pack_start(self.zoom_label, False, False, 0)
        box.pack_start(zoom_row, False, False, 0)

        size_btn = Gtk.Button(label="Tamaño del lienzo…")
        size_btn.get_style_context().add_class("paint-soft")
        size_btn.connect("clicked", lambda *_: self._resize_dialog())
        box.pack_start(size_btn, False, False, 0)

        self.grid_toggle = Gtk.CheckButton(label="Cuadrícula")
        self.grid_toggle.set_active(self.model.show_grid)
        self.grid_toggle.connect("toggled", self._on_grid_toggled)
        box.pack_start(self.grid_toggle, False, False, 0)
        self.snap_toggle = Gtk.CheckButton(label="Ajustar formas a la cuadrícula")
        self.snap_toggle.set_active(self.model.snap_to_grid)
        self.snap_toggle.set_tooltip_text(
            "Las líneas, rectángulos, elipses y demás formas se pegan a las intersecciones"
        )
        self.snap_toggle.connect("toggled", self._on_snap_toggled)
        box.pack_start(self.snap_toggle, False, False, 0)
        box.pack_start(Gtk.Label(label="Tamaño cuadrícula", xalign=0), False, False, 0)
        self.grid_spin = Gtk.SpinButton.new_with_range(4, 200, 1)
        self.grid_spin.set_value(self.model.grid_size)
        self.grid_spin.connect("value-changed", self._on_grid_size_changed)
        box.pack_start(self.grid_spin, False, False, 0)

        undo = Gtk.Button(label="Deshacer")
        undo.get_style_context().add_class("paint-soft")
        undo.connect("clicked", lambda *_: self.model.undo())
        redo = Gtk.Button(label="Rehacer")
        redo.get_style_context().add_class("paint-soft")
        redo.connect("clicked", lambda *_: self.model.redo())
        box.pack_start(undo, False, False, 0)
        box.pack_start(redo, False, False, 0)

        tip = Gtk.Label()
        tip.set_line_wrap(True)
        tip.set_xalign(0)
        tip.set_markup(
            "<span size='small'>Texto: cuadro transparente\n"
            "Selección ± fondo = 2.º color\n"
            "Cuadritos = redimensionar (Shift = proporción)</span>"
        )
        box.pack_end(tip, False, False, 0)
        return box

    def _build_colors(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bar.get_style_context().add_class("paint-colors")

        wells = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.color1_well = Gtk.DrawingArea()
        self.color1_well.set_size_request(42, 42)
        self.color1_well.set_tooltip_text("Color 1 (frente)")
        self.color1_well.connect("draw", self._draw_color1)
        self.color2_well = Gtk.DrawingArea()
        self.color2_well.set_size_request(34, 34)
        self.color2_well.set_tooltip_text("Color 2 (fondo)")
        self.color2_well.connect("draw", self._draw_color2)
        # Overlap style like Paint: color2 behind/offset, color1 front.
        stack = Gtk.Fixed()
        stack.set_size_request(56, 48)
        stack.put(self.color2_well, 16, 12)
        stack.put(self.color1_well, 0, 0)
        wells.pack_start(stack, False, False, 0)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        labels.pack_start(Gtk.Label(label="Color 1", xalign=0), False, False, 0)
        labels.pack_start(Gtk.Label(label="Color 2", xalign=0), False, False, 0)
        wells.pack_start(labels, False, False, 0)
        bar.pack_start(wells, False, False, 0)

        grid = Gtk.Grid()
        grid.set_column_spacing(3)
        grid.set_row_spacing(3)
        for index, color in enumerate(PALETTE):
            button = Gtk.Button()
            button.get_style_context().add_class("paint-swatch")
            button.set_tooltip_text(color.to_hex())
            self._apply_swatch_color(button, color)
            button.connect("button-press-event", self._on_swatch_press, color)
            self._swatch_buttons.append(button)
            grid.attach(button, index % 14, index // 14, 1, 1)
        bar.pack_start(grid, False, False, 0)

        custom = Gtk.Button(label="Editar colores…")
        custom.get_style_context().add_class("paint-soft")
        custom.connect("clicked", lambda *_: self._pick_custom_color())
        bar.pack_start(custom, False, False, 0)
        bar.pack_start(Gtk.Label(label=""), True, True, 0)
        return bar

    def _build_canvas_area(self) -> Gtk.Widget:
        self.canvas_scroll = Gtk.ScrolledWindow()
        self.canvas_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.canvas_scroll.get_style_context().add_class("paint-canvas-frame")
        self.canvas_scroll.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.canvas_scroll.connect("scroll-event", self._on_scroll_zoom)
        self.canvas_scroll.connect("size-allocate", self._on_canvas_resize)

        # Fixed host so text boxes can sit on top of the canvas at click positions.
        self.canvas_fixed = Gtk.Fixed()
        self.drawing = Gtk.DrawingArea()
        self._sync_canvas_size()
        self.drawing.set_halign(Gtk.Align.START)
        self.drawing.set_valign(Gtk.Align.START)
        self.drawing.set_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.BUTTON_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        self.drawing.connect("draw", self._on_draw)
        self.drawing.connect("button-press-event", self._on_button_press)
        self.drawing.connect("button-release-event", self._on_button_release)
        self.drawing.connect("motion-notify-event", self._on_motion)
        self.drawing.connect("scroll-event", self._on_scroll_zoom)
        self.canvas_fixed.put(self.drawing, CANVAS_PAD, CANVAS_PAD)
        self.canvas_scroll.add(self.canvas_fixed)
        return self.canvas_scroll

    # ── Recortar ─────────────────────────────────────────────────────────

    def _build_crop_bar(self) -> Gtk.Widget:
        self.crop_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.crop_bar.get_style_context().add_class("paint-anim")
        self.crop_bar.set_no_show_all(True)

        ratios = Gtk.FlowBox()
        ratios.set_selection_mode(Gtk.SelectionMode.NONE)
        ratios.set_max_children_per_line(len(RATIOS))
        ratios.set_column_spacing(4)
        ratios.set_row_spacing(4)
        self._crop_ratio_buttons: list[Gtk.Button] = []
        for index, (label, _ratio, tip) in enumerate(RATIOS):
            button = Gtk.Button(label=label)
            button.get_style_context().add_class("paint-anim-btn")
            button.set_tooltip_text(tip)
            button.connect("clicked", lambda _b, i=index: self._crop_set_ratio(i))
            ratios.add(button)
            self._crop_ratio_buttons.append(button)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.crop_label = Gtk.Label(xalign=0)
        self.crop_label.set_ellipsize(Pango.EllipsizeMode.END)
        actions.pack_start(self.crop_label, True, True, 0)
        for label, tip, handler, css in (
            ("Recortar", "Aplicar el recorte (Intro)", self._crop_apply, "paint-anim-primary"),
            ("Cancelar", "Salir sin recortar (Esc)", self._crop_cancel, None),
        ):
            button = Gtk.Button(label=label)
            button.get_style_context().add_class("paint-anim-btn")
            if css:
                button.get_style_context().add_class(css)
            button.set_tooltip_text(tip)
            button.connect("clicked", lambda _b, cb=handler: cb())
            actions.pack_end(button, False, False, 0)

        for row in (ratios, actions):
            row.show_all()
            self.crop_bar.pack_start(row, False, False, 0)
        return self.crop_bar

    def _crop_start(self) -> None:
        if self._crop is not None:
            return
        if self._anim_mode:
            self._error("Termina la animación antes de recortar: todos los fotogramas deben medir lo mismo.")
            return
        self._commit_inline_text()
        self.model.stop_guide()
        self.model.clear_selection()
        self._crop = CropBox(self.model.width, self.model.height)
        self._crop_autofit = True
        self.crop_bar.show()
        self._crop_set_ratio(0)
        self._crop_fit()

    def _crop_cancel(self) -> None:
        if self._crop is None:
            return
        self._crop = None
        self._crop_drag = None
        self._crop_backdrop = None
        self.crop_bar.hide()
        window = self.drawing.get_window()
        if window is not None:
            window.set_cursor(None)
        self.drawing.queue_draw()

    def _crop_apply(self) -> None:
        if self._crop is None:
            return
        rect = self._crop.rect()
        self._crop_cancel()
        self.model.crop_canvas(*rect)

    def _crop_set_ratio(self, index: int) -> None:
        if self._crop is None:
            return
        self._crop.set_ratio(RATIOS[index][1])
        for position, button in enumerate(self._crop_ratio_buttons):
            context = button.get_style_context()
            if position == index:
                context.add_class("paint-anim-primary")
            else:
                context.remove_class("paint-anim-primary")
        self._crop_changed()

    def _crop_changed(self) -> None:
        if self._crop is not None:
            _x, _y, w, h = self._crop.rect()
            self.crop_label.set_text(f"{w} × {h} px  ·  Arrastra el marco o sus bordes")
        self.drawing.queue_draw()

    def _on_canvas_resize(self, *_args) -> None:
        if self._crop is not None and self._crop_autofit:
            GLib.idle_add(self._crop_fit)

    def _crop_fit(self) -> bool:
        """Aleja el lienzo si hace falta para ver el marco entero."""
        if self._crop is None or not self._crop_autofit:
            return False
        # Hueco para el margen del lienzo por los dos lados.
        room_w = self.canvas_scroll.get_allocated_width() - 2 * CANVAS_PAD - 4
        room_h = self.canvas_scroll.get_allocated_height() - 2 * CANVAS_PAD - 4
        if room_w > 50 and room_h > 50:
            zoom = max(ZOOM_MIN, min(1.0, room_w / self.model.width, room_h / self.model.height))
            if abs(zoom - self.zoom) > 0.001:
                self._set_zoom(zoom)
                self._crop_autofit = True
        return False

    def _crop_paint_canvas(self, ctx: cairo.Context) -> None:
        """Dibujo de fondo. Reducido se guarda, para arrastrar con fluidez."""
        if self.zoom >= 1:
            self.model.paint_to_context(ctx)
            return
        size = (max(1, round(self.model.width * self.zoom)), max(1, round(self.model.height * self.zoom)))
        cached = self._crop_backdrop
        if cached is None or (cached.get_width(), cached.get_height()) != size:
            cached = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
            small = cairo.Context(cached)
            small.scale(size[0] / self.model.width, size[1] / self.model.height)
            self.model.paint_to_context(small)
            self._crop_backdrop = cached
        ctx.save()
        ctx.scale(self.model.width / size[0], self.model.height / size[1])
        ctx.set_source_surface(cached, 0, 0)
        ctx.paint()
        ctx.restore()

    def _draw_crop(self, ctx: cairo.Context) -> None:
        assert self._crop is not None
        x, y, w, h = self._crop.rect()
        pixel = 1 / self.zoom
        ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        ctx.rectangle(0, 0, self.model.width, self.model.height)
        ctx.rectangle(x, y, w, h)
        ctx.set_source_rgba(0, 0, 0, 0.55)
        ctx.fill()
        # Tercios, para encuadrar.
        for part in (1, 2):
            ctx.move_to(x + w * part / 3, y)
            ctx.line_to(x + w * part / 3, y + h)
            ctx.move_to(x, y + h * part / 3)
            ctx.line_to(x + w, y + h * part / 3)
        ctx.set_source_rgba(1, 1, 1, 0.5)
        ctx.set_line_width(pixel)
        ctx.stroke()
        for color, line in (((0, 0, 0, 0.6), 4), ((1, 1, 1, 1), 2)):
            ctx.rectangle(x, y, w, h)
            ctx.set_source_rgba(*color)
            ctx.set_line_width(line * pixel)
            ctx.stroke()
        half = 5 * pixel
        for sx, sy in HANDLES.values():
            # Hacia dentro en el borde del lienzo, para que se vean enteros.
            hx = max(half, min(self.model.width - half, x + w * (sx + 1) / 2))
            hy = max(half, min(self.model.height - half, y + h * (sy + 1) / 2))
            ctx.rectangle(hx - half, hy - half, 2 * half, 2 * half)
            ctx.set_source_rgb(1, 1, 1)
            ctx.fill_preserve()
            ctx.set_source_rgb(0.04, 0.24, 0.29)
            ctx.set_line_width(1.5 * pixel)
            ctx.stroke()

    def _crop_motion(self, event: Gdk.EventMotion) -> None:
        assert self._crop is not None
        x, y = self._to_canvas(event.x, event.y)
        if self._crop_drag is not None:
            handle, x0, y0, start = self._crop_drag
            self._crop.drag(handle, start, x - x0, y - y0)
            self._crop_changed()
            return
        handle = self._crop.handle_at(x, y, 10 / self.zoom)
        name = {None: "default", "move": "move"}.get(handle, f"{handle}-resize")
        self.drawing.get_window().set_cursor(Gdk.Cursor.new_from_name(self.drawing.get_display(), name))

    def _crop_key(self, key: str, event: Gdk.EventKey) -> bool:
        assert self._crop is not None
        if key == "escape":
            self._crop_cancel()
        elif key in {"return", "kp_enter"}:
            self._crop_apply()
        elif key in {"up", "down", "left", "right"}:
            step = self._nudge_step(event)
            dx, dy = {"up": (0, -step), "down": (0, step), "left": (-step, 0), "right": (step, 0)}[key]
            crop = self._crop
            crop.drag("move", (crop.x, crop.y, crop.w, crop.h), dx, dy)
            self._crop_changed()
        else:
            # Suprimir borraría dibujo que el marco no señala.
            return key in {"delete", "kp_delete", "backspace"}
        return True

    # ── Aprende a dibujar (dibujo guiado) ────────────────────────────────

    def _guide_button(self, label: str, tip: str, handler) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.get_style_context().add_class("paint-guide-btn")
        button.set_tooltip_text(tip)
        button.connect("clicked", lambda *_: handler())
        return button

    def _build_guide_bar(self) -> Gtk.Widget:
        self.guide_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.guide_bar.get_style_context().add_class("paint-guide")
        self.guide_bar.set_no_show_all(True)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.guide_bar.pack_start(content, True, True, 0)

        self.guide_preview = Gtk.DrawingArea()
        self.guide_preview.set_size_request(104, 104)
        self.guide_preview.set_tooltip_text("Así va a quedar tu dibujo")
        self.guide_preview.connect("draw", self._draw_guide_preview)
        content.pack_start(self.guide_preview, False, False, 0)

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.guide_title = Gtk.Label(xalign=0)
        self.guide_title.get_style_context().add_class("paint-guide-title")
        self.guide_hint = Gtk.Label(xalign=0)
        self.guide_hint.set_line_wrap(True)
        self.guide_hint.get_style_context().add_class("paint-guide-hint")
        self.guide_feedback = Gtk.Label(xalign=0)
        self.guide_feedback.set_line_wrap(True)
        self.guide_feedback.get_style_context().add_class("paint-guide-feedback")
        self.guide_progress = Gtk.DrawingArea()
        self.guide_progress.set_size_request(-1, 20)
        self.guide_progress.connect("draw", self._draw_guide_progress)
        texts.pack_start(self.guide_title, False, False, 0)
        texts.pack_start(self.guide_hint, False, False, 0)
        texts.pack_start(self.guide_feedback, False, False, 0)
        texts.pack_start(self.guide_progress, False, False, 0)
        content.pack_start(texts, True, True, 0)

        buttons = Gtk.Grid()
        buttons.set_row_spacing(6)
        buttons.set_column_spacing(6)
        buttons.set_valign(Gtk.Align.CENTER)
        self.guide_back_btn = self._guide_button("◀ Atrás", "Volver al paso anterior", self._guide_back)
        self.guide_help_btn = self._guide_button(
            "✨ Hazlo por mí", "AidyPaint dibuja esta pieza por ti", self._guide_draw_for_me
        )
        self.guide_skip_btn = self._guide_button("Saltar ▶", "Pasar al siguiente paso sin dibujar", self._guide_skip)
        self.guide_other_btn = self._guide_button("🎨 Otro dibujo", "Elegir otro dibujo", self._open_guide_picker)
        close_btn = self._guide_button("✖ Terminar", "Salir del dibujo guiado (tu dibujo se queda)", self._stop_guide)
        buttons.attach(self.guide_back_btn, 0, 0, 1, 1)
        buttons.attach(self.guide_skip_btn, 1, 0, 1, 1)
        buttons.attach(self.guide_help_btn, 0, 1, 2, 1)
        buttons.attach(self.guide_other_btn, 0, 2, 1, 1)
        buttons.attach(close_btn, 1, 2, 1, 1)
        content.pack_start(buttons, False, False, 0)

        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        options.set_valign(Gtk.Align.CENTER)
        self.guide_magnet_toggle = Gtk.CheckButton(label="🧲 Imán")
        self.guide_magnet_toggle.set_active(True)
        self.guide_magnet_toggle.set_tooltip_text(
            "Activado: si te acercas, la pieza se acomoda sola en su lugar.\n"
            "Desactivado: la pieza queda justo como la dibujaste."
        )
        self.guide_magnet_toggle.connect("toggled", self._on_guide_magnet_toggled)
        self.guide_colored_toggle = Gtk.CheckButton(label="🎨 Piezas de color")
        self.guide_colored_toggle.set_active(True)
        self.guide_colored_toggle.set_tooltip_text(
            "Activado: cada pieza sale pintada.\n"
            "Desactivado: solo el contorno, para colorear después con el cubo."
        )
        self.guide_colored_toggle.connect("toggled", self._on_guide_colored_toggled)
        options.pack_start(self.guide_magnet_toggle, False, False, 0)
        options.pack_start(self.guide_colored_toggle, False, False, 0)
        content.pack_start(options, False, False, 0)

        content.show_all()
        return self.guide_bar

    def _draw_guide_preview(self, widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        guide = self.model.guide
        alloc = widget.get_allocation()
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(0, 0, alloc.width, alloc.height)
        ctx.fill()
        if guide is not None:
            render_guide_preview(
                ctx,
                guide.template,
                alloc.width,
                alloc.height,
                current=None if guide.finished else guide.index,
                colored=guide.colored,
            )
        ctx.set_source_rgb(1.0, 0.79, 0.05)
        ctx.set_line_width(2.0)
        ctx.rectangle(1, 1, alloc.width - 2, alloc.height - 2)
        ctx.stroke()
        return False

    def _draw_guide_progress(self, widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        guide = self.model.guide
        if guide is None:
            return False
        alloc = widget.get_allocation()
        radius = 7.0
        gap = 6.0
        y = alloc.height / 2.0
        for index in range(guide.total):
            x = radius + 1 + index * (radius * 2 + gap)
            if x + radius > alloc.width:
                break
            ctx.new_path()
            ctx.arc(x, y, radius, 0, 2 * math.pi)
            if index < guide.index:
                ctx.set_source_rgb(0.13, 0.69, 0.3)
                ctx.fill()
            elif index == guide.index:
                ctx.set_source_rgb(1, 1, 1)
                ctx.fill_preserve()
                ctx.set_source_rgb(0.0, 0.55, 0.85)
                ctx.set_line_width(3.0)
                ctx.stroke()
            else:
                ctx.set_source_rgb(0.8, 0.84, 0.86)
                ctx.fill()
        return False

    def _open_guide_picker(self) -> None:
        self._commit_inline_text()
        dialog = Gtk.Dialog(title="Aprende a dibujar", transient_for=self, modal=True)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.set_default_size(760, -1)
        box = dialog.get_content_area()
        box.set_border_width(14)
        box.set_spacing(10)

        heading = Gtk.Label(label="¿Qué quieres dibujar hoy? 🖍️", xalign=0)
        heading.get_style_context().add_class("paint-guide-picker-title")
        box.pack_start(heading, False, False, 0)
        explain = Gtk.Label(
            label="Elige un dibujo. Te iré mostrando cada figura: arrástrala del punto verde al punto rojo.",
            xalign=0,
        )
        explain.set_line_wrap(True)
        box.pack_start(explain, False, False, 0)

        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(5)
        flow.set_min_children_per_line(3)
        flow.set_row_spacing(10)
        flow.set_column_spacing(10)
        flow.set_homogeneous(True)
        chosen: dict[str, GuideTemplate] = {}

        def pick(template: GuideTemplate) -> None:
            chosen["template"] = template
            dialog.response(Gtk.ResponseType.OK)

        for template in GUIDE_TEMPLATES:
            card = Gtk.Button()
            card.get_style_context().add_class("paint-guide-card")
            card.set_tooltip_text(f"Dibujar {template.name.lower()} en {len(template.steps)} pasos")
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            thumb = Gtk.DrawingArea()
            thumb.set_size_request(120, 110)
            thumb.connect(
                "draw",
                lambda w, ctx, t=template: (
                    render_guide_preview(ctx, t, w.get_allocated_width(), w.get_allocated_height()),
                    False,
                )[1],
            )
            column.pack_start(thumb, False, False, 0)
            name = Gtk.Label(label=f"{template.emoji} {template.name}")
            name.get_style_context().add_class("paint-guide-card-name")
            column.pack_start(name, False, False, 0)
            column.pack_start(Gtk.Label(label=f"{len(template.steps)} pasos"), False, False, 0)
            card.add(column)
            card.connect("clicked", lambda _b, t=template: pick(t))
            flow.add(card)
        box.pack_start(flow, True, True, 0)

        colored = Gtk.CheckButton(label="🎨 Piezas de color (desactívalo para colorear tú después con el cubo)")
        colored.set_active(self._guide_colored_default)
        box.pack_start(colored, False, False, 0)
        new_sheet = Gtk.CheckButton(label="📄 Empezar en una hoja nueva")
        new_sheet.set_active(True)
        box.pack_start(new_sheet, False, False, 0)

        dialog.show_all()
        response = dialog.run()
        want_colored = colored.get_active()
        want_new_sheet = new_sheet.get_active()
        dialog.destroy()
        template = chosen.get("template")
        if response != Gtk.ResponseType.OK or template is None:
            return
        self._guide_colored_default = want_colored
        self._begin_guide(template, colored=want_colored, new_sheet=want_new_sheet)

    def _begin_guide(self, template: GuideTemplate, *, colored: bool | None = None, new_sheet: bool = True) -> None:
        self._commit_inline_text()
        self._anim_leave()
        if new_sheet and not self._confirm_discard():
            return
        if colored is None:
            colored = self._guide_colored_default
        self.model.start_guide(
            template,
            colored=colored,
            magnet=self.guide_magnet_toggle.get_active(),
            new_sheet=new_sheet,
        )
        if self._guide_timer is None:
            self._guide_timer = GLib.timeout_add(90, self._guide_tick)
        self._refresh_guide_bar()

    def _stop_guide(self) -> None:
        self.model.stop_guide()
        self._refresh_guide_bar()

    def _guide_tick(self) -> bool:
        guide = self.model.guide
        if guide is None or guide.finished:
            self._guide_timer = None
            if guide is not None:
                guide.pulse = 0.0
            self.drawing.queue_draw()
            return False
        self._guide_phase += 0.32
        guide.pulse = 0.5 + 0.5 * math.sin(self._guide_phase)
        self.drawing.queue_draw()
        return True

    def _ensure_guide_timer(self) -> None:
        if self.model.guide_active() and self._guide_timer is None:
            self._guide_timer = GLib.timeout_add(90, self._guide_tick)

    def _guide_back(self) -> None:
        self.model.guide_back()
        self._ensure_guide_timer()

    def _guide_draw_for_me(self) -> None:
        self.model.guide_draw_for_me()

    def _guide_skip(self) -> None:
        self.model.guide_skip()

    def _on_guide_magnet_toggled(self, button: Gtk.CheckButton) -> None:
        if self.model.guide is not None:
            self.model.guide.magnet = button.get_active()

    def _on_guide_colored_toggled(self, button: Gtk.CheckButton) -> None:
        self._guide_colored_default = button.get_active()
        self.model.set_guide_colored(button.get_active())

    def _refresh_guide_bar(self) -> None:
        if not hasattr(self, "guide_bar"):
            return
        guide = self.model.guide
        if guide is None:
            self.guide_bar.hide()
            return
        self.guide_bar.show()
        self.guide_title.set_text(guide.title())
        self.guide_hint.set_text(guide.hint())
        feedback_ctx = self.guide_feedback.get_style_context()
        for mood in ("ok", "retry", "done", "info"):
            feedback_ctx.remove_class(mood)
        feedback_ctx.add_class(guide.mood)
        self.guide_feedback.set_text(guide.feedback)
        self.guide_back_btn.set_sensitive(guide.index > 0)
        self.guide_help_btn.set_sensitive(not guide.finished)
        self.guide_skip_btn.set_sensitive(not guide.finished)
        for toggle, value, handler in (
            (self.guide_magnet_toggle, guide.magnet, self._on_guide_magnet_toggled),
            (self.guide_colored_toggle, guide.colored, self._on_guide_colored_toggled),
        ):
            if toggle.get_active() != value:
                toggle.handler_block_by_func(handler)
                toggle.set_active(value)
                toggle.handler_unblock_by_func(handler)
        self.guide_preview.queue_draw()
        self.guide_progress.queue_draw()
        self._ensure_guide_timer()

    def _build_status(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        bar.get_style_context().add_class("paint-status")
        self.status_label = Gtk.Label(label="", xalign=0)
        bar.pack_start(self.status_label, True, True, 0)
        return bar

    def _build_layers_panel(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_size_request(200, -1)
        box.get_style_context().add_class("paint-layers")

        title = Gtk.Label(label="Capas", xalign=0)
        title.get_style_context().add_class("paint-section-title")
        box.pack_start(title, False, False, 0)

        self.layers_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(220)
        scrolled.add(self.layers_list)
        box.pack_start(scrolled, True, True, 0)

        buttons = Gtk.Grid()
        buttons.set_column_spacing(4)
        buttons.set_row_spacing(4)
        actions = (
            ("+", self.model.add_layer, "Nueva capa"),
            ("⧉", self.model.duplicate_layer, "Duplicar"),
            ("↑", lambda: self.model.move_layer(1), "Subir"),
            ("↓", lambda: self.model.move_layer(-1), "Bajar"),
            ("⌫", lambda: self.model.delete_layer(), "Eliminar"),
            ("⤵", lambda: self.model.merge_down(), "Fusionar abajo"),
        )
        for index, (label, handler, tip) in enumerate(actions):
            btn = Gtk.Button(label=label)
            btn.get_style_context().add_class("paint-soft")
            btn.set_tooltip_text(tip)
            btn.connect("clicked", lambda _b, cb=handler: cb())
            buttons.attach(btn, index % 3, index // 3, 1, 1)
        box.pack_start(buttons, False, False, 0)

        box.pack_start(Gtk.Label(label="Opacidad capa", xalign=0), False, False, 0)
        self.layer_opacity_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.layer_opacity_scale.set_value(100)
        self.layer_opacity_scale.set_draw_value(True)
        self.layer_opacity_scale.connect("value-changed", self._on_layer_opacity_changed)
        box.pack_start(self.layer_opacity_scale, False, False, 0)

        self._rebuild_layers_list()
        return box

    def _rebuild_layers_list(self) -> None:
        if not hasattr(self, "layers_list"):
            return
        for child in list(self.layers_list.get_children()):
            self.layers_list.remove(child)
        # Top of stack first (Photoshop-like).
        for index in range(len(self.model.layers) - 1, -1, -1):
            layer = self.model.layers[index]
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.get_style_context().add_class("paint-layer-row")
            if index == self.model.active:
                row.get_style_context().add_class("active")

            visible = Gtk.CheckButton()
            visible.set_tooltip_text("Visible")
            visible.set_active(layer.visible)
            visible.connect(
                "toggled",
                lambda btn, i=index: self.model.set_layer_visible(i, btn.get_active()),
            )
            row.pack_start(visible, False, False, 0)

            name = Gtk.Label(label=layer.name, xalign=0)
            name.set_ellipsize(Pango.EllipsizeMode.END)
            click = Gtk.EventBox()
            click.add(name)
            click.connect("button-press-event", self._on_layer_row_clicked, index)
            row.pack_start(click, True, True, 0)
            self.layers_list.pack_start(row, False, False, 0)
        self.layers_list.show_all()
        if hasattr(self, "layer_opacity_scale"):
            self.layer_opacity_scale.handler_block_by_func(self._on_layer_opacity_changed)
            self.layer_opacity_scale.set_value(self.model.active_layer.opacity * 100)
            self.layer_opacity_scale.handler_unblock_by_func(self._on_layer_opacity_changed)

    def _on_layer_row_clicked(self, _widget: Gtk.Widget, event: Gdk.EventButton, index: int) -> bool:
        if event.type == Gdk.EventType._2BUTTON_PRESS:
            self._rename_layer_dialog(index)
            return True
        if event.button == 1:
            self.model.set_active_layer(index)
            return True
        return False

    def _rename_layer_dialog(self, index: int) -> None:
        dialog = Gtk.Dialog(title="Renombrar capa", transient_for=self, modal=True)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OK, Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_text(self.model.layers[index].name)
        entry.set_activates_default(True)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.add(entry)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        name = entry.get_text()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            self.model.rename_layer(index, name)

    def _on_layer_opacity_changed(self, scale: Gtk.Scale) -> None:
        self.model.set_layer_opacity(self.model.active, float(scale.get_value()) / 100.0)

    def _apply_swatch_color(self, button: Gtk.Button, color: PaintColor) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(
            f"""
            button {{
                background: {color.to_hex()};
                background-image: none;
            }}
            """.encode()
        )
        context = button.get_style_context()
        old = self._color_providers.pop(button, None)
        if old is not None:
            context.remove_provider(old)
        context.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self._color_providers[button] = provider

    def _set_tool(self, tool: Tool) -> None:
        self._crop_cancel()
        if tool != Tool.TEXT:
            self._commit_inline_text()
        if tool != Tool.SELECT:
            self.model.clear_selection()
        self.model.tool = tool
        self._refresh_chrome()

    def _set_color(self, color: PaintColor, *, secondary: bool = False) -> None:
        if secondary:
            self.model.secondary = color
        else:
            self.model.color = color
            if self.model.tool == Tool.PICKER:
                self.model.tool = Tool.BRUSH
        self.color1_well.queue_draw()
        self.color2_well.queue_draw()
        self._refresh_chrome()

    def _on_swatch_press(self, _button: Gtk.Button, event: Gdk.EventButton, color: PaintColor) -> bool:
        if event.button == 1:
            self._set_color(color, secondary=False)
        elif event.button == 3:
            self._set_color(color, secondary=True)
        return True

    def _on_size_changed(self, scale: Gtk.Scale) -> None:
        self.model.brush_size = float(scale.get_value())
        self._refresh_chrome()

    def _on_opacity_changed(self, scale: Gtk.Scale) -> None:
        self.model.brush_opacity = float(scale.get_value()) / 100.0

    def _on_text_size_changed(self, spin: Gtk.SpinButton) -> None:
        self.model.text_size = float(spin.get_value())
        self._reposition_inline_text()

    def _on_emoji_button(self, _button: Gtk.Button) -> None:
        self._emoji_popover.show_all()
        self._emoji_popover.popup()

    def _on_emoji_picked(self, _button: Gtk.Button, emoji: str) -> None:
        self._emoji_popover.popdown()
        if self._inline_text is not None:
            view = self._inline_text["view"]
            assert isinstance(view, Gtk.TextView)
            buf = view.get_buffer()
            buf.insert_at_cursor(emoji, -1)
            view.grab_focus()
            return
        # No open text box: drop a new one centered-ish with the emoji ready.
        self.model.tool = Tool.TEXT
        self._refresh_chrome()
        x = min(self.model.width - 40, max(20, self.model.width * 0.4))
        y = min(self.model.height - 40, max(20, self.model.height * 0.35))
        sx, sy = self.model.snap_point(x, y)
        self._place_text(sx, sy)
        if self._inline_text is not None:
            view = self._inline_text["view"]
            assert isinstance(view, Gtk.TextView)
            view.get_buffer().set_text(emoji)
            view.grab_focus()

    def _on_bg_select_toggled(self, button: Gtk.CheckButton) -> None:
        include = bool(button.get_active())
        self.model.select_include_background = include
        # If turning off background on an existing floating selection, strip it now.
        if not include and self.model.selection is not None:
            self.model.strip_selection_background()

    def _on_fill_toggled(self, button: Gtk.CheckButton) -> None:
        self.model.filled_shapes = button.get_active()

    def _on_grid_toggled(self, button: Gtk.CheckButton) -> None:
        self.model.show_grid = button.get_active()
        self.drawing.queue_draw()

    def _on_snap_toggled(self, button: Gtk.CheckButton) -> None:
        self.model.snap_to_grid = button.get_active()

    def _on_grid_size_changed(self, spin: Gtk.SpinButton) -> None:
        self.model.grid_size = int(spin.get_value())
        self.drawing.queue_draw()

    def _toggle_grid(self) -> None:
        self.grid_toggle.set_active(not self.grid_toggle.get_active())

    def _sync_canvas_size(self) -> None:
        self.drawing.set_size_request(
            max(1, int(round(self.model.width * self.zoom))),
            max(1, int(round(self.model.height * self.zoom))),
        )

    def _to_canvas(self, x: float, y: float) -> tuple[float, float]:
        return (x / self.zoom, y / self.zoom)

    def _set_zoom(self, value: float) -> None:
        self._crop_autofit = False
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, float(value)))
        self._sync_canvas_size()
        self.drawing.queue_draw()
        self._reposition_inline_text()
        self._refresh_chrome()

    def _scroll_event_state(self, event: Gdk.EventScroll) -> int:
        try:
            return int(event.get_state())
        except Exception:  # noqa: BLE001
            return int(getattr(event, "state", 0) or 0)

    def _on_scroll_zoom(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        state = self._scroll_event_state(event)
        if not (state & Gdk.ModifierType.CONTROL_MASK):
            return False

        direction = event.direction
        delta = 0.0
        if direction == Gdk.ScrollDirection.UP:
            delta = 1.0
        elif direction == Gdk.ScrollDirection.DOWN:
            delta = -1.0
        elif direction == Gdk.ScrollDirection.SMOOTH:
            try:
                _dx, dy = event.get_scroll_deltas()
                delta = -float(dy)
            except Exception:  # noqa: BLE001
                delta = 0.0
        else:
            # Some devices report left/right; ignore for zoom.
            return True

        # Accumulate smooth-wheel deltas (Wayland often sends tiny steps).
        self._zoom_scroll_acc += delta
        stepped = False
        while self._zoom_scroll_acc >= 0.8:
            self._set_zoom(self.zoom * ZOOM_STEP)
            self._zoom_scroll_acc -= 0.8
            stepped = True
        while self._zoom_scroll_acc <= -0.8:
            self._set_zoom(self.zoom / ZOOM_STEP)
            self._zoom_scroll_acc += 0.8
            stepped = True
        return True if stepped or abs(delta) > 0 else True

    def _draw_color1(self, _widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        alloc = self.color1_well.get_allocation()
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(0, 0, alloc.width, alloc.height)
        ctx.fill()
        ctx.set_source_rgba(*self.model.color.as_tuple())
        ctx.rectangle(3, 3, alloc.width - 6, alloc.height - 6)
        ctx.fill()
        ctx.set_source_rgb(0.15, 0.2, 0.22)
        ctx.set_line_width(1)
        ctx.rectangle(0.5, 0.5, alloc.width - 1, alloc.height - 1)
        ctx.stroke()
        return False

    def _draw_color2(self, _widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        alloc = self.color2_well.get_allocation()
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(0, 0, alloc.width, alloc.height)
        ctx.fill()
        ctx.set_source_rgba(*self.model.secondary.as_tuple())
        ctx.rectangle(3, 3, alloc.width - 6, alloc.height - 6)
        ctx.fill()
        ctx.set_source_rgb(0.15, 0.2, 0.22)
        ctx.set_line_width(1)
        ctx.rectangle(0.5, 0.5, alloc.width - 1, alloc.height - 1)
        ctx.stroke()
        return False

    def _on_draw(self, _widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        ctx.save()
        ctx.scale(self.zoom, self.zoom)
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(0, 0, self.model.width, self.model.height)
        ctx.fill()
        if self._crop is not None:
            self._crop_paint_canvas(ctx)
            self._draw_crop(ctx)
            ctx.restore()
            return False
        self.model.paint_to_context(ctx)
        if self._canvas_onion is not None:
            # Papel cebolla del animador: el fotograma anterior, transparente.
            ctx.set_source_surface(self._canvas_onion, 0, 0)
            ctx.paint_with_alpha(0.3)
        ctx.set_source_rgba(0, 0, 0, 0.25)
        ctx.set_line_width(1.0 / max(self.zoom, 0.01))
        ctx.rectangle(0.5 / self.zoom, 0.5 / self.zoom, self.model.width - 1 / self.zoom, self.model.height - 1 / self.zoom)
        ctx.stroke()
        ctx.restore()
        return False

    def _on_button_press(self, _widget: Gtk.DrawingArea, event: Gdk.EventButton) -> bool:
        if event.button not in (1, 3):
            return False
        if self._crop is not None:
            x, y = self._to_canvas(event.x, event.y)
            handle = self._crop.handle_at(x, y, 10 / self.zoom) if event.button == 1 else None
            if handle is not None:
                crop = self._crop
                self._crop_drag = (handle, x, y, (crop.x, crop.y, crop.w, crop.h))
            return True
        # Clicking the canvas commits any open text box first (unless placing another).
        if self.model.tool != Tool.TEXT:
            self._commit_inline_text()
        x, y = self._to_canvas(event.x, event.y)
        self.model.pointer_slop = max(4.0, 10.0 / max(self.zoom, 0.01))
        if self.model.tool == Tool.TEXT and event.button == 1:
            sx, sy = self.model.snap_point(x, y)
            self._place_text(sx, sy)
            return True
        picked = self.model.begin_stroke(x, y, secondary=event.button == 3)
        if picked is not None:
            self.color1_well.queue_draw()
            self.color2_well.queue_draw()
            self._refresh_chrome()
        return True

    def _on_button_release(self, _widget: Gtk.DrawingArea, event: Gdk.EventButton) -> bool:
        if event.button not in (1, 3):
            return False
        if self._crop is not None:
            self._crop_drag = None
            return True
        if self.model.tool == Tool.TEXT:
            return True
        x, y = self._to_canvas(event.x, event.y)
        self.model.end_stroke(x, y)
        return True

    def _on_motion(self, _widget: Gtk.DrawingArea, event: Gdk.EventMotion) -> bool:
        if self._crop is not None:
            self._crop_motion(event)
            return True
        x, y = self._to_canvas(event.x, event.y)
        if event.state & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON3_MASK):
            if self.model.tool != Tool.TEXT:
                shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
                self.model.continue_stroke(x, y, shift=shift)
        tool_name = TOOL_META.get(self.model.tool, (self.model.tool.value, ""))[0]
        self.status_label.set_text(
            f"{int(x)}, {int(y)}   {self.model.width} × {self.model.height} px   "
            f"{int(round(self.zoom * 100))}%   {tool_name}   "
            f"{self.model.color.to_hex()} / {self.model.secondary.to_hex()}   "
            f"{'modificado' if self.model.dirty else 'guardado'}"
        )
        return True

    def _on_model_changed(self) -> None:
        # Deshacer, abrir otra imagen, etc. dejan el marco sin sentido.
        self._crop_cancel()
        self._sync_canvas_size()
        self.drawing.queue_draw()
        self._rebuild_layers_list()
        self._refresh_chrome()
        self._refresh_guide_bar()

    def _refresh_chrome(self) -> None:
        for tool, button in self._tool_buttons.items():
            ctx = button.get_style_context()
            if tool == self.model.tool:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")
        title = "AidyPaint"
        if self.model.path:
            title = f"AidyPaint — {Path(self.model.path).name}"
        if self.model.dirty:
            title = "• " + title
        self.set_title(title)
        tool_name = TOOL_META.get(self.model.tool, (self.model.tool.value, ""))[0]
        zoom_pct = int(round(self.zoom * 100))
        if hasattr(self, "zoom_label"):
            self.zoom_label.set_text(f"{zoom_pct}%")
        layer_name = self.model.active_layer.name
        self.status_label.set_text(
            f"{self.model.width} × {self.model.height} px   {zoom_pct}%   {tool_name}   "
            f"{layer_name}   {self.model.color.to_hex()} / {self.model.secondary.to_hex()}   "
            f"{'modificado' if self.model.dirty else 'guardado'}"
        )
        self.color1_well.queue_draw()
        self.color2_well.queue_draw()

    def _inline_text_view_size(self) -> tuple[int, int]:
        size = max(8.0, float(self.model.text_size))
        width = max(140, int(size * 10 * self.zoom))
        height = max(36, int(size * 2.4 * self.zoom))
        return width, height

    def _reposition_inline_text(self) -> None:
        if not self._inline_text:
            return
        frame = self._inline_text["frame"]
        view = self._inline_text["view"]
        x = float(self._inline_text["x"])  # type: ignore[arg-type]
        y = float(self._inline_text["y"])  # type: ignore[arg-type]
        assert isinstance(frame, Gtk.Widget)
        assert isinstance(view, Gtk.TextView)
        width, height = self._inline_text_view_size()
        view.set_size_request(width, height)
        css = Gtk.CssProvider()
        color = self.model.color.to_hex()
        css.load_from_data(
            f"""
            textview, textview text {{
                font-family: {TEXT_FONT_CSS};
                font-size: {max(8, int(self.model.text_size * self.zoom))}px;
                color: {color};
            }}
            """.encode()
        )
        view.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.canvas_fixed.move(
            frame,
            int(CANVAS_PAD + x * self.zoom),
            int(CANVAS_PAD + y * self.zoom),
        )

    def _cancel_inline_text(self) -> None:
        if not self._inline_text:
            return
        frame = self._inline_text["frame"]
        assert isinstance(frame, Gtk.Widget)
        self.canvas_fixed.remove(frame)
        self._inline_text = None
        self._text_drag = None
        self._suppress_text_focus_commit = False

    def _commit_inline_text(self) -> bool:
        if not self._inline_text or self._committing_text:
            return False
        self._committing_text = True
        try:
            view = self._inline_text["view"]
            x = float(self._inline_text["x"])  # type: ignore[arg-type]
            y = float(self._inline_text["y"])  # type: ignore[arg-type]
            assert isinstance(view, Gtk.TextView)
            buf = view.get_buffer()
            start, end = buf.get_bounds()
            text = buf.get_text(start, end, False)
            frame = self._inline_text["frame"]
            assert isinstance(frame, Gtk.Widget)
            self.canvas_fixed.remove(frame)
            self._inline_text = None
            self._text_drag = None
            self._suppress_text_focus_commit = False
            if not text.strip():
                return False
            # Keep as floating selection so it stays movable (arrows / drag).
            ok = self.model.add_text(
                x,
                y,
                text,
                size=self.model.text_size,
                color=self.model.color,
                as_selection=True,
            )
            if ok:
                self.model.tool = Tool.SELECT
                self._refresh_chrome()
            return ok
        finally:
            self._committing_text = False

    def _on_inline_text_key(self, _view: Gtk.TextView, event: Gdk.EventKey) -> bool:
        key = (Gdk.keyval_name(event.keyval) or "").lower()
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if key == "escape":
            self._cancel_inline_text()
            return True
        if ctrl and key == "return":
            self._commit_inline_text()
            return True
        return False

    def _on_text_grip_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button != 1 or not self._inline_text:
            return False
        self._suppress_text_focus_commit = True
        self._text_drag = {
            "root_x": float(event.x_root),
            "root_y": float(event.y_root),
            "start_x": float(self._inline_text["x"]),  # type: ignore[arg-type]
            "start_y": float(self._inline_text["y"]),  # type: ignore[arg-type]
        }
        return True

    def _clear_text_focus_suppress(self) -> bool:
        self._suppress_text_focus_commit = False
        return False

    def _on_text_grip_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button != 1:
            return False
        self._text_drag = None
        if self._inline_text:
            view = self._inline_text["view"]
            assert isinstance(view, Gtk.TextView)
            view.grab_focus()
        from gi.repository import GLib

        # Drop the suppress flag after deferred focus-out handlers have run.
        GLib.idle_add(self._clear_text_focus_suppress)
        return False

    def _on_text_grip_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self._text_drag is None or not self._inline_text:
            return False
        if not (event.state & Gdk.ModifierType.BUTTON1_MASK):
            return False
        dx = (float(event.x_root) - self._text_drag["root_x"]) / max(self.zoom, 0.01)
        dy = (float(event.y_root) - self._text_drag["root_y"]) / max(self.zoom, 0.01)
        nx = self._text_drag["start_x"] + dx
        ny = self._text_drag["start_y"] + dy
        sx, sy = self.model.snap_point(nx, ny)
        self._inline_text["x"] = sx
        self._inline_text["y"] = sy
        self._reposition_inline_text()
        return True

    def _commit_inline_text_if_gen(self, gen: int) -> bool:
        if self._suppress_text_focus_commit or self._text_drag is not None:
            return False
        if self._inline_text and int(self._inline_text.get("gen", -1)) == gen:  # type: ignore[arg-type]
            self._commit_inline_text()
        return False

    def _on_inline_text_focus_out(self, _view: Gtk.TextView, _event: Gdk.EventFocus) -> bool:
        # Defer; ignore if a newer text box replaced this one meanwhile.
        from gi.repository import GLib

        if self._suppress_text_focus_commit or self._text_drag is not None:
            return False
        gen = int(self._inline_text.get("gen", -1)) if self._inline_text else -1  # type: ignore[arg-type]
        GLib.idle_add(self._commit_inline_text_if_gen, gen)
        return False

    def _place_text(self, x: float, y: float) -> None:
        """Drop a transparent editable text box on the canvas at the click point."""
        self._commit_inline_text()
        self._text_box_gen += 1
        gen = self._text_box_gen

        frame = Gtk.Frame()
        frame.set_shadow_type(Gtk.ShadowType.NONE)
        frame.get_style_context().add_class("paint-textbox")

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        grip = Gtk.EventBox()
        grip.set_visible_window(True)
        grip.set_above_child(True)
        grip.get_style_context().add_class("paint-textbox-grip")
        grip_label = Gtk.Label(label="⠿ mover")
        grip_label.set_xalign(0)
        grip.add(grip_label)
        grip.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        grip.connect("button-press-event", self._on_text_grip_press)
        grip.connect("button-release-event", self._on_text_grip_release)
        grip.connect("motion-notify-event", self._on_text_grip_motion)
        column.pack_start(grip, False, False, 0)

        view = Gtk.TextView()
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_accepts_tab(False)
        view.set_border_window_size(Gtk.TextWindowType.LEFT, 0)
        view.set_border_window_size(Gtk.TextWindowType.RIGHT, 0)
        view.set_border_window_size(Gtk.TextWindowType.TOP, 0)
        view.set_border_window_size(Gtk.TextWindowType.BOTTOM, 0)
        width, height = self._inline_text_view_size()
        view.set_size_request(width, height)
        css = Gtk.CssProvider()
        css.load_from_data(
            f"""
            textview, textview text {{
                font-family: {TEXT_FONT_CSS};
                font-size: {max(8, int(self.model.text_size * self.zoom))}px;
                color: {self.model.color.to_hex()};
                background-color: transparent;
                background-image: none;
            }}
            """.encode()
        )
        view.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        column.pack_start(view, True, True, 0)
        frame.add(column)

        vx = int(CANVAS_PAD + x * self.zoom)
        vy = int(CANVAS_PAD + y * self.zoom)
        self.canvas_fixed.put(frame, vx, vy)
        frame.show_all()
        view.grab_focus()

        self._inline_text = {"frame": frame, "view": view, "x": x, "y": y, "gen": gen}
        view.connect("key-press-event", self._on_inline_text_key)
        view.connect("focus-out-event", self._on_inline_text_focus_out)

    def _confirm_discard(self) -> bool:
        if not self.model.dirty:
            return True
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Hay cambios sin guardar. ¿Continuar?",
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Descartar", Gtk.ResponseType.ACCEPT)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.ACCEPT

    def _new_document(self) -> None:
        self._anim_leave()
        if not self._confirm_discard():
            return
        width, height = self._ask_size(self.model.width, self.model.height, title="Nuevo dibujo")
        if width is None:
            return
        self.model.stop_guide()
        self.model.new_canvas(width, height)

    def _clear_image(self) -> None:
        if not self._confirm_discard():
            return
        self.model.stop_guide()
        self.model.new_canvas(self.model.width, self.model.height)
        self.model.dirty = True
        self._refresh_chrome()

    def _ask_size(self, width: int, height: int, title: str = "Tamaño del lienzo") -> tuple[int | None, int | None]:
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK,
            Gtk.ResponseType.OK,
        )
        grid = Gtk.Grid()
        grid.set_column_spacing(8)
        grid.set_row_spacing(8)
        grid.set_border_width(12)
        dialog.get_content_area().add(grid)

        grid.attach(Gtk.Label(label="Ancho (px)", xalign=0), 0, 0, 1, 1)
        width_spin = Gtk.SpinButton.new_with_range(16, 8000, 1)
        width_spin.set_value(width)
        grid.attach(width_spin, 1, 0, 1, 1)

        grid.attach(Gtk.Label(label="Alto (px)", xalign=0), 0, 1, 1, 1)
        height_spin = Gtk.SpinButton.new_with_range(16, 8000, 1)
        height_spin.set_value(height)
        grid.attach(height_spin, 1, 1, 1, 1)

        dialog.show_all()
        response = dialog.run()
        result: tuple[int | None, int | None]
        if response == Gtk.ResponseType.OK:
            result = (int(width_spin.get_value()), int(height_spin.get_value()))
        else:
            result = (None, None)
        dialog.destroy()
        return result

    def _resize_dialog(self) -> None:
        width, height = self._ask_size(self.model.width, self.model.height)
        if width is None or height is None:
            return
        self.model.resize_canvas(width, height)

    def _image_filter(self) -> Gtk.FileFilter:
        filt = Gtk.FileFilter()
        filt.set_name("Imágenes")
        for pattern in IMAGE_FILTER_NAMES:
            filt.add_pattern(pattern)
        return filt

    def _chooser_accepted(self, response: int) -> bool:
        return response in {Gtk.ResponseType.ACCEPT, Gtk.ResponseType.OK}

    def _chooser_path(self, dialog: Gtk.FileChooser) -> str | None:
        """Resolve a local path from GTK/portal file choosers."""
        gio_file = dialog.get_file()
        if gio_file is not None:
            path = gio_file.get_path()
            if path:
                return path
        filename = dialog.get_filename()
        if filename:
            return filename
        uri = dialog.get_uri()
        if uri and uri.startswith("file://"):
            from urllib.parse import unquote, urlparse

            return unquote(urlparse(uri).path)
        return None

    def _default_pictures_dir(self) -> Path:
        home = Path.home()
        for candidate in (
            Path.home() / "Pictures",
            Path.home() / "Imágenes",
            Path.home() / "Images",
            home,
        ):
            if candidate.is_dir():
                return candidate
        return home

    def _open_dialog(self) -> None:
        if not self._confirm_discard():
            return
        dialog = Gtk.FileChooserDialog(
            title="Abrir imagen",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            "Cancelar",
            Gtk.ResponseType.CANCEL,
            "Abrir",
            Gtk.ResponseType.ACCEPT,
        )
        dialog.set_current_folder(str(self._default_pictures_dir()))
        dialog.add_filter(self._image_filter())
        all_filter = Gtk.FileFilter()
        all_filter.set_name("Todos los archivos")
        all_filter.add_pattern("*")
        dialog.add_filter(all_filter)
        response = dialog.run()
        path = self._chooser_path(dialog) if self._chooser_accepted(response) else None
        dialog.destroy()
        if path:
            self._open_file(Path(path))
        elif self._chooser_accepted(response):
            self._error("No se pudo obtener la ruta del archivo.")

    def _open_file(self, path: Path) -> None:
        try:
            pixbuf = load_pixbuf(path)
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo abrir {path.name}: {exc}")
            return
        self._anim_leave()
        self.model.stop_guide()
        self.model.load_surface(surface_from_pixbuf_fast(pixbuf, max_side=None), path=str(path))

    def _save(self) -> None:
        # Un WebP, GIF o SVG no se pisa con datos PNG: se guarda aparte.
        if self.model.path and Path(self.model.path).suffix.lower() in WRITABLE_SUFFIXES:
            self._write_png(Path(self.model.path))
        else:
            self._save_as()

    def _save_as(self) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Guardar imagen",
            transient_for=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            "Cancelar",
            Gtk.ResponseType.CANCEL,
            "Guardar",
            Gtk.ResponseType.ACCEPT,
        )
        dialog.set_do_overwrite_confirmation(True)
        current = Path(self.model.path) if self.model.path else None
        if current is not None and current.parent.is_dir():
            dialog.set_current_folder(str(current.parent))
        else:
            dialog.set_current_folder(str(self._default_pictures_dir()))
        dialog.set_current_name(f"{current.stem}.png" if current is not None else "dibujo.png")
        dialog.add_filter(self._image_filter())
        all_filter = Gtk.FileFilter()
        all_filter.set_name("Todos los archivos")
        all_filter.add_pattern("*")
        dialog.add_filter(all_filter)
        response = dialog.run()
        path = self._chooser_path(dialog) if self._chooser_accepted(response) else None
        dialog.destroy()
        if not path:
            if self._chooser_accepted(response):
                self._error("No se pudo obtener la ruta para guardar.")
            return
        target = Path(path)
        if target.suffix.lower() not in WRITABLE_SUFFIXES:
            target = target.with_suffix(".png")
        self._write_png(target)

    def _write_png(self, path: Path) -> None:
        self.model.clear_selection()
        flat = self.model.export_flat_surface()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() in {".jpg", ".jpeg", ".bmp"}:
                pixbuf = _pixbuf_from_surface(flat)
                if path.suffix.lower() in {".jpg", ".jpeg"}:
                    pixbuf.savev(str(path), "jpeg", ["quality"], ["92"])
                else:
                    pixbuf.savev(str(path), "bmp", [], [])
            else:
                flat.write_to_png(str(path))
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo guardar:\n{path}\n{exc}")
            return
        self.model.path = str(path)
        self.model.dirty = False
        self._refresh_chrome()

    def _transform_scale(self, factor: float) -> None:
        if self.model.selection is not None:
            self.model.scale_selection(factor)
        else:
            self.model.scale_active_layer(factor)

    def _transform_rotate(self, degrees: float) -> None:
        if self.model.selection is not None:
            self.model.rotate_selection(degrees)
        else:
            self.model.rotate_active_layer(degrees)

    def _require_selection(self) -> bool:
        if self.model.selection is not None:
            return True
        self._error("Selecciona o pega una forma primero.")
        return False

    def _nudge_step(self, event: Gdk.EventKey) -> int:
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if shift:
            return max(10, self.model.grid_size if self.model.show_grid else 10)
        if self.model.snap_enabled():
            return max(1, int(self.model.grid_size))
        return 1

    def _rotate_dialog(self) -> None:
        if self.model.selection is None and not self.model.layers:
            return
        dialog = Gtk.Dialog(title="Rotar", transient_for=self, modal=True)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Rotar", Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        box.add(Gtk.Label(label="Ángulo en grados (positivo = horario):", xalign=0))
        angle = Gtk.SpinButton.new_with_range(-360, 360, 1)
        angle.set_value(15)
        box.add(angle)
        presets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for value in (-90, -45, 45, 90, 180):
            btn = Gtk.Button(label=f"{value}°")
            btn.get_style_context().add_class("paint-soft")
            btn.connect("clicked", lambda _b, v=value: angle.set_value(v))
            presets.pack_start(btn, False, False, 0)
        box.add(presets)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        degrees = float(angle.get_value())
        dialog.destroy()
        if response != Gtk.ResponseType.OK or degrees == 0:
            return
        self._transform_rotate(degrees)

    def _extrude_dialog(self) -> None:
        if not self._require_selection():
            return
        dialog = Gtk.Dialog(title="Extruir", transient_for=self, modal=True)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Extruir", Gtk.ResponseType.OK)
        grid = Gtk.Grid()
        grid.set_column_spacing(8)
        grid.set_row_spacing(8)
        grid.set_border_width(12)
        dialog.get_content_area().add(grid)
        grid.attach(Gtk.Label(label="Desplazamiento X", xalign=0), 0, 0, 1, 1)
        dx = Gtk.SpinButton.new_with_range(-500, 500, 1)
        dx.set_value(24)
        grid.attach(dx, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Desplazamiento Y", xalign=0), 0, 1, 1, 1)
        dy = Gtk.SpinButton.new_with_range(-500, 500, 1)
        dy.set_value(-24)
        grid.attach(dy, 1, 1, 1, 1)
        grid.attach(Gtk.Label(label="Pasos", xalign=0), 0, 2, 1, 1)
        steps = Gtk.SpinButton.new_with_range(2, 64, 1)
        steps.set_value(16)
        grid.attach(steps, 1, 2, 1, 1)
        hint = Gtk.Label(
            label="Crea un efecto de profundidad copiando la selección en diagonal.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        grid.attach(hint, 0, 3, 2, 1)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        x_off = int(dx.get_value())
        y_off = int(dy.get_value())
        step_n = int(steps.get_value())
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        if not self.model.extrude_selection(x_off, y_off, step_n):
            self._error("No se pudo extruir la selección.")

    def _perforate(self, through_all: bool) -> None:
        if not self._require_selection():
            return
        if not self.model.perforate_selection(through_all=through_all):
            self._error("No se pudo perforar.")

    def _brightness_dialog(self) -> None:
        dialog = Gtk.Dialog(title="Brillo / contraste", transient_for=self, modal=True)
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK,
            Gtk.ResponseType.OK,
        )
        grid = Gtk.Grid()
        grid.set_column_spacing(8)
        grid.set_row_spacing(8)
        grid.set_border_width(12)
        dialog.get_content_area().add(grid)
        grid.attach(Gtk.Label(label="Brillo", xalign=0), 0, 0, 1, 1)
        bright = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -100, 100, 1)
        bright.set_value(0)
        bright.set_draw_value(True)
        bright.set_size_request(220, -1)
        grid.attach(bright, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Contraste", xalign=0), 0, 1, 1, 1)
        contrast = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -100, 100, 1)
        contrast.set_value(0)
        contrast.set_draw_value(True)
        grid.attach(contrast, 1, 1, 1, 1)
        hint = Gtk.Label(label="Se aplica a la selección o a la capa activa.", xalign=0)
        grid.attach(hint, 0, 2, 2, 1)
        dialog.show_all()
        response = dialog.run()
        b_val = float(bright.get_value()) / 100.0
        c_val = float(contrast.get_value()) / 100.0
        dialog.destroy()
        if response == Gtk.ResponseType.OK and (b_val != 0 or c_val != 0):
            self.model.adjust_brightness_contrast(b_val, c_val)

    def _copy(self) -> None:
        surface = self.model.copy_selection_surface()
        if surface is None:
            return
        self._clipboard_surface = surface
        pixbuf = _pixbuf_from_surface(surface)
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(pixbuf)

    def _cut(self) -> None:
        surface = self.model.cut_selection()
        if surface is None:
            return
        self._clipboard_surface = surface
        pixbuf = _pixbuf_from_surface(surface)
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(pixbuf)

    def _paste(self) -> None:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        pixbuf = clipboard.wait_for_image()
        if pixbuf is not None:
            self.model.paste_surface(surface_from_pixbuf_fast(pixbuf, max_side=None))
            return
        if self._clipboard_surface is not None:
            self.model.paste_surface(self._clipboard_surface)
            return
        self._error("El portapapeles no tiene una imagen.")

    def _delete_selection(self) -> None:
        self.model.delete_selection()

    def _select_all(self) -> None:
        from .canvas import Selection

        self.model.tool = Tool.SELECT
        self.model.selection = Selection(0, 0, self.model.width, self.model.height)
        self._refresh_chrome()
        self.drawing.queue_draw()

    def _pick_custom_color(self) -> None:
        dialog = Gtk.ColorChooserDialog(title="Editar colores", transient_for=self)
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue, rgba.alpha = self.model.color.as_tuple()
        dialog.set_rgba(rgba)
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            chosen = dialog.get_rgba()
            self._set_color(PaintColor(chosen.red, chosen.green, chosen.blue, chosen.alpha))
        dialog.destroy()

    # ── Animación ────────────────────────────────────────────────────────
    #
    # Flujo: «🎞️ Animación» convierte el dibujo en el fotograma 1 y muestra la
    # barra de fotogramas sobre el lienzo. «➕ Nuevo fotograma» guarda el dibujo
    # en su fotograma y abre el siguiente (copia o en blanco) con papel cebolla.
    # Moverse entre fotogramas guarda solo: no hay que «traer» nada a mano.

    def _build_anim_bar(self) -> Gtk.Widget:
        self.anim_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.anim_bar.get_style_context().add_class("paint-anim")
        self.anim_bar.set_no_show_all(True)

        # Cuatro grupos dentro de un FlowBox: si cabe, todo en una fila; si la
        # ventana es angosta (media pantalla) bajan a otra fila sin ensanchar
        # la ventana ni tapar el panel de capas.
        top = Gtk.FlowBox()
        top.set_selection_mode(Gtk.SelectionMode.NONE)
        top.set_homogeneous(False)
        top.set_column_spacing(16)
        top.set_row_spacing(4)
        top.set_max_children_per_line(4)
        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        create = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        toggles = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        self.anim_title = Gtk.Label(xalign=0)
        self.anim_title.get_style_context().add_class("paint-anim-title")
        nav.pack_start(self.anim_title, False, False, 0)

        def button(label: str, tip: str, handler, *classes: str) -> Gtk.Button:
            btn = Gtk.Button(label=label)
            btn.get_style_context().add_class("paint-anim-btn")
            for cls in classes:
                btn.get_style_context().add_class(cls)
            btn.set_tooltip_text(tip)
            btn.connect("clicked", lambda *_: handler())
            return btn

        self.anim_prev_btn = button("◀", "Fotograma anterior (RePág). Tu dibujo se guarda solo.", lambda: self._anim_step(-1))
        self.anim_next_btn = button("▶", "Fotograma siguiente (AvPág). Tu dibujo se guarda solo.", lambda: self._anim_step(1))
        nav.pack_start(self.anim_prev_btn, False, False, 0)
        nav.pack_start(self.anim_next_btn, False, False, 0)
        create.pack_start(
            button(
                "➕ Nuevo fotograma",
                "Guarda este dibujo y abre el siguiente fotograma para seguir la animación",
                lambda: self._anim_new(),
                "paint-anim-primary",
            ),
            False,
            False,
            0,
        )
        create.pack_start(
            button("▶ Ver animación", "Reproducir todos los fotogramas", self._anim_play, "paint-anim-play"), False, False, 0
        )

        self.anim_copy_check = Gtk.CheckButton(label="Copiar dibujo")
        self.anim_copy_check.set_active(True)
        self.anim_copy_check.set_tooltip_text(
            "Activado: el fotograma nuevo empieza con una copia de este dibujo (solo cambias lo que se mueve).\n"
            "Desactivado: empieza en blanco y ves el anterior con papel cebolla para calcarlo."
        )
        toggles.pack_start(self.anim_copy_check, False, False, 0)
        self.anim_onion_check = Gtk.CheckButton(label="🧅 Papel cebolla")
        self.anim_onion_check.set_tooltip_text("Ver el fotograma anterior transparente encima del lienzo")
        self.anim_onion_check.connect("toggled", self._on_anim_onion_toggled)
        toggles.pack_start(self.anim_onion_check, False, False, 0)
        options.pack_start(button("🗑", "Quitar este fotograma", self._anim_delete), False, False, 0)
        options.pack_start(
            button("💾 Guardar / abrir", "Exportar la animación (PNG, sprites, GIF) o importar imágenes", self._open_animator),
            False,
            False,
            0,
        )
        options.pack_start(
            button("✖ Terminar", "Dejar de animar (los fotogramas se quedan guardados)", self._anim_leave), False, False, 0
        )
        for group in (nav, create, toggles, options):
            top.add(group)
        for child in top.get_children():
            child.set_can_focus(False)
            child.set_halign(Gtk.Align.START)
        self.anim_bar.pack_start(top, False, False, 0)

        self.anim_strip_scroll = Gtk.ScrolledWindow()
        self.anim_strip_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.anim_strip_scroll.set_size_request(-1, 78)
        self.anim_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.anim_strip_scroll.add(self.anim_strip)
        self.anim_bar.pack_start(self.anim_strip_scroll, False, False, 0)
        top.show_all()
        self.anim_strip_scroll.show_all()
        return self.anim_bar

    def _anim_index(self) -> int | None:
        return self.anim.index_of(self._anim_frame)

    def anim_editing_frame(self) -> Frame | None:
        return self._anim_frame if self._anim_mode else None

    def _canvas_copy(self) -> cairo.ImageSurface:
        self._commit_inline_text()
        self.model.clear_selection()
        return clone_surface(self.model.export_flat_surface())

    def _anim_store(self) -> None:
        """Guarda el lienzo en su fotograma si cambió."""
        if not self._anim_mode:
            return
        self._commit_inline_text()
        idx = self._anim_index()
        if idx is None or not self.model.dirty:
            return
        self.anim.frames[idx].surface = self._canvas_copy()
        self.anim.dirty = True
        self.model.dirty = False

    def _anim_show(self, index: int) -> None:
        """Pone el fotograma ``index`` en el lienzo (sin guardar el actual)."""
        frame = self.anim.frames[index]
        self._anim_frame = frame
        self.anim.current = index
        self.model.stop_guide()
        self.model.load_surface(clone_surface(frame.surface), path=None)
        self.model.reset_history()
        self.anim.notify()

    def _anim_start(self) -> None:
        self._commit_inline_text()
        if self._anim_mode:
            self._anim_play()
            return
        self.model.stop_guide()
        if not len(self.anim):
            self._anim_frame = self.anim.frames[self.anim.add(self._canvas_copy(), "Fotograma 1")]
            self.model.dirty = False
            self.model.reset_history()
        else:
            # Ya hay fotogramas (importados o de antes): seguir donde iban.
            if not self._confirm_discard():
                return
            self._anim_mode = True
            self._anim_show(self.anim.current)
        self._anim_mode = True
        self.anim_bar.show()
        self.anim.notify()

    def _anim_leave(self) -> None:
        if not self._anim_mode:
            return
        self._anim_store()
        self._anim_mode = False
        self._anim_frame = None
        self.anim_bar.hide()
        self.anim.notify()

    def _anim_step(self, delta: int) -> None:
        if not self._anim_mode:
            self._anim_start()
            return
        self._anim_goto((self._anim_index() or 0) + delta)

    def _anim_goto(self, index: int) -> None:
        if not self._anim_mode or not len(self.anim):
            return
        index = max(0, min(index, len(self.anim) - 1))
        if index == self._anim_index():
            return
        self._anim_store()
        self._anim_show(index)

    def _anim_new(self) -> None:
        if not self._anim_mode:
            self._anim_start()
        self._anim_store()
        current = self._canvas_copy()
        if self.anim_copy_check.get_active():
            surface = current
        else:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, current.get_width(), current.get_height())
            ctx = cairo.Context(surface)
            ctx.set_source_rgb(1, 1, 1)
            ctx.paint()
            surface.flush()
            if not self.anim.onion:
                # En blanco sin papel cebolla no se ve nada: encenderlo.
                self.anim.onion = True
        idx = self._anim_index()
        new_index = self.anim.add(surface, f"Fotograma {len(self.anim) + 1}", index=(idx + 1) if idx is not None else None)
        self._anim_show(new_index)

    def anim_add_canvas(self) -> None:
        """Desde la ventana de Animación: el lienzo como fotograma nuevo."""
        if self._anim_mode:
            self._anim_new()
            return
        self._anim_frame = self.anim.frames[self.anim.add(self._canvas_copy(), f"Fotograma {len(self.anim) + 1}")]
        self.model.dirty = False
        self.model.reset_history()
        self._anim_mode = True
        self.anim_bar.show()
        self.anim.notify()

    def anim_edit(self, index: int) -> None:
        """Desde la ventana de Animación: dibujar ese fotograma."""
        if not 0 <= index < len(self.anim):
            return
        if self._anim_mode:
            self._anim_store()
        elif not self._confirm_discard():
            return
        self._anim_mode = True
        self.anim_bar.show()
        self._anim_show(index)
        self.present()

    def _anim_delete(self) -> None:
        idx = self._anim_index()
        if idx is None:
            return
        if len(self.anim) == 1:
            blank = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.model.width, self.model.height)
            ctx = cairo.Context(blank)
            ctx.set_source_rgb(1, 1, 1)
            ctx.paint()
            blank.flush()
            self.anim.replace(blank, 0)
            self._anim_show(0)
            return
        self._anim_frame = None
        self.anim.remove(idx)
        self._anim_show(min(idx, len(self.anim) - 1))

    def _anim_play(self) -> None:
        self._anim_store()
        animator = self._ensure_animator()
        animator.present_animator()
        if len(self.anim) > 1:
            animator.play()

    def _on_anim_onion_toggled(self, check: Gtk.CheckButton) -> None:
        self.anim.onion = check.get_active()
        self.anim.notify()

    def _on_anim_changed(self) -> None:
        if self._anim_mode and len(self.anim) and self._anim_index() is None:
            # Quitaron (desde la otra ventana) el fotograma que estaba en el lienzo.
            self._anim_show(self.anim.current)
            return
        if self._anim_mode and not len(self.anim):
            self._anim_mode = False
            self._anim_frame = None
            self.anim_bar.hide()
        idx = self._anim_index()
        onion = None
        if self._anim_mode and self.anim.onion and idx:
            onion = self.anim.frames[idx - 1].surface
        self._canvas_onion = onion
        self.drawing.queue_draw()
        if not self._anim_mode:
            return
        count = len(self.anim)
        self.anim_title.set_markup(f"🎞️ <b>Fotograma {(idx or 0) + 1}</b> de {count}")
        self.anim_prev_btn.set_sensitive(bool(idx))
        self.anim_next_btn.set_sensitive(idx is not None and idx < count - 1)
        self.anim_onion_check.handler_block_by_func(self._on_anim_onion_toggled)
        self.anim_onion_check.set_active(self.anim.onion)
        self.anim_onion_check.handler_unblock_by_func(self._on_anim_onion_toggled)
        self._rebuild_anim_strip(idx)

    def _rebuild_anim_strip(self, active: int | None) -> None:
        for child in self.anim_strip.get_children():
            self.anim_strip.remove(child)
            child.destroy()
        self._anim_thumbs = []
        for i, frame in enumerate(self.anim.frames):
            btn = Gtk.Button()
            btn.get_style_context().add_class("anim-thumb")
            if i == active:
                btn.get_style_context().add_class("active")
            btn.set_tooltip_text(f"{frame.name} — clic para dibujarlo")
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            thumb = Gtk.DrawingArea()
            thumb.set_size_request(64, 48)
            thumb.connect(
                "draw",
                lambda w, ctx, k=i: (
                    self.anim.render(ctx, w.get_allocated_width(), w.get_allocated_height(), k, onion=False)
                    if k < len(self.anim)
                    else None,
                    False,
                )[1],
            )
            column.pack_start(thumb, False, False, 0)
            label = Gtk.Label(label=str(i + 1))
            label.get_style_context().add_class("anim-thumb-label")
            column.pack_start(label, False, False, 0)
            btn.add(column)
            btn.connect("clicked", lambda _b, k=i: self._anim_goto(k))
            self.anim_strip.pack_start(btn, False, False, 0)
            self._anim_thumbs.append(btn)
        self.anim_strip.show_all()
        if active is not None:
            GLib.idle_add(self._scroll_anim_strip, active)

    def _scroll_anim_strip(self, index: int) -> bool:
        if index < len(self._anim_thumbs):
            alloc = self._anim_thumbs[index].get_allocation()
            adj = self.anim_strip_scroll.get_hadjustment()
            if alloc.x < adj.get_value():
                adj.set_value(alloc.x)
            elif alloc.x + alloc.width > adj.get_value() + adj.get_page_size():
                adj.set_value(alloc.x + alloc.width - adj.get_page_size())
        return False

    def _ensure_animator(self) -> AnimatorWindow:
        if self._animator is None:
            self._animator = AnimatorWindow(self, parent=self)
        return self._animator

    def _open_animator(self) -> None:
        self._commit_inline_text()
        self._anim_store()
        self._ensure_animator().present_animator()

    def _confirm_quit(self) -> bool:
        self._anim_store()
        if self.anim.dirty and len(self.anim) > 1:
            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.NONE,
                text=f"La animación tiene {len(self.anim)} fotogramas sin exportar. ¿Salir de todas formas?",
            )
            dialog.format_secondary_text("Para guardarla: «💾 Importar / exportar» → Exportar.")
            dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
            dialog.add_button("Salir sin guardar", Gtk.ResponseType.ACCEPT)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.ACCEPT:
                return False
            return self._anim_mode or self._confirm_discard()
        return self._confirm_discard()

    def _show_about(self) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text="AidyPaint",
        )
        dialog.format_secondary_text(
            "Editor de dibujo de AidyCOS.\n"
            "Capas, flechas para mover selección, rotar, extruir, perforar y PNG."
        )
        dialog.run()
        dialog.destroy()

    def _error(self, message: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=message,
        )
        dialog.run()
        dialog.destroy()

    def _request_quit(self) -> None:
        if self._confirm_quit():
            self.destroy()
            Gtk.main_quit()

    def _on_close(self, *_args) -> bool:
        self._commit_inline_text()
        if self._confirm_quit():
            Gtk.main_quit()
            return False
        return True

    def _on_key(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        key = (Gdk.keyval_name(event.keyval) or "").lower()
        if ctrl and event.state & Gdk.ModifierType.SHIFT_MASK and key == "x":
            self._crop_start()
            return True
        if self._crop is not None and not ctrl and self._crop_key(key, event):
            return True
        if key in {"delete", "kp_delete", "backspace"}:
            if self.model.delete_selection():
                return True
        if not ctrl and key in {"up", "down", "left", "right"}:
            if self.model.selection is None:
                return False
            step = self._nudge_step(event)
            dx = dy = 0
            if key == "left":
                dx = -step
            elif key == "right":
                dx = step
            elif key == "up":
                dy = -step
            elif key == "down":
                dy = step
            return self.model.nudge_selection(dx, dy)
        if ctrl and key == "z" and not (event.state & Gdk.ModifierType.SHIFT_MASK):
            self.model.undo()
            return True
        if ctrl and (key == "y" or (key == "z" and (event.state & Gdk.ModifierType.SHIFT_MASK))):
            self.model.redo()
            return True
        if ctrl and key in {"plus", "equal", "kp_add"}:
            self._set_zoom(self.zoom * ZOOM_STEP)
            return True
        if ctrl and key in {"minus", "kp_subtract"}:
            self._set_zoom(self.zoom / ZOOM_STEP)
            return True
        if ctrl and key == "0":
            self._set_zoom(1.0)
            return True
        if ctrl and key == "s":
            self._save()
            return True
        if ctrl and key == "o":
            self._open_dialog()
            return True
        if ctrl and key == "n":
            self._new_document()
            return True
        if ctrl and key == "c":
            self._copy()
            return True
        if ctrl and key == "x":
            self._cut()
            return True
        if ctrl and key == "v":
            self._paste()
            return True
        if ctrl and key == "a":
            self._select_all()
            return True
        if ctrl and key == "r":
            self._rotate_dialog()
            return True
        if ctrl and key == "e":
            self._extrude_dialog()
            return True
        if self._anim_mode and not ctrl and key in {"page_up", "prior"}:
            self._anim_step(-1)
            return True
        if self._anim_mode and not ctrl and key in {"page_down", "next"}:
            self._anim_step(1)
            return True
        return False


def _force_light_theme() -> None:
    """AidyPaint es claro por diseño: con el tema oscuro del sistema los campos
    y los menús salían oscuros sobre fondo claro y no se distinguían."""
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    settings.set_property("gtk-application-prefer-dark-theme", False)
    theme = settings.get_property("gtk-theme-name") or ""
    if theme.lower().endswith("-dark") or theme.lower().endswith(":dark"):
        settings.set_property("gtk-theme-name", "Adwaita")


def run(open_path: str | None = None, *, crop: bool = False) -> int:
    _force_light_theme()
    _install_style()
    apply_branding()
    window = PaintWindow(open_path=open_path, crop=crop)
    window.show_all()
    Gtk.main()
    return 0
