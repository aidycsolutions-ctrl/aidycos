"""Select AidyCOS's packaged GTK icon theme for the Jugoo shell bar."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk


ICON_THEME_NAME = "AidyCOS"
ASSET_DIR = Path(__file__).resolve().parent / "assets" / "bar-icons"
_FALLBACK_ICON = ASSET_DIR / "scalable/mimetypes/application-x-executable.svg"


def enforce_aidycos_icon_theme() -> None:
    """Keep the shell on AidyCOS assets even if a user's GTK setting differs."""
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-icon-theme-name", ICON_THEME_NAME)


def set_bar_icon(image: Gtk.Image, icon_name: str, pixel_size: int) -> None:
    """Render a named icon from AidyCOS, then fall back to its packaged glyph."""
    enforce_aidycos_icon_theme()
    name = (icon_name or "").strip()
    theme = Gtk.IconTheme.get_default()
    if name and theme is not None and theme.has_icon(name):
        image.set_from_icon_name(name, Gtk.IconSize.MENU)
    elif _FALLBACK_ICON.is_file():
        image.set_from_file(str(_FALLBACK_ICON))
    else:
        image.set_from_icon_name("application-x-executable", Gtk.IconSize.MENU)
    image.set_pixel_size(max(1, int(pixel_size or 16)))


enforce_aidycos_icon_theme()
