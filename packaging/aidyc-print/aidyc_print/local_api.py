"""API local: HTTP sobre el socket Unix ``/run/aidyc-print/aidyc-print.sock``.

El acceso lo da el propio socket (``0660``, grupo ``aidyc-print``). Cada
petición registra el usuario que la hizo (``SO_PEERCRED``). Las acciones de
administración (compartir, aprobar o revocar equipos, emparejar) exigen además
el grupo ``lpadmin``, el mismo que pide CUPS para administrar impresoras.
Contrato en ``docs/aidyc-print/API.md``.
"""

from __future__ import annotations

import grp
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
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .engine import PrintEngine
from .models import JobState, PrintError

LOGGER = logging.getLogger(__name__)

PREFIX = "/local/v1"
META_HEADER = "AidyC-Job"
MAX_META_BYTES = 8192
MAX_JSON_BODY = 64 * 1024
ADMIN_GROUP_ENV = "AIDYC_PRINT_ADMIN_GROUP"
DEFAULT_ADMIN_GROUP = "lpadmin"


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
        self._uid: int | None = None
        try:
            raw = self.connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            _pid, uid, _gid = struct.unpack("3i", raw)
            self._uid = uid
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                user = f"uid:{uid}"
        except OSError:
            user = "desconocido"
        self._user = user
        return user

    def _require_admin(self) -> str:
        """Usuario de la petición si es administrador de impresoras (o root)."""
        user = self._peer_user()
        uid = getattr(self, "_uid", None)
        if uid == 0:
            return user
        group = os.environ.get(ADMIN_GROUP_ENV) or DEFAULT_ADMIN_GROUP
        try:
            entry = pwd.getpwuid(uid) if uid is not None else None
            gid = grp.getgrnam(group).gr_gid
        except KeyError:
            entry = None
        if entry is not None and gid in os.getgrouplist(entry.pw_name, entry.pw_gid):
            return user
        raise PrintError(
            "forbidden",
            f"Esta acción es de administración: el usuario debe estar en el grupo {group}.",
            status=403,
        )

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
        parts = [unquote(p) for p in url.path.split("/") if p]
        query = parse_qs(url.query)
        try:
            if parts[:2] != ["local", "v1"]:
                raise PrintError("not_found", "Ruta desconocida.", status=404)
            handler = self._dispatch(method, parts[2:])
            handler(query)
            if not getattr(self, "_body_consumed", False) and (self._content_length() or 0) > 0:
                # Cuerpo que la ruta no usa: no se puede reutilizar la conexión.
                self.close_connection = True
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
            ("GET", ("servers",)): self._servers,
            ("POST", ("servers",)): self._pair_start,
            ("POST", ("discover",)): self._discover,
            ("GET", ("shares",)): self._shares,
            ("GET", ("pairing",)): self._pairing,
            ("GET", ("devices",)): self._devices,
        }
        key = (method, tuple(rest))
        if key in routes:
            return routes[key]
        if len(rest) == 2 and rest[0] == "shares" and method in ("PUT", "DELETE"):
            return lambda q: self._share(rest[1], method == "PUT")
        if len(rest) == 2 and rest[0] == "servers" and method == "DELETE":
            return lambda q: self._forget(rest[1])
        if len(rest) == 3 and rest[0] == "servers" and rest[2] == "pair-check" and method == "POST":
            return lambda q: self._pair_check(rest[1])
        if len(rest) == 3 and rest[0] == "pairing" and method == "POST" and rest[2] in ("approve", "reject"):
            return lambda q: self._decide(rest[1], rest[2] == "approve")
        if len(rest) == 2 and rest[0] == "devices" and method == "DELETE":
            return lambda q: self._revoke(rest[1])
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

    def do_PUT(self) -> None:  # noqa: N802
        self._route("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._route("DELETE")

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
        self._body_consumed = True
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

    def _printers(self, query) -> None:
        engine = self.server.engine
        printers = engine.printers()
        payload: dict[str, Any] = {"printers": [p.to_dict() for p in printers]}
        if query.get("remote", ["0"])[0] in ("1", "true") and engine.network is not None:
            payload["remote"] = engine.network.remote_printers(refresh=True)
        self._send_json(200, payload)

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
        self._body_consumed = True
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

    # -- red -------------------------------------------------------------

    def _network(self):
        network = self.server.engine.network
        if network is None:
            raise PrintError("network_disabled", "La impresión en red no está activa.", status=503)
        return network

    def _servers(self, _query) -> None:
        self._send_json(200, {"servers": self._network().servers()})

    def _discover(self, _query) -> None:
        self._send_json(200, {"servers": self._network().discover()})

    def _pair_start(self, _query) -> None:
        user = self._require_admin()
        body = self._json_body()
        result = self._network().pair_start(str(body.get("address") or ""), by=user)
        self._send_json(202, result)

    def _pair_check(self, server_ref: str) -> None:
        self._require_admin()
        self._send_json(200, self._network().pair_check(server_ref))

    def _forget(self, server_ref: str) -> None:
        user = self._require_admin()
        self._network().forget(server_ref, by=user)
        self._send_json(200, {"ok": True})

    def _shares(self, _query) -> None:
        self._send_json(200, {"shares": self._network().shares()})

    def _share(self, queue: str, enable: bool) -> None:
        user = self._require_admin()
        network = self._network()
        shares = network.share(queue, by=user) if enable else network.unshare(queue, by=user)
        self._send_json(200, {"shares": shares, "lan": network.status()})

    def _pairing(self, _query) -> None:
        self._require_admin()
        self._send_json(200, {"requests": self._network().pair_requests()})

    def _decide(self, ref: str, approve: bool) -> None:
        user = self._require_admin()
        self._send_json(200, self._network().decide(ref, approve=approve, by=user))

    def _devices(self, _query) -> None:
        self._send_json(200, {"devices": self._network().devices()})

    def _revoke(self, device_id: str) -> None:
        user = self._require_admin()
        self._network().revoke(device_id, by=user)
        self._send_json(200, {"ok": True})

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

