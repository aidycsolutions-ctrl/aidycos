"""Cliente de la API local. Solo biblioteca estándar.

Lo usan la CLI, la página de Configuración y cualquier módulo de AidyCOS::

    import aidyc_print
    job = aidyc_print.print("factura.pdf", "Tickets", category="factura",
                            idempotency_key="FACT-000123")
    aidyc_print.wait(job["job_id"], until="EN_COLA")

El ``job_id`` se genera aquí antes de enviar. Si la conexión se corta antes de
la respuesta, se reintenta con el mismo ``job_id`` y el servicio devuelve el
trabajo que ya tenía: nunca se crea un segundo trabajo.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import time
import uuid
from pathlib import Path
from typing import Any, BinaryIO, Iterable
from urllib.parse import quote

from . import paths

DEFAULT_TIMEOUT = 30.0
_SEND_ATTEMPTS = 3


class AidycPrintError(Exception):
    def __init__(self, code: str, message: str, status: int = 0, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable


class ServiceUnavailable(AidycPrintError):
    """El servicio aidyc-print no está en marcha o no hay permiso para el socket."""


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self._socket_path)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


class Client:
    def __init__(self, socket_path: str | os.PathLike | None = None, *, timeout: float = DEFAULT_TIMEOUT):
        self.socket_path = str(socket_path or paths.socket_path())
        self.timeout = timeout

    # -- transporte ----------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | BinaryIO | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        conn = _UnixConnection(self.socket_path, self.timeout)
        try:
            try:
                conn.request(method, "/local/v1" + path, body=body, headers=headers or {})
                response = conn.getresponse()
                raw = response.read()
            except FileNotFoundError as error:
                raise ServiceUnavailable(
                    "service_unavailable",
                    f"AidyC Print no está en marcha (no existe {self.socket_path}).",
                ) from error
            except PermissionError as error:
                raise ServiceUnavailable(
                    "permission_denied",
                    "Sin permiso para usar AidyC Print: el usuario debe estar en el grupo aidyc-print.",
                ) from error
            except ConnectionRefusedError as error:
                raise ServiceUnavailable(
                    "service_unavailable", "AidyC Print no responde."
                ) from error
        finally:
            conn.close()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = {}
        if response.status >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            err = err if isinstance(err, dict) else {}
            raise AidycPrintError(
                str(err.get("code") or "http_error"),
                str(err.get("message") or f"HTTP {response.status}"),
                response.status,
                bool(err.get("retryable")),
            )
        return response.status, data

    # -- API -----------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")[1]

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/status")[1]

    def printers(self) -> list[dict[str, Any]]:
        return self._request("GET", "/printers")[1]["printers"]

    def print(
        self,
        document: bytes | str | os.PathLike | BinaryIO,
        printer: str,
        *,
        format: str | None = None,
        category: str | None = None,
        title: str | None = None,
        idempotency_key: str | None = None,
        options: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Envía un documento. Devuelve el trabajo (dict) con ``created``."""
        if hasattr(document, "read"):
            # Se lee una vez para poder reintentar con el mismo contenido.
            data = document.read()
            document = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        meta: dict[str, Any] = {"printer": printer, "job_id": job_id or str(uuid.uuid4())}
        for name, value in (
            ("format", format),
            ("category", category),
            ("title", title),
            ("idempotency_key", idempotency_key),
            ("options", options),
        ):
            if value is not None:
                meta[name] = value
        if title is None and isinstance(document, (str, os.PathLike)):
            meta["title"] = Path(document).name
        headers = {
            "AidyC-Job": json.dumps(meta, ensure_ascii=True, separators=(",", ":")),
            "Content-Type": "application/octet-stream",
        }
        last: Exception | None = None
        for attempt in range(_SEND_ATTEMPTS):
            body, length, closer = _open_body(document)
            headers["Content-Length"] = str(length)
            try:
                _, data = self._request("POST", "/print", body=body, headers=headers)
                job = dict(data["job"])
                job["created"] = bool(data.get("created"))
                return job
            except (ConnectionResetError, BrokenPipeError, socket.timeout, http.client.HTTPException) as error:
                # Mismo job_id: si el servicio ya lo tenía, devuelve ese.
                last = error
                time.sleep(0.2 * (attempt + 1))
            finally:
                closer()
        raise ServiceUnavailable("service_unavailable", f"No se pudo entregar el trabajo: {last}")

    def jobs(self, *, states: Iterable[str] | None = None, limit: int = 100) -> list[dict[str, Any]]:
        query = f"?limit={int(limit)}"
        if states:
            query += "&state=" + ",".join(states)
        return self._request("GET", "/jobs" + query)[1]["jobs"]

    def job(self, job_id: str) -> dict[str, Any]:
        data = self._request("GET", f"/jobs/{_safe_id(job_id)}")[1]
        job = dict(data["job"])
        job["events"] = data.get("events", [])
        return job

    def cancel(self, job_id: str) -> dict[str, Any]:
        return self._request("POST", f"/jobs/{_safe_id(job_id)}/cancel")[1]["job"]

    def resend(self, job_id: str) -> dict[str, Any]:
        return self._request("POST", f"/jobs/{_safe_id(job_id)}/resend")[1]["job"]

    # -- red -------------------------------------------------------------

    def _json(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps(body or {}).encode("utf-8")
        return self._request(
            method,
            path,
            body=raw,
            headers={"Content-Type": "application/json", "Content-Length": str(len(raw))},
        )[1]

    def remote_printers(self) -> list[dict[str, Any]]:
        """Impresoras compartidas por los equipos emparejados (se consultan ahora)."""
        return self._request("GET", "/printers?remote=1")[1].get("remote", [])

    def servers(self) -> list[dict[str, Any]]:
        return self._request("GET", "/servers")[1]["servers"]

    def discover(self) -> list[dict[str, Any]]:
        return self._json("POST", "/discover")["servers"]

    def pair(self, address: str) -> dict[str, Any]:
        """Pide emparejar con el equipo en ``address``. Devuelve el código a comprobar."""
        return self._json("POST", "/servers", {"address": address})

    def pair_check(self, server: str) -> dict[str, Any]:
        return self._json("POST", f"/servers/{_seg(server)}/pair-check")

    def forget(self, server: str) -> dict[str, Any]:
        return self._request("DELETE", f"/servers/{_seg(server)}")[1]

    def shares(self) -> list[dict[str, Any]]:
        return self._request("GET", "/shares")[1]["shares"]

    def share(self, queue: str) -> dict[str, Any]:
        return self._json("PUT", f"/shares/{_seg(queue)}")

    def unshare(self, queue: str) -> dict[str, Any]:
        return self._request("DELETE", f"/shares/{_seg(queue)}")[1]

    def pairing_requests(self) -> list[dict[str, Any]]:
        return self._request("GET", "/pairing")[1]["requests"]

    def approve(self, ref: str) -> dict[str, Any]:
        return self._json("POST", f"/pairing/{_seg(ref)}/approve")

    def reject(self, ref: str) -> dict[str, Any]:
        return self._json("POST", f"/pairing/{_seg(ref)}/reject")

    def devices(self) -> list[dict[str, Any]]:
        return self._request("GET", "/devices")[1]["devices"]

    def revoke(self, device_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/devices/{_seg(device_id)}")[1]

    def test_page(self, printer: str) -> dict[str, Any]:
        body = json.dumps({"printer": printer}).encode("utf-8")
        return self._request(
            "POST",
            "/test-page",
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
        )[1]["job"]

    def wait(
        self,
        job_id: str,
        *,
        until: str | Iterable[str] = ("COMPLETADO",),
        timeout: float = 60.0,
        interval: float = 0.5,
    ) -> dict[str, Any]:
        """Espera a que el trabajo llegue a ``until`` o a un estado final."""
        order = ["PENDIENTE", "ENVIANDO", "RECIBIDO", "EN_COLA", "IMPRIMIENDO", "COMPLETADO"]
        targets = {until} if isinstance(until, str) else set(until)
        finals = {"COMPLETADO", "ERROR", "CANCELADO", "EXPIRADO"}
        # «EN_COLA» se cumple también si ya está imprimiendo o completado.
        reached = {s for t in targets if t in order for s in order[order.index(t):]} | targets
        deadline = time.monotonic() + timeout
        while True:
            job = self.job(job_id)
            if job["state"] in reached or job["state"] in finals:
                return job
            if time.monotonic() >= deadline:
                return job
            time.sleep(interval)


def _open_body(document) -> tuple[Any, int, Any]:
    if isinstance(document, (bytes, bytearray, memoryview)):
        data = bytes(document)
        return data, len(data), lambda: None
    if isinstance(document, (str, os.PathLike)):
        handle = open(document, "rb")
        return handle, os.fstat(handle.fileno()).st_size, handle.close
    raise TypeError("document debe ser bytes, una ruta o un archivo abierto")


def _seg(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise AidycPrintError("invalid_argument", "Falta un valor.", 400)
    return quote(text, safe="")


def _safe_id(job_id: str) -> str:
    text = str(job_id or "").strip()
    if not text or "/" in text or "?" in text:
        raise AidycPrintError("invalid_job_id", "Identificador de trabajo no válido.", 400)
    return text
