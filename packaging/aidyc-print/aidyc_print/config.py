"""Configuración de AidyC Print (``/etc/aidyc-print/config.toml``).

El archivo es opcional: sin él se usan los valores por defecto. Un valor
inválido se ignora con un aviso en el log; el servicio no se cae por un
error de configuración.
"""

from __future__ import annotations

import logging
import os
import socket
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from .models import DEFAULT_EXPIRY_S, Category

LOGGER = logging.getLogger(__name__)

CONFIG_NAME = "config.toml"
SERVER_ID_NAME = "server_id"
ESCPOS_WIDTHS_MM = (58, 80)
ESCPOS_CODEPAGES = ("cp437", "cp850", "cp858", "cp1252")
DEFAULT_LAN_PORT = 8631


@dataclass(frozen=True)
class PrinterOverride:
    escpos: bool | None = None
    width_mm: int | None = None
    codepage: str | None = None


@dataclass(frozen=True)
class Config:
    server_id: str
    display_name: str
    max_document_bytes: int = 20 * 1024 * 1024
    max_escpos_bytes: int = 1024 * 1024
    expiry_s: dict[Category, int] = field(default_factory=lambda: dict(DEFAULT_EXPIRY_S))
    spool_retention_s: int = 7 * 24 * 3600
    poll_interval_s: float = 2.0
    retry_backoff_s: tuple[float, ...] = (2.0, 5.0, 15.0, 30.0, 60.0)
    printers: dict[str, PrinterOverride] = field(default_factory=dict)
    # Red: el servidor LAN solo escucha si hay alguna cola compartida.
    lan_enabled: bool = True
    lan_port: int = DEFAULT_LAN_PORT
    lan_bind: str = ""         # "" = todas las interfaces (IPv4 e IPv6)
    lan_announce: bool = True  # anunciar por mDNS (Avahi)

    def printer_override(self, queue: str) -> PrinterOverride:
        return self.printers.get(queue, PrinterOverride())


def load_config(config_dir: Path | None = None, state_dir: Path | None = None) -> Config:
    cfg_dir = config_dir or paths.config_dir()
    st_dir = state_dir or paths.state_dir()
    data = _read_toml(cfg_dir / CONFIG_NAME)

    display_name = _str(data.get("display_name")) or _default_display_name()
    limits = _table(data, "limits")
    expiry = _table(data, "expiry_hours")
    spool = _table(data, "spool")
    lan = _table(data, "lan")

    expiry_s = dict(DEFAULT_EXPIRY_S)
    for category in Category:
        hours = _positive_number(expiry.get(category.value), f"expiry_hours.{category.value}")
        if hours is not None:
            expiry_s[category] = int(hours * 3600)

    printers: dict[str, PrinterOverride] = {}
    for queue, raw in _table(data, "printers").items():
        if not isinstance(raw, dict):
            LOGGER.warning("config: printers.%s no es una tabla; se ignora", queue)
            continue
        width = raw.get("width_mm")
        if width is not None and width not in ESCPOS_WIDTHS_MM:
            LOGGER.warning("config: printers.%s.width_mm=%r no es 58 ni 80", queue, width)
            width = None
        codepage = _str(raw.get("codepage")).lower() or None
        if codepage is not None and codepage not in ESCPOS_CODEPAGES:
            LOGGER.warning("config: printers.%s.codepage=%r no soportada", queue, codepage)
            codepage = None
        escpos = raw.get("escpos")
        printers[str(queue)] = PrinterOverride(
            escpos=escpos if isinstance(escpos, bool) else None,
            width_mm=width,
            codepage=codepage,
        )

    defaults = Config(server_id="", display_name="")
    max_doc_mb = _positive_number(limits.get("max_document_mb"), "limits.max_document_mb")
    max_escpos_kb = _positive_number(limits.get("max_escpos_kb"), "limits.max_escpos_kb")
    retention_days = _positive_number(spool.get("retention_days"), "spool.retention_days")
    lan_port = lan.get("port", DEFAULT_LAN_PORT)
    if isinstance(lan_port, bool) or not isinstance(lan_port, int) or not 1024 <= lan_port <= 65535:
        LOGGER.warning("config: lan.port=%r debe estar entre 1024 y 65535; se usa %d", lan_port, DEFAULT_LAN_PORT)
        lan_port = DEFAULT_LAN_PORT
    return Config(
        server_id=ensure_server_id(st_dir),
        display_name=display_name,
        max_document_bytes=(
            int(max_doc_mb * 1024 * 1024) if max_doc_mb else defaults.max_document_bytes
        ),
        max_escpos_bytes=(
            int(max_escpos_kb * 1024) if max_escpos_kb else defaults.max_escpos_bytes
        ),
        expiry_s=expiry_s,
        spool_retention_s=(
            int(retention_days * 86400) if retention_days else defaults.spool_retention_s
        ),
        printers=printers,
        lan_enabled=_bool(lan.get("enabled"), True, "lan.enabled"),
        lan_port=lan_port,
        lan_bind=_str(lan.get("bind")),
        lan_announce=_bool(lan.get("announce"), True, "lan.announce"),
    )


def ensure_server_id(state_dir: Path) -> str:
    """UUID estable del equipo. Se crea una vez y no cambia con la IP ni el nombre."""
    target = state_dir / SERVER_ID_NAME
    try:
        value = target.read_text(encoding="utf-8").strip()
        uuid.UUID(value)
        return value
    except (OSError, ValueError):
        pass
    value = str(uuid.uuid4())
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(value + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return value


def _default_display_name() -> str:
    return (socket.gethostname() or "aidycos").split(".", 1)[0]


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as error:
        LOGGER.warning("config: no se pudo leer %s: %s; se usan valores por defecto", path, error)
        return {}
    return data if isinstance(data, dict) else {}


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _bool(value: Any, default: bool, label: str) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        LOGGER.warning("config: %s=%r debe ser true o false; se ignora", label, value)
        return default
    return value


def _positive_number(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        LOGGER.warning("config: %s=%r debe ser un número positivo; se ignora", label, value)
        return None
    return float(value)
