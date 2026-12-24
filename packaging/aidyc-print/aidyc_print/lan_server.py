"""API ``/v1`` entre equipos (HTTPS en la LAN). Contrato en ``docs/aidyc-print/API.md``.

* Solo acepta conexiones desde direcciones de LAN (se descartan antes del TLS).
* Todo menos ``health`` y el emparejamiento exige el token del equipo.
* Un equipo solo ve y toca sus propios trabajos.
* Límites: conexiones simultáneas, peticiones por IP y tamaño del documento.
"""

from __future__ import annotations

import json
import logging
import socket
import socketserver
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .models import Direction, PrintError
from .security import RateLimiter, is_lan_address, normalize_address

if TYPE_CHECKING:
    from .network import Network

LOGGER = logging.getLogger(__name__)

API_VERSION = 1
META_HEADER = "AidyC-Job"
MAX_META_BYTES = 8192
MAX_JSON_BODY = 16 * 1024
MAX_CONNECTIONS = 16
REQUEST_TIMEOUT_S = 30
_META_FIELDS = frozenset(
    {"printer", "format", "category", "title", "idempotency_key", "options", "sha256", "size", "expires_in", "user"}
)


class LanServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = MAX_CONNECTIONS

    def __init__(self, address: tuple[str, int], network: "Network", context: ssl.SSLContext) -> None:
        host, port = address
        self.address_family = socket.AF_INET6 if (not host or ":" in host) else socket.AF_INET
        self.network = network
        self.context = context
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.general_limit = RateLimiter(rate_per_s=20.0, burst=60)
        self.pair_limit = RateLimiter(rate_per_s=10 / 60, burst=10)
        super().__init__((host or "::", port), _Handler, bind_and_activate=False)
        try:
            if self.address_family == socket.AF_INET6:
                # Un solo socket para IPv4 e IPv6.
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            self.server_bind()
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    def server_bind(self) -> None:
        # HTTPServer.server_bind consulta el DNS (getfqdn): innecesario y lento.
        socketserver.TCPServer.server_bind(self)
        self.server_name = "aidyc-print"
        self.server_port = self.socket.getsockname()[1]

    def serve_in_thread(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="aidyc-print-lan", daemon=True)
        thread.start()
        return thread

    def get_request(self):
        sock, address = self.socket.accept()
        # El TLS se negocia en el hilo de la petición, no en el que acepta.
        return self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address

    def verify_request(self, request, client_address) -> bool:
        if is_lan_address(client_address[0]):
            return True
        LOGGER.warning("conexión rechazada desde fuera de la LAN: %s", client_address[0])
        return False

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            LOGGER.warning("demasiadas conexiones; se descarta %s", client_address[0])
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _Handler(BaseHTTPRequestHandler):
    server: LanServer
    protocol_version = "HTTP/1.1"
    server_version = f"aidyc-print/{__version__}"
    timeout = REQUEST_TIMEOUT_S

    def handle(self) -> None:
        try:
            super().handle()
        except (ssl.SSLError, ConnectionError, socket.timeout) as error:
            LOGGER.debug("conexión cerrada (%s): %s", self._address(), error)

    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.debug("%s %s", self._address(), format % args)

    def _address(self) -> str:
        return normalize_address(self.client_address[0])

    @property
    def network(self) -> "Network":
        return self.server.network

    def _send_json(self, status: int, payload: Any, *, headers: dict[str, str] | None = None) -> None:
        body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method: str) -> None:
        url = urlsplit(self.path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        try:
            if not self.server.general_limit.allow(self._address()):
                raise PrintError("rate_limited", "Demasiadas peticiones; espera un momento.", status=429, retryable=True)
            if parts[:1] != ["v1"]:
                raise PrintError("not_found", "Ruta desconocida.", status=404)
            handler = self._dispatch(method, parts[1:])
            handler(parse_qs(url.query))
            if not getattr(self, "_body_consumed", False) and (self._content_length() or 0) > 0:
                # Cuerpo que la ruta no usa: no se puede reutilizar la conexión.
                self.close_connection = True
        except (ConnectionError, ssl.SSLError, socket.timeout) as error:
            # El otro equipo cortó a mitad (red caída, apagado): nada que responder.
            LOGGER.info("conexión cortada por %s durante %s %s: %s", self._address(), method, url.path, error)
            self.close_connection = True
            return
        except PrintError as error:
            self.close_connection = True
            if error.code == "incomplete_body":
                LOGGER.info("%s cortó el envío de %s a medias; no se registra nada", self._address(), url.path)
            headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
            if error.status == 429:
                headers = {"Retry-After": "5"}
            self._send_json(error.status, error.to_dict(), headers=headers)
        except Exception:
            LOGGER.exception("error en %s %s desde %s", method, self.path, self._address())
            self.close_connection = True
            self._send_json(500, PrintError("internal_error", "Error interno.", status=500).to_dict())

    def _dispatch(self, method: str, rest: list[str]):
        if method == "GET" and rest == ["health"]:
            return self._health
        if method == "POST" and rest == ["pair"]:
            return self._pair_begin
        if method == "POST" and len(rest) == 3 and rest[0] == "pair":
            if rest[2] == "confirm":
                return lambda q: self._pair_confirm(rest[1])
            if rest[2] == "token":
                return lambda q: self._pair_token(rest[1])
        if method == "GET" and rest == ["printers"]:
            return self._printers
        if method == "GET" and rest == ["jobs"]:
            return self._jobs
        if len(rest) == 2 and rest[0] == "jobs":
            if method == "PUT":
                return lambda q: self._put_job(rest[1])
            if method == "GET":
                return lambda q: self._get_job(rest[1])
        if method == "POST" and len(rest) == 3 and rest[0] == "jobs" and rest[2] == "cancel":
            return lambda q: self._cancel(rest[1])
        raise PrintError("not_found", "Ruta desconocida.", status=404)

    def do_GET(self) -> None:  # noqa: N802
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._route("PUT")

    # -- utilidades ------------------------------------------------------

    def _content_length(self) -> int | None:
        value = self.headers.get("Content-Length")
        if value is None:
            return None
        try:
            length = int(value)
        except ValueError as error:
            raise PrintError("bad_request", "Content-Length no válido.", status=400) from error
        if length < 0:
            raise PrintError("bad_request", "Content-Length no válido.", status=400)
        return length

    def _json_body(self) -> dict[str, Any]:
        length = self._content_length() or 0
        if length > MAX_JSON_BODY:
            raise PrintError("too_large", "Cuerpo demasiado grande.", status=413)
        raw = self.rfile.read(length) if length else b"{}"
        self._body_consumed = True
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PrintError("bad_request", "El cuerpo no es JSON válido.", status=400) from error
        if not isinstance(data, dict):
            raise PrintError("bad_request", "El cuerpo debe ser un objeto JSON.", status=400)
        return data

    def _device(self) -> dict[str, Any]:
        return self.network.authenticate(self.headers.get("Authorization"), address=self._address())

    def _own_job(self, job_id: str, device: dict[str, Any]):
        job = self.network.require_engine().store.get(job_id)
        # El trabajo de otro equipo «no existe» para este.
        if job is None or job.direction is not Direction.IN or job.origin_id != device["device_id"]:
            raise PrintError("job_not_found", "No existe ese trabajo.", status=404)
        return job

    # -- rutas -------------------------------------------------------------

    def _health(self, _query) -> None:
        config = self.network.config
        self._send_json(
            200,
            {"server_id": config.server_id, "name": config.display_name, "version": __version__, "api": API_VERSION},
        )

    def _pair_begin(self, _query) -> None:
        if not self.server.pair_limit.allow(self._address()):
            raise PrintError("rate_limited", "Demasiadas solicitudes de emparejamiento.", status=429, retryable=True)
        body = self._json_body()
        result = self.network.pair_begin(
            str(body.get("device_id") or ""),
            str(body.get("name") or ""),
            str(body.get("commitment") or ""),
            address=self._address(),
        )
        self._send_json(202, result)

    def _pair_confirm(self, request_id: str) -> None:
        if not self.server.pair_limit.allow(self._address()):
            raise PrintError("rate_limited", "Demasiadas solicitudes de emparejamiento.", status=429, retryable=True)
        body = self._json_body()
        self._send_json(200, self.network.pair_confirm(request_id, str(body.get("client_nonce") or "")))

    def _pair_token(self, request_id: str) -> None:
        body = self._json_body()
        status, data = self.network.pair_token(request_id, str(body.get("client_nonce") or ""))
        self._send_json(status, data)

    def _printers(self, _query) -> None:
        self._device()
        printers = [_remote_printer(p) for p in self.network.shared_printers()]
        self._send_json(200, {"printers": printers})

    def _put_job(self, job_id: str) -> None:
        device = self._device()
        raw_meta = self.headers.get(META_HEADER, "")
        if len(raw_meta.encode("latin-1", errors="replace")) > MAX_META_BYTES:
            raise PrintError("bad_request", f"La cabecera {META_HEADER} es demasiado grande.", status=431)
        try:
            meta = json.loads(raw_meta) if raw_meta else {}
        except json.JSONDecodeError as error:
            raise PrintError("bad_request", f"{META_HEADER} no es JSON válido.", status=400) from error
        if not isinstance(meta, dict):
            raise PrintError("bad_request", f"{META_HEADER} debe ser un objeto JSON.", status=400)
        unknown = sorted(set(meta) - _META_FIELDS)
        if unknown:
            raise PrintError("invalid_metadata", f"Campos desconocidos: {', '.join(unknown)}.", status=422)
        engine = self.network.require_engine()
        length = self._content_length()
        if length is None:
            raise PrintError("length_required", "Falta Content-Length.", status=411)
        if length > engine.config.max_document_bytes:
            raise PrintError("too_large", "El documento supera el tamaño máximo.", status=413)
        if isinstance(meta.get("size"), int) and meta["size"] != length:
            raise PrintError("size_mismatch", "El tamaño no coincide con el declarado.", status=422)
        self._body_consumed = True
        document = engine.spool_stream(self.rfile, length)
        job, created = engine.submit_incoming(document, job_id=job_id, meta=meta, device=device)
        self._send_json(201 if created else 200, {"job": job.to_dict(), "created": created})

    def _get_job(self, job_id: str) -> None:
        device = self._device()
        self._send_json(200, {"job": self._own_job(job_id, device).to_dict()})

    def _cancel(self, job_id: str) -> None:
        device = self._device()
        job = self._own_job(job_id, device)
        engine = self.network.require_engine()
        updated = engine.cancel(job.job_id, by_user=f"{device['name']} (remoto)")
        self._send_json(200, {"job": updated.to_dict()})

    def _jobs(self, query) -> None:
        device = self._device()
        try:
            limit = int(query.get("limit", ["100"])[0])
            before = float(query["before"][0]) if "before" in query else None
        except ValueError as error:
            raise PrintError("bad_request", "limit/before no válidos.", status=400) from error
        jobs = self.network.require_engine().store.list_jobs(
            direction=Direction.IN, origin_id=device["device_id"], limit=limit, before=before
        )
        self._send_json(200, {"jobs": [job.to_dict() for job in jobs]})


def _remote_printer(info) -> dict[str, Any]:
    """Lo que otro equipo necesita saber de una impresora (sin la URI del dispositivo)."""
    return {
        "queue": info.queue,
        "description": info.description,
        "make_model": info.make_model,
        "connection": info.connection,
        "escpos": {"width_mm": info.width_mm} if info.escpos else None,
        "state": info.state,
        "state_message": info.state_message,
        "state_reasons": list(info.state_reasons),
        "accepting": info.accepting,
        "formats": list(info.formats),
    }
