"""Motor de AidyC Print: recibe trabajos, los entrega a CUPS y sigue su estado.

Un solo hilo («despachador») habla con CUPS. Cuando no hay trabajos activos
duerme hasta el próximo reintento o vencimiento: en reposo no gasta CPU.

Reglas que garantizan que nada se imprima dos veces:

* El documento se escribe y sincroniza en disco antes de registrar el trabajo.
* El trabajo y su clave de idempotencia se registran en SQLite (FULL) antes de
  responder; un reintento con el mismo ``job_id`` o la misma clave devuelve
  el trabajo existente, también después de reiniciar el equipo.
* Antes de llamar a CUPS se guarda ``cups_submit_started_at``. Si el servicio se
  cae antes de guardar el id de CUPS, al volver busca en CUPS un trabajo con
  título ``aidyc:<job_id>`` y lo adopta en vez de enviarlo otra vez.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from . import __version__, escpos, formats
from .config import Config
from .cups_local import (
    JOB_ABORTED,
    JOB_CANCELED,
    JOB_COMPLETED,
    JOB_HELD,
    JOB_PENDING,
    JOB_PROCESSING,
    JOB_STOPPED,
    CupsBackend,
    CupsQueue,
    CupsRejected,
    CupsUnavailable,
    connection_kind,
    guess_width_mm,
    is_escpos_queue,
    is_receipt_printer,
)
from .models import (
    AT_CUPS_STATES,
    FORMAT_ESCPOS,
    FORMAT_OCTET,
    FORMAT_RAW,
    FORMAT_TEXT,
    RESENDABLE_STATES,
    TERMINAL_STATES,
    Category,
    Direction,
    Job,
    JobState,
    PrinterInfo,
    PrintError,
)
from .store import Store

LOGGER = logging.getLogger(__name__)

TITLE_PREFIX = "aidyc:"
MAX_TITLE = 120
MAX_KEY = 128
MAX_COPIES = 20
SPOOL_CLEAN_EVERY_S = 600.0
QUEUE_CACHE_S = 3.0
_SIDES = ("one-sided", "two-sided-long-edge", "two-sided-short-edge")
_ALLOWED_OPTIONS = ("copies", "cut", "drawer", "sides", "fit_to_page")


@dataclass(frozen=True)
class SpooledDocument:
    path: Path
    sha256: str
    size: int
    head: bytes


class PrintEngine:
    def __init__(
        self,
        config: Config,
        store: Store,
        cups: CupsBackend,
        spool_dir: Path,
        *,
        clock=time.time,
    ) -> None:
        self.config = config
        self.store = store
        self.cups = cups
        self.spool_dir = spool_dir
        self._clock = clock
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._dispatch_lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._last_spool_clean = 0.0
        self._queue_cache: tuple[float, list[CupsQueue]] | None = None
        self._snapshot_path = spool_dir.parent / "queues.json"
        self._snapshot_written: list[dict[str, Any]] | None = None
        spool_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(spool_dir, 0o750)

    # -- ciclo de vida -------------------------------------------------

    def recover(self) -> None:
        """Al arrancar, antes de aceptar peticiones: borra recepciones a medias.

        Un ``incoming-*`` que existe al arrancar es de un proceso anterior que
        murió mientras recibía; ese trabajo nunca se registró ni se respondió.
        Los trabajos registrados se retoman solos (reintento o reconciliación).
        """
        for leftover in self.spool_dir.glob("incoming-*"):
            _unlink_quiet(leftover)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="aidyc-print-despacho", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        LOGGER.info("despachador iniciado")
        while not self._stop.is_set():
            try:
                delay = self.run_once()
            except Exception:  # el hilo no debe morir nunca
                LOGGER.exception("error inesperado en el despachador")
                delay = self.config.poll_interval_s
            self._wake.wait(delay)
            self._wake.clear()
        LOGGER.info("despachador detenido")

    def run_once(self) -> float | None:
        """Una vuelta del despachador. Devuelve cuánto dormir (None = hasta que lo despierten)."""
        now = self._clock()
        self._expire(now)
        for job in self.store.due_for_cups(now):
            if self._stop.is_set():
                break
            self._submit_to_cups(job)
        active = self.store.list_jobs(states=AT_CUPS_STATES, limit=1000)
        for job in active:
            self._poll(job)
        if now - self._last_spool_clean >= SPOOL_CLEAN_EVERY_S:
            self._clean_spool(now)
            self._last_spool_clean = now
        if self.store.list_jobs(states=AT_CUPS_STATES, limit=1):
            return self.config.poll_interval_s
        wakeup = self.store.next_wakeup()
        if wakeup is None:
            return None
        return max(0.05, min(wakeup - self._clock(), 3600.0))

    # -- impresoras ----------------------------------------------------

    def printers(self) -> list[PrinterInfo]:
        return [self._printer_info(queue) for queue in self._queues(fresh=True)]

    def _queues(self, *, fresh: bool = False, allow_stale: bool = False) -> list[CupsQueue]:
        """Colas de CUPS. Con ``allow_stale``, si CUPS no responde se usa la
        última lista conocida (guardada en disco), para aceptar trabajos
        mientras cupsd se reinicia en vez de rechazarlos."""
        now = self._clock()
        if not fresh and self._queue_cache and now - self._queue_cache[0] < QUEUE_CACHE_S:
            return self._queue_cache[1]
        try:
            queues = self.cups.list_queues()
        except CupsUnavailable as error:
            if allow_stale:
                stale = self._load_snapshot()
                if stale is not None:
                    return stale
            raise PrintError("cups_unavailable", str(error), status=503, retryable=True) from error
        self._queue_cache = (now, queues)
        self._save_snapshot(queues)
        return queues

    def _save_snapshot(self, queues: list[CupsQueue]) -> None:
        payload = [asdict(q) for q in queues]
        if payload == self._snapshot_written:
            return
        tmp = self._snapshot_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._snapshot_path)
            self._snapshot_written = payload
        except OSError as error:
            LOGGER.warning("no se pudo guardar la lista de impresoras: %s", error)

    def _load_snapshot(self) -> list[CupsQueue] | None:
        try:
            payload = json.loads(self._snapshot_path.read_text(encoding="utf-8"))
            queues = [CupsQueue(**{**item, "state_reasons": tuple(item["state_reasons"])}) for item in payload]
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return queues

    def _printer_info(self, queue: CupsQueue) -> PrinterInfo:
        override = self.config.printer_override(queue.name)
        escpos_queue = override.escpos if override.escpos is not None else is_escpos_queue(queue)
        width = (override.width_mm or guess_width_mm(queue)) if escpos_queue else None
        receipt = escpos_queue or is_receipt_printer(queue)
        if escpos_queue:
            accepted = (FORMAT_ESCPOS, FORMAT_RAW, FORMAT_TEXT)
        else:
            accepted = tuple(sorted(formats.FILTERABLE_FORMATS - {FORMAT_OCTET}))
            if receipt:
                accepted = accepted + (FORMAT_ESCPOS,)
        return PrinterInfo(
            printer_id=f"{self.config.server_id}/{queue.name}",
            queue=queue.name,
            description=queue.info,
            make_model=queue.make_model,
            device_uri=queue.device_uri,
            connection=connection_kind(queue.device_uri),
            escpos=escpos_queue,
            width_mm=width,
            state=queue.state_name,
            state_message=queue.state_message,
            state_reasons=queue.state_reasons,
            accepting=queue.accepting,
            cups_shared=queue.is_shared,
            is_system_default=queue.is_default,
            discovered=queue.discovered,
            formats=accepted,
        )

    def resolve_printer(self, ref: str) -> PrinterInfo:
        text = str(ref or "").strip()
        if not text:
            raise PrintError("printer_required", "Falta la impresora.", status=422)
        server_id, sep, queue = text.rpartition("/")
        if sep and server_id != self.config.server_id:
            raise PrintError(
                "remote_printer_unavailable",
                "Esa impresora es de otro equipo; imprimir en red llega en la Fase 2.",
                status=404,
            )
        name = queue if sep else text
        for item in self._queues(allow_stale=True):
            if item.name == name:
                return self._printer_info(item)
        raise PrintError("printer_not_found", f"No existe la impresora «{name}».", status=404)

    # -- spool ---------------------------------------------------------

    @contextmanager
    def spool_writer(self, *, limit: int | None = None) -> Iterator["_SpoolWriter"]:
        """Escribe un documento entrante al spool sin cargarlo entero en memoria."""
        writer = _SpoolWriter(self.spool_dir, limit or self.config.max_document_bytes)
        try:
            yield writer
        except BaseException:
            writer.discard()
            raise

    def spool_bytes(self, data: bytes) -> SpooledDocument:
        with self.spool_writer() as writer:
            writer.write(data)
            return writer.close()

    def spool_stream(self, stream: BinaryIO, length: int | None = None) -> SpooledDocument:
        with self.spool_writer() as writer:
            remaining = length
            while remaining is None or remaining > 0:
                chunk = stream.read(65536 if remaining is None else min(65536, remaining))
                if not chunk:
                    break
                writer.write(chunk)
                if remaining is not None:
                    remaining -= len(chunk)
            if remaining:
                raise PrintError("incomplete_body", "El documento llegó incompleto.", status=400)
            return writer.close()

    # -- alta de trabajos ----------------------------------------------

    def submit(
        self,
        document: SpooledDocument,
        *,
        printer: str,
        format: str | None = None,
        category: str | None = None,
        title: str | None = None,
        idempotency_key: str | None = None,
        options: dict[str, Any] | None = None,
        origin_user: str = "",
        job_id: str | None = None,
    ) -> tuple[Job, bool]:
        """Registra un trabajo local. Devuelve ``(trabajo, creado)``."""
        try:
            return self._submit(
                document,
                printer=printer,
                format=format,
                category=category,
                title=title,
                idempotency_key=idempotency_key,
                options=options,
                origin_user=origin_user,
                job_id=job_id,
            )
        finally:
            _unlink_quiet(document.path)

    def _submit(
        self,
        document: SpooledDocument,
        *,
        printer: str,
        format: str | None,
        category: str | None,
        title: str | None,
        idempotency_key: str | None,
        options: dict[str, Any] | None,
        origin_user: str,
        job_id: str | None,
    ) -> tuple[Job, bool]:
        job_id = _validate_job_id(job_id) if job_id else str(uuid.uuid4())
        key = _validate_key(idempotency_key)
        if document.size == 0:
            raise PrintError("empty_document", "El documento está vacío.", status=422)

        # Duplicado antes de nada: un reintento no debe fallar porque la
        # impresora esté ahora desconectada.
        existing = self._existing(job_id, key)
        if existing is not None:
            return self._check_duplicate(existing, document), False

        info = self.resolve_printer(printer)
        try:
            fmt = formats.normalize(format) or formats.detect(document.head)
        except ValueError as error:
            raise PrintError(
                "unsupported_format", f"Formato no soportado: {error}.", status=415
            ) from error
        opts = _validate_options(options)
        cat = _validate_category(category, info)
        clean_title = (str(title or "").strip() or "AidyC Print")[:MAX_TITLE]

        send_format, raw, cups_options, transform = self._plan(info, fmt, opts, document)
        final_path = self.spool_dir / f"{job_id}-{secrets.token_hex(4)}.job"
        transform(final_path)
        _fsync_dir(self.spool_dir)

        now = self._clock()
        record = {
            "job_id": job_id,
            "direction": Direction.LOCAL,
            "origin_id": self.config.server_id,
            "origin_name": self.config.display_name,
            "origin_user": origin_user,
            "printer_id": info.printer_id,
            "queue": info.queue,
            "format": send_format,
            "category": cat,
            "title": clean_title,
            "idempotency_key": key,
            "sha256": document.sha256,
            "size": document.size,
            "options": {**opts, "_cups": cups_options, "_raw": raw, "_source_format": fmt},
            "state": JobState.RECIBIDO,
            "created_at": now,
            "updated_at": now,
            "expires_at": now + self.config.expiry_s[cat],
            "spool_path": str(final_path),
        }
        try:
            job, created = self.store.insert_job(
                record, detail=f"recibido de {origin_user or 'desconocido'} en {self.config.display_name}"
            )
        except BaseException:
            _unlink_quiet(final_path)
            raise
        if not created:
            _unlink_quiet(final_path)
        else:
            LOGGER.info(
                "trabajo %s recibido: cola=%s formato=%s categoría=%s tamaño=%d usuario=%s",
                job.job_id, job.queue, job.format, job.category.value, job.size, origin_user,
            )
            self.wake()
        return job, created

    def _existing(self, job_id: str, key: str | None) -> Job | None:
        job = self.store.get(job_id)
        if job is None and key:
            job = self.store.find_by_key(self.config.server_id, key)
        return job

    @staticmethod
    def _check_duplicate(existing: Job, document: SpooledDocument) -> Job:
        if existing.sha256 != document.sha256:
            raise PrintError(
                "idempotency_conflict",
                "Ya existe un trabajo con ese identificador y otro contenido.",
                status=409,
            )
        return existing

    def _plan(self, info: PrinterInfo, fmt: str, opts: dict[str, Any], document: SpooledDocument):
        """Decide qué se manda a CUPS y cómo, sin convertir si no hace falta."""
        cut = bool(opts.get("cut"))
        drawer = bool(opts.get("drawer"))
        copies = int(opts.get("copies", 1))
        cups_options: dict[str, str] = {}

        if fmt in formats.RAW_FORMATS:
            if not (info.escpos or FORMAT_ESCPOS in info.formats):
                raise PrintError(
                    "unsupported_format",
                    f"«{info.queue}» no es una impresora de tickets: no recibe ESC/POS.",
                    status=415,
                )
            if document.size > self.config.max_escpos_bytes:
                raise PrintError("too_large", "El ESC/POS supera el tamaño máximo.", status=413)
            tail = escpos.finish(cut=cut, drawer=drawer, feed_lines=0) if (cut or drawer) else b""

            def transform(target: Path) -> None:
                _write_job_file(document.path, target, copies=copies, tail=tail)

            return FORMAT_ESCPOS, True, cups_options, transform

        if info.escpos:
            if fmt != FORMAT_TEXT:
                raise PrintError(
                    "unsupported_format",
                    f"«{info.queue}» es una térmica raw (ESC/POS): envía ESC/POS o texto, no {fmt}.",
                    status=415,
                )
            override = self.config.printer_override(info.queue)
            text = _read_text(document.path)
            ticket = escpos.text_to_escpos(
                text,
                width_mm=info.width_mm,
                codepage=override.codepage,
                cut=opts.get("cut", True),
                drawer=drawer,
            )

            def transform(target: Path) -> None:
                _write_bytes(target, ticket * copies)

            return FORMAT_ESCPOS, True, cups_options, transform

        if cut or drawer:
            raise PrintError(
                "invalid_options",
                "«cut» y «drawer» solo valen para impresoras de tickets.",
                status=422,
            )
        if copies > 1:
            cups_options["copies"] = str(copies)
        if opts.get("sides"):
            cups_options["sides"] = str(opts["sides"])
        if opts.get("fit_to_page"):
            cups_options["fit-to-page"] = "true"

        def transform(target: Path) -> None:
            _write_job_file(document.path, target, copies=1, tail=b"")

        return fmt, False, cups_options, transform

    # -- reenvío, cancelación, prueba ------------------------------------

    def resend(self, job_id: str, *, origin_user: str = "") -> Job:
        """Crea un trabajo nuevo con el mismo documento (solo a mano)."""
        with self._dispatch_lock:
            old = self._get(job_id)
            if old.state not in RESENDABLE_STATES or (
                old.state is JobState.ERROR and old.retryable
            ):
                raise PrintError(
                    "invalid_state",
                    f"Solo se reenvían trabajos expirados, cancelados o con error (está en {old.state.value}).",
                    status=409,
                )
            source = self.store.spool_path(job_id)
            if not source or not Path(source).is_file():
                raise PrintError(
                    "document_gone",
                    "El documento ya no está guardado; hay que imprimirlo de nuevo desde la aplicación.",
                    status=410,
                )
            info = self.resolve_printer(old.queue)
            new_id = str(uuid.uuid4())
            target = self.spool_dir / f"{new_id}-{secrets.token_hex(4)}.job"
            _write_job_file(Path(source), target, copies=1, tail=b"")
            _fsync_dir(self.spool_dir)
            now = self._clock()
            options = dict(old.options)
            job, _ = self.store.insert_job(
                {
                    "job_id": new_id,
                    "direction": Direction.LOCAL,
                    "origin_id": self.config.server_id,
                    "origin_name": self.config.display_name,
                    "origin_user": origin_user,
                    "printer_id": info.printer_id,
                    "queue": info.queue,
                    "format": old.format,
                    "category": old.category,
                    "title": old.title,
                    "idempotency_key": None,
                    "sha256": old.sha256,
                    "size": old.size,
                    "options": options,
                    "state": JobState.RECIBIDO,
                    "created_at": now,
                    "updated_at": now,
                    "expires_at": now + self.config.expiry_s[old.category],
                    "spool_path": str(target),
                    "resent_from": old.job_id,
                },
                detail=f"reenvío manual de {old.job_id} por {origin_user or 'desconocido'}",
            )
            self.store.add_note(old.job_id, f"reenviado como {new_id} por {origin_user or 'desconocido'}")
        LOGGER.info("trabajo %s reenviado como %s", old.job_id, new_id)
        self.wake()
        return job

    def cancel(self, job_id: str, *, by_user: str = "") -> Job:
        with self._dispatch_lock:
            job = self._get(job_id)
            if job.state in TERMINAL_STATES or (job.state is JobState.ERROR and not job.retryable):
                raise PrintError(
                    "invalid_state", f"El trabajo ya terminó ({job.state.value}).", status=409
                )
            if job.cups_job_id is None and self.store.submit_started_at(job_id):
                try:
                    job = self._reconcile(job) or job
                except CupsUnavailable as error:
                    raise PrintError(
                        "cups_unavailable",
                        f"No se puede confirmar si CUPS ya tiene el trabajo: {error}",
                        status=503,
                        retryable=True,
                    ) from error
            if job.cups_job_id is not None:
                try:
                    self.cups.cancel(job.cups_job_id)
                except CupsUnavailable as error:
                    raise PrintError("cups_unavailable", str(error), status=503, retryable=True) from error
                except CupsRejected as error:
                    raise PrintError("cups_rejected", str(error), status=409) from error
            detail = f"cancelado por {by_user or 'desconocido'}"
            job = self.store.transition(
                job_id, JobState.CANCELADO, detail=detail, finished_at=self._clock(), retryable=0
            )
        LOGGER.info("trabajo %s %s", job_id, detail)
        return job

    def test_page(self, printer: str, *, origin_user: str = "") -> Job:
        info = self.resolve_printer(printer)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._clock()))
        lines = [
            "AidyC Print - pagina de prueba",
            "",
            f"Equipo: {self.config.display_name}",
            f"Impresora: {info.queue}",
            f"Fecha: {stamp}",
            f"Version: {__version__}",
            "",
            "Si lees esto, la impresora recibe",
            "trabajos de AidyC Print.",
        ]
        document = self.spool_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        job, _ = self.submit(
            document,
            printer=info.queue,
            format=FORMAT_TEXT,
            category=Category.TICKET.value if info.escpos else Category.DOCUMENTO.value,
            title="Página de prueba AidyC Print",
            options={"cut": True} if info.escpos else None,
            origin_user=origin_user,
        )
        return job

    def _get(self, job_id: str) -> Job:
        job = self.store.get(str(job_id or ""))
        if job is None:
            raise PrintError("job_not_found", "No existe ese trabajo.", status=404)
        return job

    # -- estado del servicio ------------------------------------------------

    def status(self) -> dict[str, Any]:
        warnings: list[dict[str, str]] = []
        cups_ok = True
        printers: list[PrinterInfo] = []
        try:
            printers = self.printers()
        except PrintError:
            cups_ok = False
        for info in printers:
            if info.connection == "usb" and info.cups_shared:
                warnings.append(
                    {
                        "code": "usb_shared_by_cups",
                        "printer": info.queue,
                        "message": (
                            f"«{info.queue}» es USB y CUPS la comparte en la red sin "
                            "autenticación. Cuando llegue la Fase 2 se compartirá por AidyC Print."
                        ),
                    }
                )
        return {
            "service": "aidyc-print",
            "version": __version__,
            "server_id": self.config.server_id,
            "display_name": self.config.display_name,
            "hostname": socket.gethostname(),
            "cups": {"reachable": cups_ok, "printers": len(printers)},
            "jobs": self.store.counts(),
            "schema_version": self.store.schema_version(),
            "warnings": warnings,
        }

    # -- despacho a CUPS -------------------------------------------------

    def _submit_to_cups(self, job: Job) -> None:
        with self._dispatch_lock:
            current = self.store.get(job.job_id)
            if current is None or current.cups_job_id is not None:
                return
            if current.state not in (JobState.RECIBIDO, JobState.ERROR):
                return
            if self.store.submit_started_at(job.job_id):
                try:
                    if self._reconcile(current):
                        return
                except CupsUnavailable as error:
                    attempts = current.attempts + 1
                    self.store.update_fields(job.job_id, attempts=attempts)
                    self._transient_failure(current, "cups_unavailable", str(error), attempts=attempts)
                    return
                # CUPS confirma que no lo tiene: se puede enviar.
                self.store.update_fields(job.job_id, cups_submit_started_at=None)
            if current.state is JobState.ERROR:
                current = self.store.transition(
                    job.job_id, JobState.RECIBIDO, detail=f"reintento {current.attempts + 1}"
                )
            spool = self.store.spool_path(job.job_id)
            if not spool or not Path(spool).is_file():
                self.store.transition(
                    job.job_id,
                    JobState.ERROR,
                    retryable=0,
                    error_code="document_gone",
                    error_message="El documento no está en el spool.",
                    finished_at=self._clock(),
                    detail="documento perdido",
                )
                return
            attempts = current.attempts + 1
            self.store.update_fields(
                job.job_id, attempts=attempts, cups_submit_started_at=self._clock()
            )
            cups_opts = dict(current.options.get("_cups") or {})
            raw = bool(current.options.get("_raw"))
            try:
                cups_id = self.cups.submit(
                    current.queue,
                    spool,
                    title=f"{TITLE_PREFIX}{current.job_id} {current.title}"[:255],
                    document_format=None if raw else current.format,
                    raw=raw,
                    options=cups_opts,
                )
            except CupsUnavailable as error:
                if error.maybe_submitted:
                    # Puede que CUPS lo aceptara antes de caer: cups_submit_started_at
                    # se queda puesto y el siguiente intento reconcilia antes de reenviar.
                    self.store.add_note(job.job_id, "se cortó la conexión con CUPS durante el envío")
                else:
                    self.store.update_fields(job.job_id, cups_submit_started_at=None)
                self._transient_failure(current, "cups_unavailable", str(error), attempts=attempts)
                return
            except CupsRejected as error:
                # CUPS respondió que no: seguro que no lo creó.
                self.store.update_fields(job.job_id, cups_submit_started_at=None)
                if error.retryable:
                    self._transient_failure(current, "cups_rejected", str(error), attempts=attempts)
                else:
                    self.store.transition(
                        job.job_id,
                        JobState.ERROR,
                        retryable=0,
                        error_code="cups_rejected",
                        error_message=str(error),
                        finished_at=self._clock(),
                        detail=f"CUPS lo rechazó: {error}",
                    )
                    LOGGER.error("trabajo %s rechazado por CUPS: %s", job.job_id, error)
                return
            self.store.transition(
                job.job_id,
                JobState.EN_COLA,
                cups_job_id=cups_id,
                error_code=None,
                error_message=None,
                next_attempt_at=None,
                retryable=0,
                detail=f"aceptado por CUPS como {current.queue}-{cups_id}",
            )
            LOGGER.info("trabajo %s en CUPS como %s-%d", job.job_id, current.queue, cups_id)

    def _reconcile(self, job: Job) -> Job | None:
        """Busca en CUPS un envío anterior de este trabajo. Lanza CupsUnavailable."""
        found = self.cups.find_jobs_by_title_prefix(f"{TITLE_PREFIX}{job.job_id}")
        if not found:
            return None
        cups_id = found[0]
        if job.state is JobState.ERROR:
            job = self.store.transition(job.job_id, JobState.RECIBIDO, detail="reconciliación")
        if len(found) > 1:
            LOGGER.error("trabajo %s aparece %d veces en CUPS: %s", job.job_id, len(found), found)
        updated = self.store.transition(
            job.job_id,
            JobState.EN_COLA,
            cups_job_id=cups_id,
            error_code=None,
            error_message=None,
            next_attempt_at=None,
            retryable=0,
            detail=f"ya estaba en CUPS como {job.queue}-{cups_id}; no se reenvía",
        )
        LOGGER.warning("trabajo %s recuperado de CUPS (%d) sin reenviarlo", job.job_id, cups_id)
        return updated

    def _transient_failure(self, job: Job, code: str, message: str, *, attempts: int | None = None) -> None:
        tries = attempts if attempts is not None else job.attempts
        backoff = self.config.retry_backoff_s
        delay = backoff[min(max(tries, 1), len(backoff)) - 1]
        first = job.error_code != code
        self.store.update_fields(
            job.job_id,
            error_code=code,
            error_message=message,
            next_attempt_at=self._clock() + delay,
        )
        if first:
            self.store.add_note(job.job_id, f"{message}; se reintentará")
            LOGGER.warning("trabajo %s: %s; reintento en %.0f s", job.job_id, message, delay)

    def _poll(self, job: Job) -> None:
        if job.cups_job_id is None:
            return
        try:
            status = self.cups.job_status(job.cups_job_id)
        except CupsUnavailable:
            return
        with self._dispatch_lock:
            current = self.store.get(job.job_id)
            if current is None or current.state not in AT_CUPS_STATES:
                return
            if status is None:
                self.store.transition(
                    job.job_id,
                    JobState.ERROR,
                    retryable=0,
                    error_code="cups_job_lost",
                    error_message=(
                        "CUPS ya no tiene el trabajo en su historial; no se puede saber si se imprimió."
                    ),
                    finished_at=self._clock(),
                    detail="CUPS perdió el trabajo",
                )
                return
            message = _printer_message(status.printer_message, status.reasons)
            if status.state in (JOB_PENDING, JOB_HELD, JOB_STOPPED):
                if status.state == JOB_STOPPED and not message:
                    message = "Impresora detenida"
                self._set_state(current, JobState.EN_COLA, message)
            elif status.state == JOB_PROCESSING:
                self._set_state(current, JobState.IMPRIMIENDO, message)
            elif status.state == JOB_COMPLETED:
                self.store.transition(
                    job.job_id,
                    JobState.COMPLETADO,
                    printer_message=message or None,
                    finished_at=self._clock(),
                    detail="CUPS terminó de enviarlo a la impresora",
                )
                LOGGER.info("trabajo %s completado en CUPS", job.job_id)
            elif status.state == JOB_CANCELED:
                self.store.transition(
                    job.job_id,
                    JobState.CANCELADO,
                    printer_message=message or None,
                    finished_at=self._clock(),
                    detail="cancelado desde CUPS",
                )
            elif status.state == JOB_ABORTED:
                reason = message or "CUPS abortó el trabajo"
                self.store.transition(
                    job.job_id,
                    JobState.ERROR,
                    retryable=0,
                    error_code="cups_aborted",
                    error_message=reason,
                    printer_message=message or None,
                    finished_at=self._clock(),
                    detail=reason,
                )
                LOGGER.error("trabajo %s abortado por CUPS: %s", job.job_id, reason)

    def _set_state(self, job: Job, target: JobState, message: str) -> None:
        if job.state is target and (job.printer_message or "") == message:
            return
        self.store.transition(job.job_id, target, printer_message=message or None)

    # -- vencimiento y limpieza -------------------------------------------

    def _expire(self, now: float) -> None:
        for job in self.store.expirable(now):
            with self._dispatch_lock:
                current = self.store.get(job.job_id)
                if current is None or current.cups_job_id is not None:
                    continue
                if self.store.submit_started_at(job.job_id):
                    # Pudo llegar a CUPS: comprobarlo antes de declararlo vencido.
                    try:
                        if self._reconcile(current):
                            continue
                    except CupsUnavailable:
                        continue  # sin poder comprobarlo no se declara vencido
                hours = self.config.expiry_s[current.category] / 3600
                last = f" Último error: {current.error_message}." if current.error_message else ""
                reason = (
                    f"Venció sin llegar a la impresora (límite {hours:g} h para "
                    f"{current.category.value}).{last}"
                )
                self.store.transition(
                    job.job_id,
                    JobState.EXPIRADO,
                    retryable=0,
                    error_code="expired",
                    error_message=reason,
                    next_attempt_at=None,
                    finished_at=now,
                    detail=f"{reason} Origen: {current.origin_name} ({current.origin_user or 'desconocido'}).",
                )
                LOGGER.warning(
                    "trabajo %s EXPIRADO: cola=%s origen=%s usuario=%s; se conserva para reenviarlo",
                    job.job_id, current.queue, current.origin_name, current.origin_user,
                )

    def _clean_spool(self, now: float) -> None:
        for job_id, path in self.store.spool_to_clean(
            completed_before=now, kept_before=now - self.config.spool_retention_s
        ):
            _unlink_quiet(Path(path))
            self.store.update_fields(job_id, spool_path=None)
            job = self.store.get(job_id)
            if job is not None and job.state is not JobState.COMPLETADO:
                self.store.add_note(job_id, "documento borrado del spool por antigüedad")


class _SpoolWriter:
    def __init__(self, spool_dir: Path, limit: int) -> None:
        self.path = spool_dir / f"incoming-{secrets.token_hex(8)}"
        self._limit = limit
        self._hash = hashlib.sha256()
        self._size = 0
        self._head = bytearray()
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        self._file = os.fdopen(fd, "wb")

    def write(self, chunk: bytes) -> None:
        self._size += len(chunk)
        if self._size > self._limit:
            raise PrintError(
                "too_large",
                f"El documento supera el máximo de {self._limit // (1024 * 1024) or 1} MB.",
                status=413,
            )
        if len(self._head) < 4096:
            self._head += chunk[: 4096 - len(self._head)]
        self._hash.update(chunk)
        self._file.write(chunk)

    def close(self) -> SpooledDocument:
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()
        return SpooledDocument(self.path, self._hash.hexdigest(), self._size, bytes(self._head))

    def discard(self) -> None:
        try:
            self._file.close()
        except OSError:
            pass
        _unlink_quiet(self.path)


# -- utilidades ---------------------------------------------------------


def _validate_job_id(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as error:
        raise PrintError("invalid_job_id", "job_id debe ser un UUID.", status=422) from error


def _validate_key(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > MAX_KEY or any(ord(ch) < 32 for ch in text):
        raise PrintError(
            "invalid_idempotency_key",
            f"idempotency_key: hasta {MAX_KEY} caracteres visibles.",
            status=422,
        )
    return text


def _validate_category(value: str | None, info: PrinterInfo) -> Category:
    if value is None or not str(value).strip():
        return Category.TICKET if info.escpos else Category.DOCUMENTO
    try:
        return Category(str(value).strip().lower())
    except ValueError as error:
        allowed = ", ".join(c.value for c in Category)
        raise PrintError("invalid_category", f"Categoría no válida; usa: {allowed}.", status=422) from error


def _validate_options(options: dict[str, Any] | None) -> dict[str, Any]:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise PrintError("invalid_options", "options debe ser un objeto.", status=422)
    unknown = sorted(set(options) - set(_ALLOWED_OPTIONS))
    if unknown:
        raise PrintError(
            "invalid_options",
            f"Opciones desconocidas: {', '.join(unknown)}. Válidas: {', '.join(_ALLOWED_OPTIONS)}.",
            status=422,
        )
    clean: dict[str, Any] = {}
    if "copies" in options:
        copies = options["copies"]
        if isinstance(copies, bool) or not isinstance(copies, int) or not 1 <= copies <= MAX_COPIES:
            raise PrintError("invalid_options", f"copies: entero de 1 a {MAX_COPIES}.", status=422)
        clean["copies"] = copies
    for flag in ("cut", "drawer", "fit_to_page"):
        if flag in options:
            if not isinstance(options[flag], bool):
                raise PrintError("invalid_options", f"{flag}: true o false.", status=422)
            clean[flag] = options[flag]
    if "sides" in options:
        if options["sides"] not in _SIDES:
            raise PrintError("invalid_options", f"sides: {', '.join(_SIDES)}.", status=422)
        clean["sides"] = options["sides"]
    return clean


def _printer_message(message: str, reasons: tuple[str, ...]) -> str:
    useful = [r for r in reasons if r not in ("job-completed-successfully", "job-printing", "job-incoming")]
    text = message.strip()
    if useful:
        text = f"{text} ({', '.join(useful)})" if text else ", ".join(useful)
    return text


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _write_job_file(source: Path, target: Path, *, copies: int, tail: bytes) -> None:
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(fd, "wb") as out:
        for _ in range(max(1, copies)):
            with open(source, "rb") as src:
                shutil.copyfileobj(src, out, 65536)
            if tail:
                out.write(tail)
        out.flush()
        os.fsync(out.fileno())


def _write_bytes(target: Path, data: bytes) -> None:
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as error:
        LOGGER.warning("no se pudo borrar %s: %s", path, error)
