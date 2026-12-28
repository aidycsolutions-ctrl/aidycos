"""Visor de imágenes: solo mira. «Editar» abre la imagen en AidyPaint.

No importa el editor, para abrir rápido en equipos modestos.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .branding import VIEWER_ID, VIEWER_NAME, apply_branding  # noqa: E402
from .loader import IMAGE_SUFFIXES, load_pixbuf, sibling_images  # noqa: E402

MIN_ZOOM = 0.02
MAX_ZOOM = 32.0
ZOOM_STEP = 1.25

CSS = b"""
window.aidyvisor { background: #1d2326; }
window.aidyvisor .visor-bar { background: #0B3D4A; padding: 6px 8px; }
window.aidyvisor label { color: #ffffff; }
window.aidyvisor .visor-bar button {
    background: transparent; border: none; box-shadow: none; text-shadow: none;
    -gtk-icon-shadow: none; color: #ffffff; padding: 4px 8px; border-radius: 6px;
}
window.aidyvisor .visor-bar button:hover { background: rgba(255,255,255,0.16); }
window.aidyvisor .visor-bar button:disabled { color: rgba(255,255,255,0.35); }
window.aidyvisor .visor-bar button.visor-edit { background: #ffffff; }
window.aidyvisor .visor-bar button.visor-edit label { color: #0B3D4A; font-weight: bold; }
window.aidyvisor .visor-bar button.visor-edit:hover { background: #FFE9A8; }
window.aidyvisor .visor-bar button.visor-edit:disabled { background: rgba(255,255,255,0.35); }
"""


def clamp_zoom(value: float) -> float:
    return max(MIN_ZOOM, min(MAX_ZOOM, value))


def fit_zoom(image: tuple[int, int], area: tuple[int, int]) -> float:
    """Zoom para verla entera. Las pequeñas se quedan a tamaño real."""
    if min(*image, *area) <= 0:
        return 1.0
    return clamp_zoom(min(area[0] / image[0], area[1] / image[1], 1.0))


def clamp_pan(offset: float, image: float, area: float) -> float:
    """Desplazamiento desde el centro sin perder la imagen de vista."""
    limit = max(0.0, (image - area) / 2)
    return max(-limit, min(limit, offset))


def edit_command(path: Path, mode: str = "ui") -> list[str]:
    return [sys.executable, "-m", "aidypaint", mode, str(path)]


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class ViewerWindow(Gtk.Window):
    def __init__(self, path: Path | None = None) -> None:
        super().__init__(title=VIEWER_NAME)
        self.set_default_size(1000, 700)
        self.get_style_context().add_class("aidyvisor")
        apply_branding(self, viewer=True)

        self.path: Path | None = None
        self.files: list[Path] = []
        self.pixbuf: GdkPixbuf.Pixbuf | None = None
        self.zoom = 1.0
        self.fitting = True
        self.pan = (0.0, 0.0)
        self._message = "Abre una imagen para verla"
        self._drag: tuple[float, float, float, float] | None = None
        self._fullscreen = False
        self._surface: cairo.Surface | None = None
        self._surface_key: tuple[int, int, int] | None = None
        self._animation: GdkPixbuf.PixbufAnimationIter | None = None
        self._anim_timer = 0
        self._turns = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        self.bar = self._build_bar()
        root.pack_start(self.bar, False, False, 0)
        self.area = Gtk.DrawingArea()
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        self.area.connect("draw", self._on_draw)
        self.area.connect("size-allocate", self._on_resize)
        self.area.connect("scroll-event", self._on_scroll)
        self.area.connect("button-press-event", self._on_press)
        self.area.connect("button-release-event", self._on_release)
        self.area.connect("motion-notify-event", self._on_motion)
        root.pack_start(self.area, True, True, 0)

        self.connect("key-press-event", self._on_key)
        self.connect("destroy", self._on_destroy)
        if path is not None:
            self.open(path)
        else:
            self._refresh()

    # --- Barra -----------------------------------------------------------

    def _button(self, icon: str, tip: str, handler) -> Gtk.Button:
        button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        button.set_tooltip_text(tip)
        button.get_accessible().set_name(tip)
        button.set_can_focus(False)
        button.connect("clicked", lambda *_: handler())
        return button

    def _build_bar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        bar.get_style_context().add_class("visor-bar")
        open_button = self._button("document-open-symbolic", "Abrir imagen (Ctrl+O)", self._open_dialog)
        self.prev_button = self._button("go-previous-symbolic", "Anterior (←)", lambda: self.step(-1))
        self.next_button = self._button("go-next-symbolic", "Siguiente (→)", lambda: self.step(1))
        for button in (open_button, self.prev_button, self.next_button):
            bar.pack_start(button, False, False, 0)
        self.info = Gtk.Label(xalign=0)
        self.info.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.info.set_margin_start(8)
        bar.pack_start(self.info, True, True, 0)

        self.edit_button = Gtk.Button(label="Editar")
        self.edit_button.set_tooltip_text("Editar en AidyPaint (Ctrl+E)")
        self.edit_button.set_can_focus(False)
        self.edit_button.get_style_context().add_class("visor-edit")
        self.edit_button.connect("clicked", lambda *_: self.edit())
        bar.pack_end(self.edit_button, False, False, 4)

        self.crop_button = Gtk.Button(label="Recortar")
        self.crop_button.set_tooltip_text("Recortar en AidyPaint: cuadrado, 16:9, 9:16… (C)")
        self.crop_button.set_can_focus(False)
        self.crop_button.connect("clicked", lambda *_: self.edit("recortar"))
        bar.pack_end(self.crop_button, False, False, 0)

        self.zoom_label = Gtk.Label()
        self.zoom_label.set_width_chars(6)
        self.view_buttons = [
            self._button("zoom-out-symbolic", "Alejar (−)", lambda: self.zoom_by(1 / ZOOM_STEP)),
            self._button("zoom-in-symbolic", "Acercar (+)", lambda: self.zoom_by(ZOOM_STEP)),
            self._button("zoom-fit-best-symbolic", "Ajustar a la ventana (0)", self.fit),
            self._button("zoom-original-symbolic", "Tamaño real (1)", lambda: self.set_zoom(1.0)),
            self._button("object-rotate-right-symbolic", "Girar la vista, sin cambiar el archivo (R)", self.rotate),
        ]
        fullscreen = self._button("view-fullscreen-symbolic", "Pantalla completa (F11)", self.toggle_fullscreen)
        out, *rest = self.view_buttons
        for widget in (out, self.zoom_label, *rest, fullscreen):
            bar.pack_start(widget, False, False, 0)
        return bar

    def _refresh(self) -> None:
        loaded = self.pixbuf is not None
        for widget in (*self.view_buttons, self.crop_button, self.edit_button):
            widget.set_sensitive(loaded)
        for button in (self.prev_button, self.next_button):
            button.set_sensitive(len(self.files) > 1)
        self.zoom_label.set_text(f"{self.zoom * 100:.0f} %" if loaded else "")
        text = ""
        if self.path is not None:
            text = self.path.name
            if loaded:
                text += f"  ·  {self.pixbuf.get_width()} × {self.pixbuf.get_height()}"
                try:
                    text += f"  ·  {human_size(self.path.stat().st_size)}"
                except OSError:
                    pass
            if len(self.files) > 1:
                text += f"  ·  {self.files.index(self.path) + 1} de {len(self.files)}"
        self.info.set_text(text)
        self.info.set_tooltip_text(str(self.path) if self.path else None)
        self.set_title(f"{self.path.name} — {VIEWER_NAME}" if self.path else VIEWER_NAME)
        self.area.queue_draw()

    # --- Archivos --------------------------------------------------------

    def open(self, path: Path) -> None:
        path = Path(path).expanduser().absolute()
        self.files = sibling_images(path)
        self._load(path)

    def step(self, delta: int) -> None:
        if self.path is None or len(self.files) < 2:
            return
        # Por si se añadieron o borraron imágenes mientras se miraban.
        self.files = sibling_images(self.path)
        self._load(self.files[(self.files.index(self.path) + delta) % len(self.files)])

    def _load(self, path: Path) -> None:
        self._stop_animation()
        self.path = path
        self.pixbuf = None
        self._surface_key = None
        self._turns = 0
        try:
            if path.suffix.lower() == ".gif":
                self._load_gif(path)
            else:
                self.pixbuf = load_pixbuf(path)
        except GLib.Error as exc:
            self._message = f"No se pudo abrir {path.name}\n{exc.message}"
        self.fit()

    def _load_gif(self, path: Path) -> None:
        animation = GdkPixbuf.PixbufAnimation.new_from_file(str(path))
        if animation.is_static_image():
            self.pixbuf = animation.get_static_image()
            return
        self._animation = animation.get_iter(None)
        self.pixbuf = self._animation.get_pixbuf().copy()
        self._schedule_frame()

    def _schedule_frame(self) -> None:
        delay = self._animation.get_delay_time() if self._animation else -1
        self._anim_timer = GLib.timeout_add(max(20, delay), self._next_frame) if delay >= 0 else 0

    def _next_frame(self) -> bool:
        self._anim_timer = 0
        if self._animation is None:
            return False
        if self._animation.advance(None):
            frame = self._animation.get_pixbuf().copy()
            for _ in range(self._turns):
                frame = frame.rotate_simple(GdkPixbuf.PixbufRotation.CLOCKWISE)
            self.pixbuf = frame
            self._surface_key = None
            self.area.queue_draw()
        self._schedule_frame()
        return False

    def _stop_animation(self) -> None:
        if self._anim_timer:
            GLib.source_remove(self._anim_timer)
        self._anim_timer = 0
        self._animation = None

    def _open_dialog(self) -> None:
        dialog = Gtk.FileChooserNative.new(
            "Abrir imagen", self, Gtk.FileChooserAction.OPEN, "Abrir", "Cancelar"
        )
        images = Gtk.FileFilter()
        images.set_name("Imágenes")
        for suffix in sorted(IMAGE_SUFFIXES):
            images.add_pattern(f"*{suffix}")
            images.add_pattern(f"*{suffix.upper()}")
        dialog.add_filter(images)
        if self.path is not None:
            dialog.set_current_folder(str(self.path.parent))
        accepted = dialog.run() == Gtk.ResponseType.ACCEPT
        filename = dialog.get_filename() if accepted else None
        dialog.destroy()
        if filename:
            self.open(Path(filename))

    def edit(self, mode: str = "ui") -> None:
        """Pasa la imagen al editor y cierra el visor."""
        if self.path is None or self.pixbuf is None:
            return
        try:
            subprocess.Popen(edit_command(self.path, mode), start_new_session=True)  # noqa: S603
        except OSError as exc:
            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE,
                text=f"No se pudo abrir AidyPaint: {exc}",
            )
            dialog.run()
            dialog.destroy()
            return
        self.destroy()

    # --- Vista -----------------------------------------------------------

    def _area_size(self) -> tuple[int, int]:
        return self.area.get_allocated_width(), self.area.get_allocated_height()

    def _image_size(self) -> tuple[int, int]:
        return (self.pixbuf.get_width(), self.pixbuf.get_height()) if self.pixbuf else (0, 0)

    def _apply_fit(self) -> None:
        self.zoom = fit_zoom(self._image_size(), self._area_size())
        self.pan = (0.0, 0.0)

    def fit(self) -> None:
        self.fitting = True
        self._apply_fit()
        self._refresh()

    def set_zoom(self, value: float, anchor: tuple[float, float] | None = None) -> None:
        """Cambia el zoom dejando quieto el punto bajo ``anchor`` (o el centro)."""
        if self.pixbuf is None:
            return
        value = clamp_zoom(value)
        ratio = value / self.zoom
        width, height = self._area_size()
        ax, ay = (anchor[0] - width / 2, anchor[1] - height / 2) if anchor else (0.0, 0.0)
        self.zoom = value
        self.fitting = False
        self._move_to(ax - (ax - self.pan[0]) * ratio, ay - (ay - self.pan[1]) * ratio)
        self._refresh()

    def zoom_by(self, factor: float, anchor: tuple[float, float] | None = None) -> None:
        self.set_zoom(self.zoom * factor, anchor)

    def _move_to(self, x: float, y: float) -> None:
        width, height = self._area_size()
        image_w, image_h = self._image_size()
        self.pan = (
            clamp_pan(x, image_w * self.zoom, width),
            clamp_pan(y, image_h * self.zoom, height),
        )
        self.area.queue_draw()

    def rotate(self) -> None:
        if self.pixbuf is None:
            return
        self.pixbuf = self.pixbuf.rotate_simple(GdkPixbuf.PixbufRotation.CLOCKWISE)
        self._turns = (self._turns + 1) % 4
        self._surface_key = None
        self.fit()

    def toggle_fullscreen(self) -> None:
        self._fullscreen = not self._fullscreen
        self.bar.set_visible(not self._fullscreen)
        if self._fullscreen:
            self.fullscreen()
        else:
            self.unfullscreen()

    def _on_resize(self, *_args) -> None:
        if self.fitting:
            self._apply_fit()
            self.zoom_label.set_text(f"{self.zoom * 100:.0f} %" if self.pixbuf else "")
        else:
            self._move_to(*self.pan)

    def _scaled_surface(self) -> cairo.Surface:
        """Superficie lista para pintar.

        Al reducir se guarda ya escalada: mover una foto grande no debe volver
        a escalarla en cada fotograma. Al ampliar se guarda la original.
        """
        scale = self.area.get_scale_factor()
        image_w, image_h = self._image_size()
        factor = min(1.0, self.zoom * scale)
        key = (max(1, round(image_w * factor)), max(1, round(image_h * factor)), scale)
        if self._surface is None or self._surface_key != key:
            pixbuf = self.pixbuf
            if key[:2] != (image_w, image_h):
                pixbuf = pixbuf.scale_simple(key[0], key[1], GdkPixbuf.InterpType.BILINEAR)
            self._surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, self.get_window())
            self._surface_key = key
        return self._surface

    def _on_draw(self, _widget: Gtk.Widget, ctx: cairo.Context) -> bool:
        width, height = self._area_size()
        ctx.set_source_rgb(0.114, 0.137, 0.149)
        ctx.paint()
        if self.pixbuf is None:
            layout = self.area.create_pango_layout(self._message)
            layout.set_alignment(1)  # Pango.Alignment.CENTER
            text_w, text_h = layout.get_pixel_size()
            Gtk.render_layout(
                self.area.get_style_context(), ctx, (width - text_w) / 2, (height - text_h) / 2, layout
            )
            return True
        surface = self._scaled_surface()
        image_w, image_h = self._image_size()
        draw_w, draw_h = image_w * self.zoom, image_h * self.zoom
        left = round((width - draw_w) / 2 + self.pan[0])
        top = round((height - draw_h) / 2 + self.pan[1])
        ctx.rectangle(left, top, draw_w, draw_h)
        ctx.clip()
        if self.pixbuf.get_has_alpha():
            # Fondo claro: un dibujo negro transparente no se vería sobre el oscuro.
            ctx.set_source_rgb(0.93, 0.94, 0.95)
            ctx.paint()
        ctx.translate(left, top)
        ctx.scale(draw_w / self._surface_key[0], draw_h / self._surface_key[1])
        ctx.set_source_surface(surface, 0, 0)
        # Muy de cerca interesan los píxeles nítidos.
        ctx.get_source().set_filter(cairo.FILTER_NEAREST if self.zoom >= 3 else cairo.FILTER_BILINEAR)
        ctx.paint()
        return True

    # --- Ratón y teclado ---------------------------------------------------

    def _on_scroll(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            steps = -event.get_scroll_deltas()[2]
        else:
            steps = {Gdk.ScrollDirection.UP: 1.0, Gdk.ScrollDirection.DOWN: -1.0}.get(event.direction, 0.0)
        if steps:
            self.zoom_by(ZOOM_STEP**steps, (event.x, event.y))
        return True

    def _on_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button != 1 or self.pixbuf is None:
            return False
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            self._drag = None
            if self.fitting:
                self.set_zoom(1.0 if self.zoom < 1.0 else 2.0, (event.x, event.y))
            else:
                self.fit()
        elif event.type == Gdk.EventType.BUTTON_PRESS:
            self._drag = (event.x, event.y, *self.pan)
        return True

    def _on_release(self, _widget: Gtk.Widget, _event: Gdk.EventButton) -> bool:
        self._drag = None
        return True

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self._drag is not None:
            x, y, pan_x, pan_y = self._drag
            self._move_to(pan_x + event.x - x, pan_y + event.y - y)
        return True

    def _on_key(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        key = (Gdk.keyval_name(event.keyval) or "").lower()
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            action = {"o": self._open_dialog, "e": self.edit, "w": self.destroy, "q": self.destroy}.get(key)
            if action is not None:
                action()
                return True
        if event.state & Gdk.ModifierType.MOD1_MASK:
            return False
        if key == "escape":
            if self._fullscreen:
                self.toggle_fullscreen()
            else:
                self.destroy()
            return True
        actions = {
            ("left", "page_up", "backspace"): lambda: self.step(-1),
            ("right", "page_down", "space"): lambda: self.step(1),
            ("plus", "kp_add", "equal"): lambda: self.zoom_by(ZOOM_STEP),
            ("minus", "kp_subtract"): lambda: self.zoom_by(1 / ZOOM_STEP),
            ("0", "kp_0"): self.fit,
            ("1", "kp_1"): lambda: self.set_zoom(1.0),
            ("r",): self.rotate,
            ("c",): lambda: self.edit("recortar"),
            ("f11", "f"): self.toggle_fullscreen,
        }
        for names, action in actions.items():
            if key in names:
                action()
                return True
        return False

    def _on_destroy(self, *_args) -> None:
        self._stop_animation()
        Gtk.main_quit()


def run(open_path: str | None = None) -> int:
    apply_branding(viewer=True)
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    window = ViewerWindow(Path(open_path) if open_path else None)
    window.show_all()
    Gtk.main()
    return 0
