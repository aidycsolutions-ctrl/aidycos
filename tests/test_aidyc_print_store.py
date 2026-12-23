"""Cola persistente SQLite de AidyC Print."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from aidyc_print_fakes import SERVER_ID, FakeClock

from aidyc_print.config import ensure_server_id, load_config
from aidyc_print.models import Category, Direction, JobState, PrintError, can_transition
from aidyc_print.store import SCHEMA_VERSION, Store


def record(job_id: str = "a", **overrides):
    base = {
        "job_id": job_id,
        "direction": Direction.LOCAL,
        "origin_id": SERVER_ID,
        "origin_name": "CAJA",
        "origin_user": "cajero",
        "printer_id": f"{SERVER_ID}/Tickets",
        "queue": "Tickets",
        "format": "application/pdf",
        "category": Category.FACTURA,
        "title": "Factura",
        "idempotency_key": None,
        "sha256": "abc",
        "size": 3,
        "options": {"copies": 1},
        "state": JobState.RECIBIDO,
        "expires_at": 9e12,
        "spool_path": "/tmp/x",
    }
    base.update(overrides)
    return base


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "db.sqlite"
        self.clock = FakeClock()
        self.store = Store(self.path, clock=self.clock)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_schema_and_durability_settings(self) -> None:
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            conn.close()
        self.assertEqual(self.store._conn.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL

    def test_reopening_does_not_migrate_again_or_lose_jobs(self) -> None:
        self.store.insert_job(record("a", idempotency_key="K1"))
        self.store.close()
        self.store = Store(self.path, clock=self.clock)
        self.assertEqual(self.store.schema_version(), SCHEMA_VERSION)
        self.assertIsNotNone(self.store.get("a"))
        job, created = self.store.insert_job(record("b", idempotency_key="K1"))
        self.assertFalse(created)
        self.assertEqual(job.job_id, "a")

    def test_newer_schema_is_refused(self) -> None:
        self.store._conn.execute("UPDATE schema_version SET version = 99")
        self.store.close()
        with self.assertRaises(RuntimeError):
            Store(self.path)
        self.store = Store.__new__(Store)  # tearDown
        self.store.close = lambda: None

    def test_unique_key_is_per_origin(self) -> None:
        self.store.insert_job(record("a", idempotency_key="K1"))
        _, created = self.store.insert_job(record("b", idempotency_key="K1", origin_id="otro-equipo"))
        self.assertTrue(created)

    def test_conflicting_duplicate_is_refused_and_original_kept(self) -> None:
        self.store.insert_job(record("a", idempotency_key="K1"))
        with self.assertRaises(PrintError) as ctx:
            self.store.insert_job(record("b", idempotency_key="K1", sha256="otro"))
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.store.get("a").sha256, "abc")
        self.assertIsNone(self.store.get("b"))

    def test_transitions_are_validated_and_logged(self) -> None:
        self.store.insert_job(record("a"))
        self.store.transition("a", JobState.EN_COLA, cups_job_id=5, detail="cups")
        with self.assertRaises(PrintError):
            self.store.transition("a", JobState.EXPIRADO)  # ya está en CUPS
        self.store.transition("a", JobState.COMPLETADO)
        with self.assertRaises(PrintError):
            self.store.transition("a", JobState.CANCELADO)
        states = [(e.from_state, e.to_state) for e in self.store.events("a")]
        self.assertEqual(
            states,
            [
                (None, JobState.RECIBIDO),
                (JobState.RECIBIDO, JobState.EN_COLA),
                (JobState.EN_COLA, JobState.COMPLETADO),
            ],
        )

    def test_expected_state_is_compare_and_set(self) -> None:
        self.store.insert_job(record("a"))
        with self.assertRaises(PrintError) as ctx:
            self.store.transition("a", JobState.CANCELADO, expected=[JobState.EN_COLA])
        self.assertEqual(ctx.exception.status, 409)
        self.assertIs(self.store.get("a").state, JobState.RECIBIDO)

    def test_definitive_error_cannot_be_retried(self) -> None:
        self.store.insert_job(record("a"))
        self.store.transition("a", JobState.ERROR, retryable=0)
        with self.assertRaises(PrintError):
            self.store.transition("a", JobState.RECIBIDO)

    def test_only_known_fields_can_change(self) -> None:
        self.store.insert_job(record("a"))
        with self.assertRaises(ValueError):
            self.store.update_fields("a", sha256="x")
        with self.assertRaises(ValueError):
            self.store.transition("a", JobState.EN_COLA, queue="otra")

    def test_expirable_excludes_jobs_already_in_cups(self) -> None:
        self.store.insert_job(record("a", expires_at=10))
        self.store.insert_job(record("b", expires_at=10))
        self.store.transition("b", JobState.EN_COLA, cups_job_id=1)
        self.assertEqual([j.job_id for j in self.store.expirable(20)], ["a"])

    def test_list_filters(self) -> None:
        self.store.insert_job(record("a"))
        self.clock.advance(1)
        self.store.insert_job(record("b"))
        self.store.transition("b", JobState.CANCELADO)
        self.assertEqual([j.job_id for j in self.store.list_jobs()], ["b", "a"])
        self.assertEqual([j.job_id for j in self.store.list_jobs(states=[JobState.CANCELADO])], ["b"])
        self.assertEqual(self.store.counts(), {"RECIBIDO": 1, "CANCELADO": 1})

    def test_state_machine_has_no_way_out_of_final_states(self) -> None:
        for final in (JobState.COMPLETADO, JobState.CANCELADO, JobState.EXPIRADO):
            for target in JobState:
                self.assertFalse(can_transition(final, target), f"{final}→{target}")
        self.assertFalse(can_transition(JobState.EN_COLA, JobState.EXPIRADO))
        self.assertTrue(can_transition(JobState.RECIBIDO, JobState.EXPIRADO))


class ConfigTests(unittest.TestCase):
    def test_server_id_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = ensure_server_id(Path(tmp))
            self.assertEqual(ensure_server_id(Path(tmp)), first)

    def test_defaults_without_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "etc", Path(tmp) / "state")
            self.assertEqual(cfg.expiry_s[Category.TICKET], 2 * 3600)
            self.assertEqual(cfg.expiry_s[Category.COMANDA], 2 * 3600)
            self.assertEqual(cfg.expiry_s[Category.FACTURA], 24 * 3600)
            self.assertEqual(cfg.expiry_s[Category.DOCUMENTO], 24 * 3600)
            self.assertEqual(cfg.max_document_bytes, 20 * 1024 * 1024)

    def test_values_and_invalid_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            etc.mkdir()
            (etc / "config.toml").write_text(
                'display_name = "CAJA PRINCIPAL"\n'
                "[expiry_hours]\nticket = 1\nfactura = -3\n"
                "[limits]\nmax_document_mb = 5\n"
                '[printers.Tickets]\nescpos = true\nwidth_mm = 80\ncodepage = "cp437"\n'
                "[printers.Mala]\nwidth_mm = 99\n",
                encoding="utf-8",
            )
            cfg = load_config(etc, Path(tmp) / "state")
            self.assertEqual(cfg.display_name, "CAJA PRINCIPAL")
            self.assertEqual(cfg.expiry_s[Category.TICKET], 3600)
            self.assertEqual(cfg.expiry_s[Category.FACTURA], 24 * 3600)  # inválido → por defecto
            self.assertEqual(cfg.max_document_bytes, 5 * 1024 * 1024)
            self.assertEqual(cfg.printer_override("Tickets").width_mm, 80)
            self.assertIsNone(cfg.printer_override("Mala").width_mm)

    def test_broken_file_does_not_stop_the_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            etc.mkdir()
            (etc / "config.toml").write_text("esto no es toml = = =", encoding="utf-8")
            cfg = load_config(etc, Path(tmp) / "state")
            self.assertEqual(cfg.expiry_s[Category.TICKET], 2 * 3600)


if __name__ == "__main__":
    unittest.main()
