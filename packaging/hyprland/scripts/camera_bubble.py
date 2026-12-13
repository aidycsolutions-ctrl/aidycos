#!/usr/bin/env python3
"""Small, draggable, circular webcam preview for screen recordings."""
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gdk, GLib, Gst, GstVideo, Gtk


class CameraBubble:
    SIZE = 320

    def __init__(self, device: str) -> None:
        Gst.init(None)
        self.frame: bytes | None = None
        self.frame_width = self.frame_height = self.frame_stride = 0
        self.window = Gtk.Window(title="Cámara flotante")
        self.window.set_default_size(self.SIZE, self.SIZE)
        self.window.set_resizable(False)
        self.window.set_decorated(False)
        self.window.set_keep_above(True)
        self.window.set_app_paintable(True)
        self.window.set_visual(self.window.get_screen().get_rgba_visual())
        self.window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.window.connect("draw", self.draw)
        self.window.connect("button-press-event", self.button_press)
        self.window.connect("destroy", Gtk.main_quit)
        self.window.set_tooltip_text("Arrastra para mover · clic derecho para cerrar")

        pipeline = (
            f'v4l2src device="{device}" ! videoconvert ! video/x-raw,format=BGRx ! '
            'appsink name=frames emit-signals=true sync=false max-buffers=1 drop=true'
        )
        self.pipeline = Gst.parse_launch(pipeline)
        sink = self.pipeline.get_by_name("frames")
        sink.connect("new-sample", self.new_sample)
        self.pipeline.set_state(Gst.State.PLAYING)
        self.window.show_all()

    def new_sample(self, sink: Gst.Element) -> Gst.FlowReturn:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.ERROR
        buffer = sample.get_buffer()
        ok, mapping = buffer.map(Gst.MapFlags.READ)
        if ok:
            info = GstVideo.VideoInfo.new_from_caps(sample.get_caps())
            self.frame_width = info.width
            self.frame_height = info.height
            self.frame_stride = info.stride[0]
            self.frame = bytes(mapping.data)
            buffer.unmap(mapping)
            GLib.idle_add(self.window.queue_draw)
        return Gst.FlowReturn.OK

    def draw(self, _widget: Gtk.Widget, cr: object) -> bool:
        width = self.window.get_allocated_width()
        height = self.window.get_allocated_height()
        cr.set_operator(0)  # cairo.OPERATOR_CLEAR
        cr.paint()
        cr.set_operator(2)  # cairo.OPERATOR_OVER
        if not self.frame:
            return False
        import cairo

        image = cairo.ImageSurface.create_for_data(
            bytearray(self.frame), cairo.FORMAT_RGB24,
            self.frame_width, self.frame_height, self.frame_stride
        )
        diameter = min(width, height) - 8
        cr.arc(width / 2, height / 2, diameter / 2, 0, 6.283185307179586)
        cr.clip()
        scale = diameter / min(self.frame_width, self.frame_height)
        cr.translate((width - self.frame_width * scale) / 2, (height - self.frame_height * scale) / 2)
        cr.scale(scale, scale)
        cr.set_source_surface(image, 0, 0)
        cr.paint()
        return False

    def button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 3:
            self.window.destroy()
            return True
        if event.button == 1:
            self.window.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def close(self, *_args: object) -> None:
        self.pipeline.set_state(Gst.State.NULL)
        Gtk.main_quit()


def main() -> int:
    if len(sys.argv) != 2:
        print("Uso: camera_bubble.py /dev/video0", file=sys.stderr)
        return 2
    bubble = CameraBubble(sys.argv[1])
    signal.signal(signal.SIGTERM, bubble.close)
    Gtk.main()
    bubble.pipeline.set_state(Gst.State.NULL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
