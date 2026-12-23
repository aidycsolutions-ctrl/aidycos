"""API local: HTTP sobre el socket Unix ``/run/aidyc-print/aidyc-print.sock``.

El acceso lo da el propio socket (``0660``, grupo ``aidyc-print``). Cada
petición registra el usuario que la hizo (``SO_PEERCRED``). Contrato en
``packaging/aidyc-print/README.md``.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
import socket
import socketserver
import struct
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .engine import PrintEngine
from .models import JobState, PrintError

LOGGER = logging.getLogger(__name__)

PREFIX = "/local/v1"
META_HEADER = "AidyC-Job"
MAX_META_BYTES = 8192
MAX_JSON_BODY = 64 * 1024


class LocalApiServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, path: Path, engine: PrintEngine, *, mode: int = 0o660) -> None:
        self.engine = engine
        self.socket_path = path
        _remove_stale_socket(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        super().__init__(str(path), _Handler)
        os.chmod(path, mode)

    def serve_in_thread(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="aidyc-print-api", daemon=True)
        thread.start()
        return thread

    def server_close(self) -> None:
        super().server_close()
        try:
            self.socket_path.unlink()
        except OSError:
            pass


class _Handler(BaseHTTPRequestHandler):
    server: LocalApiServer
    protocol_version = "HTTP/1.1"
    server_version = f"aidyc-print/{__version__}"

    # -- infraestructura -------------------------------------------------

    def address_string(self) -> str:  # client_address es "" en sockets Unix
        return self._peer_user()

    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.debug("%s %s", self._peer_user(), format % args)

    def _peer_user(self) -> str:
        cached = getattr(self, "_user", None)
        if cached is not None:
            return cached
        user = ""
        try:
            raw = self.connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            _pid, uid, _gid = struct.unpack("3i", raw)
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                user = f"uid:{uid}"
        except OSError:
            user = "desconocido"
        self._user = user
        return user

    def _send_json(self, status: int, payload: Any) -> None:
        body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, error: PrintError) -> None:
        self._send_json(error.status, error.to_dict())

    def _route(self, method: str) -> None:
        url = urlsplit(self.path)
        parts = [p for p in url.path.split("/") if p]
        query = parse_qs(url.query)
        try:
            if parts[:2] != ["local", "v1"]:
                raise PrintError("not_found", "Ruta desconocida.", status=404)
            handler = self._dispatch(method, parts[2:])
            handler(query)
        except PrintError as error:
            self._drain_body()
            self._send_error(error)
        except Exception:  # nunca devolver una traza al cliente
            LOGGER.exception("error en %s %s", method, self.path)
            self._drain_body()
            self._send_error(PrintError("internal_error", "Error interno del servicio.", status=500))

    def _dispatch(self, method: str, rest: list[str]):
        routes = {
            ("GET", ("health",)): self._health,
            ("GET", ("status",)): self._status,
            ("GET", ("printers",)): self._printers,
            ("POST", ("print",)): self._print,
            ("GET", ("jobs",)): self._jobs,
            ("POST", ("test-page",)): self._test_page,
        }
        key = (method, tuple(rest))
        if key in routes:
            return routes[key]
        if len(rest) == 2 and rest[0] == "jobs" and method == "GET":
            return lambda q: self._job(rest[1])
        if len(rest) == 3 and rest[0] == "jobs" and method == "POST":
            if rest[2] == "cancel":
                return lambda q: self._cancel(rest[1])
            if rest[2] == "resend":
                return lambda q: self._resend(rest[1])
        raise PrintError("not_found", "Ruta desconocida.", status=404)

    def do_GET(self) -> None:  # noqa: N802
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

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

    def _drain_body(self) -> None:
        # Si quedó cuerpo sin leer, la conexión no se puede reutilizar.
        self.close_connection = True

    def _json_body(self) -> dict[str, Any]:
        length = self._content_length() or 0
        if length > MAX_JSON_BODY:
            raise PrintError("too_large", "Cuerpo JSON demasiado grande.", status=413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PrintError("bad_request", "El cuerpo no es JSON válido.", status=400) from error
        if not isinstance(data, dict):
            raise PrintError("bad_request", "El cuerpo debe ser un objeto JSON.", status=400)
        return data

    # -- rutas -------------------------------------------------------------

    def _health(self, _query) -> None:
        engine = self.server.engine
        self._send_json(
            200,
            {
                "ok": True,
                "version": __version__,
                "server_id": engine.config.server_id,
                "display_name": engine.config.display_name,
            },
        )

    def _status(self, _query) -> None:
        self._send_json(200, self.server.engine.status())

    def _printers(self, _query) -> None:
        printers = self.server.engine.printers()
        self._send_json(200, {"printers": [p.to_dict() for p in printers]})

    def _print(self, _query) -> None:
        engine = self.server.engine
        raw_meta = self.headers.get(META_HEADER, "")
        if len(raw_meta.encode("latin-1", errors="replace")) > MAX_META_BYTES:
            raise PrintError("bad_request", f"La cabecera {META_HEADER} es demasiado grande.", status=431)
        try:
            meta = json.loads(raw_meta) if raw_meta else {}
        except json.JSONDecodeError as error:
            raise PrintError("bad_request", f"{META_HEADER} no es JSON válido.", status=400) from error
        if not isinstance(meta, dict):
            raise PrintError("bad_request", f"{META_HEADER} debe ser un objeto JSON.", status=400)
        unknown = sorted(
            set(meta)
            - {"printer", "format", "category", "title", "idempotency_key", "options", "job_id"}
        )
        if unknown:
            raise PrintError("invalid_metadata", f"Campos desconocidos: {', '.join(unknown)}.", status=422)
        length = self._content_length()
        if length is None:
            raise PrintError("length_required", "Falta Content-Length.", status=411)
        if length > engine.config.max_document_bytes:
            raise PrintError("too_large", "El documento supera el tamaño máximo.", status=413)
        document = engine.spool_stream(self.rfile, length)
        job, created = engine.submit(
            document,
            printer=str(meta.get("printer") or ""),
            format=meta.get("format"),
            category=meta.get("category"),
            title=meta.get("title"),
            idempotency_key=meta.get("idempotency_key"),
            options=meta.get("options"),
            origin_user=self._peer_user(),
            job_id=meta.get("job_id"),
        )
        self._send_json(201 if created else 200, {"job": job.to_dict(), "created": created})

    def _jobs(self, query) -> None:
        states = []
        for value in query.get("state", []):
            for item in value.split(","):
                try:
                    states.append(JobState(item.strip().upper()))
                except ValueError as error:
                    raise PrintError("bad_request", f"Estado desconocido: {item}.", status=400) from error
        try:
            limit = int(query.get("limit", ["100"])[0])
            before = float(query["before"][0]) if "before" in query else None
        except ValueError as error:
            raise PrintError("bad_request", "limit/before no válidos.", status=400) from error
        jobs = self.server.engine.store.list_jobs(states=states or None, limit=limit, before=before)
        self._send_json(200, {"jobs": [job.to_dict() for job in jobs]})

    def _job(self, job_id: str) -> None:
        engine = self.server.engine
        job = engine.store.get(job_id)
        if job is None:
            raise PrintError("job_not_found", "No existe ese trabajo.", status=404)
        events = [event.to_dict() for event in engine.store.events(job_id)]
        self._send_json(200, {"job": job.to_dict(), "events": events})

    def _cancel(self, job_id: str) -> None:
        job = self.server.engine.cancel(job_id, by_user=self._peer_user())
        self._send_json(200, {"job": job.to_dict()})

    def _resend(self, job_id: str) -> None:
        job = self.server.engine.resend(job_id, origin_user=self._peer_user())
        self._send_json(201, {"job": job.to_dict(), "created": True})

    def _test_page(self, _query) -> None:
        body = self._json_body()
        job = self.server.engine.test_page(str(body.get("printer") or ""), origin_user=self._peer_user())
        self._send_json(201, {"job": job.to_dict(), "created": True})


def _remove_stale_socket(path: Path) -> None:
    if not path.exists():
        return
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(str(path))
    except OSError:
        path.unlink(missing_ok=True)
        return
    finally:
        probe.close()
    raise RuntimeError(f"Ya hay un servicio escuchando en {path}")

