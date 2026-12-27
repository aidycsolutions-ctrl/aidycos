#!/usr/bin/env python3
"""Captura y grabación de pantalla de AidyCOS en un solo paso.

La pantalla se congela y se elige directamente sobre ella: arrastrar toma una
zona, un clic toma la ventana y Enter toma la pantalla entera. La foto queda
copiada y guardada; el video empieza tras una cuenta atrás y se detiene con el
botón flotante o pulsando otra vez Impr Pant.
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "aidycos" / "captura.json"
LOCK = RUNTIME / "aidycos-captura.lock"
CARD_PID = RUNTIME / "aidycos-captura-tarjeta.pid"
MIX_SINK = "aidycos_grabacion"
MIN_DRAG = 8
MIN_VIDEO = 64
DEFAULTS = {"microfono": False, "sistema": True, "camara": ""}


# ------------------------------------------------------------------ lógica


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h

    def intersect(self, other: "Rect") -> "Rect | None":
        x, y = max(self.x, other.x), max(self.y, other.y)
        w = min(self.x + self.w, other.x + other.w) - x
        h = min(self.y + self.h, other.y + other.h) - y
        return Rect(x, y, w, h) if w > 0 and h > 0 else None


@dataclass(frozen=True)
class Monitor:
    name: str
    rect: Rect  # coordenadas lógicas del escritorio
    focused: bool = False
    workspaces: tuple[int, ...] = ()


def parse_monitors(data: list[dict]) -> list[Monitor]:
    monitors = []
    for item in data:
        if item.get("disabled"):
            continue
        scale = item.get("scale") or 1
        width, height = item["width"] / scale, item["height"] / scale
        if item.get("transform", 0) % 2:  # girado 90° o 270°
            width, height = height, width
        spaces = [(item.get(key) or {}).get("id", 0) for key in ("specialWorkspace", "activeWorkspace")]
        monitors.append(Monitor(item["name"], Rect(item["x"], item["y"], round(width), round(height)),
                                bool(item.get("focused")), tuple(s for s in spaces if s)))
    return monitors


def visible_windows(clients: list[dict], monitor: Monitor) -> list[Rect]:
    """Ventanas a la vista, la de encima primero, en coordenadas del monitor."""
    found = []
    for client in clients:
        space = (client.get("workspace") or {}).get("id")
        if not client.get("mapped", True) or client.get("hidden") or space not in monitor.workspaces:
            continue
        rect = Rect(*client["at"], *client["size"]).intersect(monitor.rect)
        if rect:
            order = (monitor.workspaces.index(space), not client.get("floating"), client.get("focusHistoryID", 0))
            found.append((order, Rect(rect.x - monitor.rect.x, rect.y - monitor.rect.y, rect.w, rect.h)))
    return [rect for _order, rect in sorted(found, key=lambda pair: pair[0])]


def drag_rect(x0: float, y0: float, x1: float, y1: float, bounds: Rect) -> Rect | None:
    left, right = sorted((x0, x1))
    top, bottom = sorted((y0, y1))
    rect = Rect(round(left), round(top), round(right) - round(left), round(bottom) - round(top))
    return rect.intersect(Rect(0, 0, bounds.w, bounds.h))


def video_rect(rect: Rect, bounds: Rect) -> Rect:
    """Los codificadores piden medidas pares y no aceptan zonas diminutas."""
    w = min(max(rect.w, MIN_VIDEO), bounds.w) // 2 * 2
    h = min(max(rect.h, MIN_VIDEO), bounds.h) // 2 * 2
    return Rect(min(rect.x, bounds.w - w), min(rect.y, bounds.h - h), w, h)


def record_command(outfile: Path, monitor: Monitor, rect: Rect | None, audio: str, device: str) -> list[str]:
    """Orden de wf-recorder. device vacío = codificar con el procesador."""
    cmd = ["wf-recorder", "-y", "-f", str(outfile)]
    if rect is None:
        # Sin -o, con dos pantallas wf-recorder se queda preguntando cuál.
        cmd += ["-o", monitor.name]
    else:
        cmd += ["-g", f"{monitor.rect.x + rect.x},{monitor.rect.y + rect.y} {rect.w}x{rect.h}"]
    if audio:
        cmd.append(f"--audio={audio}")
    if device:
        cmd += ["-c", "h264_vaapi", "-d", device, "-F", "scale_vaapi=format=nv12", "-r", "30"]
    else:
        cmd += ["-c", "libx264", "-F", "fps=30,format=yuv420p", "-p", "preset=ultrafast", "-p", "crf=23"]
    return cmd


def pill_position(rect: Rect | None, bounds: Rect, w: int, h: int, gap: int = 12) -> tuple[int, int, bool]:
    """(x, y, sale_en_el_video): fuera de la zona grabada siempre que quepa."""
    if rect is not None:
        x = min(max(rect.x + (rect.w - w) // 2, gap), bounds.w - w - gap)
        if rect.y + rect.h + gap + h <= bounds.h:
            return x, rect.y + rect.h + gap, False
        if rect.y - gap - h >= 0:
            return x, rect.y - gap - h, False
        y = min(max(rect.y + (rect.h - h) // 2, gap), bounds.h - h - gap)
        if rect.x + rect.w + gap + w <= bounds.w:
            return rect.x + rect.w + gap, y, False
        if rect.x - gap - w >= 0:
            return rect.x - gap - w, y, False
    return bounds.w - w - gap, bounds.h - h - gap, True


def unique_path(folder: Path, prefix: str, suffix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{prefix}-{time.strftime('%Y-%m-%d_%H-%M-%S')}"
    path, number = folder / f"{stem}{suffix}", 2
    while path.exists():
        path, number = folder / f"{stem}-{number}{suffix}", number + 1
    return path


def cameras(root: Path = Path("/sys/class/video4linux")) -> list[str]:
    """Una entrada por cámara: index 0 da imagen; las demás son metadatos."""
    found = []
    for item in sorted(root.glob("video*")):
        try:
            if (item / "index").read_text().strip() == "0":
                found.append(f"/dev/{item.name}")
        except OSError:
            continue
    return found


def load_options() -> dict:
    options = dict(DEFAULTS)
    try:
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        options.update({k: saved[k] for k in DEFAULTS if isinstance(saved.get(k), type(DEFAULTS[k]))})
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return options


def save_options(options: dict) -> None:
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(options, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def hyprctl(what: str) -> list[dict]:
    try:
        return json.loads(subprocess.run(["hyprctl", "-j", what], capture_output=True, text=True, timeout=3).stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


# ------------------------------------------------------------------- audio


def pactl(*args: str) -> str:
    try:
        done = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=4)
        return done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


class Audio:
    """Fuente para wf-recorder; micrófono + sistema se mezclan en un sink temporal."""

    def __init__(self) -> None:
        self.modules: list[str] = []

    def open(self, microphone: bool, system: bool) -> str:
        mic = pactl("get-default-source") if microphone else ""
        sink = pactl("get-default-sink") if system else ""
        monitor = f"{sink}.monitor" if sink else ""
        if not (mic and monitor and mic != monitor):
            return mic or monitor
        self.clean_stale()
        null = pactl("load-module", "module-null-sink", f"sink_name={MIX_SINK}",
                     "sink_properties=device.description=Grabacion")
        if not null:
            return mic
        self.modules.append(null)
        for source in (mic, monitor):
            loop = pactl("load-module", "module-loopback", f"source={source}", f"sink={MIX_SINK}",
                         "latency_msec=40", "source_dont_move=true", "sink_dont_move=true")
            if loop:
                self.modules.append(loop)
        return f"{MIX_SINK}.monitor"

    def close(self) -> None:
        for module in reversed(self.modules):
            pactl("unload-module", module)
        self.modules.clear()

    @staticmethod
    def clean_stale() -> None:
        """Restos de una grabación que no pudo cerrarse bien."""
        for line in pactl("list", "short", "modules").splitlines():
            if MIX_SINK in line:
                pactl("unload-module", line.split()[0])


# --------------------------------------------------------------- instancia


def is_ours(pid: int) -> bool:
    try:
        return b"captura.py" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def signal_pidfile(path: Path, number: int) -> bool:
    try:
        pid = int(path.read_text().strip())
    except (OSError, ValueError):
        return False
    if pid == os.getpid() or not is_ours(pid):
        return False
    try:
        os.kill(pid, number)
        return True
    except OSError:
        return False


def take_lock():
    """None si ya hay una captura o grabación en marcha (y se le avisa)."""
    handle = open(LOCK, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        signal_pidfile(LOCK, signal.SIGUSR1)
        return None
    handle.truncate(0)
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


# ---------------------------------------------------------------- interfaz

CSS = b"""
.barra, .pildora, .tarjeta {
  background: rgba(17, 19, 30, 0.96); color: #eef0fa;
  border: 1px solid rgba(255, 255, 255, 0.12);
}
.barra { border-radius: 16px; padding: 8px; }
.pildora { border-radius: 22px; padding: 5px 6px 5px 14px; }
.pildora.mini { padding: 4px 10px; }
.tarjeta { border-radius: 16px; padding: 12px; }
.barra button, .pildora button, .tarjeta button {
  background: transparent; background-image: none; border: none; box-shadow: none;
  text-shadow: none; -gtk-icon-shadow: none; outline: none;
  color: #d5d9ec; border-radius: 10px; padding: 8px 12px; min-height: 22px;
}
.barra button:hover, .tarjeta button:hover { background: rgba(255, 255, 255, 0.10); }
.barra button.activo { background: #7c8cff; color: #0b0d18; }
.barra button.activo.video { background: #ff5468; color: #ffffff; }
.barra button.opcion { color: #858bab; padding: 8px 10px; }
.barra button.opcion.activo { background: rgba(124, 140, 255, 0.24); color: #b9c2ff; }
.barra separator { background: rgba(255, 255, 255, 0.12); margin: 6px 4px; min-width: 1px; }
.pista { color: #ffffff; background: rgba(17, 19, 30, 0.80); border-radius: 10px; padding: 5px 12px; font-size: 13px; }
.pildora button { background: #ff5468; color: #ffffff; border-radius: 17px; padding: 5px 14px; }
.pildora button:hover { background: #ff7081; }
.punto { color: #ff5468; }
.tiempo { font-weight: bold; font-size: 14px; }
.titulo { font-weight: bold; font-size: 14px; }
.detalle { color: #a2a8c6; font-size: 12px; }
"""


def load_gui() -> None:
    global Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell, cairo
    import cairo
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell

    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 10)


def gdk_monitor(monitor: Monitor):
    display = Gdk.Display.get_default()
    for index in range(display.get_n_monitors()):
        candidate = display.get_monitor(index)
        geometry = candidate.get_geometry()
        if (geometry.x, geometry.y) == (monitor.rect.x, monitor.rect.y):
            return candidate
    return display.get_monitor(0)


def layer_window(monitor: Monitor, name: str, edges: str = "", position: tuple[int, int] | None = None):
    window = Gtk.Window()
    window.set_app_paintable(True)
    visual = window.get_screen().get_rgba_visual()
    if visual:
        window.set_visual(visual)
    window.connect("draw", clear_background)
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, f"aidycos-captura-{name}")
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_monitor(window, gdk_monitor(monitor))
    GtkLayerShell.set_exclusive_zone(window, -1)
    for edge in edges.split():
        GtkLayerShell.set_anchor(window, getattr(GtkLayerShell.Edge, edge), True)
    if position:
        GtkLayerShell.set_margin(window, GtkLayerShell.Edge.LEFT, position[0])
        GtkLayerShell.set_margin(window, GtkLayerShell.Edge.TOP, position[1])
    return window


def clear_background(_widget, cr) -> bool:
    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    return False


def button(icon: str, label: str = "", tip: str = "", action=None, classes: str = ""):
    widget = Gtk.Button()
    widget.set_can_focus(False)  # Enter y Espacio siempre son «pantalla completa»
    row = Gtk.Box(spacing=7)
    row.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON), False, False, 0)
    if label:
        row.pack_start(Gtk.Label(label=label), False, False, 0)
    widget.add(row)
    if tip:
        widget.set_tooltip_text(tip)
    for name in classes.split():
        widget.get_style_context().add_class(name)
    if action:
        widget.connect("clicked", lambda *_: action())
    return widget


def boxed(orientation, css: str, spacing: int = 4):
    box = Gtk.Box(orientation=orientation, spacing=spacing)
    box.get_style_context().add_class(css)
    return box


def set_class(widget, name: str, enabled: bool) -> None:
    context = widget.get_style_context()
    (context.add_class if enabled else context.remove_class)(name)


class Overlay:
    """Pantalla congelada de un monitor, donde se elige qué capturar."""

    def __init__(self, app: "App", monitor: Monitor, image: Path, windows: list[Rect], main: bool) -> None:
        self.app, self.monitor, self.windows = app, monitor, windows
        self.start: tuple[float, float] | None = None
        self.selection: Rect | None = None
        self.pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(image))
        self.surfaces = None
        self.window = layer_window(monitor, "seleccion", "LEFT RIGHT TOP BOTTOM")
        GtkLayerShell.set_keyboard_mode(
            self.window, GtkLayerShell.KeyboardMode.EXCLUSIVE if main else GtkLayerShell.KeyboardMode.NONE)
        self.window.connect("key-press-event", self.key)

        stack = Gtk.Overlay()
        self.area = Gtk.DrawingArea()
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        for event, handler in (("draw", self.draw), ("button-press-event", self.press),
                               ("motion-notify-event", self.motion), ("button-release-event", self.release),
                               ("leave-notify-event", self.leave), ("realize", self.realize)):
            self.area.connect(event, handler)
        stack.add(self.area)
        if main:
            stack.add_overlay(self.toolbar())
        self.window.add(stack)
        self.window.show_all()
        if main:
            self.refresh()

    # -- barra
    def toolbar(self):
        holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        holder.set_halign(Gtk.Align.CENTER)
        holder.set_valign(Gtk.Align.END)
        holder.set_margin_bottom(36)
        self.hint = Gtk.Label()
        self.hint.set_halign(Gtk.Align.CENTER)
        self.hint.get_style_context().add_class("pista")
        holder.pack_start(self.hint, False, False, 0)
        bar = boxed(Gtk.Orientation.HORIZONTAL, "barra")
        app = self.app
        self.photo = button("camera-photo-symbolic", "Foto", "Tab cambia entre foto y video",
                            lambda: self.set_mode(False))
        self.video = button("camera-video-symbolic", "Video", "Tab cambia entre foto y video",
                            lambda: self.set_mode(True), "video")
        full = button("video-display-symbolic", "Pantalla completa", "Enter", self.full)
        self.options = Gtk.Box(spacing=4)
        self.system = button("audio-volume-high-symbolic", tip="Grabar el sonido del equipo",
                             action=lambda: self.toggle("sistema"), classes="opcion")
        self.mic = button("audio-input-microphone-symbolic", tip="Grabar el micrófono",
                          action=lambda: self.toggle("microfono"), classes="opcion")
        self.camera = button("camera-web-symbolic", action=self.next_camera, classes="opcion")
        self.options.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        for item in (self.system, self.mic, self.camera):
            self.options.pack_start(item, False, False, 0)
        self.options.show_all()
        self.options.set_no_show_all(True)
        self.camera.set_visible(bool(app.cameras))
        for item in (self.photo, self.video, Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), full,
                     self.options, Gtk.Separator(orientation=Gtk.Orientation.VERTICAL),
                     button("window-close-symbolic", tip="Cancelar (Esc)", action=app.quit)):
            bar.pack_start(item, False, False, 0)
        # Un clic entre dos botones no debe capturar la ventana de detrás.
        guard = Gtk.EventBox()
        guard.connect("button-press-event", lambda *_: True)
        guard.add(bar)
        holder.pack_start(guard, False, False, 0)
        return holder

    def set_mode(self, video: bool) -> None:
        self.app.video = video
        self.refresh()
        for overlay in self.app.overlays:
            overlay.area.queue_draw()

    def toggle(self, key: str) -> None:
        self.app.options[key] = not self.app.options[key]
        self.refresh()

    def next_camera(self) -> None:
        choices = ["", *self.app.cameras]
        current = self.app.options["camara"]
        index = choices.index(current) if current in choices else 0
        self.app.options["camara"] = choices[(index + 1) % len(choices)]
        self.refresh()

    def refresh(self) -> None:
        video, options = self.app.video, self.app.options
        set_class(self.photo, "activo", not video)
        set_class(self.video, "activo", video)
        self.options.set_visible(video)
        set_class(self.system, "activo", options["sistema"])
        set_class(self.mic, "activo", options["microfono"])
        set_class(self.camera, "activo", bool(options["camara"]))
        self.camera.set_tooltip_text(f"Cámara: {options['camara'] or 'apagada'}")
        verb = "grabar" if video else "capturar"
        self.hint.set_text(f"Arrastra para {verb} una zona  ·  Clic en una ventana  ·  Esc para salir")

    # -- dibujo
    def realize(self, area) -> None:
        area.get_window().set_cursor(Gdk.Cursor.new_from_name(area.get_display(), "crosshair"))

    def build_surfaces(self):
        width, height = self.monitor.rect.w, self.monitor.rect.h
        factor = self.area.get_scale_factor()
        result = []
        for dim in (0.0, 0.5):
            surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width * factor, height * factor)
            surface.set_device_scale(factor, factor)
            cr = cairo.Context(surface)
            cr.save()
            cr.scale(width / self.pixbuf.get_width(), height / self.pixbuf.get_height())
            Gdk.cairo_set_source_pixbuf(cr, self.pixbuf, 0, 0)
            cr.paint()
            cr.restore()
            if dim:
                cr.set_source_rgba(0.02, 0.02, 0.06, dim)
                cr.paint()
            result.append(surface)
        return result

    def draw(self, _area, cr) -> bool:
        if self.surfaces is None:
            self.surfaces = self.build_surfaces()
        bright, dimmed = self.surfaces
        cr.set_source_surface(dimmed, 0, 0)
        cr.paint()
        rect = self.selection
        if rect:
            cr.rectangle(rect.x, rect.y, rect.w, rect.h)
            cr.save()
            cr.clip_preserve()
            cr.set_source_surface(bright, 0, 0)
            cr.paint()
            cr.restore()
            cr.set_line_width(2)
            cr.set_source_rgb(*((1, 0.33, 0.41) if self.app.video else (0.49, 0.55, 1)))
            cr.stroke()
            self.draw_size(cr, rect)
        return False

    def draw_size(self, cr, rect: Rect) -> None:
        scale = self.pixbuf.get_width() / self.monitor.rect.w
        text = f"{round(rect.w * scale)} × {round(rect.h * scale)}"
        cr.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12)
        width = cr.text_extents(text).x_advance + 16
        x, y = rect.x, rect.y - 30 if rect.y >= 34 else rect.y + 8
        x = min(x + (8 if rect.y < 34 else 0), self.monitor.rect.w - width - 4)
        cr.set_source_rgba(0.07, 0.075, 0.12, 0.92)
        cr.rectangle(x, y, width, 23)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(x + 8, y + 16)
        cr.show_text(text)

    # -- ratón y teclado
    def select(self, rect: Rect | None) -> None:
        if rect != self.selection:
            self.selection = rect
            self.area.queue_draw()

    def window_at(self, x: float, y: float) -> Rect | None:
        return next((rect for rect in self.windows if rect.contains(x, y)), None)

    def press(self, _area, event) -> bool:
        if event.button == 3:
            self.app.quit()
        elif event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            self.start = (event.x, event.y)
        return True

    def dragged(self, event) -> bool:
        return self.start is not None and max(abs(event.x - self.start[0]), abs(event.y - self.start[1])) >= MIN_DRAG

    def motion(self, _area, event) -> bool:
        if self.start is None:
            self.select(self.window_at(event.x, event.y))
        elif self.dragged(event):
            self.select(drag_rect(*self.start, event.x, event.y, self.monitor.rect))
        return True

    def leave(self, *_args) -> bool:
        if self.start is None:
            self.select(None)
        return False

    def release(self, _area, event) -> bool:
        if event.button != 1 or self.start is None:
            return True
        if self.dragged(event):
            rect = drag_rect(*self.start, event.x, event.y, self.monitor.rect)
        else:
            rect = self.window_at(event.x, event.y)  # None (fondo) = toda la pantalla
        self.start = None
        self.app.chosen(self, rect)
        return True

    def full(self) -> None:
        self.app.chosen(self, None)

    def key(self, _window, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.app.quit()
        elif event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.full()
        elif event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self.set_mode(not self.app.video)
        return True


class Recording:
    """Cuenta atrás, wf-recorder y botón flotante para detener."""

    PILL = (190, 44)

    def __init__(self, app: "App", monitor: Monitor, rect: Rect | None) -> None:
        self.app, self.monitor = app, monitor
        self.rect = video_rect(rect, monitor.rect) if rect else None
        self.audio = Audio()
        self.process: subprocess.Popen | None = None
        self.camera: subprocess.Popen | None = None
        self.pill = None
        self.stopping = False
        self.outfile = unique_path(app.folder("VIDEOS", "Vídeos") / "Grabaciones", "grabacion", ".mp4")
        self.log = tempfile.NamedTemporaryFile(prefix="aidycos-captura-", suffix=".log")
        # Primero la gráfica (≈10 % de un núcleo); si no puede, el procesador.
        self.devices = [str(path) for path in sorted(Path("/dev/dri").glob("renderD*"))] + [""]
        if app.options["camara"] in app.cameras:
            self.open_camera(app.options["camara"])
        self.count = 3
        self.countdown()
        self.count_timer = GLib.timeout_add(1000, self.tick_count)

    def open_camera(self, device: str) -> None:
        area = self.rect or Rect(0, 0, self.monitor.rect.w, self.monitor.rect.h)
        size = max(96, min(260, area.w // 3, area.h // 3))
        margin = 24 if min(area.w, area.h) > 400 else 6
        self.camera = subprocess.Popen(
            ["/usr/bin/python3", str(Path(__file__).resolve().parent / "camera_bubble.py"), device,
             f"{self.monitor.rect.x},{self.monitor.rect.y}",
             f"{area.x + margin},{area.y + area.h - size - margin}", str(size)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def countdown(self) -> None:
        area = self.rect or Rect(0, 0, self.monitor.rect.w, self.monitor.rect.h)
        size = 150
        position = (max(0, area.x + (area.w - size) // 2), max(0, area.y + (area.h - size) // 2))
        self.number = layer_window(self.monitor, "cuenta", "LEFT TOP", position)
        self.number.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.number.connect("button-press-event", lambda *_: self.stop())
        canvas = Gtk.DrawingArea()
        canvas.set_size_request(size, size)
        canvas.connect("draw", self.draw_count)
        self.number.add(canvas)
        self.number.show_all()

    def draw_count(self, widget, cr) -> bool:
        middle = widget.get_allocated_width() / 2
        cr.arc(middle, middle, middle - 4, 0, 6.2832)
        cr.set_source_rgba(0.07, 0.075, 0.12, 0.88)
        cr.fill_preserve()
        cr.set_source_rgb(1, 0.33, 0.41)
        cr.set_line_width(4)
        cr.stroke()
        cr.set_source_rgb(1, 1, 1)
        cr.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        for text, size, y in ((str(self.count), 64, middle + 14), ("clic: cancelar", 11, middle + 40)):
            cr.set_font_size(size)
            cr.move_to(middle - cr.text_extents(text).x_advance / 2, y)
            cr.show_text(text)
        return False

    def tick_count(self) -> bool:
        self.count -= 1
        if self.count > 0:
            self.number.queue_draw()
            return True
        self.count_timer = 0
        self.number.destroy()
        # Un respiro para que el número no salga en el primer cuadro.
        GLib.timeout_add(180, self.begin)
        return False

    def begin(self) -> bool:
        if self.stopping:
            return False
        options = self.app.options
        self.source = self.audio.open(options["microfono"], options["sistema"])
        self.launch()
        return False

    def launch(self) -> None:
        self.device = self.devices.pop(0)
        self.outfile.unlink(missing_ok=True)
        self.log.seek(0)
        self.log.truncate()
        self.started = time.monotonic()
        self.ready = False
        try:
            self.process = subprocess.Popen(
                record_command(self.outfile, self.monitor, self.rect, self.source, self.device),
                stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT)
        except OSError as error:
            self.fail(f"Falta wf-recorder: {error}")
            return
        GLib.timeout_add(100, self.watch)

    def has_video(self) -> bool:
        try:
            return self.outfile.stat().st_size > 0
        except OSError:
            return False

    def watch(self) -> bool:
        """Vigila el arranque y luego la grabación, hasta que el proceso acaba."""
        elapsed = time.monotonic() - self.started
        if self.process.poll() is not None:
            # Un codificador que no sirve se cae al empezar: se prueba el siguiente.
            if not self.stopping and self.devices and elapsed < 4:
                self.launch()
            else:
                self.finish()
            return False
        if self.stopping:
            waited = time.monotonic() - self.stopped
            if waited > 12:
                self.process.kill()
            elif waited > 8:
                self.process.terminate()
            return True
        if not self.ready:
            if self.has_video():
                self.ready = True
                self.started = time.monotonic()
                if self.pill is None:
                    self.show_pill()
            elif elapsed > 6:
                self.process.kill()
                self.process.wait()
                if self.devices:
                    self.launch()
                else:
                    self.finish()
                return False
        elif self.pill:
            seconds = int(elapsed)
            text = f"{seconds // 60:02d}:{seconds % 60:02d}"
            if self.time.get_text() != text:
                self.time.set_text(text)
        return True

    def show_pill(self) -> None:
        # Con otra pantalla libre, el botón va allí y nunca sale en el video.
        other = next((m for m in self.app.monitors if m.name != self.monitor.name), None)
        x, y, inside = pill_position(self.rect, self.monitor.rect, *self.PILL)
        target = self.monitor
        if inside and other:
            target = other
            x, y, _ = pill_position(None, other.rect, *self.PILL)
            inside = False
        if inside:
            self.pill = layer_window(target, "pildora", "RIGHT BOTTOM")
            GtkLayerShell.set_margin(self.pill, GtkLayerShell.Edge.RIGHT, 12)
            GtkLayerShell.set_margin(self.pill, GtkLayerShell.Edge.BOTTOM, 12)
        else:
            self.pill = layer_window(target, "pildora", "LEFT TOP", (x, y))
        self.pill_box = boxed(Gtk.Orientation.HORIZONTAL, "pildora", 8)
        dot = Gtk.Label(label="●")
        dot.get_style_context().add_class("punto")
        self.time = Gtk.Label(label="00:00")
        self.time.get_style_context().add_class("tiempo")
        self.stop_button = button("media-playback-stop-symbolic", "Detener", "También con Impr Pant", self.stop)
        for item in (dot, self.time, self.stop_button):
            self.pill_box.pack_start(item, False, False, 0)
        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add(self.pill_box)
        self.pill.add(events)
        self.pill.show_all()
        if inside:  # Se encoge para estorbar lo mínimo; el ratón la despliega.
            self.pill.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            self.pill.connect("enter-notify-event", lambda *_: self.shrink(False))
            self.pill.connect("leave-notify-event", self.pointer_left)
            GLib.timeout_add(3000, lambda: self.shrink(True))

    def pointer_left(self, _window, event) -> bool:
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.shrink(True)
        return False

    def shrink(self, small: bool) -> bool:
        if self.pill:
            self.stop_button.set_visible(not small)
            set_class(self.pill_box, "mini", small)
            self.pill.resize(1, 1)
        return False

    def stop(self) -> bool:
        if self.stopping:
            return True
        self.stopping = True
        self.stopped = time.monotonic()
        if self.pill:
            self.pill.destroy()
            self.pill = None
        if self.process is None:  # aún en la cuenta atrás: cancelar
            if self.count_timer:
                GLib.source_remove(self.count_timer)
                self.number.destroy()
            self.release()
            self.app.quit()
        elif self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        return True

    def release(self) -> None:
        self.audio.close()
        if self.pill:
            self.pill.destroy()
            self.pill = None
        if self.camera and self.camera.poll() is None:
            self.camera.terminate()

    def finish(self) -> None:
        self.release()
        if self.has_video():
            self.app.done(self.outfile, video=True)
            return
        self.log.seek(0)
        lines = self.log.read().decode("utf-8", "replace").strip().splitlines()
        self.fail("\n".join(lines[-4:]) or "No llegó imagen de la pantalla.")

    def fail(self, reason: str) -> None:
        self.release()
        self.outfile.unlink(missing_ok=True)
        self.app.error("No se pudo grabar", reason)


class App:
    def __init__(self, lock, monitors: list[Monitor], video: bool) -> None:
        self.lock, self.monitors, self.video = lock, monitors, video
        self.options = load_options()
        self.cameras = cameras()
        self.overlays: list[Overlay] = []
        self.recording: Recording | None = None
        self.card = None
        for number in (signal.SIGUSR1, signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, self.on_signal)

    def on_signal(self) -> bool:
        if self.recording:
            self.recording.stop()
        else:
            self.quit()
        return True

    @staticmethod
    def folder(name: str, fallback: str) -> Path:
        path = GLib.get_user_special_dir(getattr(GLib.UserDirectory, f"DIRECTORY_{name}"))
        return Path(path) if path and Path(path) != Path.home() else Path.home() / fallback

    def quit(self) -> None:
        self.close_overlays()
        # Directo desde una señal del sistema, main_quit deja el proceso colgado.
        GLib.idle_add(Gtk.main_quit)

    def close_overlays(self) -> None:
        for overlay in self.overlays:
            overlay.window.destroy()
        self.overlays.clear()

    def show(self, images: dict[str, Path]) -> None:
        clients = hyprctl("clients")
        main = next((m for m in self.monitors if m.focused), self.monitors[0])
        for monitor in self.monitors:
            self.overlays.append(Overlay(self, monitor, images[monitor.name],
                                         visible_windows(clients, monitor), monitor is main))

    def chosen(self, overlay: Overlay, rect: Rect | None) -> None:
        monitor, pixbuf = overlay.monitor, overlay.pixbuf
        self.close_overlays()
        save_options(self.options)
        if self.video:
            if not shutil.which("wf-recorder"):
                self.error("No se pudo grabar", "Falta wf-recorder. Actualiza AidyCOS e inténtalo de nuevo.")
                return
            self.recording = Recording(self, monitor, rect)
        else:
            self.save_photo(monitor, pixbuf, rect)

    def save_photo(self, monitor: Monitor, pixbuf, rect: Rect | None) -> None:
        if rect:
            sx, sy = pixbuf.get_width() / monitor.rect.w, pixbuf.get_height() / monitor.rect.h
            x, y = round(rect.x * sx), round(rect.y * sy)
            pixbuf = pixbuf.new_subpixbuf(x, y, max(1, min(round(rect.w * sx), pixbuf.get_width() - x)),
                                          max(1, min(round(rect.h * sy), pixbuf.get_height() - y)))
        try:
            path = unique_path(self.folder("PICTURES", "Imágenes") / "Capturas", "captura", ".png")
            pixbuf.savev(str(path), "png", [], [])
        except (OSError, GLib.Error) as error:
            self.error("No se pudo guardar la captura", str(error))
            return
        self.done(path, video=False)

    # -- resultado
    def copy(self, path: Path, video: bool) -> bool:
        kind = "text/uri-list" if video else "image/png"
        data = (path.as_uri() + "\r\n").encode() if video else path.read_bytes()
        try:
            return subprocess.run(["wl-copy", "--type", kind], input=data, timeout=5,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def thumbnail(self, path: Path, video: bool):
        try:
            if not video:
                return GdkPixbuf.Pixbuf.new_from_file_at_size(str(path), 260, 150)
            with tempfile.NamedTemporaryFile(suffix=".png") as frame:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-frames:v", "1",
                                "-vf", "scale=520:-2", frame.name], timeout=8, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return GdkPixbuf.Pixbuf.new_from_file_at_size(frame.name, 260, 150)
        except (OSError, GLib.Error, subprocess.TimeoutExpired):
            return None

    def done(self, path: Path, video: bool) -> None:
        copied = self.copy(path, video)
        title = "Video guardado" if video else "Captura guardada"
        title += " y copiado" if copied and video else " y copiada" if copied else ""
        actions = [("document-open-symbolic", "Abrir", lambda: self.open([path.as_uri()]))]
        if not video and shutil.which("aidypaint"):
            actions.append(("document-edit-symbolic", "Editar", lambda: self.spawn(["aidypaint", "ui", str(path)])))
        actions += [("folder-symbolic", "Carpeta", lambda: self.open([path.parent.as_uri()])),
                    ("user-trash-symbolic", "", lambda: self.trash(path))]
        self.show_card(title, path.name, self.thumbnail(path, video), actions, 6)

    def error(self, title: str, detail: str) -> None:
        print(f"{title}: {detail}", file=sys.stderr)
        self.show_card(title, detail, None, [("window-close-symbolic", "Cerrar", self.quit)], 15)

    def show_card(self, title: str, detail: str, picture, actions, seconds: int) -> None:
        # Desde aquí ya se puede hacer otra captura: la nueva cierra esta tarjeta.
        self.recording = None
        CARD_PID.write_text(str(os.getpid()), encoding="utf-8")
        self.lock.close()
        focused = next((m for m in self.monitors if m.focused), self.monitors[0])
        self.card = layer_window(focused, "tarjeta", "RIGHT BOTTOM")
        for edge in (GtkLayerShell.Edge.RIGHT, GtkLayerShell.Edge.BOTTOM):
            GtkLayerShell.set_margin(self.card, edge, 20)
        box = boxed(Gtk.Orientation.VERTICAL, "tarjeta", 8)
        if picture:
            box.pack_start(Gtk.Image.new_from_pixbuf(picture), False, False, 0)
        for text, css in ((title, "titulo"), (detail, "detalle")):
            label = Gtk.Label(label=text, xalign=0)
            label.set_line_wrap(True)
            label.set_max_width_chars(38)
            label.get_style_context().add_class(css)
            box.pack_start(label, False, False, 0)
        row = Gtk.Box(spacing=2)
        for icon, label, action in actions:
            row.pack_start(button(icon, label, "" if label else "Enviar a la papelera",
                                  lambda run=action: (run(), self.quit())), False, False, 0)
        box.pack_start(row, False, False, 0)
        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add(box)
        self.card.add(events)
        self.card.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.hover = False
        self.card.connect("enter-notify-event", lambda *_: setattr(self, "hover", True))
        self.card.connect("leave-notify-event", self.card_left)
        self.remaining = seconds
        GLib.timeout_add(1000, self.tick_card)
        self.card.show_all()

    def card_left(self, _window, event) -> bool:
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.hover = False
        return False

    def tick_card(self) -> bool:
        if not self.hover:
            self.remaining -= 1
        if self.remaining <= 0:
            self.quit()
            return False
        return True

    @staticmethod
    def spawn(command: list[str]) -> None:
        try:
            subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            print(error, file=sys.stderr)

    def open(self, uris: list[str]) -> None:
        self.spawn(["xdg-open", *uris])

    @staticmethod
    def trash(path: Path) -> None:
        try:
            Gio.File.new_for_path(str(path)).trash(None)
        except GLib.Error as error:
            print(error.message, file=sys.stderr)


def freeze(monitors: list[Monitor], folder: Path) -> dict[str, subprocess.Popen]:
    return {m.name: subprocess.Popen(["grim", "-t", "ppm", "-o", m.name, str(folder / f"{m.name}.ppm")])
            for m in monitors}


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "foto"
    if mode not in ("foto", "video", "pantalla"):
        print("Uso: captura.sh [foto|video|pantalla]", file=sys.stderr)
        return 2
    # Hasta que la interfaz esté lista, un segundo aviso no debe matar el proceso.
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    lock = take_lock()
    if lock is None:
        return 0
    if signal_pidfile(CARD_PID, signal.SIGTERM):
        time.sleep(0.15)  # que la tarjeta anterior no salga en la foto
    monitors = parse_monitors(hyprctl("monitors"))
    if not monitors:
        subprocess.run(["notify-send", "Captura de pantalla", "Hyprland no responde."], check=False)
        return 1
    if mode == "pantalla":
        monitors.sort(key=lambda m: not m.focused)
    with tempfile.TemporaryDirectory(prefix="aidycos-captura-", dir=RUNTIME) as folder:
        shots = freeze(monitors, Path(folder))
        load_gui()  # mientras grim trabaja
        app = App(lock, monitors, mode == "video")
        images = {name: Path(folder) / f"{name}.ppm" for name in shots}
        if any(process.wait() for process in shots.values()):
            app.error("No se pudo capturar", "grim no recibió la imagen de la pantalla.")
        elif mode == "pantalla":
            app.save_photo(monitors[0], GdkPixbuf.Pixbuf.new_from_file(str(images[monitors[0].name])), None)
        else:
            app.show(images)
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
