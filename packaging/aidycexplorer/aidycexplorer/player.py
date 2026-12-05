"""Built-in audio and video player for AidyCExplorer (GStreamer playbin)."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .branding import apply_branding  # noqa: E402
from .fs import format_clock, media_kind, media_playlist  # noqa: E402

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # noqa: E402

    Gst.init(None)
except (ImportError, ValueError):  # GStreamer bindings not installed
    Gst = None

SEEK_STEP = 5  # seconds for the arrow keys


def available() -> bool:
    """True when GStreamer can play here; otherwise the system app is used."""
    return Gst is not None and Gst.ElementFactory.find("playbin") is not None


class MediaPlayer(Gtk.Window):
    def __init__(self, path: Path, *, show_hidden: bool = False) -> None:
        super().__init__(title="AidyCExplorer — Reproductor")
        self.set_default_size(820, 520)
        self.get_style_context().add_class("aidycexplorer")
        apply_branding(self)

        self.playlist: list[Path] = []
        self.index = 0
        self.duration: float | None = None
        self.playing = False
        self._fullscreen = False
        self._volume_pending = False

        self.playbin = Gst.ElementFactory.make("playbin", "aidyc-player")
        video_widget: Gtk.Widget | None = None
        sink = Gst.ElementFactory.make("gtksink", None)
        if sink is not None:
            self.playbin.set_property("video-sink", sink)
            video_widget = sink.get_property("widget")
        bus = self.playbin.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus_message)

        # Video area, or a cover / note icon for audio.
        self.stage = Gtk.Stack()
        self.stage.set_hexpand(True)
        self.stage.set_vexpand(True)
        if video_widget is not None:
            frame = Gtk.EventBox()
            frame.add(video_widget)
            frame.connect("button-press-event", self._on_video_click)
            self.stage.add_named(frame, "video")
        self.cover = Gtk.Image.new_from_icon_name("audio-x-generic", Gtk.IconSize.DIALOG)
        self.cover.set_pixel_size(160)
        self.audio_title = Gtk.Label()
        self.audio_title.set_line_wrap(True)
        self.audio_title.set_justify(Gtk.Justification.CENTER)
        audio_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        audio_box.set_valign(Gtk.Align.CENTER)
        audio_box.pack_start(self.cover, False, False, 0)
        audio_box.pack_start(self.audio_title, False, False, 0)
        self.stage.add_named(audio_box, "audio")

        self.play_button = self._button("media-playback-pause-symbolic", "Pausa (Espacio)", self.toggle)
        self.prev_button = self._button("media-skip-backward-symbolic", "Anterior (P)", self.previous)
        self.next_button = self._button("media-skip-forward-symbolic", "Siguiente (N)", self.next)
        self.full_button = self._button("view-fullscreen-symbolic", "Pantalla completa (F)", self.toggle_fullscreen)

        self.seek = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.seek.set_draw_value(False)
        self.seek.set_hexpand(True)
        self.seek.connect("change-value", self._on_seek)
        self.time_label = Gtk.Label(label="0:00 / --:--")

        self.volume = Gtk.VolumeButton()
        self.volume.set_value(1.0)
        self.volume.connect("value-changed", lambda *_a: self._apply_volume())

        self.controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.controls.set_border_width(8)
        self.controls.get_style_context().add_class("explorer-toolbar")
        for widget in (self.prev_button, self.play_button, self.next_button):
            self.controls.pack_start(widget, False, False, 0)
        self.controls.pack_start(self.seek, True, True, 0)
        self.controls.pack_start(self.time_label, False, False, 0)
        self.controls.pack_start(self.volume, False, False, 0)
        self.controls.pack_start(self.full_button, False, False, 0)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.pack_start(self.stage, True, True, 0)
        root.pack_start(self.controls, False, False, 0)
        self.add(root)

        self.connect("key-press-event", self._on_key)
        self.connect("destroy", self._on_destroy)
        self._timer = GLib.timeout_add(250, self._tick)
        self.show_all()
        self.open(path, show_hidden=show_hidden)

    def _button(self, icon: str, tooltip: str, handler) -> Gtk.Button:
        button = Gtk.Button()
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        button.set_tooltip_text(tooltip)
        button.get_style_context().add_class("explorer-btn")
        button.connect("clicked", lambda *_a: handler())
        return button

    # --- Playback ------------------------------------------------------------

    def open(self, path: Path, *, show_hidden: bool = False) -> None:
        self.playlist, self.index = media_playlist(Path(path), show_hidden=show_hidden)
        self._load()

    def _load(self) -> None:
        path = self.playlist[self.index]
        self.playbin.set_state(Gst.State.NULL)
        self.duration = None
        self.seek.set_range(0, 1)
        self.seek.set_value(0)
        self.cover.set_from_icon_name("audio-x-generic", Gtk.IconSize.DIALOG)
        self.cover.set_pixel_size(160)
        self.audio_title.set_markup(f"<big><b>{GLib.markup_escape_text(path.stem)}</b></big>")
        is_video = media_kind(path) == "video" and self.stage.get_child_by_name("video") is not None
        self.stage.set_visible_child_name("video" if is_video else "audio")
        self.full_button.set_visible(is_video)
        self.set_title(f"{path.name} — AidyCExplorer")
        self.prev_button.set_sensitive(self.index > 0)
        self.next_button.set_sensitive(self.index < len(self.playlist) - 1)
        self.playbin.set_property("uri", path.as_uri())
        self._volume_pending = True
        self.play()

    def play(self) -> None:
        self.playbin.set_state(Gst.State.PLAYING)
        self._set_playing(True)

    def pause(self) -> None:
        self.playbin.set_state(Gst.State.PAUSED)
        self._set_playing(False)

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        else:
            self.play()

    def _set_playing(self, playing: bool) -> None:
        self.playing = playing
        icon = "media-playback-pause-symbolic" if playing else "media-playback-start-symbolic"
        self.play_button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        self.play_button.set_tooltip_text("Pausa (Espacio)" if playing else "Reproducir (Espacio)")

    def next(self) -> None:
        if self.index < len(self.playlist) - 1:
            self.index += 1
            self._load()

    def previous(self) -> None:
        # Like most players: past the first seconds, go back to the start.
        if self._position() > 3 or self.index == 0:
            self._seek_to(0)
            return
        self.index -= 1
        self._load()

    def _position(self) -> float:
        ok, position = self.playbin.query_position(Gst.Format.TIME)
        return position / Gst.SECOND if ok else 0.0

    def _seek_to(self, seconds: float) -> None:
        seconds = max(0.0, seconds)
        if self.duration:
            seconds = min(seconds, self.duration)
        self.playbin.seek_simple(
            Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
            int(seconds * Gst.SECOND),
        )

    def _on_seek(self, _scale, _scroll, value: float) -> bool:
        self._seek_to(value)
        return False

    def _tick(self) -> bool:
        if self.duration is None:
            ok, duration = self.playbin.query_duration(Gst.Format.TIME)
            if ok and duration > 0:
                self.duration = duration / Gst.SECOND
                self.seek.set_range(0, self.duration)
        position = self._position()
        if self.duration:
            self.seek.set_value(min(position, self.duration))
        self.time_label.set_text(f"{format_clock(position)} / {format_clock(self.duration)}")
        return GLib.SOURCE_CONTINUE

    def _on_bus_message(self, _bus, message) -> None:
        kind = message.type
        if kind == Gst.MessageType.EOS:
            if self.index < len(self.playlist) - 1:
                self.next()
            else:
                self.pause()
                self._seek_to(0)
        elif kind == Gst.MessageType.ERROR:
            error, _debug = message.parse_error()
            self.pause()
            self._show_error(error.message)
        elif kind == Gst.MessageType.STATE_CHANGED and message.src == self.playbin:
            _old, new, _pending = message.parse_state_changed()
            if new == Gst.State.PLAYING and self._volume_pending:
                # PipeWire/PulseAudio restore the last volume they saved for
                # "AidyCExplorer", which can be 0 (silent). Our slider wins;
                # apply it again shortly after, once the restore has landed.
                self._volume_pending = False
                self._apply_volume()
                GLib.timeout_add(400, self._apply_volume)
        elif kind == Gst.MessageType.TAG:
            self._maybe_cover(message.parse_tag())

    def _apply_volume(self) -> bool:
        self.playbin.set_property("mute", False)
        self.playbin.set_property("volume", self.volume.get_value())
        return GLib.SOURCE_REMOVE

    def _maybe_cover(self, tags) -> None:
        for name in ("image", "preview-image"):
            ok, sample = tags.get_sample(name)
            if not ok or sample is None:
                continue
            buffer = sample.get_buffer()
            ok, info = buffer.map(Gst.MapFlags.READ)
            if not ok:
                continue
            try:
                loader = GdkPixbuf.PixbufLoader()
                loader.write(bytes(info.data))
                loader.close()
                pixbuf = loader.get_pixbuf()
            except GLib.Error:
                pixbuf = None
            finally:
                buffer.unmap(info)
            if pixbuf is not None:
                scale = 240 / max(pixbuf.get_width(), pixbuf.get_height(), 1)
                pixbuf = pixbuf.scale_simple(
                    max(1, int(pixbuf.get_width() * scale)),
                    max(1, int(pixbuf.get_height() * scale)),
                    GdkPixbuf.InterpType.BILINEAR,
                )
                self.cover.set_from_pixbuf(pixbuf)
                return

    def _show_error(self, text: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=f"No se puede reproducir {self.playlist[self.index].name}",
        )
        dialog.format_secondary_text(text)
        dialog.run()
        dialog.destroy()

    # --- Window --------------------------------------------------------------

    def toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self.unfullscreen()
            self.controls.show()
        else:
            self.fullscreen()
            self.controls.hide()
        self._fullscreen = not self._fullscreen

    def _on_video_click(self, _widget, event: Gdk.EventButton) -> bool:
        if event.type == Gdk.EventType._2BUTTON_PRESS:
            self.toggle_fullscreen()
        elif event.type == Gdk.EventType.BUTTON_PRESS and event.button == 1:
            self.toggle()
        return True

    def _on_key(self, _widget, event: Gdk.EventKey) -> bool:
        key = Gdk.keyval_name(event.keyval) or ""
        if key in {"space", "k", "K"}:
            self.toggle()
        elif key == "Left":
            self._seek_to(self._position() - SEEK_STEP)
        elif key == "Right":
            self._seek_to(self._position() + SEEK_STEP)
        elif key in {"n", "N"}:
            self.next()
        elif key in {"p", "P"}:
            self.previous()
        elif key in {"f", "F"} and self.full_button.get_visible():
            self.toggle_fullscreen()
        elif key == "Escape":
            if self._fullscreen:
                self.toggle_fullscreen()
            else:
                self.destroy()
        else:
            return False
        return True

    def _on_destroy(self, *_args) -> None:
        GLib.source_remove(self._timer)
        self.playbin.set_state(Gst.State.NULL)
        self.playbin.get_bus().remove_signal_watch()


_player: MediaPlayer | None = None


def play(path: Path, *, show_hidden: bool = False) -> MediaPlayer:
    """Play path, reusing the open player window if there is one."""
    global _player
    if _player is not None:
        _player.open(path, show_hidden=show_hidden)
        _player.present()
        return _player
    _player = MediaPlayer(path, show_hidden=show_hidden)

    def forget(*_args) -> None:
        global _player
        _player = None

    _player.connect("destroy", forget)
    return _player
