"""Coordinates dock clicks, launcher toggle, and Hyprland window focus."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import GLib, Gtk

from ..eventbus import EventBus
from ..models import (
    ApplicationsSnapshot,
    next_window_to_focus,
    snapshot_windows,
    windows_for_application,
)
from ..popup_handle import PopupHandle
from ..settings.manager import SettingsManager
from ..settings.schema import CategoryId
from ..servicios.aplicaciones.applications import (
    APP_ACTIVATE_REQUESTED,
    APP_FAVORITE_TOGGLE_REQUESTED,
    APP_NEW_INSTANCE_REQUESTED,
    APP_PIN_TOGGLE_REQUESTED,
    APPLICATIONS_CHANGED,
    LAUNCHER_TOGGLE_REQUESTED,
    ApplicationsService,
)
from ..servicios.escritorio.hyprland import WINDOW_FOCUS_REQUESTED, HyprlandService
from ..servicios.sistema.system import SystemStatsService
from ..widgets.aplicaciones.app_wheel import AppWheelWindow, query_cursor_position
from ..widgets.aplicaciones.app_wheel_layout import wheel_applications
from ..widgets.aplicaciones.launcher import AppLauncherWindow


class ApplicationsController:
    """Dock/launcher share ApplicationsService; Hyprland owns window focus."""

    def __init__(
        self,
        event_bus: EventBus,
        applications: ApplicationsService,
        hyprland: HyprlandService,
        shell_window: Gtk.Window,
        settings_manager: SettingsManager,
        system_stats: SystemStatsService | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._applications = applications
        self._hyprland = hyprland
        self._shell_window = shell_window
        self._launcher = PopupHandle(
            lambda: AppLauncherWindow(
                shell_window,
                on_launch=self._activate_application,
                on_new_instance=self._new_instance,
                on_pin_toggle=self._toggle_pin,
                on_favorite_toggle=self._toggle_favorite,
                on_refresh=self._applications.refresh_catalog,
                settings_manager=settings_manager,
                event_bus=event_bus,
                system_stats=system_stats,
            )
        )

        self._app_wheel = PopupHandle(
            lambda: AppWheelWindow(
                shell_window,
                on_launch=self._activate_application,
            )
        )

        event_bus.subscribe(APP_ACTIVATE_REQUESTED, self._on_activate_requested)
        event_bus.subscribe(LAUNCHER_TOGGLE_REQUESTED, self._on_launcher_toggle)
        event_bus.subscribe(APPLICATIONS_CHANGED, self._on_applications_changed)

    def close_launcher(self) -> None:
        launcher = self._launcher.maybe
        if launcher is not None:
            launcher.close_launcher()
        self.close_app_wheel()

    def toggle_launcher(self) -> None:
        self.close_app_wheel()
        self._launcher.get().toggle_launcher()

    def toggle_app_wheel(self) -> None:
        wheel = self._app_wheel.get()
        if wheel.is_open():
            wheel.close_wheel()
            return
        launcher = self._launcher.maybe
        if launcher is not None:
            launcher.close_launcher()
        snapshot = self._applications.snapshot
        favorites = tuple(
            app for app_id in snapshot.favorite_ids if (app := snapshot.app_by_id(app_id)) is not None
        )
        applications = wheel_applications(snapshot.pinned_apps(), favorites)
        wheel.open_wheel(applications, cursor=query_cursor_position())

    def close_app_wheel(self) -> None:
        wheel = self._app_wheel.maybe
        if wheel is not None:
            wheel.close_wheel()

    def open_search(self) -> None:
        self._launcher.get().open_search_mode()

    def open_settings(self, category: CategoryId = CategoryId.GENERAL) -> None:
        self._launcher.get().open_settings_mode(category)

    def close_control_center(self) -> None:
        self.close_launcher()

    def warm(self) -> bool:
        self._launcher.get().warm_up()
        return False

    def _on_launcher_toggle(self, _payload: object) -> None:
        GLib.idle_add(self.toggle_launcher)

    def _on_applications_changed(self, snapshot: ApplicationsSnapshot) -> None:
        launcher = self._launcher.maybe
        if launcher is None or not launcher.get_visible():
            return
        GLib.idle_add(launcher.set_snapshot, snapshot)

    def _on_activate_requested(self, app_id: object) -> None:
        if isinstance(app_id, str):
            self._activate_application(app_id)

    def _toggle_pin(self, app_id: str) -> None:
        self._event_bus.emit(APP_PIN_TOGGLE_REQUESTED, app_id)

    def _toggle_favorite(self, app_id: str) -> None:
        self._event_bus.emit(APP_FAVORITE_TOGGLE_REQUESTED, app_id)

    def _new_instance(self, app_id: str) -> None:
        self._event_bus.emit(APP_NEW_INSTANCE_REQUESTED, app_id)

    def _activate_application(self, app_id: str) -> None:
        snapshot = self._applications.snapshot
        application = snapshot.app_by_id(app_id)
        if application is None:
            self._applications.launch(app_id)
            return
        matches = windows_for_application(application, snapshot_windows(self._hyprland.snapshot))
        active_ws = self._hyprland.active_workspace_id
        # Minimized clients live on special:minimizados (negative workspace id).
        # Prefer restoring them before focusing another visible peer so a dock
        # click pulls the app out of the Minimizados strip.
        minimized = tuple(window for window in matches if int(window.workspace_id) < 0)
        normal = tuple(window for window in matches if int(window.workspace_id) > 0)
        # Prefer windows already on this (normal) desktop so a dock click on
        # Chrome / Cursor / Thunar raises *that* app here, while browsers can
        # still open a new window on another workspace instead of jumping away.
        local = tuple(
            window for window in normal if int(window.workspace_id) == int(active_ws)
        )
        if minimized and not local:
            target = next_window_to_focus(minimized, "") or minimized[0]
            if target.address:
                self._event_bus.emit(WINDOW_FOCUS_REQUESTED, target.address)
                return
        if local:
            active_address = (
                self._hyprland.snapshot.active_window.address
                if self._hyprland.snapshot
                else ""
            )
            # Single window of this app: always raise it (do not cycle away).
            if len(local) == 1:
                target = local[0]
            else:
                target = next_window_to_focus(local, active_address)
            if target is not None and target.address:
                self._event_bus.emit(WINDOW_FOCUS_REQUESTED, target.address)
                return
        if minimized:
            target = next_window_to_focus(minimized, "") or minimized[0]
            if target.address:
                self._event_bus.emit(WINDOW_FOCUS_REQUESTED, target.address)
                return
        if matches:
            self._applications.launch_new_instance(app_id)
            return
        self._applications.launch(app_id)
