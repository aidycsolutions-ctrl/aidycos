"""Seguridad de los teléfonos emparejados: cifrado, dispositivos e intentos.

- El canal de la app va por TLS con un certificado propio de este PC. El
  teléfono guarda su huella al emparejar y rechaza cualquier otro.
- Al emparejar, el código de 6 dígitos no viaja: cada lado demuestra que lo
  conoce, atado a la huella que está viendo.
- Del token de cada teléfono solo se guarda su resumen SHA-256.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

LOGGER = logging.getLogger(__name__)

PROOF_ROUNDS = 200_000
DEVICE_TTL_S = 90 * 86400.0
MAX_DEVICES = 20


# ------------------------------------------------------------------ intentos
class PinGuard:
    """Frena a quien prueba códigos: por equipo y en total."""

    HOST_FAILS = 5
    TOTAL_FAILS = 20
    WINDOW_S = 600.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._fails: list[tuple[float, str]] = []

    def wait_seconds(self, host: str) -> int:
        """Segundos que faltan para poder intentarlo; 0 si ya se puede."""
        now = self._clock()
        self._fails = [(t, h) for t, h in self._fails if now - t < self.WINDOW_S]
        mine = [t for t, h in self._fails if h == host]
        until = 0.0
        if len(mine) >= self.HOST_FAILS:
            until = mine[-self.HOST_FAILS] + self.WINDOW_S
        if len(self._fails) >= self.TOTAL_FAILS:
            until = max(until, self._fails[-self.TOTAL_FAILS][0] + self.WINDOW_S)
        return max(0, int(until - now + 0.999))

    def fail(self, host: str) -> None:
        self._fails.append((self._clock(), host))

    def success(self, host: str) -> None:
        self._fails = [(t, h) for t, h in self._fails if h != host]


# --------------------------------------------------------- prueba del código
def _proof_key(pin: str, fingerprint: str) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", pin.encode("utf-8"), bytes.fromhex(fingerprint), PROOF_ROUNDS
    )


def make_proof(pin: str, fingerprint: str, side: str) -> str:
    """``side`` es ``telefono`` o ``pc``: la de uno no sirve para el otro."""
    return hmac.new(
        _proof_key(pin, fingerprint), side.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def match_proof(proof: str, codes: Iterable[str], fingerprint: str) -> str | None:
    """Código que demuestra conocer el teléfono, o None."""
    for code in codes:
        if code and hmac.compare_digest(
            make_proof(code, fingerprint, "telefono").encode(), str(proof or "").encode()
        ):
            return code
    return None


# --------------------------------------------------------------- dispositivos
class DeviceStore:
    """Teléfonos recordados entre reinicios."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._items: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        items = raw.get("devices") if isinstance(raw, dict) else None
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("node_id") and item.get("token_sha256"):
                self._items[str(item["node_id"])] = item

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".phones-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"devices": list(self._items.values())}, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError as exc:
            LOGGER.warning("no se guardaron los teléfonos: %s", exc)
            Path(tmp).unlink(missing_ok=True)

    def _expire(self) -> None:
        now = self._clock()
        self._items = {
            k: v
            for k, v in self._items.items()
            if now - float(v.get("last_seen") or 0) <= DEVICE_TTL_S
        }

    def add(self, name: str) -> tuple[str, str]:
        """Registra un teléfono; devuelve (node_id, token). El token no se guarda."""
        self._expire()
        while len(self._items) >= MAX_DEVICES:
            self._items.pop(min(self._items, key=lambda k: self._items[k]["last_seen"]))
        token = secrets.token_urlsafe(32)
        node_id = f"mobile:{uuid.uuid4().hex[:12]}"
        now = self._clock()
        self._items[node_id] = {
            "node_id": node_id,
            "display_name": name,
            "token_sha256": self._digest(token),
            "paired_at": now,
            "last_seen": now,
        }
        self._save()
        return node_id, token

    def find(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        self._expire()
        digest = self._digest(token)
        for item in self._items.values():
            if hmac.compare_digest(str(item["token_sha256"]), digest):
                return item
        return None

    def seen(self, node_id: str, name: str = "") -> None:
        item = self._items.get(node_id)
        if item is None:
            return
        now = self._clock()
        renamed = bool(name) and name != item["display_name"]
        # Una escritura por hora como mucho: el launcher se conecta a menudo.
        if renamed or now - float(item["last_seen"]) > 3600:
            item["last_seen"] = now
            if name:
                item["display_name"] = name
            self._save()

    def forget(self, node_id: str) -> bool:
        if self._items.pop(node_id, None) is None:
            return False
        self._save()
        return True

    def public_list(self) -> list[dict[str, Any]]:
        self._expire()
        return [
            {k: v for k, v in item.items() if k != "token_sha256"}
            for item in self._items.values()
        ]


# ----------------------------------------------------------------------- TLS
def _create_certificate(folder: Path) -> None:
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("falta openssl")
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        key, cert = Path(tmp) / "key.pem", Path(tmp) / "cert.pem"
        result = subprocess.run(
            [
                openssl, "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "3650", "-subj", "/CN=AidyLink",
                "-keyout", str(key), "-out", str(cert),
            ],
            check=False, capture_output=True, text=True, timeout=20,
        )
        if result.returncode or not key.is_file() or not cert.is_file():
            raise RuntimeError(f"openssl: {result.stderr.strip()[-200:]}")
        os.chmod(key, 0o600)
        os.replace(key, folder / "key.pem")
        os.replace(cert, folder / "cert.pem")


def load_tls(folder: Path) -> tuple[ssl.SSLContext, str]:
    """Contexto TLS y huella SHA-256 del certificado; lo crea la primera vez."""
    key, cert = folder / "key.pem", folder / "cert.pem"
    if not key.is_file() or not cert.is_file():
        _create_certificate(folder)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    return context, hashlib.sha256(der).hexdigest()
