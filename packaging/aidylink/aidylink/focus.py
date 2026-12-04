"""Which AidyChat conversation the user is looking at right now.

The window writes a tiny file in the runtime dir while it has focus with a
conversation open. The daemon reads it to skip the desktop notification for
messages the user is already reading (the window marks those read itself).
"""

from __future__ import annotations

import json
import os
import time

from .paths import runtime_dir

# The window refreshes the file every couple of seconds while focused. A stale
# file (crash, killed window) stops suppressing notifications after this.
MAX_AGE_S = 8.0


def _focus_path():
    return runtime_dir() / "aidychat-focus.json"


def write_focused_chat(chat_id: int) -> None:
    path = _focus_path()
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(
            json.dumps({"chat_id": int(chat_id), "at": time.time()}),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        pass


def clear_focused_chat() -> None:
    try:
        _focus_path().unlink()
    except OSError:
        pass


def focused_chat_id(*, now: float | None = None) -> int:
    """Return the conversation open in a focused window, or 0."""
    try:
        raw = json.loads(_focus_path().read_text(encoding="utf-8"))
        chat_id = int(raw.get("chat_id") or 0)
        at = float(raw.get("at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0
    if (now if now is not None else time.time()) - at > MAX_AGE_S:
        return 0
    return chat_id
