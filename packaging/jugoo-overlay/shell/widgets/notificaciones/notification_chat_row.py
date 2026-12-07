"""AidyCOS: notification history rows laid out like a messaging app's chat list.

Replaces upstream's boxed rows (four always-visible icon buttons, a stretched
count pill, a missing ``notifications-symbolic`` icon and a red "Normal" tag)
with: round avatar, conversation title and time, a short preview, an unread
counter and a "⋯" menu for the per-app actions. Behaviour (click to open the
app, hover to open the group window, quick reply) is inherited unchanged from
``NotificationGroupRow``.

Imported at the end of ``notification_popup.py`` by the AidyCOS overlay.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gtk, GLib, Pango

from ...models import NotificationSnapshot
from ...ui.notification_icon import apply_notification_icon
from .notification_popup import NotificationGroupRow, _escape_markup, _format_timestamp
from .origin_badge import origin_device_badge

AVATAR_SIZE = 40
AVATAR_ICON_SIZE = 24
PREVIEW_LINES = 2
TOOLTIP_MIN_CHARS = 90
URGENCY_CRITICAL = 2
BLOCK_ICON = "notifications-disabled-symbolic"
ALLOW_ICON = "preferences-system-notifications-symbolic"


def collapse_whitespace(text: str | None) -> str:
    return " ".join(str(text or "").split())


def chat_title_and_sender(app_name: str | None, summary: str | None) -> tuple[str, str]:
    """(title, sender) — the conversation name, and who wrote the preview.

    The summary names the conversation (a contact, a task, a session); the
    app becomes the sender prefix, like a group chat's "Ana: …". When the
    summary only repeats the app name there is no prefix.
    """
    app = collapse_whitespace(app_name)
    title = collapse_whitespace(summary)
    if not title:
        return app, ""
    if title.casefold() == app.casefold():
        return title, ""
    return title, app


def unread_count(snapshots) -> int:
    return sum(1 for snapshot in snapshots if not getattr(snapshot, "read", True))


def badge_text(count: int) -> str:
    if count <= 0:
        return ""
    return "99+" if count > 99 else str(count)


def _add_classes(widget: Gtk.Widget, *names: str) -> None:
    context = widget.get_style_context()
    for name in names:
        context.add_class(name)


class NotificationChatRow(NotificationGroupRow):
    """One conversation in the notification list (group of notifications)."""

    def __init__(
        self,
        group_snapshots: list[NotificationSnapshot],
        *,
        app_key: str,
        app_sound_muted: bool,
        app_blocked: bool,
        on_mark_group_read: Callable[[list[NotificationSnapshot]], None],
        on_dismiss_group: Callable[[list[NotificationSnapshot]], None],
        on_invoke_action: Callable[[int, str], None],
        on_open_app: Callable[[NotificationSnapshot], None],
        on_toggle_app_sound_mute: Callable[[str], None],
        on_toggle_app_blocked: Callable[[str], None],
        on_open_group_window: Callable[..., None] | None = None,
        on_reply: Callable[[int, str], bool] | None = None,
        reply_draft: str = "",
        on_reply_draft: Callable[[int, str, bool], None] | None = None,
    ) -> None:
        # Skip NotificationGroupRow.__init__ (it builds the old layout) but keep
        # every attribute its inherited handlers rely on.
        Gtk.EventBox.__init__(self)

        representative = group_snapshots[0]
        self._reply_entry: Gtk.Entry | None = None
        self._group_snapshots = group_snapshots
        self._representative = representative
        self._on_invoke_action = on_invoke_action
        self._on_open_app = on_open_app
        self._on_open_group_window = on_open_group_window
        self._on_mark_group_read = on_mark_group_read
        self._on_dismiss_group = on_dismiss_group
        self._default_action = next(
            (action.key for action in representative.actions if action.key == "default"),
            representative.actions[0].key if representative.actions else None,
        )
        self._popover = None  # upstream hover popover (unused here)
        self._popover_leave_timeout_id = 0
        self._group_hover_timeout_id = 0
        self._hover_opened = False
        self._menu: Gtk.Popover | None = None

        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.connect("enter-notify-event", self._on_enter_notify)
        self.connect("leave-notify-event", self._on_leave_notify)
        self.connect("motion-notify-event", self._on_motion_notify)
        if self._default_action is not None or representative.desktop_entry:
            self.connect("button-press-event", self._on_row_clicked)

        unread = unread_count(group_snapshots)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        _add_classes(card, "notification-chat-row")
        if unread:
            _add_classes(card, "notification-chat-row-unread")
        if representative.urgency == URGENCY_CRITICAL:
            _add_classes(card, "notification-chat-row-critical")
        if representative.origin_device:
            _add_classes(card, "notification-from-device")
        self.add(card)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        card.pack_start(content, False, False, 0)

        # --- Avatar ---
        avatar = Gtk.Box()
        _add_classes(avatar, "notification-chat-avatar")
        avatar.set_size_request(AVATAR_SIZE, AVATAR_SIZE)
        avatar.set_valign(Gtk.Align.START)
        icon = Gtk.Image()
        apply_notification_icon(icon, representative, pixel_size=AVATAR_ICON_SIZE)
        _add_classes(icon, "notification-chat-avatar-icon")
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_valign(Gtk.Align.CENTER)
        avatar.pack_start(icon, True, True, 0)
        content.pack_start(avatar, False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)
        content.pack_start(text, True, True, 0)

        title_text, sender = chat_title_and_sender(
            representative.app_name, representative.summary
        )

        # --- Line 1: title · (urgent) (device) · time ---
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label=title_text or representative.app_name, xalign=0)
        _add_classes(title, "notification-chat-title")
        title.set_hexpand(True)
        title.set_single_line_mode(True)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        top.pack_start(title, True, True, 0)

        if representative.urgency == URGENCY_CRITICAL:
            urgent = Gtk.Label(label="Urgente")
            _add_classes(urgent, "notification-chat-urgent")
            urgent.set_valign(Gtk.Align.CENTER)
            top.pack_start(urgent, False, False, 0)
        if representative.origin_device:
            device = origin_device_badge(representative.origin_device)
            device.set_valign(Gtk.Align.CENTER)
            top.pack_start(device, False, False, 0)

        stamp = Gtk.Label(label=_format_timestamp(representative.timestamp), xalign=1)
        _add_classes(stamp, "notification-chat-time")
        stamp.set_valign(Gtk.Align.CENTER)
        top.pack_start(stamp, False, False, 0)
        text.pack_start(top, False, False, 0)

        # --- Line 2: preview · unread badge · menu ---
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        body_text = collapse_whitespace(representative.body)
        preview = Gtk.Label(xalign=0)
        _add_classes(preview, "notification-chat-preview")
        preview.set_hexpand(True)
        preview.set_valign(Gtk.Align.START)
        preview.set_line_wrap(True)
        preview.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        preview.set_lines(PREVIEW_LINES)
        preview.set_ellipsize(Pango.EllipsizeMode.END)
        preview.set_max_width_chars(1)  # take the space the row gives, no more
        markup = _escape_markup(body_text)
        if sender:
            prefix = f"<span weight='600'>{_escape_markup(sender)}:</span> "
            markup = prefix + markup if body_text else prefix.rstrip(": ")
        preview.set_markup(markup or "&#8203;")
        if len(body_text) > TOOLTIP_MIN_CHARS:
            preview.set_tooltip_text(representative.body.strip())
        bottom.pack_start(preview, True, True, 0)

        count = badge_text(unread)
        if count:
            badge = Gtk.Label(label=count)
            _add_classes(badge, "notification-chat-badge")
            badge.set_valign(Gtk.Align.CENTER)
            badge.set_halign(Gtk.Align.END)
            bottom.pack_start(badge, False, False, 0)
        elif len(group_snapshots) > 1:
            total = Gtk.Label(label=badge_text(len(group_snapshots)))
            _add_classes(total, "notification-chat-badge", "notification-chat-badge-read")
            total.set_valign(Gtk.Align.CENTER)
            total.set_tooltip_text(f"{len(group_snapshots)} notificaciones")
            bottom.pack_start(total, False, False, 0)

        bottom.pack_start(
            self._build_menu_button(
                app_key=app_key,
                app_sound_muted=app_sound_muted,
                app_blocked=app_blocked,
                unread=unread > 0,
                on_toggle_app_sound_mute=on_toggle_app_sound_mute,
                on_toggle_app_blocked=on_toggle_app_blocked,
            ),
            False,
            False,
            0,
        )
        text.pack_start(bottom, False, False, 0)

        if on_reply is not None and representative.can_reply:
            entry = self._build_reply_entry(on_reply, reply_draft, on_reply_draft)
            entry.set_margin_start(AVATAR_SIZE + 12)
            card.pack_start(entry, False, False, 0)

    # --- "⋯" menu -----------------------------------------------------------

    def _build_menu_button(
        self,
        *,
        app_key: str,
        app_sound_muted: bool,
        app_blocked: bool,
        unread: bool,
        on_toggle_app_sound_mute: Callable[[str], None],
        on_toggle_app_blocked: Callable[[str], None],
    ) -> Gtk.Widget:
        button = Gtk.MenuButton()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_valign(Gtk.Align.CENTER)
        button.set_can_focus(False)
        button.set_tooltip_text("Opciones")
        _add_classes(button, "notification-chat-menu-button")
        button.add(Gtk.Image.new_from_icon_name("view-more-symbolic", Gtk.IconSize.MENU))

        popover = Gtk.Popover.new(button)
        popover.set_position(Gtk.PositionType.BOTTOM)
        _add_classes(popover, "notification-chat-menu")
        items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        items.set_margin_top(4)
        items.set_margin_bottom(4)
        group = self._group_snapshots

        if unread:
            items.pack_start(
                self._menu_item(
                    popover,
                    "mail-read-symbolic",
                    "Marcar como leída",
                    lambda: self._on_mark_group_read(group),
                ),
                False,
                False,
                0,
            )
        items.pack_start(
            self._menu_item(
                popover,
                "audio-volume-high-symbolic" if app_sound_muted else "audio-volume-muted-symbolic",
                "Activar sonido" if app_sound_muted else "Silenciar sonido",
                lambda: on_toggle_app_sound_mute(app_key),
            ),
            False,
            False,
            0,
        )
        items.pack_start(
            self._menu_item(
                popover,
                ALLOW_ICON if app_blocked else BLOCK_ICON,
                "Permitir notificaciones" if app_blocked else "Bloquear notificaciones",
                lambda: on_toggle_app_blocked(app_key),
            ),
            False,
            False,
            0,
        )
        items.pack_start(
            self._menu_item(
                popover,
                "user-trash-symbolic",
                "Eliminar",
                lambda: self._on_dismiss_group(group),
                danger=True,
            ),
            False,
            False,
            0,
        )
        items.show_all()
        popover.add(items)
        button.set_popover(popover)
        self._menu = popover
        return button

    def _menu_item(
        self,
        popover: Gtk.Popover,
        icon_name: str,
        label: str,
        action: Callable[[], None],
        *,
        danger: bool = False,
    ) -> Gtk.Widget:
        button = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
        _add_classes(button, "notification-chat-menu-item")
        if danger:
            _add_classes(button, "notification-chat-menu-item-danger")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.pack_start(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU), False, False, 0)
        text = Gtk.Label(label=label, xalign=0)
        row.pack_start(text, True, True, 0)
        button.add(row)

        def activate(_button: Gtk.Button) -> None:
            popover.popdown()
            # The list rebuilds after each action; let the popover close first.
            GLib.idle_add(lambda: action() and False)

        button.connect("clicked", activate)
        return button

    def _on_leave_notify(self, widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        # Moving into the open "⋯" menu must not count as leaving the row.
        if self._menu is not None and self._menu.get_visible():
            self._cancel_group_window_open()
            return False
        return NotificationGroupRow._on_leave_notify(self, widget, event)

    def _schedule_group_window_open(self) -> None:
        if self._menu is not None and self._menu.get_visible():
            return
        NotificationGroupRow._schedule_group_window_open(self)
