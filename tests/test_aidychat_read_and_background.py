"""AidyChat: marcar leídos y avisos en segundo plano robustos."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidylink"))

from aidylink import focus  # noqa: E402
from aidylink.cloud import AidyChatBridge  # noqa: E402
from aidylink.config import CloudConfig, LinkConfig, save_config  # noqa: E402
from aidylink.daemon import AidylinkDaemon  # noqa: E402
from aidylink.messages import LinkMessage  # noqa: E402


def _cfg(token: str = "tok") -> LinkConfig:
    return LinkConfig(
        node_id="node",
        display_name="Caja",
        team_id="team",
        team_secret="secret",
        cloud=CloudConfig(
            enabled=True, base_url="https://example.test", bearer_token=token
        ),
    )


def _status(count: int, preview: str = "ok", chat_id: int = 7) -> dict:
    if not count:
        return {"has_new": False, "count": 0, "last_message": None}
    return {
        "has_new": True,
        "count": count,
        "last_message": {"chat_id": chat_id, "sender": "ana", "preview": preview},
    }


class MarkReadTests(unittest.TestCase):
    def test_mark_read_posts_to_the_chat_read_endpoint(self) -> None:
        bridge = AidyChatBridge(_cfg())
        with mock.patch.object(bridge, "_request", return_value={"success": True}) as req:
            bridge.mark_read(258)
        req.assert_called_once_with("POST", "/api/chats/258/read", data={})


class RequestErrorTests(unittest.TestCase):
    def test_dropped_connection_becomes_runtime_error(self) -> None:
        bridge = AidyChatBridge(_cfg())
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=http.client.RemoteDisconnected("closed"),
        ):
            with self.assertRaises(RuntimeError):
                bridge._request("GET", "/api/users/new-messages")

    def test_html_page_instead_of_json_becomes_runtime_error(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"<html>login</html>"
        bridge = AidyChatBridge(_cfg())
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(RuntimeError):
                bridge._request("GET", "/api/users/new-messages")

    def test_poll_once_swallows_network_failures(self) -> None:
        bridge = AidyChatBridge(_cfg())
        with mock.patch(
            "urllib.request.urlopen", side_effect=TimeoutError("read timed out")
        ):
            self.assertEqual(bridge.poll_once(), [])


class PollDedupTests(unittest.TestCase):
    def _run(self, statuses: list[dict]) -> list[int]:
        bridge = AidyChatBridge(_cfg())
        notified: list[int] = []
        for index, status in enumerate(statuses):
            with mock.patch.object(bridge, "_request", return_value=status):
                if bridge.poll_once():
                    notified.append(index)
        return notified

    def test_same_payload_is_notified_once(self) -> None:
        self.assertEqual(self._run([_status(1), _status(1), _status(1)]), [0])

    def test_same_text_twice_is_two_messages(self) -> None:
        self.assertEqual(self._run([_status(1), _status(2)]), [0, 1])

    def test_reading_another_chat_does_not_renotify(self) -> None:
        self.assertEqual(self._run([_status(3), _status(1)]), [0])

    def test_after_everything_is_read_the_same_text_notifies_again(self) -> None:
        self.assertEqual(self._run([_status(1), _status(0), _status(1)]), [0, 2])


class PollLoopTests(unittest.TestCase):
    def test_unexpected_error_does_not_end_the_loop(self) -> None:
        class FakeBridge:
            enabled = True

            def __init__(self) -> None:
                self.calls = 0

            def poll_once(self) -> list[str]:
                self.calls += 1
                if self.calls == 1:
                    raise ValueError("boom")
                return ["mensaje"]

        class Stop(Exception):
            pass

        bridge = FakeBridge()
        delivered: list[list[str]] = []
        sleeps = 0

        async def in_thread(function):
            return function()

        async def wait_next(_interval: float) -> None:
            nonlocal sleeps
            sleeps += 1
            if sleeps == 2:
                raise Stop

        async def exercise() -> None:
            with mock.patch("asyncio.to_thread", side_effect=in_thread), mock.patch(
                "asyncio.sleep", side_effect=wait_next
            ):
                await AidyChatBridge.poll_loop(bridge, 0.01, delivered.append)

        with self.assertRaises(Stop), self.assertLogs("aidylink.cloud", "ERROR"):
            asyncio.run(exercise())
        self.assertEqual(delivered, [["mensaje"]])


class DaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": self.tmp.name,
                "XDG_RUNTIME_DIR": self.tmp.name,
                "XDG_DATA_HOME": self.tmp.name,
            },
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def _daemon(self, cfg: LinkConfig) -> AidylinkDaemon:
        daemon = AidylinkDaemon.__new__(AidylinkDaemon)
        daemon.cfg = cfg
        daemon.cloud = AidyChatBridge(cfg)
        daemon._config_mtime = daemon._read_config_mtime()
        daemon._persist = mock.Mock()
        daemon._schedule_mobile_fanout = mock.Mock()
        return daemon

    def test_login_saved_after_start_is_picked_up(self) -> None:
        offline = _cfg(token="")
        offline.cloud.enabled = False
        daemon = self._daemon(offline)
        self.assertFalse(daemon.cloud.enabled)

        save_config(_cfg(token="nuevo"))
        daemon._config_mtime = -1.0  # same-second writes keep the mtime
        daemon._reload_cloud_config()

        self.assertTrue(daemon.cloud.enabled)
        self.assertEqual(daemon.cloud.cfg.cloud.bearer_token, "nuevo")

    def _message(self, chat_id: int) -> LinkMessage:
        return LinkMessage.create(
            from_id=f"cloud:{chat_id}",
            from_name="ana",
            to_id="node",
            text="hola",
            team_id="team",
            via="cloud",
        )

    def test_no_bubble_for_the_conversation_on_screen(self) -> None:
        daemon = self._daemon(_cfg())
        focus.write_focused_chat(7)
        with mock.patch("aidylink.daemon.notify") as show:
            daemon._on_cloud_batch([self._message(7)])
            show.assert_not_called()
            daemon._on_cloud_batch([self._message(8)])
            show.assert_called_once()

    def test_repeated_text_is_notified_every_time(self) -> None:
        daemon = self._daemon(_cfg())
        with mock.patch("aidylink.daemon.notify") as show:
            daemon._on_cloud_batch([self._message(7)])
            daemon._on_cloud_batch([self._message(7)])
        self.assertEqual(show.call_count, 2)


class FocusFileTests(unittest.TestCase):
    def test_stale_focus_stops_suppressing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": tmp}
        ):
            focus.write_focused_chat(5)
            self.assertEqual(focus.focused_chat_id(), 5)
            raw = json.loads((Path(tmp) / "aidychat-focus.json").read_text())
            later = raw["at"] + focus.MAX_AGE_S + 1
            self.assertEqual(focus.focused_chat_id(now=later), 0)
            focus.clear_focused_chat()
            self.assertEqual(focus.focused_chat_id(), 0)


if __name__ == "__main__":
    unittest.main()
