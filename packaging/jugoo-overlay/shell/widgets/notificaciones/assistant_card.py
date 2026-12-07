"""Assistant chat card — Jugoo speaking, laid out like a messaging app.

AidyCOS overlay: replaces upstream's boxed TextView card with chat bubbles
(incoming Jugoo bubble, optional outgoing bubble with the user's question,
time stamps inside the bubbles). Colors come from the active Jugoo theme; the
starfield glass stays as the chat wallpaper.
"""

from __future__ import annotations

import time
from typing import Callable, Literal

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gtk, GLib, Pango

from ... import config as shell_config
from ...identity import APPLICATION_NAME
from ...models import NotificationSnapshot, assistant_source_label
from ...popup_handle import is_pointer_leaving_surface, pointer_inside_widget
from ...servicios.notificaciones.notifications import NotificationService
from ...ui.notification_icon import apply_notification_icon
from ...ui.starfield import install_starfield, resolve_event_bus

AssistantDismissReason = Literal["timeout", "click", "cancel"]

CARD_WIDTH = int(getattr(shell_config, "ASSISTANT_CARD_WIDTH", 420))
CHAT_MAX_HEIGHT = int(getattr(shell_config, "ASSISTANT_CARD_MESSAGE_MAX_HEIGHT", 300))
AVATAR_SIZE = 36
AVATAR_ICON_SIZE = 24
INCOMING_MAX_CHARS = 44
OUTGOING_MAX_CHARS = 38
DEFAULT_STATUS = "te está hablando"


def collapse_whitespace(text: str | None) -> str:
    return " ".join(str(text or "").split())


def header_status(meta: str | None) -> str:
    """Status line under the name (like a chat app's "en línea")."""
    cleaned = (meta or "").strip()
    return cleaned or DEFAULT_STATUS


def message_time(timestamp: float | None) -> str:
    """``HH:MM`` for the bubble footer; empty when the timestamp is unusable."""
    try:
        value = float(timestamp or 0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return time.strftime("%H:%M", time.localtime(value))


def question_for_reply(turns, body: str) -> str:
    """The user's question that produced ``body``, from Jugoo's chat memory.

    Only returns text when the last stored exchange is (user, assistant) and the
    assistant turn is this very reply, so briefings never show a stale question.
    """
    reply = collapse_whitespace(body)
    if not reply or len(turns) < 2:
        return ""
    previous, last = turns[-2], turns[-1]
    if getattr(last, "role", None) != "assistant" or getattr(previous, "role", None) != "user":
        return ""
    stored = collapse_whitespace(getattr(last, "content", ""))
    if not stored:
        return ""
    probe = stored.rstrip("…. ")[:200]
    if not reply.startswith(probe):
        return ""
    return collapse_whitespace(getattr(previous, "content", ""))


def _load_chat_turns():
    try:
        from ...servicios.tareas.chat_memory import load_chat_memory
    except Exception:
        return ()
    try:
        return tuple(load_chat_memory())
    except Exception:
        return ()


def _add_classes(widget: Gtk.Widget, *names: str) -> None:
    context = widget.get_style_context()
    for name in names:
        context.add_class(name)


def _wrapped_label(css_class: str, max_chars: int) -> Gtk.Label:
    label = Gtk.Label(xalign=0)
    _add_classes(label, css_class)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(max_chars)
    label.set_halign(Gtk.Align.START)
    label.set_justify(Gtk.Justification.LEFT)
    return label


class _Bubble(Gtk.Box):
    """One chat bubble: text plus a small footer (origin, time, ticks)."""

    def __init__(self, *, outgoing: bool) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._outgoing = outgoing
        _add_classes(
            self,
            "assistant-bubble",
            "assistant-bubble-out" if outgoing else "assistant-bubble-in",
        )
        self.set_halign(Gtk.Align.END if outgoing else Gtk.Align.START)

        self.text = _wrapped_label(
            "assistant-bubble-text",
            OUTGOING_MAX_CHARS if outgoing else INCOMING_MAX_CHARS,
        )
        self.pack_start(self.text, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        _add_classes(footer, "assistant-bubble-footer")
        footer.set_halign(Gtk.Align.END)

        self.origin = Gtk.Label(xalign=1)
        _add_classes(self.origin, "assistant-bubble-origin")
        self.origin.set_ellipsize(Pango.EllipsizeMode.END)
        self.origin.set_single_line_mode(True)
        self.origin.set_no_show_all(True)
        footer.pack_start(self.origin, False, False, 0)

        self.time = Gtk.Label(xalign=1)
        _add_classes(self.time, "assistant-bubble-time")
        self.time.set_single_line_mode(True)
        footer.pack_start(self.time, False, False, 0)

        if outgoing:
            ticks = Gtk.Label(label="✓✓")
            _add_classes(ticks, "assistant-bubble-ticks")
            footer.pack_start(ticks, False, False, 0)

        self.pack_start(footer, False, False, 0)

    def bind(self, text: str, *, stamp: str, origin: str = "") -> None:
        self.text.set_text(text)
        self.time.set_text(stamp)
        self.time.set_visible(bool(stamp))
        self.origin.set_text(origin)
        self.origin.set_visible(bool(origin))


class AssistantCard(Gtk.EventBox):
    """Chat-like assistant surface: header (who speaks) + conversation bubbles."""

    def __init__(
        self,
        notification_service: NotificationService,
        *,
        on_dismiss: Callable[[NotificationSnapshot, AssistantDismissReason], None],
    ) -> None:
        super().__init__()

        self._service = notification_service
        self._on_dismiss = on_dismiss
        self._snapshot: NotificationSnapshot | None = None
        self._hide_source_id = 0

        self.set_name("shell-assistant-card")
        self.set_can_focus(False)
        self.set_focus_on_click(False)
        self.set_size_request(CARD_WIDTH, -1)
        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
        )
        self.connect("button-press-event", self._on_card_clicked)
        self.connect("enter-notify-event", self._on_enter_notify)
        self.connect("leave-notify-event", self._on_leave_notify)

        self._card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._card.set_size_request(CARD_WIDTH, -1)
        _add_classes(self._card, "assistant-card", "assistant-card-content", "assistant-chat")
        install_starfield(self, self._card, resolve_event_bus(self), corner_radius=18.0)

        # --- Header: avatar, name, status (like a chat app's top bar) ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        _add_classes(header, "assistant-card-header", "assistant-chat-header")

        avatar = Gtk.Box()
        _add_classes(avatar, "assistant-card-avatar")
        avatar.set_size_request(AVATAR_SIZE, AVATAR_SIZE)
        avatar.set_halign(Gtk.Align.CENTER)
        avatar.set_valign(Gtk.Align.CENTER)
        self._icon = Gtk.Image()
        _add_classes(self._icon, "assistant-card-icon")
        self._icon.set_halign(Gtk.Align.CENTER)
        self._icon.set_valign(Gtk.Align.CENTER)
        avatar.pack_start(self._icon, True, True, 0)
        header.pack_start(avatar, False, False, 0)

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        titles.set_valign(Gtk.Align.CENTER)
        self._title = Gtk.Label(xalign=0)
        _add_classes(self._title, "assistant-card-title")
        self._title.set_text(APPLICATION_NAME)
        self._title.set_ellipsize(Pango.EllipsizeMode.END)
        self._title.set_single_line_mode(True)
        titles.pack_start(self._title, False, False, 0)

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        dot = Gtk.Box()
        _add_classes(dot, "assistant-card-presence")
        dot.set_valign(Gtk.Align.CENTER)
        status_row.pack_start(dot, False, False, 0)
        self._subtitle = Gtk.Label(xalign=0)
        _add_classes(self._subtitle, "assistant-card-subtitle")
        self._subtitle.set_text(DEFAULT_STATUS)
        self._subtitle.set_ellipsize(Pango.EllipsizeMode.END)
        self._subtitle.set_single_line_mode(True)
        status_row.pack_start(self._subtitle, True, True, 0)
        titles.pack_start(status_row, False, False, 0)
        header.pack_start(titles, True, True, 0)

        hint = Gtk.Label(label="✕")
        _add_classes(hint, "assistant-card-close")
        hint.set_valign(Gtk.Align.CENTER)
        hint.set_tooltip_text("Clic para cerrar")
        header.pack_end(hint, False, False, 0)
        self._card.pack_start(header, False, False, 0)

        # --- Conversation ---
        self._scroll = Gtk.ScrolledWindow()
        _add_classes(self._scroll, "assistant-chat-scroll")
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_shadow_type(Gtk.ShadowType.NONE)
        self._scroll.set_hexpand(True)
        self._scroll.set_max_content_height(CHAT_MAX_HEIGHT)
        try:
            self._scroll.set_propagate_natural_height(True)
        except AttributeError:
            pass

        thread = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        _add_classes(thread, "assistant-chat-thread")

        self._question = _Bubble(outgoing=True)
        thread.pack_start(self._question, False, False, 0)

        self._reply = _Bubble(outgoing=False)
        thread.pack_start(self._reply, False, False, 0)

        self._thread = thread
        self._scroll.add(thread)
        viewport = self._scroll.get_child()
        if viewport is not None:
            _add_classes(viewport, "assistant-chat-viewport")
            if isinstance(viewport, Gtk.Viewport):
                viewport.set_shadow_type(Gtk.ShadowType.NONE)
        self._card.pack_start(self._scroll, True, True, 0)

    @property
    def snapshot(self) -> NotificationSnapshot | None:
        return self._snapshot

    def show_assistant(self, snapshot: NotificationSnapshot) -> None:
        """Bind content and (re)start the auto-hide timer."""
        self._cancel_hide_timer()
        self._snapshot = snapshot

        apply_notification_icon(self._icon, snapshot, pixel_size=AVATAR_ICON_SIZE)
        self._title.set_text(snapshot.app_name.strip() or APPLICATION_NAME)

        meta = (getattr(snapshot, "meta", "") or "").strip()
        self._subtitle.set_text(header_status(meta))

        message = (snapshot.body or snapshot.summary or "").strip()
        stamp = message_time(getattr(snapshot, "timestamp", 0))
        origin = assistant_source_label(getattr(snapshot, "source", None))
        self._reply.bind(message, stamp=stamp, origin=origin)

        question = ""
        if meta.casefold() == "te responde":
            question = question_for_reply(_load_chat_turns(), message)
        if question:
            self._question.bind(question, stamp=stamp)

        self.show_all()
        # After show_all: it would re-show a hidden bubble.
        self._question.set_visible(bool(question))
        self._fit_chat_height()
        self._shrink_to_content()
        GLib.idle_add(self._scroll_to_top)

        timeout_ms = self._service.resolve_display_timeout_ms(snapshot)
        if timeout_ms > 0:
            self._hide_source_id = GLib.timeout_add(timeout_ms, self._auto_hide)

    def dismiss(self, reason: AssistantDismissReason, *, emit: bool = True) -> None:
        snapshot = self._snapshot
        self._cancel_hide_timer()
        self._snapshot = None
        self.hide()
        if emit and snapshot is not None:
            self._on_dismiss(snapshot, reason)

    def _fit_chat_height(self) -> None:
        """Size the conversation for the card's real width.

        A ScrolledWindow propagating its natural height measures wrapped labels
        at their natural (wider) width, so long replies lost their last line.
        """
        thread = self._thread
        width = max(1, CARD_WIDTH - 2)
        try:
            _minimum, natural = thread.get_preferred_height_for_width(width)
        except Exception:
            return
        height = max(0, min(int(natural), CHAT_MAX_HEIGHT))
        self._scroll.set_min_content_height(height)

    def _shrink_to_content(self) -> None:
        """A shorter message must not inherit the previous (taller) window."""
        toplevel = self.get_toplevel()
        if isinstance(toplevel, Gtk.Window) and toplevel is not self:
            toplevel.resize(1, 1)

    def _scroll_to_top(self) -> bool:
        adjustment = self._scroll.get_vadjustment()
        if adjustment is not None:
            adjustment.set_value(adjustment.get_lower())
        return False

    def _auto_hide(self) -> bool:
        self._hide_source_id = 0
        if pointer_inside_widget(self):
            return False
        self.dismiss("timeout")
        return False

    def _cancel_hide_timer(self) -> None:
        if self._hide_source_id:
            GLib.source_remove(self._hide_source_id)
            self._hide_source_id = 0

    def _restart_hide_timer(self) -> None:
        self._cancel_hide_timer()
        snapshot = self._snapshot
        if snapshot is None:
            return
        timeout_ms = self._service.resolve_display_timeout_ms(snapshot)
        if timeout_ms > 0:
            self._hide_source_id = GLib.timeout_add(timeout_ms, self._auto_hide)

    def _on_card_clicked(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button != 1:
            return False
        self.dismiss("click")
        return True

    def _on_enter_notify(self, _widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self._cancel_hide_timer()
        return False

    def _on_leave_notify(self, _widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        if is_pointer_leaving_surface(event):
            self._restart_hide_timer()
        return False
