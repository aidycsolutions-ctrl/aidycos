"""Dobles de prueba para AidyC Print: CUPS simulado y reloj controlable."""

from __future__ import annotations

import logging
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "packaging" / "aidyc-print"
if str(PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGE_DIR))

from aidyc_print.config import Config  # noqa: E402
from aidyc_print.cups_local import (  # noqa: E402
    JOB_PENDING,
    CupsJobStatus,
    CupsQueue,
    CupsRejected,
    CupsUnavailable,
)
from aidyc_print.engine import PrintEngine  # noqa: E402
from aidyc_print.store import Store  # noqa: E402

SERVER_ID = "11111111-2222-3333-4444-555555555555"

# Los avisos del servicio van a journald; en las pruebas, silencio.
_log = logging.getLogger("aidyc_print")
_log.addHandler(logging.NullHandler())
_log.propagate = False


def queue(
    name: str,
    *,
    make_model: str = "Printer - IPP Everywhere",
    uri: str = "ipp://impresora.local:631/ipp/print",
    shared: bool = False,
    printer_type: int = 0,
    default: bool = False,
    state: int = 3,
    info: str | None = None,
) -> CupsQueue:
    return CupsQueue(
        name=name,
        info=info or name,
        make_model=make_model,
        device_uri=uri,
        printer_type=printer_type,
        state=state,
        state_message="",
        state_reasons=(),
        is_shared=shared,
        is_default=default,
    )


def default_queues() -> list[CupsQueue]:
    """Lo que hay en un PC de caja AidyCOS típico."""
    return [
        queue("HP_Smart_Tank_WiFi", uri="ipp://HP644ED794640E.local:631/ipp/print", default=True),
        queue(
            "Tickets",
            make_model="Local Raw Printer",
            uri="usb://YICHIP3121/POS-58%20Printer?serial=B120300001",
        ),
        queue(
            "Xprinter_XP58",
            make_model="J-speed XP-58",
            uri="usb://YICHIP3121/POS-58%20Printer?serial=B120300001",
            shared=True,
        ),
    ]


@dataclass
class FakeJob:
    queue: str
    data: bytes
    title: str
    document_format: str | None
    raw: bool
    options: dict[str, str]
    state: int = JOB_PENDING
    printer_message: str = ""
    reasons: tuple[str, ...] = ()


@dataclass
class FakeCups:
    queues: list[CupsQueue] = field(default_factory=default_queues)
    jobs: dict[int, FakeJob] = field(default_factory=dict)
    next_id: int = 100
    unavailable: bool = False
    # Errores a lanzar en los próximos submit, en orden.
    submit_errors: list[Exception] = field(default_factory=list)
    # Acepta el trabajo y luego «se pierde la respuesta» (CupsUnavailable).
    lose_response_once: bool = False
    purged: set[int] = field(default_factory=set)
    submit_calls: int = 0

    def _check(self) -> None:
        if self.unavailable:
            # Conexión rechazada: nada llega a CUPS.
            raise CupsUnavailable("CUPS no responde (simulado)", maybe_submitted=False)

    def list_queues(self) -> list[CupsQueue]:
        self._check()
        return list(self.queues)

    def submit(self, queue_name, path, *, title, document_format, raw, options) -> int:
        self.submit_calls += 1
        self._check()
        if self.submit_errors:
            raise self.submit_errors.pop(0)
        if queue_name not in {q.name for q in self.queues}:
            raise CupsRejected(f"La impresora {queue_name} no existe", retryable=False)
        job_id = self.next_id
        self.next_id += 1
        self.jobs[job_id] = FakeJob(
            queue=queue_name,
            data=Path(path).read_bytes(),
            title=title,
            document_format=document_format,
            raw=raw,
            options=dict(options),
        )
        if self.lose_response_once:
            self.lose_response_once = False
            raise CupsUnavailable("se cortó la conexión con CUPS (simulado)")
        return job_id

    def job_status(self, job_id: int) -> CupsJobStatus | None:
        self._check()
        if job_id in self.purged or job_id not in self.jobs:
            return None
        job = self.jobs[job_id]
        return CupsJobStatus(job_id, job.state, job.reasons, job.printer_message)

    def cancel(self, job_id: int) -> None:
        self._check()
        if job_id in self.jobs:
            self.jobs[job_id].state = 7

    def find_jobs_by_title_prefix(self, prefix: str) -> list[int]:
        self._check()
        return sorted(i for i, job in self.jobs.items() if job.title.startswith(prefix))

    def set_state(self, job_id: int, state: int, message: str = "", reasons: tuple[str, ...] = ()) -> None:
        self.jobs[job_id].state = state
        self.jobs[job_id].printer_message = message
        self.jobs[job_id].reasons = reasons


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class EngineHarness:
    """Motor completo sobre un directorio temporal; ``restart()`` simula reiniciar el equipo."""

    def __init__(self, cups: FakeCups | None = None, **config_overrides) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.cups = cups or FakeCups()
        self.clock = FakeClock()
        self.config_overrides = config_overrides
        self._open()

    def _open(self) -> None:
        self.config = Config(server_id=SERVER_ID, display_name="CAJA PRINCIPAL", **self.config_overrides)
        self.store = Store(self.dir / "aidyc-print.db", clock=self.clock)
        self.engine = PrintEngine(self.config, self.store, self.cups, self.dir / "spool", clock=self.clock)
        if not self.cups.unavailable:
            # Un servicio en marcha ya vio las colas al menos una vez.
            self.engine.printers()

    def restart(self) -> None:
        self.store.close()
        self._open()

    def submit(self, data: bytes, printer: str = "HP_Smart_Tank_WiFi", **kwargs):
        document = self.engine.spool_bytes(data)
        kwargs.setdefault("origin_user", "cajero")
        return self.engine.submit(document, printer=printer, **kwargs)

    def close(self) -> None:
        self.store.close()
        self._tmp.cleanup()
