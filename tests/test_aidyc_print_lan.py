"""AidyC Print, Fase 2: dos equipos en la misma máquina (127.0.0.1, TLS real).

Cada «equipo» tiene su motor, su base de datos, su CUPS simulado y su servidor
LAN. El despachador se mueve a mano (``run_once``) para que las pruebas sean
deterministas.
"""

from __future__ import annotations

import grp
import hashlib
import json
import os
import socket
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from aidyc_print_fakes import FakeClock, FakeCups, default_queues, queue

from aidyc_print import security
from aidyc_print.client import AidycPrintError, Client
from aidyc_print.config import Config
from aidyc_print.cups_local import JOB_COMPLETED
from aidyc_print.discovery import parse_browse
from aidyc_print.engine import PrintEngine
from aidyc_print.lan_client import LanClient, RemoteError, RemoteUnavailable, parse_address
from aidyc_print.local_api import LocalApiServer
from aidyc_print.models import Direction, JobState, PrintError
from aidyc_print.network import Network
from aidyc_print.store import _SCHEMA_V1, Store

SERVER_ID = "aaaaaaaa-0000-4000-8000-000000000001"
CLIENT_ID = "bbbbbbbb-0000-4000-8000-000000000002"
OTHER_ID = "cccccccc-0000-4000-8000-000000000003"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeBrowser:
    def __init__(self) -> None:
        self.found = []

    def browse(self, *, own_server_id=None):
        return list(self.found)


class NullPublisher:
    def start(self, *args):
        return True

    def stop(self):
        pass

    def alive(self):
        return False


class Peer:
    """Un equipo AidyCOS con AidyC Print."""

    def __init__(self, name: str, server_id: str, *, cups: FakeCups | None = None, port: int = 0, clock=None) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.cups = cups or FakeCups()
        self.clock = clock or FakeClock()
        self.config = Config(
            server_id=server_id, display_name=name, lan_bind="127.0.0.1", lan_port=port, lan_announce=False
        )
        self.client_factory = LanClient
        self._open()

    def _open(self) -> None:
        self.store = Store(self.dir / "aidyc-print.db", clock=self.clock)
        self.engine = PrintEngine(self.config, self.store, self.cups, self.dir / "spool", clock=self.clock)
        self.network = Network(
            self.config,
            self.store,
            self.dir,
            clock=self.clock,
            browser=FakeBrowser(),
            publisher=NullPublisher(),
            client_factory=lambda *a, **k: self.client_factory(*a, **k),
        )
        self.network.attach(self.engine)
        self.engine.printers()
        self.network.start()

    def restart(self) -> None:
        self.network.stop()
        self.store.close()
        self._open()

    def address(self) -> str:
        return f"127.0.0.1:{self.network.port}"

    def submit(self, data: bytes, printer: str, **kwargs):
        document = self.engine.spool_bytes(data)
        kwargs.setdefault("origin_user", "cajero")
        return self.engine.submit(document, printer=printer, **kwargs)

    def close(self) -> None:
        self.network.stop()
        self.store.close()
        self._tmp.cleanup()


def pair(client: Peer, server: Peer) -> dict:
    started = client.network.pair_start(server.address(), by="admin")
    requests = server.network.pair_requests()
    assert [r["code"] for r in requests] == [started["code"]], (requests, started)
    server.network.decide(started["code"], approve=True, by="admin")
    result = client.network.pair_check(started["server_id"])
    assert result["status"] == "paired", result
    return started


class TwoPeers(unittest.TestCase):
    def setUp(self) -> None:
        self.port = free_port()
        self.server = Peer("CAJA PRINCIPAL", SERVER_ID, port=self.port)
        self.client = Peer("CAJA 2", CLIENT_ID)
        self.addCleanup(self.client.close)
        self.addCleanup(self.server.close)

    def share_and_pair(self) -> None:
        self.server.network.share("Tickets", by="admin")
        pair(self.client, self.server)

    def deliver(self):
        self.client.engine.run_once()

    def server_jobs(self):
        return self.server.store.list_jobs(direction=Direction.IN)


class LanLifecycleTests(TwoPeers):
    def test_listens_only_while_something_is_shared(self) -> None:
        self.assertFalse(self.server.network.listening)
        self.server.network.share("Tickets", by="admin")
        self.assertTrue(self.server.network.listening)
        self.assertEqual(self.server.network.port, self.port)
        self.server.network.unshare("Tickets", by="admin")
        self.assertFalse(self.server.network.listening)
        with self.assertRaises(PrintError) as ctx:
            self.server.network.unshare("Tickets", by="admin")
        self.assertEqual(ctx.exception.status, 404)

    def test_queue_of_another_pc_cannot_be_shared(self) -> None:
        self.server.cups.queues.append(
            queue("Remota", uri="dnssd://Tickets%20%40%20OtroPC._ipp._tcp.local/cups?uuid=1")
        )
        self.server.engine.printers()  # refresca la lista de colas
        with self.assertRaises(PrintError) as ctx:
            self.server.network.share("Remota", by="admin")
        self.assertEqual(ctx.exception.code, "not_shareable")
        with self.assertRaises(PrintError) as ctx:
            self.server.network.share("NoExiste", by="admin")
        self.assertEqual(ctx.exception.status, 404)

    def test_busy_port_gives_clear_error(self) -> None:
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            peer = Peer("OCUPADO", OTHER_ID, port=busy.getsockname()[1])
            self.addCleanup(peer.close)
            with self.assertRaises(PrintError) as ctx:
                peer.network.share("Tickets", by="admin")
            self.assertEqual(ctx.exception.code, "lan_unavailable")
            self.assertFalse(peer.network.listening)

    def test_shares_survive_restart(self) -> None:
        self.server.network.share("Tickets", by="admin")
        self.server.restart()
        self.assertTrue(self.server.network.listening)
        self.assertEqual([s["queue"] for s in self.server.network.shares()], ["Tickets"])

    def test_status_reports_lan(self) -> None:
        self.server.network.share("Tickets", by="admin")
        lan = self.server.engine.status()["lan"]
        self.assertTrue(lan["listening"])
        self.assertEqual(lan["shares"], ["Tickets"])
        self.assertEqual(len(lan["cert_sha256"]), 64)
        warning = [w for w in self.server.engine.status()["warnings"] if w["printer"] == "Xprinter_XP58"]
        self.assertIn("aidyc-print share Xprinter_XP58", warning[0]["message"])


class PairingTests(TwoPeers):
    def test_pairing_gives_token_and_lists_only_shared_printers(self) -> None:
        self.share_and_pair()
        devices = self.server.network.devices()
        self.assertEqual([(d["device_id"], d["name"]) for d in devices], [(CLIENT_ID, "CAJA 2")])
        servers = self.client.network.servers()
        self.assertEqual(len(servers), 1)
        self.assertTrue(servers[0]["paired"])
        self.assertEqual(servers[0]["cert_sha256"], self.server.network.cert_sha256())
        remote = self.client.network.remote_printers()
        self.assertEqual([p["queue"] for p in remote], ["Tickets"])
        self.assertEqual(remote[0]["printer_id"], f"{SERVER_ID}/Tickets")
        self.assertEqual(remote[0]["escpos"], {"width_mm": 58})
        self.assertNotIn("device_uri", remote[0])
        self.assertTrue(remote[0]["reachable"])

    def test_token_is_stored_only_as_hash_once_used(self) -> None:
        self.share_and_pair()
        self.client.network.remote_printers()  # primer uso del token
        token = self.client.store.get_server(SERVER_ID)["token"]
        with closing(sqlite3.connect(self.server.dir / "aidyc-print.db")) as conn:
            dump = "\n".join(conn.iterdump())
        self.assertNotIn(token, dump)
        self.assertIn(security.token_hash(token), dump)

    def test_rejected_request_gives_no_access(self) -> None:
        self.server.network.share("Tickets", by="admin")
        started = self.client.network.pair_start(self.server.address(), by="admin")
        self.server.network.decide(started["code"], approve=False, by="admin")
        result = self.client.network.pair_check(SERVER_ID)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(self.client.network.servers()[0]["paired"])
        self.assertEqual(self.server.network.devices(), [])

    def test_pending_until_approved(self) -> None:
        self.server.network.share("Tickets", by="admin")
        started = self.client.network.pair_start(self.server.address(), by="admin")
        self.assertEqual(self.client.network.pair_check(SERVER_ID)["status"], "pending")
        self.assertEqual(self.client.network.pair_check(SERVER_ID)["code"], started["code"])

    def test_request_expires(self) -> None:
        self.server.network.share("Tickets", by="admin")
        self.client.network.pair_start(self.server.address(), by="admin")
        self.server.clock.advance(601)
        self.assertEqual(self.server.network.pair_requests(), [])
        self.assertEqual(self.client.network.pair_check(SERVER_ID)["status"], "expired")

    def test_wrong_nonce_is_rejected(self) -> None:
        self.server.network.share("Tickets", by="admin")
        nonce = security.new_nonce()
        begin = self.server.network.pair_begin(CLIENT_ID, "Intruso", security.commitment(nonce), address="127.0.0.1")
        with self.assertRaises(PrintError) as ctx:
            self.server.network.pair_confirm(begin["request_id"], security.new_nonce())
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(self.server.network.pair_requests(), [])

    def test_token_needs_the_secret_nonce(self) -> None:
        self.server.network.share("Tickets", by="admin")
        nonce = security.new_nonce()
        begin = self.server.network.pair_begin(CLIENT_ID, "CAJA 2", security.commitment(nonce), address="127.0.0.1")
        self.server.network.pair_confirm(begin["request_id"], nonce)
        self.server.network.decide(begin["request_id"], approve=True, by="admin")
        with self.assertRaises(PrintError) as ctx:
            self.server.network.pair_token(begin["request_id"], security.new_nonce())
        self.assertEqual(ctx.exception.status, 403)
        status, data = self.server.network.pair_token(begin["request_id"], nonce)
        self.assertEqual((status, data["status"]), (200, "approved"))

    def test_code_depends_on_the_certificate(self) -> None:
        a = security.pairing_code("a" * 64, "1" * 32, "2" * 32)
        b = security.pairing_code("b" * 64, "1" * 32, "2" * 32)
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^\d{6}$")

    def test_cannot_pair_with_itself(self) -> None:
        self.server.network.share("Tickets", by="admin")
        with self.assertRaises(PrintError) as ctx:
            self.server.network.pair_start(self.server.address(), by="admin")
        self.assertEqual(ctx.exception.status, 422)

    def test_unreachable_address(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.client.network.pair_start(f"127.0.0.1:{free_port()}", by="admin")
        self.assertEqual(ctx.exception.code, "server_unreachable")


class AuthTests(TwoPeers):
    def test_without_token_or_with_bad_token(self) -> None:
        self.server.network.share("Tickets", by="admin")
        fingerprint = self.server.network.cert_sha256()
        for token in (None, "inventado"):
            client = LanClient("127.0.0.1", self.port, cert_sha256=fingerprint, token=token)
            with self.assertRaises(RemoteError) as ctx:
                client.printers()
            self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(LanClient("127.0.0.1", self.port).health()["server_id"], SERVER_ID)

    def test_revoked_device_cannot_print(self) -> None:
        self.share_and_pair()
        self.server.network.revoke(CLIENT_ID, by="admin")
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        failed = self.client.store.get(job.job_id)
        self.assertEqual(failed.state, JobState.ERROR)
        self.assertEqual(failed.error_code, "unauthorized")
        self.assertEqual(self.server_jobs(), [])

    def test_certificate_change_stops_before_sending(self) -> None:
        self.share_and_pair()
        self.client.store.upsert_server(SERVER_ID, cert_sha256="0" * 64)
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        failed = self.client.store.get(job.job_id)
        self.assertEqual((failed.state, failed.error_code), (JobState.ERROR, "certificate_mismatch"))
        self.assertEqual(self.server_jobs(), [])

    def test_one_device_cannot_see_jobs_of_another(self) -> None:
        self.share_and_pair()
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        other = Peer("CAJA 3", OTHER_ID)
        self.addCleanup(other.close)
        pair(other, self.server)
        with self.assertRaises(RemoteError) as ctx:
            other.network.client_for(other.store.get_server(SERVER_ID)).get_job(job.job_id)
        self.assertEqual(ctx.exception.status, 404)

    def test_unshared_printer_is_refused(self) -> None:
        self.share_and_pair()
        job, _ = self.client.submit(b"%PDF-1.4\n", f"{SERVER_ID}/HP_Smart_Tank_WiFi")
        self.deliver()
        failed = self.client.store.get(job.job_id)
        self.assertEqual((failed.state, failed.error_code), (JobState.ERROR, "printer_not_shared"))
        self.assertEqual(self.server_jobs(), [])

    def test_lan_address_filter(self) -> None:
        for address in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "127.0.0.1", "::1",
                        "fe80::1%eth0", "fd12:3456::1", "::ffff:192.168.1.9", "169.254.10.1"):
            self.assertTrue(security.is_lan_address(address), address)
        for address in ("8.8.8.8", "2001:4860::8888", "172.32.0.1", "100.64.0.1", "", "nombre"):
            self.assertFalse(security.is_lan_address(address), address)

    def test_rate_limiter(self) -> None:
        now = [0.0]
        limiter = security.RateLimiter(rate_per_s=1.0, burst=3, clock=lambda: now[0])
        self.assertEqual([limiter.allow("a") for _ in range(4)], [True, True, True, False])
        self.assertTrue(limiter.allow("b"))
        now[0] = 1.0
        self.assertTrue(limiter.allow("a"))


class RemotePrintTests(TwoPeers):
    def test_ticket_travels_and_state_comes_back(self) -> None:
        self.share_and_pair()
        job, created = self.client.submit(
            "Café 1 x 2.500\n".encode("utf-8"), "CAJA PRINCIPAL/Tickets", idempotency_key="T-1"
        )
        self.assertTrue(created)
        self.assertEqual((job.state, job.direction), (JobState.PENDIENTE, Direction.OUT))
        self.assertEqual(job.category.value, "ticket")

        self.deliver()
        local = self.client.store.get(job.job_id)
        self.assertEqual(local.state, JobState.RECIBIDO)
        self.assertIsNotNone(local.delivered_at)
        [incoming] = self.server_jobs()
        self.assertEqual(incoming.job_id, job.job_id)
        self.assertEqual((incoming.origin_id, incoming.origin_name, incoming.origin_user), (CLIENT_ID, "CAJA 2", "cajero"))
        self.assertEqual(incoming.idempotency_key, "T-1")

        self.server.engine.run_once()
        [cups_id] = self.server.cups.jobs
        printed = self.server.cups.jobs[cups_id]
        self.assertEqual(printed.queue, "Tickets")
        self.assertTrue(printed.raw)
        self.assertIn("Caf".encode(), printed.data)
        self.assertTrue(printed.data.endswith(b"\x1dVB\x00"))  # corte ESC/POS

        self.deliver()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.EN_COLA)
        self.server.cups.set_state(cups_id, JOB_COMPLETED)
        self.server.engine.run_once()
        self.deliver()
        done = self.client.store.get(job.job_id)
        self.assertEqual(done.state, JobState.COMPLETADO)
        details = [e.detail for e in self.client.store.events(job.job_id)]
        self.assertTrue(any("CAJA PRINCIPAL" in d for d in details), details)
        # Terminado: no queda nada que sondear y el despachador puede dormir.
        self.assertEqual(self.client.store.remote_active(), [])

    def test_same_job_id_twice_is_one_job(self) -> None:
        self.share_and_pair()
        server = self.client.store.get_server(SERVER_ID)
        client = self.client.network.client_for(server)
        path = self.client.dir / "doc.txt"
        path.write_bytes(b"hola\n")
        job_id = str(uuid.uuid4())
        meta = {"printer": "Tickets", "sha256": hashlib.sha256(b"hola\n").hexdigest()}
        first = client.put_job(job_id, meta, str(path))
        second = client.put_job(job_id, meta, str(path))
        self.assertEqual((first[0], second[0]), (201, 200))
        self.assertEqual(len(self.server_jobs()), 1)
        # Misma clave de idempotencia con otro job_id → el mismo trabajo.
        keyed = {**meta, "idempotency_key": "FACT-9"}
        a = client.put_job(str(uuid.uuid4()), keyed, str(path))
        b = client.put_job(str(uuid.uuid4()), keyed, str(path))
        self.assertEqual(a[1]["job_id"], b[1]["job_id"])
        self.assertEqual(len(self.server_jobs()), 2)

    def test_same_job_id_with_other_content_is_conflict(self) -> None:
        self.share_and_pair()
        client = self.client.network.client_for(self.client.store.get_server(SERVER_ID))
        job_id = str(uuid.uuid4())
        one, two = self.client.dir / "1.txt", self.client.dir / "2.txt"
        one.write_bytes(b"uno\n")
        two.write_bytes(b"dos\n")
        client.put_job(job_id, {"printer": "Tickets"}, str(one))
        with self.assertRaises(RemoteError) as ctx:
            client.put_job(job_id, {"printer": "Tickets"}, str(two))
        self.assertEqual(ctx.exception.status, 409)

    def test_checksum_and_size_are_checked(self) -> None:
        self.share_and_pair()
        client = self.client.network.client_for(self.client.store.get_server(SERVER_ID))
        path = self.client.dir / "doc.txt"
        path.write_bytes(b"hola\n")
        for meta in ({"printer": "Tickets", "sha256": "0" * 64}, {"printer": "Tickets", "size": 99}):
            with self.assertRaises(RemoteError) as ctx:
                client.put_job(str(uuid.uuid4()), meta, str(path))
            self.assertEqual(ctx.exception.status, 422, meta)
        with self.assertRaises(RemoteError) as ctx:
            client.put_job(str(uuid.uuid4()), {"printer": "Tickets", "raro": 1}, str(path))
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(self.server_jobs(), [])

    def test_server_uses_remaining_time_not_full_expiry(self) -> None:
        self.share_and_pair()
        client = self.client.network.client_for(self.client.store.get_server(SERVER_ID))
        path = self.client.dir / "doc.txt"
        path.write_bytes(b"hola\n")
        _, job = client.put_job(str(uuid.uuid4()), {"printer": "Tickets", "expires_in": 60}, str(path))
        self.assertAlmostEqual(job["expires_at"] - self.server.clock(), 60, delta=1)

    def test_server_down_then_back_delivers_once(self) -> None:
        self.share_and_pair()
        self.server.network.stop()
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        waiting = self.client.store.get(job.job_id)
        self.assertEqual((waiting.state, waiting.error_code), (JobState.PENDIENTE, "server_unreachable"))
        self.assertIsNone(self.client.store.submit_started_at(job.job_id))  # no llegó a conectar
        self.deliver()  # aún dentro del tiempo de espera: no reintenta
        self.assertEqual(self.client.store.get(job.job_id).attempts, 1)
        self.server.network.start()
        self.client.clock.advance(3)
        self.deliver()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)
        # Un aviso, no uno por intento.
        notes = [e for e in self.client.store.events(job.job_id) if "se reintentará" in e.detail]
        self.assertEqual(len(notes), 1)

    def test_lost_response_does_not_print_twice(self) -> None:
        self.share_and_pair()

        class LosesFirstResponse(LanClient):
            lost = False

            def put_job(self, job_id, meta, path):
                result = super().put_job(job_id, meta, path)
                if not LosesFirstResponse.lost:
                    LosesFirstResponse.lost = True
                    raise RemoteUnavailable("se cortó la red tras enviar (simulado)")
                return result

        self.client.client_factory = LosesFirstResponse
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.PENDIENTE)
        self.assertIsNotNone(self.client.store.submit_started_at(job.job_id))
        self.client.clock.advance(3)
        self.deliver()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)
        self.server.engine.run_once()
        self.assertEqual(len(self.server.cups.jobs), 1)

    def test_restart_while_sending_resumes_without_duplicates(self) -> None:
        self.share_and_pair()
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets")
        self.client.store.transition(job.job_id, JobState.ENVIANDO, cups_submit_started_at=self.client.clock())
        self.client.restart()
        self.client.engine.recover()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.PENDIENTE)
        self.deliver()
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)

    def test_job_that_never_left_expires(self) -> None:
        self.share_and_pair()
        self.server.network.stop()
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets", category="ticket")
        self.deliver()
        self.client.clock.advance(2 * 3600 + 1)
        self.deliver()
        expired = self.client.store.get(job.job_id)
        self.assertEqual(expired.state, JobState.EXPIRADO)
        self.assertTrue(expired.to_dict()["can_resend"])
        # Reenvío manual: trabajo nuevo hacia la misma impresora.
        self.server.network.start()
        again = self.client.engine.resend(job.job_id, origin_user="cajero")
        self.assertEqual((again.direction, again.state, again.resent_from), (Direction.OUT, JobState.PENDIENTE, job.job_id))
        self.deliver()
        self.assertEqual([j.job_id for j in self.server_jobs()], [again.job_id])

    def test_job_that_may_have_arrived_is_not_expired_blindly(self) -> None:
        self.share_and_pair()

        class SendsThenFails(LanClient):
            def put_job(self, job_id, meta, path):
                super().put_job(job_id, meta, path)
                raise RemoteUnavailable("corte tras enviar (simulado)")

        self.client.client_factory = SendsThenFails
        job, _ = self.client.submit(b"hola\n", f"{SERVER_ID}/Tickets", category="ticket")
        self.deliver()
        self.client.client_factory = LanClient
        self.server.network.stop()
        self.client.clock.advance(2 * 3600 + 1)
        self.deliver()  # no se puede preguntar: no se declara vencido
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.PENDIENTE)
        self.server.network.start()
        self.deliver()  # el otro equipo lo tiene: se adopta su estado
        self.assertEqual(self.client.store.get(job.job_id).state, JobState.RECIBIDO)
        self.assertEqual(len(self.server_jobs()), 1)

    def test_cancel_before_and_after_delivery(self) -> None:
        self.share_and_pair()
        self.server.network.stop()
        never, _ = self.client.submit(b"uno\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        self.assertEqual(self.client.engine.cancel(never.job_id, by_user="cajero").state, JobState.CANCELADO)
        self.server.network.start()
        sent, _ = self.client.submit(b"dos\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        self.client.engine.cancel(sent.job_id, by_user="cajero")
        self.assertEqual(self.client.store.get(sent.job_id).state, JobState.CANCELADO)
        self.assertEqual(self.server.store.get(sent.job_id).state, JobState.CANCELADO)

    def test_cancel_delivered_job_needs_the_server(self) -> None:
        self.share_and_pair()
        sent, _ = self.client.submit(b"dos\n", f"{SERVER_ID}/Tickets")
        self.deliver()
        self.server.network.stop()
        with self.assertRaises(PrintError) as ctx:
            self.client.engine.cancel(sent.job_id, by_user="cajero")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(self.client.store.get(sent.job_id).state, JobState.RECIBIDO)

    def test_known_printer_rejects_wrong_format_early(self) -> None:
        self.share_and_pair()
        self.client.network.remote_printers()
        with self.assertRaises(PrintError) as ctx:
            self.client.submit(b"%PDF-1.4\n", f"{SERVER_ID}/Tickets")
        self.assertEqual(ctx.exception.status, 415)

    def test_unknown_or_unpaired_server(self) -> None:
        with self.assertRaises(PrintError) as ctx:
            self.client.submit(b"hola\n", "NADIE/Tickets")
        self.assertEqual(ctx.exception.code, "server_not_found")
        self.client.store.upsert_server(SERVER_ID, name="CAJA PRINCIPAL", host="127.0.0.1", port=self.port)
        with self.assertRaises(PrintError) as ctx:
            self.client.submit(b"hola\n", "CAJA PRINCIPAL/Tickets")
        self.assertEqual(ctx.exception.code, "server_not_paired")

    def test_remote_test_page(self) -> None:
        self.share_and_pair()
        self.client.network.remote_printers()
        job = self.client.engine.test_page(f"{SERVER_ID}/Tickets", origin_user="cajero")
        self.assertEqual((job.direction, job.category.value), (Direction.OUT, "ticket"))
        self.deliver()
        self.assertEqual(len(self.server_jobs()), 1)


class DiscoveryTests(unittest.TestCase):
    SAMPLE = "\n".join(
        [
            "+;wlan0;IPv6;CAJA\\032PRINCIPAL;_aidyc-print._tcp;local",
            f'=;wlan0;IPv6;CAJA\\032PRINCIPAL;_aidyc-print._tcp;local;caja.local;fe80::1;8631;"api=1" "server_id={SERVER_ID}"',
            f'=;wlan0;IPv4;CAJA\\032PRINCIPAL;_aidyc-print._tcp;local;caja.local;192.168.1.20;8631;"api=1" "server_id={SERVER_ID}"',
            f'=;wlan0;IPv4;CAJA\\0322;_aidyc-print._tcp;local;caja2.local;192.168.1.21;8631;"server_id={CLIENT_ID}" "api=1"',
            '=;wlan0;IPv4;Sin\\032id;_aidyc-print._tcp;local;x.local;192.168.1.22;8631;"api=1"',
            '=;wlan0;IPv4;HP;_ipp._tcp;local;hp.local;192.168.1.30;631;"rp=ipp/print"',
        ]
    )

    def test_parse_avahi_output(self) -> None:
        found = parse_browse(self.SAMPLE, own_server_id=CLIENT_ID)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].name, found[0].address, found[0].port), ("CAJA PRINCIPAL", "192.168.1.20", 8631))
        self.assertEqual(found[0].server_id, SERVER_ID)

    def test_discover_updates_address_after_dhcp_change(self) -> None:
        peer = Peer("CAJA 2", CLIENT_ID)
        self.addCleanup(peer.close)
        peer.network.browser.found = parse_browse(self.SAMPLE, own_server_id=CLIENT_ID)
        peer.network.discover()
        self.assertEqual(peer.store.get_server(SERVER_ID)["host"], "192.168.1.20")
        peer.network.browser.found = parse_browse(self.SAMPLE.replace("192.168.1.20", "192.168.1.99"), own_server_id=CLIENT_ID)
        peer.network.discover()
        self.assertEqual(peer.store.get_server(SERVER_ID)["host"], "192.168.1.99")
        self.assertEqual(len(peer.network.servers()), 1)

    def test_parse_address(self) -> None:
        self.assertEqual(parse_address("192.168.1.20", 8631), ("192.168.1.20", 8631))
        self.assertEqual(parse_address("caja.local:9000", 8631), ("caja.local", 9000))
        self.assertEqual(parse_address("[fe80::1]:9000", 8631), ("fe80::1", 9000))
        self.assertEqual(parse_address("fd00::5", 8631), ("fd00::5", 8631))
        for bad in ("", "a b", "x:0", "x:70000", "http://x"):
            with self.assertRaises(ValueError):
                parse_address(bad, 8631)


class StoreMigrationTests(unittest.TestCase):
    def test_v1_database_is_upgraded_keeping_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "aidyc-print.db"
            conn = sqlite3.connect(path)
            for statement in _SCHEMA_V1.split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
            conn.execute("INSERT INTO schema_version VALUES (1)")
            conn.execute(
                "INSERT INTO jobs (job_id, direction, origin_id, origin_name, printer_id, queue, format, "
                "category, title, sha256, size, state, created_at, updated_at, expires_at) "
                "VALUES ('j1', 'local', 'o', 'CAJA', 'o/Tickets', 'Tickets', 'text/plain', 'ticket', "
                "'t', 'h', 1, 'COMPLETADO', 1, 1, 2)"
            )
            conn.commit()
            conn.close()
            store = Store(path)
            try:
                self.assertEqual(store.schema_version(), 2)
                job = store.get("j1")
                self.assertEqual(job.state, JobState.COMPLETADO)
                self.assertIsNone(job.delivered_at)
                self.assertEqual(store.list_shares(), [])
            finally:
                store.close()


class LocalApiNetworkTests(unittest.TestCase):
    """Rutas de red de la API local y permiso de administración (grupo)."""

    def setUp(self) -> None:
        self.peer = Peer("CAJA PRINCIPAL", SERVER_ID, port=free_port())
        self.addCleanup(self.peer.close)
        self.sock = self.peer.dir / "api.sock"
        self.api = LocalApiServer(self.sock, self.peer.engine)
        self.api.serve_in_thread()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)
        self.client = Client(self.sock, timeout=10)
        self._env = os.environ.get("AIDYC_PRINT_ADMIN_GROUP")
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        if self._env is None:
            os.environ.pop("AIDYC_PRINT_ADMIN_GROUP", None)
        else:
            os.environ["AIDYC_PRINT_ADMIN_GROUP"] = self._env

    def test_admin_actions_need_the_group(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root siempre es administrador")
        os.environ["AIDYC_PRINT_ADMIN_GROUP"] = "grupo-que-no-existe-aidyc"
        with self.assertRaises(AidycPrintError) as ctx:
            self.client.share("Tickets")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(self.client.shares(), [])  # consultar no es administrar
        os.environ["AIDYC_PRINT_ADMIN_GROUP"] = grp.getgrgid(os.getgid()).gr_name
        data = self.client.share("Tickets")
        self.assertEqual([s["queue"] for s in data["shares"]], ["Tickets"])
        self.assertTrue(data["lan"]["listening"])
        self.assertEqual(self.client.status()["lan"]["shares"], ["Tickets"])
        self.client.unshare("Tickets")
        self.assertFalse(self.client.status()["lan"]["listening"])

    def test_listing_routes(self) -> None:
        os.environ["AIDYC_PRINT_ADMIN_GROUP"] = grp.getgrgid(os.getgid()).gr_name
        self.assertEqual(self.client.servers(), [])
        self.assertEqual(self.client.devices(), [])
        self.assertEqual(self.client.pairing_requests(), [])
        self.assertEqual(self.client.remote_printers(), [])
        with self.assertRaises(AidycPrintError) as ctx:
            self.client.approve("000000")
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
