"""Padres/negocios desde las mismas APIs de licencias de AidyC-web."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_SERVER_URL = "https://www.aidycsolutions.com"


@dataclass(frozen=True)
class Negocio:
    padre: str
    nombre: str = ""
    status: str = ""
    plan: str = ""
    origen: str = "licencia"

    @property
    def label(self) -> str:
        name = (self.nombre or "").strip()
        if name and name.lower() != self.padre.lower():
            extra = f" · {self.status}" if self.status else ""
            return f"{name} ({self.padre}){extra}"
        extra = f" · {self.status}" if self.status else ""
        return f"{self.padre}{extra}"


def server_url(override: str = "") -> str:
    raw = (
        override
        or os.environ.get("AIDYSHIP_SERVER_URL")
        or os.environ.get("SERVER_URL")
        or DEFAULT_SERVER_URL
    )
    return raw.strip().rstrip("/")


def _get_json(url: str, timeout: float = 25.0):
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "AidyShip"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw) if raw else []


def _as_rows(payload) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        if payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        for key in ("licencias", "bases", "items", "data"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [item for item in inner if isinstance(item, dict)]
    return []


def fetch_negocios(base_url: str = "") -> list[Negocio]:
    """Misma fuente que el gestor de licencias: /api/listar_licencias y bases."""
    root = server_url(base_url)
    rows: list[Negocio] = []
    seen: set[str] = set()

    try:
        licenses = _as_rows(_get_json(f"{root}/api/listar_licencias"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        raise RuntimeError(f"No se pudieron leer licencias en {root}: {exc}") from exc

    for item in licenses:
        padre = str(item.get("cliente") or "").strip()
        if not padre:
            continue
        key = padre.lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            Negocio(
                padre=padre,
                nombre=str(item.get("nombre_negocio") or "").strip(),
                status=str(item.get("status") or "").strip(),
                plan=str(item.get("plan") or item.get("nombre_plan") or "").strip(),
                origen="licencia",
            )
        )

    try:
        bases = _as_rows(_get_json(f"{root}/api/bases_sin_licencia"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        raise RuntimeError(f"No se pudieron leer bases sin licencia en {root}: {exc}") from exc
    for item in bases:
        padre = str(item.get("cliente") or "").strip()
        if not padre:
            continue
        key = padre.lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            Negocio(
                padre=padre,
                nombre=str(item.get("nombre_negocio") or "").strip(),
                status="sin licencia",
                origen=str(item.get("origen") or "base"),
            )
        )

    rows.sort(key=lambda item: (item.nombre or item.padre).lower())
    return rows


def filter_negocios(items: list[Negocio], query: str) -> list[Negocio]:
    text = (query or "").strip().lower()
    if not text:
        return list(items)
    return [
        item
        for item in items
        if text in item.padre.lower()
        or text in (item.nombre or "").lower()
        or text in (item.plan or "").lower()
        or text in (item.status or "").lower()
    ]
