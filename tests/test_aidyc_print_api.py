"""API local por socket Unix, biblioteca cliente y CLI, con CUPS simulado."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import socket
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

from aidyc_print_fakes import EngineHarness

import aidyc_print
from aidyc_print import cli
from aidyc_print.client import AidycPrintError, Client, ServiceUnavailable
from aidyc_print.local_api import LocalApiServer

PDF = b"%PDF-1.4\nhola\n%%EOF\n"


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = EngineHarness()
        self.sock_dir = tempfile.TemporaryDirectory()
        self.sock = Path(self.sock_dir.name) / "aidyc-print.sock"
        self.server = LocalApiServer(self.sock, self.h.engine, mode=0o600)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = Client(self.sock, timeout=5)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.h.close()
        self.sock_dir.cleanup()

    def raw(self, method: str, path: str, body: bytes | None = None, headers=None):
        conn = http.client.HTTPConnection("localhost", timeout=5)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(self.sock))
        conn.sock = s
        try:
            try:
                conn.request(method, path, body=body, headers=headers or {})
            except (BrokenPipeError, ConnectionResetError):
                # El servicio puede responder (413, 411…) y cerrar antes de
                # que acabemos de enviar: la respuesta ya está en el socket.
                pass
            resp = conn.getresponse()
            data = json.loads(resp.read() or b"{}")
        finally:
            conn.close()
        return resp.status, data

    def test_socket_permissions(self) -> None:
        self.assertEqual(self.sock.stat().st_mode & 0o777, 0o600)

    def test_health_status_printers(self) -> None:
        self.assertTrue(self.client.health()["ok"])
        status = self.client.status()
        self.assertEqual(status["display_name"], "CAJA PRINCIPAL")
        self.assertTrue(status["cups"]["reachable"])
        names = [p["queue"] for p in self.client.printers()]
        self.assertIn("Tickets", names)

    def test_print_records_user_and_is_idempotent(self) -> None:
        job = self.client.print(PDF, "HP_Smart_Tank_WiFi", category="factura", idempotency_key="F-1",
                                title="Factura Nº 1")
        self.assertTrue(job["created"])
        self.assertEqual(job["state"], "RECIBIDO")
        self.assertEqual(job["title"], "Factura Nº 1")
        self.assertTrue(job["origin"]["user"])  # usuario del socket (SO_PEERCRED)
        again = self.client.print(PDF, "HP_Smart_Tank_WiFi", category="factura", idempotency_key="F-1")
        self.assertFalse(again["created"])
        self.assertEqual(again["job_id"], job["job_id"])

    def test_print_from_path_and_file_object(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as handle:
            handle.write(PDF)
            handle.flush()
            job = self.client.print(handle.name, "HP_Smart_Tank_WiFi")
            self.assertEqual(job["title"], Path(handle.name).name)
        job = self.client.print(io.BytesIO(b"\x1b@hola"), "Tickets")
        self.assertEqual(job["format"], "application/vnd.aidyc.escpos")

    def test_job_detail_events_cancel_resend(self) -> None:
        self.h.cups.unavailable = True
        job = self.client.print(PDF, "HP_Smart_Tank_WiFi")
        detail = self.client.job(job["job_id"])
        self.assertEqual(detail["events"][0]["to"], "RECIBIDO")
        canceled = self.client.cancel(job["job_id"])
        self.assertEqual(canceled["state"], "CANCELADO")
        self.assertTrue(canceled["can_resend"])
        with self.assertRaises(AidycPrintError) as ctx:
            self.client.cancel(job["job_id"])
        self.assertEqual(ctx.exception.status, 409)
        new = self.client.resend(job["job_id"])
        self.assertEqual(new["resent_from"], job["job_id"])
        listed = self.client.jobs(states=["CANCELADO"])
        self.assertEqual([j["job_id"] for j in listed], [job["job_id"]])

    def test_wait_until_queued(self) -> None:
        self.h.engine.start()
        try:
            job = self.client.print(PDF, "HP_Smart_Tank_WiFi")
            done = self.client.wait(job["job_id"], until="EN_COLA", timeout=5, interval=0.05)
            self.assertIn(done["state"], ("EN_COLA", "IMPRIMIENDO", "COMPLETADO"))
        finally:
            self.h.engine.stop()

    def test_test_page(self) -> None:
        job = self.client.test_page("Tickets")
        self.assertEqual(job["category"], "ticket")

    def test_errors_have_stable_codes(self) -> None:
        cases = [
            (lambda: self.client.print(PDF, "NoExiste"), 404, "printer_not_found"),
            (lambda: self.client.print(PDF, "Tickets"), 415, "unsupported_format"),
            (lambda: self.client.print(PDF, "HP_Smart_Tank_WiFi", category="x"), 422, "invalid_category"),
            (lambda: self.client.job(str(uuid.uuid4())), 404, "job_not_found"),
            (lambda: self.client.print(PDF, "HP_Smart_Tank_WiFi", job_id="no-uuid"), 422, "invalid_job_id"),
        ]
        for call, status, code in cases:
            with self.assertRaises(AidycPrintError) as ctx:
                call()
            self.assertEqual((ctx.exception.status, ctx.exception.code), (status, code))

    def test_protocol_errors(self) -> None:
        status, data = self.raw("GET", "/otra")
        self.assertEqual(status, 404)
        status, data = self.raw("POST", "/local/v1/print", body=PDF,
                                headers={"AidyC-Job": "{no json", "Content-Length": str(len(PDF))})
        self.assertEqual(status, 400)
        status, data = self.raw("POST", "/local/v1/print", body=PDF,
                                headers={"AidyC-Job": json.dumps({"printer": "Tickets", "raro": 1}),
                                         "Content-Length": str(len(PDF))})
        self.assertEqual((status, data["error"]["code"]), (422, "invalid_metadata"))
        status, data = self.raw("POST", "/local/v1/print", body=b"x" * 30,
                                headers={"AidyC-Job": json.dumps({"printer": "HP_Smart_Tank_WiFi"}),
                                         "Content-Length": str(30 * 1024 * 1024)})
        self.assertEqual(status, 413)
        status, data = self.raw("GET", "/local/v1/jobs?state=INVENTADO")
        self.assertEqual(status, 400)

    def test_module_level_api_uses_socket_env(self) -> None:
        with _env(AIDYC_PRINT_SOCKET=str(self.sock)):
            job = aidyc_print.print(PDF, "HP_Smart_Tank_WiFi", idempotency_key="M-1")
            self.assertEqual(aidyc_print.job(job["job_id"])["job_id"], job["job_id"])

    def test_cli_send_and_jobs(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt") as handle:
            handle.write(b"hola\n")
            handle.flush()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["--socket", str(self.sock), "send", handle.name, "-p", "Tickets", "--cut", "-k", "C-1"])
            self.assertEqual(rc, 0)
            self.assertIn("recibido", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(["--socket", str(self.sock), "send", handle.name, "-p", "Tickets", "--cut", "-k", "C-1"])
            self.assertIn("ya existía", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--socket", str(self.sock), "--json", "jobs"]), 0)
        self.assertEqual(len(json.loads(out.getvalue())), 1)

    def test_cli_reports_errors(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = cli.main(["--socket", str(self.sock), "cancel", str(uuid.uuid4())])
        self.assertEqual(rc, 1)
        self.assertIn("No existe", err.getvalue())


class NoServiceTests(unittest.TestCase):
    def test_missing_socket_is_a_clear_error(self) -> None:
        client = Client("/nonexistent/aidyc-print.sock")
        with self.assertRaises(ServiceUnavailable) as ctx:
            client.health()
        self.assertIn("no está en marcha", ctx.exception.message)

    def test_second_server_on_same_socket_is_refused(self) -> None:
        h = EngineHarness()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.sock"
            first = LocalApiServer(path, h.engine)
            try:
                with self.assertRaises(RuntimeError):
                    LocalApiServer(path, h.engine)
            finally:
                first.server_close()
            # Un socket abandonado (proceso muerto) sí se reemplaza.
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(str(path))
            stale.close()
            second = LocalApiServer(path, h.engine)
            second.server_close()
        h.close()


@contextlib.contextmanager
def _env(**values):
    import os

    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
