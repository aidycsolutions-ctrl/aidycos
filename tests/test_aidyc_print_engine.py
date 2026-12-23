"""Motor de AidyC Print con CUPS simulado: estados, formatos, reintentos,
idempotencia, caducidad, cancelación, reenvío y reinicio."""

from __future__ import annotations

import unittest

from aidyc_print_fakes import SERVER_ID, EngineHarness, FakeCups, queue

from aidyc_print import escpos
from aidyc_print.cups_local import (
    JOB_ABORTED,
    JOB_CANCELED,
    JOB_COMPLETED,
    JOB_PROCESSING,
    JOB_STOPPED,
    CupsRejected,
)
from aidyc_print.models import FORMAT_ESCPOS, FORMAT_PDF, FORMAT_TEXT, JobState, PrintError

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
ESCPOS = b"\x1b@Factura FACT-1\nTotal 10.00\n"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.h = EngineHarness()

    def tearDown(self) -> None:
        self.h.close()

    def state(self, job_id: str) -> JobState:
        return self.h.store.get(job_id).state


class LifecycleTests(Base):
    def test_pdf_goes_through_all_states(self) -> None:
        job, created = self.h.submit(PDF, category="factura", title="Factura 1")
        self.assertTrue(created)
        self.assertIs(job.state, JobState.RECIBIDO)

        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.EN_COLA)
        cups_job = self.h.cups.jobs[job.cups_job_id]
        self.assertEqual(cups_job.data, PDF)
        self.assertEqual(cups_job.document_format, FORMAT_PDF)
        self.assertFalse(cups_job.raw)
        self.assertTrue(cups_job.title.startswith(f"aidyc:{job.job_id}"))

        self.h.cups.set_state(job.cups_job_id, JOB_PROCESSING)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.IMPRIMIENDO)

        self.h.cups.set_state(job.cups_job_id, JOB_COMPLETED)
        self.h.engine.run_once()
        done = self.h.store.get(job.job_id)
        self.assertIs(done.state, JobState.COMPLETADO)
        self.assertIsNotNone(done.finished_at)
        history = [e.to_state for e in self.h.store.events(job.job_id)]
        self.assertEqual(
            history,
            [JobState.RECIBIDO, JobState.EN_COLA, JobState.IMPRIMIENDO, JobState.COMPLETADO],
        )

    def test_idle_engine_sleeps_until_woken(self) -> None:
        self.assertIsNone(self.h.engine.run_once())

    def test_polls_only_while_jobs_are_at_cups(self) -> None:
        job, _ = self.h.submit(PDF)
        self.assertEqual(self.h.engine.run_once(), self.h.config.poll_interval_s)
        self.h.cups.set_state(self.h.store.get(job.job_id).cups_job_id, JOB_COMPLETED)
        self.assertIsNone(self.h.engine.run_once())

    def test_stopped_printer_keeps_job_queued_with_message(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        cups_id = self.h.store.get(job.job_id).cups_job_id
        self.h.cups.set_state(cups_id, JOB_STOPPED, "Sin papel", ("media-empty-error",))
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.EN_COLA)
        self.assertIn("Sin papel", job.printer_message)
        self.assertIn("media-empty-error", job.printer_message)

    def test_aborted_by_cups_is_a_final_error(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.set_state(self.h.store.get(job.job_id).cups_job_id, JOB_ABORTED, "filtro falló")
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.ERROR)
        self.assertFalse(job.retryable)
        self.assertEqual(job.error_code, "cups_aborted")

    def test_canceled_from_cups_is_recorded(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.set_state(self.h.store.get(job.job_id).cups_job_id, JOB_CANCELED)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.CANCELADO)

    def test_job_purged_by_cups_is_not_reported_as_printed(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.purged.add(self.h.store.get(job.job_id).cups_job_id)
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.ERROR)
        self.assertEqual(job.error_code, "cups_job_lost")
        self.assertIn("no se puede saber", job.error_message)


class FormatTests(Base):
    def test_escpos_to_raw_ticket_queue_is_sent_byte_for_byte(self) -> None:
        job, _ = self.h.submit(ESCPOS, printer="Tickets")
        self.assertEqual(job.format, FORMAT_ESCPOS)
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id]
        self.assertEqual(sent.data, ESCPOS)
        self.assertTrue(sent.raw)

    def test_escpos_cut_and_drawer_are_appended_only_when_asked(self) -> None:
        job, _ = self.h.submit(ESCPOS, printer="Tickets", options={"cut": True, "drawer": True})
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id].data
        self.assertTrue(sent.startswith(ESCPOS))
        self.assertTrue(sent.endswith(escpos.CUT + escpos.DRAWER_PULSE))
        # Mismo pulso que aidycos-cajon.
        self.assertEqual(escpos.DRAWER_PULSE, bytes((0x1B, 0x70, 0x00, 0x19, 0xFA)))

    def test_text_to_ticket_queue_becomes_escpos_with_cut(self) -> None:
        job, _ = self.h.submit("Café con leche  1.50\n".encode("utf-8"), printer="Tickets")
        self.assertEqual(job.format, FORMAT_ESCPOS)
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id].data
        self.assertTrue(sent.startswith(escpos.INIT))
        self.assertIn("Café".encode("cp850"), sent)
        self.assertTrue(sent.endswith(escpos.CUT))

    def test_pdf_to_raw_ticket_queue_is_rejected(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, printer="Tickets")
        self.assertEqual(ctx.exception.status, 415)

    def test_escpos_to_office_printer_is_rejected(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(ESCPOS, printer="HP_Smart_Tank_WiFi")
        self.assertEqual(ctx.exception.status, 415)

    def test_escpos_to_thermal_with_driver_goes_raw(self) -> None:
        job, _ = self.h.submit(ESCPOS, printer="Xprinter_XP58")
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id]
        self.assertTrue(sent.raw)
        self.assertEqual(sent.data, ESCPOS)

    def test_text_to_office_printer_is_left_to_cups(self) -> None:
        job, _ = self.h.submit(b"Hola\n")
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id]
        self.assertEqual(sent.document_format, FORMAT_TEXT)
        self.assertEqual(sent.data, b"Hola\n")

    def test_cut_on_office_printer_is_invalid(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, options={"cut": True})
        self.assertEqual(ctx.exception.status, 422)

    def test_copies_go_to_cups_for_documents(self) -> None:
        job, _ = self.h.submit(PDF, options={"copies": 2, "sides": "two-sided-long-edge"})
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id]
        self.assertEqual(sent.options, {"copies": "2", "sides": "two-sided-long-edge"})
        self.assertEqual(sent.data, PDF)

    def test_unknown_options_and_format_are_rejected(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, options={"color": "rojo"})
        self.assertEqual(ctx.exception.status, 422)
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, format="application/zip")
        self.assertEqual(ctx.exception.status, 415)

    def test_size_limits(self) -> None:
        small = EngineHarness(max_document_bytes=10, max_escpos_bytes=5)
        try:
            with self.assertRaises(PrintError) as ctx:
                small.submit(PDF)
            self.assertEqual(ctx.exception.status, 413)
            with self.assertRaises(PrintError) as ctx:
                small.submit(b"\x1b@123456", printer="Tickets")
            self.assertEqual(ctx.exception.status, 413)
            self.assertEqual(list((small.dir / "spool").iterdir()), [])
        finally:
            small.close()

    def test_empty_document_is_rejected(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(b"")
        self.assertEqual(ctx.exception.status, 422)

    def test_default_category_depends_on_printer(self) -> None:
        ticket, _ = self.h.submit(ESCPOS, printer="Tickets")
        doc, _ = self.h.submit(PDF)
        self.assertEqual(ticket.category.value, "ticket")
        self.assertEqual(doc.category.value, "documento")

    def test_unknown_and_remote_printers(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, printer="NoExiste")
        self.assertEqual(ctx.exception.code, "printer_not_found")
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF, printer="99999999-0000-0000-0000-000000000000/Tickets")
        self.assertEqual(ctx.exception.code, "remote_printer_unavailable")
        job, _ = self.h.submit(PDF, printer=f"{SERVER_ID}/HP_Smart_Tank_WiFi")
        self.assertEqual(job.queue, "HP_Smart_Tank_WiFi")


class IdempotencyTests(Base):
    def test_same_key_returns_same_job_and_prints_once(self) -> None:
        first, created1 = self.h.submit(PDF, idempotency_key="FACT-1")
        second, created2 = self.h.submit(PDF, idempotency_key="FACT-1")
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(first.job_id, second.job_id)
        self.h.engine.run_once()
        self.h.engine.run_once()
        self.assertEqual(len(self.h.cups.jobs), 1)

    def test_same_job_id_returns_same_job(self) -> None:
        job_id = "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b"
        first, _ = self.h.submit(PDF, job_id=job_id)
        second, created = self.h.submit(PDF, job_id=job_id)
        self.assertFalse(created)
        self.assertEqual(first.job_id, second.job_id)

    def test_same_key_with_other_content_is_a_conflict(self) -> None:
        self.h.submit(PDF, idempotency_key="FACT-1")
        with self.assertRaises(PrintError) as ctx:
            self.h.submit(PDF + b"x", idempotency_key="FACT-1")
        self.assertEqual(ctx.exception.status, 409)

    def test_idempotency_survives_restart(self) -> None:
        first, _ = self.h.submit(PDF, idempotency_key="FACT-1")
        self.h.engine.run_once()
        self.h.restart()
        again, created = self.h.submit(PDF, idempotency_key="FACT-1")
        self.assertFalse(created)
        self.assertEqual(again.job_id, first.job_id)
        self.h.engine.run_once()
        self.assertEqual(len(self.h.cups.jobs), 1)

    def test_duplicate_is_answered_even_if_printer_disappeared(self) -> None:
        first, _ = self.h.submit(PDF, idempotency_key="FACT-1")
        self.h.cups.queues = [q for q in self.h.cups.queues if q.name != "HP_Smart_Tank_WiFi"]
        again, created = self.h.submit(PDF, idempotency_key="FACT-1")
        self.assertFalse(created)
        self.assertEqual(again.job_id, first.job_id)

    def test_duplicates_leave_no_extra_spool_files(self) -> None:
        self.h.submit(PDF, idempotency_key="FACT-1")
        self.h.submit(PDF, idempotency_key="FACT-1")
        files = [p.name for p in (self.h.dir / "spool").iterdir()]
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".job"))

    def test_lost_cups_response_is_reconciled_not_resent(self) -> None:
        # CUPS acepta el trabajo pero la respuesta no llega.
        self.h.cups.lose_response_once = True
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.RECIBIDO)
        self.assertEqual(len(self.h.cups.jobs), 1)
        self.h.clock.advance(10)
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.EN_COLA)
        self.assertEqual(len(self.h.cups.jobs), 1, "no debe enviarse dos veces")
        self.assertEqual(job.cups_job_id, next(iter(self.h.cups.jobs)))

    def test_crash_after_cups_accepted_is_reconciled_after_restart(self) -> None:
        job, _ = self.h.submit(PDF)
        # Simula: se guardó cups_submit_started_at, CUPS lo aceptó y el proceso murió
        # antes de guardar el id de CUPS.
        self.h.store.update_fields(job.job_id, cups_submit_started_at=self.h.clock())
        spool = self.h.store.spool_path(job.job_id)
        self.h.cups.submit("HP_Smart_Tank_WiFi", spool, title=f"aidyc:{job.job_id} x",
                           document_format=FORMAT_PDF, raw=False, options={})
        self.h.restart()
        self.h.engine.run_once()
        self.assertEqual(len(self.h.cups.jobs), 1)
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)
        details = " ".join(e.detail for e in self.h.store.events(job.job_id))
        self.assertIn("no se reenvía", details)


class RetryTests(Base):
    def test_cups_down_keeps_job_and_retries_until_it_comes_back(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(PDF)
        delay = self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.RECIBIDO)
        self.assertEqual(job.error_code, "cups_unavailable")
        self.assertAlmostEqual(delay, self.h.config.retry_backoff_s[0], places=3)

        self.h.clock.advance(1)
        self.h.engine.run_once()
        self.assertEqual(self.h.store.get(job.job_id).attempts, 1, "no reintenta antes de tiempo")

        self.h.cups.unavailable = False
        self.h.clock.advance(5)
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.EN_COLA)
        self.assertIsNone(job.error_code)
        self.assertEqual(len(self.h.cups.jobs), 1)

    def test_cups_down_since_boot_rejects_with_503(self) -> None:
        h = EngineHarness(FakeCups(unavailable=True))
        try:
            with self.assertRaises(PrintError) as ctx:
                h.submit(PDF)
            self.assertEqual(ctx.exception.status, 503)
        finally:
            h.close()

    def test_last_known_printers_survive_restart_while_cups_is_down(self) -> None:
        self.h.cups.unavailable = True
        self.h.restart()
        job, created = self.h.submit(ESCPOS, printer="Tickets")
        self.assertTrue(created)
        self.assertEqual(job.format, FORMAT_ESCPOS)
        self.h.cups.unavailable = False
        self.h.clock.advance(5)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)

    def test_backoff_grows_and_caps(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(PDF)
        delays = []
        for _ in range(7):
            delays.append(round(self.h.engine.run_once()))
            self.h.clock.advance(delays[-1])
        self.assertEqual(delays, [2, 5, 15, 30, 60, 60, 60])
        # Un solo aviso en el historial, no uno por intento.
        notes = [e for e in self.h.store.events(job.job_id) if "reintentará" in e.detail]
        self.assertEqual(len(notes), 1)

    def test_retryable_rejection_is_retried(self) -> None:
        self.h.cups.submit_errors.append(CupsRejected("not-accepting-jobs", retryable=True))
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.RECIBIDO)
        self.h.clock.advance(3)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)

    def test_definitive_rejection_is_an_error_that_can_be_resent(self) -> None:
        self.h.cups.submit_errors.append(CupsRejected("document-format-not-supported", retryable=False))
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.ERROR)
        self.assertEqual(job.error_code, "cups_rejected")
        self.assertTrue(job.to_dict()["can_resend"])

    def test_cups_unavailable_while_polling_changes_nothing(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.unavailable = True
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)


class ExpiryTests(Base):
    def test_ticket_expires_after_two_hours_and_is_kept(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(ESCPOS, printer="Tickets", category="comanda")
        self.h.engine.run_once()
        self.h.clock.advance(2 * 3600 - 1)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.RECIBIDO)
        self.h.clock.advance(2)
        self.h.engine.run_once()
        job = self.h.store.get(job.job_id)
        self.assertIs(job.state, JobState.EXPIRADO)
        self.assertEqual(job.error_code, "expired")
        self.assertIn("2 h", job.error_message)
        self.assertIn("CUPS no responde", job.error_message)
        self.assertIsNotNone(job.finished_at)
        event = self.h.store.events(job.job_id)[-1]
        self.assertIs(event.to_state, JobState.EXPIRADO)
        self.assertIn("CAJA PRINCIPAL", event.detail)
        self.assertIn("cajero", event.detail)
        self.assertTrue(job.to_dict()["can_resend"])
        self.assertEqual(len(self.h.cups.jobs), 0)

    def test_invoice_waits_24_hours(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(PDF, category="factura")
        self.h.clock.advance(23 * 3600)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.RECIBIDO)
        self.h.clock.advance(3600 + 1)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.EXPIRADO)

    def test_job_already_in_cups_never_expires(self) -> None:
        job, _ = self.h.submit(ESCPOS, printer="Tickets")
        self.h.engine.run_once()
        self.h.clock.advance(10 * 3600)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)

    def test_ambiguous_job_is_not_expired_while_cups_cannot_confirm(self) -> None:
        self.h.cups.lose_response_once = True
        job, _ = self.h.submit(ESCPOS, printer="Tickets")
        self.h.engine.run_once()
        self.h.cups.unavailable = True
        self.h.clock.advance(3 * 3600)
        self.h.engine.run_once()
        self.assertIs(self.state(job.job_id), JobState.RECIBIDO)
        self.h.cups.unavailable = False
        self.h.engine.run_once()
        # Estaba en CUPS: se adopta, no se declara vencido.
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)
        self.assertEqual(len(self.h.cups.jobs), 1)

    def test_expired_job_survives_restart(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(ESCPOS, printer="Tickets")
        self.h.clock.advance(3 * 3600)
        self.h.engine.run_once()
        self.h.restart()
        listed = self.h.store.list_jobs(states=[JobState.EXPIRADO])
        self.assertEqual([j.job_id for j in listed], [job.job_id])

    def test_configured_expiry(self) -> None:
        from aidyc_print.models import Category

        h = EngineHarness(expiry_s={c: 60 for c in Category})
        try:
            h.cups.unavailable = True
            job, _ = h.submit(PDF)
            h.clock.advance(61)
            h.engine.run_once()
            self.assertIs(h.store.get(job.job_id).state, JobState.EXPIRADO)
        finally:
            h.close()


class CancelResendTests(Base):
    def test_cancel_before_cups(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(PDF)
        canceled = self.h.engine.cancel(job.job_id, by_user="encargado")
        self.assertIs(canceled.state, JobState.CANCELADO)
        self.h.cups.unavailable = False
        self.h.clock.advance(100)
        self.h.engine.run_once()
        self.assertEqual(len(self.h.cups.jobs), 0)
        self.assertIn("encargado", self.h.store.events(job.job_id)[-1].detail)

    def test_cancel_in_cups_cancels_the_cups_job(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        cups_id = self.h.store.get(job.job_id).cups_job_id
        self.h.engine.cancel(job.job_id)
        self.assertEqual(self.h.cups.jobs[cups_id].state, JOB_CANCELED)
        self.assertIs(self.state(job.job_id), JobState.CANCELADO)

    def test_cancel_finished_job_is_a_conflict(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.set_state(self.h.store.get(job.job_id).cups_job_id, JOB_COMPLETED)
        self.h.engine.run_once()
        with self.assertRaises(PrintError) as ctx:
            self.h.engine.cancel(job.job_id)
        self.assertEqual(ctx.exception.status, 409)

    def test_cancel_when_cups_is_down_reports_503(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.unavailable = True
        with self.assertRaises(PrintError) as ctx:
            self.h.engine.cancel(job.job_id)
        self.assertEqual(ctx.exception.status, 503)
        self.assertIs(self.state(job.job_id), JobState.EN_COLA)

    def test_resend_expired_job_creates_linked_new_job(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(ESCPOS, printer="Tickets", options={"cut": True}, idempotency_key="T-9")
        self.h.clock.advance(3 * 3600)
        self.h.engine.run_once()
        self.h.cups.unavailable = False
        new = self.h.engine.resend(job.job_id, origin_user="encargado")
        self.assertNotEqual(new.job_id, job.job_id)
        self.assertEqual(new.resent_from, job.job_id)
        self.assertIsNone(new.idempotency_key)
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(new.job_id).cups_job_id].data
        # El corte no se duplica: el documento guardado ya lo llevaba.
        self.assertEqual(sent, ESCPOS + escpos.CUT)
        self.assertIs(self.state(job.job_id), JobState.EXPIRADO)
        self.assertIn(new.job_id, self.h.store.events(job.job_id)[-1].detail)

    def test_resend_is_refused_for_active_or_completed_jobs(self) -> None:
        job, _ = self.h.submit(PDF)
        with self.assertRaises(PrintError) as ctx:
            self.h.engine.resend(job.job_id)
        self.assertEqual(ctx.exception.status, 409)

    def test_resend_after_spool_retention_says_document_is_gone(self) -> None:
        self.h.cups.unavailable = True
        job, _ = self.h.submit(PDF)
        self.h.engine.cancel(job.job_id)
        self.h.clock.advance(self.h.config.spool_retention_s + 1000)
        self.h.engine.run_once()
        kept = self.h.store.get(job.job_id)
        self.assertIsNotNone(kept, "el registro no se borra nunca")
        self.assertFalse(kept.spool_available)
        with self.assertRaises(PrintError) as ctx:
            self.h.engine.resend(job.job_id)
        self.assertEqual(ctx.exception.status, 410)

    def test_completed_job_spool_is_removed_but_record_kept(self) -> None:
        job, _ = self.h.submit(PDF)
        self.h.engine.run_once()
        self.h.cups.set_state(self.h.store.get(job.job_id).cups_job_id, JOB_COMPLETED)
        self.h.engine.run_once()
        self.h.clock.advance(601)
        self.h.engine.run_once()
        self.assertEqual(list((self.h.dir / "spool").iterdir()), [])
        self.assertIs(self.state(job.job_id), JobState.COMPLETADO)

    def test_test_page_on_ticket_queue_is_escpos(self) -> None:
        job = self.h.engine.test_page("Tickets", origin_user="admin")
        self.h.engine.run_once()
        sent = self.h.cups.jobs[self.h.store.get(job.job_id).cups_job_id]
        self.assertTrue(sent.raw)
        self.assertIn(b"AidyC Print", sent.data)
        self.assertTrue(sent.data.endswith(escpos.CUT))


class PrinterInfoTests(Base):
    def test_existing_setup_is_classified(self) -> None:
        cups = FakeCups(
            queues=[
                queue("HP_Smart_Tank_585", uri="ipp://localhost:60000/ipp/print", shared=True),
                queue("HP_Smart_Tank_WiFi", uri="ipp://HP644ED794640E.local:631/ipp/print", default=True),
                queue(
                    "Tickets",
                    make_model="Local Raw Printer",
                    uri="dnssd://Tickets%20%40%20YurlePC._ipp._tcp.local/cups?uuid=9e78",
                    shared=True,
                ),
                queue(
                    "Xprinter_XP58",
                    make_model="J-speed XP-58",
                    uri="usb://YICHIP3121/POS-58%20Printer?serial=B1",
                    shared=True,
                ),
            ]
        )
        h = EngineHarness(cups)
        try:
            info = {p.queue: p for p in h.engine.printers()}
            self.assertEqual(info["HP_Smart_Tank_585"].connection, "usb")
            self.assertEqual(info["HP_Smart_Tank_WiFi"].connection, "network")
            self.assertTrue(info["HP_Smart_Tank_WiFi"].is_system_default)
            self.assertEqual(info["Tickets"].connection, "remote-cups")
            self.assertTrue(info["Tickets"].escpos)
            self.assertEqual(info["Tickets"].width_mm, 58)
            self.assertFalse(info["Xprinter_XP58"].escpos)
            self.assertIn(FORMAT_ESCPOS, info["Xprinter_XP58"].formats)
            self.assertNotIn(FORMAT_ESCPOS, info["HP_Smart_Tank_WiFi"].formats)
            self.assertEqual(info["Tickets"].printer_id, f"{SERVER_ID}/Tickets")

            warnings = {w["printer"] for w in h.engine.status()["warnings"]}
            self.assertEqual(warnings, {"HP_Smart_Tank_585", "Xprinter_XP58"})
        finally:
            h.close()

    def test_config_override_marks_escpos_queue(self) -> None:
        from aidyc_print.config import PrinterOverride

        h = EngineHarness(printers={"Caja80": PrinterOverride(escpos=True, width_mm=80)})
        h.cups.queues.append(queue("Caja80", make_model="Generic", uri="socket://192.168.1.50:9100"))
        try:
            info = {p.queue: p for p in h.engine.printers()}
            self.assertTrue(info["Caja80"].escpos)
            self.assertEqual(info["Caja80"].width_mm, 80)
        finally:
            h.close()

    def test_cups_down_is_503_and_status_still_answers(self) -> None:
        self.h.cups.unavailable = True
        with self.assertRaises(PrintError) as ctx:
            self.h.engine.printers()
        self.assertEqual(ctx.exception.status, 503)
        self.assertFalse(self.h.engine.status()["cups"]["reachable"])


if __name__ == "__main__":
    unittest.main()
