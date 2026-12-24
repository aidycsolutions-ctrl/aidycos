"""Estados, categorías y datos de un trabajo de AidyC Print.

Las transiciones válidas viven aquí y solo aquí: el almacén las comprueba antes
de escribir, así ningún módulo puede saltarse un estado.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class JobState(str, Enum):
    PENDIENTE = "PENDIENTE"      # en el cliente, sin entregar al equipo que imprime
    ENVIANDO = "ENVIANDO"        # transferencia hacia otro equipo en curso
    RECIBIDO = "RECIBIDO"        # el servicio que imprime lo tiene en disco
    EN_COLA = "EN_COLA"          # CUPS lo aceptó y le dio un id
    IMPRIMIENDO = "IMPRIMIENDO"  # CUPS lo está procesando
    COMPLETADO = "COMPLETADO"    # CUPS terminó de enviarlo a la impresora (no prueba papel)
    ERROR = "ERROR"
    CANCELADO = "CANCELADO"
    EXPIRADO = "EXPIRADO"        # venció antes de llegar a CUPS; se conserva y se puede reenviar


TERMINAL_STATES = frozenset(
    {JobState.COMPLETADO, JobState.CANCELADO, JobState.EXPIRADO}
)
# ERROR es terminal salvo que sea reintentable (columna retryable).
AT_CUPS_STATES = frozenset({JobState.EN_COLA, JobState.IMPRIMIENDO})
BEFORE_CUPS_STATES = frozenset({JobState.PENDIENTE, JobState.ENVIANDO, JobState.RECIBIDO})
RESENDABLE_STATES = frozenset({JobState.EXPIRADO, JobState.ERROR, JobState.CANCELADO})

_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.PENDIENTE: frozenset(
        {JobState.ENVIANDO, JobState.ERROR, JobState.CANCELADO, JobState.EXPIRADO}
    ),
    JobState.ENVIANDO: frozenset(
        {JobState.PENDIENTE, JobState.RECIBIDO, JobState.ERROR, JobState.CANCELADO}
    ),
    JobState.RECIBIDO: frozenset(
        {
            JobState.EN_COLA,
            JobState.IMPRIMIENDO,
            JobState.COMPLETADO,
            JobState.ERROR,
            JobState.CANCELADO,
            JobState.EXPIRADO,
        }
    ),
    JobState.EN_COLA: frozenset(
        {JobState.IMPRIMIENDO, JobState.COMPLETADO, JobState.ERROR, JobState.CANCELADO}
    ),
    JobState.IMPRIMIENDO: frozenset(
        {JobState.EN_COLA, JobState.COMPLETADO, JobState.ERROR, JobState.CANCELADO}
    ),
    # Solo un ERROR reintentable puede salir; el almacén lo comprueba.
    JobState.ERROR: frozenset(
        {JobState.PENDIENTE, JobState.RECIBIDO, JobState.CANCELADO, JobState.EXPIRADO}
    ),
    JobState.COMPLETADO: frozenset(),
    JobState.CANCELADO: frozenset(),
    JobState.EXPIRADO: frozenset(),
}


def can_transition(current: JobState, target: JobState) -> bool:
    return target in _TRANSITIONS[current]


class Category(str, Enum):
    TICKET = "ticket"
    COMANDA = "comanda"
    FACTURA = "factura"
    DOCUMENTO = "documento"


DEFAULT_EXPIRY_S: dict[Category, int] = {
    Category.TICKET: 2 * 3600,
    Category.COMANDA: 2 * 3600,
    Category.FACTURA: 24 * 3600,
    Category.DOCUMENTO: 24 * 3600,
}


class Direction(str, Enum):
    LOCAL = "local"  # impreso en este equipo, pedido desde este equipo
    OUT = "out"      # sale hacia otro equipo
    IN = "in"        # llegó de otro equipo


# Formatos que AidyC Print sabe tratar. Lo demás se rechaza con un mensaje claro.
FORMAT_PDF = "application/pdf"
FORMAT_POSTSCRIPT = "application/postscript"
FORMAT_TEXT = "text/plain"
FORMAT_ESCPOS = "application/vnd.aidyc.escpos"
FORMAT_RAW = "application/vnd.cups-raw"
FORMAT_PNG = "image/png"
FORMAT_JPEG = "image/jpeg"
FORMAT_OCTET = "application/octet-stream"  # CUPS decide el tipo (auto-typing)

KNOWN_FORMATS = frozenset(
    {
        FORMAT_PDF,
        FORMAT_POSTSCRIPT,
        FORMAT_TEXT,
        FORMAT_ESCPOS,
        FORMAT_RAW,
        FORMAT_PNG,
        FORMAT_JPEG,
        FORMAT_OCTET,
    }
)


@dataclass(frozen=True)
class Job:
    job_id: str
    direction: Direction
    origin_id: str
    origin_name: str
    origin_user: str
    printer_id: str
    queue: str
    format: str
    category: Category
    title: str
    idempotency_key: str | None
    sha256: str
    size: int
    options: dict[str, Any]
    state: JobState
    retryable: bool
    attempts: int
    error_code: str | None
    error_message: str | None
    cups_job_id: int | None
    printer_message: str | None
    created_at: float
    updated_at: float
    expires_at: float
    finished_at: float | None
    resent_from: str | None
    spool_available: bool
    delivered_at: float | None = None  # entregado al equipo que imprime (solo «out»)
    next_attempt_at: float | None = None  # próximo reintento, si está esperando

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "direction": self.direction.value,
            "origin": {
                "id": self.origin_id,
                "name": self.origin_name,
                "user": self.origin_user,
            },
            "printer_id": self.printer_id,
            "queue": self.queue,
            "format": self.format,
            "category": self.category.value,
            "title": self.title,
            "idempotency_key": self.idempotency_key,
            "sha256": self.sha256,
            "size": self.size,
            "options": {k: v for k, v in self.options.items() if not k.startswith("_")},
            "state": self.state.value,
            "retryable": self.retryable,
            "attempts": self.attempts,
            "error": (
                {"code": self.error_code, "message": self.error_message}
                if self.error_code
                else None
            ),
            "cups_job_id": self.cups_job_id,
            "printer_message": self.printer_message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "finished_at": self.finished_at,
            "resent_from": self.resent_from,
            "delivered_at": self.delivered_at,
            "next_attempt_at": self.next_attempt_at,
            "can_resend": self.state in RESENDABLE_STATES and self.spool_available,
        }


@dataclass(frozen=True)
class JobEvent:
    job_id: str
    at: float
    from_state: JobState | None
    to_state: JobState
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "from": self.from_state.value if self.from_state else None,
            "to": self.to_state.value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class PrinterInfo:
    """Una cola CUPS de este equipo, tal como la ve AidyC Print."""

    printer_id: str
    queue: str
    description: str
    make_model: str
    device_uri: str
    connection: str  # usb | network | remote-cups | local
    escpos: bool
    width_mm: int | None
    state: str  # idle | processing | stopped
    state_message: str
    state_reasons: tuple[str, ...]
    accepting: bool
    cups_shared: bool
    is_system_default: bool
    discovered: bool  # cola temporal/automática (cups-browsed, dnssd implícito)
    formats: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "printer_id": self.printer_id,
            "queue": self.queue,
            "description": self.description,
            "make_model": self.make_model,
            "device_uri": self.device_uri,
            "connection": self.connection,
            "escpos": (
                {"width_mm": self.width_mm} if self.escpos else None
            ),
            "state": self.state,
            "state_message": self.state_message,
            "state_reasons": list(self.state_reasons),
            "accepting": self.accepting,
            "cups_shared": self.cups_shared,
            "is_system_default": self.is_system_default,
            "discovered": self.discovered,
            "formats": list(self.formats),
        }


class PrintError(Exception):
    """Error con código estable para la API (se traduce a un código HTTP)."""

    def __init__(self, code: str, message: str, *, status: int = 400, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
            }
        }
