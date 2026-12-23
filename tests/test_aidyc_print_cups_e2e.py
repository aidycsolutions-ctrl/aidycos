"""Prueba contra el CUPS real del equipo, con una impresora simulada.

Solo corre con ``AIDYC_PRINT_E2E=1`` y un usuario del grupo ``lpadmin``.
Crea colas temporales ``AidyCPrint_Prueba_*`` (raw, ``socket://127.0.0.1:<puerto>``)
que entregan los bytes a un servidor TCP de la propia prueba, y las borra al
terminar. Comprueba además que las colas existentes quedan exactamente igual.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from aidyc_print_fakes import SERVER_ID

from aidyc_print import escpos
from aidyc_print.config import Config
from aidyc_print.cups_local import PycupsBackend
from aidyc_print.engine import PrintEngine
from aidyc_print.models import JobState, PrintError
from aidyc_print.store import Store

ENABLED = os.environ.get("AIDYC_PRINT_E2E") == "1"


class PrinterSink:
    """Impresora simulada: guarda lo que CUPS le envía por socket://."""

    def __init__(self) -> None:
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(5)
        self.port = self.server.getsockname()[1]
        self.received: list[bytes] = []
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                chunks = []
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                self.received.append(b"".join(chunks))

    def close(self) -> None:
        self.server.close()


def tool(name: str) -> str:
    """Las herramientas de CUPS viven en /usr/sbin, que no siempre está en PATH."""
    found = shutil.which(name)
    if found:
        return found
    for folder in ("/usr/sbin", "/sbin", "/usr/bin"):
        candidate = Path(folder) / name
        if candidate.is_file():
            return str(candidate)
    return name


def lpadmin(*args: str) -> None:
    subprocess.run([tool("lpadmin"), *args], check=True, capture_output=True, text=True, timeout=30)


def snapshot(backend: PycupsBackend) -> list[tuple]:
    return sorted(
        (q.name, q.device_uri, q.make_model, q.is_default, q.is_shared)
        for q in backend.list_queues()
        if not q.name.startswith("AidyCPrint_Prueba_")
    )


@unittest.skipUnless(ENABLED, "prueba con CUPS real: exporta AIDYC_PRINT_E2E=1")
class RealCupsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend = PycupsBackend()
        cls.before = snapshot(cls.backend)
        cls.sink = PrinterSink()
        suffix = secrets.token_hex(3)
        cls.queue = f"AidyCPrint_Prueba_{suffix}"
        cls.held_queue = f"AidyCPrint_Prueba_parada_{suffix}"
        uri = f"socket://127.0.0.1:{cls.sink.port}"
        lpadmin("-p", cls.queue, "-v", uri, "-m", "raw", "-E")
        lpadmin("-p", cls.held_queue, "-v", uri, "-m", "raw", "-E")
        subprocess.run([tool("cupsdisable"), cls.held_queue], check=True, timeout=30)

    @classmethod
    def tearDownClass(cls) -> None:
        for name in (cls.queue, cls.held_queue):
            subprocess.run([tool("cancel"), "-a", name], capture_output=True, timeout=30)
            subprocess.run([tool("lpadmin"), "-x", name], capture_output=True, timeout=30)
        cls.sink.close()
        after = snapshot(cls.backend)
        assert after == cls.before, f"las colas existentes cambiaron:\n{cls.before}\n{after}"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.store = Store(base / "db.sqlite")
        self.engine = PrintEngine(
            Config(server_id=SERVER_ID, display_name="PRUEBA", poll_interval_s=0.2),
            self.store,
            self.backend,
            base / "spool",
        )

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def run_until(self, job_id: str, states: set[JobState], timeout: float = 30.0) -> JobState:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.engine.run_once()
            state = self.store.get(job_id).state
            if state in states:
                return state
            time.sleep(0.2)
        return self.store.get(job_id).state

    def test_queue_is_detected_as_escpos(self) -> None:
        info = {p.queue: p for p in self.engine.printers()}
        self.assertTrue(info[self.queue].escpos)
        self.assertEqual(info[self.queue].connection, "network")

    def test_escpos_reaches_printer_byte_for_byte(self) -> None:
        data = b"\x1b@AidyC Print E2E " + secrets.token_hex(4).encode() + b"\n"
        job, _ = self.engine.submit(self.engine.spool_bytes(data), printer=self.queue,
                                    options={"cut": True})
        final = self.run_until(job.job_id, {JobState.COMPLETADO, JobState.ERROR})
        self.assertIs(final, JobState.COMPLETADO, self.store.get(job.job_id).error_message)
        expected = data + escpos.CUT
        deadline = time.monotonic() + 5
        while expected not in self.sink.received and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertIn(expected, self.sink.received)
        states = [e.to_state for e in self.store.events(job.job_id)]
        self.assertEqual(states[0], JobState.RECIBIDO)
        self.assertIn(JobState.EN_COLA, states)
        self.assertEqual(states[-1], JobState.COMPLETADO)

    def test_pdf_to_raw_queue_is_refused_before_cups(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.engine.submit(self.engine.spool_bytes(b"%PDF-1.4\n%%EOF\n"), printer=self.queue)
        self.assertEqual(ctx.exception.status, 415)

    def test_cancel_job_waiting_in_stopped_queue(self) -> None:
        job, _ = self.engine.submit(self.engine.spool_bytes(b"\x1b@parada\n"), printer=self.held_queue)
        self.assertIs(self.run_until(job.job_id, {JobState.EN_COLA}), JobState.EN_COLA)
        cups_id = self.store.get(job.job_id).cups_job_id
        self.engine.cancel(job.job_id, by_user="e2e")
        self.assertIs(self.store.get(job.job_id).state, JobState.CANCELADO)
        status = self.backend.job_status(cups_id)
        self.assertIn(status.state, (7, 8))  # canceled (o aborted en CUPS antiguos)

    def test_reconciles_job_already_in_real_cups(self) -> None:
        job, _ = self.engine.submit(self.engine.spool_bytes(b"\x1b@reconciliar\n"), printer=self.held_queue)
        spool = self.store.spool_path(job.job_id)
        cups_id = self.backend.submit(self.held_queue, spool, title=f"aidyc:{job.job_id} prueba",
                                      document_format=None, raw=True, options={})
        self.store.update_fields(job.job_id, cups_submit_started_at=time.time())
        self.engine.run_once()
        adopted = self.store.get(job.job_id)
        self.assertIs(adopted.state, JobState.EN_COLA)
        self.assertEqual(adopted.cups_job_id, cups_id)
        self.engine.cancel(job.job_id)


if __name__ == "__main__":
    unittest.main()
