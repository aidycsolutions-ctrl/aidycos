"""Impresión entre equipos: comparticiones, emparejamiento, equipos
autorizados, servidores conocidos y ciclo de vida del servidor LAN.

Lado servidor (el equipo que tiene la impresora):
    compartir una cola → escucha en la LAN (HTTPS) y se anuncia por mDNS;
    aprueba equipos con un código de 6 cifras; cada equipo recibe su token.
Lado cliente (el equipo que imprime en otro):
    busca o añade a mano el servidor, se empareja y guarda token y huella TLS.

El servidor LAN solo existe mientras hay al menos una cola compartida.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import ssl
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import security
from .config import Config
from .discovery import AvahiBrowser, AvahiPublisher
from .lan_client import LanClient, RemoteError, RemoteUnavailable, parse_address
from .models import PrintError

if TYPE_CHECKING:
    from .engine import PrintEngine
    from .lan_server import LanServer

LOGGER = logging.getLogger(__name__)

PAIR_REQUEST_TTL_S = 600
MAX_OPEN_REQUESTS = 20
MAX_NAME = 64
SEEN_WRITE_EVERY_S = 60.0
REDISCOVER_EVERY_S = 60.0
PRINTERS_TIMEOUT_S = 3.0

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")


class Network:
    def __init__(
        self,
        config: Config,
        store,
        state_dir: Path,
        *,
        clock=time.time,
        browser: AvahiBrowser | None = None,
        publisher: AvahiPublisher | None = None,
        client_factory: Callable[..., LanClient] = LanClient,
    ) -> None:
        self.config = config
        self.store = store
        self.tls_dir = state_dir / "tls"
        self._clock = clock
        self.browser = browser or AvahiBrowser()
        self.publisher = publisher or AvahiPublisher()
        self.client_factory = client_factory
        self.engine: PrintEngine | None = None
        self._server: LanServer | None = None
        self._lock = threading.RLock()
        self._cert_sha256: str | None = None
        self._seen_written: dict[str, float] = {}
        self._last_rediscover = 0.0

    def attach(self, engine: "PrintEngine") -> None:
        self.engine = engine
        engine.network = self

    # -- ciclo de vida -------------------------------------------------

    def start(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Arranca o para el servidor LAN según haya colas compartidas."""
        with self._lock:
            wanted = self.config.lan_enabled and bool(self.store.list_shares())
            if wanted and self._server is None:
                try:
                    self._start_server()
                except (OSError, RuntimeError, ssl.SSLError) as error:
                    LOGGER.error("no se pudo abrir el servidor LAN: %s", error)
                    raise PrintError(
                        "lan_unavailable",
                        f"No se pudo escuchar en la red (puerto {self.config.lan_port}): {error}",
                        status=503,
                    ) from error
            elif not wanted and self._server is not None:
                self._stop_server()
            if self._server is not None and self.config.lan_announce:
                self.publisher.start(self.config.display_name, self.port or 0, self.config.server_id)

    def stop(self) -> None:
        with self._lock:
            self._stop_server()

    def _start_server(self) -> None:
        from .lan_server import LanServer

        cert, key = security.ensure_certificate(self.tls_dir)
        self._cert_sha256 = security.cert_fingerprint(cert)
        context = security.server_context(cert, key)
        try:
            server = LanServer((self.config.lan_bind, self.config.lan_port), self, context)
        except OSError:
            if self.config.lan_bind:
                raise
            # Equipo sin IPv6: solo IPv4.
            server = LanServer(("0.0.0.0", self.config.lan_port), self, context)
        server.serve_in_thread()
        self._server = server
        LOGGER.info(
            "escuchando en la LAN: puerto %d, certificado %s", server.server_port, self._cert_sha256
        )

    def _stop_server(self) -> None:
        self.publisher.stop()
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
            LOGGER.info("servidor LAN detenido (no hay impresoras compartidas)")

    @property
    def listening(self) -> bool:
        return self._server is not None

    @property
    def port(self) -> int | None:
        return self._server.server_port if self._server is not None else None

    def cert_sha256(self) -> str | None:
        if self._cert_sha256 is None:
            cert = self.tls_dir / security.CERT_NAME
            if cert.is_file():
                self._cert_sha256 = security.cert_fingerprint(cert)
        return self._cert_sha256

    def status(self) -> dict[str, Any]:
        devices = [d for d in self.store.list_devices() if not d["revoked_at"]]
        return {
            "enabled": self.config.lan_enabled,
            "listening": self.listening,
            "port": self.port,
            "cert_sha256": self.cert_sha256(),
            "announced": self.publisher.alive(),
            "shares": [s["queue"] for s in self.store.list_shares()],
            "devices": len(devices),
            "pending_requests": len(self.store.list_pair_requests(statuses=("pending",))),
            "servers": sum(1 for s in self.store.list_servers() if s["token"]),
        }

    # -- comparticiones (administración) -------------------------------

    def shares(self) -> list[dict[str, Any]]:
        engine = self.require_engine()
        known: dict[str, Any] = {}
        try:
            known = {p.queue: p for p in engine.printers()}
        except PrintError:
            pass
        result = []
        for share in self.store.list_shares():
            info = known.get(share["queue"])
            result.append(
                {
                    "queue": share["queue"],
                    "created_at": share["created_at"],
                    "created_by": share["created_by"],
                    "exists": info is not None if known else None,
                    "connection": info.connection if info else None,
                    "cups_shared": info.cups_shared if info else None,
                }
            )
        return result

    def share(self, queue: str, *, by: str) -> list[dict[str, Any]]:
        info = self.require_engine().resolve_printer(queue)
        if info.connection == "remote-cups" or info.discovered:
            raise PrintError(
                "not_shareable",
                f"«{info.queue}» es una impresora de otro equipo; compártela desde el equipo "
                "que la tiene conectada.",
                status=422,
            )
        if self.store.add_share(info.queue, by):
            LOGGER.info("«%s» compartida en la LAN por %s", info.queue, by)
        self.refresh()
        return self.shares()

    def unshare(self, queue: str, *, by: str) -> list[dict[str, Any]]:
        name = str(queue or "").strip()
        if not self.store.remove_share(name):
            raise PrintError("not_shared", f"«{name}» no estaba compartida.", status=404)
        LOGGER.info("«%s» deja de compartirse (por %s)", name, by)
        self.refresh()
        return self.shares()

    def shared_printer(self, queue: str):
        """La cola, si está compartida y existe. Si no, 404 sin decir si existe."""
        name = str(queue or "").strip()
        prefix, sep, rest = name.rpartition("/")
        if sep and prefix == self.config.server_id:
            name = rest
        if not name or not self.store.is_shared(name):
            raise PrintError(
                "printer_not_shared", f"«{name}» no está compartida con este equipo.", status=404
            )
        return self.require_engine().resolve_printer(name)

    def shared_printers(self) -> list[Any]:
        shared = {s["queue"] for s in self.store.list_shares()}
        return [p for p in self.require_engine().printers() if p.queue in shared]

    # -- emparejamiento: lado servidor -------------------------------------

    def pair_begin(self, device_id: str, name: str, commitment: str, *, address: str) -> dict[str, Any]:
        device_id = _uuid(device_id, "device_id")
        if device_id == self.config.server_id:
            raise PrintError("invalid_device", "Un equipo no se empareja consigo mismo.", status=422)
        clean_name = _name(name)
        if not _HEX64.match(str(commitment or "")):
            raise PrintError("invalid_commitment", "commitment no válido.", status=422)
        now = self._clock()
        self.store.expire_pair_requests(now)
        open_requests = self.store.list_pair_requests(statuses=("waiting", "pending"))
        if len(open_requests) >= MAX_OPEN_REQUESTS:
            raise PrintError(
                "too_many_requests", "Hay demasiadas solicitudes sin resolver.", status=429, retryable=True
            )
        request_id = str(uuid.uuid4())
        server_nonce = security.new_nonce()
        self.store.create_pair_request(
            {
                "request_id": request_id,
                "device_id": device_id,
                "name": clean_name,
                "address": address,
                "commitment": commitment,
                "server_nonce": server_nonce,
                "status": "waiting",
                "created_at": now,
                "expires_at": now + PAIR_REQUEST_TTL_S,
            }
        )
        return {
            "request_id": request_id,
            "server_nonce": server_nonce,
            "server_id": self.config.server_id,
            "name": self.config.display_name,
            "expires_in": PAIR_REQUEST_TTL_S,
        }

    def pair_confirm(self, request_id: str, client_nonce: str) -> dict[str, Any]:
        request = self._open_request(request_id)
        if request["status"] != "waiting":
            raise PrintError("invalid_state", "Esa solicitud ya se confirmó.", status=409)
        nonce = str(client_nonce or "")
        if not _HEX32.match(nonce) or not security.commitment_matches(request["commitment"], nonce):
            self.store.update_pair_request(request["request_id"], status="rejected", decided_by="(compromiso inválido)")
            raise PrintError("pairing_rejected", "El emparejamiento no es válido.", status=403)
        fingerprint = self.cert_sha256()
        if fingerprint is None:
            raise PrintError("not_listening", "Este equipo no tiene certificado.", status=503, retryable=True)
        code = security.pairing_code(fingerprint, request["server_nonce"], nonce)
        self.store.update_pair_request(request["request_id"], client_nonce=nonce, code=code, status="pending")
        LOGGER.warning(
            "«%s» (%s) pide imprimir aquí desde %s. Código %s. Aprobar: aidyc-print approve %s",
            request["name"], request["device_id"], request["address"], code, code,
        )
        return {"status": "pending"}

    def pair_token(self, request_id: str, client_nonce: str) -> tuple[int, dict[str, Any]]:
        request = self.store.get_pair_request(str(request_id or ""))
        if request is None:
            raise PrintError("pairing_not_found", "No existe esa solicitud.", status=404)
        stored = request["client_nonce"] or ""
        if not stored or not hmac.compare_digest(stored, str(client_nonce or "")):
            raise PrintError("pairing_rejected", "El emparejamiento no es válido.", status=403)
        if request["status"] in ("waiting", "pending") and request["expires_at"] <= self._clock():
            self.store.expire_pair_requests(self._clock())
            request = self.store.get_pair_request(request["request_id"]) or request
        status = request["status"]
        if status == "pending":
            return 202, {"status": "pending"}
        if status == "rejected":
            raise PrintError("pairing_rejected", "El otro equipo rechazó la solicitud.", status=403)
        if status == "approved" and request["token"]:
            return 200, {
                "status": "approved",
                "token": request["token"],
                "server_id": self.config.server_id,
                "name": self.config.display_name,
            }
        raise PrintError("pairing_expired", "La solicitud venció; vuelve a emparejar.", status=410)

    def _open_request(self, request_id: str) -> dict[str, Any]:
        self.store.expire_pair_requests(self._clock())
        request = self.store.get_pair_request(str(request_id or ""))
        if request is None:
            raise PrintError("pairing_not_found", "No existe esa solicitud.", status=404)
        if request["status"] == "expired":
            raise PrintError("pairing_expired", "La solicitud venció; vuelve a emparejar.", status=410)
        return request

    # -- emparejamiento: administración en el servidor ----------------------

    def pair_requests(self) -> list[dict[str, Any]]:
        self.store.expire_pair_requests(self._clock())
        return [
            {
                "request_id": r["request_id"],
                "device_id": r["device_id"],
                "name": r["name"],
                "address": r["address"],
                "code": r["code"],
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
            }
            for r in self.store.list_pair_requests(statuses=("pending",))
        ]

    def decide(self, ref: str, *, approve: bool, by: str) -> dict[str, Any]:
        request = self._find_pending(ref)
        if approve:
            token = security.new_token()
            self.store.save_device(
                request["device_id"],
                request["name"],
                security.token_hash(token),
                approved_by=by,
                address=request["address"],
            )
            self.store.update_pair_request(request["request_id"], status="approved", token=token, decided_by=by)
            LOGGER.info("«%s» (%s) autorizado por %s", request["name"], request["device_id"], by)
        else:
            self.store.update_pair_request(request["request_id"], status="rejected", decided_by=by)
            LOGGER.info("solicitud de «%s» rechazada por %s", request["name"], by)
        return {
            "request_id": request["request_id"],
            "device_id": request["device_id"],
            "name": request["name"],
            "status": "approved" if approve else "rejected",
        }

    def _find_pending(self, ref: str) -> dict[str, Any]:
        text = str(ref or "").strip()
        matches = [r for r in self.pair_requests() if text in (r["request_id"], r["code"])]
        if not matches:
            raise PrintError("pairing_not_found", "No hay ninguna solicitud pendiente con ese código.", status=404)
        if len(matches) > 1:
            raise PrintError("ambiguous", "Hay varias solicitudes con ese código; usa su identificador.", status=409)
        return matches[0]

    # -- equipos autorizados ------------------------------------------------

    def authenticate(self, authorization: str | None, *, address: str) -> dict[str, Any]:
        scheme, _, token = str(authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise PrintError("unauthorized", "Falta el token de este equipo.", status=401)
        device = self.store.device_by_token(security.token_hash(token.strip()))
        if device is None:
            raise PrintError(
                "unauthorized", "Este equipo no está autorizado (o se revocó su acceso).", status=401
            )
        now = self._clock()
        last = self._seen_written.get(device["device_id"])
        if last is None:
            # Primer uso del token: ya no hace falta guardarlo en claro.
            self.store.forget_token_of(device["device_id"])
        if last is None or now - last >= SEEN_WRITE_EVERY_S:
            self.store.touch_device(device["device_id"], address)
            self._seen_written[device["device_id"]] = now
        return device

    def devices(self) -> list[dict[str, Any]]:
        return self.store.list_devices()

    def revoke(self, device_id: str, *, by: str) -> None:
        if not self.store.revoke_device(str(device_id or "").strip()):
            raise PrintError("device_not_found", "No hay ningún equipo activo con ese identificador.", status=404)
        self._seen_written.pop(device_id, None)
        LOGGER.info("acceso de %s revocado por %s", device_id, by)

    # -- lado cliente: servidores conocidos --------------------------------

    def servers(self) -> list[dict[str, Any]]:
        return [_public_server(s) for s in self.store.list_servers()]

    def discover(self) -> list[dict[str, Any]]:
        try:
            found = self.browser.browse(own_server_id=self.config.server_id)
        except (RuntimeError, OSError) as error:
            raise PrintError("discovery_unavailable", str(error), status=503) from error
        now = self._clock()
        for item in found:
            self.store.upsert_server(
                item.server_id, name=item.name, host=item.address, port=item.port, discovered_at=now
            )
        self._last_rediscover = now
        return self.servers()

    def pair_start(self, address: str, *, by: str) -> dict[str, Any]:
        try:
            host, port = parse_address(address, self.config.lan_port)
        except ValueError as error:
            raise PrintError("invalid_address", f"Dirección no válida: {error}.", status=422) from error
        probe = self.client_factory(host, port)
        health = self._remote(probe.health)
        server_id = _uuid(health.get("server_id"), "server_id")
        if server_id == self.config.server_id:
            raise PrintError("invalid_address", "Esa dirección es este mismo equipo.", status=422)
        fingerprint = probe.seen_cert_sha256
        if not fingerprint:
            raise PrintError("server_unreachable", "No se pudo leer el certificado del otro equipo.", status=502)
        # A partir de aquí, la misma huella en todas las peticiones.
        pinned = self.client_factory(host, port, cert_sha256=fingerprint)
        nonce = security.new_nonce()
        begin = self._remote(lambda: pinned.pair_begin(self.config.server_id, self.config.display_name, security.commitment(nonce)))
        request_id = str(begin.get("request_id") or "")
        server_nonce = str(begin.get("server_nonce") or "")
        if not request_id or not _HEX32.match(server_nonce):
            raise PrintError("bad_response", "El otro equipo respondió algo inesperado.", status=502)
        self._remote(lambda: pinned.pair_confirm(request_id, nonce))
        code = security.pairing_code(fingerprint, server_nonce, nonce)
        name = _name(health.get("name") or begin.get("name") or host)
        self.store.upsert_server(
            server_id,
            name=name,
            host=host,
            port=port,
            cert_sha256=fingerprint,
            token=None,
            paired_at=None,
            pending_request_id=request_id,
            pending_nonce=nonce,
            pending_code=code,
            last_seen_at=self._clock(),
        )
        LOGGER.info("emparejamiento pedido a «%s» (%s) por %s; código %s", name, server_id, by, code)
        return {"server_id": server_id, "name": name, "code": code, "status": "pending"}

    def pair_check(self, ref: str) -> dict[str, Any]:
        server = self._server_row(ref, require_paired=False)
        if server["token"] and not server["pending_request_id"]:
            return {"server_id": server["server_id"], "name": server["name"], "status": "paired"}
        if not server["pending_request_id"]:
            raise PrintError("no_pending_pairing", "No hay un emparejamiento en curso con ese equipo.", status=409)
        client = self.client_factory(server["host"], server["port"], cert_sha256=server["cert_sha256"])
        try:
            status, data = client.pair_token(server["pending_request_id"], server["pending_nonce"])
        except RemoteUnavailable as error:
            raise PrintError("server_unreachable", error.message, status=502, retryable=True) from error
        except RemoteError as error:
            if error.status in (403, 404, 410):
                self.store.upsert_server(
                    server["server_id"], pending_request_id=None, pending_nonce=None, pending_code=None
                )
                state = "rejected" if error.status == 403 else "expired"
                return {"server_id": server["server_id"], "name": server["name"], "status": state, "message": error.message}
            raise PrintError(error.code, error.message, status=502) from error
        result = {"server_id": server["server_id"], "name": server["name"], "status": "pending"}
        if status == 200 and data.get("token"):
            self.store.upsert_server(
                server["server_id"],
                token=str(data["token"]),
                paired_at=self._clock(),
                pending_request_id=None,
                pending_nonce=None,
                pending_code=None,
            )
            LOGGER.info("emparejado con «%s» (%s)", server["name"], server["server_id"])
            self._refresh_printers(self.store.get_server(server["server_id"]))
            result["status"] = "paired"
        else:
            result["code"] = server["pending_code"]
        return result

    def forget(self, ref: str, *, by: str) -> None:
        server = self._server_row(ref, require_paired=False)
        self.store.delete_server(server["server_id"])
        LOGGER.info("«%s» (%s) olvidado por %s", server["name"], server["server_id"], by)

    def resolve_server(self, ref: str) -> dict[str, Any]:
        return self._server_row(ref, require_paired=True)

    def _server_row(self, ref: str, *, require_paired: bool) -> dict[str, Any]:
        text = str(ref or "").strip()
        server = self.store.get_server(text)
        if server is None:
            folded = text.casefold()
            matches = [s for s in self.store.list_servers() if s["name"].casefold() == folded]
            if require_paired:
                paired = [s for s in matches if s["token"]]
                matches = paired or matches
            if len(matches) > 1:
                raise PrintError("ambiguous", f"Hay varios equipos llamados «{text}»; usa su identificador.", status=409)
            server = matches[0] if matches else None
        if server is None:
            raise PrintError("server_not_found", f"No se conoce ningún equipo «{text}».", status=404)
        if require_paired and not server["token"]:
            raise PrintError(
                "server_not_paired",
                f"Este equipo no está emparejado con «{server['name']}»: aidyc-print pair {server['host']}",
                status=403,
            )
        return server

    def client_for(self, server: dict[str, Any], *, timeout: float | None = None) -> LanClient:
        kwargs: dict[str, Any] = {"cert_sha256": server["cert_sha256"], "token": server["token"]}
        if timeout is not None:
            kwargs["timeout"] = timeout
        return self.client_factory(server["host"], server["port"], **kwargs)

    def remote_printers(self, *, refresh: bool = True) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for server in self.store.list_servers():
            if not server["token"]:
                continue
            reachable = None
            if refresh:
                reachable = self._refresh_printers(server)
                server = self.store.get_server(server["server_id"]) or server
            for printer in _cached_printers(server):
                result.append(
                    {
                        **printer,
                        "printer_id": f"{server['server_id']}/{printer.get('queue', '')}",
                        "server": {"server_id": server["server_id"], "name": server["name"]},
                        "reachable": reachable,
                    }
                )
        return result

    def cached_printer(self, server_id: str, queue: str) -> dict[str, Any] | None:
        server = self.store.get_server(server_id)
        if server is None:
            return None
        for printer in _cached_printers(server):
            if printer.get("queue") == queue:
                return printer
        return None

    def note_unreachable(self, server: dict[str, Any]) -> None:
        """El equipo no responde: quizá cambió de IP (DHCP). Se busca de nuevo, como mucho cada minuto."""
        now = self._clock()
        if now - self._last_rediscover < REDISCOVER_EVERY_S:
            return
        self._last_rediscover = now
        try:
            self.discover()
        except PrintError:
            pass

    def _refresh_printers(self, server: dict[str, Any] | None) -> bool:
        if server is None or not server["token"]:
            return False
        try:
            printers = self.client_for(server, timeout=PRINTERS_TIMEOUT_S).printers()
        except RemoteError:
            return False
        self.store.upsert_server(
            server["server_id"],
            printers_json=json.dumps(printers, ensure_ascii=False),
            last_seen_at=self._clock(),
        )
        return True

    # -- utilidades ----------------------------------------------------

    def require_engine(self) -> "PrintEngine":
        if self.engine is None:
            raise RuntimeError("Network sin motor")
        return self.engine

    @staticmethod
    def _remote(call: Callable[[], Any]) -> Any:
        try:
            return call()
        except RemoteUnavailable as error:
            raise PrintError("server_unreachable", error.message, status=502, retryable=True) from error
        except RemoteError as error:
            raise PrintError(error.code, error.message, status=502) from error


def _cached_printers(server: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        data = json.loads(server.get("printers_json") or "[]")
    except ValueError:
        return []
    return [p for p in data if isinstance(p, dict)]


def _public_server(server: dict[str, Any]) -> dict[str, Any]:
    return {
        "server_id": server["server_id"],
        "name": server["name"],
        "host": server["host"],
        "port": server["port"],
        "paired": bool(server["token"]),
        "paired_at": server["paired_at"],
        "pending_code": server["pending_code"],
        "cert_sha256": server["cert_sha256"],
        "discovered_at": server["discovered_at"],
        "last_seen_at": server["last_seen_at"],
        "printers": [p.get("queue") for p in _cached_printers(server)],
    }


def _uuid(value: Any, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as error:
        raise PrintError("invalid_id", f"{label} debe ser un UUID.", status=422) from error


def _name(value: Any) -> str:
    text = " ".join(str(value or "").split())[:MAX_NAME]
    if not text or any(ord(ch) < 32 for ch in text):
        raise PrintError("invalid_name", "Nombre de equipo no válido.", status=422)
    return text
