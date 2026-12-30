#!/usr/bin/env python3
"""Seed AidyCOS desktop wallpaper + sensible desktop icons when missing."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import uuid
from pathlib import Path


DEFAULT_WALLPAPER = Path("/usr/share/backgrounds/aidycos.png")
FALLBACK_WALLPAPERS = (
    Path("/usr/share/backgrounds/aidycos.png"),
    Path("/usr/share/desktop-base/ceratopsian-theme/wallpaper/contents/images/1920x1080.svg"),
    Path("/usr/share/images/desktop-base/desktop-background"),
)


def data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "waybar-shell"


def wallpaper_candidates(explicit: Path | None) -> list[Path]:
    items: list[Path] = []
    if explicit is not None:
        items.append(explicit)
    items.extend(FALLBACK_WALLPAPERS)
    return items


WALLPAPER_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def _read_settings(settings_path: Path) -> dict:
    if settings_path.is_file():
        try:
            payload = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {}
    else:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("version", 1)
    if not isinstance(payload.get("values"), dict):
        payload["values"] = {}
    return payload


def installed_wallpaper(dest_dir: Path) -> Path | None:
    """The copy Jugoo keeps as ``current.*`` (the user's last choice)."""
    if not dest_dir.is_dir():
        return None
    matches = sorted(
        path
        for path in dest_dir.glob("current.*")
        if path.is_file() and path.suffix.casefold() in WALLPAPER_SUFFIXES
    )
    return matches[0] if matches else None


def ensure_wallpaper_setting(
    settings_path: Path,
    dest_dir: Path,
    default_source: Path | None,
) -> Path | None:
    """Seed the AidyCOS wallpaper only when the user has none.

    Updates run this script again, so it must never replace a wallpaper the
    user picked in Configuración: an existing ``current.*`` copy wins, and an
    explicitly cleared value ("Quitar fondo") is respected. Returns the path
    written to settings.json, or ``None`` when nothing changed.
    """
    payload = _read_settings(settings_path)
    values = payload["values"]
    key = "escritorio.wallpaper_path"
    current = str(values.get(key) or "").strip()
    if key in values and not current:
        return None  # The user removed the wallpaper on purpose.
    if current and Path(current).expanduser().is_file():
        return None

    chosen = installed_wallpaper(dest_dir)
    if chosen is None:
        if default_source is None or not default_source.is_file():
            return None
        chosen = install_wallpaper_copy(default_source, dest_dir)
    values[key] = str(chosen)
    values.setdefault("escritorio.wallpaper_fill", "crop")
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return chosen


def install_wallpaper_copy(source: Path, dest_dir: Path) -> Path:
    """Copy the default image in; only called when no ``current.*`` exists."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"current{source.suffix.casefold() or '.png'}"
    shutil.copy2(source, dest)
    return dest


def _app_exists(desktop_id: str) -> bool:
    name = desktop_id if desktop_id.endswith(".desktop") else f"{desktop_id}.desktop"
    search = [
        Path("/usr/share/applications") / name,
        Path("/usr/local/share/applications") / name,
        Path.home() / ".local/share/applications" / name,
    ]
    return any(path.is_file() for path in search)


def default_icons(home: Path) -> list[dict[str, object]]:
    icons: list[dict[str, object]] = []
    y = 48
    candidates = [
        ("AidyChat", "application", "aidychat", "aidychat"),
        ("AidyShip", "application", "aidyship", "aidyship"),
        ("AidyShare", "application", "aidyshare", "aidyshare"),
        ("Firefox", "application", "firefox-esr", "firefox-esr"),
        ("AidyCExplorer", "application", "aidycexplorer", "aidycexplorer"),
        ("Terminal", "application", "kitty", "utilities-terminal"),
        ("Calculadora", "application", "aidycalc", "aidycalc"),
        ("Bloc de notas", "application", "aidynotas", "aidynotas"),
        ("AidyCPaint", "application", "aidypaint", "aidypaint"),
        ("Instalar paquetes", "application", "aidycos-paquetes", "system-software-install"),
        ("OnlyOffice", "application", "aidycos-onlyoffice", "x-office-document"),
    ]
    for name, kind, target, icon in candidates:
        if kind == "application" and not _app_exists(str(target)):
            if target == "firefox-esr" and _app_exists("firefox"):
                target = "firefox"
                icon = "firefox"
            elif target == "kitty" and _app_exists("xfce4-terminal"):
                target = "xfce4-terminal"
            else:
                continue
        if kind == "directory" and not Path(str(target)).is_dir():
            continue
        icons.append(
            {
                "id": uuid.uuid4().hex,
                "name": name,
                "type": kind,
                "target": target,
                "icon": icon,
                "x": 48,
                "y": y,
            }
        )
        y += 104
    return icons


def _read_icons_payload(path: Path) -> dict:
    if not path.is_file():
        return {"version": 1, "icons": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"version": 1, "icons": []}
    if not isinstance(payload, dict):
        return {"version": 1, "icons": []}
    icons = payload.get("icons")
    if not isinstance(icons, list):
        payload["icons"] = []
    payload.setdefault("version", 1)
    return payload


def _icon_keys(item: dict) -> set[str]:
    keys: set[str] = set()
    name = str(item.get("name") or "").strip().casefold()
    target = str(item.get("target") or "").strip().casefold()
    if name:
        keys.add(f"name:{name}")
    if target:
        keys.add(f"target:{target}")
        # Treat firefox / firefox-esr as the same shortcut.
        if target in {"firefox", "firefox-esr"}:
            keys.add("target:firefox")
            keys.add("target:firefox-esr")
    return keys


def _is_stock_files_icon(item: dict, home: Path) -> bool:
    name = str(item.get("name") or "").strip().casefold()
    if name not in {"archivos", "files"}:
        return False
    if str(item.get("type") or "") != "directory":
        return False
    try:
        target = Path(str(item.get("target") or "")).expanduser().resolve()
        return target == home.resolve()
    except OSError:
        return False


def _rewrite_stock_files_icon(item: dict, home: Path) -> bool:
    """Turn the old home-folder shortcut into AidyCExplorer once the app exists."""
    if not _app_exists("aidycexplorer") or not _is_stock_files_icon(item, home):
        return False
    item["name"] = "AidyCExplorer"
    item["type"] = "application"
    item["target"] = "aidycexplorer"
    item["icon"] = "aidycexplorer"
    return True


def merge_missing_default_icons(
    existing: list,
    defaults: list[dict[str, object]],
    *,
    home: Path,
) -> tuple[list, bool]:
    """Append default shortcuts that are not already present by name/target."""
    present: set[str] = set()
    merged: list = []
    changed = False
    for raw in existing:
        if isinstance(raw, dict):
            if _rewrite_stock_files_icon(raw, home):
                changed = True
            present |= _icon_keys(raw)
            merged.append(raw)

    max_y = 48
    for item in merged:
        if isinstance(item, dict):
            try:
                max_y = max(max_y, int(item.get("y") or 48))
            except (TypeError, ValueError):
                pass

    y = max_y + 104 if merged else 48
    for default in defaults:
        keys = _icon_keys(default)
        if keys & present:
            continue
        entry = dict(default)
        entry["x"] = int(entry.get("x") or 48)
        entry["y"] = y
        merged.append(entry)
        present |= keys
        changed = True
        y += 104
    return merged, changed


def ensure_desktop_icons(
    path: Path,
    *,
    home: Path,
    reset: bool,
    clear: bool = False,
) -> bool:
    """Seed default shortcuts when missing/empty; preserve user-created icons."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if clear:
        path.write_text(
            json.dumps({"version": 1, "icons": []}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return True

    payload = _read_icons_payload(path)
    existing = payload.get("icons") if isinstance(payload.get("icons"), list) else []
    defaults = default_icons(home)
    if existing and not reset:
        merged, changed = merge_missing_default_icons(existing, defaults, home=home)
        if not changed:
            return False
        payload = {"version": 1, "icons": merged}
        path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return True

    payload = {"version": 1, "icons": defaults}
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return True


def ensure_icons_enabled(settings_path: Path, *, force: bool = False) -> bool:
    """Legacy helper: turn desktop icons on when unset (or when ``force``)."""
    if settings_path.is_file():
        try:
            payload = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {"version": 1, "values": {}}
    else:
        payload = {"version": 1, "values": {}}

    values = payload.setdefault("values", {})
    if not isinstance(values, dict):
        values = {}
        payload["values"] = values

    current = values.get("escritorio.icons_enabled")
    if current is True and not force:
        return False
    # Respect an explicit user disable unless we are recovering empty desktops.
    if current is False and not force:
        return False

    values["escritorio.icons_enabled"] = True
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return True


def ensure_icons_disabled(settings_path: Path) -> bool:
    """Keep the desktop-icon layer off (default for AidyCOS)."""
    if settings_path.is_file():
        try:
            payload = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {"version": 1, "values": {}}
    else:
        payload = {"version": 1, "values": {}}

    values = payload.setdefault("values", {})
    if not isinstance(values, dict):
        values = {}
        payload["values"] = values

    if values.get("escritorio.icons_enabled") is False:
        return False

    values["escritorio.icons_enabled"] = False
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wallpaper",
        type=Path,
        default=DEFAULT_WALLPAPER,
        help="Imagen de fondo por defecto",
    )
    parser.add_argument(
        "--reset-icons",
        action="store_true",
        help="Vuelve a sembrar los iconos por defecto aunque ya existan",
    )
    parser.add_argument(
        "--clear-icons",
        action="store_true",
        help="Vacía desktop-icons.json (sin sembrar accesos)",
    )
    parser.add_argument(
        "--keep-icons",
        action="store_true",
        help="No tocar desktop-icons.json si ya existe (aunque esté vacío)",
    )
    args = parser.parse_args()

    root = data_dir()
    home = Path.home()
    chosen: Path | None = None
    for candidate in wallpaper_candidates(args.wallpaper):
        if candidate.is_file():
            chosen = candidate
            break
    changed = False
    installed = ensure_wallpaper_setting(
        root / "settings.json", root / "wallpapers", chosen
    )
    if installed is not None:
        changed = True
        print(f"Fondo de escritorio: {installed}")
    elif chosen is None:
        print("No se encontró imagen de fondo por defecto.", flush=True)
    else:
        print("Fondo de escritorio del usuario conservado.")

    icons_path = root / "desktop-icons.json"
    before = _read_icons_payload(icons_path)
    before_icons = before.get("icons") if isinstance(before.get("icons"), list) else []
    was_empty = not before_icons
    if args.keep_icons and icons_path.is_file() and not args.reset_icons and not args.clear_icons:
        print(f"Iconos del escritorio conservados: {icons_path}")
        seeded = False
    else:
        seeded = ensure_desktop_icons(
            icons_path,
            home=home,
            reset=args.reset_icons,
            clear=args.clear_icons,
        )
        if seeded:
            changed = True
            if args.clear_icons:
                print(f"Iconos del escritorio vaciados: {icons_path}")
            else:
                print(f"Iconos del escritorio sembrados: {icons_path}")
        else:
            print(f"Iconos del escritorio conservados: {icons_path}")

    settings_path = root / "settings.json"
    # Desktop icons stay off: the layer-shell click path has been unreliable.
    if ensure_icons_disabled(settings_path):
        changed = True
        print("Iconos del escritorio desactivados en settings.json")

    return 0 if changed or chosen is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
