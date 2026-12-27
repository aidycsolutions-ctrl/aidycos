#!/usr/bin/env python3
"""Small, draggable, circular webcam preview for screen recordings."""
import signal
import sys

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gst, GstVideo, Gtk, GtkLayerShell


class CameraBubble:
    def __init__(self, device: str, monitor: tuple[int, int], position: tuple[int, int], size: int) -> None:
        Gst.init(None)
        self.frame: bytes | None = None
        self.frame_width = self.frame_height = self.frame_stride = 0
        self.window = Gtk.Window(title="Cámara flotante")
        self.window.set_default_size(size, size)
        # Capa flotante: una ventana normal acabaría en mosaico o detrás de otras.
        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_namespace(self.window, "aidycos-captura-camara")
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(self.window, -1)
        for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP):
            GtkLayerShell.set_anchor(self.window, edge, True)
        display = Gdk.Display.get_default()
        for index in range(display.get_n_monitors()):
            geometry = display.get_monitor(index).get_geometry()
            if (geometry.x, geometry.y) == monitor:
                GtkLayerShell.set_monitor(self.window, display.get_monitor(index))
        self.position = list(position)
        self.grab: tuple[float, float] | None = None
        self.place()
        self.window.set_app_paintable(True)
        self.window.set_visual(self.window.get_screen().get_rgba_visual())
        self.window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                               | Gdk.EventMask.BUTTON1_MOTION_MASK)
        # Vacía, una ventana de layer-shell nunca se pinta: se dibuja en un lienzo.
        canvas = Gtk.DrawingArea()
        canvas.set_size_request(size, size)
        canvas.connect("draw", self.draw)
        self.window.add(canvas)
        self.window.connect("button-press-event", self.button_press)
        self.window.connect("motion-notify-event", self.drag)
        self.window.connect("button-release-event", self.drop)
        self.window.connect("destroy", Gtk.main_quit)
        self.window.set_tooltip_text("Arrastra para mover · clic derecho para cerrar")

        pipeline = (
            f'v4l2src device="{device}" ! decodebin ! videoconvert ! videoscale ! videoflip method=horizontal-flip ! video/x-raw,format=BGRx,height=480,pixel-aspect-ratio=1/1 ! '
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
            self.grab = (event.x, event.y)
            return True
        return False

    def drag(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self.grab:
            self.position[0] = max(0, round(self.position[0] + event.x - self.grab[0]))
            self.position[1] = max(0, round(self.position[1] + event.y - self.grab[1]))
            self.place()
        return True

    def drop(self, *_args: object) -> bool:
        self.grab = None
        return True

    def place(self) -> None:
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.LEFT, self.position[0])
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.TOP, self.position[1])

    def close(self, *_args: object) -> None:
        self.pipeline.set_state(Gst.State.NULL)
        # Directo desde una señal del sistema, main_quit deja el proceso colgado.
        GLib.idle_add(Gtk.main_quit)


def main() -> int:
    if len(sys.argv) != 5:
        print("Uso: camera_bubble.py /dev/video0 MONITOR_X,MONITOR_Y X,Y TAMAÑO", file=sys.stderr)
        return 2
    monitor, position = (tuple(int(n) for n in arg.split(",")) for arg in sys.argv[2:4])
    bubble = CameraBubble(sys.argv[1], monitor, position, int(sys.argv[4]))
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, bubble.close)
    Gtk.main()
    bubble.pipeline.set_state(Gst.State.NULL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
