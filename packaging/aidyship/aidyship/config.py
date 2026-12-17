"""Persisted favorites and last-used repo for AidyShip."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import config_path


@dataclass
class ShipConfig:
    favorites: list[str] = field(default_factory=list)
    last_repo: str = ""
    server_url: str = ""
    last_compile_version: str = ""
    last_linux: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "favorites": list(self.favorites),
            "last_repo": self.last_repo,
            "server_url": self.server_url,
            "last_compile_version": self.last_compile_version,
            "last_linux": self.last_linux,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ShipConfig:
        raw = data or {}
        favorites: list[str] = []
        for item in raw.get("favorites") or []:
            text = _real_path(item)
            if text and text not in favorites:
                favorites.append(text)
        linux = raw.get("last_linux", True)
        return cls(
            favorites=favorites,
            last_repo=_real_path(raw.get("last_repo")),
            server_url=str(raw.get("server_url") or "").strip(),
            last_compile_version=str(raw.get("last_compile_version") or "").strip(),
            last_linux=bool(linux) if not isinstance(linux, str) else linux.lower() not in {"0", "false", "no"},
        )


def _real_path(value: Any) -> str:
    """Absolute path with symlinks resolved, so one repo is one favorite.

    A favorite saved through a symlink used to look like a second repo, and
    «Quitar» could not remove it (removal compares resolved paths).
    """
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError):
        return text


def load_config() -> ShipConfig:
    path = config_path()
    if not path.is_file():
        return ShipConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ShipConfig()
    if not isinstance(data, dict):
        return ShipConfig()
    return ShipConfig.from_dict(data)


def save_config(cfg: ShipConfig) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def add_favorite(cfg: ShipConfig, repo: Path | str) -> ShipConfig:
    resolved = _real_path(repo)
    favorites = [resolved] + [item for item in cfg.favorites if item != resolved]
    cfg.favorites = favorites[:24]
    cfg.last_repo = resolved
    save_config(cfg)
    return cfg


def remove_favorite(cfg: ShipConfig, repo: Path | str) -> ShipConfig:
    raw = str(repo).strip()
    resolved = _real_path(repo)
    cfg.favorites = [
        item for item in cfg.favorites if item != raw and _real_path(item) != resolved
    ]
    if cfg.last_repo == resolved:
        cfg.last_repo = cfg.favorites[0] if cfg.favorites else ""
    save_config(cfg)
    return cfg
