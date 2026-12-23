"""Rutas del servicio.

systemd entrega ``STATE_DIRECTORY``, ``RUNTIME_DIRECTORY`` y
``CONFIGURATION_DIRECTORY``; las variables ``AIDYC_PRINT_*`` permiten
ejecutar el servicio sin instalar (pruebas, desarrollo).
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_STATE_DIR = Path("/var/lib/aidyc-print")
DEFAULT_RUNTIME_DIR = Path("/run/aidyc-print")
DEFAULT_CONFIG_DIR = Path("/etc/aidyc-print")
SOCKET_NAME = "aidyc-print.sock"


def _first_dir(*values: str | None) -> Path | None:
    for value in values:
        if value:
            # systemd puede pasar varias rutas separadas por «:».
            return Path(value.split(":", 1)[0])
    return None


def state_dir() -> Path:
    return _first_dir(
        os.environ.get("AIDYC_PRINT_STATE_DIR"), os.environ.get("STATE_DIRECTORY")
    ) or DEFAULT_STATE_DIR


def runtime_dir() -> Path:
    return _first_dir(
        os.environ.get("AIDYC_PRINT_RUNTIME_DIR"), os.environ.get("RUNTIME_DIRECTORY")
    ) or DEFAULT_RUNTIME_DIR


def config_dir() -> Path:
    return _first_dir(
        os.environ.get("AIDYC_PRINT_CONFIG_DIR"),
        os.environ.get("CONFIGURATION_DIRECTORY"),
    ) or DEFAULT_CONFIG_DIR


def socket_path() -> Path:
    explicit = os.environ.get("AIDYC_PRINT_SOCKET")
    if explicit:
        return Path(explicit)
    return runtime_dir() / SOCKET_NAME
