"""AidyC Print, Fase 3: la red falla en cada punto posible y nada se imprime dos veces.

Entre los dos equipos hay un proxy TCP (``FlakyProxy``) que, conexión a
conexión, puede:

* ``refuse``: cerrar nada más aceptar (no llega ni el TLS);
* ``cut_upload``: cortar a mitad del documento;
* ``drop_response``: dejar llegar la petición entera y perder la respuesta
  (el caso que provoca dobles impresiones en sistemas ingenuos);
* ``slow_response``: retrasar la respuesta más allá del tiempo de espera.
"""

from __future__ import annotations

import select
import socket
import threading
import time
import unittest

from aidyc_print_fakes import FakeCups
from test_aidyc_print_lan import CLIENT_ID, SERVER_ID, Peer, free_port

from aidyc_print.cups_local import JOB_COMPLETED
from aidyc_print.lan_client import LanClient, RemoteError, RemoteUnavailable
from aidyc_print.models import Direction, JobState, PrintError

DOC = b"Ticket de prueba\n" + b"x" * 64 * 1024  # bastante para cortar a mitad
REQUEST_SENT = 50_000  # bytes de subida a partir de los cuales la petición ya está casi entera
CUT_AT = 20_000


class FlakyProxy:
    def __init__(self, target_port: int) -> None:
        self.target_port = target_port
        self.modes: list[str] = []
        self.connections = 0
        self.delay = 1.0
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self._closed = threading.Event()
        self._threads: list[threading.Thread] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        self._sock.close()
        for thread in self._threads:
            thread.join(5)

    def _accept(self) -> None:
        while not self._closed.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            self.connections += 1
            mode = self.modes.pop(0) if self.modes else "pass"
            thread = threading.Thread(target=self._handle, args=(conn, mode), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _handle(self, client: socket.socket, mode: str) -> None:
        if mode == "refuse":
            client.close()
            return
        try:
            upstream = socket.create_connection(("127.0.0.1", self.target_port), timeout=5)
        except OSError:
            client.close()
            return
        up = 0
        try:
            while not self._closed.is_set():
                ready, _, _ = select.select([client, upstream], [], [], 0.1)
                for sock in ready:
                    data = sock.recv(65536)
                    if not data:
                        return
                    if sock is client:
                        if mode == "cut_upload" and up + len(data) >= CUT_AT:
                            upstream.sendall(data[: CUT_AT - up])
                            return
                        up += len(data)
                        upstream.sendall(data)
                    elif up >= REQUEST_SENT and mode == "drop_response":
                        return  # la respuesta se pierde: el cliente ve la conexión cerrada
                    elif up >= REQUEST_SENT and mode == "slow_response":
                        time.sleep(self.delay)
                        try:
                            client.sendall(data)
                        except OSError:
                            return
                    else:
                        client.sendall(data)
        except OSError:
            return
        finally:
            for sock in (client, upstream):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()


class FlakyNetwork(unittest.TestCase):
    """Servidor y cliente emparejados a través del proxy."""

    def setUp(self) -> None:
        self.server = Peer("CAJA PRINCIPAL", SERVER_ID, port=free_port())
        self.addCleanup(self.server.close)
        self.server.network.share("Tickets", by="admin")
        self.proxy = FlakyProxy(self.server.network.port)
        self.addCleanup(self.proxy.close)
        self.client = Peer("CAJA 2", CLIENT_ID)
        self.addCleanup(self.client.close)
        started = self.client.network.pair_start(f"127.0.0.1:{self.proxy.port}", by="admin")
        self.server.network.decide(started["code"], approve=True, by="admin")
        self.assertEqual(self.client.network.pair_check(SERVER_ID)["status"], "paired")
        self.timeout = 2.0
        self.client.client_factory = lambda *a, **k: LanClient(*a, **{**k, "timeout": self.timeout})

    def send(self, **kwargs):
        job, _ = self.client.submit(DOC, f"{SERVER_ID}/Tickets", **kwargs)
        return job

    def attempt(self, mode: str = "pass") -> None:
        """Un intento de entrega con el modo de red indicado."""
        self.proxy.modes.append(mode)
        self.client.engine.run_outbox_once()
        # Lo que el servidor hizo con una conexión cortada ya terminó.
        time.sleep(0.2)

    def retry_later(self, mode: str = "pass") -> None:
        self.client.clock.advance(61)
        self.attempt(mode)

    def job(self, job_id: str):
        return self.client.store.get(job_id)

    def server_jobs(self):
        return self.server.store.list_jobs(direction=Direction.IN)


class CutsTests(FlakyNetwork):
    def test_refused_before_tls_is_known_not_sent(self) -> None:
        job = self.send(category="ticket")
        self.attempt("refuse")
        waiting = self.job(job.job_id)
        self.assertEqual((waiting.state, waiting.error_code), (JobState.PENDIENTE, "server_unreachable"))
        self.assertIsNone(self.client.store.submit_started_at(job.job_id))
        # Seguro que no llegó: puede caducar sin preguntar a nadie.
        self.proxy.modes.extend(["refuse"] * 20)
        self.client.clock.advance(2 * 3600 + 1)
        self.client.engine.run_outbox_once()
        self.assertEqual(self.job(job.job_id).state, JobState.EXPIRADO)
        self.assertEqual(self.server_jobs(), [])

    def test_cut_during_upload_registers_nothing(self) -> None:
        job = self.send()
        self.attempt("cut_upload")
        self.assertEqual(self.job(job.job_id).state, JobState.PENDIENTE)
        self.assertIsNotNone(self.client.store.submit_started_at(job.job_id))  # pudo llegar
        self.assertEqual(self.server_jobs(), [])
        self.assertEqual(list((self.server.dir / "spool").glob("incoming-*")), [])
        self.retry_later()
        self.assertEqual(self.job(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)

    def test_lost_response_then_retry_is_one_job(self) -> None:
        job = self.send()
        self.attempt("drop_response")
        self.assertEqual(self.job(job.job_id).state, JobState.PENDIENTE)
        self.assertEqual(len(self.server_jobs()), 1, "la petición llegó; solo se perdió la respuesta")
        self.retry_later()
        self.assertEqual(self.job(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)
        self.server.engine.run_once()
        self.assertEqual(len(self.server.cups.jobs), 1)

    def test_slow_response_timeout_then_retry_is_one_job(self) -> None:
        self.timeout = 0.5
        self.proxy.delay = 1.5
        job = self.send()
        self.attempt("slow_response")
        self.assertEqual(self.job(job.job_id).state, JobState.PENDIENTE)
        time.sleep(1.5)
        self.retry_later()
        self.assertEqual(self.job(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)

    def test_every_failure_in_a_row_still_prints_once(self) -> None:
        self.timeout = 0.5
        self.proxy.delay = 1.0
        job = self.send(idempotency_key="FACT-77", category="factura")
        for mode in ("cut_upload", "drop_response", "refuse", "slow_response", "drop_response"):
            self.retry_later(mode)
            self.assertNotEqual(self.job(job.job_id).state, JobState.ERROR, mode)
        time.sleep(1.0)
        self.retry_later()
        done = self.job(job.job_id)
        self.assertEqual(done.state, JobState.RECIBIDO)
        self.assertEqual(done.attempts, 6)
        self.assertEqual(len(self.server_jobs()), 1)
        self.server.engine.run_once()
        self.assertEqual(len(self.server.cups.jobs), 1)
        notes = [e for e in self.client.store.events(job.job_id) if "se reintentará" in e.detail]
        self.assertEqual(len(notes), 1, "un aviso, no uno por intento")
        # Reenviar desde la aplicación con la misma clave tampoco duplica.
        again, created = self.client.submit(DOC, f"{SERVER_ID}/Tickets", idempotency_key="FACT-77")
        self.assertFalse(created)
        self.assertEqual(again.job_id, job.job_id)

    def test_cancel_after_lost_response_reaches_the_server(self) -> None:
        job = self.send()
        self.attempt("drop_response")
        self.client.engine.cancel(job.job_id, by_user="cajero")
        self.assertEqual(self.job(job.job_id).state, JobState.CANCELADO)
        self.assertEqual(self.server.store.get(job.job_id).state, JobState.CANCELADO)
        self.server.engine.run_once()
        self.assertEqual(self.server.cups.jobs, {})

    def test_cancel_of_job_finished_remotely_reports_real_state(self) -> None:
        job = self.send()
        self.attempt()
        self.server.engine.run_once()
        [cups_id] = self.server.cups.jobs
        self.server.cups.set_state(cups_id, JOB_COMPLETED)
        self.server.engine.run_once()
        with self.assertRaises(PrintError) as ctx:
            self.client.engine.cancel(job.job_id, by_user="cajero")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.job(job.job_id).state, JobState.COMPLETADO)

    def test_expiry_after_lost_response_adopts_remote_state(self) -> None:
        job = self.send(category="ticket")
        self.attempt("drop_response")
        self.server.engine.run_once()  # el servidor ya lo mandó a CUPS
        self.client.clock.advance(2 * 3600 + 1)
        self.client.engine.run_outbox_once()
        adopted = self.job(job.job_id)
        self.assertEqual(adopted.state, JobState.EN_COLA, "no se declara EXPIRADO lo que ya está imprimiéndose")
        self.assertEqual(len(self.server.cups.jobs), 1)


class OutboxTests(FlakyNetwork):
    def test_backoff_grows_and_stays_at_the_cap(self) -> None:
        job = self.send(category="factura")
        delays = []
        for _ in range(7):
            self.proxy.modes.append("refuse")
            self.client.engine.run_outbox_once()
            current = self.job(job.job_id)
            delays.append(round(current.next_attempt_at - self.client.clock()))
            self.client.clock.t = current.next_attempt_at
        self.assertEqual(delays, [2, 5, 15, 30, 60, 60, 60])

    def test_unreachable_server_is_tried_once_per_pass(self) -> None:
        jobs = [self.send() for _ in range(3)]
        before = self.proxy.connections
        self.proxy.modes.extend(["refuse"] * 3)
        self.client.engine.run_outbox_once()
        self.assertEqual(self.proxy.connections - before, 1)
        for job in jobs:
            current = self.job(job.job_id)
            self.assertEqual(current.error_code, "server_unreachable")
            self.assertIsNotNone(current.next_attempt_at)
        self.proxy.modes.clear()
        self.retry_later()
        self.assertEqual(len(self.server_jobs()), 3)

    def test_client_restart_with_pending_jobs_delivers_each_once(self) -> None:
        jobs = [self.send() for _ in range(3)]
        self.proxy.modes.append("refuse")  # un intento por vuelta para los tres
        self.client.engine.run_outbox_once()
        self.client.restart()
        self.client.engine.recover()
        self.retry_later()
        self.assertEqual(sorted(j.job_id for j in self.server_jobs()), sorted(j.job_id for j in jobs))
        self.retry_later()
        self.assertEqual(len(self.server_jobs()), 3)

    def test_server_crash_between_cups_and_saving_id_does_not_duplicate(self) -> None:
        job = self.send()
        self.attempt()
        self.server.cups.lose_response_once = True  # CUPS lo acepta y se pierde la respuesta
        self.server.engine.run_once()
        self.assertEqual(self.server.store.get(job.job_id).state, JobState.RECIBIDO)
        self.server.restart()
        self.server.clock.advance(5)
        self.server.engine.run_once()
        self.assertEqual(self.server.store.get(job.job_id).state, JobState.EN_COLA)
        self.assertEqual(len(self.server.cups.jobs), 1)
        self.client.engine.run_outbox_once()
        self.assertEqual(self.job(job.job_id).state, JobState.EN_COLA)

    def test_retryable_and_definitive_answers(self) -> None:
        answers = [RemoteError("rate_limited", "espera", status=429, retryable=True)]

        class Answers(LanClient):
            def put_job(self, job_id, meta, path):
                if answers:
                    raise answers.pop(0)
                return super().put_job(job_id, meta, path)

        self.client.client_factory = Answers
        job = self.send()
        self.attempt()
        self.assertEqual((self.job(job.job_id).state, self.job(job.job_id).error_code), (JobState.PENDIENTE, "rate_limited"))
        answers.append(RemoteError("unsupported_format", "no", status=415))
        self.retry_later()
        failed = self.job(job.job_id)
        self.assertEqual((failed.state, failed.retryable, failed.error_code), (JobState.ERROR, False, "unsupported_format"))
        self.assertTrue(failed.to_dict()["can_resend"])

    def test_forgotten_server_fails_clearly(self) -> None:
        job = self.send()
        self.client.network.forget(SERVER_ID, by="admin")
        self.client.engine.run_outbox_once()
        failed = self.job(job.job_id)
        self.assertEqual((failed.state, failed.error_code), (JobState.ERROR, "server_not_paired"))

    def test_slow_network_never_delays_local_printing(self) -> None:
        release = threading.Event()

        class Hangs(LanClient):
            def put_job(self, job_id, meta, path):
                release.wait(5)
                raise RemoteUnavailable("sin respuesta (simulado)")

        self.client.client_factory = Hangs
        self.client.engine.start()
        self.addCleanup(self.client.engine.stop)
        self.addCleanup(release.set)
        remote = self.send()
        time.sleep(0.2)  # el outbox ya está atascado con el otro equipo
        local, _ = self.client.submit(b"ticket local\n", "Tickets")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and self.job(local.job_id).state is not JobState.EN_COLA:
            time.sleep(0.05)
        self.assertEqual(self.job(local.job_id).state, JobState.EN_COLA)
        self.assertEqual(self.job(remote.job_id).state, JobState.ENVIANDO)
        release.set()


if __name__ == "__main__":
    unittest.main()
