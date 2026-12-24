"""Seguridad entre equipos: certificado TLS propio, tokens, código de
emparejamiento, origen en la LAN y límite de peticiones.

Emparejamiento (sin contraseñas que teclear, resistente a un intermediario):

1. El cliente elige un secreto ``client_nonce`` y manda solo su compromiso
   ``commitment = sha256(client_nonce)``.
2. El servidor responde con su ``server_nonce`` (ya no puede cambiarlo).
3. El cliente revela ``client_nonce``.
4. Los dos calculan el código de 6 cifras con la huella del certificado TLS
   que cada uno ve, ``server_nonce`` y ``client_nonce``. Una persona comprueba
   que el código es el mismo en las dos pantallas y aprueba en el servidor.

Un intermediario tendría que presentar otro certificado (otra huella), y como
cada parte fija su valor antes de conocer el del otro, no puede buscar valores
que den el mismo código: acierta con probabilidad 1 entre un millón.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import ssl
import subprocess
import threading
import time
from pathlib import Path

LOGGER = logging.getLogger(__name__)

CERT_NAME = "cert.pem"
KEY_NAME = "key.pem"
CERT_DAYS = 3650


# -- certificado ------------------------------------------------------------


def ensure_certificate(tls_dir: Path, *, common_name: str = "aidyc-print") -> tuple[Path, Path]:
    """Crea (una vez) un certificado autofirmado P-256. Devuelve ``(cert, key)``."""
    cert = tls_dir / CERT_NAME
    key = tls_dir / KEY_NAME
    if cert.is_file() and key.is_file():
        return cert, key
    tls_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(tls_dir, 0o700)
    tmp_cert = tls_dir / f".{CERT_NAME}.tmp"
    tmp_key = tls_dir / f".{KEY_NAME}.tmp"
    old_umask = os.umask(0o077)
    try:
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", str(CERT_DAYS),
                "-subj", f"/CN={common_name}",
                "-keyout", str(tmp_key), "-out", str(tmp_cert),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
    except FileNotFoundError as error:
        raise RuntimeError("Falta openssl: no se puede crear el certificado TLS.") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"openssl no pudo crear el certificado: {detail}") from error
    finally:
        os.umask(old_umask)
    os.replace(tmp_key, key)
    os.replace(tmp_cert, cert)
    LOGGER.info("certificado TLS creado en %s", cert)
    return cert, key


def cert_fingerprint(cert_path: Path) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert_path.read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


def server_context(cert: Path, key: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    # Cada petición abre su conexión y no reanuda sesiones: los tickets de
    # TLS 1.3 solo gastarían bytes y CPU.
    context.num_tickets = 0
    return context


def client_context() -> ssl.SSLContext:
    """Sin CA: la identidad del servidor es la huella fijada al emparejar."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


# -- tokens y emparejamiento ------------------------------------------------


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_nonce() -> str:
    return secrets.token_hex(16)


def commitment(client_nonce: str) -> str:
    return hashlib.sha256(f"aidyc-print-commit|{client_nonce}".encode("utf-8")).hexdigest()


def commitment_matches(expected: str, client_nonce: str) -> bool:
    return hmac.compare_digest(expected, commitment(client_nonce))


def pairing_code(cert_sha256: str, server_nonce: str, client_nonce: str) -> str:
    digest = hashlib.sha256(
        f"aidyc-print-pair|{cert_sha256}|{server_nonce}|{client_nonce}".encode("utf-8")
    ).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


# -- origen y límites -------------------------------------------------------


def normalize_address(address: str) -> str:
    """``::ffff:192.168.1.5`` → ``192.168.1.5``; quita el ámbito ``%eth0``."""
    text = str(address or "").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def is_lan_address(address: str) -> bool:
    """Solo LAN: RFC 1918, enlace local, ULA IPv6 y la propia máquina."""
    try:
        ip = ipaddress.ip_address(normalize_address(address))
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local:
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        return any(ip in net for net in _LAN_V4)
    return ip in _ULA


_LAN_V4 = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_ULA = ipaddress.ip_network("fc00::/7")


class RateLimiter:
    """Cubo de fichas por clave (dirección IP). Memoria acotada."""

    def __init__(self, rate_per_s: float, burst: int, *, clock=time.monotonic, max_keys: int = 1024) -> None:
        self.rate = rate_per_s
        self.burst = float(burst)
        self._clock = clock
        self._max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            allowed = tokens >= 1.0
            if allowed:
                tokens -= 1.0
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                self._buckets.clear()
            self._buckets[key] = (tokens, now)
            return allowed
