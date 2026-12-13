#!/usr/bin/env python3
"""Apply the small local Jugoo additions used by the AidyCOS desktop profile."""

from __future__ import annotations

import importlib.util
import shutil
import sys
import re
from pathlib import Path


def _load_network_model_snippets():
    """Load WIFI_* constants from shell/network_models.py without dumping models.py."""
    path = Path(__file__).parent / "shell" / "network_models.py"
    spec = importlib.util.spec_from_file_location("aidycos_network_models", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"No se pudo cargar el parche Wi-Fi: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replace_once(path: Path, old: str, new: str, description: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    if old not in text:
        raise SystemExit(f"No se pudo aplicar el ajuste Jugoo ({description}): {path}")
    backup = path.with_suffix(path.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def try_replace_once(path: Path, old: str, new: str, description: str) -> bool:
    """Like replace_once, but skip with a warning when the checkout already diverged."""
    if not path.is_file():
        print(f"Aviso: se omite {description}: no existe {path}", flush=True)
        return False
    text = path.read_text(encoding="utf-8")
    if new in text:
        return False
    if old not in text:
        print(f"Aviso: se omite {description}: {path}", flush=True)
        return False
    backup = path.with_suffix(path.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return True


def replace_desktop_icons_editor(root: Path, overlay: Path) -> None:
    pages = root / "shell/widgets/configuraciones/pages.py"
    # This editor belongs to the legacy GTK settings UI. Newer Jugoo checkouts
    # provide settings through Qt/QML and have no pages.py to extend.
    if not pages.is_file():
        print("Aviso: se omite el editor GTK de iconos: este Jugoo no tiene pages.py", flush=True)
        return
    editor_file = overlay / "widgets/configuraciones/desktop_icons_editor.py"
    editor = editor_file.read_text(encoding="utf-8")
    page_text = pages.read_text(encoding="utf-8")
    editor_start = page_text.find("\ndef _desktop_icons_editor(")
    if editor_start < 0 and page_text.startswith("def _desktop_icons_editor("):
        editor_start = 0
    if editor_start >= 0:
        editor_end = page_text.find("\ndef _wallpaper_editor(", editor_start)
        suffix = page_text[editor_end:] if editor_end >= 0 else ""
        updated_pages = page_text[:editor_start].rstrip() + "\n\n" + editor.rstrip() + "\n" + suffix
        if updated_pages != page_text:
            backup = pages.with_suffix(pages.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(pages, backup)
            pages.write_text(updated_pages, encoding="utf-8")
    else:
        with pages.open("a", encoding="utf-8") as stream:
            stream.write("\n\n" + editor.rstrip() + "\n")


_APPLICATIONS_MENU_BLOCK = (
    "        self.applications_menu_widget = ApplicationsMenuWidget(self.toggle_launcher)\n"
    "        self.layout.left.add(self.applications_menu_widget)\n"
)


def _collapse_duplicate_applications_menu(app: Path) -> None:
    """Keep a single Aplicaciones button on the bar.

    The hostname patch sits between the button and the dock, so a later pass
    no longer sees the button as already installed and adds a second one.
    """
    if not app.is_file():
        return
    text = app.read_text(encoding="utf-8")
    if text.count(_APPLICATIONS_MENU_BLOCK) <= 1:
        return
    first = text.find(_APPLICATIONS_MENU_BLOCK)
    head = text[: first + len(_APPLICATIONS_MENU_BLOCK)]
    tail = text[first + len(_APPLICATIONS_MENU_BLOCK) :].replace(_APPLICATIONS_MENU_BLOCK, "")
    backup = app.with_suffix(app.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(app, backup)
    app.write_text(head + tail, encoding="utf-8")


def install_applications_menu(root: Path) -> None:
    """Bar button that opens the launcher; keep the pinned dock beside it."""
    overlay = Path(__file__).parent / "shell"
    install_overlay_file(
        overlay / "widgets/barra/applications.py",
        root / "shell/widgets/barra/applications.py",
    )

    # The dock already had a grid-looking “Anclar” control; use a + so it
    # does not look like a second applications launcher.
    pinned = root / "shell/widgets/barra/pinned_apps.py"
    if pinned.is_file():
        try_replace_once(
            pinned,
            '        self._expand_icon = Gtk.Image.new_from_icon_name(\n'
            '            "view-app-grid-symbolic",\n'
            "            Gtk.IconSize.DIALOG,\n"
            "        )\n",
            '        self._expand_icon = Gtk.Image.new_from_icon_name(\n'
            '            "list-add-symbolic",\n'
            "            Gtk.IconSize.DIALOG,\n"
            "        )\n",
            "distinguir el botón Anclar del lanzador de aplicaciones",
        )

    app = root / "shell/app.py"
    _collapse_duplicate_applications_menu(app)
    try_replace_once(
        app,
        "from .widgets.barra.pinned_apps import PinnedAppsWidget\n",
        "from .widgets.barra.applications import ApplicationsMenuWidget\n"
        "from .widgets.barra.pinned_apps import PinnedAppsWidget\n",
        "importar botón de aplicaciones",
    )
    # Apps grid + keep the pinned dock (pin from launcher, show on the bar).
    # Skip when the button already exists: after the hostname is inserted it
    # is no longer adjacent to the dock, and replacing the dock block again
    # would paint a second grid icon.
    if app.is_file() and _APPLICATIONS_MENU_BLOCK not in app.read_text(encoding="utf-8"):
        try_replace_once(
            app,
            "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n"
            "        self.layout.left.add(self.pinned_apps_widget)\n",
            _APPLICATIONS_MENU_BLOCK
            + "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n"
            "        self.layout.left.add(self.pinned_apps_widget)\n",
            "mostrar botón de aplicaciones junto al dock",
        )
    # If a previous AidyCOS pass removed the dock from the layout, put it back.
    try_replace_once(
        app,
        "        self.applications_menu_widget = ApplicationsMenuWidget(self.toggle_launcher)\n"
        "        self.layout.left.add(self.applications_menu_widget)\n"
        "        # Pinning stays available from the launcher; keep the widget for API compat.\n"
        "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n",
        "        self.applications_menu_widget = ApplicationsMenuWidget(self.toggle_launcher)\n"
        "        self.layout.left.add(self.applications_menu_widget)\n"
        "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n"
        "        self.layout.left.add(self.pinned_apps_widget)\n",
        "restaurar dock anclado junto al botón de aplicaciones",
    )

    layout = root / "shell/settings/layout_model.py"
    try_replace_once(
        layout,
        '    ModuleSlot("pinned_apps", "left", 1),\n'
        '    ModuleSlot("keyboard_cat", "left", 2),\n',
        '    ModuleSlot("applications_menu", "left", 1),\n'
        '    ModuleSlot("pinned_apps", "left", 2),\n'
        '    ModuleSlot("keyboard_cat", "left", 3),\n',
        "layout con botón de apps y dock anclado",
    )
    try_replace_once(
        layout,
        '    ModuleSlot("applications_menu", "left", 1),\n'
        '    ModuleSlot("keyboard_cat", "left", 2),\n',
        '    ModuleSlot("applications_menu", "left", 1),\n'
        '    ModuleSlot("pinned_apps", "left", 2),\n'
        '    ModuleSlot("keyboard_cat", "left", 3),\n',
        "restaurar pinned_apps en el layout por defecto",
    )

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "applications-menu-widget" not in style_text:
        css = """

/* AidyCOS: applications launcher button on the bar. */
window#shell box#shell-left > box.applications-menu-widget,
box.applications-menu-widget {
    margin-top: 4px;
    margin-bottom: 4px;
    padding: 2px 6px;
}

button.applications-menu-button {
    background: transparent;
    border: 0;
    box-shadow: none;
    min-width: 0;
    min-height: 0;
    padding: 4px;
    border-radius: 10px;
    color: @shell_text_primary;
}

button.applications-menu-button:hover {
    background-color: @shell_hover_bg;
}
"""
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "\n" + css, encoding="utf-8")


def ensure_desktop_icons_css(root: Path) -> None:
    """Keep the desktop layer transparent; opaque CSS hid the wallpaper.

    Always append a final force-transparent rule so an earlier opaque
    ``window.desktop-layer`` block (or a partial overlay) cannot win.
    """
    style = root / "shell/style.css"
    text = style.read_text(encoding="utf-8")
    force_marker = "/* AidyCOS: force transparent desktop layer over wallpaper"
    if force_marker in text:
        return
    css = f"""

{force_marker} (must stay last). */
window#shell-desktop.desktop-layer,
window.desktop-layer {{
    background-color: transparent;
}}

eventbox.desktop-icon {{
    background-color: transparent;
    border-radius: 10px;
    padding: 4px;
}}

eventbox.desktop-icon:hover,
eventbox.desktop-icon.selected {{
    background-color: alpha(@shell_accent, 0.18);
}}

label.desktop-icon-label {{
    color: @shell_text_primary;
    font-size: 11px;
    text-shadow: 0 1px 2px alpha(@shell_bg, 0.85);
}}

box.settings-desktop-icons {{
    background-color: alpha(@shell_accent, 0.08);
    border: 1px solid @shell_border_subtle;
    border-radius: 12px;
    padding: 10px 12px;
}}
"""
    backup = style.with_suffix(style.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(style, backup)
    style.write_text(text.rstrip() + "\n" + css, encoding="utf-8")


def install_qt_layer_shell_compat(root: Path) -> None:
    """Backport QML layer-shell properties to Debian 13's LayerShellQt 6.3 API."""
    layer_shell = root / "shell/qt/runtime/layer_shell.py"
    try_replace_once(
        layer_shell,
        '    for root in (Path("/usr/lib/qt6/qml"), Path("/usr/lib64/qt6/qml")):\n',
        '    qml_roots = (\n'
        '        Path("/usr/lib/qt6/qml"),\n'
        '        Path("/usr/lib64/qt6/qml"),\n'
        '        *Path("/usr/lib").glob("*/qt6/qml"),\n'
        '    )\n'
        '    for root in qml_roots:\n',
        "detectar el módulo LayerShellQt en la ruta multiarch de Debian",
    )
    qml_root = root / "shell/qt/qml"
    if not qml_root.is_dir():
        return
    for path in qml_root.rglob("*.qml"):
        original = path.read_text(encoding="utf-8")
        updated = original.replace("LayerShell.Window.screen:", "screen:")
        updated = updated.replace("    LayerShell.Window.activateOnShow: false\n", "")
        # This property was added after Debian 13's LayerShellQt 6.3. QWindow
        # already selects the active output, so leaving it out keeps the OSD
        # on the compositor-selected screen without blocking QML loading.
        updated = updated.replace("    LayerShell.Window.wantsToBeOnActiveScreen: true\n", "")
        if updated == original:
            continue
        backup = path.with_suffix(path.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(path, backup)
        path.write_text(updated, encoding="utf-8")


def install_qt_bar_keyboard_cat_compat(root: Path) -> None:
    """Read the current GTK keyboard-cat state from the Qt bar adapter."""
    path = root / "shell/qt/host/bar.py"
    if not path.is_file():
        return
    try_replace_once(
        path,
        '        cat_file = f"keyboard_frame{cat._frame_index + 1}.svg" if cat._typing else "keyboard_standy.svg"\n',
        '        cat_active = bool(\n'
        '            getattr(cat, "_typing", False)\n'
        '            or getattr(cat, "_pressed_codes", ())\n'
        '            or getattr(cat, "_burst_left", 0)\n'
        '        )\n'
        '        cat_file = f"keyboard_frame{cat._frame_index + 1}.svg" if cat_active else "keyboard_standy.svg"\n',
        "adaptar el estado del gato teclado al contrato de QtBarHost",
    )


QT_BAR_EVENT_KINDS_OLD = (
    '        if kind not in {"layout", "click", "enter", "leave", "reorder", "scroll", '
    '"menu_open", "menu_activate", "menu_close", "menu_geometry"}:\n'
)
QT_BAR_EVENT_KINDS_NEW = (
    '        if kind not in {"layout", "click", "enter", "leave", "reorder", "scroll", '
    '"window_icon", "menu_open", "menu_activate", "menu_close", "menu_geometry"}:\n'
)
QT_BAR_TARGET_CHECK = (
    '            if not isinstance(payload.get("target"), str):\n'
    '                raise BridgeError("invalid bar target")\n'
)
QT_BAR_WINDOW_ADDRESS_CHECK = (
    '            if kind == "window_icon" and (\n'
    '                not isinstance(payload.get("address"), str)\n'
    '                or not 0 < len(payload["address"]) <= 64\n'
    '            ):\n'
    '                raise BridgeError("invalid bar window address")\n'
)


def install_qt_bar_window_icon_event(root: Path) -> None:
    """Let the Qt bar send taskbar icon clicks (``window_icon``) to the host.

    WorkspaceStrip.qml sends ``bar.send("window_icon", ...)`` when a program
    icon is clicked, and QtBarHost.handle() focuses that window, but the bridge
    validator only accepted layout/click/enter/... kinds. The Qt client raised
    BridgeError while encoding, dropped the socket and reconnected: the whole
    bar reloaded (it looks like Jugoo restarting) and the window never got
    focus.
    """
    protocol = root / "shell/qt/bridge/protocol.py"
    if not protocol.is_file():
        return
    try_replace_once(
        protocol,
        QT_BAR_EVENT_KINDS_OLD,
        QT_BAR_EVENT_KINDS_NEW,
        "aceptar clics de iconos de ventana en la barra Qt",
    )
    try_replace_once(
        protocol,
        QT_BAR_TARGET_CHECK,
        QT_BAR_TARGET_CHECK + QT_BAR_WINDOW_ADDRESS_CHECK,
        "validar la dirección de ventana de la barra Qt",
    )


def install_control_center_call_compat(root: Path) -> None:
    """Match legacy app calls when the GTK Bluetooth controller overlay is used."""
    if (root / "shell/qt/runtime/app.py").is_file():
        return
    app = root / "shell/app.py"
    if not app.is_file():
        return
    old = (
        "        self.control_center_controller = ControlCenterController(\n"
        "            self.event_bus,\n"
        "            self.network_service,\n"
        "            self.bluetooth_service,\n"
        "            self.ethernet_widget,\n"
        "            self.bluetooth_widget,\n"
        "            self.power_widget,\n"
        "            self,\n"
        "            phone_service=self.phone_service,\n"
        "            phone_widget=self.phone_widget,\n"
        "            remote_service=self.remote_service,\n"
        "        )\n"
    )
    new = (
        "        self.control_center_controller = ControlCenterController(\n"
        "            self.event_bus,\n"
        "            self.network_service,\n"
        "            self.ethernet_widget,\n"
        "            self.power_widget,\n"
        "            self,\n"
        "            bluetooth_service=self.bluetooth_service,\n"
        "            bluetooth_widget=self.bluetooth_widget,\n"
        "            phone_service=self.phone_service,\n"
        "            phone_widget=self.phone_widget,\n"
        "            remote_service=self.remote_service,\n"
        "        )\n"
    )
    try_replace_once(
        app,
        old,
        new,
        "adaptar argumentos del centro de control al controlador Jugoo",
    )


def install_desktop_icons(root: Path) -> None:
    """Backport Jugoo's desktop-icon support when the published checkout is older."""
    overlay = Path(__file__).parent / "shell"
    for relative in (
        "servicios/escritorio/desktop_icons",
        "widgets/escritorio",
    ):
        source = overlay / relative
        target = root / "shell" / relative
        target.mkdir(parents=True, exist_ok=True)
        for item in source.glob("*.py"):
            destination = target / item.name
            if not destination.exists() or destination.read_bytes() != item.read_bytes():
                if destination.exists():
                    backup = destination.with_suffix(destination.suffix + ".aidycos-backup")
                    if not backup.exists():
                        shutil.copy2(destination, backup)
                shutil.copy2(item, destination)

    runtime_paths = root / "shell/runtime_paths.py"
    runtime_text = runtime_paths.read_text(encoding="utf-8")
    if "DESKTOP_ICONS_PATH" not in runtime_text:
        replace_once(
            runtime_paths,
            "from .config import CLIPBOARD_HISTORY_PATH, CLIPBOARD_IMAGES_DIR, PINNED_APPS_PATH, TASKS_PATH\n",
            "from .config import CLIPBOARD_HISTORY_PATH, CLIPBOARD_IMAGES_DIR, PINNED_APPS_PATH, TASKS_PATH, DESKTOP_ICONS_PATH\n",
            "importar la ruta de iconos del escritorio",
        )
    if "def desktop_icons_path(" not in runtime_text:
        replace_once(
            runtime_paths,
            "def tasks_path() -> Path:\n",
            "def desktop_icons_path() -> Path:\n"
            "    return xdg_data_dir() / DESKTOP_ICONS_PATH\n\n\n"
            "def tasks_path() -> Path:\n",
            "definir almacenamiento de iconos del escritorio",
        )
    identity = root / "shell/identity.py"
    identity_text = identity.read_text(encoding="utf-8")
    if "TITLE_DESKTOP" not in identity_text:
        replace_once(
            identity,
            "TITLE_PINNED_OVERFLOW = f\"{APPLICATION_NAME} Pinned Overflow\"\n",
            "TITLE_PINNED_OVERFLOW = f\"{APPLICATION_NAME} Pinned Overflow\"\n"
            "TITLE_DESKTOP = f\"{APPLICATION_NAME} Desktop Icons\"\n",
            "identificar la capa de iconos del escritorio",
        )
    if "TITLE_PHONE_PANEL" not in identity_text:
        try_replace_once(
            identity,
            'TITLE_NETWORK_PANEL = f"{APPLICATION_NAME} Network Panel"\n',
            'TITLE_NETWORK_PANEL = f"{APPLICATION_NAME} Network Panel"\n'
            'TITLE_PHONE_PANEL = f"{APPLICATION_NAME} Phone Panel"\n',
            "identificar el panel Teléfono del centro de control",
        )
    window_identity = root / "shell/window_identity.py"
    if window_identity.is_file():
        wi_text = window_identity.read_text(encoding="utf-8")
        if "TITLE_PHONE_PANEL" not in wi_text:
            try_replace_once(
                window_identity,
                "    TITLE_NETWORK_PANEL,\n",
                "    TITLE_NETWORK_PANEL,\n"
                "    TITLE_PHONE_PANEL,\n",
                "exportar TITLE_PHONE_PANEL",
            )

    config = root / "shell/config.py"
    config_text = config.read_text(encoding="utf-8")
    if "DESKTOP_ICONS_ENABLED" not in config_text:
        config_text = config_text.rstrip() + (
            "\n\n# AidyCOS: capa de iconos del escritorio (apagada por defecto).\n"
            "DESKTOP_ICONS_ENABLED = False\n"
            "DESKTOP_ICONS_PATH = \"desktop-icons.json\"\n"
            "DESKTOP_ICON_SIZE = 48\n"
            "DESKTOP_ICON_LABEL_WIDTH = 96\n"
            "DESKTOP_ICON_CELL_WIDTH = 104\n"
            "DESKTOP_ICON_CELL_HEIGHT = 96\n"
            "DESKTOP_ICON_DRAG_THRESHOLD_PX = 6\n"
        )
    else:
        # Keep desktop icons off; do not force-enable on overlay refresh.
        config_text = re.sub(
            r"^(\s*DESKTOP_ICONS_ENABLED\s*=\s*)True(\s*)$",
            r"\g<1>False\g<2>",
            config_text,
            count=1,
            flags=re.MULTILINE,
        )
        defaults = {
            "DESKTOP_ICONS_PATH": '"desktop-icons.json"',
            "DESKTOP_ICON_SIZE": "48",
            "DESKTOP_ICON_LABEL_WIDTH": "96",
            "DESKTOP_ICON_CELL_WIDTH": "104",
            "DESKTOP_ICON_CELL_HEIGHT": "96",
            "DESKTOP_ICON_DRAG_THRESHOLD_PX": "6",
        }
        for key, value in defaults.items():
            if not re.search(rf"^\s*{key}\s*=", config_text, re.MULTILINE):
                config_text += f"\n{key} = {value}\n"
    backup = config.with_suffix(config.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(config, backup)
    config.write_text(config_text, encoding="utf-8")

    app = root / "shell/app.py"
    app_text = app.read_text(encoding="utf-8")
    if (
        "self.desktop_icons = DesktopIconsService(" in app_text
        and "self.desktop_icons_layer = DesktopIconsLayer(" in app_text
    ):
        replace_desktop_icons_editor(root, overlay)
        ensure_desktop_icons_css(root)
        return
    replace_once(
        app,
        "from .config import (\n",
        "from .actions import dispatch_action\nfrom .config import (\n",
        "importar acciones para los accesos del escritorio",
    )
    replace_once(
        app,
        "from .servicios.escritorio.hyprland import HyprlandService\n",
        "from .servicios.escritorio.hyprland import HyprlandService\n"
        "from .servicios.escritorio.desktop_icons import DesktopIconsService\n",
        "importar servicio de iconos del escritorio",
    )
    replace_once(
        app,
        "from .widgets.barra.workspace import WorkspaceWidget\n",
        "from .widgets.barra.workspace import WorkspaceWidget\n"
        "from .widgets.escritorio.layer import DesktopIconsLayer\n",
        "importar capa de iconos del escritorio",
    )
    replace_once(
        app,
        "        self.applications = ApplicationsService(self.event_bus)\n",
        "        self.applications = ApplicationsService(self.event_bus)\n"
        "        self.desktop_icons = DesktopIconsService(\n"
        "            self.event_bus,\n"
        "            launch_application=self.applications.launch,\n"
        "            dispatch_action=lambda name: dispatch_action(name, self),\n"
        "        )\n"
        "        self.settings_manager.set_desktop_icons_service(self.desktop_icons)\n",
        "crear servicio de iconos del escritorio",
    )

    manager = root / "shell/settings/manager.py"
    replace_once(
        manager,
        "        self._workspace_hover_setter: Callable[[int], None] | None = None\n",
        "        self._workspace_hover_setter: Callable[[int], None] | None = None\n"
        "        self._desktop_icons = None\n"
        "        self._desktop_icons_enabled_setter: Callable[[bool], None] | None = None\n",
        "guardar referencias del servicio de iconos",
    )
    replace_once(
        manager,
        "    @property\n    def path(self) -> Path:\n",
        "    @property\n    def desktop_icons(self):\n"
        "        return self._desktop_icons\n\n"
        "    def set_desktop_icons_service(self, service) -> None:\n"
        "        self._desktop_icons = service\n\n"
        "    def set_desktop_icons_enabled_hook(self, callback: Callable[[bool], None]) -> None:\n"
        "        self._desktop_icons_enabled_setter = callback\n"
        "        self._hooks[\"escritorio.icons_enabled\"] = self._apply_desktop_icons_enabled\n\n"
        "    @property\n    def path(self) -> Path:\n",
        "exponer el servicio de iconos a configuración",
    )
    replace_once(
        manager,
        "    def _register_builtin_hooks(self) -> None:\n",
        "    def _apply_desktop_icons_enabled(\n"
        "        self, _manager: SettingsManager, _definition: SettingDef, value: Any\n"
        "    ) -> None:\n"
        "        if self._desktop_icons_enabled_setter is not None:\n"
        "            self._desktop_icons_enabled_setter(bool(value))\n\n"
        "    def _register_builtin_hooks(self) -> None:\n",
        "aplicar el ajuste de visibilidad de iconos",
    )

    app_icons = (
        "        self.settings_manager.start()\n\n"
        "        self.desktop_icons_layer = DesktopIconsLayer(\n"
        "            application, self.event_bus, self.desktop_icons\n"
        "        )\n"
        "        self.settings_manager.set_desktop_icons_enabled_hook(\n"
        "            self.desktop_icons_layer.set_enabled\n"
        "        )\n"
        "        self.desktop_icons.start()\n"
        "        enabled = bool(self.settings_manager.get(\"escritorio.icons_enabled\"))\n"
        "        self.desktop_icons_layer.set_enabled(enabled)\n"
        "        if enabled:\n"
        "            self.desktop_icons_layer.show_all()\n\n"
    )
    replace_once(
        app,
        "        self.settings_manager.start()\n\n",
        app_icons,
        "iniciar iconos del escritorio",
    )
    replace_once(
        app,
        "        self.applications.close()\n",
        "        self.applications.close()\n"
        "        self.desktop_icons.close()\n"
        "        if getattr(self, \"desktop_icons_layer\", None) is not None:\n"
        "            self.desktop_icons_layer.destroy()\n",
        "cerrar iconos del escritorio correctamente",
    )

    schema = root / "shell/settings/schema.py"
    schema_block = '''        SettingDef(
            key="escritorio.icons_enabled",
            category=CategoryId.TEMA,
            label="Mostrar iconos del escritorio",
            description="Capa de accesos sobre el fondo del escritorio.",
            value_type="bool",
            default=shell_config.DESKTOP_ICONS_ENABLED,
            config_attr="DESKTOP_ICONS_ENABLED",
            apply=APPLY_LIVE,
            tier="A",
            section="Escritorio",
        ),
        SettingDef(
            key="escritorio.icons_editor",
            category=CategoryId.TEMA,
            label="Accesos directos",
            description="Crear, mover o eliminar iconos del escritorio.",
            value_type="string",
            default="",
            apply=APPLY_LIVE,
            tier="A",
            section="Escritorio",
        ),
'''
    schema_text = schema.read_text(encoding="utf-8")
    if 'key="escritorio.icons_enabled"' not in schema_text:
        anchor = "    )\n\n\ndef settings_by_key"
        if anchor not in schema_text:
            raise SystemExit(f"No se pudo registrar la configuración de iconos: {schema}")
        schema_text = schema_text.replace(anchor, schema_block + anchor, 1)
        backup = schema.with_suffix(schema.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(schema, backup)
        schema.write_text(schema_text, encoding="utf-8")

    pages = root / "shell/widgets/configuraciones/pages.py"
    if pages.is_file():
        editor_file = overlay / "widgets/configuraciones/desktop_icons_editor.py"
        replace_once(
            pages,
            "_CUSTOM_EDITOR_KEYS = frozenset(\n    {\n",
            "_CUSTOM_EDITOR_KEYS = frozenset(\n    {\n        \"escritorio.icons_editor\",\n",
            "registrar el editor de iconos",
        )
        replace_once(
            pages,
            "            elif definition.key == \"widgets.task_priorities_json\":\n"
            "                page.pack_start(_task_priorities_editor(manager, on_change), False, False, 0)\n",
            "            elif definition.key == \"widgets.task_priorities_json\":\n"
            "                page.pack_start(_task_priorities_editor(manager, on_change), False, False, 0)\n"
            "            elif definition.key == \"escritorio.icons_editor\":\n"
            "                page.pack_start(_desktop_icons_editor(manager), False, False, 0)\n",
            "mostrar el editor de iconos en configuración",
        )
        replace_desktop_icons_editor(root, overlay)
    ensure_desktop_icons_css(root)


# Files that the AidyCOS integration branch of Jugoo (Carlos's Qt/QML upstream
# merged with the AidyCOS fork) already carries, with the AidyCOS features of
# these overlay copies merged in. Copying the overlay version over them would
# bring back older code and break the Qt bar/center (see
# integracion/upstream-carlos in the Jugoo repo). Paths are relative to shell/.
AIDYCOS_INTEGRATED_FILES = frozenset(
    {
        "assets/cat/keyboard/keyboard_frame1.svg",
        "assets/cat/keyboard/keyboard_frame2.svg",
        "assets/cat/keyboard/keyboard_standy.svg",
        "controllers/applications.py",
        "controllers/bar_retract.py",
        "controllers/control_center.py",
        "icons.py",
        "popup_handle.py",
        "servicios/bluetooth/__init__.py",
        "servicios/bluetooth/service.py",
        "servicios/escritorio/bar_retract.py",
        "servicios/red/network.py",
        "servicios/red/network_hotspot.py",
        "widgets/aplicaciones/launcher.py",
        "widgets/barra/bluetooth.py",
        "widgets/barra/keyboard_cat.py",
        "widgets/barra/power.py",
        "widgets/barra/stats.py",
        "widgets/centro_control/bluetooth_section.py",
        "widgets/centro_control/popup.py",
        "widgets/centro_control/views.py",
        "widgets/notificaciones/assistant_card.py",
    }
)


def jugoo_has_aidycos_integration(root: Path) -> bool:
    """True for the Jugoo integration branch (upstream Qt + AidyCOS features).

    ``shell/hypr_compat.py`` only exists there: it runs upstream's Lua Hyprland
    dispatches on AidyCOS's classic hyprland.conf session.
    """
    return (root / "shell/hypr_compat.py").is_file()


def _integrated_destination(destination: Path) -> bool:
    parts = destination.parts
    if "shell" not in parts:
        return False
    index = len(parts) - 1 - parts[::-1].index("shell")
    root = Path(*parts[:index])
    relative = "/".join(parts[index + 1 :])
    return relative in AIDYCOS_INTEGRATED_FILES and jugoo_has_aidycos_integration(root)


def install_overlay_file(source: Path, destination: Path) -> None:
    if destination.exists() and destination.read_bytes() == source.read_bytes():
        return
    if destination.exists() and _integrated_destination(destination):
        print(f"Se conserva la versión integrada de Jugoo: {destination.name}", flush=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        backup = destination.with_suffix(destination.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(destination, backup)
    shutil.copy2(source, destination)


def install_bar_icon_assets(root: Path) -> None:
    """Ship the AidyCOS bar icon set with Jugoo instead of relying on GTK themes."""
    source = Path(__file__).parent / "shell/assets/bar-icons"
    destination = root / "shell/assets/bar-icons"
    if not source.is_dir():
        raise SystemExit(f"Faltan los iconos empaquetados de AidyCOS: {source}")
    shutil.copytree(source, destination, dirs_exist_ok=True)


ASSISTANT_CHAT_CSS_MARKER = "/* AidyCOS: Jugoo assistant card as chat bubbles"
DESKTOP_LAYER_LAST_MARKER = "/* AidyCOS: force transparent desktop layer over wallpaper"

ASSISTANT_CHAT_CSS = f"""
{ASSISTANT_CHAT_CSS_MARKER} (messaging-app look, theme colors only). */
.assistant-card,
.assistant-card-content,
box.assistant-card-content,
box.assistant-card.assistant-chat {{
    padding: 0;
    min-width: 360px;
    border-radius: 18px;
}}

box.assistant-card-header,
box.assistant-chat-header {{
    min-height: 0;
    padding: 10px 14px 10px 12px;
    background-color: alpha(@shell_surface_bg_panel, 0.88);
    border-bottom: 1px solid alpha(@shell_border_strong, 0.45);
    border-radius: 18px 18px 0 0;
}}

box.assistant-card-avatar {{
    min-width: 36px;
    min-height: 36px;
    border-radius: 999px;
    background-color: alpha(@shell_accent, 0.20);
    border: 1px solid alpha(@shell_accent, 0.45);
}}

image.assistant-card-icon {{
    min-width: 24px;
    min-height: 24px;
}}

label.assistant-card-title {{
    color: @shell_text_primary;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0;
}}

label.assistant-card-subtitle {{
    color: @shell_text_secondary;
    font-size: 12px;
    font-weight: 400;
    opacity: 1;
}}

box.assistant-card-presence {{
    min-width: 7px;
    min-height: 7px;
    border-radius: 999px;
    background-color: @shell_success;
}}

label.assistant-card-close {{
    color: @shell_text_secondary;
    font-size: 12px;
    padding: 2px 4px;
    opacity: 0.75;
}}

eventbox#shell-assistant-card:hover label.assistant-card-close {{
    color: @shell_text_primary;
    opacity: 1;
}}

scrolledwindow.assistant-chat-scroll,
scrolledwindow.assistant-chat-scroll > viewport,
viewport.assistant-chat-viewport {{
    background-color: transparent;
    border: 0;
    box-shadow: none;
}}

box.assistant-chat-thread {{
    padding: 12px 12px 14px 12px;
}}

box.assistant-bubble {{
    padding: 7px 10px 5px 10px;
    box-shadow: 0 1px 2px alpha(@shell_shadow, 0.65);
}}

box.assistant-bubble-in {{
    margin-right: 36px;
    background-color: @shell_hover_bg;
    border: 1px solid alpha(@shell_border_strong, 0.35);
    border-radius: 4px 14px 14px 14px;
}}

box.assistant-bubble-out {{
    margin-left: 56px;
    background-color: mix(@shell_accent, @shell_hover_bg, 0.62);
    border: 1px solid alpha(@shell_accent, 0.55);
    border-radius: 14px 4px 14px 14px;
}}

label.assistant-bubble-text {{
    color: @shell_text_primary;
    font-size: 14px;
    font-weight: 400;
}}

box.assistant-bubble-footer {{
    margin-top: 1px;
}}

label.assistant-bubble-time,
label.assistant-bubble-origin {{
    color: @shell_text_secondary;
    font-size: 11px;
}}

label.assistant-bubble-origin {{
    opacity: 0.85;
}}

box.assistant-bubble-out label.assistant-bubble-time {{
    color: alpha(@shell_text_primary, 0.78);
}}

label.assistant-bubble-ticks {{
    color: @shell_info;
    font-size: 11px;
    font-weight: 700;
}}
"""


def install_assistant_chat(root: Path) -> None:
    """Jugoo's assistant card as a chat (bubbles, times) instead of a boxed TextView.

    Upstream draws the message in a TextView over the twinkling starfield with
    fractional font sizes, so the text looks soft and the card is a box inside a
    box; its leave handler also passed ``self`` to a one-argument helper.
    """
    target = root / "shell/widgets/notificaciones/assistant_card.py"
    if not target.parent.is_dir():
        print(f"Aviso: se omite la tarjeta de chat del asistente: {target}", flush=True)
        return
    install_overlay_file(
        Path(__file__).parent / "shell/widgets/notificaciones/assistant_card.py",
        target,
    )

    style = root / "shell/style.css"
    if ASSISTANT_CHAT_CSS_MARKER not in style.read_text(encoding="utf-8"):
        _insert_css_before_desktop_block(style, ASSISTANT_CHAT_CSS)


NOTIFICATION_CHAT_CSS_MARKER = "/* AidyCOS: notification history as a chat list"
NOTIFICATION_CHAT_IMPORT = (
    "\n\n# AidyCOS: chat-list rows (widgets/notificaciones/notification_chat_row.py).\n"
    "try:\n"
    "    from .notification_chat_row import NotificationChatRow as _AidyNotificationChatRow\n"
    "except Exception as _aidycos_error:  # keep the stock rows if the overlay breaks\n"
    '    print(f"shell: notification chat rows unavailable: {_aidycos_error}", flush=True)\n'
    "    _AidyNotificationChatRow = NotificationGroupRow\n"
)

NOTIFICATION_CHAT_CSS = f"""
{NOTIFICATION_CHAT_CSS_MARKER} (messaging-app look, theme colors only). */
box.notification-popup-header {{
    padding: 12px 10px 10px 16px;
    border-bottom: 1px solid alpha(@shell_border_strong, 0.45);
}}

label.notification-popup-title {{
    font-size: 15px;
}}

box.notification-popup-list {{
    padding: 6px;
}}

box.notification-chat-row {{
    padding: 10px 10px 10px 10px;
    border-radius: 12px;
    background-color: transparent;
    border: 0;
    border-bottom: 1px solid alpha(@shell_border_strong, 0.22);
}}

box.notification-chat-row:hover {{
    background-color: @shell_hover_bg_soft;
    border-bottom-color: transparent;
}}

box.notification-chat-row-critical {{
    background-color: alpha(@shell_danger, 0.07);
}}

box.notification-chat-avatar {{
    min-width: 40px;
    min-height: 40px;
    border-radius: 999px;
    background-color: alpha(@shell_accent, 0.16);
    border: 1px solid alpha(@shell_accent, 0.30);
}}

box.notification-chat-row-unread box.notification-chat-avatar {{
    border-color: alpha(@shell_accent, 0.70);
}}

label.notification-chat-title {{
    color: @shell_text_primary;
    font-size: 14px;
    font-weight: 500;
    min-width: 0;
}}

box.notification-chat-row-unread label.notification-chat-title {{
    font-weight: 700;
}}

label.notification-chat-time {{
    color: @shell_text_secondary;
    font-size: 11px;
}}

box.notification-chat-row-unread label.notification-chat-time {{
    color: @shell_accent;
    font-weight: 600;
}}

label.notification-chat-preview {{
    color: @shell_text_secondary;
    font-size: 13px;
    min-width: 0;
}}

box.notification-chat-row-unread label.notification-chat-preview {{
    color: alpha(@shell_text_primary, 0.86);
}}

label.notification-chat-badge {{
    background-color: @shell_accent;
    color: @shell_bar_bg;
    font-size: 11px;
    font-weight: 700;
    border-radius: 999px;
    padding: 0 6px;
    min-width: 8px;
    min-height: 20px;
}}

label.notification-chat-badge-read {{
    background-color: alpha(@shell_text_secondary, 0.18);
    color: @shell_text_secondary;
}}

label.notification-chat-urgent {{
    background-color: alpha(@shell_danger, 0.18);
    color: @shell_danger;
    font-size: 10px;
    font-weight: 700;
    border-radius: 999px;
    padding: 1px 7px;
}}

button.notification-chat-menu-button {{
    background: transparent;
    border: 0;
    box-shadow: none;
    border-radius: 999px;
    min-width: 24px;
    min-height: 24px;
    padding: 0;
    color: @shell_text_secondary;
    opacity: 0.55;
}}

box.notification-chat-row:hover button.notification-chat-menu-button,
button.notification-chat-menu-button:checked {{
    opacity: 1;
}}

button.notification-chat-menu-button:hover,
button.notification-chat-menu-button:checked {{
    background-color: @shell_hover_bg;
    color: @shell_text_primary;
}}

popover.notification-chat-menu {{
    background-color: @shell_surface_bg_panel;
    border: 1px solid @shell_border_strong;
    border-radius: 12px;
    padding: 0 4px;
    box-shadow: 0 8px 20px @shell_shadow;
}}

button.notification-chat-menu-item {{
    background: transparent;
    border: 0;
    box-shadow: none;
    border-radius: 8px;
    padding: 6px 10px;
    color: @shell_text_primary;
    font-size: 13px;
}}

button.notification-chat-menu-item:hover {{
    background-color: @shell_hover_bg;
}}

button.notification-chat-menu-item-danger,
button.notification-chat-menu-item-danger image {{
    color: @shell_danger;
}}

box.notification-chat-row entry.notification-reply-entry {{
    border-radius: 999px;
    padding: 2px 12px;
    min-height: 30px;
    font-size: 13px;
}}

/* Group window (hovering a conversation): its notifications as bubbles. */
box.notification-mini-row {{
    background-color: @shell_hover_bg;
    border: 1px solid alpha(@shell_border_strong, 0.35);
    border-radius: 4px 14px 14px 14px;
    padding: 6px 4px 6px 10px;
    margin: 1px 28px 1px 2px;
    box-shadow: 0 1px 2px alpha(@shell_shadow, 0.6);
}}

box.notification-mini-row:hover {{
    background-color: mix(@shell_hover_bg, @shell_accent, 0.12);
}}

box.notification-mini-row image.notification-mini-row-icon {{
    margin-top: 2px;
}}

label.notification-mini-row-summary {{
    font-size: 13px;
}}

label.notification-mini-row-body {{
    color: @shell_text_primary;
    font-size: 13px;
}}

label.notification-mini-row-time {{
    font-size: 11px;
}}
"""


def _insert_css_before_desktop_block(style: Path, css: str) -> None:
    text = style.read_text(encoding="utf-8")
    backup = style.with_suffix(style.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(style, backup)
    # The desktop-layer block asks to stay last; slot new rules before it.
    index = text.find(DESKTOP_LAYER_LAST_MARKER)
    if index >= 0:
        text = text[:index].rstrip() + "\n\n" + css.strip() + "\n\n\n" + text[index:]
    else:
        text = text.rstrip() + "\n\n" + css.strip() + "\n"
    style.write_text(text, encoding="utf-8")


def install_notification_chat(root: Path) -> None:
    """Notification history popup as a chat list (avatar, preview, unread count, ⋯ menu)."""
    popup = root / "shell/widgets/notificaciones/notification_popup.py"
    if not popup.is_file():
        print(f"Aviso: se omite la lista de notificaciones tipo chat: {popup}", flush=True)
        return
    install_overlay_file(
        Path(__file__).parent / "shell/widgets/notificaciones/notification_chat_row.py",
        popup.with_name("notification_chat_row.py"),
    )

    text = popup.read_text(encoding="utf-8")
    if "row = NotificationGroupRow(" not in text and "row = _AidyNotificationChatRow(" not in text:
        print(f"Aviso: se omite la lista de notificaciones tipo chat: {popup}", flush=True)
        return
    try_replace_once(
        popup,
        "row = NotificationGroupRow(",
        "row = _AidyNotificationChatRow(",
        "usar filas tipo chat en las notificaciones",
    )
    text = popup.read_text(encoding="utf-8")
    if "_AidyNotificationChatRow = NotificationGroupRow" not in text:
        popup.write_text(text.rstrip() + NOTIFICATION_CHAT_IMPORT, encoding="utf-8")
    try_replace_once(
        popup,
        "        header.pack_start(actions_row, False, False, 0)\n",
        "        title_row.pack_start(actions_row, False, False, 0)\n",
        "acciones de notificaciones en la fila del título",
    )
    try_replace_once(
        popup,
        'mark_all = Gtk.Button(label="Marcar todas leídas"',
        'mark_all = Gtk.Button(label="Marcar leídas"',
        "acortar «Marcar todas leídas»",
    )
    try_replace_once(
        popup,
        "            spacing=NOTIFICATION_POPUP_LIST_SPACING,\n",
        "            spacing=2,\n",
        "lista de notificaciones sin huecos entre filas",
    )

    style = root / "shell/style.css"
    if NOTIFICATION_CHAT_CSS_MARKER not in style.read_text(encoding="utf-8"):
        _insert_css_before_desktop_block(style, NOTIFICATION_CHAT_CSS)


def install_wallpaper_fix(root: Path) -> None:
    """Wallpaper choices that stick and switch cleanly.

    Upstream always copied the picture to ``current.<ext>``: choosing another
    JPG left the stored path unchanged, so Settings never re-applied it, and
    swaybg was killed before its replacement started (a bare flash).
    """
    overlay = Path(__file__).parent / "shell"
    target = root / "shell/settings/wallpaper.py"
    if not target.is_file():
        print(f"Aviso: se omite el ajuste del fondo de escritorio: {target}", flush=True)
        return
    install_overlay_file(overlay / "settings/wallpaper.py", target)
    tests = root / "shell/tests/test_wallpaper.py"
    if tests.is_file():
        install_overlay_file(overlay / "tests/test_wallpaper.py", tests)


def install_system_volume_read_fallback(audio: Path) -> None:
    """Ensure bar volume state can be read when pactl is down but wpctl works.

    Test PCs sometimes lack a working pipewire-pulse socket. Volume set/toggle
    already falls back to wpctl, but refresh used only pactl JSON — leaving
    system_volume as None and the bar icon stuck on the mute "x".
    """
    text = audio.read_text(encoding="utf-8")
    original = text

    if "def coerce_mute_flag(" not in text:
        helpers = '''
def coerce_mute_flag(value: Any) -> bool:
    """Parse pactl/wpctl mute fields that may be bool, int, or yes/no strings."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value or "").strip().casefold()
    if text in {"1", "true", "yes", "on", "muted"}:
        return True
    if text in {"", "0", "false", "no", "off", "unmuted"}:
        return False
    return False


def build_system_volume_state_from_wpctl(output: str) -> SystemVolumeState | None:
    """Parse `wpctl get-volume` text such as ``Volume: 0.81`` or ``Volume: 0.81 [MUTED]``."""
    text = str(output or "").strip()
    if not text:
        return None
    lowered = text.casefold()
    muted = "[muted]" in lowered or lowered.endswith("muted")
    volume = None
    for token in text.replace("[", " ").replace("]", " ").split():
        try:
            volume = float(token)
            break
        except ValueError:
            continue
    if volume is None:
        return None
    clamped = max(0.0, min(1.5, volume))
    return SystemVolumeState(
        sink_name="@DEFAULT_AUDIO_SINK@",
        sink_description="Salida de audio",
        volume=min(1.0, clamped),
        is_muted=muted,
    )


'''
        anchor = "def build_system_volume_state(\n"
        if anchor not in text:
            print(f"Aviso: no se pudo añadir coerce_mute_flag: {audio}", flush=True)
        else:
            text = text.replace(anchor, helpers + anchor, 1)
            print("Aviso: se añadió coerce_mute_flag / wpctl volume parser", flush=True)

    # Prefer coerce_mute_flag over bool("no") == True.
    text = text.replace(
        "is_muted=bool(selected.get(\"mute\", False)),",
        "is_muted=coerce_mute_flag(selected.get(\"mute\", False)),",
    )
    text = text.replace(
        "is_muted = bool(item.get(\"mute\", False))",
        "is_muted = coerce_mute_flag(item.get(\"mute\", False))",
    )

    # Allow resolving volume from the first sink when get-default-sink is empty.
    old_guard = (
        "    \"\"\"Resolve default-sink volume/mute from pactl sink list JSON.\"\"\"\n"
        "    if not default_sink_name:\n"
        "        return None\n"
        "    target = default_sink_name.strip()\n"
        "    selected: dict[str, Any] | None = None\n"
        "    for item in sinks:\n"
        "        name = str(item.get(\"name\", \"\")).strip()\n"
        "        if name == target:\n"
        "            selected = item\n"
        "            break\n"
    )
    new_guard = (
        "    \"\"\"Resolve default-sink volume/mute from pactl sink list JSON.\"\"\"\n"
        "    target = str(default_sink_name or \"\").strip()\n"
        "    selected: dict[str, Any] | None = None\n"
        "    if target:\n"
        "        for item in sinks:\n"
        "            name = str(item.get(\"name\", \"\")).strip()\n"
        "            if name == target:\n"
        "                selected = item\n"
        "                break\n"
    )
    if old_guard in text:
        text = text.replace(old_guard, new_guard, 1)
        print("Aviso: build_system_volume_state acepta sink por defecto vacío", flush=True)

    if "def _query_system_volume_wpctl(" not in text:
        wpctl_method = '''
    def _query_system_volume_wpctl(self) -> SystemVolumeState | None:
        """Read default sink volume/mute via wpctl when pactl JSON is unavailable."""
        try:
            result = subprocess.run(
                ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        return build_system_volume_state_from_wpctl(result.stdout)

'''
        marker = "    def _query_pactl_json(self, target: str) -> list[dict[str, Any]]:\n"
        if marker not in text:
            print(f"Aviso: no se pudo añadir _query_system_volume_wpctl: {audio}", flush=True)
        else:
            text = text.replace(marker, wpctl_method + marker, 1)
            print("Aviso: se añadió lectura de volumen vía wpctl", flush=True)

    if "self._query_system_volume_wpctl()" not in text:
        old_refresh = (
            "        system_volume = build_system_volume_state(\n"
            "            sinks_raw,\n"
            "            self._query_default_sink_name(),\n"
            "        )\n"
            "        new_snapshot = AudioSnapshot(\n"
        )
        new_refresh = (
            "        system_volume = build_system_volume_state(\n"
            "            sinks_raw,\n"
            "            self._query_default_sink_name(),\n"
            "        )\n"
            "        if system_volume is None:\n"
            "            # pipewire-pulse/pactl may be down while native PipeWire (wpctl) works.\n"
            "            system_volume = self._query_system_volume_wpctl()\n"
            "        new_snapshot = AudioSnapshot(\n"
        )
        if old_refresh not in text:
            print(f"Aviso: no se pudo enganchar fallback wpctl en refresh: {audio}", flush=True)
        else:
            text = text.replace(old_refresh, new_refresh, 1)
            print("Aviso: refresh de audio usa wpctl si pactl no da system_volume", flush=True)

    if text == original:
        return
    backup = audio.with_suffix(audio.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(audio, backup)
    audio.write_text(text, encoding="utf-8")



def install_keyboard_cat(root: Path) -> None:
    """Ship the typing/dancing keyboard cat (assets + listener + bar widget)."""
    overlay = Path(__file__).parent / "shell"
    for relative in (
        Path("servicios/teclado/__init__.py"),
        Path("servicios/teclado/actividad.py"),
        Path("widgets/barra/keyboard_cat.py"),
    ):
        install_overlay_file(overlay / relative, root / "shell" / relative)

    assets_src = overlay / "assets" / "cat" / "keyboard"
    assets_dst = root / "shell" / "assets" / "cat" / "keyboard"
    assets_dst.mkdir(parents=True, exist_ok=True)
    for svg in assets_src.glob("*.svg"):
        install_overlay_file(svg, assets_dst / svg.name)

    config = root / "shell/config.py"
    config_text = config.read_text(encoding="utf-8")
    if not re.search(r"^\s*KEYBOARD_CAT_VERTICAL_INSET\s*=", config_text, re.MULTILINE):
        config_text = config_text.rstrip() + (
            "\n\n# AidyCOS: keyboard cat sizing relative to the bar.\n"
            "KEYBOARD_CAT_VERTICAL_INSET = 0\n"
        )
        backup = config.with_suffix(config.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(config, backup)
        config.write_text(config_text, encoding="utf-8")

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "keyboard-cat-widget" not in style_text:
        css = """

/* AidyCOS: free-floating keyboard cat on the bar floor. */
window#shell box#shell-left > box.keyboard-cat-widget,
box.keyboard-cat-widget {
    background-color: transparent;
    border-radius: 0;
    padding: 0;
    margin: 0 4px 0 6px;
    min-height: 0;
    box-shadow: none;
}

image.keyboard-cat-image {
    min-width: 0;
    min-height: 0;
    background-color: transparent;
}
"""
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "\n" + css, encoding="utf-8")

    app = root / "shell/app.py"
    app_text = app.read_text(encoding="utf-8")
    if "KeyboardCatWidget" in app_text and "KeyboardActivityService" in app_text:
        # Keep the overlay widget/assets even when the checkout already wires them.
        return

    try_replace_once(
        app,
        "from .servicios.tareas.tasks import TasksService\n",
        "from .servicios.tareas.tasks import TasksService\n"
        "from .servicios.teclado.actividad import KeyboardActivityService\n",
        "importar listener del gato teclado",
    )
    try_replace_once(
        app,
        "from .widgets.barra.pinned_apps import PinnedAppsWidget\n",
        "from .widgets.barra.keyboard_cat import KeyboardCatWidget\n"
        "from .widgets.barra.pinned_apps import PinnedAppsWidget\n",
        "importar widget del gato teclado",
    )
    try_replace_once(
        app,
        "        self.media_service = MediaService(self.event_bus)\n",
        "        self.media_service = MediaService(self.event_bus)\n"
        "        self.keyboard_activity = KeyboardActivityService(self.event_bus)\n",
        "crear servicio de actividad de teclado",
    )
    try_replace_once(
        app,
        "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n"
        "        self.layout.left.add(self.pinned_apps_widget)\n",
        "        self.pinned_apps_widget = PinnedAppsWidget(self.event_bus, self)\n"
        "        self.layout.left.add(self.pinned_apps_widget)\n"
        "        self.keyboard_cat_widget = KeyboardCatWidget(self.event_bus, self._bar_host)\n"
        "        self.layout.left.add(self.keyboard_cat_widget)\n",
        "mostrar gato teclado junto al dock",
    )
    # Prefer deferred start when the checkout already uses GLib.idle_add batches.
    if "self.keyboard_activity.start()" not in app.read_text(encoding="utf-8"):
        if "self.keyboard_activity.start" not in app.read_text(encoding="utf-8"):
            try_replace_once(
                app,
                "        self.show_all()\n",
                "        self.keyboard_activity.start()\n"
                "        self.show_all()\n",
                "arrancar listener del gato teclado",
            )
    if "self.keyboard_activity.close()" not in app.read_text(encoding="utf-8"):
        try_replace_once(
            app,
            "        self.event_bus.clear()\n",
            "        self.keyboard_activity.close()\n"
            "        self.event_bus.clear()\n",
            "cerrar listener del gato teclado",
        )

    layout = root / "shell/settings/layout_model.py"
    if layout.is_file():
        layout_text = layout.read_text(encoding="utf-8")
        if "keyboard_cat" not in layout_text:
            try_replace_once(
                layout,
                '    ModuleSlot("pinned_apps", "left", 2),\n',
                '    ModuleSlot("pinned_apps", "left", 2),\n'
                '    ModuleSlot("keyboard_cat", "left", 3),\n',
                "añadir keyboard_cat al layout por defecto",
            )


def install_battery(root: Path) -> None:
    """Backport the UPower/sysfs battery indicator on older Jugoo checkouts."""
    overlay = Path(__file__).parent / "shell"
    for relative in (
        Path("servicios/energia/battery.py"),
        Path("widgets/barra/battery.py"),
    ):
        install_overlay_file(overlay / relative, root / "shell" / relative)

    models = root / "shell/models.py"
    if "class BatterySnapshot:" not in models.read_text(encoding="utf-8"):
        snippet = (overlay / "battery_model.py").read_text(encoding="utf-8")
        replace_once(
            models,
            "@dataclass(frozen=True)\nclass NetworkInterfaceSnapshot:\n",
            snippet + "\n\n@dataclass(frozen=True)\nclass NetworkInterfaceSnapshot:\n",
            "añadir el modelo de estado de batería",
        )

    config = root / "shell/config.py"
    config_text = config.read_text(encoding="utf-8")
    for key, value in {
        "BATTERY_ICON_SIZE": "16",
        "BATTERY_POLL_INTERVAL_SEC": "30",
        "BATTERY_VISIBILITY": '"auto"',
        "BATTERY_LOW_PERCENT": "20",
        "BATTERY_CRITICAL_PERCENT": "10",
    }.items():
        if not re.search(rf"^\s*{key}\s*=", config_text, re.MULTILINE):
            config_text += f"\n{key} = {value}\n"
    if config_text != config.read_text(encoding="utf-8"):
        backup = config.with_suffix(config.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(config, backup)
        config.write_text(config_text, encoding="utf-8")

    app = root / "shell/app.py"
    app_text = app.read_text(encoding="utf-8")
    if "self.battery_service = BatteryService(" in app_text:
        return
    replace_once(
        app,
        "from .servicios.energia.power import PowerService\n",
        "from .servicios.energia.power import PowerService\n"
        "from .servicios.energia.battery import BatteryService\n",
        "importar servicio de batería",
    )
    replace_once(
        app,
        "from .widgets.barra.ethernet import EthernetWidget\n",
        "from .widgets.barra.ethernet import EthernetWidget\n"
        "from .widgets.barra.battery import BatteryWidget\n",
        "importar indicador de batería",
    )
    replace_once(
        app,
        "        self.power_service = PowerService()\n",
        "        self.power_service = PowerService()\n"
        "        self.battery_service = BatteryService(self.event_bus)\n",
        "crear servicio de batería",
    )
    replace_once(
        app,
        "        self.ethernet_widget = EthernetWidget(self.event_bus, self.network_service)\n",
        "        self.ethernet_widget = EthernetWidget(self.event_bus, self.network_service)\n"
        "        self.battery_widget = BatteryWidget(self.event_bus, self.battery_service)\n",
        "crear indicador de batería",
    )
    replace_once(
        app,
        "        self.layout.right.add(self.ethernet_widget)\n",
        "        self.layout.right.add(self.ethernet_widget)\n"
        "        self.layout.right.add(self.battery_widget)\n",
        "mostrar indicador de batería",
    )
    replace_once(
        app,
        "        self.hyprland.start()\n",
        "        self.hyprland.start()\n        self.battery_service.start()\n",
        "iniciar monitoreo de batería",
    )
    replace_once(
        app,
        "        self.network_service.close()\n",
        "        self.network_service.close()\n        self.battery_service.close()\n",
        "cerrar monitoreo de batería",
    )

    schema = root / "shell/settings/schema.py"
    schema_text = schema.read_text(encoding="utf-8")
    if 'key="widgets.battery_visibility"' not in schema_text:
        battery_setting = '''        SettingDef(
            key="widgets.battery_visibility",
            category=CategoryId.WIDGETS,
            label="Indicador de batería",
            description="Automático muestra el nivel si el equipo tiene batería.",
            value_type="choice",
            default=shell_config.BATTERY_VISIBILITY,
            config_attr="BATTERY_VISIBILITY",
            apply=APPLY_LIVE,
            choices=(("auto", "Automático"), ("always", "Siempre"), ("never", "Nunca")),
            tier="A",
            section="Batería",
        ),
'''
        anchor = "    )\n\n\ndef settings_by_key"
        if anchor not in schema_text:
            raise SystemExit(f"No se pudo registrar el indicador de batería: {schema}")
        schema_text = schema_text.replace(anchor, battery_setting + anchor, 1)
        backup = schema.with_suffix(schema.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(schema, backup)
        schema.write_text(schema_text, encoding="utf-8")


def install_network_wifi(root: Path) -> None:
    """Backport Wi-Fi reconnect/scan/connect/share/forget onto older Jugoo checkouts."""
    overlay = Path(__file__).parent / "shell"
    for relative in (
        Path("servicios/red/network.py"),
        Path("servicios/red/network_hotspot.py"),
        Path("servicios/red/wifi_connect_plan.py"),
        Path("widgets/centro_control/network_section.py"),
    ):
        source = overlay / relative
        if source.is_file():
            install_overlay_file(source, root / "shell" / relative)
    # Only replace the control-center popup when the phone/movil stack is present.
    # The overlay popup imports shell.servicios.movil; shipping it alone breaks Jugoo.
    popup_source = overlay / "widgets/centro_control/popup.py"
    movil_ready = (root / "shell/servicios/movil/kdeconnect.py").is_file() and (
        root / "shell/widgets/centro_control/phone_section.py"
    ).is_file()
    if popup_source.is_file() and movil_ready:
        install_overlay_file(
            popup_source,
            root / "shell/widgets/centro_control/popup.py",
        )
    elif popup_source.is_file():
        print(
            "Aviso: se omite popup.py del centro de control "
            "(falta shell/servicios/movil o phone_section).",
            flush=True,
        )

    models = root / "shell/models.py"
    models_text = models.read_text(encoding="utf-8")
    snippets = _load_network_model_snippets()
    saved_field = snippets.WIFI_ACCESS_POINT_SAVED_FIELD
    credentials_snippet = snippets.WIFI_CREDENTIALS_SNIPPET.strip("\n") + "\n"
    credentials_marker = "class WifiCredentials:"
    needs_saved = (
        "class WifiAccessPointSnapshot:" in models_text
        and "saved: bool = False" not in models_text
    )
    needs_credentials = credentials_marker not in models_text

    if needs_saved and needs_credentials:
        replace_once(
            models,
            "    active: bool = False\n\n\n@dataclass(frozen=True)\nclass HotspotClientSnapshot:\n",
            f"    active: bool = False\n{saved_field}\n\n"
            f"{credentials_snippet}\n\n@dataclass(frozen=True)\nclass HotspotClientSnapshot:\n",
            "añadir WifiAccessPointSnapshot.saved y WifiCredentials",
        )
    elif needs_credentials:
        if "class HotspotClientSnapshot:" in models_text:
            replace_once(
                models,
                "@dataclass(frozen=True)\nclass HotspotClientSnapshot:\n",
                f"{credentials_snippet}\n\n@dataclass(frozen=True)\nclass HotspotClientSnapshot:\n",
                "añadir WifiCredentials",
            )
        else:
            print(f"Aviso: se omite el parche de WifiCredentials: {models}", flush=True)
    elif needs_saved:
        try_replace_once(
            models,
            "    active: bool = False\n",
            f"    active: bool = False\n{saved_field}",
            "añadir WifiAccessPointSnapshot.saved",
        )

    popup = root / "shell/widgets/centro_control/popup.py"
    if popup.is_file():
        popup_text = popup.read_text(encoding="utf-8")
        # Broken AidyCOS/older Jugoo wiring: lambda only took (path, password), but
        # network_section passes (path, password, ssid). That TypeError swallowed
        # every UI connect while plain `nmcli device wifi connect` still worked.
        broken_lambda = (
            "                on_connect_wifi=lambda path, password: "
            "network_service.connect_wifi(\n"
            "                    path,\n"
            "                    password,\n"
            "                ),\n"
        )
        fixed_connect = "                on_connect_wifi=network_service.connect_wifi,\n"
        if broken_lambda in popup_text:
            try_replace_once(
                popup,
                broken_lambda,
                fixed_connect,
                "pasar SSID al conectar Wi-Fi desde el centro de control",
            )
            popup_text = popup.read_text(encoding="utf-8")
        elif (
            "on_connect_wifi=lambda path, password:" in popup_text
            and "on_connect_wifi=network_service.connect_wifi," not in popup_text
        ):
            try_replace_once(
                popup,
                "                on_connect_wifi=lambda path, password: network_service.connect_wifi(\n"
                "                    path,\n"
                "                    password,\n"
                "                ),\n",
                fixed_connect,
                "pasar SSID al conectar Wi-Fi desde el centro de control",
            )
            popup_text = popup.read_text(encoding="utf-8")

        if "on_forget_wifi=" not in popup_text:
            patched = try_replace_once(
                popup,
                "                on_apply_hotspot=network_service.apply_hotspot_config,\n"
                "            )\n",
                "                on_apply_hotspot=network_service.apply_hotspot_config,\n"
                "                on_forget_wifi=network_service.forget_wifi,\n"
                "                on_request_wifi_credentials="
                "network_service.request_active_wifi_credentials,\n"
                "            )\n",
                "conectar forget/share Wi-Fi en el centro de control",
            )
            if not patched:
                try_replace_once(
                    popup,
                    "                on_apply_hotspot=network_service.apply_hotspot_config,\n",
                    "                on_apply_hotspot=network_service.apply_hotspot_config,\n"
                    "                on_forget_wifi=network_service.forget_wifi,\n"
                    "                on_request_wifi_credentials="
                    "network_service.request_active_wifi_credentials,\n",
                    "conectar forget/share Wi-Fi en el centro de control",
                )
            elif "on_request_wifi_credentials=" not in popup.read_text(encoding="utf-8"):
                try_replace_once(
                    popup,
                    "                on_forget_wifi=network_service.forget_wifi,\n",
                    "                on_forget_wifi=network_service.forget_wifi,\n"
                    "                on_request_wifi_credentials="
                    "network_service.request_active_wifi_credentials,\n",
                    "conectar request_wifi_credentials en el centro de control",
                )

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    css_parts: list[str] = []
    if "control-center-wifi-share" not in style_text:
        css_parts.append(
            "\nbox.control-center-wifi-share {\n"
            "    padding: 6px 0;\n"
            "}\n"
        )
    if "control-center-wifi-list" not in style_text:
        css_parts.append(
            "\nlistbox.control-center-wifi-list {\n"
            "    background: transparent;\n"
            "}\n"
            "\nrow.control-center-wifi-row {\n"
            "    border-radius: 8px;\n"
            "    margin: 2px 0;\n"
            "}\n"
            "\nrow.control-center-wifi-row-active {\n"
            "    background-color: @shell_hover_bg_faint;\n"
            "}\n"
            "\nlabel.control-center-wifi-ssid {\n"
            "    color: @shell_text_primary;\n"
            "}\n"
        )
    if css_parts:
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "".join(css_parts), encoding="utf-8")


def install_bluetooth(root: Path) -> None:
    """Install BlueZ-backed Bluetooth panel + bar indicator (Wi-Fi-like UX)."""
    qt_shell = (root / "shell/qt/runtime/app.py").is_file()
    overlay = Path(__file__).parent / "shell"
    bluetooth_overlays = (
        Path("servicios/bluetooth/__init__.py"),
        Path("servicios/bluetooth/service.py"),
        Path("widgets/centro_control/bluetooth_section.py"),
        Path("widgets/centro_control/views.py"),
        Path("widgets/centro_control/popup.py"),
        Path("widgets/barra/bluetooth.py"),
        Path("controllers/control_center.py"),
    )
    if jugoo_has_aidycos_integration(root):
        print("Se conserva el Bluetooth integrado (Carlos + teléfono/remoto de AidyCOS)", flush=True)
        return
    if qt_shell:
        # Keep the integrated service, indicator and controller. The GTK popup
        # imports the compatibility service module, so ship only its panel files.
        legacy_gtk_only = {
            Path("servicios/bluetooth/__init__.py"),
            Path("servicios/bluetooth/service.py"),
            Path("widgets/centro_control/bluetooth_section.py"),
            Path("widgets/centro_control/views.py"),
            Path("widgets/centro_control/popup.py"),
        }
        for relative in bluetooth_overlays:
            if relative not in legacy_gtk_only:
                continue
            source = overlay / relative
            if source.is_file():
                install_overlay_file(source, root / "shell" / relative)
        print("Se conservan el servicio, indicador y controlador Bluetooth integrados de Jugoo", flush=True)
        return
    for relative in bluetooth_overlays:
        source = overlay / relative
        if source.is_file():
            install_overlay_file(source, root / "shell" / relative)

    models = root / "shell/models.py"
    models_text = models.read_text(encoding="utf-8")
    if "class BluetoothSnapshot:" not in models_text:
        spec = importlib.util.spec_from_file_location(
            "aidycos_bluetooth_models",
            overlay / "bluetooth_models.py",
        )
        if spec is None or spec.loader is None:
            raise SystemExit(f"No se pudo cargar el parche Bluetooth: {overlay / 'bluetooth_models.py'}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        block = module.BLUETOOTH_MODELS_SNIPPET.strip("\n") + "\n"
        if "class NetworkInterfaceSnapshot:" in models_text:
            replace_once(
                models,
                "@dataclass(frozen=True)\nclass NetworkInterfaceSnapshot:\n",
                block + "\n\n@dataclass(frozen=True)\nclass NetworkInterfaceSnapshot:\n",
                "añadir modelos Bluetooth",
            )
        else:
            backup = models.with_suffix(models.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(models, backup)
            models.write_text(models_text.rstrip() + "\n\n" + block, encoding="utf-8")

    app = root / "shell/app.py"
    app_text = app.read_text(encoding="utf-8")
    if "self.bluetooth_service = BluetoothService(" not in app_text:
        try_replace_once(
            app,
            "from .servicios.red.network import NetworkService\n",
            "from .servicios.red.network import NetworkService\n"
            "from .servicios.bluetooth.service import BluetoothService\n",
            "importar servicio Bluetooth",
        )
        try_replace_once(
            app,
            "from .widgets.barra.ethernet import EthernetWidget\n",
            "from .widgets.barra.ethernet import EthernetWidget\n"
            "from .widgets.barra.bluetooth import BluetoothWidget\n",
            "importar indicador Bluetooth",
        )
        try_replace_once(
            app,
            "        self.network_service = NetworkService(self.event_bus)\n",
            "        self.network_service = NetworkService(self.event_bus)\n"
            "        self.bluetooth_service = BluetoothService(self.event_bus)\n",
            "crear servicio Bluetooth",
        )
        try_replace_once(
            app,
            "        self.ethernet_widget = EthernetWidget(self.event_bus, self.network_service)\n",
            "        self.ethernet_widget = EthernetWidget(self.event_bus, self.network_service)\n"
            "        self.bluetooth_widget = BluetoothWidget(self.event_bus, self.bluetooth_service)\n",
            "crear indicador Bluetooth",
        )
        try_replace_once(
            app,
            "        self.layout.right.add(self.ethernet_widget)\n",
            "        self.layout.right.add(self.ethernet_widget)\n"
            "        self.layout.right.add(self.bluetooth_widget)\n",
            "mostrar indicador Bluetooth",
        )
        try_replace_once(
            app,
            "        self.hyprland.start()\n",
            "        self.hyprland.start()\n        self.bluetooth_service.start()\n",
            "iniciar monitoreo Bluetooth",
        )
        try_replace_once(
            app,
            "        self.network_service.close()\n",
            "        self.network_service.close()\n        self.bluetooth_service.close()\n",
            "cerrar monitoreo Bluetooth",
        )
        # Prefer passing bluetooth into the control-center controller when possible.
        try_replace_once(
            app,
            "        self.control_center_controller = ControlCenterController(\n"
            "            self.event_bus,\n"
            "            self.network_service,\n"
            "            self.ethernet_widget,\n"
            "            self.power_widget,\n"
            "            self,\n"
            "        )\n",
            "        self.control_center_controller = ControlCenterController(\n"
            "            self.event_bus,\n"
            "            self.network_service,\n"
            "            self.ethernet_widget,\n"
            "            self.power_widget,\n"
            "            self,\n"
            "            bluetooth_service=self.bluetooth_service,\n"
            "            bluetooth_widget=self.bluetooth_widget,\n"
            "        )\n",
            "conectar Bluetooth al centro de control",
        )

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "box.bluetooth-widget" not in style_text:
        css = (
            "\nbox.bluetooth-widget { margin: 0 2px; }\n"
            "box.bluetooth-widget button.bluetooth-button {\n"
            "    padding: 0; min-width: 0; min-height: 0; background: transparent;\n"
            "    border: none; box-shadow: none; color: @shell_text_primary;\n"
            "}\n"
        )
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + css, encoding="utf-8")
        style_text = style.read_text(encoding="utf-8")

    if "bluetooth-state-connected" not in style_text:
        connected_css = (
            "\n/* AidyCOS: Bluetooth bar icon turns blue while a device is connected. */\n"
            "box.bluetooth-widget button.bluetooth-button.bluetooth-state-connected,\n"
            "box.bluetooth-widget button.bluetooth-button.bluetooth-state-connected image.bluetooth-icon,\n"
            "image.bluetooth-device-connected {\n"
            "    color: #4da3ff;\n"
            "}\n"
        )
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + connected_css, encoding="utf-8")


VOICE_ACTIONS_ANCHOR = (
    "    ShellAction(\n"
    '        "notifications",\n'
    '        "Toggle notifications history panel",\n'
    '        legacy_flags=("--toggle-notifications",),\n'
    "    ),\n"
)
VOICE_ACTIONS_NEW = (
    "    ShellAction(\n"
    '        "wifi",\n'
    '        "Toggle the Wi-Fi networks panel (AidyCOS)",\n'
    "    ),\n"
    "    ShellAction(\n"
    '        "bluetooth",\n'
    '        "Toggle the Bluetooth devices panel (AidyCOS)",\n'
    "    ),\n"
)
VOICE_HANDLERS_ANCHOR = '        "notifications": lambda: shell.toggle_notifications(),\n'
VOICE_HANDLERS_NEW = (
    '        "wifi": lambda: shell.control_center_controller.toggle_network_panel(),\n'
    '        "bluetooth": lambda: shell.control_center_controller.toggle_bluetooth_panel(),\n'
)
VOICE_CATALOG_ANCHOR = "    ordered: list[VoiceCommand] = list(builtin_voice_commands())\n"
VOICE_CATALOG_NEW = (
    "    # AidyCOS: installed apps, Wi-Fi/Bluetooth panels, volume, closing windows.\n"
    "    from .aidycos_comandos import aidycos_voice_commands_safe\n"
    "\n"
    "    ordered.extend(aidycos_voice_commands_safe())\n"
)
VOICE_MATCH_ANCHOR = (
    "    for command in catalog:\n"
    "        for phrase in command.normalized_phrases:\n"
)
VOICE_MATCH_NEW = (
    "    from .aidycos_comandos import command_allowed  # AidyCOS\n"
    "\n"
    "    for command in catalog:\n"
    "        if not command_allowed(command, cleaned):\n"
    "            continue\n"
    "        for phrase in command.normalized_phrases:\n"
)
VOICE_CLOCK_ANCHOR = "    catalog = commands if commands is not None else build_voice_catalog()\n"
VOICE_CLOCK_NEW = (
    "    # AidyCOS: Reloj (cronómetro, temporizador, alarmas) con números hablados.\n"
    "    from .aidycos_reloj import clock_voice_command\n"
    "\n"
    "    clock = clock_voice_command(cleaned)\n"
    "    if clock is not None:\n"
    "        return MatchResult(command=clock, phrase=cleaned, score=1.0, transcript=cleaned)\n"
)
VOICE_EXECUTE_ANCHOR = '        raise RuntimeError(f"Tipo de comando desconocido: {kind}")\n'
VOICE_EXECUTE_NEW = (
    '        if kind == "system":  # AidyCOS: volumen, paneles, cerrar ventanas\n'
    "            from ..servicios.voz.aidycos_comandos import run_system_voice_command\n"
    "\n"
    "            run_system_voice_command(target, self._shell)\n"
    "            return\n"
)


def install_voice_commands(root: Path) -> None:
    """Teach Super+I (Jugoo voice listen) the AidyCOS commands.

    Needs the control-center controller from install_bluetooth (open_*_panel).
    Reloj commands («temporizador de cinco minutos») run ``aidyreloj``.
    """
    voz = root / "shell/servicios/voz"
    if not (voz / "phrases.py").is_file():
        print("Aviso: este Jugoo no tiene comandos de voz; se omiten los de AidyCOS.", flush=True)
        return
    overlay = Path(__file__).parent / "shell"
    for name in ("aidycos_comandos.py", "aidycos_reloj.py"):
        install_overlay_file(overlay / "servicios/voz" / name, voz / name)

    phrases = voz / "phrases.py"
    if VOICE_CATALOG_NEW not in phrases.read_text(encoding="utf-8"):
        try_replace_once(
            phrases,
            VOICE_CATALOG_ANCHOR,
            VOICE_CATALOG_ANCHOR + VOICE_CATALOG_NEW,
            "añadir comandos de voz AidyCOS al catálogo",
        )
    try_replace_once(
        voz / "match.py",
        VOICE_MATCH_ANCHOR,
        VOICE_MATCH_NEW,
        "exigir «cierra» antes de cerrar aplicaciones por voz",
    )
    match = voz / "match.py"
    if VOICE_CLOCK_NEW not in match.read_text(encoding="utf-8"):
        try_replace_once(
            match,
            VOICE_CLOCK_ANCHOR,
            VOICE_CLOCK_NEW + VOICE_CLOCK_ANCHOR,
            "entender temporizador, cronómetro y alarmas por voz",
        )
    controller = root / "shell/controllers/voice_listen.py"
    if controller.is_file() and VOICE_EXECUTE_NEW not in controller.read_text(encoding="utf-8"):
        try_replace_once(
            controller,
            VOICE_EXECUTE_ANCHOR,
            VOICE_EXECUTE_NEW + VOICE_EXECUTE_ANCHOR,
            "ejecutar comandos de voz del sistema",
        )

    actions = root / "shell/actions.py"
    if actions.is_file():
        actions_text = actions.read_text(encoding="utf-8")
        if VOICE_ACTIONS_NEW not in actions_text:
            try_replace_once(
                actions,
                VOICE_ACTIONS_ANCHOR,
                VOICE_ACTIONS_ANCHOR + VOICE_ACTIONS_NEW,
                "acciones wifi y bluetooth",
            )
        if VOICE_HANDLERS_NEW not in actions.read_text(encoding="utf-8"):
            try_replace_once(
                actions,
                VOICE_HANDLERS_ANCHOR,
                VOICE_HANDLERS_ANCHOR + VOICE_HANDLERS_NEW,
                "conectar acciones wifi y bluetooth",
            )


def install_printers(root: Path) -> None:
    """Add Configuraciones → Impresoras (CUPS list + system-config-printer)."""
    # This page is implemented for the old GTK settings stack. Do not create a
    # partial page registration on the Qt/QML layout, which has no pages.py/pane.py.
    legacy_pages = root / "shell/widgets/configuraciones/pages.py"
    legacy_pane = root / "shell/widgets/configuraciones/pane.py"
    if not legacy_pages.is_file() or not legacy_pane.is_file():
        print("Aviso: se omite la página GTK de impresoras: este Jugoo usa ajustes Qt/QML", flush=True)
        return
    overlay = Path(__file__).parent / "shell"
    for relative in (
        Path("servicios/impresoras/__init__.py"),
        Path("servicios/impresoras/service.py"),
        Path("widgets/configuraciones/printers_page.py"),
    ):
        install_overlay_file(overlay / relative, root / "shell" / relative)

    schema = root / "shell/settings/schema.py"
    schema_text = schema.read_text(encoding="utf-8")
    if "IMPRESORAS" not in schema_text:
        try_replace_once(
            schema,
            '    ATAJOS = "atajos"\n    AVANZADO = "avanzado"\n',
            '    ATAJOS = "atajos"\n'
            '    IMPRESORAS = "impresoras"\n'
            '    AVANZADO = "avanzado"\n',
            "registrar categoría Impresoras",
        )
        try_replace_once(
            schema,
            '    CategoryId.ATAJOS: ("Atajos", "Atajos de teclado activos (solo lectura)"),\n'
            '    CategoryId.AVANZADO: ("Avanzado", "Rendimiento e integraciones"),\n',
            '    CategoryId.ATAJOS: ("Atajos", "Atajos de teclado activos (solo lectura)"),\n'
            '    CategoryId.IMPRESORAS: (\n'
            '        "Impresoras",\n'
            '        "Gestionar impresoras CUPS y compartir el catálogo con otros PCs.",\n'
            "    ),\n"
            '    CategoryId.AVANZADO: ("Avanzado", "Rendimiento e integraciones"),\n',
            "añadir metadatos de Impresoras",
        )
    else:
        try_replace_once(
            schema,
            '"Gestionar impresoras CUPS y abrir el gestor del sistema."',
            '"Gestionar impresoras CUPS y compartir el catálogo con otros PCs."',
            "actualizar descripción de Impresoras",
        )

    pages = root / "shell/widgets/configuraciones/pages.py"
    try_replace_once(
        pages,
        "from .shortcuts_page import build_shortcuts_page\n",
        "from .printers_page import build_printers_page\n"
        "from .shortcuts_page import build_shortcuts_page\n",
        "importar página de impresoras",
    )
    try_replace_once(
        pages,
        "    if category is CategoryId.ATAJOS:\n"
        "        return build_shortcuts_page()\n",
        "    if category is CategoryId.ATAJOS:\n"
        "        return build_shortcuts_page()\n"
        "    if category is CategoryId.IMPRESORAS:\n"
        "        return build_printers_page()\n",
        "mostrar página de impresoras",
    )

    # Insert catalog-free Impresoras next to Atajos (before Avanzado).
    pane = root / "shell/widgets/configuraciones/pane.py"
    pane_text = pane.read_text(encoding="utf-8")
    if "IMPRESORAS" not in pane_text:
        old_ordered = '''def ordered_categories(manager: SettingsManager) -> tuple[CategoryId, ...]:
    """Nav order for the live Settings UI (launcher settings mode).

    ``CategoryId.ATAJOS`` is catalog-free (no SettingDef) so it never appears in
    ``categories_present()``; insert it once before Avanzado for the real menu.
    """
    ordered = (CategoryId.GENERAL,) + tuple(
        category
        for category in manager.categories_present()
        if category is not CategoryId.GENERAL
    )
    if CategoryId.ATAJOS in ordered:
        return ordered
    insert_at = len(ordered)
    for index, category in enumerate(ordered):
        if category is CategoryId.AVANZADO:
            insert_at = index
            break
    return ordered[:insert_at] + (CategoryId.ATAJOS,) + ordered[insert_at:]
'''
        new_ordered = '''def ordered_categories(manager: SettingsManager) -> tuple[CategoryId, ...]:
    """Nav order for the live Settings UI (launcher settings mode).

    Catalog-free categories (Atajos, Impresoras) never appear in
    ``categories_present()``; insert them once before Avanzado.
    """
    ordered = (CategoryId.GENERAL,) + tuple(
        category
        for category in manager.categories_present()
        if category is not CategoryId.GENERAL
    )
    extras = []
    if CategoryId.ATAJOS not in ordered:
        extras.append(CategoryId.ATAJOS)
    if hasattr(CategoryId, "IMPRESORAS") and CategoryId.IMPRESORAS not in ordered:
        extras.append(CategoryId.IMPRESORAS)
    if not extras:
        return ordered
    insert_at = len(ordered)
    for index, category in enumerate(ordered):
        if category is CategoryId.AVANZADO:
            insert_at = index
            break
    return ordered[:insert_at] + tuple(extras) + ordered[insert_at:]
'''
        if old_ordered in pane_text:
            backup = pane.with_suffix(pane.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(pane, backup)
            pane.write_text(pane_text.replace(old_ordered, new_ordered, 1), encoding="utf-8")
        else:
            print(f"Aviso: se omite el orden de Impresoras en pane.py: {pane}", flush=True)

    settings_overlay = root / "shell/widgets/configuraciones/overlay.py"
    overlay_text = settings_overlay.read_text(encoding="utf-8")
    if "IMPRESORAS" not in overlay_text:
        old_block = '''        # Atajos is catalog-free (read-only registry page); always offer it.
        if CategoryId.ATAJOS not in ordered:
            insert_at = len(ordered)
            for index, cat in enumerate(ordered):
                if cat is CategoryId.AVANZADO:
                    insert_at = index
                    break
            ordered = ordered[:insert_at] + (CategoryId.ATAJOS,) + ordered[insert_at:]
'''
        new_block = '''        # Catalog-free pages (Atajos, Impresoras); always offer them.
        extras = []
        if CategoryId.ATAJOS not in ordered:
            extras.append(CategoryId.ATAJOS)
        if hasattr(CategoryId, "IMPRESORAS") and CategoryId.IMPRESORAS not in ordered:
            extras.append(CategoryId.IMPRESORAS)
        if extras:
            insert_at = len(ordered)
            for index, cat in enumerate(ordered):
                if cat is CategoryId.AVANZADO:
                    insert_at = index
                    break
            ordered = ordered[:insert_at] + tuple(extras) + ordered[insert_at:]
'''
        if old_block in overlay_text:
            backup = settings_overlay.with_suffix(settings_overlay.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(settings_overlay, backup)
            settings_overlay.write_text(
                overlay_text.replace(old_block, new_block, 1),
                encoding="utf-8",
            )
        else:
            print(
                f"Aviso: se omite el menú de Impresoras en overlay.py: {settings_overlay}",
                flush=True,
            )

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "settings-printer-row" not in style_text:
        css = (
            "\nbox.settings-printer-row {\n"
            "    padding: 8px 0;\n"
            "    border-bottom: 1px solid alpha(@shell_text_primary, 0.12);\n"
            "}\n"
        )
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "\n" + css, encoding="utf-8")


def install_session_menu_keyboard_focus(root: Path) -> None:
    """Session menu: Cancel + Esc, short Alt+F4 grace, dismiss on focus loss.

    An earlier sticky-until-enter patch left the menu stuck until Alt+F4 again.
    Ship full overlay copies so both fresh and sticky-broken installs recover.
    """
    if (root / "shell/qt/runtime/app.py").is_file():
        print("Se conservan los manejadores de popup Qt/QML de Jugoo", flush=True)
        return
    overlay = Path(__file__).parent / "shell"
    popup_src = overlay / "popup_handle.py"
    power_src = overlay / "widgets/barra/power.py"
    if not popup_src.is_file() or not power_src.is_file():
        print("Aviso: faltan overlays del menú de sesión.", flush=True)
        return
    install_overlay_file(popup_src, root / "shell/popup_handle.py")
    install_overlay_file(power_src, root / "shell/widgets/barra/power.py")


def install_native_window_focus(root: Path) -> None:
    """Dock/launcher clicks must raise floating windows, not only steal focus.

    Upstream Jugoo sometimes dispatches a Lua ``hl.dsp.focus`` expression that
    Hyprland ignores; even a plain ``focuswindow`` can leave another float on
    top. Always use sequential ``focuswindow`` → ``bringactivetotop`` →
    ``alterzorder top`` (never batch the raise with focus).
    """
    service = root / "shell/servicios/escritorio/hyprland.py"
    if not service.is_file():
        return
    text = service.read_text(encoding="utf-8")
    marker = "# AidyCOS: native focuswindow + alterzorder for dock clicks."
    raise_marker = "# AidyCOS: sequential bringactivetotop after focus."
    ventanas_marker = "# AidyCOS: dock clicks go through ventanas focus (restore minimized)."
    if ventanas_marker in text:
        return
    pattern = re.compile(
        r"    def _focus_window\(self, address: str\) -> None:\n"
        r"(?:.*\n)*?"
        r"(?=    def )",
    )
    match = pattern.search(text)
    if match is None:
        print(
            f"Aviso: no se ajustó el foco de ventanas (API distinta): {service}",
            flush=True,
        )
        return
    replacement = f'''    def _focus_window(self, address: str) -> None:
        {marker}
        {raise_marker}
        {ventanas_marker}
        # Prefer ventanas: restores special:minimizados, toggles minimize when
        # already focused, and raises floats. Fall back to hyprctl if missing.
        ventanas = Path.home() / ".config/hypr/scripts/ventanas"
        if ventanas.is_file():
            try:
                subprocess.run(
                    [str(ventanas), "focus", address],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                return
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass

        def dispatch(dispatcher: str, argument: str | None = None) -> None:
            command = ["hyprctl", "dispatch", dispatcher]
            if argument:
                command.append(argument)
            try:
                subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                stderr = ""
                if isinstance(error, subprocess.CalledProcessError):
                    stderr = (error.stderr or error.stdout or "").strip()
                detail = f": {{stderr}}" if stderr else ""
                raise HyprlandError(f"could not execute Hyprland dispatch{{detail}}") from error

        dispatch("focuswindow", f"address:{{address}}")
        dispatch("bringactivetotop")
        dispatch("alterzorder", f"top,address:{{address}}")

'''
    # Path is used by the replacement; ensure the module imports it.
    if "from pathlib import Path" not in text and "import pathlib" not in text:
        text = text.replace("import subprocess\n", "import subprocess\nfrom pathlib import Path\n", 1)
    backup = service.with_suffix(service.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(service, backup)
    service.write_text(text[: match.start()] + replacement + text[match.end() :], encoding="utf-8")


def install_persistent_workspaces(root: Path) -> None:
    """Do not reserve empty desktop slots 1–5 on the Jugoo strip.

    Forcing PERSISTENT_WORKSPACES=5 made every PC show four empty dots/squares
    even with a single desktop in use. Restore Jugoo's live Hyprland list so
    only real desktops appear — and occupied ones show their app icons.
    """
    config = root / "shell/config.py"
    # Undo a previous AidyCOS pass that forced 5 empty slots.
    try_replace_once(
        config,
        "PERSISTENT_WORKSPACES: int | None = 5\n",
        "PERSISTENT_WORKSPACES: int | None = None\n",
        "quitar escritorios vacíos reservados en la barra",
    )
    try_replace_once(
        config,
        "PERSISTENT_WORKSPACES = 5\n",
        "PERSISTENT_WORKSPACES = None\n",
        "quitar escritorios vacíos reservados (asignación simple)",
    )


def install_stats_fan_tooltip(root: Path) -> None:
    """Bar shows only the fan; CPU and RAM appear in its hover text."""
    overlay = Path(__file__).parent / "shell"
    install_overlay_file(
        overlay / "widgets/barra/stats.py",
        root / "shell/widgets/barra/stats.py",
    )


def install_host_identity(root: Path) -> None:
    """Discreet hostname on the left of the bar (tooltip user@host)."""
    overlay = Path(__file__).parent / "shell"
    install_overlay_file(
        overlay / "widgets/barra/host_identity.py",
        root / "shell/widgets/barra/host_identity.py",
    )

    app = root / "shell/app.py"
    try_replace_once(
        app,
        "from .widgets.barra.applications import ApplicationsMenuWidget\n",
        "from .widgets.barra.applications import ApplicationsMenuWidget\n"
        "from .widgets.barra.host_identity import HostIdentityWidget\n",
        "importar identidad del equipo",
    )
    # After the apps grid (still left side). Before active-window the label
    # was crushed to "…" by the fixed-width active-window block.
    try_replace_once(
        app,
        "        self.applications_menu_widget = ApplicationsMenuWidget(self.toggle_launcher)\n"
        "        self.layout.left.add(self.applications_menu_widget)\n",
        "        self.applications_menu_widget = ApplicationsMenuWidget(self.toggle_launcher)\n"
        "        self.layout.left.add(self.applications_menu_widget)\n"
        "        self.host_identity_widget = HostIdentityWidget()\n"
        "        self.layout.left.add(self.host_identity_widget)\n",
        "mostrar nombre del equipo a la izquierda de la barra",
    )

    layout = root / "shell/settings/layout_model.py"
    if layout.is_file():
        try_replace_once(
            layout,
            '    ModuleSlot("applications_menu", "left", 1),\n'
            '    ModuleSlot("pinned_apps", "left", 2),\n',
            '    ModuleSlot("applications_menu", "left", 1),\n'
            '    ModuleSlot("host_identity", "left", 2),\n'
            '    ModuleSlot("pinned_apps", "left", 3),\n',
            "layout: identidad del equipo tras el menú de apps",
        )

    # Free horizontal room so left+hostname does not shove the power button
    # off the right edge of the bar.
    config = root / "shell/config.py"
    try_replace_once(
        config,
        "ACTIVE_WINDOW_WIDTH = 280\n",
        "ACTIVE_WINDOW_WIDTH = 220\n",
        "dejar hueco al nombre del equipo sin correr el apagado",
    )

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "host-identity-widget" not in style_text:
        css = """

/* AidyCOS: discreet PC hostname — minimal width so the power button stays put. */
window#shell box#shell-left > box.host-identity-widget,
box.host-identity-widget {
    margin: 0 2px 0 0;
    padding: 0 2px;
    min-width: 0;
    min-height: 0;
    background-color: transparent;
    box-shadow: none;
    border-radius: 0;
}
label.host-identity-label {
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0;
    opacity: 0.7;
    color: @shell_text_primary;
}
"""
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "\n" + css, encoding="utf-8")
    else:
        # Tighten an older, bulkier hostname style if present.
        try_replace_once(
            style,
            "label.host-identity-label {\n"
            "    font-size: 12px;\n"
            "    font-weight: 700;\n"
            "    letter-spacing: 0.03em;\n"
            "    opacity: 0.88;\n"
            "    color: @shell_text_primary;\n"
            "}\n",
            "label.host-identity-label {\n"
            "    font-size: 10px;\n"
            "    font-weight: 600;\n"
            "    letter-spacing: 0;\n"
            "    opacity: 0.7;\n"
            "    color: @shell_text_primary;\n"
            "}\n",
            "compactar etiqueta del equipo",
        )


def install_native_workspace_dispatch(root: Path) -> None:
    """Use Hyprland's built-in workspace dispatcher for strip clicks."""
    service = root / "shell/servicios/escritorio/hyprland.py"
    text = service.read_text(encoding="utf-8")
    marker = "# AidyCOS: standard Hyprland workspace dispatch (+ minimizados → restore)."
    if marker in text:
        return
    pattern = re.compile(
        r"    def _dispatch_workspace\(\n.*?(?=    @staticmethod\n"
        r"    def _special_workspace_expression)",
        re.DOTALL,
    )
    match = pattern.search(text)
    if match is None:
        # Newer Jugoo checkouts may already use a different workspace dispatcher.
        print(
            f"Aviso: no se ajustó el dispatcher de escritorios (API distinta): {service}",
            flush=True,
        )
        return
    replacement = '''    def _dispatch_workspace(
        self,
        workspace_id: int,
        workspace_name: str | None,
        is_special: bool,
    ) -> None:
        def dispatch(dispatcher: str, argument: str | None = None) -> None:
            command = ["hyprctl", "dispatch", dispatcher]
            if argument:
                command.append(argument)
            try:
                subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                stderr = ""
                if isinstance(error, subprocess.CalledProcessError):
                    stderr = (error.stderr or error.stdout or "").strip()
                detail = f": {stderr}" if stderr else ""
                raise HyprlandError(f"could not execute Hyprland workspace dispatch{detail}") from error

        if is_special:
            special_name = (workspace_name or "").partition(":")[2]
            if special_name == "minimizados" or str(workspace_name or "").endswith(
                "minimizados"
            ):
                ventanas = Path.home() / ".config/hypr/scripts/ventanas"
                if ventanas.is_file():
                    try:
                        subprocess.run(
                            [str(ventanas), "restore-all"],
                            check=True,
                            capture_output=True,
                            text=True,
                            timeout=3.0,
                        )
                        return
                    except (
                        OSError,
                        subprocess.CalledProcessError,
                        subprocess.TimeoutExpired,
                    ):
                        pass
            dispatch("togglespecialworkspace", special_name if special_name not in ("", "special") else None)
            return

        for special_name in self._get_visible_special_workspace_names():
            dispatch("togglespecialworkspace", special_name.partition(":")[2] or None)

        target = workspace_name or str(workspace_id)
        if not target.isdecimal() and not target.startswith("name:"):
            target = f"name:{target}"
        dispatch("workspace", target)

'''
    backup = service.with_suffix(service.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(service, backup)
    service.write_text(
        text[:match.start()]
        + "    " + marker + "\n"
        + replacement
        + text[match.end():],
        encoding="utf-8",
    )


def install_aidyc_autostart(root: Path) -> None:
    """Configuraciones → General: abrir AidyC al iniciar sesión."""
    schema = root / "shell/settings/schema.py"
    schema_text = schema.read_text(encoding="utf-8")
    if 'key="aplicaciones.aidyc_autostart"' in schema_text:
        return
    setting = '''        SettingDef(
            key="aplicaciones.aidyc_autostart",
            category=CategoryId.GENERAL,
            label="Abrir AidyC al iniciar sesión",
            description="Abre AidyC automáticamente al entrar al escritorio, sin pulsar su icono.",
            value_type="bool",
            default=False,
            apply=APPLY_LIVE,
            tier="A",
            section="AidyC",
        ),
'''
    anchor = "    )\n\n\ndef settings_by_key"
    if anchor not in schema_text:
        raise SystemExit(f"No se pudo registrar aplicaciones.aidyc_autostart: {schema}")
    schema_text = schema_text.replace(anchor, setting + anchor, 1)
    backup = schema.with_suffix(schema.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(schema, backup)
    schema.write_text(schema_text, encoding="utf-8")


def install_login_sound(root: Path) -> None:
    """Configuraciones → General: sonido aidycsound al iniciar sesión."""
    schema = root / "shell/settings/schema.py"
    schema_text = schema.read_text(encoding="utf-8")
    if 'key="general.sonido_inicio_sesion"' in schema_text:
        return
    setting = '''        SettingDef(
            key="general.sonido_inicio_sesion",
            category=CategoryId.GENERAL,
            label="Sonido al iniciar sesión",
            description="Reproduce el sonido de AidyCOS al entrar al escritorio.",
            value_type="bool",
            default=True,
            apply=APPLY_LIVE,
            tier="A",
            section="Sonido",
        ),
'''
    anchor = "    )\n\n\ndef settings_by_key"
    if anchor not in schema_text:
        raise SystemExit(f"No se pudo registrar general.sonido_inicio_sesion: {schema}")
    schema_text = schema_text.replace(anchor, setting + anchor, 1)
    backup = schema.with_suffix(schema.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(schema, backup)
    schema.write_text(schema_text, encoding="utf-8")


def install_bar_position(root: Path) -> None:
    """Configuraciones → Barra → Posición (arriba / abajo / izquierda / derecha)."""
    overlay = Path(__file__).parent / "shell"
    install_overlay_file(overlay / "bar_position.py", root / "shell/bar_position.py")
    install_overlay_file(overlay / "layout.py", root / "shell/layout.py")

    config = root / "shell/config.py"
    config_text = config.read_text(encoding="utf-8")
    if "BAR_POSITION" not in config_text:
        try_replace_once(
            config,
            "# Layer-shell top inset. 0 anchors the bar flush with the monitor edge (y=0).\n"
            "TOP_MARGIN = 0\n",
            "# Layer-shell edge for the bar: top | bottom | left | right.\n"
            'BAR_POSITION = "top"\n'
            "# Layer-shell inset on the active edge. 0 anchors flush with the monitor.\n"
            "TOP_MARGIN = 0\n",
            "añadir BAR_POSITION en config",
        )

    schema = root / "shell/settings/schema.py"
    schema_text = schema.read_text(encoding="utf-8")
    if 'key="barra.position"' not in schema_text:
        setting = '''        SettingDef(
            key="barra.position",
            category=CategoryId.BARRA,
            label="Posición de la barra",
            description="Borde del monitor donde se coloca la barra Jugoo.",
            value_type="choice",
            default=getattr(shell_config, "BAR_POSITION", "top"),
            config_attr="BAR_POSITION",
            apply=APPLY_RELOAD,
            choices=(
                ("top", "Arriba"),
                ("bottom", "Abajo"),
                ("left", "Izquierda"),
                ("right", "Derecha"),
            ),
            tier="A",
            section="Geometría",
        ),
'''
        # Prefer inserting just before the top-margin control when present.
        margin_anchor = '        SettingDef(\n            key="barra.top_margin",'
        if margin_anchor in schema_text:
            schema_text = schema_text.replace(margin_anchor, setting + margin_anchor, 1)
        else:
            anchor = "    )\n\n\ndef settings_by_key"
            if anchor not in schema_text:
                raise SystemExit(f"No se pudo registrar barra.position: {schema}")
            schema_text = schema_text.replace(anchor, setting + anchor, 1)
        backup = schema.with_suffix(schema.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(schema, backup)
        schema.write_text(schema_text, encoding="utf-8")

    try_replace_once(
        schema,
        '            label="Margen superior",\n'
        '            description="Inset de la barra respecto al borde del monitor.",\n',
        '            label="Margen del borde",\n'
        '            description="Inset de la barra respecto al borde elegido.",\n',
        "renombrar margen de la barra",
    )

    identity = root / "shell/window_identity.py"
    try_replace_once(
        identity,
        '    """Top-left popup coordinates: centered on the anchor, top below the button."""\n'
        "    edge = shell_config.POPUP_EDGE_MARGIN if margin is None else margin\n"
        "    popup_left = button_center_x - popup_width // 2\n"
        "    popup_top = fixed_top if fixed_top is not None else button_bottom + offset\n"
        "\n"
        "    if monitor is not None:\n"
        "        mon_left = monitor.x\n"
        "        mon_top = monitor.y\n"
        "        mon_right = monitor.x + monitor.width\n"
        "        mon_bottom = monitor.y + monitor.height\n"
        "\n"
        "        popup_left = max(\n"
        "            mon_left + edge,\n"
        "            min(popup_left, mon_right - popup_width - edge),\n"
        "        )\n"
        "        # Never slide the window up to fit a taller size: that overlaps the bar.\n"
        "        # Popups grow downward; content that does not fit scrolls.\n"
        "        popup_top = max(mon_top + edge, popup_top)\n"
        "\n"
        "    return int(popup_left), int(popup_top)\n",
        '    """Top-left popup coordinates relative to the configured bar edge."""\n'
        "    from .bar_position import compute_popup_for_bar\n"
        "\n"
        "    return compute_popup_for_bar(\n"
        "        button_left=button_center_x,\n"
        "        button_top=button_bottom - 1,\n"
        "        button_width=1,\n"
        "        button_height=1,\n"
        "        popup_width=popup_width,\n"
        "        popup_height=popup_height,\n"
        "        offset=offset,\n"
        "        fixed_top=fixed_top,\n"
        "        monitor=monitor,\n"
        "        margin=margin,\n"
        "    )\n",
        "posicionar popups según el borde de la barra",
    )
    try_replace_once(
        identity,
        '    """Position a popup from anchor geometry and popup size; return the top edge used."""\n'
        "    geometry = anchor_button_geometry(anchor)\n"
        "    if geometry is None:\n"
        "        return None\n"
        "\n"
        "    popup_width, popup_height = popup_window_size(window)\n"
        "    monitor = monitor_containing_point(geometry.center_x, geometry.bottom)\n"
        "    popup_left, popup_top = compute_popup_top_left(\n"
        "        button_center_x=geometry.center_x,\n"
        "        button_bottom=geometry.bottom,\n"
        "        popup_width=popup_width,\n"
        "        popup_height=popup_height,\n"
        "        offset=offset + extra_y_offset,\n"
        "        fixed_top=(fixed_top + extra_y_offset) if fixed_top is not None else None,\n"
        "        monitor=monitor,\n"
        "        margin=margin,\n"
        "    )\n"
        "    reposition_popup(window, title=title, x=popup_left, y=popup_top)\n"
        "    return popup_top\n",
        '    """Position a popup from anchor geometry and popup size; return the top edge used."""\n'
        "    from .bar_position import compute_popup_for_bar\n"
        "\n"
        "    geometry = anchor_button_geometry(anchor)\n"
        "    if geometry is None:\n"
        "        return None\n"
        "\n"
        "    popup_width, popup_height = popup_window_size(window)\n"
        "    monitor = monitor_containing_point(geometry.center_x, geometry.bottom)\n"
        "    popup_left, popup_top = compute_popup_for_bar(\n"
        "        button_left=geometry.left,\n"
        "        button_top=geometry.top,\n"
        "        button_width=geometry.width,\n"
        "        button_height=geometry.height,\n"
        "        popup_width=popup_width,\n"
        "        popup_height=popup_height,\n"
        "        offset=offset + extra_y_offset,\n"
        "        fixed_top=(fixed_top + extra_y_offset) if fixed_top is not None else None,\n"
        "        monitor=monitor,\n"
        "        margin=margin,\n"
        "    )\n"
        "    reposition_popup(window, title=title, x=popup_left, y=popup_top)\n"
        "    return popup_top\n",
        "anclar popups al botón con la posición de barra",
    )

    app = root / "shell/app.py"
    _patch_app_bar_position(app)

    style = root / "shell/style.css"
    style_text = style.read_text(encoding="utf-8")
    if "shell-bar-vertical" not in style_text:
        css = """

/* AidyCOS: vertical bar (left / right edge). */
box.shell-bar.shell-bar-vertical {
    box-shadow:
        1px 0 0 @shell_glass_highlight,
        3px 0 10px @shell_shadow_soft;
}

box.shell-bar.shell-bar-vertical box#shell-center,
box.shell-bar.shell-bar-vertical box#shell-right {
    margin-top: 0;
    margin-bottom: 0;
    margin-left: 4px;
    margin-right: 4px;
}

box.shell-bar.shell-bar-vertical box.shell-module {
    margin: 3px 0;
}
"""
        backup = style.with_suffix(style.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(style, backup)
        style.write_text(style_text.rstrip() + "\n" + css, encoding="utf-8")


def _patch_app_bar_position(app: Path) -> None:
    """Wire bar-position helpers into app.py without dropping TOP_MARGIN early.

    Older AidyCOS /opt checkouts lack ``set_monitor`` inside
    ``_configure_layer_shell``. A previous overlay pass removed the
    ``TOP_MARGIN`` import before that method was rewritten, which crashed
    Jugoo at startup with ``NameError: TOP_MARGIN``.
    """
    text = app.read_text(encoding="utf-8")
    original = text

    bar_import = (
        "from .bar_position import (\n"
        "    apply_bar_expand_flags,\n"
        "    apply_bar_size_requests,\n"
        "    configure_bar_layer_shell,\n"
        ")\n"
    )
    if "from .bar_position import" not in text:
        config_import = (
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            "    TOP_MARGIN,\n"
            ")\n"
        )
        config_import_no_margin = (
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            ")\n"
        )
        if config_import in text:
            text = text.replace(config_import, bar_import + config_import, 1)
        elif config_import_no_margin in text:
            # Repair a half-applied install: keep helpers and restore TOP_MARGIN.
            text = text.replace(
                config_import_no_margin,
                bar_import + config_import,
                1,
            )
        else:
            print(f"Aviso: se omite import de posición de barra: {app}", flush=True)

    configure_new = (
        "    def _configure_layer_shell(self) -> None:\n"
        "        GtkLayerShell.init_for_window(self)\n"
        "        GtkLayerShell.set_namespace(self, APP_ID)\n"
        "        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.TOP)\n"
        "        configure_bar_layer_shell(self)\n"
        "        GtkLayerShell.auto_exclusive_zone_enable(self)\n"
        "        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)\n"
    )
    configure_with_monitor = configure_new + (
        "        monitor = _gdk_monitor()\n"
        "        if monitor is not None:\n"
        "            GtkLayerShell.set_monitor(self, monitor)\n"
    )
    if "configure_bar_layer_shell(self)" not in text:
        old_with_monitor = (
            "    def _configure_layer_shell(self) -> None:\n"
            "        GtkLayerShell.init_for_window(self)\n"
            "        GtkLayerShell.set_namespace(self, APP_ID)\n"
            "        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.TOP)\n"
            "        for edge in (\n"
            "            GtkLayerShell.Edge.TOP,\n"
            "            GtkLayerShell.Edge.LEFT,\n"
            "            GtkLayerShell.Edge.RIGHT,\n"
            "        ):\n"
            "            GtkLayerShell.set_anchor(self, edge, True)\n"
            "        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, TOP_MARGIN)\n"
            "        GtkLayerShell.auto_exclusive_zone_enable(self)\n"
            "        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)\n"
            "        monitor = _gdk_monitor()\n"
            "        if monitor is not None:\n"
            "            GtkLayerShell.set_monitor(self, monitor)\n"
        )
        old_without_monitor = (
            "    def _configure_layer_shell(self) -> None:\n"
            "        GtkLayerShell.init_for_window(self)\n"
            "        GtkLayerShell.set_namespace(self, APP_ID)\n"
            "        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.TOP)\n"
            "        for edge in (\n"
            "            GtkLayerShell.Edge.TOP,\n"
            "            GtkLayerShell.Edge.LEFT,\n"
            "            GtkLayerShell.Edge.RIGHT,\n"
            "        ):\n"
            "            GtkLayerShell.set_anchor(self, edge, True)\n"
            "        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, TOP_MARGIN)\n"
            "        GtkLayerShell.auto_exclusive_zone_enable(self)\n"
            "        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)\n"
        )
        if old_with_monitor in text:
            text = text.replace(old_with_monitor, configure_with_monitor, 1)
        elif old_without_monitor in text:
            text = text.replace(old_without_monitor, configure_new, 1)
        else:
            print(f"Aviso: se omite anclar la barra al borde configurado: {app}", flush=True)

    size_old = (
        "        self.layout = ShellLayout()\n"
        "        monitor = _gdk_monitor()\n"
        "        if monitor is not None:\n"
        "            self.layout.set_size_request(monitor.get_geometry().width, -1)\n"
        "\n"
        "        # Starfield paints the void; layout modules sit as its child above the stars.\n"
        "        self._bar_host = StarfieldBackground(\n"
        "            self.event_bus,\n"
        "            corner_radius=0.0,\n"
        "            draw_rim=True,\n"
        "        )\n"
        "        self._bar_host.get_style_context().add_class(\"shell-bar-host\")\n"
        "        self._bar_host.set_hexpand(True)\n"
        "        self._bar_host.set_halign(Gtk.Align.FILL)\n"
        "        self._bar_host.add(self.layout)\n"
        "\n"
        "        self._overlay = Gtk.Overlay()\n"
        "        self._overlay.set_hexpand(True)\n"
        "        self._overlay.set_halign(Gtk.Align.FILL)\n"
        "        if monitor is not None:\n"
        "            self._overlay.set_size_request(monitor.get_geometry().width, -1)\n"
        "        self._overlay.add(self._bar_host)\n"
        "        self.add(self._overlay)\n"
        "        if monitor is not None:\n"
        "            self.set_size_request(monitor.get_geometry().width, -1)\n"
    )
    size_new = (
        "        self.layout = ShellLayout()\n"
        "        monitor = _gdk_monitor()\n"
        "\n"
        "        # Starfield paints the void; layout modules sit as its child above the stars.\n"
        "        self._bar_host = StarfieldBackground(\n"
        "            self.event_bus,\n"
        "            corner_radius=0.0,\n"
        "            draw_rim=True,\n"
        "        )\n"
        "        self._bar_host.get_style_context().add_class(\"shell-bar-host\")\n"
        "        self._bar_host.add(self.layout)\n"
        "\n"
        "        self._overlay = Gtk.Overlay()\n"
        "        self._overlay.add(self._bar_host)\n"
        "        self.add(self._overlay)\n"
        "        for widget in (self.layout, self._bar_host, self._overlay, self):\n"
        "            apply_bar_expand_flags(widget)\n"
        "        apply_bar_size_requests(\n"
        "            (self.layout, self._overlay, self),\n"
        "            monitor,\n"
        "        )\n"
    )
    if "apply_bar_size_requests(" not in text:
        if size_old in text:
            text = text.replace(size_old, size_new, 1)
        else:
            print(f"Aviso: se omite dimensionar la barra horizontal o vertical: {app}", flush=True)

    # Drop TOP_MARGIN from imports only once nothing references it.
    if (
        "TOP_MARGIN" in text
        and "GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, TOP_MARGIN)" not in text
        and "configure_bar_layer_shell(self)" in text
    ):
        text = text.replace(
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            "    TOP_MARGIN,\n"
            ")\n",
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            ")\n",
            1,
        )

    # Final safety net for half-applied installs still referencing TOP_MARGIN.
    if (
        "set_margin(self, GtkLayerShell.Edge.TOP, TOP_MARGIN)" in text
        and "    TOP_MARGIN,\n" not in text
    ):
        broken = (
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            ")\n"
        )
        fixed = (
            "from .config import (\n"
            "    ACTIVE_THEME,\n"
            "    HYPRLAND_THEME_EXPORT_PATH,\n"
            "    PERSISTENT_WORKSPACES,\n"
            "    TOP_MARGIN,\n"
            ")\n"
        )
        if broken in text:
            text = text.replace(broken, fixed, 1)
            print(f"Aviso: se restauró TOP_MARGIN en imports rotos: {app}", flush=True)

    if text == original:
        return
    backup = app.with_suffix(app.suffix + ".aidycos-backup")
    if not backup.exists():
        shutil.copy2(app, backup)
    app.write_text(text, encoding="utf-8")


def install_quiet_relaunch(root: Path) -> None:
    """Respawn Jugoo after a short delay instead of execv in-place."""
    source = Path(__file__).parent / "shell/runtime_relaunch.py"
    if source.is_file():
        install_overlay_file(source, root / "shell/runtime_relaunch.py")


def install_new_instance_on_other_desktops(root: Path) -> None:
    """Open a real new window when the app already runs on another desktop.

    Generic ``--new-window`` is ignored by OnlyOffice (needs ``--new:word``), so
    a dock/launcher click looked like a no-op on the current escritorio.
    """
    models = root / "shell/models.py"
    if not models.is_file():
        return
    try_replace_once(
        models,
        "_NEW_WINDOW_FLAGS = (\"--new-window\", \"--new-instance\", \"-new-window\")\n"
        "\n"
        "\n"
        "def new_instance_command(application: DesktopApplication) -> str:\n"
        "    \"\"\"Best-effort command that asks the app for a fresh window/instance.\"\"\"\n"
        "    if application.new_instance_exec.strip():\n"
        "        return application.new_instance_exec.strip()\n"
        "    command = application.exec_cmd.strip()\n"
        "    if not command:\n"
        "        return \"\"\n"
        "    if any(flag in command for flag in _NEW_WINDOW_FLAGS) or application.terminal:\n"
        "        return command\n"
        "    return f\"{command} --new-window\"\n",
        "_NEW_WINDOW_FLAGS = (\"--new-window\", \"--new-instance\", \"-new-window\", \"--new:\", \"--new=\")\n"
        "\n"
        "_ONLYOFFICE_KEYS = frozenset(\n"
        "    {\n"
        "        \"aidycos-onlyoffice\",\n"
        "        \"onlyoffice\",\n"
        "        \"desktopeditors\",\n"
        "        \"org.onlyoffice.desktopeditors\",\n"
        "        \"onlyoffice-desktopeditors\",\n"
        "    }\n"
        ")\n"
        "\n"
        "\n"
        "def new_instance_command(application: DesktopApplication) -> str:\n"
        "    \"\"\"Best-effort command that asks the app for a fresh window/instance.\"\"\"\n"
        "    if application.new_instance_exec.strip():\n"
        "        return application.new_instance_exec.strip()\n"
        "    command = application.exec_cmd.strip()\n"
        "    if not command:\n"
        "        return \"\"\n"
        "    if any(flag in command for flag in _NEW_WINDOW_FLAGS) or application.terminal:\n"
        "        return command\n"
        "    keys = {\n"
        "        application.id.casefold().strip(),\n"
        "        (application.wm_class or \"\").casefold().strip(),\n"
        "    }\n"
        "    if application.desktop_path:\n"
        "        keys.add(Path(application.desktop_path).stem.casefold())\n"
        "    if keys & _ONLYOFFICE_KEYS or any(\"onlyoffice\" in key for key in keys if key):\n"
        "        return f\"{command} --new:word\"\n"
        "    return f\"{command} --new-window\"\n",
        "abrir OnlyOffice/Chrome en otro escritorio con ventana nueva",
    )
    # Chrome's "Nueva ventana" .desktop action is the bare binary (same as the
    # main Exec). A running Chrome then only re-activates its window and
    # focus_on_activate drags you back to the other escritorio: no 2nd window.
    try_replace_once(
        models,
        "    if application.new_instance_exec.strip():\n"
        "        return application.new_instance_exec.strip()\n"
        "    command = application.exec_cmd.strip()\n"
        "    if not command:\n"
        "        return \"\"\n",
        "    command = application.exec_cmd.strip()\n"
        "    action = application.new_instance_exec.strip()\n"
        "    # An action identical to Exec (Chrome) adds no new-window flag.\n"
        "    if action and action != command:\n"
        "        return action\n"
        "    if not command:\n"
        "        return \"\"\n",
        "Chrome: acción 'Nueva ventana' sin --new-window",
    )


_WINDOW_MATCH_SUBSTRING = (
    "    for identity in identities:\n"
    "        if len(identity) < 4:\n"
    "            continue\n"
    "        if identity in class_key or class_key in identity:\n"
    "            return True\n"
    "    return False\n"
)
_WINDOW_MATCH_BOUNDARY = (
    "    for identity in identities:\n"
    "        if len(identity) < 4:\n"
    "            continue\n"
    "        if _identity_overlaps(class_key, identity):\n"
    "            return True\n"
    "    return False\n"
    "\n"
    "\n"
    "def _contains_as_word(longer: str, shorter: str) -> bool:\n"
    "    \"\"\"``shorter`` inside ``longer`` with no letter/digit glued to either side.\n"
    "\n"
    "    AidyCOS: ``aidyc`` must not claim ``aidycexplorer`` / ``aidychat`` /\n"
    "    ``aidycai`` / ``aidycalc`` (the AidyC dock icon lit up for any of them),\n"
    "    while ``org.kde.dolphin`` ↔ ``dolphin`` and ``firefox-esr`` ↔ ``firefox``\n"
    "    still match.\n"
    "    \"\"\"\n"
    "    start = longer.find(shorter)\n"
    "    while start != -1:\n"
    "        end = start + len(shorter)\n"
    "        before_ok = start == 0 or not longer[start - 1].isalnum()\n"
    "        after_ok = end == len(longer) or not longer[end].isalnum()\n"
    "        if before_ok and after_ok:\n"
    "            return True\n"
    "        start = longer.find(shorter, start + 1)\n"
    "    return False\n"
    "\n"
    "\n"
    "def _identity_overlaps(class_key: str, identity: str) -> bool:\n"
    "    return _contains_as_word(class_key, identity) or _contains_as_word(identity, class_key)\n"
)


def install_strict_window_matching(root: Path) -> None:
    """Dock/launcher: match a window to an app only on whole-word WM class hits.

    Upstream compares with a bare substring, so the pinned AidyC button
    (``StartupWMClass=aidyc``) showed AidyCExplorer, AidyChat, AIDYCAI and the
    Calculadora as *its* open window — and a click focused those instead.
    """
    models = root / "shell/models.py"
    if not models.is_file():
        return
    try_replace_once(
        models,
        _WINDOW_MATCH_SUBSTRING,
        _WINDOW_MATCH_BOUNDARY,
        "emparejar ventanas del dock sin colisiones de prefijo (aidyc/aidycexplorer)",
    )


def retire_bare_strawberry_fkeys(root: Path) -> None:
    """Drop bare F1/F2/F3 Strawberry volume binds so AidyC/web can use them."""
    binds = root / "shell/servicios/atajos/shell_binds.py"
    if binds.is_file():
        text = binds.read_text(encoding="utf-8")
        cleaned = re.sub(
            r'(?m)^[ \t]*"bind\w*[ \t]*=[ \t]*,[ \t]*F[123],[ \t]*exec,[ \t]*'
            r'jugoo action (?:musicVolumeUp|musicVolumeDown|musicMuteToggle)",?\n',
            "",
            text,
        )
        if cleaned != text:
            backup = binds.with_suffix(binds.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(binds, backup)
            binds.write_text(cleaned, encoding="utf-8")

    lua = root / "packaging/hyprland/jugoo_binds.lua"
    if lua.is_file():
        text = lua.read_text(encoding="utf-8")
        cleaned = re.sub(
            r'(?m)^[ \t]*hl\.bind\("F[123]",\s*jugoo_cmd\("action '
            r'(?:musicVolumeUp|musicVolumeDown|musicMuteToggle)"\).*?\n',
            "",
            text,
        )
        cleaned = re.sub(
            r"(?m)^[ \t]*-- Music volume \(bare F-keys.*\n",
            "",
            cleaned,
        )
        if cleaned != text:
            backup = lua.with_suffix(lua.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(lua, backup)
            lua.write_text(cleaned, encoding="utf-8")


def install_quiet_theme_reload(root: Path) -> None:
    """Do not hyprctl-reload on Jugoo restart when the theme file is unchanged.

    A reload repaints live XWayland clients. OnlyOffice on Yurle then draws
    its ribbon icons as yellow squares; a cold login is fine because that
    window is not open yet.
    """
    theme = root / "shell/ui/theme.py"
    if not theme.is_file():
        return
    try_replace_once(
        theme,
        "        try:\n"
        "            export_hypr_theme(theme, self._hypr_export_path)\n"
        "            self._reload_hyprland()\n"
        "        except (OSError, subprocess.SubprocessError) as error:\n"
        '            print(f"Jugoo theme: Hyprland export skipped: {error}")\n',
        "        try:\n"
        "            previous = \"\"\n"
        "            if self._hypr_export_path.is_file():\n"
        "                previous = self._hypr_export_path.read_text(encoding=\"utf-8\")\n"
        "            export_hypr_theme(theme, self._hypr_export_path)\n"
        "            if self._hypr_export_path.read_text(encoding=\"utf-8\") == previous:\n"
        "                return\n"
        "            self._reload_hyprland()\n"
        "        except (OSError, subprocess.SubprocessError) as error:\n"
        '            print(f"Jugoo theme: Hyprland export skipped: {error}")\n',
        "no recargar Hyprland si el tema no cambió",
    )


# 8 GB sticks report a little under 8 GiB. Above this, a local model can load
# without pushing the desktop and the POS app into swap at login.
_LOW_RAM_MACHINE_BYTES = 9 * 1024 * 1024 * 1024
_LARGE_MODEL_BYTES = 512 * 1024 * 1024


def install_low_ram_startup(root: Path) -> None:
    """Keep an 8 GB PC from loading the local model while the session starts.

    The briefing used to ignore a tight VRAM reading and launch llama anyway.
    On an 8 GB machine that maps a multi-gigabyte GGUF into RAM, the desktop
    sits there swapping. The measurement is the gate again, and a large model
    stays unloaded when the machine itself only has about 8 GB.
    """
    briefing = root / "shell/servicios/tareas/briefing.py"
    if briefing.is_file():
        try_replace_once(
            briefing,
            (
                "        suffix = f\" ({', '.join(details)})\" if details else \"\"\n"
                "\n"
                "        # Startup briefing: the VRAM gate uses a conservative full-model estimate\n"
                "        # on an 8\u202fGiB card that often sits a few hundred MiB below the estimate\n"
                "        # while llama-cli still runs fine. Soft-pass any pure `vram` reject and\n"
                "        # let the real llama call (timeout / empty / error) decide fallback.\n"
                "        if viability.reason == \"vram\":\n"
                "            free = viability.available_vram_bytes\n"
                "            est = viability.estimated_vram_bytes\n"
                "            _briefing_diag(\n"
                "                \"ai_viable: soft-pass vram attempt \"\n"
                "                f\"(est={None if est is None else est // (1024 * 1024)} MiB, \"\n"
                "                f\"free={None if free is None else free // (1024 * 1024)} MiB)\"\n"
                "            )\n"
                "            return True, \"ok_vram_soft_attempt\"\n"
                "\n"
                "        return False, f\"{viability.reason}{suffix}\"\n"
            ),
            (
                "        suffix = f\" ({', '.join(details)})\" if details else \"\"\n"
                "        # Tight VRAM means the model would spill into RAM. Do not launch it.\n"
                "        return False, f\"{viability.reason}{suffix}\"\n"
            ),
            "no cargar el modelo si la VRAM no alcanza",
        )

    recursos = root / "shell/servicios/tareas/vigilancia/recursos.py"
    if not recursos.is_file():
        return
    try_replace_once(
        recursos,
        "def evaluate_ai_viability(\n",
        (
            "def machine_cannot_spare_ram_for_model(\n"
            "    model_path: Path,\n"
            "    ram_total_bytes: int | None,\n"
            ") -> bool:\n"
            '    """True when login must not map a large local model.\n'
            "\n"
            "    An 8 GB PC reports a little under 8 GiB. Loading a multi-gigabyte\n"
            "    GGUF then swaps the desktop, so startup feels stuck.\n"
            '    """\n'
            f"    if ram_total_bytes is None or ram_total_bytes > {_LOW_RAM_MACHINE_BYTES}:\n"
            "        return False\n"
            "    try:\n"
            "        size = model_path.stat().st_size\n"
            "    except OSError:\n"
            "        return True\n"
            f"    return size >= {_LARGE_MODEL_BYTES}\n"
            "\n"
            "\n"
            "def evaluate_ai_viability(\n"
        ),
        "no cargar un modelo grande en un PC de 8 GB",
    )
    try_replace_once(
        recursos,
        (
            "    if not path.is_file():\n"
            '        return AiViability(False, "model_missing")\n'
            "    if not resources.gpu_memory_reliable:\n"
        ),
        (
            "    if not path.is_file():\n"
            '        return AiViability(False, "model_missing")\n'
            "    if machine_cannot_spare_ram_for_model(path, resources.ram_total_bytes):\n"
            '        return AiViability(False, "ram")\n'
            "    if not resources.gpu_memory_reliable:\n"
        ),
        "usar la medición de RAM antes de lanzar el modelo",
    )


def aidyc_helper_supports_update(path: Path) -> bool:
    """True when the helper can run as ``aidyc_install.py --update``."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return "def update_aidyc(" in text and 'if __name__ == "__main__":' in text


def aidyc_helper_revision(path: Path) -> int:
    """``AIDYCOS_HELPER_REVISION`` of a helper; 1 for an updater written before it."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    match = re.search(r"^AIDYCOS_HELPER_REVISION\s*=\s*(\d+)\s*$", text, re.MULTILINE)
    if match:
        return int(match.group(1))
    return 1 if aidyc_helper_supports_update(path) else 0


def install_aidyc_helper(root: Path, source: Path) -> bool:
    """Put the AidyC helper in Jugoo. Return True when the file was written.

    /usr/local/bin/aidyc-update runs this file with --update. Jugoo ships an
    older copy with no update entry point: Python loads it, does nothing and
    exits 0, so "Actualizar AidyC" looked dead. Replace any copy that cannot
    update or carries a lower AIDYCOS_HELPER_REVISION; keep one at the same
    revision or newer.
    """
    installed = root / "shell/servicios/aplicaciones/aidyc_install.py"
    if (
        installed.exists()
        and aidyc_helper_supports_update(installed)
        and aidyc_helper_revision(installed) >= aidyc_helper_revision(source)
    ):
        return False
    installed.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, installed)
    return True


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Uso: install.py RUTA_DE_JUGOO")
    root = Path(sys.argv[1]).expanduser().resolve()
    app = root / "shell/app.py"
    config = root / "shell/config.py"
    audio = root / "shell/servicios/audio/audio.py"
    applications = root / "shell/servicios/aplicaciones/applications.py"
    style = root / "shell/style.css"
    aidyc_helper = Path(__file__).parent / "shell/servicios/aplicaciones/aidyc_install.py"
    for path in (app, config, audio, applications, style, aidyc_helper):
        if not path.is_file():
            raise SystemExit(f"Checkout de Jugoo incompleto: falta {path}")

    install_quiet_theme_reload(root)
    retire_bare_strawberry_fkeys(root)
    install_quiet_relaunch(root)
    install_new_instance_on_other_desktops(root)
    install_strict_window_matching(root)
    install_control_center_call_compat(root)
    install_desktop_icons(root)
    install_applications_menu(root)
    install_aidyc_autostart(root)
    install_login_sound(root)
    install_keyboard_cat(root)
    install_host_identity(root)
    install_stats_fan_tooltip(root)
    install_bar_position(root)
    install_wallpaper_fix(root)
    # Keep the Jugoo bar visible: do not retract under maximized floating windows.
    config = root / "shell/config.py"
    config_text = config.read_text(encoding="utf-8")
    if re.search(r"^(\s*BAR_RETRACT_ENABLED\s*=\s*)True(\s*)$", config_text, re.MULTILINE):
        backup = config.with_suffix(config.suffix + ".aidycos-backup")
        if not backup.exists():
            shutil.copy2(config, backup)
        config.write_text(
            re.sub(
                r"^(\s*BAR_RETRACT_ENABLED\s*=\s*)True(\s*)$",
                r"\g<1>False\g<2>",
                config_text,
                count=1,
                flags=re.MULTILINE,
            ),
            encoding="utf-8",
        )
    install_persistent_workspaces(root)
    install_battery(root)
    install_network_wifi(root)
    install_bluetooth(root)
    install_qt_layer_shell_compat(root)
    install_qt_bar_keyboard_cat_compat(root)
    install_qt_bar_window_icon_event(root)
    install_voice_commands(root)
    install_printers(root)
    install_native_workspace_dispatch(root)
    install_native_window_focus(root)
    install_session_menu_keyboard_focus(root)
    install_assistant_chat(root)
    install_notification_chat(root)

    # Qt/QML bar owns the visible volume slider on current Jugoo checkouts.
    # QQuick Slider emits `moved` for user input; keying delivery off `pressed`
    # can silently drop the value change on touch/drag paths.
    qt_bar = root / "shell/qt/qml/BarWindow.qml"
    try_replace_once(
        qt_bar,
        '                        onValueChanged: if (pressed) win.send("volume", "sound", 1, sound.rect(), {value: Math.round(value)})\n',
        '                        onMoved: win.send("volume", "sound", 1, sound.rect(), {value: Math.round(value)})\n',
        "conectar el deslizador de volumen de la barra Qt",
    )

    # Do not show the Jugoo assistant card for the empty-board briefing.
    briefing = root / "shell/servicios/tareas/briefing.py"
    if briefing.is_file():
        try_replace_once(
            briefing,
            (
                "        facts = self._facts(memory=memory)\n"
                "        _briefing_diag(\n"
                '            "facts: "\n'
                '            f"empty={facts.empty} pending_today={facts.pending_today} "\n'
                '            f"overdue={facts.overdue} upcoming={facts.upcoming} "\n'
                '            f"total_open={facts.total_open} "\n'
                '            f"titles={list(facts.pending_titles) + list(facts.overdue_titles)!r} "\n'
                '            f"urgent={None if facts.most_urgent is None else facts.most_urgent.title!r}"\n'
                "        )\n"
                '        previous = facts.previous_message or "(none)"\n'
            ),
            (
                "        facts = self._facts(memory=memory)\n"
                "        _briefing_diag(\n"
                '            "facts: "\n'
                '            f"empty={facts.empty} pending_today={facts.pending_today} "\n'
                '            f"overdue={facts.overdue} upcoming={facts.upcoming} "\n'
                '            f"total_open={facts.total_open} "\n'
                '            f"titles={list(facts.pending_titles) + list(facts.overdue_titles)!r} "\n'
                '            f"urgent={None if facts.most_urgent is None else facts.most_urgent.title!r}"\n'
                "        )\n"
                "        if facts.empty:\n"
                '            _briefing_diag("skipped (empty board — no assistant card)")\n'
                '            _briefing_diag("END")\n'
                '            return "empty"\n'
                '        previous = facts.previous_message or "(none)"\n'
            ),
            "ocultar briefing vacío sin tareas",
        )
    install_low_ram_startup(root)

    overlay_shell = Path(__file__).parent / "shell"
    qt_shell = (root / "shell/qt/runtime/app.py").is_file()
    legacy_gtk_launcher_files = {
        Path("controllers/applications.py"),
        Path("widgets/aplicaciones/launcher.py"),
    }
    for relative in (
        # Service helpers must ship with the controller: older Jugoo branches
        # lack revealed_retract_px and the shell crashes before the bar appears.
        Path("servicios/escritorio/bar_retract.py"),
        Path("controllers/bar_retract.py"),
        Path("controllers/applications.py"),
        # Keep the modern network_bar_icon_name widget (not the old "always LAN"
        # ethernet-only indicator) so Wi-Fi shows correctly after overlay.
        Path("icons.py"),
        Path("bar_icons.py"),
        Path("user_icon_paths.py"),
        Path("widgets/barra/ethernet.py"),
        Path("widgets/barra/volume.py"),
        Path("widgets/audio/volume_slider.py"),
        # Enter opens the highlighted launcher app (search box + list selection).
        Path("widgets/aplicaciones/launcher.py"),
    ):
        # The Qt/QML branch has its own controller and removed the GTK launcher.
        # Copying the legacy overlay controller imports launcher.py, which in
        # turn imports the deleted GTK settings pane and prevents Jugoo startup.
        if qt_shell and relative in legacy_gtk_launcher_files:
            print(f"Se conserva el módulo Qt/QML de Jugoo: {relative}", flush=True)
            continue
        install_overlay_file(overlay_shell / relative, root / "shell" / relative)

    install_bar_icon_assets(root)

    try_replace_once(
        app,
        "from .widgets.barra.ethernet import EthernetWidget\n",
        "from .widgets.barra.ethernet import EthernetWidget\nfrom .widgets.barra.volume import VolumeWidget\n",
        "importar control de volumen",
    )
    app_text = app.read_text(encoding="utf-8")
    if "VolumeWidget" not in app_text:
        print(f"Aviso: el checkout no importa VolumeWidget todavía: {app}", flush=True)
    elif "self.volume_widget = VolumeWidget(" not in app_text:
        battery_anchor = "        self.battery_widget = BatteryWidget(self.event_bus, self.battery_service)\n"
        ethernet_anchor = "        self.ethernet_widget = EthernetWidget(self.event_bus, self.network_service)\n"
        if battery_anchor in app_text:
            app_text = app_text.replace(
                battery_anchor,
                battery_anchor
                + "        self.volume_widget = VolumeWidget(self.event_bus, self.audio_service)\n",
                1,
            )
        elif ethernet_anchor in app_text:
            app_text = app_text.replace(
                ethernet_anchor,
                ethernet_anchor
                + "        self.volume_widget = VolumeWidget(self.event_bus, self.audio_service)\n",
                1,
            )
        else:
            print(f"Aviso: no se pudo crear el control de volumen: {app}", flush=True)
            app_text = None
        if app_text is not None:
            backup = app.with_suffix(app.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(app, backup)
            app.write_text(app_text, encoding="utf-8")

    app_text = app.read_text(encoding="utf-8")
    if (
        "self.volume_widget = VolumeWidget(" in app_text
        and "self.layout.right.add(self.volume_widget)" not in app_text
    ):
        try_replace_once(
            app,
            "        self.layout.right.add(self.ethernet_widget)\n",
            "        self.layout.right.add(self.ethernet_widget)\n"
            "        self.layout.right.add(self.volume_widget)\n",
            "mostrar control de volumen",
        )

    applications_text = applications.read_text(encoding="utf-8")
    if "begin_aidyc_install" not in applications_text:
        try_replace_once(
            applications,
            "from .desktop import desktop_directories_stamp, scan_desktop_applications, strip_exec_field_codes\n",
            "from .aidyc_install import aidyc_is_installed, begin_aidyc_install\n"
            "from .desktop import desktop_directories_stamp, scan_desktop_applications, strip_exec_field_codes\n",
            "importar descarga de AidyC desde el dock",
        )
        try_replace_once(
            applications,
            "    def launch(self, app_id: str) -> None:\n        application = self.snapshot.app_by_id(app_id)\n",
            "    def launch(self, app_id: str) -> None:\n"
            "        ident = normalize_desktop_id(app_id)\n"
            "        if ident.casefold() == \"aidyc\" and not aidyc_is_installed():\n"
            "            begin_aidyc_install()\n"
            "            return\n"
            "        application = self.snapshot.app_by_id(app_id)\n",
            "descargar AidyC al pulsar su icono si no está instalado",
        )
    try_replace_once(
        applications,
        "            self._pinned_ids, self._favorite_ids = load_application_prefs(self._path)\n",
        "            self._pinned_ids, self._favorite_ids = load_application_prefs(self._path)\n"
        "            if not self._path.exists():\n"
        "                self._pinned_ids = (\"aidyc\",)\n"
        "                self._persist()\n",
        "mostrar AidyC en el dock de una instalación nueva",
    )
    install_aidyc_helper(root, aidyc_helper)

    install_system_volume_read_fallback(audio)

    if "def set_system_volume(" not in audio.read_text(encoding="utf-8"):
        audio_methods = '''\n    def set_system_volume(self, volume: float) -> None:\n        """Set default sink volume from the top-bar control."""\n        clamped = max(0.0, min(1.0, float(volume)))\n        percent = f"{int(round(clamped * 100))}%"\n\n        def apply() -> None:\n            ok = self._run_command(["pactl", "set-sink-volume", "@DEFAULT_SINK@", percent])\n            if not ok:\n                ok = self._run_command(["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", str(clamped)])\n            if ok and not self._stop_event.is_set():\n                self._refresh_audio()\n\n        self._start_operation("audio-set-system-volume", apply)\n\n    def toggle_system_mute(self) -> None:\n        """Toggle mute on the default sink."""\n        def apply() -> None:\n            ok = self._run_command(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])\n            if not ok:\n                ok = self._run_command(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])\n            if ok and not self._stop_event.is_set():\n                self._refresh_audio()\n\n        self._start_operation("audio-toggle-system-mute", apply)\n'''
        audio_marker = "    def toggle_stream_mute(self, stream_id: str) -> None:\n"
        try_replace_once(
            audio,
            audio_marker,
            audio_methods + "\n" + audio_marker,
            "operaciones de volumen global",
        )

    css = '''\nbox.volume-widget { margin: 0 2px; }\nbox.volume-widget button.volume-mute-button {\n    padding: 0; min-width: 0; min-height: 0; background: transparent;\n    border: none; box-shadow: none; color: @shell_text_primary;\n}\nbox.volume-widget box.volume-slider { min-width: 72px; }\n'''
    css_anchor = "box.volume-slider {\n"
    style_text = style.read_text(encoding="utf-8")
    if "box.volume-widget {" not in style_text:
        if css_anchor not in style_text:
            print(f"Aviso: no se pudo aplicar el estilo del volumen: {style}", flush=True)
        else:
            backup = style.with_suffix(style.suffix + ".aidycos-backup")
            if not backup.exists():
                shutil.copy2(style, backup)
            style.write_text(style_text.replace(css_anchor, css + "\n" + css_anchor, 1), encoding="utf-8")


if __name__ == "__main__":
    main()
