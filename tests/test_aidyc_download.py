"""The AidyC updater: compare versions before downloading, download in resumable parts, no notification spam."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "packaging" / "jugoo-overlay" / "shell" / "servicios" / "aplicaciones" / "aidyc_install.py"

PAYLOAD = os.urandom(3 * 1024 * 1024 + 123)


def load_helper():
    spec = importlib.util.spec_from_file_location("aidyc_install_under_test", HELPER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Server:
    """Serve PAYLOAD; optionally ignore Range or cut the first answer short."""

    def __init__(self, *, ranges: bool = True, cut_first: bool = False) -> None:
        state = {"cut": cut_first, "requests": 0}
        self.state = state
        lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # noqa: D401 - silence
                pass

            def do_GET(self) -> None:  # noqa: N802
                with lock:
                    state["requests"] += 1
                    cut = state["cut"]
                    state["cut"] = False
                header = self.headers.get("Range")
                start, end = 0, len(PAYLOAD) - 1
                if ranges and header:
                    first, _, last = header.removeprefix("bytes=").partition("-")
                    start, end = int(first), int(last or end)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD)}")
                else:
                    self.send_response(200)
                body = PAYLOAD[start : end + 1]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if cut:
                    self.wfile.write(body[: len(body) // 3])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address) -> None:
                pass  # clients that stop reading on purpose

        self.httpd = Quiet(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/aidyc_9.9_amd64.deb"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _Progress:
    cancelled = False

    def __init__(self) -> None:
        self.updates: list[tuple[int, int]] = []

    def update(self, got: int, total: int) -> None:
        self.updates.append((got, total))


class DownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.helper = load_helper()
        self.helper._SEGMENT_MIN_BYTES = 1024 * 1024
        self.temp = tempfile.TemporaryDirectory()
        self.dest = Path(self.temp.name) / "aidyc_9.9_amd64.deb"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _run(self, server: _Server, size: int = len(PAYLOAD)) -> None:
        try:
            with mock.patch.object(self.helper, "_notify") as notify:
                self.helper.download(server.url, self.dest, size, _Progress())
            notify.assert_not_called()
        finally:
            server.close()

    def test_parallel_ranges_rebuild_the_file(self) -> None:
        server = _Server()
        self._run(server)
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)
        self.assertGreaterEqual(server.state["requests"], 4)
        self.assertEqual(sorted(p.name for p in self.dest.parent.iterdir()), [self.dest.name])

    def test_connection_cut_resumes_instead_of_restarting(self) -> None:
        server = _Server(cut_first=True)
        self._run(server)
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)

    def test_server_without_ranges_falls_back_to_one_stream(self) -> None:
        self._run(_Server(ranges=False))
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)

    def test_unknown_size_downloads_in_one_stream(self) -> None:
        self._run(_Server(), size=0)
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)

    def test_leftover_part_is_reused(self) -> None:
        part = self.dest.with_name(self.dest.name + ".part0")
        quarter = len(PAYLOAD) // 4
        part.write_bytes(PAYLOAD[: quarter // 2])
        self._run(_Server())
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.helper = load_helper()

    def test_version_from_asset_name(self) -> None:
        self.assertEqual(self.helper.version_from_name("aidyc_37.2_amd64.deb"), "37.2")
        self.assertEqual(self.helper.version_from_name("aidyc_37.2-1_amd64.deb"), "37.2-1")
        self.assertEqual(self.helper.version_from_name("otro.deb"), "")

    def test_cached_package_checked_by_sha_or_size(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "aidyc_1_amd64.deb"
            self.assertFalse(self.helper.cached_package_ok(path, "", 3))
            path.write_bytes(b"abc")
            self.assertTrue(self.helper.cached_package_ok(path, "", 3))
            self.assertFalse(self.helper.cached_package_ok(path, "", 4))
            self.assertFalse(self.helper.cached_package_ok(path, "", 0))
            digest = self.helper._sha256(path)
            self.assertTrue(self.helper.cached_package_ok(path, digest, 0))
            self.assertFalse(self.helper.cached_package_ok(path, "0" * 64, 3))

    def test_prune_keeps_only_current_package(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            for name in (
                "aidyc_36.0_amd64.deb",
                "aidyc_33.3_amd64-debian13.deb",
                "aidyc_37.2_amd64.deb",
                "aidyc_37.2_amd64-debian13.deb",
                "otro.txt",
            ):
                (cache / name).write_bytes(b"x")
            self.helper.prune_cache(cache, keep=cache / "aidyc_37.2_amd64.deb")
            self.assertEqual(
                sorted(p.name for p in cache.iterdir()),
                ["aidyc_37.2_amd64-debian13.deb", "aidyc_37.2_amd64.deb", "otro.txt"],
            )


class UpdateFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.helper = load_helper()
        self.package = self.helper._Package(
            "aidyc_37.2_amd64.deb", "https://example.invalid/aidyc_37.2_amd64.deb", "", "r", "v37.2", 106_000_000
        )

    def _update(self, installed: str, newer: bool, confirm: bool = True):
        helper = self.helper
        with mock.patch.object(helper, "_installed_deb_version", return_value=installed), \
             mock.patch.object(helper, "_find_package", return_value=self.package), \
             mock.patch.object(helper, "_version_is_newer", return_value=newer), \
             mock.patch.object(helper, "_confirm_update", return_value=confirm) as ask, \
             mock.patch.object(helper, "_fetch_package") as fetch, \
             mock.patch.object(helper, "_install_deb") as install, \
             mock.patch.object(helper, "_notify", return_value=7) as notify:
            result = helper.update_aidyc()
        return result, ask, fetch, install, notify

    def test_current_version_downloads_nothing(self) -> None:
        result, ask, fetch, install, notify = self._update("37.2", newer=False)
        self.assertEqual(result, 0)
        fetch.assert_not_called()
        ask.assert_not_called()
        install.assert_not_called()
        self.assertLessEqual(notify.call_count, 2)

    def test_declined_update_downloads_nothing(self) -> None:
        result, ask, fetch, install, _ = self._update("37.0", newer=True, confirm=False)
        self.assertEqual(result, 0)
        ask.assert_called_once()
        self.assertIn("106 MB", ask.call_args.args[0])
        fetch.assert_not_called()
        install.assert_not_called()

    def test_progress_line(self) -> None:
        line = self.helper.progress_line("Descargando AidyC 37.2", 53_000_000, 106_000_000, 10.0, 30_000_000)
        self.assertEqual(line, "Descargando AidyC 37.2… 50 % (53 de 106 MB, 3.0 MB/s)")


if __name__ == "__main__":
    unittest.main()
