"""Native audio/video calls over AidyChat signaling and GStreamer WebRTC.

Every call is a *session* with its own id and stop event. Worker threads
(HTTP polling, GStreamer streaming threads) capture that id and only touch
the engine while it is still current, so a late reply from a previous call can
never end or corrupt the next one. All state changes happen on the GTK main
thread via ``GLib.idle_add``.
"""

from __future__ import annotations

import glob
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

try:  # Typelibs ship in gir1.2-gst-plugins-bad-1.0; report it instead of crashing.
    gi.require_version("GstSdp", "1.0")
    gi.require_version("GstWebRTC", "1.0")
    from gi.repository import GstSdp, GstWebRTC  # noqa: E402
except (ImportError, ValueError):
    GstSdp = None  # type: ignore[assignment]
    GstWebRTC = None  # type: ignore[assignment]

from .cloud import AidyChatBridge

LOGGER = logging.getLogger(__name__)

STUN_SERVER = "stun://stun.l.google.com:19302"
RING_TIMEOUT = 45.0
CONNECT_TIMEOUT = 30
FAST_SIGNAL_WINDOW = 25.0

# (GStreamer element, Debian package that provides it)
_AUDIO_ELEMENTS = (
    ("webrtcbin", "gstreamer1.0-plugins-bad"),
    ("nicesrc", "gstreamer1.0-nice"),
    ("dtlssrtpenc", "gstreamer1.0-plugins-bad"),
    ("opusenc", "gstreamer1.0-plugins-base"),
    ("opusdec", "gstreamer1.0-plugins-base"),
    ("rtpopuspay", "gstreamer1.0-plugins-good"),
    ("autoaudiosrc", "gstreamer1.0-plugins-good"),
)
_VIDEO_ELEMENTS = (
    ("vp8enc", "gstreamer1.0-plugins-good"),
    ("vp8dec", "gstreamer1.0-plugins-good"),
    ("rtpvp8pay", "gstreamer1.0-plugins-good"),
    ("autovideosrc", "gstreamer1.0-plugins-good"),
)

PHASE_IDLE = "idle"
PHASE_OUTGOING = "outgoing"
PHASE_INCOMING = "incoming"
PHASE_CONNECTING = "connecting"
PHASE_ACTIVE = "active"


def missing_packages(video: bool = False) -> list[str]:
    """Debian packages still needed for a call (empty when ready)."""
    Gst.init(None)
    missing: list[str] = []
    if GstWebRTC is None or GstSdp is None:
        missing.append("gir1.2-gst-plugins-bad-1.0")
    for element, package in _AUDIO_ELEMENTS + (_VIDEO_ELEMENTS if video else ()):
        if not Gst.ElementFactory.find(element) and package not in missing:
            missing.append(package)
    return missing


def has_camera() -> bool:
    return bool(glob.glob("/dev/video*"))


def _rtp_caps(media: str, encoding: str, payload: int, clock_rate: int) -> str:
    return (
        f"application/x-rtp,media={media},encoding-name={encoding},"
        f"payload={payload},clock-rate={clock_rate}"
    )


def pipeline_description(*, send_video: bool, local_preview: bool) -> str:
    """gst-launch description: microphone (and camera) into webrtcbin."""
    description = (
        f"webrtcbin name=pc bundle-policy=max-bundle stun-server={STUN_SERVER} "
        "autoaudiosrc ! queue max-size-time=200000000 leaky=downstream ! audioconvert "
        "! audioresample ! volume name=micvol ! opusenc bitrate=32000 frame-size=20 "
        f"! rtpopuspay pt=96 ! {_rtp_caps('audio', 'OPUS', 96, 48000)} ! queue ! pc. "
    )
    if send_video:
        # Scale big webcams down and encode in real time: the old pipeline sent
        # full resolution with vp8enc's slowest preset, so video lagged seconds.
        description += (
            "autovideosrc ! videoconvert ! videoscale ! videorate "
            "! video/x-raw,width=[160,640],height=[120,480],framerate=[5/1,24/1],"
            "pixel-aspect-ratio=1/1 ! tee name=vtee "
            "vtee. ! queue max-size-buffers=2 leaky=downstream ! videoconvert "
            "! vp8enc deadline=1 cpu-used=8 threads=4 lag-in-frames=0 end-usage=cbr "
            "target-bitrate=700000 error-resilient=partitions keyframe-max-dist=48 "
            f"! rtpvp8pay pt=97 picture-id-mode=15-bit ! {_rtp_caps('video', 'VP8', 97, 90000)} "
            "! queue ! pc. "
        )
        if local_preview:
            description += (
                "vtee. ! queue max-size-buffers=1 leaky=downstream ! videoconvert "
                "! gtksink name=localview sync=false "
            )
    return description


class NativeCall:
    """One-to-one voice/video call; signaling is polled through AidyChat.

    Callbacks (always invoked on the GTK main thread):

    * ``on_status(text)`` — human readable status line.
    * ``on_incoming(call)`` — a call is ringing; answer with :meth:`answer`.
    * ``on_finished()`` — the call ended (any reason).
    * ``on_phase(phase)`` — optional, one of the ``PHASE_*`` constants.
    * ``on_video(kind, widget)`` — optional, ``kind`` is ``"local"`` or
      ``"remote"``; the widget is a GTK video surface to pack in the window.
    """

    def __init__(
        self,
        bridge: AidyChatBridge,
        *,
        on_status: Callable[[str], None],
        on_incoming: Callable[[dict[str, Any]], Any],
        on_finished: Callable[[], Any],
        on_phase: Callable[[str], Any] | None = None,
        on_video: Callable[[str, Any], Any] | None = None,
    ) -> None:
        Gst.init(None)
        self.bridge = bridge
        self.on_status = on_status
        self.on_incoming = on_incoming
        self.on_finished = on_finished
        self.on_phase = on_phase
        self.on_video = on_video
        self.call: dict[str, Any] | None = None
        self.phase = PHASE_IDLE
        self.peer_name = ""
        self.started_at = 0.0
        self.pipeline: Gst.Pipeline | None = None
        self.pc: Gst.Element | None = None
        self.mic_volume: Gst.Element | None = None
        self._remote_sink: Gst.Element | None = None
        self._remote_video_linked = False
        self._offer_made = False
        self._sid = 0
        self._stop = threading.Event()
        self._sdp_sent = threading.Event()
        self._sent_candidates: set[str] = set()
        self._pending_ice: list[tuple[int, str]] = []
        self._remote_description_ready = False
        self._offerer = False
        self._video = False
        self._send_video = False
        self._push_to_talk = False
        self._muted = False
        self._incoming_checking = False
        self._sender = ThreadPoolExecutor(max_workers=4, thread_name_prefix="aidylink-call-net")

    # ------------------------------------------------------------------ info
    @staticmethod
    def available(video: bool = False) -> bool:
        return not missing_packages(video)

    @property
    def busy(self) -> bool:
        return self.phase != PHASE_IDLE

    @property
    def video(self) -> bool:
        return self._video

    @property
    def push_to_talk(self) -> bool:
        return self._push_to_talk

    @property
    def muted(self) -> bool:
        return self._muted

    # -------------------------------------------------------------- sessions
    def _begin(self, *, video: bool, push_to_talk: bool, offerer: bool, peer: str) -> int:
        self._sid += 1
        self._stop = threading.Event()
        self._sdp_sent = threading.Event()
        self._sent_candidates = set()
        self._pending_ice = []
        self._remote_description_ready = False
        self._remote_video_linked = False
        self._offer_made = False
        self._offerer = offerer
        self._video = video
        self._send_video = False
        self._push_to_talk = push_to_talk
        self._muted = push_to_talk
        self.peer_name = peer or "contacto"
        self.started_at = 0.0
        return self._sid

    def _current(self, sid: int) -> bool:
        return sid == self._sid and self.phase != PHASE_IDLE

    def _set_phase(self, phase: str) -> None:
        self.phase = phase
        if self.on_phase is not None:
            self.on_phase(phase)

    def _status(self, sid: int, text: str) -> None:
        def show() -> bool:
            if sid == self._sid:
                self.on_status(text)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(show)

    # ---------------------------------------------------------------- outgoing
    def start(
        self,
        chat_id: int,
        call_type: str = "audio",
        *,
        push_to_talk: bool = False,
        peer_name: str = "",
    ) -> None:
        if self.busy:
            raise RuntimeError("Ya hay una llamada en curso")
        sid = self._begin(
            video=call_type == "video",
            push_to_talk=push_to_talk,
            offerer=True,
            peer=peer_name,
        )
        stop = self._stop
        self._set_phase(PHASE_OUTGOING)
        self.on_status(f"Llamando a {self.peer_name}…")

        def run() -> None:
            try:
                result = self.bridge.start_call(chat_id, call_type)
                call = result.get("call")
                if not isinstance(call, dict):
                    raise RuntimeError(result.get("error") or "No se inició la llamada")
            except Exception as exc:
                GLib.idle_add(self._end, sid, f"No se pudo llamar: {exc}", None)
                return
            call_id = int(call["id"])
            if stop.is_set():
                # Hung up while the POST was in flight: cancel on the server.
                self._safe_hangup(call_id, "ended")
                return
            name = str(call.get("callee_name") or peer_name or "contacto")
            GLib.idle_add(self._outgoing_created, sid, call, name)
            deadline = time.monotonic() + RING_TIMEOUT
            while not stop.wait(1.0):
                try:
                    state = self.bridge.call_status(call_id).get("call") or {}
                except Exception as exc:  # a network blip must not end the ring
                    LOGGER.debug("call status: %s", exc)
                    continue
                status = state.get("status")
                if status == "accepted":
                    GLib.idle_add(self._outgoing_accepted, sid, state)
                    return
                if status == "ringing" and time.monotonic() < deadline:
                    continue
                if status == "ringing":
                    GLib.idle_add(self._end, sid, f"{name} no contestó", "missed")
                elif status in ("declined", "rejected"):
                    GLib.idle_add(self._end, sid, f"{name} rechazó la llamada", None)
                else:
                    GLib.idle_add(self._end, sid, "Llamada finalizada", None)
                return

        threading.Thread(target=run, daemon=True, name="aidylink-call-start").start()

    def _outgoing_created(self, sid: int, call: dict[str, Any], name: str) -> bool:
        if self._current(sid):
            self.call = call
            self.peer_name = name
            self.on_status(f"Llamando a {name}…")
        return GLib.SOURCE_REMOVE

    def _outgoing_accepted(self, sid: int, state: dict[str, Any]) -> bool:
        if not self._current(sid):
            return GLib.SOURCE_REMOVE
        self.call = {**(self.call or {}), **state}
        return self._connect(sid)

    # ---------------------------------------------------------------- incoming
    def check_incoming(self) -> None:
        if self.busy or self._incoming_checking:
            return
        self._incoming_checking = True

        def run() -> None:
            try:
                call = self.bridge.incoming_call().get("call")
            except Exception as exc:
                LOGGER.debug("incoming call check: %s", exc)
                call = None
            GLib.idle_add(self._incoming, call)

        threading.Thread(target=run, daemon=True, name="aidylink-call-incoming").start()

    def _incoming(self, call: Any) -> bool:
        self._incoming_checking = False
        if not isinstance(call, dict) or self.busy or not call.get("id"):
            return GLib.SOURCE_REMOVE
        sid = self._begin(
            video=call.get("call_type") == "video",
            push_to_talk=False,
            offerer=False,
            peer=str(call.get("caller_name") or "Contacto"),
        )
        self.call = call
        self._set_phase(PHASE_INCOMING)
        threading.Thread(
            target=self._watch_ringing,
            args=(sid, int(call["id"]), self._stop),
            daemon=True,
            name="aidylink-call-ring",
        ).start()
        self.on_incoming(call)
        return GLib.SOURCE_REMOVE

    def _watch_ringing(self, sid: int, call_id: int, stop: threading.Event) -> None:
        """Dismiss the incoming prompt when the caller gives up."""
        while not stop.wait(1.5):
            if self.phase != PHASE_INCOMING or sid != self._sid:
                return
            try:
                status = (self.bridge.call_status(call_id).get("call") or {}).get("status")
            except Exception:
                continue
            if status not in (None, "ringing"):
                GLib.idle_add(self._end, sid, f"Llamada perdida de {self.peer_name}", None)
                return

    def answer(self, accept: bool) -> None:
        """Accept or decline the ringing call (main thread)."""
        if self.phase != PHASE_INCOMING or not self.call:
            return
        sid = self._sid
        call_id = int(self.call["id"])
        if not accept:
            self._end(sid, "Llamada rechazada", "declined")
            return
        self._set_phase(PHASE_CONNECTING)
        self.on_status(f"Conectando con {self.peer_name}…")

        def run() -> None:
            try:
                self.bridge.accept_call(call_id)
            except Exception as exc:
                GLib.idle_add(self._end, sid, f"No se pudo aceptar: {exc}", None)
                return
            GLib.idle_add(self._connect, sid)

        threading.Thread(target=run, daemon=True, name="aidylink-call-accept").start()

    # ------------------------------------------------------------------ media
    def _connect(self, sid: int) -> bool:
        if not self._current(sid) or not self.call:
            return GLib.SOURCE_REMOVE
        missing = missing_packages(self._video)
        if missing:
            self._end(
                sid,
                "Faltan componentes para llamar. Instala: sudo apt install " + " ".join(missing),
                "ended",
            )
            return GLib.SOURCE_REMOVE
        self._set_phase(PHASE_CONNECTING)
        self._send_video = self._video and has_camera()
        try:
            self._create_pipeline()
            if self._push_to_talk:
                self.set_muted(True)
            if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("no se pudo abrir el micrófono o la cámara")
        except Exception as exc:
            LOGGER.warning("call pipeline: %s", exc)
            self._end(sid, f"No se pudo iniciar audio/vídeo: {exc}", "ended")
            return GLib.SOURCE_REMOVE
        self.on_status(f"Conectando con {self.peer_name}…")
        if self._video and not self._send_video:
            self.on_status("Sin cámara: los demás no te verán, pero tú sí a ellos")
        if self._offerer and self._push_to_talk:
            # The other side mutes itself and shows the talk button too.
            self._send_signal(sid, "mode", {"push_to_talk": True}, after_sdp=False)
        threading.Thread(
            target=self._signal_loop,
            args=(sid, int(self.call["id"]), self._stop),
            daemon=True,
            name="aidylink-call-signal",
        ).start()
        GLib.timeout_add_seconds(CONNECT_TIMEOUT, self._connect_timeout, sid)
        return GLib.SOURCE_REMOVE

    def _connect_timeout(self, sid: int) -> bool:
        if self._current(sid) and self.phase == PHASE_CONNECTING:
            self._end(
                sid,
                "No se pudo conectar el audio. Si la red bloquea la conexión directa, "
                "configura un servidor TURN en Cuenta AidyChat.",
                "ended",
            )
        return GLib.SOURCE_REMOVE

    def _create_pipeline(self) -> None:
        sid = self._sid
        local_preview = bool(
            self._send_video and self.on_video and Gst.ElementFactory.find("gtksink")
        )
        self.pipeline = Gst.parse_launch(
            pipeline_description(send_video=self._send_video, local_preview=local_preview)
        )
        self.pc = self.pipeline.get_by_name("pc")
        self.mic_volume = self.pipeline.get_by_name("micvol")
        if not self.pc:
            raise RuntimeError("No se pudo crear webrtcbin")
        turn = (self.bridge.cfg.cloud.turn_server or "").strip()
        if turn:
            self.pc.set_property("turn-server", turn)
        # Remote video surface: created here, on the main thread, so gtksink
        # never opens its own window or blocks a streaming thread.
        self._remote_sink = None
        if self._video and self.on_video and Gst.ElementFactory.find("gtksink"):
            sink = Gst.ElementFactory.make("gtksink", "remoteview")
            if sink is not None:
                sink.set_property("sync", False)
                self._remote_sink = sink
                self.on_video("remote", sink.get_property("widget"))
        if local_preview:
            local = self.pipeline.get_by_name("localview")
            if local is not None:
                self.on_video("local", local.get_property("widget"))
        if self._offerer:
            self.pc.connect("on-negotiation-needed", self._on_negotiation_needed, sid)
        self.pc.connect("on-ice-candidate", self._on_ice, sid)
        self.pc.connect("pad-added", self._on_remote_pad, sid)
        self.pc.connect("notify::ice-connection-state", self._on_ice_state, sid)
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._on_gst_error, sid)

    def _on_ice_state(self, pc: Gst.Element, _pspec: Any, sid: int) -> None:
        state = pc.get_property("ice-connection-state")
        GLib.idle_add(self._ice_state_changed, sid, int(state))

    def _ice_state_changed(self, sid: int, state: int) -> bool:
        if not self._current(sid) or GstWebRTC is None:
            return GLib.SOURCE_REMOVE
        states = GstWebRTC.WebRTCICEConnectionState
        if state in (int(states.CONNECTED), int(states.COMPLETED)):
            if self.phase != PHASE_ACTIVE:
                self.started_at = time.monotonic()
                self._set_phase(PHASE_ACTIVE)
            label = "En videollamada" if self._video else "En llamada"
            if self._push_to_talk:
                label = "Intercomunicador"
            self.on_status(f"{label} con {self.peer_name}")
        elif state == int(states.DISCONNECTED):
            self.on_status("Conexión inestable, reconectando…")
        elif state == int(states.FAILED):
            self._end(
                sid,
                "La conexión falló. Si estás en otra red, configura un servidor TURN "
                "en Cuenta AidyChat.",
                "ended",
            )
        return GLib.SOURCE_REMOVE

    def _on_negotiation_needed(self, pc: Gst.Element, sid: int) -> None:
        if sid != self._sid or self._offer_made:
            return
        self._offer_made = True
        promise = Gst.Promise.new_with_change_func(self._offer_created, sid, None)
        pc.emit("create-offer", None, promise)

    def _offer_created(self, promise: Gst.Promise, sid: int, *_args: object) -> None:
        if sid != self._sid or not self.pc:
            return
        try:
            # Keep ``reply`` referenced: chaining get_reply().get_value() lets
            # PyGObject free the structure and webrtcbin then receives a
            # dangling description ("Not in the correct state … (null)").
            reply = promise.get_reply()
            offer = reply.get_value("offer")
            self.pc.emit("set-local-description", offer, self._local_set_promise(sid))
            self._send_signal(sid, "offer", {"type": "offer", "sdp": offer.sdp.as_text()}, sdp=True)
        except Exception as exc:
            LOGGER.exception("create offer: %s", exc)
            self._status(sid, f"Falló la oferta de llamada: {exc}")

    def _local_set_promise(self, sid: int) -> Gst.Promise:
        def done(promise: Gst.Promise, *_args: object) -> None:
            reply = promise.get_reply()
            if reply is not None and reply.has_field("error"):
                error = reply.get_value("error")
                LOGGER.warning("set-local-description: %s", error)
                self._status(sid, f"No se pudo preparar la llamada: {error}")

        return Gst.Promise.new_with_change_func(done, None)

    def _on_ice(self, _pc: Gst.Element, mline: int, candidate: str, sid: int) -> None:
        if sid != self._sid or not candidate:
            return
        self._sent_candidates.add(candidate)
        self._send_signal(sid, "ice", {"candidate": candidate, "sdpMLineIndex": int(mline)})

    def _on_remote_pad(self, _pc: Gst.Element, pad: Gst.Pad, sid: int) -> None:
        pipeline = self.pipeline
        if sid != self._sid or pipeline is None or pad.get_direction() != Gst.PadDirection.SRC:
            return
        decode = Gst.ElementFactory.make("decodebin")
        if decode is None:
            return
        decode.connect("pad-added", self._on_decoded_pad, sid)
        pipeline.add(decode)
        decode.sync_state_with_parent()
        pad.link(decode.get_static_pad("sink"))

    def _on_decoded_pad(self, _decode: Gst.Element, pad: Gst.Pad, sid: int) -> None:
        pipeline = self.pipeline
        if sid != self._sid or pipeline is None:
            return
        caps = pad.get_current_caps() or pad.query_caps(None)
        name = caps.get_structure(0).get_name() if caps and caps.get_size() else ""
        if name.startswith("video"):
            sink = self._remote_sink if not self._remote_video_linked else None
            if sink is None:
                sink = Gst.ElementFactory.make("autovideosink")
                if sink is None:
                    return
                sink.set_property("sync", False)
            self._remote_video_linked = True
            chain = [
                Gst.ElementFactory.make("queue"),
                Gst.ElementFactory.make("videoconvert"),
                sink,
            ]
        elif name.startswith("audio"):
            sink = Gst.ElementFactory.make("autoaudiosink")
            chain = [
                Gst.ElementFactory.make("queue"),
                Gst.ElementFactory.make("audioconvert"),
                Gst.ElementFactory.make("audioresample"),
                sink,
            ]
        else:
            return
        if any(element is None for element in chain):
            return
        for element in chain:
            pipeline.add(element)
        for left, right in zip(chain, chain[1:]):
            left.link(right)
        for element in chain:
            element.sync_state_with_parent()
        pad.link(chain[0].get_static_pad("sink"))

    def _on_gst_error(self, _bus: Gst.Bus, message: Gst.Message, sid: int) -> None:
        error, debug = message.parse_error()
        LOGGER.warning("GStreamer call error: %s (%s)", error, debug)
        source = message.src.get_name() if message.src else ""
        if "localview" in source or "remoteview" in source:
            return  # a video surface problem must not drop the audio
        self._end(sid, f"Error multimedia: {error.message}", "ended")

    # -------------------------------------------------------------- signaling
    def _signal_loop(self, sid: int, call_id: int, stop: threading.Event) -> None:
        last_id = 0
        started = time.monotonic()
        while not stop.is_set():
            try:
                data = self.bridge.get_call_signals(call_id, since_id=last_id)
                last_id = int(data.get("last_id") or last_id)
                for signal in data.get("signals") or []:
                    GLib.idle_add(self._apply_signal, sid, signal)
                if data.get("status") not in (None, "ringing", "accepted"):
                    GLib.idle_add(self._end, sid, f"{self.peer_name} colgó", None)
                    return
            except Exception as exc:
                LOGGER.debug("call signal poll: %s", exc)
            # Negotiation needs quick round trips; afterwards only hangups.
            stop.wait(0.15 if time.monotonic() - started < FAST_SIGNAL_WINDOW else 1.5)

    def _send_signal(
        self,
        sid: int,
        kind: str,
        payload: Any,
        *,
        sdp: bool = False,
        after_sdp: bool = True,
    ) -> None:
        call = self.call
        if not call or sid != self._sid:
            return
        call_id = int(call["id"])
        sdp_sent = self._sdp_sent
        stop = self._stop

        def run() -> None:
            # Candidates must not overtake the offer/answer: browsers reject
            # ICE that arrives before the remote description.
            if not sdp and after_sdp:
                sdp_sent.wait(15)
            if stop.is_set():
                return
            for attempt in range(3):
                try:
                    self.bridge.send_call_signal(call_id, kind, payload)
                    break
                except Exception as exc:
                    LOGGER.warning("send call signal %s (try %d): %s", kind, attempt + 1, exc)
                    if stop.wait(0.4):
                        return
            if sdp:
                sdp_sent.set()

        self._sender.submit(run)

    def _apply_signal(self, sid: int, signal: dict[str, Any]) -> bool:
        if not self._current(sid) or not self.pc or GstSdp is None or GstWebRTC is None:
            return GLib.SOURCE_REMOVE
        kind = signal.get("type")
        payload = signal.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        try:
            if kind in ("offer", "answer"):
                # Our own SDP echoed back would break the session.
                if (kind == "offer") == self._offerer:
                    return GLib.SOURCE_REMOVE
                parsed, sdp_message = GstSdp.SDPMessage.new_from_text(str(payload.get("sdp") or ""))
                if parsed != GstSdp.SDPResult.OK:
                    raise RuntimeError("SDP recibido no válido")
                sdp_type = (
                    GstWebRTC.WebRTCSDPType.OFFER if kind == "offer" else GstWebRTC.WebRTCSDPType.ANSWER
                )
                description = GstWebRTC.WebRTCSessionDescription.new(sdp_type, sdp_message)
                promise = Gst.Promise.new_with_change_func(
                    self._remote_description_set, (sid, kind), None
                )
                self.pc.emit("set-remote-description", description, promise)
            elif kind == "ice":
                candidate = str(payload.get("candidate") or "").strip()
                if candidate.startswith("a="):
                    candidate = candidate[2:]
                if not candidate or candidate in self._sent_candidates:
                    return GLib.SOURCE_REMOVE
                item = (int(payload.get("sdpMLineIndex") or 0), candidate)
                if self._remote_description_ready:
                    self.pc.emit("add-ice-candidate", *item)
                else:
                    self._pending_ice.append(item)
            elif kind == "mode":
                if payload.get("push_to_talk") and not self._push_to_talk:
                    self._push_to_talk = True
                    self.set_muted(True)
                    if self.on_phase is not None:
                        self.on_phase(self.phase)
                    self.on_status(f"Intercomunicador con {self.peer_name}: mantén pulsado para hablar")
            elif kind == "hangup":
                self._end(sid, f"{self.peer_name} colgó", None)
        except Exception as exc:
            LOGGER.warning("apply call signal %s: %s", kind, exc)
            self.on_status(f"Error de señalización: {exc}")
        return GLib.SOURCE_REMOVE

    def _remote_description_set(self, promise: Gst.Promise, data: tuple[int, str], *_args: object) -> None:
        sid, kind = data
        reply = promise.get_reply()
        if reply is not None and reply.has_field("error"):
            self._status(sid, f"No se pudo aplicar la descripción remota: {reply.get_value('error')}")
            return
        GLib.idle_add(self._flush_pending_ice, sid)
        if kind == "offer" and self.pc is not None and sid == self._sid:
            answer = Gst.Promise.new_with_change_func(self._answer_created, sid, None)
            self.pc.emit("create-answer", None, answer)

    def _flush_pending_ice(self, sid: int) -> bool:
        if sid != self._sid or not self.pc:
            return GLib.SOURCE_REMOVE
        self._remote_description_ready = True
        pending, self._pending_ice = self._pending_ice, []
        for mline, candidate in pending:
            self.pc.emit("add-ice-candidate", mline, candidate)
        return GLib.SOURCE_REMOVE

    def _answer_created(self, promise: Gst.Promise, sid: int, *_args: object) -> None:
        if sid != self._sid or not self.pc:
            return
        try:
            # Keep ``reply`` referenced: chaining get_reply().get_value() lets
            # PyGObject free the structure and webrtcbin then receives a
            # dangling description ("Not in the correct state … (null)").
            reply = promise.get_reply()
            answer = reply.get_value("answer")
            self.pc.emit("set-local-description", answer, self._local_set_promise(sid))
            self._send_signal(sid, "answer", {"type": "answer", "sdp": answer.sdp.as_text()}, sdp=True)
        except Exception as exc:
            LOGGER.exception("create answer: %s", exc)
            self._status(sid, f"Falló la respuesta: {exc}")

    # --------------------------------------------------------------- controls
    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self.mic_volume is not None:
            self.mic_volume.set_property("mute", self._muted)

    def talk(self, pressed: bool) -> None:
        """Push-to-talk: the microphone is open only while pressed."""
        if self._push_to_talk:
            self.set_muted(not pressed)

    def hangup(self) -> None:
        if self.busy:
            self._end(self._sid, "Llamada finalizada", "ended")

    def _safe_hangup(self, call_id: int, reason: str) -> None:
        try:
            self.bridge.hangup_call(call_id, reason)
        except Exception as exc:
            LOGGER.debug("hangup %s: %s", call_id, exc)

    def _end(self, sid: int, text: str, server_reason: str | None) -> bool:
        """Finish session ``sid`` (main thread). ``server_reason`` notifies AidyChat."""
        if sid != self._sid or self.phase == PHASE_IDLE:
            return GLib.SOURCE_REMOVE
        self._sid += 1  # orphan every thread and callback of this session
        self._stop.set()
        self._sdp_sent.set()
        call, self.call = self.call, None
        if call and server_reason:
            self._sender.submit(self._safe_hangup, int(call["id"]), server_reason)
        pipeline, self.pipeline = self.pipeline, None
        self.pc = None
        self.mic_volume = None
        self._remote_sink = None
        if pipeline is not None:
            bus = pipeline.get_bus()
            if bus is not None:
                bus.remove_signal_watch()
            # Tearing down ICE/DTLS can take a second: keep the window responsive.
            threading.Thread(
                target=pipeline.set_state,
                args=(Gst.State.NULL,),
                daemon=True,
                name="aidylink-call-teardown",
            ).start()
        self._push_to_talk = False
        self._muted = False
        self._set_phase(PHASE_IDLE)
        self.on_status(text)
        self.on_finished()
        return GLib.SOURCE_REMOVE
