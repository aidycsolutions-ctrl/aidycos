"""Translate ventanas' classic Hyprland dispatches into Lua dispatches.

AidyCOS consumes a Lua Hyprland config (``hyprland.lua``). With the Lua config
manager, ``hyprctl dispatch`` evaluates Lua (``hl.dsp.window.close({...})``)
and rejects the classic dispatcher names that ventanas.py builds. ventanas keeps
building classic commands; ``to_lua`` rewrites the handful it uses.

Override detection with ``JUGOO_HYPR_CONFIG=lua`` or ``JUGOO_HYPR_CONFIG=conf``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


def config_is_lua() -> bool:
    forced = os.environ.get("JUGOO_HYPR_CONFIG", "").strip().lower()
    if forced in {"lua", "conf"}:
        return forced == "lua"
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    # Hyprland loads hyprland.lua when it exists and ignores hyprland.conf.
    return (config_home / "hypr" / "hyprland.lua").is_file()


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _workspace(value: str) -> str:
    value = value.strip()
    return value if re.fullmatch(r"-?\d+", value) else _quote(value)


_EXACT = re.compile(r"^exact\s+(-?\d+)\s+(-?\d+)\s*,\s*(\S+)$")


def to_lua(command: str) -> str:
    """Lua expression for one classic dispatch (``name args``); unknown ones raise."""
    name, _, args = command.strip().partition(" ")
    args = args.strip()
    if name == "focuswindow":
        return f"hl.dsp.focus({{ window = {_quote(args)} }})"
    if name == "closewindow":
        return f"hl.dsp.window.close({{ window = {_quote(args)} }})"
    if name == "setfloating":
        return f"hl.dsp.window.float({{ action = \"set\", window = {_quote(args)} }})"
    if name == "bringactivetotop":
        return "hl.dsp.window.bring_to_top()"
    if name == "alterzorder":
        mode, _, window = args.partition(",")
        return f"hl.dsp.window.alter_zorder({{ window = {_quote(window.strip())}, mode = {_quote(mode.strip() or 'top')} }})"
    if name in {"movewindowpixel", "resizewindowpixel"}:
        match = _EXACT.match(args)
        if not match:
            raise ValueError(f"sin traducción a Lua: {command}")
        x, y, window = match.groups()
        verb = "move" if name == "movewindowpixel" else "resize"
        return f"hl.dsp.window.{verb}({{ window = {_quote(window)}, x = {x}, y = {y}, relative = false }})"
    if name == "fullscreenstate":
        states, _, window = args.partition(",")
        internal, _, client = states.strip().partition(" ")
        target = f", window = {_quote(window.strip())}" if window.strip() else ""
        return f"hl.dsp.window.fullscreen_state({{ internal = {int(internal)}, client = {int(client or internal)}{target} }})"
    if name in {"movetoworkspacesilent", "movetoworkspace"}:
        workspace, _, window = args.partition(",")
        follow = "false" if name.endswith("silent") else "true"
        target = f", window = {_quote(window.strip())}" if window.strip() else ""
        return f"hl.dsp.window.move({{ workspace = {_workspace(workspace)}, follow = {follow}{target} }})"
    if name == "workspace":
        return f"hl.dsp.focus({{ workspace = {_workspace(args)} }})"
    if name == "exec":
        return f"hl.dsp.exec_cmd({_quote(args)})"
    if name == "togglespecialworkspace":
        return f"hl.dsp.workspace.toggle_special({_quote(args or 'special')})"
    raise ValueError(f"sin traducción a Lua: {command}")
