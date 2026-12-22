"""Ventana «Animación» de AidyPaint: simulador de movimiento con varias imágenes.

La lógica (orden, pausas, exportar) está en ``animation.py``; aquí solo va la
ventana GTK. La ventana principal (``host``) ofrece tres cosas:

* ``animation_canvas_surface()`` → copia del dibujo actual del lienzo.
* ``animation_open_in_canvas(surface, name)`` → pone un fotograma en el lienzo.
* ``set_canvas_onion(surface | None)`` → papel cebolla sobre el lienzo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .animation import (  # noqa: E402
    FPS_MAX,
    FPS_MIN,
    HOLD_MAX,
    MODES,
    AnimationModel,
    Frame,
    clone_surface,
    fit_size,
    gif_supported,
    load_gif_frames,
    natural_key,
    split_sheet,
)

ANIM_IMAGE_PATTERNS = ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.gif", "*.webp")
ANIM_IMAGE_SUFFIXES = {p[1:] for p in ANIM_IMAGE_PATTERNS}
THUMB_W = 96
THUMB_H = 72

_css_installed = False


class AnimationHost(Protocol):
    def animation_canvas_surface(self) -> cairo.ImageSurface: ...

    def animation_open_in_canvas(self, surface: cairo.ImageSurface, name: str) -> bool: ...

    def set_canvas_onion(self, surface: cairo.ImageSurface | None) -> None: ...


def _install_css() -> None:
    global _css_installed
    if _css_installed:
        return
    css = Gtk.CssProvider()
    css.load_from_data(
        b"""
        .anim-stage { background: #9AA7AD; }
        .anim-bar { background: #ECEFF1; padding: 6px 10px; border-top: 1px solid rgba(16,32,39,0.12); }
        .anim-strip { background: #DDE3E6; }
        button.anim-thumb { transition: none; padding: 3px; border-radius: 8px; border: 2px solid transparent; background: #ffffff; }
        button.anim-thumb.active { border-color: #FFC90E; background: #FFF8E1; }
        .anim-thumb-label { font-size: 11px; }
        .anim-counter { font-weight: 800; color: #0B3D4A; }
        .anim-hint { color: #4a5a62; }
        button.anim-play { font-weight: 800; min-width: 92px; }
        """
    )
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    _css_installed = True


def surface_from_pixbuf_fast(pixbuf: GdkPixbuf.Pixbuf) -> cairo.ImageSurface:
    """Pixbuf → superficie cairo usando GDK (en C, sin bucles de Python)."""
    width, height = fit_size(pixbuf.get_width(), pixbuf.get_height())
    if (width, height) != (pixbuf.get_width(), pixbuf.get_height()):
        pixbuf = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    Gdk.cairo_set_source_pixbuf(ctx, pixbuf, 0, 0)
    ctx.set_operator(cairo.OPERATOR_SOURCE)
    ctx.paint()
    surface.flush()
    return surface


def _soft_button(label: str, tip: str, handler) -> Gtk.Button:
    button = Gtk.Button(label=label)
    button.get_style_context().add_class("paint-soft")
    button.set_tooltip_text(tip)
    button.connect("clicked", lambda *_: handler())
    return button


class AnimatorWindow(Gtk.Window):
    def __init__(self, host: AnimationHost, parent: Gtk.Window | None = None) -> None:
        super().__init__(title="AidyPaint — Animación")
        _install_css()
        self.host = host
        self.model = AnimationModel()
        self.model.changed_callbacks.append(self._on_model_changed)
        self.set_default_size(900, 640)
        self.get_style_context().add_class("aidypaint")
        if parent is not None:
            self.set_transient_for(parent)
            self.set_icon_name(parent.get_icon_name() or "aidypaint")
        self._timer: int | None = None
        self._position = 0
        self._thumb_buttons: list[Gtk.Button] = []
        # Fotograma que está ahora en el lienzo (por identidad, no por índice:
        # el índice cambia al reordenar).
        self._editing: Frame | None = None
        self._last_dir: Path | None = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)
        root.pack_start(self._build_stage(), True, True, 0)
        root.pack_start(self._build_transport(), False, False, 0)
        root.pack_start(self._build_strip(), False, False, 0)
        root.pack_start(self._build_frame_actions(), False, False, 0)
        root.pack_start(self._build_add_actions(), False, False, 0)

        self.connect("delete-event", self._on_delete)
        self.connect("key-press-event", self._on_key)
        self._setup_drop()
        self._on_model_changed()

    # ── construcción ─────────────────────────────────────────────────────

    def _build_stage(self) -> Gtk.Widget:
        overlay = Gtk.Overlay()
        self.stage = Gtk.DrawingArea()
        self.stage.get_style_context().add_class("anim-stage")
        self.stage.set_size_request(320, 240)
        self.stage.connect("draw", self._draw_stage)
        overlay.add(self.stage)
        self.empty_label = Gtk.Label()
        self.empty_label.set_markup(
            "<span size='large'><b>🎞️ Simulador de animación</b></span>\n\n"
            "Arrastra aquí varias imágenes, o usa «➕ Añadir imágenes…».\n"
            "Para crear una: dibuja en el lienzo y pulsa «🖌️ Añadir el lienzo».\n"
            "Cambia un poco el dibujo y vuelve a añadirlo: ¡así se mueve!"
        )
        self.empty_label.set_justify(Gtk.Justification.CENTER)
        self.empty_label.set_halign(Gtk.Align.CENTER)
        self.empty_label.set_valign(Gtk.Align.CENTER)
        overlay.add_overlay(self.empty_label)
        overlay.set_overlay_pass_through(self.empty_label, True)
        return overlay

    def _build_transport(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.get_style_context().add_class("anim-bar")
        bar.pack_start(_soft_button("⏮", "Primer fotograma (Inicio)", lambda: self._goto(0)), False, False, 0)
        bar.pack_start(_soft_button("◀", "Fotograma anterior (←)", lambda: self._step(-1)), False, False, 0)
        self.play_button = Gtk.Button(label="▶ Reproducir")
        self.play_button.get_style_context().add_class("paint-soft")
        self.play_button.get_style_context().add_class("anim-play")
        self.play_button.set_tooltip_text("Reproducir / pausar (barra espaciadora)")
        self.play_button.connect("clicked", lambda *_: self.toggle_play())
        bar.pack_start(self.play_button, False, False, 0)
        bar.pack_start(_soft_button("▶", "Fotograma siguiente (→)", lambda: self._step(1)), False, False, 0)
        bar.pack_start(_soft_button("⏭", "Último fotograma (Fin)", lambda: self._goto(len(self.model) - 1)), False, False, 0)

        self.counter = Gtk.Label(label="0 / 0")
        self.counter.get_style_context().add_class("anim-counter")
        self.counter.set_width_chars(8)
        bar.pack_start(self.counter, False, False, 6)

        bar.pack_start(Gtk.Label(label="Velocidad"), False, False, 0)
        self.fps_spin = Gtk.SpinButton.new_with_range(FPS_MIN, FPS_MAX, 1)
        self.fps_spin.set_value(self.model.fps)
        self.fps_spin.set_tooltip_text("Fotogramas por segundo: más alto = más rápido")
        self.fps_spin.connect("value-changed", self._on_fps_changed)
        bar.pack_start(self.fps_spin, False, False, 0)
        bar.pack_start(Gtk.Label(label="fps"), False, False, 0)

        self.mode_combo = Gtk.ComboBoxText()
        for key, label in MODES:
            self.mode_combo.append(key, label)
        self.mode_combo.set_active_id(self.model.mode)
        self.mode_combo.connect("changed", self._on_mode_changed)
        bar.pack_start(self.mode_combo, False, False, 0)

        self.onion_check = Gtk.CheckButton(label="🧅 Papel cebolla")
        self.onion_check.set_tooltip_text(
            "Muestra el fotograma anterior transparente, aquí y en el lienzo, para dibujar el siguiente paso"
        )
        self.onion_check.connect("toggled", self._on_onion_toggled)
        bar.pack_start(self.onion_check, False, False, 0)

        self.duration_label = Gtk.Label(label="")
        self.duration_label.get_style_context().add_class("anim-hint")
        bar.pack_end(self.duration_label, False, False, 0)
        return bar

    def _build_strip(self) -> Gtk.Widget:
        self.strip_scroll = Gtk.ScrolledWindow()
        self.strip_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.strip_scroll.get_style_context().add_class("anim-strip")
        self.strip_scroll.set_size_request(-1, THUMB_H + 46)
        self.strip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.strip_box.set_border_width(6)
        self.strip_scroll.add(self.strip_box)
        return self.strip_scroll

    def _build_frame_actions(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.get_style_context().add_class("anim-bar")
        title = Gtk.Label()
        title.set_markup("<b>Este fotograma:</b>")
        bar.pack_start(title, False, False, 0)
        self.frame_buttons: list[Gtk.Widget] = []

        def add(button: Gtk.Widget) -> None:
            self.frame_buttons.append(button)
            bar.pack_start(button, False, False, 0)

        add(_soft_button("✏️ Editar en el lienzo", "Lleva este fotograma al lienzo para dibujarlo", self._edit_in_canvas))
        self.save_back_button = _soft_button(
            "⬅️ Guardar del lienzo",
            "Reemplaza el fotograma que estás editando con lo que hay en el lienzo",
            self._save_from_canvas,
        )
        add(self.save_back_button)
        add(_soft_button("⧉ Duplicar", "Copia este fotograma justo después", lambda: self.model.duplicate()))
        add(_soft_button("◀ Mover", "Mueve el fotograma a la izquierda", lambda: self.model.move(-1)))
        add(_soft_button("Mover ▶", "Mueve el fotograma a la derecha", lambda: self.model.move(1)))
        add(_soft_button("🗑 Quitar", "Quita este fotograma (Supr)", lambda: self.model.remove()))

        bar.pack_start(Gtk.Label(label="Pausa ×"), False, False, 4)
        self.hold_spin = Gtk.SpinButton.new_with_range(1, HOLD_MAX, 1)
        self.hold_spin.set_tooltip_text("Cuántos tics se queda este fotograma (para hacer pausas)")
        self.hold_spin.connect("value-changed", self._on_hold_changed)
        self.frame_buttons.append(self.hold_spin)
        bar.pack_start(self.hold_spin, False, False, 0)
        return bar

    def _build_add_actions(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.get_style_context().add_class("anim-bar")
        title = Gtk.Label()
        title.set_markup("<b>Añadir:</b>")
        bar.pack_start(title, False, False, 0)
        bar.pack_start(
            _soft_button("🖌️ Añadir el lienzo", "Añade el dibujo actual del lienzo como fotograma nuevo", self.add_from_canvas),
            False,
            False,
            0,
        )
        bar.pack_start(_soft_button("➕ Añadir imágenes…", "Elige una o varias imágenes (o un GIF)", self._add_images_dialog), False, False, 0)
        bar.pack_start(_soft_button("📁 Carpeta…", "Todas las imágenes de una carpeta, en orden de nombre", self._add_folder_dialog), False, False, 0)
        bar.pack_start(_soft_button("🧩 Tira de sprites…", "Corta una imagen con varios dibujos en filas y columnas", self._add_sheet_dialog), False, False, 0)

        clear = _soft_button("Vaciar", "Quita todos los fotogramas", self._clear_all)
        bar.pack_end(clear, False, False, 0)
        export = Gtk.MenuButton(label="💾 Exportar ▾")
        export.get_style_context().add_class("paint-soft")
        menu = Gtk.Menu()
        for label, handler in (
            ("Imágenes PNG numeradas…", self._export_pngs),
            ("Hoja de sprites PNG…", self._export_sheet),
            ("GIF animado…", self._export_gif),
        ):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _i, cb=handler: cb())
            if handler == self._export_gif and not gif_supported():
                item.set_sensitive(False)
                item.set_tooltip_text("Necesita el paquete python3-pil")
            menu.append(item)
        menu.show_all()
        export.set_popup(menu)
        self.export_button = export
        bar.pack_end(export, False, False, 0)
        return bar

    # ── arrastrar y soltar ───────────────────────────────────────────────

    def _setup_drop(self) -> None:
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect("drag-data-received", self._on_drop)

    def _on_drop(self, _w, _ctx, _x, _y, data: Gtk.SelectionData, _info, _time) -> None:
        paths: list[Path] = []
        for uri in data.get_uris() or []:
            filename, _host = GLib.filename_from_uri(uri)
            path = Path(filename)
            if path.is_dir():
                paths.extend(self._images_in(path))
            else:
                paths.append(path)
        self.add_paths(paths)

    # ── estado y dibujo ──────────────────────────────────────────────────

    def _on_model_changed(self) -> None:
        self._rebuild_strip()
        self._refresh()
        self._update_canvas_onion()

    def _refresh(self) -> None:
        count = len(self.model)
        has = count > 0
        self.empty_label.set_visible(not has)
        self.counter.set_text(f"{self.model.current + 1 if has else 0} / {count}")
        for widget in self.frame_buttons:
            widget.set_sensitive(has)
        self.play_button.set_sensitive(count > 1)
        self.export_button.set_sensitive(has)
        self.save_back_button.set_sensitive(self._editing_index() is not None)
        if has:
            frame = self.model.frames[self.model.current]
            self.hold_spin.handler_block_by_func(self._on_hold_changed)
            self.hold_spin.set_value(frame.hold)
            self.hold_spin.handler_unblock_by_func(self._on_hold_changed)
            w, h = self.model.size()
            self.duration_label.set_text(f"{w} × {h} px · {self.model.duration_seconds():.1f} s")
        else:
            self.duration_label.set_text("")
        for i, button in enumerate(self._thumb_buttons):
            ctx = button.get_style_context()
            if i == self.model.current:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")
        self.stage.queue_draw()

    def _rebuild_strip(self) -> None:
        for child in self.strip_box.get_children():
            self.strip_box.remove(child)
            child.destroy()
        self._thumb_buttons = []
        for i, frame in enumerate(self.model.frames):
            button = Gtk.Button()
            button.get_style_context().add_class("anim-thumb")
            button.set_tooltip_text(frame.name)
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            thumb = Gtk.DrawingArea()
            thumb.set_size_request(THUMB_W, THUMB_H)
            thumb.connect("draw", self._draw_thumb, i)
            column.pack_start(thumb, False, False, 0)
            text = f"{i + 1}" + (f"  ⏸×{frame.hold}" if frame.hold > 1 else "")
            if frame is self._editing:
                text += "  ✏️"
            label = Gtk.Label(label=text)
            label.get_style_context().add_class("anim-thumb-label")
            column.pack_start(label, False, False, 0)
            button.add(column)
            button.connect("clicked", lambda _b, idx=i: self._on_thumb_clicked(idx))
            self.strip_box.pack_start(button, False, False, 0)
            self._thumb_buttons.append(button)
        self.strip_box.show_all()

    def _draw_thumb(self, widget: Gtk.DrawingArea, ctx: cairo.Context, index: int) -> bool:
        if index < len(self.model):
            self.model.render(ctx, widget.get_allocated_width(), widget.get_allocated_height(), index, onion=False)
        return False

    def _draw_stage(self, widget: Gtk.DrawingArea, ctx: cairo.Context) -> bool:
        pad = 16
        w = widget.get_allocated_width() - pad * 2
        h = widget.get_allocated_height() - pad * 2
        if w <= 0 or h <= 0 or not len(self.model):
            return False
        ctx.translate(pad, pad)
        onion = self.model.onion and self._timer is None
        self.model.render(ctx, w, h, onion=onion)
        return False

    def _scroll_thumb_into_view(self) -> None:
        if not self._thumb_buttons:
            return
        button = self._thumb_buttons[self.model.current]
        alloc = button.get_allocation()
        adj = self.strip_scroll.get_hadjustment()
        if alloc.x < adj.get_value():
            adj.set_value(alloc.x)
        elif alloc.x + alloc.width > adj.get_value() + adj.get_page_size():
            adj.set_value(alloc.x + alloc.width - adj.get_page_size())

    # ── reproducción ─────────────────────────────────────────────────────

    @property
    def playing(self) -> bool:
        return self._timer is not None

    def toggle_play(self) -> None:
        if self.playing:
            self.stop()
        else:
            self.play()

    def play(self) -> None:
        if len(self.model) < 2:
            return
        self._position = self.model.position_of(self.model.current)
        self._start_timer()
        self.play_button.set_label("⏸ Pausa")

    def stop(self) -> None:
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        self.play_button.set_label("▶ Reproducir")
        self._refresh()

    def _start_timer(self) -> None:
        if self._timer is not None:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(max(1, round(1000 / self.model.fps)), self._tick)

    def _tick(self) -> bool:
        nxt = self.model.step_position(self._position)
        if nxt is None:
            self._timer = None
            self.stop()
            return False
        self._position = nxt
        order = self.model.playback_order()
        # Sin notify(): no reconstruye la tira en cada tic, solo resalta.
        self.model.current = order[nxt]
        self._refresh()
        self._scroll_thumb_into_view()
        return True

    def _step(self, delta: int) -> None:
        if not len(self.model):
            return
        self.stop()
        self.model.select((self.model.current + delta) % len(self.model))
        self._scroll_thumb_into_view()

    def _goto(self, index: int) -> None:
        if not len(self.model):
            return
        self.stop()
        self.model.select(index)
        self._scroll_thumb_into_view()

    def _on_thumb_clicked(self, index: int) -> None:
        self.stop()
        self.model.select(index)

    def _on_fps_changed(self, spin: Gtk.SpinButton) -> None:
        self.model.set_fps(spin.get_value_as_int())
        if self.playing:
            self._start_timer()
        self._refresh()

    def _on_mode_changed(self, combo: Gtk.ComboBoxText) -> None:
        self.model.mode = combo.get_active_id() or self.model.mode
        self._position = 0
        self._refresh()

    def _on_onion_toggled(self, check: Gtk.CheckButton) -> None:
        self.model.onion = check.get_active()
        self._update_canvas_onion()
        self._refresh()

    def _on_hold_changed(self, spin: Gtk.SpinButton) -> None:
        self.model.set_hold(spin.get_value_as_int())

    # ── lienzo ───────────────────────────────────────────────────────────

    def _editing_index(self) -> int | None:
        if self._editing is None:
            return None
        for i, frame in enumerate(self.model.frames):
            if frame is self._editing:
                return i
        return None

    def _update_canvas_onion(self) -> None:
        """En el lienzo se ve, transparente, el fotograma anterior al que editas."""
        onion: cairo.ImageSurface | None = None
        if self.model.onion and len(self.model):
            idx = self._editing_index()
            if idx is None:
                # Dibujando uno nuevo: el último añadido es «el anterior».
                onion = self.model.frames[-1].surface
            elif idx > 0:
                onion = self.model.frames[idx - 1].surface
        self.host.set_canvas_onion(onion)

    def add_from_canvas(self) -> None:
        self.stop()
        surface = self.host.animation_canvas_surface()
        self._editing = None
        self.model.add(surface, f"Dibujo {len(self.model) + 1}")
        self._scroll_thumb_into_view()

    def _edit_in_canvas(self) -> None:
        if not len(self.model):
            return
        self.stop()
        frame = self.model.frames[self.model.current]
        if not self.host.animation_open_in_canvas(clone_surface(frame.surface), frame.name):
            return
        self._editing = frame
        self._on_model_changed()

    def _save_from_canvas(self) -> None:
        idx = self._editing_index()
        if idx is None:
            return
        self.model.replace(self.host.animation_canvas_surface(), idx)
        self.model.select(idx)

    def _clear_all(self) -> None:
        if not len(self.model):
            return
        if not self._ask(f"¿Quitar los {len(self.model)} fotogramas?", "Vaciar"):
            return
        self.stop()
        self._editing = None
        self.model.clear()

    # ── importar ─────────────────────────────────────────────────────────

    def _images_in(self, folder: Path) -> list[Path]:
        files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ANIM_IMAGE_SUFFIXES]
        return sorted(files, key=lambda p: natural_key(p.name))

    def _load_surface(self, path: Path) -> cairo.ImageSurface:
        return surface_from_pixbuf_fast(GdkPixbuf.Pixbuf.new_from_file(str(path)))

    def add_paths(self, paths: list[Path]) -> None:
        """Añade imágenes en el orden dado; un GIF animado se abre en fotogramas."""
        if not paths:
            return
        self.stop()
        items: list[tuple[cairo.ImageSurface, str]] = []
        holds: list[int] = []
        errors: list[str] = []
        suggested_fps: int | None = None
        for n, path in enumerate(paths):
            try:
                if path.suffix.lower() == ".gif" and gif_supported():
                    gif_frames, fps = load_gif_frames(path)
                    if len(gif_frames) > 1 and fps:
                        suggested_fps = suggested_fps or fps
                        for k, (surface, ms) in enumerate(gif_frames):
                            items.append((surface, f"{path.stem} {k + 1}"))
                            holds.append(max(1, round(ms * fps / 1000)))
                        continue
                items.append((self._load_surface(path), path.stem))
                holds.append(1)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{path.name}: {exc}")
            # Con muchas imágenes, que la ventana no se congele.
            if n % 4 == 3:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
        if items:
            start = len(self.model)
            self.model.frames.extend(Frame(s, name) for s, name in items)
            for frame, hold in zip(self.model.frames[start:], holds):
                frame.hold = min(HOLD_MAX, hold)
            if suggested_fps and start == 0:
                self.model.set_fps(suggested_fps)
                self.fps_spin.set_value(self.model.fps)
            self.model.current = start
            self.model.notify()
            self._last_dir = paths[0].parent
        if errors:
            self._error("No se pudieron abrir:\n" + "\n".join(errors[:8]))

    def _start_dir(self) -> str:
        if self._last_dir and self._last_dir.is_dir():
            return str(self._last_dir)
        for candidate in (Path.home() / "Imágenes", Path.home() / "Pictures", Path.home()):
            if candidate.is_dir():
                return str(candidate)
        return str(Path.home())

    def _image_filter(self) -> Gtk.FileFilter:
        filt = Gtk.FileFilter()
        filt.set_name("Imágenes")
        for pattern in ANIM_IMAGE_PATTERNS:
            filt.add_pattern(pattern)
            filt.add_pattern(pattern.upper())
        return filt

    def _chooser(self, title: str, action: Gtk.FileChooserAction, ok: str) -> Gtk.FileChooserDialog:
        dialog = Gtk.FileChooserDialog(title=title, transient_for=self, action=action)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, ok, Gtk.ResponseType.ACCEPT)
        dialog.set_current_folder(self._start_dir())
        return dialog

    def _add_images_dialog(self) -> None:
        dialog = self._chooser("Añadir imágenes a la animación", Gtk.FileChooserAction.OPEN, "Añadir")
        dialog.set_select_multiple(True)
        dialog.add_filter(self._image_filter())
        response = dialog.run()
        files = [Path(f) for f in dialog.get_filenames()] if response == Gtk.ResponseType.ACCEPT else []
        dialog.destroy()
        files.sort(key=lambda p: natural_key(p.name))
        self.add_paths(files)

    def _add_folder_dialog(self) -> None:
        dialog = self._chooser("Carpeta con los fotogramas", Gtk.FileChooserAction.SELECT_FOLDER, "Abrir")
        response = dialog.run()
        folder = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if not folder:
            return
        files = self._images_in(Path(folder))
        if not files:
            self._error("Esa carpeta no tiene imágenes PNG, JPG, BMP, GIF o WEBP.")
            return
        self.add_paths(files)

    def _add_sheet_dialog(self) -> None:
        dialog = self._chooser("Tira u hoja de sprites", Gtk.FileChooserAction.OPEN, "Abrir")
        dialog.add_filter(self._image_filter())
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if not path:
            return
        try:
            # Sin reducir: hay que cortar en la medida original.
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo abrir: {exc}")
            return
        width, height = pixbuf.get_width(), pixbuf.get_height()
        guess_cols = max(1, round(width / height)) if width >= height else 1
        guess_rows = max(1, round(height / width)) if height > width else 1
        grid = self._ask_grid(width, height, guess_cols, guess_rows)
        if grid is None:
            return
        cols, rows = grid
        sheet = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        ctx = cairo.Context(sheet)
        Gdk.cairo_set_source_pixbuf(ctx, pixbuf, 0, 0)
        ctx.paint()
        sheet.flush()
        cells = split_sheet(sheet, cols, rows)
        stem = Path(path).stem
        self.stop()
        self.model.add_many([(cell, f"{stem} {i + 1}") for i, cell in enumerate(cells)])
        self._last_dir = Path(path).parent

    def _ask_grid(self, width: int, height: int, cols: int, rows: int) -> tuple[int, int] | None:
        dialog = Gtk.Dialog(title="Cortar en fotogramas", transient_for=self, modal=True)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Cortar", Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        box.pack_start(Gtk.Label(label=f"La imagen mide {width} × {height} px. ¿En cuántas partes la corto?", xalign=0), False, False, 0)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        cols_spin = Gtk.SpinButton.new_with_range(1, 64, 1)
        cols_spin.set_value(cols)
        rows_spin = Gtk.SpinButton.new_with_range(1, 64, 1)
        rows_spin.set_value(rows)
        info = Gtk.Label(xalign=0)
        info.get_style_context().add_class("anim-hint")

        def update(*_args) -> None:
            c, r = cols_spin.get_value_as_int(), rows_spin.get_value_as_int()
            info.set_text(f"{c * r} fotogramas de {width // c} × {height // r} px")

        cols_spin.connect("value-changed", update)
        rows_spin.connect("value-changed", update)
        grid.attach(Gtk.Label(label="Columnas", xalign=0), 0, 0, 1, 1)
        grid.attach(cols_spin, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Filas", xalign=0), 0, 1, 1, 1)
        grid.attach(rows_spin, 1, 1, 1, 1)
        box.pack_start(grid, False, False, 0)
        box.pack_start(info, False, False, 0)
        update()
        dialog.show_all()
        response = dialog.run()
        result = (cols_spin.get_value_as_int(), rows_spin.get_value_as_int())
        dialog.destroy()
        return result if response == Gtk.ResponseType.OK else None

    # ── exportar ─────────────────────────────────────────────────────────

    def _save_path(self, title: str, name: str) -> Path | None:
        dialog = self._chooser(title, Gtk.FileChooserAction.SAVE, "Guardar")
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name(name)
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        return Path(path) if path else None

    def _export_pngs(self) -> None:
        dialog = self._chooser("Carpeta donde guardar los fotogramas", Gtk.FileChooserAction.SELECT_FOLDER, "Guardar aquí")
        response = dialog.run()
        folder = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if not folder:
            return
        try:
            written = self.model.export_png_sequence(Path(folder))
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo guardar: {exc}")
            return
        self._info(f"Se guardaron {len(written)} imágenes en\n{folder}")

    def _export_sheet(self) -> None:
        path = self._save_path("Guardar hoja de sprites", "animacion-sprites.png")
        if path is None:
            return
        if path.suffix.lower() != ".png":
            path = path.with_suffix(".png")
        try:
            cols, rows = self.model.export_spritesheet(path)
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo guardar: {exc}")
            return
        w, h = self.model.size()
        self._info(f"Hoja guardada: {cols} columnas × {rows} filas, cada fotograma de {w} × {h} px.")

    def _export_gif(self) -> None:
        path = self._save_path("Guardar GIF animado", "animacion.gif")
        if path is None:
            return
        if path.suffix.lower() != ".gif":
            path = path.with_suffix(".gif")
        try:
            self.model.export_gif(path)
        except Exception as exc:  # noqa: BLE001
            self._error(f"No se pudo guardar el GIF: {exc}")
            return
        self._info(f"GIF guardado:\n{path}")

    # ── ventana ──────────────────────────────────────────────────────────

    def _ask(self, text: str, ok: str) -> bool:
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE, text=text
        )
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, ok, Gtk.ResponseType.ACCEPT)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.ACCEPT

    def _message(self, kind: Gtk.MessageType, text: str) -> None:
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind, buttons=Gtk.ButtonsType.OK, text=text)
        dialog.run()
        dialog.destroy()

    def _error(self, text: str) -> None:
        self._message(Gtk.MessageType.ERROR, text)

    def _info(self, text: str) -> None:
        self._message(Gtk.MessageType.INFO, text)

    def _on_delete(self, *_args) -> bool:
        # Se oculta, no se destruye: los fotogramas siguen ahí al volver.
        self.stop()
        self.host.set_canvas_onion(None)
        self.hide()
        return True

    def present_animator(self) -> None:
        self.show_all()
        self._refresh()
        self._update_canvas_onion()
        self.present()

    def _on_key(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if isinstance(self.get_focus(), (Gtk.SpinButton, Gtk.Entry)):
            return False
        key = (Gdk.keyval_name(event.keyval) or "").lower()
        if key == "space":
            self.toggle_play()
            return True
        if key == "left":
            self._step(-1)
            return True
        if key == "right":
            self._step(1)
            return True
        if key == "home":
            self._goto(0)
            return True
        if key == "end":
            self._goto(len(self.model) - 1)
            return True
        if key in {"delete", "kp_delete"}:
            self.model.remove()
            return True
        return False
