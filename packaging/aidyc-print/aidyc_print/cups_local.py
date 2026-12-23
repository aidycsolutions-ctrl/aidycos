"""Acceso al CUPS local.

AidyC Print solo **lee** colas y **envía/cancela sus propios trabajos**. No
crea, borra ni reconfigura colas: eso sigue siendo del servicio de impresoras
del overlay de Jugoo (``servicios/impresoras/service.py``) y de
``scripts/apply-escpos-printer.py``, que no se tocan.

``CupsBackend`` es la interfaz; ``PycupsBackend`` habla con cupsd por
``python3-cups``; las pruebas usan un doble con la misma interfaz.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Protocol, Sequence

LOGGER = logging.getLogger(__name__)

# Bits de printer-type (cups/cups.h).
CUPS_PRINTER_REMOTE = 0x0002
CUPS_PRINTER_REJECTING = 0x80000
CUPS_PRINTER_DISCOVERED = 0x1000000

# job-state (RFC 8011).
JOB_PENDING = 3
JOB_HELD = 4
JOB_PROCESSING = 5
JOB_STOPPED = 6
JOB_CANCELED = 7
JOB_ABORTED = 8
JOB_COMPLETED = 9

_PRINTER_STATES = {3: "idle", 4: "processing", 5: "stopped"}

# Mismos criterios que el servicio de impresoras del overlay
# (_RECEIPT_NAME_RE / _OFFICE_PRINTER_RE), copiados para no depender de Jugoo.
_RECEIPT_NAME_RE = re.compile(
    r"epson|xprinter|star|bixolon|gprinter|rongta|hprt|"
    r"pos-?58|pos-?80|thermal|ticket|tm-t|3nstar|zjiang|sam4s|cashino|snbc|xp-?58|xp-?80",
    re.IGNORECASE,
)
_OFFICE_PRINTER_RE = re.compile(
    r"hewlett|smart[-_ %]?tank|\bhp\b|canon|brother|lexmark|xerox|kyocera|ricoh",
    re.IGNORECASE,
)
# Colas que pasan los bytes sin filtrar: lpadmin -m raw o el PPD «ESC/POS Raw»
# que crea AidyCOS cuando -m raw no está disponible.
_RAW_MODEL_RE = re.compile(r"^(?:local raw printer|esc/pos raw)$", re.IGNORECASE)
_WIDTH_80_RE = re.compile(r"80\s*mm|pos-?80|xp-?80|tm-t(?:20|82|88)", re.IGNORECASE)


@dataclass(frozen=True)
class CupsQueue:
    name: str
    info: str
    make_model: str
    device_uri: str
    printer_type: int
    state: int
    state_message: str
    state_reasons: tuple[str, ...]
    is_shared: bool
    is_default: bool

    @property
    def accepting(self) -> bool:
        return not (self.printer_type & CUPS_PRINTER_REJECTING)

    @property
    def discovered(self) -> bool:
        return bool(self.printer_type & (CUPS_PRINTER_DISCOVERED | CUPS_PRINTER_REMOTE))

    @property
    def is_raw(self) -> bool:
        return bool(_RAW_MODEL_RE.match(self.make_model.strip()))

    @property
    def state_name(self) -> str:
        return _PRINTER_STATES.get(self.state, "unknown")


@dataclass(frozen=True)
class CupsJobStatus:
    job_id: int
    state: int
    reasons: tuple[str, ...]
    printer_message: str


class CupsUnavailable(Exception):
    """cupsd no responde. Es reintentable.

    ``maybe_submitted`` dice si un envío pudo llegar a CUPS antes del fallo
    (conexión cortada a mitad). Si ni siquiera se pudo conectar, es False y
    seguro que no se creó ningún trabajo.
    """

    def __init__(self, message: str, *, maybe_submitted: bool = True) -> None:
        super().__init__(message)
        self.maybe_submitted = maybe_submitted


class CupsRejected(Exception):
    """CUPS rechazó el trabajo (cola inexistente, parada, formato). No siempre reintentable."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class CupsBackend(Protocol):
    def list_queues(self) -> list[CupsQueue]: ...

    def submit(
        self,
        queue: str,
        path: str,
        *,
        title: str,
        document_format: str | None,
        raw: bool,
        options: dict[str, str],
    ) -> int: ...

    def job_status(self, job_id: int) -> CupsJobStatus | None: ...

    def cancel(self, job_id: int) -> None: ...

    def find_jobs_by_title_prefix(self, prefix: str) -> list[int]: ...


def connection_kind(device_uri: str) -> str:
    """usb | network | remote-cups | local, según la URI del dispositivo."""
    uri = (device_uri or "").strip().lower()
    scheme = uri.split(":", 1)[0]
    if scheme in {"usb", "parallel", "serial", "hp", "hpfax"} and not uri.startswith("hp:/net/"):
        return "usb"
    if scheme in {"ipp", "ipps", "http", "https"}:
        host = uri.split("://", 1)[-1].split("/", 1)[0]
        if host.startswith(("localhost", "127.0.0.1", "[::1]")):
            # ipp-usb publica las impresoras USB en localhost:60000.
            return "usb"
        if "/printers/" in uri or "/classes/" in uri:
            return "remote-cups"
        return "network"
    if scheme == "dnssd":
        # dnssd://Nombre%20%40%20Equipo._ipp._tcp.local/cups?... es otra cola CUPS.
        return "remote-cups" if "/cups" in uri else "network"
    if scheme in {"socket", "lpd", "smb", "ipp14"} or uri.startswith("hp:/net/"):
        return "network"
    return "local"


def is_escpos_queue(queue: CupsQueue) -> bool:
    """Una cola raw de una térmica: recibe ESC/POS tal cual."""
    if not queue.is_raw:
        return False
    text = f"{queue.name} {queue.info} {queue.device_uri}"
    if _OFFICE_PRINTER_RE.search(text):
        return False
    return True


def guess_width_mm(queue: CupsQueue) -> int:
    text = f"{queue.name} {queue.info} {queue.make_model} {queue.device_uri}"
    return 80 if _WIDTH_80_RE.search(text) else 58


def is_receipt_printer(queue: CupsQueue) -> bool:
    text = f"{queue.name} {queue.info} {queue.make_model} {queue.device_uri}"
    return bool(_RECEIPT_NAME_RE.search(text)) and not _OFFICE_PRINTER_RE.search(text)


class PycupsBackend:
    """Implementación real con python3-cups (un único hilo a la vez)."""

    _PRINTER_ATTRS = [
        "printer-name",
        "printer-info",
        "printer-make-and-model",
        "device-uri",
        "printer-type",
        "printer-state",
        "printer-state-message",
        "printer-state-reasons",
        "printer-is-shared",
    ]

    def __init__(self) -> None:
        import cups  # python3-cups; importado aquí para que la biblioteca cliente no lo necesite

        self._cups = cups
        self._lock = threading.Lock()
        self._conn: Any = None

    def _connection(self) -> Any:
        if self._conn is None:
            try:
                self._conn = self._cups.Connection()
            except RuntimeError as error:
                # No se pudo conectar: nada pudo llegar a CUPS.
                raise CupsUnavailable(
                    f"CUPS no responde: {error}", maybe_submitted=False
                ) from error
        return self._conn

    def _call(self, fn_name: str, *args: Any, retry: bool = True, **kwargs: Any) -> Any:
        with self._lock:
            for attempt in (1, 2):
                conn = self._connection()
                try:
                    return getattr(conn, fn_name)(*args, **kwargs)
                except self._cups.IPPError:
                    raise
                except RuntimeError as error:
                    # Conexión rota (cupsd reiniciado). Las consultas se repiten
                    # una vez; un envío no, porque podría duplicar el trabajo.
                    self._conn = None
                    if attempt == 2 or not retry:
                        raise CupsUnavailable(f"CUPS no responde: {error}") from error
            raise CupsUnavailable("CUPS no responde")

    def list_queues(self) -> list[CupsQueue]:
        try:
            printers = self._call("getPrinters")
            default = self._call("getDefault")
        except self._cups.IPPError as error:
            raise CupsUnavailable(_ipp_message(error)) from error
        queues = []
        for name, attrs in sorted(printers.items(), key=lambda item: item[0].casefold()):
            reasons = attrs.get("printer-state-reasons") or []
            if isinstance(reasons, str):
                reasons = [reasons]
            queues.append(
                CupsQueue(
                    name=name,
                    info=str(attrs.get("printer-info") or name),
                    make_model=str(attrs.get("printer-make-and-model") or ""),
                    device_uri=str(attrs.get("device-uri") or ""),
                    printer_type=int(attrs.get("printer-type") or 0),
                    state=int(attrs.get("printer-state") or 0),
                    state_message=str(attrs.get("printer-state-message") or ""),
                    state_reasons=tuple(r for r in reasons if r and r != "none"),
                    is_shared=bool(attrs.get("printer-is-shared")),
                    is_default=(name == default),
                )
            )
        return queues

    def submit(
        self,
        queue: str,
        path: str,
        *,
        title: str,
        document_format: str | None,
        raw: bool,
        options: dict[str, str],
    ) -> int:
        opts = {str(k): str(v) for k, v in options.items()}
        if raw:
            opts["raw"] = "true"
        elif document_format:
            opts["document-format"] = document_format
        try:
            return int(self._call("printFile", queue, path, title, opts, retry=False))
        except self._cups.IPPError as error:
            status = error.args[0] if error.args else 0
            # 0x0502 service-unavailable, 0x0504 device-error, 0x0505 temporary-error,
            # 0x0506 not-accepting-jobs, 0x0507 busy: se reintenta. 0x0406 not-found
            # (cola borrada) o 0x040A formato no soportado: definitivo.
            retryable = status in (0x0502, 0x0504, 0x0505, 0x0506, 0x0507)
            raise CupsRejected(_ipp_message(error), retryable=retryable) from error

    def job_status(self, job_id: int) -> CupsJobStatus | None:
        try:
            attrs = self._call(
                "getJobAttributes",
                job_id,
                requested_attributes=["job-state", "job-state-reasons", "job-printer-state-message"],
            )
        except self._cups.IPPError as error:
            status = error.args[0] if error.args else 0
            if status == 0x0406:  # not-found: ya purgado del historial
                return None
            raise CupsUnavailable(_ipp_message(error)) from error
        reasons = attrs.get("job-state-reasons") or []
        if isinstance(reasons, str):
            reasons = [reasons]
        return CupsJobStatus(
            job_id=job_id,
            state=int(attrs.get("job-state") or 0),
            reasons=tuple(r for r in reasons if r and r != "none"),
            printer_message=str(attrs.get("job-printer-state-message") or ""),
        )

    def cancel(self, job_id: int) -> None:
        try:
            self._call("cancelJob", job_id)
        except self._cups.IPPError as error:
            status = error.args[0] if error.args else 0
            if status == 0x0406:
                return
            raise CupsRejected(_ipp_message(error), retryable=False) from error

    def find_jobs_by_title_prefix(self, prefix: str) -> list[int]:
        try:
            jobs = self._call(
                "getJobs",
                which_jobs="all",
                my_jobs=True,
                requested_attributes=["job-id", "job-name"],
            )
        except self._cups.IPPError as error:
            raise CupsUnavailable(_ipp_message(error)) from error
        return sorted(
            int(job_id)
            for job_id, attrs in jobs.items()
            if str(attrs.get("job-name") or "").startswith(prefix)
        )


def _ipp_message(error: Exception) -> str:
    args: Sequence[Any] = getattr(error, "args", ())
    if len(args) >= 2 and args[1]:
        return str(args[1])
    return str(error) or "error de CUPS"
