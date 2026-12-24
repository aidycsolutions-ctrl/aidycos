"""Cola persistente en SQLite.

Todo cambio de estado pasa por :meth:`Store.transition`, que comprueba la
transición, escribe el trabajo y deja un evento en el historial dentro de la
misma transacción. ``synchronous=FULL`` hace que un trabajo aceptado (y su
clave de idempotencia) sobreviva a un corte de luz, no solo a un reinicio.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .models import (
    Category,
    Direction,
    Job,
    JobEvent,
    JobState,
    PrintError,
    can_transition,
)

SCHEMA_VERSION = 2

_SCHEMA_V1 = """
CREATE TABLE jobs (
    job_id TEXT PRIMARY KEY,
    direction TEXT NOT NULL,
    origin_id TEXT NOT NULL,
    origin_name TEXT NOT NULL,
    origin_user TEXT NOT NULL DEFAULT '',
    printer_id TEXT NOT NULL,
    queue TEXT NOT NULL,
    format TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    idempotency_key TEXT,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    options_json TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL,
    retryable INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL,
    error_code TEXT,
    error_message TEXT,
    cups_job_id INTEGER,
    cups_submit_started_at REAL,
    printer_message TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    finished_at REAL,
    resent_from TEXT REFERENCES jobs(job_id),
    spool_path TEXT
);
CREATE UNIQUE INDEX jobs_idempotency
    ON jobs(origin_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX jobs_state ON jobs(state);
CREATE INDEX jobs_created ON jobs(created_at);
CREATE TABLE job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    at REAL NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX job_events_job ON job_events(job_id);
"""

# Fase 2: impresión entre equipos.
_SCHEMA_V2 = """
ALTER TABLE jobs ADD COLUMN delivered_at REAL;
CREATE TABLE shares (
    queue TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE devices (
    device_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_sha256 TEXT NOT NULL UNIQUE,
    paired_at REAL NOT NULL,
    approved_by TEXT NOT NULL DEFAULT '',
    last_seen_at REAL,
    last_address TEXT,
    revoked_at REAL
);
CREATE TABLE pair_requests (
    request_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    commitment TEXT NOT NULL,
    server_nonce TEXT NOT NULL,
    client_nonce TEXT,
    code TEXT,
    status TEXT NOT NULL,
    token TEXT,
    decided_by TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX pair_requests_status ON pair_requests(status);
CREATE TABLE servers (
    server_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    cert_sha256 TEXT,
    token TEXT,
    paired_at REAL,
    pending_request_id TEXT,
    pending_nonce TEXT,
    pending_code TEXT,
    printers_json TEXT,
    discovered_at REAL,
    last_seen_at REAL,
    updated_at REAL NOT NULL
)
"""

_MIGRATIONS: dict[int, str] = {1: _SCHEMA_V1, 2: _SCHEMA_V2}

# Columnas que se pueden cambiar sin cambiar de estado.
_MUTABLE_FIELDS = frozenset(
    {
        "retryable",
        "attempts",
        "next_attempt_at",
        "error_code",
        "error_message",
        "cups_job_id",
        "cups_submit_started_at",
        "printer_message",
        "finished_at",
        "spool_path",
        "delivered_at",
    }
)

_SERVER_FIELDS = frozenset(
    {
        "name",
        "host",
        "port",
        "cert_sha256",
        "token",
        "paired_at",
        "pending_request_id",
        "pending_nonce",
        "pending_code",
        "printers_json",
        "discovered_at",
        "last_seen_at",
    }
)
_PAIR_FIELDS = frozenset({"client_nonce", "code", "status", "token", "decided_by"})


class Store:
    def __init__(self, path: Path, *, clock=time.time) -> None:
        self.path = path
        self._clock = clock
        self._lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(path), isolation_level=None, check_same_thread=False, timeout=10.0
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        try:
            self._migrate()
        except BaseException:
            self._conn.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- transacciones -------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _migrate(self) -> None:
        with self._tx() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = conn.execute("SELECT version FROM schema_version").fetchone()
            current = int(row["version"]) if row else 0
            if current > SCHEMA_VERSION:
                raise RuntimeError(
                    f"La base de datos es de una versión más nueva ({current}); "
                    "actualiza AidyC Print."
                )
            for version in range(current + 1, SCHEMA_VERSION + 1):
                for statement in _MIGRATIONS[version].split(";"):
                    if statement.strip():
                        conn.execute(statement)
            if row is None:
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
            elif current != SCHEMA_VERSION:
                conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))

    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT version FROM schema_version").fetchone()
            return int(row["version"])

    # -- alta ----------------------------------------------------------

    def insert_job(self, record: dict[str, Any], *, detail: str = "") -> tuple[Job, bool]:
        """Inserta un trabajo nuevo o devuelve el existente.

        Devuelve ``(trabajo, creado)``. Si ya hay un trabajo con el mismo
        ``job_id`` o con la misma ``(origin_id, idempotency_key)`` y el mismo
        contenido, se devuelve ese con ``creado=False``. Si el contenido es
        otro, es un conflicto (409): nunca se reemplaza un trabajo.
        """
        now = self._clock()
        row = dict(record)
        row.setdefault("created_at", now)
        row.setdefault("updated_at", now)
        row["options_json"] = json.dumps(row.pop("options", {}) or {}, sort_keys=True)
        for key in ("direction", "category", "state"):
            if hasattr(row[key], "value"):
                row[key] = row[key].value
        columns = ", ".join(row)
        marks = ", ".join(f":{name}" for name in row)
        with self._tx() as conn:
            existing = self._find_duplicate(conn, row)
            if existing is not None:
                if existing["sha256"] != row["sha256"] or existing["queue"] != row["queue"]:
                    raise PrintError(
                        "idempotency_conflict",
                        "Ya existe un trabajo con ese identificador y otro contenido o impresora.",
                        status=409,
                    )
                return self._row_to_job(existing), False
            conn.execute(f"INSERT INTO jobs ({columns}) VALUES ({marks})", row)
            self._add_event(conn, row["job_id"], None, JobState(row["state"]), detail, now)
            created = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
        return self._row_to_job(created), True

    @staticmethod
    def _find_duplicate(conn: sqlite3.Connection, row: dict[str, Any]) -> sqlite3.Row | None:
        found = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
        if found is not None:
            return found
        if row.get("idempotency_key"):
            return conn.execute(
                "SELECT * FROM jobs WHERE origin_id = ? AND idempotency_key = ?",
                (row["origin_id"], row["idempotency_key"]),
            ).fetchone()
        return None

    # -- cambios -------------------------------------------------------

    def transition(
        self,
        job_id: str,
        target: JobState,
        *,
        expected: Iterable[JobState] | None = None,
        detail: str = "",
        record_event: bool = True,
        **fields: Any,
    ) -> Job:
        """Cambia el estado si la transición es válida (compare-and-set).

        ``record_event=False`` no deja evento: para los reintentos repetidos
        (PENDIENTE ⇄ ENVIANDO), que llenarían el historial sin aportar nada.
        """
        bad = set(fields) - _MUTABLE_FIELDS
        if bad:
            raise ValueError(f"campos no modificables: {sorted(bad)}")
        now = self._clock()
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                raise PrintError("job_not_found", "No existe ese trabajo.", status=404)
            current = JobState(row["state"])
            if expected is not None and current not in set(expected):
                raise PrintError(
                    "invalid_state",
                    f"El trabajo está en {current.value}, no en {', '.join(s.value for s in expected)}.",
                    status=409,
                )
            if current is JobState.ERROR and target is not JobState.CANCELADO and not row["retryable"]:
                raise PrintError(
                    "invalid_state", "El trabajo falló de forma definitiva.", status=409
                )
            if current is not target and not can_transition(current, target):
                raise PrintError(
                    "invalid_state",
                    f"No se puede pasar de {current.value} a {target.value}.",
                    status=409,
                )
            values = dict(fields)
            values["state"] = target.value
            values["updated_at"] = now
            assignments = ", ".join(f"{name} = :{name}" for name in values)
            values["job_id"] = job_id
            conn.execute(f"UPDATE jobs SET {assignments} WHERE job_id = :job_id", values)
            if current is not target and record_event:
                self._add_event(conn, job_id, current, target, detail, now)
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_job(updated)

    def update_fields(self, job_id: str, **fields: Any) -> Job:
        bad = set(fields) - _MUTABLE_FIELDS
        if bad:
            raise ValueError(f"campos no modificables: {sorted(bad)}")
        values = dict(fields)
        values["updated_at"] = self._clock()
        assignments = ", ".join(f"{name} = :{name}" for name in values)
        values["job_id"] = job_id
        with self._tx() as conn:
            conn.execute(f"UPDATE jobs SET {assignments} WHERE job_id = :job_id", values)
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise PrintError("job_not_found", "No existe ese trabajo.", status=404)
        return self._row_to_job(row)

    def add_note(self, job_id: str, detail: str) -> None:
        """Deja constancia en el historial sin cambiar el estado."""
        with self._tx() as conn:
            row = conn.execute("SELECT state FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                return
            state = JobState(row["state"])
            self._add_event(conn, job_id, state, state, detail, self._clock())

    # -- consultas -----------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def find_by_key(self, origin_id: str, key: str) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE origin_id = ? AND idempotency_key = ?",
                (origin_id, key),
            ).fetchone()
        return self._row_to_job(row) if row else None

    def spool_path(self, job_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT spool_path FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return row["spool_path"] if row else None

    def submit_started_at(self, job_id: str) -> float | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT cups_submit_started_at FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return row["cups_submit_started_at"] if row else None

    def list_jobs(
        self,
        *,
        states: Iterable[JobState] | None = None,
        direction: Direction | None = None,
        limit: int = 100,
        before: float | None = None,
        origin_id: str | None = None,
    ) -> list[Job]:
        clauses: list[str] = []
        args: list[Any] = []
        if origin_id is not None:
            clauses.append("origin_id = ?")
            args.append(origin_id)
        if states:
            values = [state.value for state in states]
            clauses.append(f"state IN ({', '.join('?' for _ in values)})")
            args.extend(values)
        if direction is not None:
            clauses.append("direction = ?")
            args.append(direction.value)
        if before is not None:
            clauses.append("created_at < ?")
            args.append(before)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(max(1, min(int(limit), 1000)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def due_for_cups(self, now: float) -> list[Job]:
        """Trabajos que hay que entregar a CUPS ahora."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE direction IN ('local', 'in')
                  AND cups_job_id IS NULL
                  AND (state = 'RECIBIDO' OR (state = 'ERROR' AND retryable = 1))
                  AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                  AND expires_at > ?
                ORDER BY created_at, rowid
                """,
                (now, now),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def next_wakeup(self) -> float | None:
        """Momento del próximo reintento o vencimiento pendiente."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT MIN(t) AS t FROM (
                    SELECT next_attempt_at AS t FROM jobs
                     WHERE next_attempt_at IS NOT NULL AND cups_job_id IS NULL
                       AND delivered_at IS NULL
                       AND (state IN ('PENDIENTE', 'RECIBIDO') OR (state = 'ERROR' AND retryable = 1))
                    UNION ALL
                    SELECT expires_at AS t FROM jobs
                     WHERE delivered_at IS NULL AND cups_job_id IS NULL
                       AND (state IN ('PENDIENTE', 'RECIBIDO') OR (state = 'ERROR' AND retryable = 1))
                )
                """
            ).fetchone()
        return row["t"] if row and row["t"] is not None else None

    def due_for_delivery(self, now: float) -> list[Job]:
        """Trabajos que salen hacia otro equipo y hay que entregar ahora."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE direction = 'out'
                  AND delivered_at IS NULL
                  AND (state = 'PENDIENTE' OR (state = 'ERROR' AND retryable = 1))
                  AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                  AND expires_at > ?
                ORDER BY created_at, rowid
                """,
                (now, now),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def remote_active(self) -> list[Job]:
        """Trabajos ya entregados a otro equipo que todavía no terminaron."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE direction = 'out' AND delivered_at IS NOT NULL
                  AND (state IN ('RECIBIDO', 'EN_COLA', 'IMPRIMIENDO')
                       OR (state = 'ERROR' AND retryable = 1))
                ORDER BY created_at, rowid
                """
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def stuck_sending(self) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE direction = 'out' AND state = 'ENVIANDO'"
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def expirable(self, now: float) -> list[Job]:
        """Vencidos que todavía no llegaron a CUPS (los que ya están en CUPS no caducan)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE expires_at <= ?
                  AND cups_job_id IS NULL
                  AND delivered_at IS NULL
                  AND (state IN ('PENDIENTE', 'RECIBIDO') OR (state = 'ERROR' AND retryable = 1))
                """,
                (now,),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def spool_to_clean(self, *, completed_before: float, kept_before: float) -> list[tuple[str, str]]:
        """``(job_id, spool_path)`` cuyos documentos ya no hacen falta.

        Los completados se borran enseguida; los que se pueden reenviar
        (expirados, cancelados, con error definitivo) se guardan el tiempo de
        retención. El registro del trabajo no se borra nunca.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT job_id, spool_path FROM jobs
                WHERE spool_path IS NOT NULL AND (
                    (state = 'COMPLETADO' AND updated_at <= ?)
                 OR (state IN ('EXPIRADO', 'CANCELADO') AND updated_at <= ?)
                 OR (state = 'ERROR' AND retryable = 0 AND updated_at <= ?)
                )
                """,
                (completed_before, kept_before, kept_before),
            ).fetchall()
        return [(row["job_id"], row["spool_path"]) for row in rows]

    def events(self, job_id: str) -> list[JobEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM job_events WHERE job_id = ? ORDER BY id", (job_id,)
            ).fetchall()
        return [
            JobEvent(
                job_id=row["job_id"],
                at=row["at"],
                from_state=JobState(row["from_state"]) if row["from_state"] else None,
                to_state=JobState(row["to_state"]),
                detail=row["detail"],
            )
            for row in rows
        ]

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT state, COUNT(*) AS n FROM jobs GROUP BY state"
            ).fetchall()
        return {row["state"]: int(row["n"]) for row in rows}

    # -- comparticiones (lado servidor) -------------------------------

    def list_shares(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM shares ORDER BY queue").fetchall()
        return [dict(row) for row in rows]

    def add_share(self, queue: str, by: str) -> bool:
        with self._tx() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO shares (queue, created_at, created_by) VALUES (?, ?, ?)",
                (queue, self._clock(), by),
            )
            return cur.rowcount > 0

    def remove_share(self, queue: str) -> bool:
        with self._tx() as conn:
            return conn.execute("DELETE FROM shares WHERE queue = ?", (queue,)).rowcount > 0

    def is_shared(self, queue: str) -> bool:
        with self._lock:
            return (
                self._conn.execute("SELECT 1 FROM shares WHERE queue = ?", (queue,)).fetchone()
                is not None
            )

    # -- equipos autorizados (lado servidor) ----------------------------

    def save_device(self, device_id: str, name: str, token_sha256: str, *, approved_by: str, address: str) -> None:
        """Alta o nuevo emparejamiento: el token anterior deja de valer."""
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO devices (device_id, name, token_sha256, paired_at, approved_by, last_address)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    name = excluded.name, token_sha256 = excluded.token_sha256,
                    paired_at = excluded.paired_at, approved_by = excluded.approved_by,
                    last_address = excluded.last_address, revoked_at = NULL
                """,
                (device_id, name, token_sha256, self._clock(), approved_by, address),
            )

    def device_by_token(self, token_sha256: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE token_sha256 = ? AND revoked_at IS NULL",
                (token_sha256,),
            ).fetchone()
        return dict(row) if row else None

    def touch_device(self, device_id: str, address: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE devices SET last_seen_at = ?, last_address = ? WHERE device_id = ?",
                (self._clock(), address, device_id),
            )

    def list_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT device_id, name, paired_at, approved_by, last_seen_at, last_address, revoked_at "
                "FROM devices ORDER BY name"
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_device(self, device_id: str) -> bool:
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE devices SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (self._clock(), device_id),
            )
            return cur.rowcount > 0

    # -- solicitudes de emparejamiento (lado servidor) -----------------

    def create_pair_request(self, row: dict[str, Any]) -> None:
        columns = ", ".join(row)
        marks = ", ".join(f":{name}" for name in row)
        with self._tx() as conn:
            conn.execute(f"INSERT INTO pair_requests ({columns}) VALUES ({marks})", row)

    def get_pair_request(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pair_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_pair_request(self, request_id: str, **fields: Any) -> None:
        bad = set(fields) - _PAIR_FIELDS
        if bad:
            raise ValueError(f"campos no modificables: {sorted(bad)}")
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._tx() as conn:
            conn.execute(
                f"UPDATE pair_requests SET {assignments} WHERE request_id = :request_id",
                {**fields, "request_id": request_id},
            )

    def list_pair_requests(self, *, statuses: Iterable[str]) -> list[dict[str, Any]]:
        values = list(statuses)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM pair_requests WHERE status IN ({', '.join('?' for _ in values)}) "
                "ORDER BY created_at",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def expire_pair_requests(self, now: float) -> None:
        """Las solicitudes vencidas pierden el token en claro (si no se recogió)."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE pair_requests SET status = 'expired', token = NULL "
                "WHERE expires_at <= ? AND status IN ('waiting', 'pending', 'approved')",
                (now,),
            )

    def forget_token_of(self, device_id: str) -> None:
        """El equipo ya usó su token: no hace falta guardarlo en claro."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE pair_requests SET token = NULL WHERE device_id = ? AND token IS NOT NULL",
                (device_id,),
            )

    # -- servidores conocidos (lado cliente) -----------------------------

    def upsert_server(self, server_id: str, **fields: Any) -> dict[str, Any]:
        bad = set(fields) - _SERVER_FIELDS
        if bad:
            raise ValueError(f"campos no modificables: {sorted(bad)}")
        now = self._clock()
        with self._tx() as conn:
            exists = conn.execute("SELECT 1 FROM servers WHERE server_id = ?", (server_id,)).fetchone()
            if exists:
                if fields:
                    assignments = ", ".join(f"{name} = :{name}" for name in fields)
                    conn.execute(
                        f"UPDATE servers SET {assignments}, updated_at = :updated_at WHERE server_id = :server_id",
                        {**fields, "updated_at": now, "server_id": server_id},
                    )
            else:
                row = {"name": "", "host": "", "port": 0, **fields, "server_id": server_id, "updated_at": now}
                columns = ", ".join(row)
                marks = ", ".join(f":{name}" for name in row)
                conn.execute(f"INSERT INTO servers ({columns}) VALUES ({marks})", row)
            found = conn.execute("SELECT * FROM servers WHERE server_id = ?", (server_id,)).fetchone()
        return dict(found)

    def get_server(self, server_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM servers WHERE server_id = ?", (server_id,)).fetchone()
        return dict(row) if row else None

    def list_servers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM servers ORDER BY name").fetchall()
        return [dict(row) for row in rows]

    def delete_server(self, server_id: str) -> bool:
        with self._tx() as conn:
            return conn.execute("DELETE FROM servers WHERE server_id = ?", (server_id,)).rowcount > 0

    # -- internos ------------------------------------------------------

    @staticmethod
    def _add_event(
        conn: sqlite3.Connection,
        job_id: str,
        from_state: JobState | None,
        to_state: JobState,
        detail: str,
        at: float,
    ) -> None:
        conn.execute(
            "INSERT INTO job_events (job_id, at, from_state, to_state, detail) VALUES (?, ?, ?, ?, ?)",
            (job_id, at, from_state.value if from_state else None, to_state.value, detail or ""),
        )

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        return Job(
            job_id=row["job_id"],
            direction=Direction(row["direction"]),
            origin_id=row["origin_id"],
            origin_name=row["origin_name"],
            origin_user=row["origin_user"],
            printer_id=row["printer_id"],
            queue=row["queue"],
            format=row["format"],
            category=Category(row["category"]),
            title=row["title"],
            idempotency_key=row["idempotency_key"],
            sha256=row["sha256"],
            size=int(row["size"]),
            options=json.loads(row["options_json"] or "{}"),
            state=JobState(row["state"]),
            retryable=bool(row["retryable"]),
            attempts=int(row["attempts"]),
            error_code=row["error_code"],
            error_message=row["error_message"],
            cups_job_id=row["cups_job_id"],
            printer_message=row["printer_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            finished_at=row["finished_at"],
            resent_from=row["resent_from"],
            spool_available=bool(row["spool_path"]),
            delivered_at=row["delivered_at"],
            next_attempt_at=row["next_attempt_at"],
        )
