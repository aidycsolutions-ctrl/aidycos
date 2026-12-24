"""Cliente HTTPS de la API ``/v1`` de otro equipo AidyC Print.

La identidad del otro equipo es la huella SHA-256 de su certificado, fijada al
emparejar: si cambia, se corta la conexión antes de enviar nada.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import ssl
from typing import Any
from urllib.parse import quote

from . import __version__
from .security import client_context

DEFAULT_TIMEOUT = 10.0
PREFIX = "/v1"

# Respuestas tras las que conviene reintentar más tarde.
_RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class RemoteError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 0, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable


class RemoteUnavailable(RemoteError):
    """No se pudo hablar con el otro equipo (apagado, sin red, corte a mitad).

    ``maybe_sent`` es False si ni siquiera se pudo conectar: seguro que la
    petición no llegó. Si la conexión se cortó después, pudo llegar.
    """

    def __init__(self, message: str, *, maybe_sent: bool = True) -> None:
        super().__init__("server_unreachable", message, retryable=True)
        self.maybe_sent = maybe_sent


class CertificateMismatch(RemoteError):
    def __init__(self, seen: str) -> None:
        super().__init__(
            "certificate_mismatch",
            "El certificado del otro equipo no es el que se guardó al emparejar; "
            "no se envía nada. Si se reinstaló, vuelve a emparejarlo.",
            status=0,
        )
        self.seen = seen


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, pin: str | None, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout, context=client_context())
        self.pin = pin
        self.seen: str | None = None

    def connect(self) -> None:
        super().connect()
        der = self.sock.getpeercert(binary_form=True)
        self.seen = hashlib.sha256(der or b"").hexdigest()
        if self.pin and self.seen != self.pin:
            self.sock.close()
            self.sock = None
            raise CertificateMismatch(self.seen)


class LanClient:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        cert_sha256: str | None = None,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.cert_sha256 = cert_sha256
        self.token = token
        self.timeout = timeout
        self.seen_cert_sha256: str | None = None

    # -- transporte ----------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
        auth: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        send_headers = {"User-Agent": f"aidyc-print/{__version__}", "Accept": "application/json"}
        if headers:
            send_headers.update(headers)
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=True).encode("utf-8")
            send_headers["Content-Type"] = "application/json"
            send_headers["Content-Length"] = str(len(body))
        elif body is None and method in ("POST", "PUT"):
            send_headers["Content-Length"] = "0"
        if auth and self.token:
            send_headers["Authorization"] = f"Bearer {self.token}"
        conn = _PinnedHTTPS(self.host, self.port, self.cert_sha256, self.timeout)
        try:
            try:
                conn.connect()
            except CertificateMismatch:
                self.seen_cert_sha256 = conn.seen
                raise
            except (OSError, ssl.SSLError) as error:
                raise RemoteUnavailable(
                    f"No se pudo conectar con {self.host}:{self.port}: {error}", maybe_sent=False
                ) from error
            try:
                conn.request(method, PREFIX + path, body=body, headers=send_headers)
                response = conn.getresponse()
                raw = response.read(1024 * 1024)
            except CertificateMismatch:
                raise
            except (OSError, ssl.SSLError, http.client.HTTPException) as error:
                raise RemoteUnavailable(
                    f"No se pudo hablar con {self.host}:{self.port}: {error}"
                ) from error
            finally:
                self.seen_cert_sha256 = conn.seen
        finally:
            conn.close()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if response.status >= 400:
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            raise RemoteError(
                str(err.get("code") or "http_error"),
                str(err.get("message") or f"HTTP {response.status}"),
                status=response.status,
                retryable=bool(err.get("retryable")) or response.status in _RETRYABLE_STATUS,
            )
        return response.status, data

    # -- API -----------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health", auth=False)[1]

    def pair_begin(self, device_id: str, name: str, commitment: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/pair",
            json_body={"device_id": device_id, "name": name, "commitment": commitment},
            auth=False,
        )[1]

    def pair_confirm(self, request_id: str, client_nonce: str) -> dict[str, Any]:
        return self._request(
            "POST", f"/pair/{quote(request_id, safe='')}/confirm", json_body={"client_nonce": client_nonce}, auth=False
        )[1]

    def pair_token(self, request_id: str, client_nonce: str) -> tuple[int, dict[str, Any]]:
        return self._request(
            "POST", f"/pair/{quote(request_id, safe='')}/token", json_body={"client_nonce": client_nonce}, auth=False
        )

    def printers(self) -> list[dict[str, Any]]:
        return list(self._request("GET", "/printers")[1].get("printers", []))

    def put_job(self, job_id: str, meta: dict[str, Any], path: str) -> tuple[int, dict[str, Any]]:
        size = os.path.getsize(path)
        headers = {
            "AidyC-Job": json.dumps(meta, ensure_ascii=True, separators=(",", ":")),
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }
        with open(path, "rb") as handle:
            status, data = self._request("PUT", f"/jobs/{quote(job_id, safe='')}", body=handle, headers=headers)
        return status, dict(data.get("job") or {})

    def get_job(self, job_id: str) -> dict[str, Any]:
        return dict(self._request("GET", f"/jobs/{quote(job_id, safe='')}")[1].get("job") or {})

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return dict(self._request("POST", f"/jobs/{quote(job_id, safe='')}/cancel")[1].get("job") or {})


def parse_address(text: str, default_port: int) -> tuple[str, int]:
    """``host``, ``host:puerto``, ``[ipv6]:puerto`` o ``ipv6``."""
    value = str(text or "").strip()
    if not value:
        raise ValueError("falta la dirección")
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") else default_port
    elif value.count(":") == 1:
        host, _, port_text = value.partition(":")
        port = int(port_text)
    else:
        host, port = value, default_port
    if not host or not 0 < port < 65536:
        raise ValueError("dirección no válida")
    # Un nombre no válido para DNS se rechaza aquí y no al conectar.
    if any(ch.isspace() or ch in "/?#@" for ch in host):
        raise ValueError("dirección no válida")
    return host, port


def resolve_quietly(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False
