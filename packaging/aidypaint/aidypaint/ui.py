"""GTK paint window styled after classic Paint."""

from __future__ import annotations

from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gtk  # noqa: E402

from .branding import apply_branding, load_logo_pixbuf
from .canvas import PALETTE, CanvasModel, PaintColor, Tool
from .icons import draw_tool_icon

TEAL = "#0B3D4A"
MINT = "#3DDC97"
BG = "#F0F2F4"
INK = "#1B2428"
PANEL = "#ECEFF1"
CANVAS_BG = "#9AA7AD"

IMAGE_FILTER_NAMES = ("*.png", "*.jpg", "*.jpeg", "*.bmp")

TOOL_META: dict[Tool, tuple[str, str]] = {
    Tool.SELECT: ("Selección", "Seleccionar un área rectangular"),
    Tool.PENCIL: ("Lápiz", "Trazo fino de 1 px"),
    Tool.BRUSH: ("Pincel", "Pincel redondo"),
    Tool.ERASER: ("Borrador", "Borrar al color de fondo"),
    Tool.FILL: ("Relleno", "Cubo de pintura"),
    Tool.PICKER: ("Gotero", "Tomar color del lienzo"),
    Tool.LINE: ("Línea", "Línea recta"),
    Tool.RECT: ("Rectángulo", "Rectángulo"),
    Tool.ROUNDED: ("Redondeado", "Rectángulo redondeado"),
    Tool.ELLIPSE: ("Elipse", "Elipse / óvalo"),
    Tool.TRIANGLE: ("Triángulo", "Triángulo"),
    Tool.DIAMOND: ("Rombo", "Rombo / diamante"),
    Tool.ARROW: ("Flecha", "Flecha"),
}


def _install_style() -> None:
    css = Gtk.CssProvider()
    css.load_from_data(
        f"""
        window.aidypaint {{ background: {BG}; color: {INK}; }}
        window.aidypaint label {{ color: {INK}; }}
        .paint-header {{ background: {TEAL}; padding: 6px 10px; }}
        .paint-header label {{ color: #ffffff; }}
        menubar {{
            background: #f7f8f9;
            border-bottom: 1px solid #d5dbe0;
            padding: 0 4px;
        }}
        .paint-toolbox, .paint-options {{
            background: {PANEL};
            border-right: 1px solid #cfd6da;
        }}
        .paint-colors {{
            background: {PANEL};
            border-top: 1px solid #cfd6da;
            padding: 8px 10px;
        }}
        .paint-toolbox {{ padding: 8px 6px; }}
        .paint-options {{ padding: 8px; }}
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


def _surface_from_pixbuf(pixbuf: GdkPixbuf.Pixbuf) -> cairo.ImageSurface:
    if pixbuf.get_n_channels() != 4:
        pixbuf = pixbuf.add_alpha(False, 0, 0, 0)
    width = pixbuf.get_width()
    height = pixbuf.get_height()
    rowstride = pixbuf.get_rowstride()
    pixels = bytes(pixbuf.get_pixels())
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    data = surface.get_data()
    stride = surface.get_stride()
    for y in range(height):
        src_row = y * rowstride
        dst_row = y * stride
        for x in range(width):
            i = src_row + x * 4
            o = dst_row + x * 4
            r, g, b, a = pixels[i], pixels[i + 1], pixels[i + 2], pixels[i + 3]
            data[o] = b
            data[o + 1] = g
            data[o + 2] = r
            data[o + 3] = a
    surface.mark_dirty()
    return surface


class PaintWindow(Gtk.Window):
    def __init__(self, open_path: str | None = None) -> None:
        super().__init__(title="AidyPaint")
        self.set_default_size(1180, 780)
        self.set_border_width(0)
        self.get_style_context().add_class("aidypaint")
        apply_branding(self)

        self.model = CanvasModel()
        self.model.changed_callbacks.append(self._on_model_changed)
        self._tool_buttons: dict[Tool, Gtk.Button] = {}
        self._swatch_buttons: list[Gtk.Button] = []
        self._color_providers: dict[Gtk.Widget, Gtk.CssProvider] = {}
        self._clipboard_surface: cairo.ImageSurface | None = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)
        root.pack_start(self._build_header(), False, False, 0)
        root.pack_start(self._build_menubar(), False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.pack_start(body, True, True, 0)
        body.pack_start(self._build_toolbox(), False, False, 0)
        body.pack_start(self._build_options(), False, False, 0)
        body.pack_start(self._build_canvas_area(), True, True, 0)

        root.pack_start(self._build_colors(), False, False, 0)
        root.pack_start(self._build_status(), False, False, 0)

        self.connect("delete-event", self._on_close)
        self.connect("key-press-event", self._on_key)
        self._refresh_chrome()

        if open_path:
            self._open_file(Path(open_path))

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
            ],
        )
        add_menu(
            "Imagen",
            [
                ("Atributos del lienzo…", self._resize_dialog),
                ("Limpiar imagen", self._clear_image),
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

        size_btn = Gtk.Button(label="Tamaño del lienzo…")
        size_btn.get_style_context().add_class("paint-soft")
        size_btn.connect("clicked", lambda *_: self._resize_dialog())
        box.pack_start(size_btn, False, False, 0)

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
            "<span size='small'>Clic izq. color 1 · clic der. color 2\n"
            "Supr elimina la selección</span>"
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
        frame = Gtk.ScrolledWindow()
        frame.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        frame.get_style_context().add_class("paint-canvas-frame")

        # Pad the canvas so it sits like Paint on the gray work area.
        align = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        align.set_border_width(18)
        self.drawing = Gtk.DrawingArea()
        self.drawing.set_size_request(self.model.width, self.model.height)
        self.drawing.set_halign(Gtk.Align.START)
        self.drawing.set_valign(Gtk.Align.START)
        self.drawing.set_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.BUTTON_MOTION_MASK
        )
        self.drawing.connect("draw", self._on_draw)
        self.drawing.connect("button-press-event", self._on_button_press)
        self.drawing.connect("button-release-event", self._on_button_release)
        self.drawing.connect("motion-notify-event", self._on_motion)
        align.pack_start(self.drawing, False, False, 0)
        frame.add(align)
        return frame

    def _build_status(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        bar.get_style_context().add_class("paint-status")
        self.status_label = Gtk.Label(label="", xalign=0)
        bar.pack_start(self.status_label, True, True, 0)
        return bar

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

    def _on_fill_toggled(self, button: Gtk.CheckButton) -> None:
        self.model.filled_shapes = button.get_active()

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
        # Canvas shadow edge.
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(0, 0, self.model.width, self.model.height)
        ctx.fill()
        self.model.paint_to_context(ctx)
        # Thin border around the sheet.
        ctx.set_source_rgba(0, 0, 0, 0.25)
        ctx.set_line_width(1)
        ctx.rectangle(0.5, 0.5, self.model.width - 1, self.model.height - 1)
        ctx.stroke()
        return False

    def _on_button_press(self, _widget: Gtk.DrawingArea, event: Gdk.EventButton) -> bool:
        if event.button not in (1, 3):
            return False
        picked = self.model.begin_stroke(event.x, event.y, secondary=event.button == 3)
        if picked is not None:
            self.color1_well.queue_draw()
            self.color2_well.queue_draw()
            self._refresh_chrome()
        return True

    def _on_button_release(self, _widget: Gtk.DrawingArea, event: Gdk.EventButton) -> bool:
        if event.button not in (1, 3):
            return False
        self.model.end_stroke(event.x, event.y)
        return True

    def _on_motion(self, _widget: Gtk.DrawingArea, event: Gdk.EventMotion) -> bool:
        if event.state & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON3_MASK):
            self.model.continue_stroke(event.x, event.y)
        tool_name = TOOL_META.get(self.model.tool, (self.model.tool.value, ""))[0]
        self.status_label.set_text(
            f"{int(event.x)}, {int(event.y)}   {self.model.width} × {self.model.height} px   "
            f"{tool_name}   {self.model.color.to_hex()} / {self.model.secondary.to_hex()}   "
            f"{'modificado' if self.model.dirty else 'guardado'}"
        )
        return True

    def _on_model_changed(self) -> None:
        self.drawing.set_size_request(self.model.width, self.model.height)
        self.drawing.queue_draw()
        self._refresh_chrome()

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
        self.status_label.set_text(
            f"{self.model.width} × {self.model.height} px   {tool_name}   "
            f"{self.model.color.to_hex()} / {self.model.secondary.to_hex()}   "
            f"{'modificado' if self.model.dirty else 'guardado'}"
        )
        self.color1_well.queue_draw()
        self.color2_well.queue_draw()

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
        if not self._confirm_discard():
            return
        width, height = self._ask_size(self.model.width, self.model.height, title="Nuevo dibujo")
        if width is None:
            return
        self.model.new_canvas(width, height)

    def _clear_image(self) -> None:
        if not self._confirm_discard():
            return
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

    def _open_dialog(self) -> None:
        if not self._confirm_discard():
            return
        dialog = Gtk.FileChooserDialog(
            title="Abrir imagen",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN,
            Gtk.ResponseType.ACCEPT,
        )
        dialog.add_filter(self._image_filter())
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if path:
            self._open_file(Path(path))

    def _open_file(self, path: Path) -> None:
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo abrir {path.name}: {exc}")
            return
        self.model.load_surface(_surface_from_pixbuf(pixbuf), path=str(path))

    def _save(self) -> None:
        if self.model.path:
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
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE,
            Gtk.ResponseType.ACCEPT,
        )
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name("dibujo.png")
        dialog.add_filter(self._image_filter())
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp"}:
            target = target.with_suffix(".png")
        self._write_png(target)

    def _write_png(self, path: Path) -> None:
        self.model.clear_selection()
        try:
            if path.suffix.lower() in {".jpg", ".jpeg", ".bmp"}:
                pixbuf = _pixbuf_from_surface(self.model.surface)
                if path.suffix.lower() in {".jpg", ".jpeg"}:
                    pixbuf.savev(str(path), "jpeg", ["quality"], ["92"])
                else:
                    pixbuf.savev(str(path), "bmp", [], [])
            else:
                self.model.surface.write_to_png(str(path))
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo guardar: {exc}")
            return
        self.model.path = str(path)
        self.model.dirty = False
        self._refresh_chrome()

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
            self.model.paste_surface(_surface_from_pixbuf(pixbuf))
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

    def _show_about(self) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text="AidyPaint",
        )
        dialog.format_secondary_text(
            "Editor de dibujo de AidyCOS al estilo Paint.\n"
            "Selección, formas, colores 1/2, tamaño de lienzo y PNG."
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
        if self._confirm_discard():
            self.destroy()
            Gtk.main_quit()

    def _on_close(self, *_args) -> bool:
        if self._confirm_discard():
            Gtk.main_quit()
            return False
        return True

    def _on_key(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        key = (Gdk.keyval_name(event.keyval) or "").lower()
        if key in {"delete", "kp_delete", "backspace"}:
            if self.model.delete_selection():
                return True
        if ctrl and key == "z" and not (event.state & Gdk.ModifierType.SHIFT_MASK):
            self.model.undo()
            return True
        if ctrl and (key == "y" or (key == "z" and (event.state & Gdk.ModifierType.SHIFT_MASK))):
            self.model.redo()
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
        return False


def run(open_path: str | None = None) -> int:
    _install_style()
    apply_branding()
    window = PaintWindow(open_path=open_path)
    window.show_all()
    Gtk.main()
    return 0
