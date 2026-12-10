"""Native GTK desktop chat backed by the AidyChat account APIs."""

from __future__ import annotations

import mimetypes
import hashlib
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .chat_history import ChatHideStore, plan_message_batch
from .clipboard_image import target_includes_image, uris_from_gnome_copied_files
from .cloud import AidyChatBridge
try:
    from .calls import (
        PHASE_ACTIVE,
        PHASE_CONNECTING,
        PHASE_IDLE,
        PHASE_INCOMING,
        PHASE_OUTGOING,
        NativeCall,
        has_camera,
        missing_packages,
    )
except (ImportError, ValueError):  # GStreamer itself is missing.
    NativeCall = None  # type: ignore[assignment,misc]
from .config import LinkConfig, load_config, save_config
from .focus import clear_focused_chat, write_focused_chat
from .native_auth import start_google_login
from .branding import apply_aidychat_branding
from .paths import data_dir

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}


GREEN = "#075e54"
PALE_GREEN = "#d9fdd3"
BACKGROUND = "#efeae2"


def _install_style() -> None:
    # Force dark ink on light panels. Without explicit colors, a dark GTK/Jugoo
    # theme keeps light fg → washed-out text on WhatsApp-style backgrounds.
    css = Gtk.CssProvider()
    css.load_from_data(f"""
        window.aidylink, window.aidylink * {{
            color: #111b21;
        }}
        window.aidylink {{ background: {BACKGROUND}; }}
        .link-sidebar {{ background: #f0f2f5; color: #111b21; }}
        .link-sidebar label {{ color: #111b21; }}
        .link-brand {{ background: {GREEN}; color: #ffffff; padding: 12px; font-size: 16px; font-weight: bold; }}
        .link-brand label {{ color: #ffffff; }}
        .link-brand button {{ color: #ffffff; background: transparent; border: none; box-shadow: none; }}
        .link-brand button:hover {{ background: rgba(255,255,255,0.14); border-radius: 16px; }}
        .link-contact {{ padding: 12px; border-bottom: 1px solid #e7e8ea; background: #f0f2f5; color: #111b21; }}
        .link-contact label {{ color: #111b21; }}
        .link-contact:selected, row:selected .link-contact {{ background: #d9fdd3; }}
        .link-chat-header {{ background: #f0f2f5; color: #111b21; padding: 10px; }}
        .link-chat-header label {{ color: #111b21; }}
        .link-message-area {{ background: {BACKGROUND}; }}
        .link-message-in {{ background: #ffffff; color: #111b21; border-radius: 10px; padding: 8px 11px; }}
        .link-message-in label {{ color: #111b21; }}
        .link-message-out {{ background: {PALE_GREEN}; color: #111b21; border-radius: 10px; padding: 8px 11px; }}
        .link-message-out label {{ color: #111b21; }}
        .link-muted {{ color: #667781; font-size: 10px; }}
        .link-composer {{ background: #f0f2f5; color: #111b21; padding: 10px; }}
        .link-composer entry {{ background: #ffffff; color: #111b21; caret-color: #111b21; }}
        .link-composer button {{ color: #111b21; }}
        .link-send {{ background: {GREEN}; color: #ffffff; }}
        .link-send label {{ color: #ffffff; }}
        .link-status {{ color: #667781; padding: 8px; }}
        .link-sidebar entry {{ background: #ffffff; color: #111b21; caret-color: #111b21; }}
        .link-call {{ background: #0b141a; padding: 10px 14px; }}
        .link-call, .link-call label {{ color: #e9edef; }}
        .link-call-title {{ font-size: 15px; font-weight: bold; }}
        .link-call button {{ color: #e9edef; background: #233138; border: none; box-shadow: none; border-radius: 18px; padding: 6px 14px; }}
        .link-call button:hover {{ background: #2a3942; }}
        .link-call button.link-call-hangup {{ background: #ea0038; }}
        .link-call button.link-call-accept {{ background: #00a884; }}
        .link-call button.link-call-live {{ background: #00a884; }}
        .link-call-video {{ background: #000000; }}
        button.link-ptt-live {{ background: #00a884; color: #ffffff; }}
    """.encode())
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(),
        css,
        Gtk.STYLE_PROVIDER_PRIORITY_USER,
    )


class AidyChatWindow(Gtk.Window):
    """WhatsApp-like native shell for messages and shared media."""

    def __init__(self, cfg: LinkConfig) -> None:
        super().__init__(title="AidyChat")
        self.cfg = cfg
        self.bridge = AidyChatBridge(cfg)
        self.set_default_size(1120, 740)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.get_style_context().add_class("aidylink")
        apply_aidychat_branding(self)
        _install_style()
        self._chats: list[dict[str, Any]] = []
        self._pending_notification_chat_id = 0
        self._active_chat: dict[str, Any] | None = None
        self._last_id: dict[int, int] = {}
        self._pending: list[dict[str, Any]] = []
        self._send_seq = 0
        self._hide_store = ChatHideStore(data_dir() / "hidden-messages.json")
        self._inflight = 0
        self._load_gen = 0
        # One message poll at a time. Each AidyChat request takes ~0.5 s (the
        # server closes every connection), so a new tick used to supersede the
        # load in flight and, on slow links, the chat never painted at all.
        self._msg_loading = False
        self._msg_reload = False
        # Conversations with messages the user has not seen yet (window was
        # not focused when they arrived) and mark-read calls in flight.
        self._unread_waiting: set[int] = set()
        self._marking_read: set[int] = set()
        self._refreshing_chats = False
        self._ticks = 0
        self._local_devices_window: Gtk.Window | None = None
        self._recorder: subprocess.Popen[bytes] | None = None
        self._record_path: Path | None = None
        self.call_engine = (
            NativeCall(
                self.bridge,
                on_status=self._call_status,
                on_incoming=self._confirm_incoming,
                on_finished=self._call_finished,
                on_phase=self._call_phase,
                on_video=self._call_video,
            )
            if NativeCall is not None
            else None
        )

        split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        split.set_position(340)
        self.add(split)
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.sidebar.set_size_request(280, -1)
        self.sidebar.get_style_context().add_class("link-sidebar")
        split.pack1(self.sidebar, False, False)
        # The call panel lives above the conversation, outside of it, so a
        # call (and its video) survives switching chats.
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        column.pack_start(self._build_call_panel(), False, False, 0)
        self.conversation = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        column.pack_start(self.conversation, True, True, 0)
        split.pack2(column, True, False)
        # Files dragged from AidyCExplorer (or any file manager) are sent to
        # the open conversation.
        self._enable_file_drop(self.conversation)

        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        brand.get_style_context().add_class("link-brand")
        title = Gtk.Label(label="AidyChat", xalign=0)
        title.set_hexpand(True)
        brand.pack_start(title, True, True, 0)
        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh.set_tooltip_text("Actualizar conversaciones")
        refresh.connect("clicked", lambda *_: self.refresh_chats())
        brand.pack_start(refresh, False, False, 0)
        local_devices = Gtk.Button.new_from_icon_name("network-workgroup-symbolic", Gtk.IconSize.BUTTON)
        local_devices.set_tooltip_text("Computadores en esta red")
        local_devices.connect("clicked", lambda *_: self.open_local_devices())
        brand.pack_start(local_devices, False, False, 0)
        new_chat = Gtk.Button.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON)
        new_chat.set_tooltip_text("Nueva conversación")
        new_chat.connect("clicked", lambda *_: self.open_new_chat())
        brand.pack_start(new_chat, False, False, 0)
        settings = Gtk.Button.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON)
        settings.set_tooltip_text("Cuenta AidyChat")
        settings.connect("clicked", lambda *_: self.open_account_dialog())
        brand.pack_start(settings, False, False, 0)
        self.sidebar.pack_start(brand, False, False, 0)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Buscar en tus chats")
        self.search.connect("search-changed", self._filter_chats)
        self.search.set_tooltip_text("Filtra la lista. Para hallar gente nueva usa +")
        search_box = Gtk.Box()
        search_box.set_border_width(10)
        search_box.pack_start(self.search, True, True, 0)
        self.sidebar.pack_start(search_box, False, False, 0)

        self.chat_list = Gtk.ListBox()
        self.chat_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.chat_list.connect("row-selected", self._on_chat_selected)
        self.chat_list.connect("button-press-event", self._on_chat_list_press)
        chat_scroll = Gtk.ScrolledWindow()
        chat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        chat_scroll.add(self.chat_list)
        self.sidebar.pack_start(chat_scroll, True, True, 0)
        self.sidebar_status = Gtk.Label(label="Conectando…", xalign=0)
        self.sidebar_status.get_style_context().add_class("link-status")
        self.sidebar.pack_start(self.sidebar_status, False, False, 0)

        self._show_empty_conversation()
        self.connect("key-press-event", self._on_window_paste)
        self.connect("destroy", self._on_destroy)
        self.connect("notify::is-active", self._on_active_changed)
        self.refresh_chats()
        GLib.timeout_add_seconds(2, self._tick)
        if self.call_engine is not None:
            # Opened from a "te está llamando" notification: show the ringing
            # call right away rather than after the first tick.
            GLib.idle_add(self._check_incoming_now)

    def _check_incoming_now(self) -> bool:
        if self.call_engine is not None:
            self.call_engine.check_incoming()
        return GLib.SOURCE_REMOVE

    def _show_empty_conversation(self) -> None:
        for child in self.conversation.get_children():
            self.conversation.remove(child)
        empty = Gtk.Label(label="Selecciona una conversación para empezar a chatear")
        empty.get_style_context().add_class("link-status")
        self.conversation.pack_start(empty, True, True, 0)
        self.conversation.show_all()

    def open_local_devices(self) -> None:
        if self._local_devices_window is not None:
            self._local_devices_window.present()
            return
        from .ui import AidylinkWindow

        window = AidylinkWindow(standalone=False)
        self._local_devices_window = window
        window.connect("destroy", lambda *_: setattr(self, "_local_devices_window", None))
        window.show_all()

    def _call(self, action: Callable[[], Any], done: Callable[[Any, Exception | None], None]) -> None:
        """Run network work without blocking other actions.

        The old global ``_busy`` flag silently dropped loads/sends while any
        other request was in flight — that felt like a broken WhatsApp.
        """
        self._inflight += 1

        def work() -> None:
            try:
                result = action()
                error = None
            except Exception as exc:  # network errors are displayed in the UI
                result, error = None, exc
            GLib.idle_add(finish, result, error)

        def finish(result: Any, error: Exception | None) -> bool:
            self._inflight = max(0, self._inflight - 1)
            done(result, error)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="aidylink-cloud-ui").start()

    def refresh_chats(self) -> None:
        def fetch() -> list[dict[str, Any]]:
            # Don't hit check-session + disk on every sidebar refresh.
            return self.bridge.list_chats()

        if self._refreshing_chats:
            return
        self._refreshing_chats = True
        self._call(fetch, self._chats_loaded)

    def _chats_loaded(self, chats: Any, error: Exception | None) -> None:
        self._refreshing_chats = False
        if error:
            self.sidebar_status.set_text(f"Sin conexión: {error}")
            return
        active_id = (
            int(self._active_chat.get("chat_id") or 0) if self._active_chat else 0
        )
        pending_chat_id = self._pending_notification_chat_id
        if pending_chat_id and self._hide_store.is_chat_hidden(pending_chat_id):
            self._hide_store.unhide_chat(pending_chat_id)
        normalized: list[dict[str, Any]] = []
        for chat in chats or []:
            if not isinstance(chat, dict):
                continue
            item = dict(chat)
            cid = int(item.get("chat_id") or item.get("id") or 0)
            if not cid:
                continue
            item["chat_id"] = cid
            if self._hide_store.is_chat_hidden(cid):
                # A new unread message brings the conversation back, like WhatsApp.
                if int(item.get("unread_count") or 0) > 0:
                    self._hide_store.unhide_chat(cid)
                else:
                    continue
            normalized.append(item)
        signature = [
            (
                chat["chat_id"],
                str(chat.get("username") or chat.get("contact_name") or ""),
                str(chat.get("last_message") or ""),
                int(chat.get("unread_count") or 0),
            )
            for chat in normalized
        ]
        unchanged = (
            signature == getattr(self, "_chats_signature", None)
            and not pending_chat_id
            and bool(self.chat_list.get_children())
        )
        self._chats_signature = signature
        self._chats = normalized
        if unchanged:
            # Periodic refresh with nothing new: keep rows, scroll and selection.
            return
        self.sidebar_status.set_text(f"{len(self._chats)} conversaciones · AidyChat")
        # Preserve selection without destroying the open conversation pane.
        previous = self.chat_list.get_selected_row()
        previous_id = 0
        if previous is not None:
            prev_chat = getattr(previous, "chat_data", {}) or {}
            previous_id = int(prev_chat.get("chat_id") or 0)
        for child in list(self.chat_list.get_children()):
            self.chat_list.remove(child)
        selected = None
        for chat in self._chats:
            name = str(chat.get("username") or chat.get("contact_name") or "Contacto")
            preview = str(chat.get("last_message") or "Empieza una conversación")
            if len(preview) > 58:
                preview = preview[:55] + "…"
            row = Gtk.ListBoxRow()
            row.chat_data = chat
            row.get_style_context().add_class("link-contact")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name_label = Gtk.Label(label=name, xalign=0)
            name_label.set_ellipsize(Pango.EllipsizeMode.END)
            name_label.set_hexpand(True)
            top.pack_start(name_label, True, True, 0)
            unread = int(chat.get("unread_count") or 0)
            if unread:
                badge = Gtk.Label(label=str(unread))
                badge.set_markup(f"<span foreground='white' background='{GREEN}'>{unread}</span>")
                top.pack_start(badge, False, False, 0)
            box.pack_start(top, False, False, 0)
            snippet = Gtk.Label(label=preview, xalign=0)
            snippet.get_style_context().add_class("link-muted")
            snippet.set_ellipsize(Pango.EllipsizeMode.END)
            box.pack_start(snippet, False, False, 0)
            row.add(box)
            self.chat_list.add(row)
            if chat["chat_id"] == active_id or chat["chat_id"] == previous_id:
                selected = row
        self.chat_list.show_all()
        # show_all() makes every row visible again; keep the search filter.
        if self.search.get_text():
            self._filter_chats()
        if pending_chat_id:
            pending_row = next(
                (
                    row for row in self.chat_list.get_children()
                    if int(getattr(row, "chat_data", {}).get("chat_id") or 0)
                    == pending_chat_id
                ),
                None,
            )
            if pending_row is not None:
                self._pending_notification_chat_id = 0
                selected = pending_row
            else:
                self._pending_notification_chat_id = 0
        if selected:
            # Block signal re-entry that would rebuild the conversation.
            self.chat_list.handler_block_by_func(self._on_chat_selected)
            try:
                self.chat_list.select_row(selected)
                self._active_chat = getattr(selected, "chat_data", self._active_chat)
            finally:
                self.chat_list.handler_unblock_by_func(self._on_chat_selected)
        elif (
            self._chats
            and self._active_chat is None
            and not self._pending_notification_chat_id
        ):
            self.chat_list.select_row(self.chat_list.get_row_at_index(0))
        elif (
            self._active_chat
            and int(self._active_chat.get("chat_id") or 0)
            and not selected
            and self._hide_store.is_chat_hidden(int(self._active_chat.get("chat_id") or 0))
        ):
            self._active_chat = None
            self._show_empty_conversation()

    def _filter_chats(self, *_args: object) -> None:
        query = (self.search.get_text() or "").strip().casefold()
        for row in self.chat_list.get_children():
            chat = getattr(row, "chat_data", {})
            name = str(chat.get("username") or "").casefold()
            row.set_visible(not query or query in name)

    def _on_chat_list_press(self, listbox: Gtk.ListBox, event: Gdk.EventButton) -> bool:
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        row = listbox.get_row_at_y(int(event.y))
        if row is None:
            return False
        chat = getattr(row, "chat_data", None)
        if not isinstance(chat, dict):
            return False
        listbox.select_row(row)
        menu = Gtk.Menu()
        delete_item = Gtk.MenuItem(label="Eliminar conversación")
        delete_item.connect(
            "activate",
            lambda *_args, target=dict(chat): self._delete_conversation(target),
        )
        menu.append(delete_item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _delete_conversation(self, chat: dict[str, Any]) -> None:
        chat_id = int(chat.get("chat_id") or chat.get("id") or 0)
        if not chat_id:
            return
        name = str(chat.get("username") or chat.get("contact_name") or "este contacto")
        if not self._confirm(
            f"¿Eliminar la conversación con {name}?",
            "Desaparece de tu lista en este AidyChat. Si te escriben de nuevo, vuelve a aparecer.",
        ):
            return
        watermark = max(
            self._last_id.get(chat_id, 0),
            self._hide_store.cleared_before(chat_id),
        )
        for key in ("last_message_id", "last_id", "message_id"):
            try:
                watermark = max(watermark, int(chat.get(key) or 0))
            except (TypeError, ValueError):
                continue
        if (
            self._active_chat
            and int(self._active_chat.get("chat_id") or 0) == chat_id
            and hasattr(self, "message_box")
        ):
            visible = max(
                (
                    int(getattr(child, "aidy_message_id", 0) or 0)
                    for child in self.message_box.get_children()
                ),
                default=0,
            )
            watermark = max(watermark, visible)
        self._hide_store.hide_chat(chat_id, through_message_id=watermark)
        self._pending = [
            item for item in self._pending if int(item.get("chat_id") or 0) != chat_id
        ]
        self._last_id.pop(chat_id, None)
        if self._active_chat and int(self._active_chat.get("chat_id") or 0) == chat_id:
            self._active_chat = None
            self._show_empty_conversation()
        self._chats = [item for item in self._chats if int(item.get("chat_id") or 0) != chat_id]
        for child in list(self.chat_list.get_children()):
            row_chat = getattr(child, "chat_data", {}) or {}
            if int(row_chat.get("chat_id") or 0) == chat_id:
                self.chat_list.remove(child)
        self.sidebar_status.set_text(f"Conversación con {name} eliminada")

    def open_notification_target(self, target: str) -> None:
        """Open the cloud conversation identified by a notification."""
        if not target.startswith("cloud:"):
            return
        try:
            chat_id = int(target[6:])
        except ValueError:
            return
        if chat_id <= 0:
            return
        if self.search.get_text():
            self.search.set_text("")
        row = next(
            (
                row for row in self.chat_list.get_children()
                if int(getattr(row, "chat_data", {}).get("chat_id") or 0) == chat_id
            ),
            None,
        )
        if row is not None:
            self.chat_list.select_row(row)
        else:
            self._pending_notification_chat_id = chat_id
            self.refresh_chats()

    def _on_chat_selected(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        chat = getattr(row, "chat_data", None)
        if not isinstance(chat, dict):
            return
        chat_id = int(chat.get("chat_id") or chat.get("id") or 0)
        if not chat_id:
            self.sidebar_status.set_text("Ese chat no tiene id válido")
            return
        # Avoid rebuilding the whole pane if the same chat is re-selected
        # (ListBox fires again after refresh_chats).
        if (
            self._active_chat
            and int(self._active_chat.get("chat_id") or 0) == chat_id
            and hasattr(self, "message_box")
        ):
            self._active_chat = chat
            return
        chat = dict(chat)
        chat["chat_id"] = chat_id
        self._active_chat = chat
        self._last_id[chat_id] = 0
        self._build_conversation(chat)
        self.sidebar_status.set_text(f"Cargando chat con {chat.get('username') or 'contacto'}…")
        self._load_messages(initial=True)

    def _build_conversation(self, chat: dict[str, Any]) -> None:
        for child in self.conversation.get_children():
            self.conversation.remove(child)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.get_style_context().add_class("link-chat-header")
        name = Gtk.Label(label=str(chat.get("username") or "Contacto"), xalign=0)
        name.set_hexpand(True)
        header.pack_start(name, True, True, 0)
        self.call_audio = Gtk.Button.new_from_icon_name("call-start-symbolic", Gtk.IconSize.BUTTON)
        self.call_audio.set_tooltip_text("Llamada de voz")
        self.call_audio.connect("clicked", lambda *_: self._start_call("audio"))
        header.pack_start(self.call_audio, False, False, 0)
        self.call_video = Gtk.Button.new_from_icon_name("camera-video-symbolic", Gtk.IconSize.BUTTON)
        self.call_video.set_tooltip_text("Videollamada")
        self.call_video.connect("clicked", lambda *_: self._start_call("video"))
        header.pack_start(self.call_video, False, False, 0)
        self.ptt_button = Gtk.Button(label="Intercomunicador")
        self.ptt_button.set_image(
            Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic", Gtk.IconSize.BUTTON)
        )
        self.ptt_button.set_always_show_image(True)
        self.ptt_button.set_tooltip_text(
            "Intercomunicador: pulsa para conectar y mantén pulsado para hablar"
        )
        self._connect_ptt(self.ptt_button)
        header.pack_start(self.ptt_button, False, False, 0)
        clear_chat = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
        clear_chat.set_tooltip_text("Eliminar todos los mensajes")
        clear_chat.connect("clicked", lambda *_: self._clear_conversation())
        header.pack_start(clear_chat, False, False, 0)
        self.conversation.pack_start(header, False, False, 0)

        self.message_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.message_box.set_border_width(16)
        self.message_scroll = Gtk.ScrolledWindow()
        self.message_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.message_scroll.set_vexpand(True)
        self.message_scroll.add_with_viewport(self.message_box)
        self.message_scroll.get_style_context().add_class("link-message-area")
        self.message_box.get_style_context().add_class("link-message-area")
        # GTK delivers drops to the widget under the cursor, not the parent.
        self._enable_file_drop(self.message_scroll)
        self._enable_file_drop(self.message_box)
        self.conversation.pack_start(self.message_scroll, True, True, 0)

        composer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        composer.get_style_context().add_class("link-composer")
        self._enable_file_drop(composer)
        attach = Gtk.Button.new_from_icon_name("mail-attachment-symbolic", Gtk.IconSize.BUTTON)
        attach.set_tooltip_text("Adjuntar archivo, imagen o audio")
        attach.connect("clicked", lambda *_: self._choose_attachment())
        composer.pack_start(attach, False, False, 0)
        self.record_button = Gtk.Button.new_from_icon_name("audio-input-microphone-symbolic", Gtk.IconSize.BUTTON)
        self.record_button.set_tooltip_text("Grabar audio: pulsa para iniciar y otra vez para enviar")
        self.record_button.connect("clicked", lambda *_: self._toggle_recording())
        composer.pack_start(self.record_button, False, False, 0)
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Escribe un mensaje")
        self.entry.set_tooltip_text("Ctrl+V pega una imagen o archivo del portapapeles")
        self.entry.set_activates_default(False)
        self.entry.connect("key-press-event", self._on_composer_paste)
        self.entry.connect("activate", lambda *_: self._send_text())
        # The entry takes text drops itself; files dropped on it are sent too.
        self.entry.drag_dest_add_uri_targets()
        self.entry.connect("drag-drop", self._on_entry_drag_drop)
        self.entry.connect("drag-data-received", self._on_files_dropped)
        composer.pack_start(self.entry, True, True, 0)
        send = Gtk.Button(label="Enviar")
        send.get_style_context().add_class("link-send")
        send.connect("clicked", lambda *_: self._send_text())
        composer.pack_start(send, False, False, 0)
        self.conversation.pack_start(composer, False, False, 0)
        self.conversation.show_all()
        if self.call_engine is not None and self.call_engine.busy:
            self._refresh_call_panel()  # the new header shows the call state

    def _load_messages(self, *, initial: bool = False) -> None:
        chat = self._active_chat
        if not chat:
            return
        chat_id = int(chat.get("chat_id") or chat.get("id") or 0)
        if not chat_id:
            return
        if not initial and self._msg_loading:
            self._msg_reload = True  # run again once the current load lands
            return
        if initial:
            self._load_gen += 1  # orphan loads of the previous conversation
            self._msg_reload = False
        since_id = 0 if initial else self._last_id.get(chat_id, 0)
        gen = self._load_gen
        self._msg_loading = True
        self._call(
            lambda: self.bridge.get_messages(chat_id, since_id=since_id),
            lambda data, error: self._messages_loaded(chat_id, data, error, initial, gen),
        )

    def _messages_loaded(
        self,
        chat_id: int,
        data: Any,
        error: Exception | None,
        initial: bool,
        gen: int,
    ) -> None:
        if gen != self._load_gen:
            return
        self._msg_loading = False
        if self._msg_reload:
            self._msg_reload = False
            GLib.timeout_add(150, lambda: self._load_messages() or GLib.SOURCE_REMOVE)
        if error:
            self.sidebar_status.set_text(f"No se pudieron cargar mensajes: {error}")
            return
        if not self._active_chat or int(self._active_chat.get("chat_id") or 0) != chat_id:
            return
        if not hasattr(self, "message_box"):
            return
        messages = data.get("messages") if isinstance(data, dict) else []
        if not isinstance(messages, list):
            messages = []
        if initial:
            for child in list(self.message_box.get_children()):
                self.message_box.remove(child)
            self._last_id[chat_id] = 0
        my_id = int(self.cfg.cloud.peer_user_ids.get("self") or 0)
        if not my_id:
            # Resolve once in background without blocking the bubble render.
            self._call(self.bridge.refresh_self_id, lambda *_: None)
            my_id = int(self.cfg.cloud.peer_user_ids.get("self") or 0)
        steps, cursor, forgotten = plan_message_batch(
            messages,
            pending=self._pending,
            my_id=my_id,
            chat_id=chat_id,
            hidden=self._hide_store.hidden_ids(chat_id),
            cleared_before=self._hide_store.cleared_before(chat_id),
            last_id=0 if initial else self._last_id.get(chat_id, 0),
            initial=initial,
        )
        self._last_id[chat_id] = cursor
        for mid, purge in forgotten:
            self._hide_store.hide(chat_id, mid)
            if purge:
                self._purge_remote(mid)
        shown = 0
        fresh = 0
        for action, msg, pending_item in steps:
            if action == "replace":
                row = (pending_item or {}).get("row")
                if row is not None and row.get_parent() is not None:
                    self._adopt_message(row, msg)
                    shown += 1
                    continue
            self._append_message(msg, my_id)
            shown += 1
            fresh += 1
        incoming_unread = any(
            isinstance(msg, dict)
            and int(msg.get("sender_id") or 0) != my_id
            and not msg.get("is_read")
            for msg in messages
        )
        if initial and int(self._active_chat.get("unread_count") or 0) > 0:
            incoming_unread = True
        if incoming_unread:
            # Opening the conversation is reading it. Later messages count as
            # read only while the window has focus; otherwise wait for it.
            if initial or self.is_active():
                self._mark_read(chat_id)
            else:
                self._unread_waiting.add(chat_id)
        name = str(self._active_chat.get("username") or "chat")
        if initial:
            self.sidebar_status.set_text(
                f"{name} · {shown} mensaje(s)" if shown else f"{name} · sin mensajes aún"
            )
        elif fresh:
            self.sidebar_status.set_text(f"{name} · {fresh} nuevo(s)")
        if shown or initial:
            GLib.idle_add(self._scroll_to_end)

    def _adopt_message(self, row: Gtk.Widget, msg: dict[str, Any]) -> None:
        """Keep the optimistic bubble and attach the server id to it."""
        mid = int(msg.get("id") or 0)
        stored = getattr(row, "aidy_msg", None)
        if isinstance(stored, dict):
            stored["id"] = mid
            if msg.get("sender_id") is not None:
                stored["sender_id"] = msg.get("sender_id")
            if msg.get("created_at"):
                stored["created_at"] = msg.get("created_at")
        else:
            row.aidy_msg = dict(msg)
        row.aidy_message_id = mid

    def _append_message(self, msg: dict[str, Any], my_id: int) -> Gtk.Widget:
        mine = int(msg.get("sender_id") or -1) == my_id
        align = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        align.set_halign(Gtk.Align.END if mine else Gtk.Align.START)
        align.aidy_msg = msg
        align.aidy_message_id = int(msg.get("id") or 0)
        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        hit = Gtk.EventBox()
        hit.set_margin_start(20)
        hit.set_margin_end(20)
        hit.set_margin_top(2)
        hit.set_margin_bottom(2)
        hit.get_style_context().add_class("link-message-out" if mine else "link-message-in")
        kind = str(msg.get("message_type") or "text")
        content = str(msg.get("content") or "")
        media_url = str(msg.get("media_url") or "")
        if kind == "text" or (content and kind not in ("image", "video", "audio", "document", "file")):
            label = Gtk.Label(label=content, xalign=0)
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(48)
            label.set_selectable(True)
            label.connect(
                "button-press-event",
                lambda _w, event, row=align: self._on_message_press(event, row),
            )
            bubble.pack_start(label, False, False, 0)
        if media_url:
            filename = content.strip() or Path(media_url.split("?", 1)[0]).name or "archivo"
            if self._is_image_message(kind, media_url, filename):
                preview = Gtk.Label(label="Cargando imagen…", xalign=0)
                bubble.pack_start(preview, False, False, 0)
                self._load_image(media_url, preview, bubble, filename)
            else:
                label_text = {
                    "video": "▶ Video",
                    "audio": "▶ Reproducir audio",
                    "document": "📎 Abrir archivo",
                    "file": "📎 Abrir archivo",
                }.get(kind, f"📎 {filename}")
                button = Gtk.Button(label=label_text)
                button.set_halign(Gtk.Align.START)
                button.connect(
                    "clicked",
                    lambda *_args, url=media_url, name=filename: self._download_and_open(url, name),
                )
                bubble.pack_start(button, False, False, 0)
                bubble.pack_start(
                    self._media_action_row(media_url, filename),
                    False,
                    False,
                    0,
                )
        created = str(msg.get("created_at") or "")
        stamp = created[11:16] if len(created) >= 16 else ""
        if stamp:
            meta = Gtk.Label(label=stamp, xalign=1)
            meta.get_style_context().add_class("link-muted")
            bubble.pack_start(meta, False, False, 0)
        hit.add(bubble)
        hit.connect(
            "button-press-event",
            lambda _w, event, row=align: self._on_message_press(event, row),
        )
        align.pack_start(hit, False, False, 0)
        self.message_box.pack_start(align, False, False, 0)
        align.show_all()
        return align

    def _on_message_press(self, event: Gdk.EventButton, row: Gtk.Widget) -> bool:
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 3:
            return False
        msg = getattr(row, "aidy_msg", None)
        if not isinstance(msg, dict):
            return False
        text = str(msg.get("content") or "")
        menu = Gtk.Menu()
        if text.strip():
            copy_item = Gtk.MenuItem(label="Copiar mensaje")
            copy_item.connect("activate", lambda *_args, value=text: self._copy_text(value))
            menu.append(copy_item)
        delete_item = Gtk.MenuItem(label="Borrar mensaje")
        delete_item.connect("activate", lambda *_args, target=row: self._delete_message(target))
        menu.append(delete_item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _copy_text(self, text: str) -> None:
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        value = (text or "").strip()
        if not value:
            self.sidebar_status.set_text("Nada que copiar")
            return
        clip.set_text(value, -1)
        self.sidebar_status.set_text("Mensaje copiado")

    @staticmethod
    def _is_image_message(kind: str, media_url: str, filename: str) -> bool:
        if kind == "image":
            return True
        tip = Path((filename or media_url).split("?", 1)[0]).suffix.lower()
        return tip in _IMAGE_SUFFIXES

    def _media_cache_path(self, media_url: str, filename: str = "") -> Path:
        tip = Path((filename or media_url).split("?", 1)[0]).suffix.lower()
        if tip not in _IMAGE_SUFFIXES and tip not in {
            ".mp4",
            ".webm",
            ".mkv",
            ".mp3",
            ".ogg",
            ".wav",
            ".m4a",
            ".pdf",
            ".doc",
            ".docx",
            ".xls",
            ".xlsx",
            ".zip",
            ".txt",
        }:
            tip = Path(media_url.split("?", 1)[0]).suffix[:12] or ".bin"
        digest = hashlib.sha256(media_url.encode()).hexdigest()
        folder = data_dir() / "media"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{digest}{tip}"

    def _media_action_row(self, media_url: str, filename: str, *, local: Path | None = None) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_halign(Gtk.Align.START)
        open_btn = Gtk.Button(label="Abrir")
        save_btn = Gtk.Button(label="Guardar…")
        open_btn.set_relief(Gtk.ReliefStyle.NONE)
        save_btn.set_relief(Gtk.ReliefStyle.NONE)
        if local is not None:
            open_btn.connect("clicked", lambda *_: self._open_local(local))
            save_btn.connect("clicked", lambda *_: self._save_local_as(local, filename))
        else:
            open_btn.connect(
                "clicked",
                lambda *_args, url=media_url, name=filename: self._download_and_open(url, name),
            )
            save_btn.connect(
                "clicked",
                lambda *_args, url=media_url, name=filename: self._download_and_save(url, name),
            )
        row.pack_start(open_btn, False, False, 0)
        row.pack_start(save_btn, False, False, 0)
        return row

    def _load_image(self, media_url: str, label: Gtk.Label, bubble: Gtk.Box, filename: str = "") -> None:
        cache = self._media_cache_path(media_url, filename)

        def work() -> None:
            try:
                local = cache if cache.is_file() and cache.stat().st_size > 0 else self.bridge.download_media(media_url, cache)
            except Exception as exc:
                GLib.idle_add(label.set_text, f"No se pudo cargar la imagen: {exc}")
                return
            # Decoding a phone photo takes 100+ ms: never on the GTK thread.
            try:
                pixbuf: Any = _thumbnail_pixbuf(local)
            except Exception as exc:
                pixbuf = exc
            GLib.idle_add(self._show_image, local, label, bubble, filename or cache.name, pixbuf)

        _IMAGE_POOL.submit(work)

    def _show_image(
        self,
        path: Path,
        label: Gtk.Label,
        bubble: Gtk.Box,
        filename: str = "",
        pixbuf: Any = None,
    ) -> bool:
        if label.get_parent() is not bubble:
            return GLib.SOURCE_REMOVE  # conversation was closed meanwhile
        try:
            if isinstance(pixbuf, Exception):
                raise pixbuf
            if pixbuf is None:
                pixbuf = _thumbnail_pixbuf(path)
            widget = Gtk.Image.new_from_pixbuf(pixbuf)
            # Gtk.Image does not receive clicks reliably — wrap in EventBox.
            hit = Gtk.EventBox()
            hit.add(widget)
            hit.set_visible_window(False)
            hit.set_tooltip_text("Clic para abrir · usa Guardar… para copiarla")
            hit.connect(
                "button-press-event",
                lambda _w, event, p=path: (
                    self._open_local(p) or True
                    if event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.DOUBLE_BUTTON_PRESS)
                    and event.button == 1
                    else False
                ),
            )
            bubble.remove(label)
            bubble.pack_start(hit, False, False, 0)
            bubble.pack_start(self._media_action_row("", filename, local=path), False, False, 0)
            bubble.show_all()
        except Exception as exc:
            label.set_text(f"No se pudo mostrar la imagen: {exc}")
            actions = self._media_action_row("", filename or path.name, local=path)
            bubble.pack_start(actions, False, False, 0)
            actions.show_all()
        return GLib.SOURCE_REMOVE

    def _download_and_open(self, media_url: str, filename: str = "") -> None:
        cache = self._media_cache_path(media_url, filename)

        def work() -> None:
            try:
                local = cache if cache.is_file() and cache.stat().st_size > 0 else self.bridge.download_media(media_url, cache)
                GLib.idle_add(self._open_local, local)
            except Exception as exc:
                GLib.idle_add(self.sidebar_status.set_text, f"No se pudo abrir: {exc}")

        threading.Thread(target=work, daemon=True, name="aidylink-media-open").start()

    def _download_and_save(self, media_url: str, filename: str = "") -> None:
        cache = self._media_cache_path(media_url, filename)

        def work() -> None:
            try:
                local = cache if cache.is_file() and cache.stat().st_size > 0 else self.bridge.download_media(media_url, cache)
                GLib.idle_add(self._save_local_as, local, filename or local.name)
            except Exception as exc:
                GLib.idle_add(self.sidebar_status.set_text, f"No se pudo descargar: {exc}")

        threading.Thread(target=work, daemon=True, name="aidylink-media-save").start()

    def _save_local_as(self, path: Path, filename: str = "") -> bool:
        dialog = Gtk.FileChooserDialog(
            title="Guardar archivo",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE,
            Gtk.ResponseType.OK,
        )
        dialog.set_do_overwrite_confirmation(True)
        suggested = filename or path.name or "archivo"
        downloads = Path.home() / "Downloads"
        if downloads.is_dir():
            dialog.set_current_folder(str(downloads))
        dialog.set_current_name(suggested)
        response = dialog.run()
        dest = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not dest:
            return GLib.SOURCE_REMOVE
        try:
            shutil.copy2(path, dest)
            self.sidebar_status.set_text(f"Guardado en {dest}")
        except OSError as exc:
            self.sidebar_status.set_text(f"No se pudo guardar: {exc}")
        return GLib.SOURCE_REMOVE

    def _open_local(self, path: Path) -> bool:
        target = Path(path)
        if not target.is_file():
            self.sidebar_status.set_text(f"Archivo no encontrado: {target}")
            return GLib.SOURCE_REMOVE
        opener = shutil_which("xdg-open") or shutil.which("xdg-open")
        if not opener:
            self.sidebar_status.set_text(f"Archivo en {target} (sin xdg-open)")
            return GLib.SOURCE_REMOVE
        try:
            subprocess.Popen(
                [opener, str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.sidebar_status.set_text(f"Abriendo {target.name}")
        except OSError as exc:
            self.sidebar_status.set_text(f"No se pudo abrir: {exc}")
        return GLib.SOURCE_REMOVE

    def _scroll_to_end(self) -> bool:
        adjustment = self.message_scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_upper())
        return GLib.SOURCE_REMOVE

    def _send_text(self) -> None:
        if not self._active_chat:
            return
        text = (self.entry.get_text() or "").strip()
        if not text:
            return
        chat_id = int(self._active_chat.get("chat_id") or 0)
        my_id = int(self.cfg.cloud.peer_user_ids.get("self") or 0)
        self.entry.set_text("")
        self._send_seq += 1
        token = self._send_seq
        # Optimistic bubble while the POST is in flight. The server copy
        # replaces this row instead of painting a second one.
        if my_id and hasattr(self, "message_box"):
            row = self._append_message(
                {
                    "id": 0,
                    "sender_id": my_id,
                    "content": text,
                    "message_type": "text",
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                },
                my_id,
            )
            self._pending.append(
                {
                    "token": token,
                    "chat_id": chat_id,
                    "content": text,
                    "kind": "text",
                    "row": row,
                    "dropped": False,
                    "purge": False,
                }
            )
            GLib.idle_add(self._scroll_to_end)
        self._call(
            lambda: self.bridge.send_chat_message(chat_id, text),
            lambda _data, error, sent_token=token, sent_text=text: self._message_sent(
                error, token=sent_token, text=sent_text
            ),
        )

    def _message_sent(self, error: Exception | None, *, token: int, text: str) -> None:
        if hasattr(self, "entry"):
            self.entry.set_sensitive(True)
        if error:
            self._drop_pending(token, remove_row=True)
            if hasattr(self, "entry") and not (self.entry.get_text() or "").strip():
                self.entry.set_text(text)
            self.sidebar_status.set_text(f"No se pudo enviar: {error}")
            return
        # Pull the server id in the background. The optimistic row stays.
        self._load_messages()

    def _drop_pending(self, token: int, *, remove_row: bool) -> None:
        kept: list[dict[str, Any]] = []
        for item in self._pending:
            if int(item.get("token") or 0) != token:
                kept.append(item)
                continue
            row = item.get("row")
            if remove_row and row is not None and row.get_parent() is not None:
                row.get_parent().remove(row)
        self._pending = kept

    def _delete_message(self, row: Gtk.Widget) -> None:
        msg = getattr(row, "aidy_msg", None)
        if not isinstance(msg, dict) or not self._active_chat:
            return
        if not self._confirm(
            "¿Borrar este mensaje?",
            "Se quita de esta conversación. Si lo enviaste tú, también se borra en el servidor y el otro contacto lo pierde al reabrir el chat.",
        ):
            return
        chat_id = int(self._active_chat.get("chat_id") or 0)
        mid = int(msg.get("id") or 0)
        my_id = int(self.cfg.cloud.peer_user_ids.get("self") or 0)
        mine = int(msg.get("sender_id") or -1) == my_id and my_id != 0
        if mid:
            self._hide_store.hide(chat_id, mid)
            if mine:
                self._purge_remote(mid)
        else:
            for item in self._pending:
                if item.get("row") is row:
                    item["dropped"] = True
                    item["purge"] = mine or my_id != 0
                    break
        parent = row.get_parent()
        if parent is not None:
            parent.remove(row)
        self.sidebar_status.set_text("Mensaje eliminado")

    def _purge_remote(self, message_id: int) -> None:
        self._call(
            lambda: self.bridge.delete_message(message_id),
            lambda _data, error, mid=message_id: self._purge_done(mid, error),
        )

    def _purge_done(self, message_id: int, error: Exception | None) -> None:
        if error:
            self.sidebar_status.set_text(f"Oculto aquí. El servidor no borró {message_id}: {error}")

    def _clear_conversation(self) -> None:
        if not self._active_chat or not hasattr(self, "message_box"):
            return
        chat_id = int(self._active_chat.get("chat_id") or 0)
        if not chat_id:
            return
        visible = max(
            (int(getattr(child, "aidy_message_id", 0) or 0) for child in self.message_box.get_children()),
            default=0,
        )
        watermark = max(self._last_id.get(chat_id, 0), visible)
        pending = any(int(item.get("chat_id") or 0) == chat_id for item in self._pending)
        if watermark <= 0 and not pending and not self.message_box.get_children():
            self.sidebar_status.set_text("No hay mensajes para eliminar")
            return
        if not self._confirm(
            "¿Eliminar todos los mensajes de esta conversación?",
            "Se ocultan en este AidyChat. La otra persona conserva los que ya recibió.",
        ):
            return
        if watermark > 0:
            self._hide_store.clear_through(chat_id, watermark)
        for item in self._pending:
            if int(item.get("chat_id") or 0) == chat_id:
                item["dropped"] = True
                item["purge"] = False
        for child in list(self.message_box.get_children()):
            self.message_box.remove(child)
        self.sidebar_status.set_text("Conversación limpia")

    def _confirm(self, text: str, secondary: str) -> bool:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=text,
        )
        dialog.format_secondary_text(secondary)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Eliminar", Gtk.ResponseType.OK)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    @staticmethod
    def _is_paste_shortcut(event: Gdk.EventKey) -> bool:
        if event.type != Gdk.EventType.KEY_PRESS:
            return False
        if not (event.state & Gdk.ModifierType.CONTROL_MASK):
            return False
        if event.state & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.MOD1_MASK):
            return False
        return event.keyval in (Gdk.KEY_v, Gdk.KEY_V)

    def _on_composer_paste(self, _entry: Gtk.Entry, event: Gdk.EventKey) -> bool:
        if not self._is_paste_shortcut(event):
            return False
        return self._paste_clipboard_media()

    def _on_window_paste(self, _window: Gtk.Window, event: Gdk.EventKey) -> bool:
        if not self._is_paste_shortcut(event):
            return False
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.TextView)):
            return False
        return self._paste_clipboard_media()

    def _paste_clipboard_media(self) -> bool:
        """Send files/images from the clipboard. Leave real text for normal paste."""
        if not self._active_chat:
            return False
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        names = _clipboard_target_names(clip)
        bases = {name.split(";", 1)[0].strip().lower() for name in names}
        offers_uri = "text/uri-list" in bases or "x-special/gnome-copied-files" in bases
        # AidyCExplorer / Nautilus copy → send every local file, not only images.
        if offers_uri or not names:
            uris = list(clip.wait_for_uris() or [])
            if not uris and "x-special/gnome-copied-files" in bases:
                uris = _uris_from_gnome_clipboard(clip)
            paths = _local_paths(uris)
            files = [path for path in paths if path.is_file()]
            if files:
                GLib.idle_add(self._send_dropped_files, files)
                return True
            if paths:
                self.sidebar_status.set_text("Solo se pueden enviar archivos, no carpetas")
                return True
        found = self._take_clipboard_image(names)
        if found is None:
            return False
        path, cleanup = found
        if path is None:
            return True
        if not self._confirm_send_image(path):
            if cleanup:
                path.unlink(missing_ok=True)
            return True
        self._upload_and_send(path, cleanup=cleanup)
        return True

    def _take_clipboard_image(self, names: list[str] | None = None) -> tuple[Path | None, bool] | None:
        """Return (file, delete_after_send) when the clipboard holds pixel image data.

        None means the clipboard is text or something else, so the normal paste
        should run. A path of None means an image was there but could not be read.
        """
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        if names is None:
            names = _clipboard_target_names(clip)
        offers_image = target_includes_image(names)
        if names and not offers_image:
            return None
        if not names and not clip.wait_is_image_available():
            return None
        image = clip.wait_for_image()
        if image is not None:
            return self._write_clipboard_pixbuf(image)
        raw = _clipboard_image_bytes(clip, names)
        if raw is None:
            self.sidebar_status.set_text("No se pudo leer la imagen del portapapeles")
            return None, False
        payload, suffix = raw
        path = _capture_path(suffix)
        try:
            path.write_bytes(payload)
        except OSError as exc:
            path.unlink(missing_ok=True)
            self.sidebar_status.set_text(f"No se pudo pegar la imagen: {exc}")
            return None, False
        return path, True

    def _write_clipboard_pixbuf(self, image: Any) -> tuple[Path | None, bool]:
        path = _capture_path(".png")
        try:
            image.savev(str(path), "png", [], [])
        except Exception as exc:
            path.unlink(missing_ok=True)
            self.sidebar_status.set_text(f"No se pudo pegar la imagen: {exc}")
            return None, False
        return path, True

    def _confirm_send_image(self, path: Path) -> bool:
        dialog = Gtk.Dialog(title="Enviar imagen", transient_for=self, modal=True)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Enviar", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        box.pack_start(
            Gtk.Label(label="Imagen del portapapeles", xalign=0),
            False,
            False,
            0,
        )
        try:
            from gi.repository import GdkPixbuf

            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
            width, height = pixbuf.get_width(), pixbuf.get_height()
            ratio = min(1.0, 420 / max(width, 1), 320 / max(height, 1))
            if ratio < 1.0:
                pixbuf = pixbuf.scale_simple(
                    max(1, int(width * ratio)),
                    max(1, int(height * ratio)),
                    GdkPixbuf.InterpType.BILINEAR,
                )
            box.pack_start(Gtk.Image.new_from_pixbuf(pixbuf), False, False, 0)
        except Exception:
            box.pack_start(Gtk.Label(label=path.name, xalign=0), False, False, 0)
        dialog.show_all()
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def _enable_file_drop(self, widget: Gtk.Widget) -> None:
        widget.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        widget.drag_dest_add_uri_targets()
        widget.connect("drag-data-received", self._on_files_dropped)

    def _on_entry_drag_drop(self, widget: Gtk.Entry, context: Gdk.DragContext, _x, _y, time: int) -> bool:
        uri_list = Gdk.Atom.intern("text/uri-list", False)
        if uri_list not in context.list_targets():
            return False
        widget.drag_get_data(context, uri_list, time)
        return True

    def _on_files_dropped(self, widget, context, _x, _y, data: Gtk.SelectionData, _info, time: int) -> None:
        paths = _local_paths(list(data.get_uris() or []))
        if not paths:
            return  # plain text: let the entry insert it
        widget.stop_emission_by_name("drag-data-received")
        Gtk.drag_finish(context, True, False, time)
        # Leave the drag before showing a dialog.
        GLib.idle_add(self._send_dropped_files, paths)

    def _send_dropped_files(self, paths: list[Path]) -> bool:
        if not self._active_chat:
            self.sidebar_status.set_text("Abre una conversación para enviar archivos")
            return GLib.SOURCE_REMOVE
        files = [path for path in paths if path.is_file()]
        skipped = len(paths) - len(files)
        if not files:
            self.sidebar_status.set_text("Solo se pueden enviar archivos, no carpetas")
            return GLib.SOURCE_REMOVE
        contact = str(self._active_chat.get("username") or "este chat")
        names = ", ".join(path.name for path in files[:5]) + ("…" if len(files) > 5 else "")
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=f"¿Enviar {len(files)} archivo(s) a {contact}?",
        )
        detail = names
        if skipped:
            detail += f"\n(Se omiten {skipped} carpeta(s))"
        dialog.format_secondary_text(detail)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Enviar", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            for path in files:
                self._upload_and_send(path)
        return GLib.SOURCE_REMOVE

    def _choose_attachment(self) -> None:
        if not self._active_chat:
            return
        dialog = Gtk.FileChooserDialog(
            title="Adjuntar a AidyLink",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Enviar", Gtk.ResponseType.OK)
        response = dialog.run()
        path = Path(dialog.get_filename()) if response == Gtk.ResponseType.OK and dialog.get_filename() else None
        dialog.destroy()
        if path:
            self._upload_and_send(path)

    def _upload_and_send(self, path: Path, *, cleanup: bool = False) -> None:
        mime = mimetypes.guess_type(path.name)[0] or ""
        kind = "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "audio" if mime.startswith("audio/") else "document"
        chat_id = int(self._active_chat.get("chat_id") or 0)
        self.sidebar_status.set_text(f"Subiendo {path.name}…")

        def work() -> None:
            try:
                media = self.bridge.upload_media(path, file_type=kind)
                result = self.bridge.send_chat_message(chat_id, path.name, message_type=kind, media_url=media["url"])
                error = None
            except Exception as exc:
                result, error = None, exc
            if cleanup:
                path.unlink(missing_ok=True)
            GLib.idle_add(self._media_sent, result, error, path.name)

        threading.Thread(target=work, daemon=True, name="aidylink-media-upload").start()

    def _media_sent(self, _result: Any, error: Exception | None, filename: str) -> bool:
        if error:
            self.sidebar_status.set_text(f"No se pudo enviar {filename}: {error}")
        else:
            self.sidebar_status.set_text(f"Archivo enviado: {filename}")
            self._load_messages()
        return GLib.SOURCE_REMOVE

    def _toggle_recording(self) -> None:
        if self._recorder:
            self._recorder.terminate()
            self._recorder.wait(timeout=3)
            self._recorder = None
            self.record_button.set_label("Enviando audio…")
            path, self._record_path = self._record_path, None
            if path and path.exists() and path.stat().st_size:
                self._upload_and_send(path)
            self.record_button.set_label("")
            self.record_button.set_image(Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic", Gtk.IconSize.BUTTON))
            return
        recorder = shutil_which("pw-record")
        if not recorder:
            self.sidebar_status.set_text("No se encontró pw-record para grabar audio")
            return
        target = data_dir() / f"audio-{int(time.time())}.wav"
        try:
            self._recorder = subprocess.Popen(
                [recorder, "--format", "s16", "--rate", "24000", "--channels", "1", str(target)]
            )
            self._record_path = target
            self.record_button.set_label("Detener y enviar")
            self.sidebar_status.set_text("Grabando… pulsa de nuevo para finalizar")
        except OSError as exc:
            self.sidebar_status.set_text(f"No se pudo grabar: {exc}")

    # ------------------------------------------------------------------ calls
    def _build_call_panel(self) -> Gtk.Widget:
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.get_style_context().add_class("link-call")
        panel.set_no_show_all(True)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.call_title = Gtk.Label(label="", xalign=0)
        self.call_title.get_style_context().add_class("link-call-title")
        self.call_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.call_detail = Gtk.Label(label="", xalign=0)
        self.call_detail.set_ellipsize(Pango.EllipsizeMode.END)
        texts.pack_start(self.call_title, False, False, 0)
        texts.pack_start(self.call_detail, False, False, 0)
        top.pack_start(texts, True, True, 0)

        def button(label: str, icon: str, css: str = "") -> Gtk.Button:
            widget = Gtk.Button(label=label)
            widget.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
            widget.set_always_show_image(True)
            if css:
                widget.get_style_context().add_class(css)
            return widget

        self.call_accept = button("Contestar", "call-start-symbolic", "link-call-accept")
        self.call_accept.connect("clicked", lambda *_: self._answer_call(True))
        self.call_decline = button("Rechazar", "call-stop-symbolic", "link-call-hangup")
        self.call_decline.connect("clicked", lambda *_: self._answer_call(False))
        self.call_talk = button("Mantén para hablar", "audio-input-microphone-symbolic")
        self.call_talk.set_tooltip_text("Mantén pulsado (o la barra espaciadora) para hablar")
        self._connect_ptt(self.call_talk)
        self.call_mute = Gtk.ToggleButton(label="Silenciar")
        self.call_mute.set_image(
            Gtk.Image.new_from_icon_name("microphone-sensitivity-muted-symbolic", Gtk.IconSize.BUTTON)
        )
        self.call_mute.set_always_show_image(True)
        self.call_mute.connect("toggled", self._on_mute_toggled)
        self.call_end = button("Colgar", "call-stop-symbolic", "link-call-hangup")
        self.call_end.connect("clicked", lambda *_: self.call_engine and self.call_engine.hangup())
        for widget in (self.call_accept, self.call_decline, self.call_talk, self.call_mute, self.call_end):
            top.pack_start(widget, False, False, 0)
        panel.pack_start(top, False, False, 0)
        top.show_all()

        self.call_video_box = Gtk.Overlay()
        self.call_video_box.get_style_context().add_class("link-call-video")
        self.call_video_box.set_size_request(-1, 320)
        self.call_video_box.set_no_show_all(True)
        panel.pack_start(self.call_video_box, True, True, 0)
        self.call_panel = panel
        self._call_hide_gen = 0
        self._call_timer = 0
        self._ringtone: subprocess.Popen[bytes] | None = None
        self._ptt_down = False
        return panel

    def _connect_ptt(self, widget: Gtk.Button) -> None:
        # pressed/released are deprecated and miss keyboard activation; use the
        # raw events so the microphone closes the moment the button is let go.
        widget.connect("button-press-event", lambda _w, event: self._ptt_event(event, True))
        widget.connect("button-release-event", lambda _w, event: self._ptt_event(event, False))
        widget.connect("key-press-event", lambda _w, event: self._ptt_key(event, True))
        widget.connect("key-release-event", lambda _w, event: self._ptt_key(event, False))

    def _ptt_event(self, event: Gdk.EventButton, pressed: bool) -> bool:
        if event.button != 1:
            return False
        if pressed and event.type != Gdk.EventType.BUTTON_PRESS:
            return True  # ignore the synthetic double/triple click events
        self._ptt(pressed)
        return True

    def _ptt_key(self, event: Gdk.EventKey, pressed: bool) -> bool:
        if event.keyval not in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return False
        if pressed and self._ptt_down:
            return True  # key auto-repeat
        self._ptt(pressed)
        return True

    def _ptt(self, pressed: bool) -> None:
        engine = self.call_engine
        if engine is None:
            self._report_missing_call_support(video=False)
            return
        if not engine.busy:
            if pressed:
                self._start_call("audio", push_to_talk=True)
            return
        if engine.phase == PHASE_ACTIVE and engine.push_to_talk:
            self._ptt_down = pressed
            engine.talk(pressed)
            self._refresh_call_panel()

    def _start_call(self, kind: str, *, push_to_talk: bool = False) -> None:
        if not self._active_chat:
            return
        video = kind == "video"
        if self.call_engine is None:
            self._report_missing_call_support(video=video)
            return
        missing = missing_packages(video)
        if missing:
            self._report_missing_call_support(video=video, missing=missing)
            return
        if self.call_engine.busy:
            self.sidebar_status.set_text("Ya hay una llamada en curso")
            return
        chat_id = int(self._active_chat.get("chat_id") or 0)
        if not chat_id:
            return
        name = str(self._active_chat.get("username") or "contacto")
        try:
            self.call_engine.start(chat_id, kind, push_to_talk=push_to_talk, peer_name=name)
        except RuntimeError as exc:
            self.sidebar_status.set_text(str(exc))
            return
        if video and not has_camera():
            self.call_detail.set_text("No se encontró cámara: solo enviarás audio")

    def _report_missing_call_support(self, *, video: bool, missing: list[str] | None = None) -> None:
        packages = missing or [
            "gir1.2-gst-plugins-bad-1.0",
            "gstreamer1.0-nice",
            "gstreamer1.0-plugins-bad",
            "gstreamer1.0-plugins-good",
        ]
        command = "sudo apt install " + " ".join(packages)
        kind = "videollamadas" if video else "llamadas e intercomunicador"
        self.sidebar_status.set_text(f"Faltan componentes para {kind}: {command}")
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=False,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.CLOSE,
            text=f"Faltan componentes para {kind}",
        )
        dialog.format_secondary_text(
            "AidyChat usa GStreamer WebRTC para el audio y el vídeo. "
            "Instálalos en una terminal y vuelve a abrir AidyChat:\n\n" + command
        )
        dialog.get_message_area().foreach(
            lambda child: child.set_selectable(True) if isinstance(child, Gtk.Label) else None
        )
        dialog.connect("response", lambda d, *_: d.destroy())
        dialog.show_all()

    def _answer_call(self, accept: bool) -> None:
        self._stop_ringtone()
        if self.call_engine is not None:
            self.call_engine.answer(accept)

    def _on_mute_toggled(self, button: Gtk.ToggleButton) -> None:
        engine = self.call_engine
        if engine is None or engine.push_to_talk:
            return
        engine.set_muted(button.get_active())
        button.set_label("Activar micrófono" if button.get_active() else "Silenciar")

    def _call_status(self, text: str) -> None:
        self.sidebar_status.set_text(text)
        if hasattr(self, "call_detail"):
            self.call_detail.set_text(text)

    def _call_phase(self, phase: str) -> None:
        if phase != PHASE_INCOMING:
            self._stop_ringtone()
        if phase == PHASE_ACTIVE and not self._call_timer:
            self._call_timer = GLib.timeout_add_seconds(1, self._call_tick)
        self._refresh_call_panel()

    def _call_tick(self) -> bool:
        engine = self.call_engine
        if engine is None or engine.phase != PHASE_ACTIVE:
            self._call_timer = 0
            return GLib.SOURCE_REMOVE
        self._refresh_call_panel()
        return GLib.SOURCE_CONTINUE

    def _refresh_call_panel(self) -> None:
        engine = self.call_engine
        if engine is None or not hasattr(self, "call_panel"):
            return
        phase = engine.phase
        busy = phase != PHASE_IDLE
        ptt = engine.push_to_talk
        kind = "Intercomunicador" if ptt else ("Videollamada" if engine.video else "Llamada")
        if phase == PHASE_INCOMING:
            title = f"{engine.peer_name} te está llamando"
        elif phase == PHASE_OUTGOING:
            title = f"{kind} · llamando a {engine.peer_name}…"
        elif phase == PHASE_CONNECTING:
            title = f"{kind} · conectando con {engine.peer_name}…"
        elif phase == PHASE_ACTIVE:
            elapsed = int(time.monotonic() - engine.started_at) if engine.started_at else 0
            title = f"{kind} con {engine.peer_name} · {elapsed // 60:02d}:{elapsed % 60:02d}"
        else:
            title = self.call_title.get_text()
        self.call_title.set_text(title)
        self.call_accept.set_visible(phase == PHASE_INCOMING)
        self.call_decline.set_visible(phase == PHASE_INCOMING)
        self.call_end.set_visible(busy and phase != PHASE_INCOMING)
        self.call_talk.set_visible(ptt and phase == PHASE_ACTIVE)
        self.call_mute.set_visible(not ptt and phase in (PHASE_CONNECTING, PHASE_ACTIVE))
        talking = ptt and not engine.muted and phase == PHASE_ACTIVE
        style = self.call_talk.get_style_context()
        if talking:
            style.add_class("link-call-live")
            self.call_talk.set_label("Hablando…")
        else:
            style.remove_class("link-call-live")
            self.call_talk.set_label("Mantén para hablar")
        if hasattr(self, "ptt_button") and self.ptt_button.get_parent() is not None:
            ptt_style = self.ptt_button.get_style_context()
            if talking:
                ptt_style.add_class("link-ptt-live")
                self.ptt_button.set_label("Hablando…")
            else:
                ptt_style.remove_class("link-ptt-live")
                if ptt and phase == PHASE_ACTIVE:
                    self.ptt_button.set_label("Mantén para hablar")
                elif ptt and busy:
                    self.ptt_button.set_label("Conectando…")
                else:
                    self.ptt_button.set_label("Intercomunicador")
        if busy:
            self._call_hide_gen += 1
            self.call_panel.show()

    def _call_video(self, kind: str, widget: Gtk.Widget) -> None:
        box = self.call_video_box
        if kind == "remote":
            current = box.get_child()
            if current is not None:
                box.remove(current)
            widget.set_hexpand(True)
            widget.set_vexpand(True)
            box.add(widget)
        else:
            widget.set_size_request(176, 132)
            widget.set_halign(Gtk.Align.END)
            widget.set_valign(Gtk.Align.END)
            widget.set_margin_end(12)
            widget.set_margin_bottom(12)
            box.add_overlay(widget)
        widget.show()
        box.show()

    def _clear_call_video(self) -> None:
        box = self.call_video_box
        for child in list(box.get_children()):
            box.remove(child)
        box.hide()

    def _confirm_incoming(self, call: dict[str, Any]) -> None:
        """Ring without blocking the window: the panel offers Contestar/Rechazar."""
        chat_id = int(call.get("chat_id") or 0)
        if chat_id and self._active_chat_id() != chat_id:
            self.open_notification_target(f"cloud:{chat_id}")
        self._refresh_call_panel()
        kind = "videollamada" if call.get("call_type") == "video" else "llamada de voz"
        self.call_detail.set_text(f"{kind.capitalize()} entrante")
        self.set_urgency_hint(True)
        self.present()
        self._start_ringtone()

    def _start_ringtone(self) -> None:
        self._stop_ringtone()
        sound = "/usr/share/sounds/freedesktop/stereo/phone-incoming-call.oga"
        player = shutil_which("paplay") or shutil_which("pw-play")
        if not player or not os.path.exists(sound):
            return
        # A short shell loop: the sound file lasts ~3 s; the call rings 45 s.
        try:
            self._ringtone = subprocess.Popen(
                ["sh", "-c", f'for i in $(seq 15); do "{player}" "{sound}" || exit; done'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self._ringtone = None

    def _stop_ringtone(self) -> None:
        ringtone, self._ringtone = getattr(self, "_ringtone", None), None
        if ringtone is not None and ringtone.poll() is None:
            try:
                os.killpg(ringtone.pid, 15)
            except OSError:
                pass

    def _call_finished(self) -> bool:
        self._stop_ringtone()
        self.set_urgency_hint(False)
        self._ptt_down = False
        self.call_mute.set_active(False)
        self._clear_call_video()
        self._refresh_call_panel()
        self.call_title.set_text("Llamada finalizada")
        for widget in (self.call_accept, self.call_decline, self.call_talk, self.call_mute, self.call_end):
            widget.hide()
        self._call_hide_gen += 1
        gen = self._call_hide_gen

        def hide() -> bool:
            if gen == self._call_hide_gen and self.call_engine is not None and not self.call_engine.busy:
                self.call_panel.hide()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add_seconds(4, hide)
        return GLib.SOURCE_REMOVE

    def open_account_dialog(self) -> None:
        dialog = Gtk.Dialog(title="Cuenta AidyChat", transient_for=self, flags=0)
        dialog.add_buttons(
            "Google", Gtk.ResponseType.APPLY,
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            "Entrar con AidyC", Gtk.ResponseType.OK,
        )
        dialog.set_default_size(460, 320)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.pack_start(
            Gtk.Label(
                label="Entra con el mismo usuario y contraseña de AidyC, o cambia a Google.",
                xalign=0,
                wrap=True,
            ),
            False,
            False,
            0,
        )
        user_e = Gtk.Entry()
        user_e.set_placeholder_text("Usuario AidyC")
        pass_e = Gtk.Entry()
        pass_e.set_placeholder_text("Contraseña")
        pass_e.set_visibility(False)
        pass_e.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        box.pack_start(Gtk.Label(label="Usuario AidyC", xalign=0), False, False, 0)
        box.pack_start(user_e, False, False, 0)
        box.pack_start(Gtk.Label(label="Contraseña", xalign=0), False, False, 0)
        box.pack_start(pass_e, False, False, 0)
        advanced = Gtk.Expander(label="Opciones avanzadas de llamadas")
        advanced_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        turn = Gtk.Entry()
        turn.set_text(self.cfg.cloud.turn_server)
        turn.set_placeholder_text("turns://usuario:clave@servidor:5349 (opcional)")
        advanced_box.pack_start(Gtk.Label(label="Relay TURN (opcional)", xalign=0), False, False, 0)
        advanced_box.pack_start(turn, False, False, 0)
        advanced.add(advanced_box)
        box.pack_start(advanced, False, False, 0)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        username = (user_e.get_text() or "").strip()
        password = pass_e.get_text() or ""
        if (turn.get_text() or "").strip() != self.cfg.cloud.turn_server:
            self.cfg.cloud.turn_server = (turn.get_text() or "").strip()
            save_config(self.cfg)
        dialog.destroy()
        if response == Gtk.ResponseType.APPLY:
            self._start_google_relogin()
            return
        if response != Gtk.ResponseType.OK:
            return
        if not username or not password:
            self.sidebar_status.set_text("Escribe usuario y contraseña de AidyC")
            return
        self.sidebar_status.set_text("Validando cuenta AidyC…")

        def work() -> None:
            try:
                data = self.bridge.login_aidyc(username, password)
                save_config(self.cfg)
                user = data.get("user") if isinstance(data.get("user"), dict) else {}
                result = str(user.get("username") or username)
                error = None
            except Exception as exc:
                result, error = None, exc
            GLib.idle_add(finish, result, error)

        def finish(name: str | None, error: Exception | None) -> bool:
            if error:
                self.sidebar_status.set_text(f"No se pudo iniciar sesión: {error}")
                return GLib.SOURCE_REMOVE
            self.bridge = AidyChatBridge(self.cfg)
            if self.call_engine is not None:
                self.call_engine.bridge = self.bridge
            self.sidebar_status.set_text(f"Conectado como {name or 'AidyChat'}")
            self.refresh_chats()
            try:
                subprocess.run(
                    ["systemctl", "--user", "restart", "aidylink.service"],
                    check=False,
                    timeout=8,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="aidychat-aidyc-login").start()

    def _start_google_relogin(self) -> None:
        self.sidebar_status.set_text("Preparando inicio de sesión con Google…")

        def done(username: str | None, error: Exception | None) -> None:
            GLib.idle_add(finish, username, error)

        def ready(url: str, opened: bool) -> None:
            GLib.idle_add(show_ready, url, opened)

        def show_ready(url: str, opened: bool) -> bool:
            if opened:
                self.sidebar_status.set_text(
                    "Navegador abierto. Completa Google allí y vuelve a AidyChat."
                )
            else:
                self.sidebar_status.set_text(
                    "No se abrió el navegador. Copia el enlace del diálogo."
                )
                link = Gtk.MessageDialog(
                    transient_for=self,
                    flags=0,
                    message_type=Gtk.MessageType.INFO,
                    buttons=Gtk.ButtonsType.OK,
                    text="Abre este enlace en el navegador",
                )
                link.format_secondary_text(url)
                link.run()
                link.destroy()
            return GLib.SOURCE_REMOVE

        def finish(username: str | None, error: Exception | None) -> bool:
            if error:
                self.sidebar_status.set_text(f"No se pudo iniciar sesión: {error}")
                return GLib.SOURCE_REMOVE
            self.bridge = AidyChatBridge(self.cfg)
            if self.call_engine is not None:
                self.call_engine.bridge = self.bridge
            self.sidebar_status.set_text(f"Conectado como {username or 'AidyChat'}")
            self.refresh_chats()
            try:
                subprocess.run(
                    ["systemctl", "--user", "restart", "aidylink.service"],
                    check=False,
                    timeout=8,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
            return GLib.SOURCE_REMOVE

        start_google_login(self.cfg, done, on_ready=ready)

    def open_new_chat(self) -> None:
        dialog = Gtk.Dialog(title="Buscar usuario", transient_for=self, flags=0)
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            "Abrir chat", Gtk.ResponseType.OK,
        )
        dialog.set_default_size(460, 360)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.pack_start(
            Gtk.Label(
                label="Busca por nombre de chat, usuario AidyC o teléfono",
                xalign=0,
                wrap=True,
            ),
            False,
            False,
            0,
        )
        query = Gtk.SearchEntry()
        query.set_placeholder_text("Ej. María, admin, 3001234567")
        box.pack_start(query, False, False, 0)
        status = Gtk.Label(label="Escribe al menos 2 letras y pulsa Enter", xalign=0)
        status.get_style_context().add_class("link-muted")
        box.pack_start(status, False, False, 0)
        results = Gtk.ListBox()
        results.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(180)
        scroll.add(results)
        box.pack_start(scroll, True, True, 0)
        found_users: list[dict[str, Any]] = []

        def clear_rows() -> None:
            for child in list(results.get_children()):
                results.remove(child)

        def fill_rows(users: list[dict[str, Any]]) -> None:
            clear_rows()
            found_users.clear()
            found_users.extend(users)
            for item in users:
                row = Gtk.ListBoxRow()
                row.user_data = item
                name = str(item.get("username") or "?")
                aidyc = str(item.get("aidyc_username") or "").strip()
                phone = str(item.get("phone") or "").strip()
                bits = [name]
                if aidyc and aidyc.lower() != name.lower():
                    bits.append(f"AidyC: {aidyc}")
                if phone:
                    bits.append(phone)
                label = Gtk.Label(label=" · ".join(bits), xalign=0)
                label.set_margin_top(8)
                label.set_margin_bottom(8)
                label.set_margin_start(8)
                label.set_margin_end(8)
                row.add(label)
                results.add(row)
            results.show_all()
            if users:
                results.select_row(results.get_row_at_index(0))
                status.set_text(f"{len(users)} resultado(s)")
            else:
                status.set_text("Sin resultados")

        def run_search(*_args: object) -> None:
            text = (query.get_text() or "").strip()
            if len(text) < 2:
                status.set_text("Escribe al menos 2 letras")
                clear_rows()
                found_users.clear()
                return
            status.set_text("Buscando…")

            def work() -> None:
                try:
                    result = self.bridge.search_user(text)
                    error = None
                except Exception as exc:
                    result, error = None, exc
                GLib.idle_add(done_search, result, error)

            def done_search(result: Any, error: Exception | None) -> bool:
                if error:
                    status.set_text(f"Error: {error}")
                    clear_rows()
                    found_users.clear()
                    return GLib.SOURCE_REMOVE
                users = result.get("users") if isinstance(result, dict) else None
                if not isinstance(users, list):
                    user = result.get("user") if isinstance(result, dict) else None
                    users = [user] if isinstance(user, dict) else []
                fill_rows([u for u in users if isinstance(u, dict)])
                return GLib.SOURCE_REMOVE

            threading.Thread(target=work, daemon=True, name="aidychat-user-search").start()

        query.connect("activate", run_search)
        query.connect("search-changed", lambda *_: None)
        search_btn = Gtk.Button(label="Buscar")
        search_btn.connect("clicked", run_search)
        box.pack_start(search_btn, False, False, 0)
        dialog.show_all()
        response = dialog.run()
        row = results.get_selected_row()
        user = getattr(row, "user_data", None) if row is not None else None
        if user is None and len(found_users) == 1:
            user = found_users[0]
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not isinstance(user, dict):
            return
        try:
            chat_id = self.bridge.create_chat(int(user["id"]))
            self._hide_store.unhide_chat(chat_id)
            self.refresh_chats()
            self._active_chat = {
                "chat_id": chat_id,
                "username": user.get("username") or "Contacto",
            }
            self._last_id[chat_id] = 0
            self._build_conversation(self._active_chat)
            self._load_messages(initial=True)
        except Exception as exc:
            self.sidebar_status.set_text(f"No se pudo abrir conversación: {exc}")

    def _mark_read(self, chat_id: int) -> None:
        """Tell AidyChat the open conversation was read (badge, ticks, alerts)."""
        if not chat_id or chat_id in self._marking_read:
            return
        self._unread_waiting.discard(chat_id)
        self._marking_read.add(chat_id)
        self._call(
            lambda: self.bridge.mark_read(chat_id),
            lambda _result, error: self._read_marked(chat_id, error),
        )

    def _read_marked(self, chat_id: int, error: Exception | None) -> None:
        self._marking_read.discard(chat_id)
        if error:
            # Try again on the next message or focus change.
            self._unread_waiting.add(chat_id)
            return
        for chat in self._chats:
            if int(chat.get("chat_id") or 0) == chat_id:
                chat["unread_count"] = 0
        if self._active_chat and int(self._active_chat.get("chat_id") or 0) == chat_id:
            self._active_chat["unread_count"] = 0
        self.refresh_chats()

    def _active_chat_id(self) -> int:
        if not self._active_chat:
            return 0
        return int(self._active_chat.get("chat_id") or 0)

    def _on_active_changed(self, *_args: object) -> None:
        chat_id = self._active_chat_id()
        if self.is_active() and chat_id:
            write_focused_chat(chat_id)
            if chat_id in self._unread_waiting:
                self._mark_read(chat_id)
        else:
            clear_focused_chat()
            if getattr(self, "_ptt_down", False):
                self._ptt(False)  # never leave the microphone open

    def _tick(self) -> bool:
        # Poll lightly; never block sends/loads with a global busy gate.
        self._ticks += 1
        chat_id = self._active_chat_id()
        if self.is_active() and chat_id:
            # Lets the daemon skip notifications for the chat on screen.
            write_focused_chat(chat_id)
        # Background windows poll half as often; a load already in flight is
        # never duplicated (see _load_messages).
        if self._active_chat and not self._msg_loading and (
            self.is_active() or self._ticks % 2 == 0
        ):
            self._load_messages()
        if self._ticks % 5 == 0 and self._inflight < 4:
            # Unread badges and new conversations from other contacts.
            self.refresh_chats()
        if self.call_engine is not None:
            self.call_engine.check_incoming()
        return True

    def _on_destroy(self, *_args: object) -> None:
        clear_focused_chat()
        if self._recorder:
            self._recorder.terminate()
        if self.call_engine is not None:
            self._stop_ringtone()
            self.call_engine.hangup()


def _clipboard_target_names(clip: Gtk.Clipboard) -> list[str]:
    try:
        found = clip.wait_for_targets()
    except Exception:
        return []
    atoms: list[Any] = []
    if isinstance(found, tuple):
        if found and isinstance(found[0], bool):
            atoms = list(found[1] or []) if found[0] else []
        elif found:
            atoms = list(found[0] or [])
    names: list[str] = []
    for atom in atoms:
        try:
            names.append(str(atom.name()))
        except Exception:
            continue
    return names


def _clipboard_image_bytes(clip: Gtk.Clipboard, names: list[str]) -> tuple[bytes, str] | None:
    bases = {name.split(";", 1)[0].strip().lower() for name in names}
    for mime, suffix in (
        ("image/png", ".png"),
        ("image/jpeg", ".jpg"),
        ("image/jpg", ".jpg"),
        ("image/webp", ".webp"),
        ("image/gif", ".gif"),
        ("image/bmp", ".bmp"),
    ):
        if bases and mime not in bases:
            continue
        data = clip.wait_for_contents(Gdk.Atom.intern(mime, False))
        if data is None:
            continue
        raw = data.get_data()
        if raw:
            return bytes(raw), suffix
    return None


def _local_paths(uris: list[str]) -> list[Path]:
    """Local files from a text/uri-list drop; remote URIs are skipped."""
    paths: list[Path] = []
    for uri in uris:
        uri = uri.strip()
        if not uri.startswith("file:"):
            continue
        try:
            filename, _host = GLib.filename_from_uri(uri)
        except GLib.Error:
            continue
        if filename:
            paths.append(Path(filename))
    return paths


def _uris_from_gnome_clipboard(clip: Gtk.Clipboard) -> list[str]:
    """Parse x-special/gnome-copied-files when text/uri-list is missing."""
    data = clip.wait_for_contents(Gdk.Atom.intern("x-special/gnome-copied-files", False))
    if data is None:
        return []
    raw = data.get_data()
    if not raw:
        return []
    return uris_from_gnome_copied_files(bytes(raw))


def _capture_path(suffix: str) -> Path:
    folder = data_dir() / "paste"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = folder / f"Captura-{stamp}{suffix}"
    if path.exists():
        path = folder / f"Captura-{stamp}-{os.getpid()}{suffix}"
    return path


# Few workers: a chat full of photos used to start one download thread each.
_IMAGE_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="aidylink-image")


def _thumbnail_pixbuf(path: Path, max_width: int = 360, max_height: int = 260) -> Any:
    """Decode ``path`` already scaled down (thread-safe, no GTK calls)."""
    from gi.repository import GdkPixbuf

    _fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if width > max_width or height > max_height:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), max_width, max_height, True)
    else:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    # Phone photos carry their rotation in EXIF.
    return pixbuf.apply_embedded_orientation() or pixbuf


def shutil_which(program: str) -> str | None:
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(directory) / program
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def run_cloud_chat(
    *, raise_server: object | None = None, open_target: str = ""
) -> int:
    from .notify import claim_ui_instance

    cfg = load_config()
    if not cfg or not cfg.cloud.enabled:
        return 2
    server = raise_server
    if server is None:
        server = claim_ui_instance()
        if server is None:
            return 0
    apply_aidychat_branding()
    win = AidyChatWindow(cfg)
    attach = getattr(server, "attach", None)
    if callable(attach):
        attach(win)
    close = getattr(server, "close", None)
    if callable(close):
        win.connect("destroy", lambda *_: close())
    win.show_all()
    if open_target:
        GLib.idle_add(win.open_notification_target, open_target)
    Gtk.main()
    if callable(close):
        close()
    return 0
