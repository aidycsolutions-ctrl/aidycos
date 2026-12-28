"""Tamaño de letra y ajuste de línea entre sesiones."""

from __future__ import annotations

import json
import os
from pathlib import Path

MIN_SIZE, DEFAULT_SIZE, MAX_SIZE = 8, 12, 40


def state_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return data_home / "aidycos" / "notas.json"


def load_state() -> tuple[int, bool]:
    try:
        raw = json.loads(state_path().read_text(encoding="utf-8"))
        size = int(raw.get("size", DEFAULT_SIZE))
        wrap = bool(raw.get("wrap", True))
    except (OSError, ValueError, TypeError, AttributeError):
        return DEFAULT_SIZE, True
    return max(MIN_SIZE, min(MAX_SIZE, size)), wrap


def save_state(size: int, wrap: bool) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"size": size, "wrap": wrap}) + "\n", encoding="utf-8")
    except OSError:
        pass
