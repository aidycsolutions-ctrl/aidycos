"""Archivos grandes por la LAN y un solo daemon de AidyLink a la vez."""

import asyncio
import base64
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/aidylink"))

from aidylink import daemon as daemon_mod  # noqa: E402
from aidylink import lan  # noqa: E402
from aidylink.messages import LinkMessage  # noqa: E402


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _message(size: int, to_id: str = "b") -> LinkMessage:
    return LinkMessage.create(
        from_id="a", from_name="A", to_id=to_id, text="", team_id="t", via="lan",
        kind="file", filename="datos.zip", mime="application/zip",
        media_b64=base64.b64encode(os.urandom(size)).decode(),
    )


class LanFileTests(unittest.TestCase):
    def _send(self, message: LinkMessage) -> list[LinkMessage]:
        async def run() -> list[LinkMessage]:
            got: list[LinkMessage] = []
            port = _free_port()
            cfg = SimpleNamespace(
                message_port=port, team_id="t", team_secret="s", node_id="b", display_name="B"
            )
            transport = lan.LanTransport(cfg, on_message=got.append)
            await transport.start()
            try:
                await transport.send("127.0.0.1", port, message)
                await asyncio.sleep(0.05)
            finally:
                await transport.stop()
            return got

        return asyncio.run(run())

    def test_files_over_64_kib_arrive(self) -> None:
        for size in (100_000, 15 * 1024 * 1024):
            message = _message(size)
            got = self._send(message)
            self.assertEqual([m.media_b64 for m in got], [message.media_b64])

    def test_rejected_message_is_an_error(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "not for me"):
            self._send(_message(10, to_id="otro"))


class SingleDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_second_daemon_is_refused_until_the_first_ends(self) -> None:
        first = daemon_mod._claim_daemon()
        self.assertIsNotNone(first)
        self.assertIsNone(daemon_mod._claim_daemon())
        first.close()
        again = daemon_mod._claim_daemon()
        self.assertIsNotNone(again)
        again.close()

    def test_a_running_older_daemon_without_lock_is_respected(self) -> None:
        with mock.patch.object(daemon_mod, "control_request", return_value={"ok": True}):
            self.assertIsNone(daemon_mod._claim_daemon())

    def test_service_does_not_retry_without_config(self) -> None:
        unit = (ROOT / "packaging/aidylink/aidylink.service").read_text(encoding="utf-8")
        self.assertIn(f"RestartPreventExitStatus={daemon_mod.EXIT_NO_CONFIG}", unit)


if __name__ == "__main__":
    unittest.main()
