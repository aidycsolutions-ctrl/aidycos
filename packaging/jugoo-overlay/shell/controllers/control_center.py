"""Bar panel popups: single-section views and the full control center."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gio, GLib, Gtk

from ..eventbus import EventBus
from ..popup_handle import PopupHandle, PopupOutsideDismiss
from ..servicios.bluetooth.service import (
    BLUETOOTH_CHANGED,
    BLUETOOTH_CLICKED,
    BluetoothService,
)
from ..servicios.movil.kdeconnect import PHONE_CHANGED, PHONE_PANEL_REQUESTED, PhoneService
from ..servicios.movil.remoto.servidor import REMOTE_CHANGED, RemoteControlService
from ..servicios.red.network import NETWORK_CHANGED, NETWORK_ETHERNET_CLICKED, NetworkService
from ..widgets.centro_control.popup import ControlCenterPopup
from ..widgets.centro_control.views import ControlCenterView
from ..widgets.barra.bluetooth import BluetoothWidget
from ..widgets.barra.ethernet import EthernetWidget
from ..widgets.barra.phone import PhoneWidget
from ..widgets.barra.power import POWER_CONTROL_CENTER_REQUESTED, PowerWidget


class ControlCenterController:
    """Opens section-specific panels and the full control center from the bar."""

    def __init__(
        self,
        event_bus: EventBus,
        network_service: NetworkService,
        ethernet_widget: EthernetWidget,
        power_widget: PowerWidget,
        shell_window: Gtk.Window,
        *,
        bluetooth_service: BluetoothService | None = None,
        bluetooth_widget: BluetoothWidget | None = None,
        phone_service: PhoneService | None = None,
        phone_widget: PhoneWidget | None = None,
        remote_service: RemoteControlService | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._service = network_service
        self._ethernet_widget = ethernet_widget
        self._bluetooth_widget = bluetooth_widget
        self._power_widget = power_widget
        self._phone_widget = phone_widget
        self._shell_window = shell_window
        self._outside_click = PopupOutsideDismiss()
        self._network_panel = PopupHandle(
            lambda: ControlCenterPopup(
                shell_window,
                network_service,
                view=ControlCenterView.NETWORK,
                bluetooth_service=bluetooth_service,
            ),
        )
        self._bluetooth_panel = PopupHandle(
            lambda: ControlCenterPopup(
                shell_window,
                network_service,
                view=ControlCenterView.BLUETOOTH,
                bluetooth_service=bluetooth_service,
            ),
        )
        self._full_center = PopupHandle(
            lambda: ControlCenterPopup(
                shell_window,
                network_service,
                view=ControlCenterView.FULL,
                bluetooth_service=bluetooth_service,
                phone_service=phone_service,
                remote_service=remote_service,
            ),
        )
        self._phone_panel = PopupHandle(
            lambda: ControlCenterPopup(
                shell_window,
                network_service,
                view=ControlCenterView.PHONE,
                phone_service=phone_service,
                remote_service=remote_service,
            ),
        )
        self._active_panel: PopupHandle | None = None
        self._active_anchor: Gtk.Widget | None = None

        self._event_bus.subscribe(NETWORK_ETHERNET_CLICKED, self._on_network_panel_requested)
        self._event_bus.subscribe(BLUETOOTH_CLICKED, self._on_bluetooth_panel_requested)
        self._event_bus.subscribe(
            POWER_CONTROL_CENTER_REQUESTED,
            self._on_full_control_center_requested,
        )
        self._event_bus.subscribe(NETWORK_CHANGED, self._on_section_state_changed)
        self._event_bus.subscribe(BLUETOOTH_CHANGED, self._on_section_state_changed)
        self._event_bus.subscribe(PHONE_PANEL_REQUESTED, self._on_phone_panel_requested)
        self._event_bus.subscribe(PHONE_CHANGED, self._on_section_state_changed)
        self._event_bus.subscribe(REMOTE_CHANGED, self._on_section_state_changed)

    def close_popup(self) -> None:
        self._outside_click.uninstall()
        for handle in (
            self._network_panel,
            self._bluetooth_panel,
            self._full_center,
            self._phone_panel,
        ):
            popup = handle.maybe
            if popup is not None:
                popup.close_popup()
        self._active_panel = None
        self._active_anchor = None

    def toggle_network_panel(self) -> None:
        self._toggle_panel(self._network_panel, self._ethernet_widget.get_anchor_button())

    def open_network_panel(self) -> None:
        """Show the Wi-Fi panel even if it is already open (voice commands)."""
        self._open_panel(self._network_panel, self._ethernet_widget.get_anchor_button())

    def toggle_bluetooth_panel(self) -> None:
        self._toggle_panel(self._bluetooth_panel, self._bluetooth_anchor())

    def open_bluetooth_panel(self) -> None:
        """Show the Bluetooth panel even if it is already open (voice commands)."""
        self._open_panel(self._bluetooth_panel, self._bluetooth_anchor())

    def _bluetooth_anchor(self) -> Gtk.Widget:
        if self._bluetooth_widget is not None:
            return self._bluetooth_widget.get_anchor_button()
        return self._ethernet_widget.get_anchor_button()

    def toggle_full_control_center(self) -> None:
        self._power_widget.close_menu()
        self._toggle_panel(self._full_center, self._power_widget.get_anchor_button())

    def toggle_phone_panel(self) -> None:
        # The bar icon is hidden while no phone is connected; fall back to the
        # power button so pairing stays reachable from `jugoo action phone`.
        anchor = self._power_widget.get_anchor_button()
        if self._phone_widget is not None and self._phone_widget.get_visible():
            anchor = self._phone_widget.get_anchor_button()
        self._toggle_panel(self._phone_panel, anchor)

    def _toggle_panel(self, handle: PopupHandle, anchor: Gtk.Widget) -> None:
        if handle.is_visible() and self._active_panel is handle:
            self.close_popup()
            return
        self._open_panel(handle, anchor)

    def _open_panel(self, handle: PopupHandle, anchor: Gtk.Widget) -> None:
        if self._active_panel is not handle:
            self.close_popup()
        popup = handle.get()
        self._active_panel = handle
        self._active_anchor = anchor
        popup.open_for(anchor)
        self._outside_click.install(
            popup,
            self._shell_window,
            (anchor,),
            self.close_popup,
            self._event_bus,
        )

    def _on_network_panel_requested(self, _ethernet) -> None:
        GLib.idle_add(self._handle_network_panel_requested)

    def _handle_network_panel_requested(self) -> bool:
        self.toggle_network_panel()
        return False

    def _on_bluetooth_panel_requested(self, _snapshot) -> None:
        GLib.idle_add(self._handle_bluetooth_panel_requested)

    def _handle_bluetooth_panel_requested(self) -> bool:
        self.toggle_bluetooth_panel()
        return False

    def _on_full_control_center_requested(self, _anchor_button) -> None:
        GLib.idle_add(self._handle_full_control_center_requested)

    def _handle_full_control_center_requested(self) -> bool:
        self.toggle_full_control_center()
        return False

    def _on_phone_panel_requested(self, _payload) -> None:
        GLib.idle_add(self._handle_phone_panel_requested)

    def _handle_phone_panel_requested(self) -> bool:
        self.toggle_phone_panel()
        return False

    def _on_section_state_changed(self, _snapshot) -> None:
        GLib.idle_add(self._handle_section_state_changed)

    def _handle_section_state_changed(self) -> bool:
        for handle in (
            self._network_panel,
            self._bluetooth_panel,
            self._full_center,
            self._phone_panel,
        ):
            popup = handle.maybe
            if popup is not None and popup.get_visible():
                popup.refresh()
        return False
