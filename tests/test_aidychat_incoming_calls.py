"""Incoming AidyChat calls ring through the daemon while the window is closed."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidylink"))

from aidylink import daemon as daemon_mod  # noqa: E402
from aidylink import notify  # noqa: E402
from aidylink.daemon import AidylinkDaemon  # noqa: E402

CALL = {"id": 77, "chat_id": 142, "caller_name": "María", "call_type": "audio"}


class _Cloud:
    def __init__(self, *calls: dict | None) -> None:
        self.enabled = True
        self.calls = list(calls)
        self.requests = 0
        self.hangups: list[tuple[int, str]] = []

    def incoming_call(self) -> dict:
        self.requests += 1
        call = self.calls.pop(0) if len(self.calls) > 1 else self.calls[0]
        return {"call": call}

    def hangup_call(self, call_id: int, reason: str = "ended") -> dict:
        self.hangups.append((call_id, reason))
        return {}


class DaemonIncomingCallTests(unittest.TestCase):
    def _daemon(self, cloud: _Cloud) -> AidylinkDaemon:
        daemon = AidylinkDaemon.__new__(AidylinkDaemon)
        daemon.cloud = cloud
        daemon._init_call_watch()
        return daemon

    def _patches(self, *, ui_running: bool = False):
        ringtone = mock.Mock(name="ringtone")
        return (
            mock.patch.object(daemon_mod, "ui_instance_running", return_value=ui_running),
            mock.patch.object(daemon_mod, "notify_incoming_call"),
            mock.patch.object(daemon_mod, "start_ringtone", return_value=ringtone),
            mock.patch.object(daemon_mod, "stop_ringtone"),
            ringtone,
        )

    def test_ringing_call_notifies_once_per_call(self) -> None:
        cloud = _Cloud(CALL)
        daemon = self._daemon(cloud)
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring as start_ring, stop:
            for _ in range(4):
                daemon._poll_incoming_call()
        notify_call.assert_called_once()
        self.assertEqual(notify_call.call_args.args, ("María",))
        self.assertEqual(notify_call.call_args.kwargs["target"], "cloud:142")
        self.assertFalse(notify_call.call_args.kwargs["video"])
        start_ring.assert_called_once()

    def test_video_call_is_labelled_as_video(self) -> None:
        daemon = self._daemon(_Cloud({**CALL, "call_type": "video"}))
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring, stop:
            daemon._poll_incoming_call()
        self.assertTrue(notify_call.call_args.kwargs["video"])

    def test_open_window_handles_calls_itself(self) -> None:
        cloud = _Cloud(CALL)
        daemon = self._daemon(cloud)
        ui, show, ring, stop, _ = self._patches(ui_running=True)
        with ui, show as notify_call, ring as start_ring, stop:
            daemon._poll_incoming_call()
        self.assertEqual(cloud.requests, 0)  # no HTTP while the window polls
        notify_call.assert_not_called()
        start_ring.assert_not_called()

    def test_no_poll_without_cloud_session(self) -> None:
        cloud = _Cloud(CALL)
        cloud.enabled = False
        daemon = self._daemon(cloud)
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring, stop:
            daemon._poll_incoming_call()
        self.assertEqual(cloud.requests, 0)
        notify_call.assert_not_called()

    def test_ringtone_stops_when_the_caller_gives_up(self) -> None:
        cloud = _Cloud(CALL, None, CALL)
        daemon = self._daemon(cloud)
        ui, show, ring, stop, ringtone = self._patches()
        with ui, show as notify_call, ring, stop as stop_ring:
            daemon._poll_incoming_call()
            daemon._poll_incoming_call()
            # The same id showing up again never re-notifies.
            daemon._poll_incoming_call()
        stop_ring.assert_any_call(ringtone)
        notify_call.assert_called_once()

    def test_window_opening_takes_over_the_ring(self) -> None:
        daemon = self._daemon(_Cloud(CALL))
        ui, show, ring, stop, ringtone = self._patches()
        with ui, show as notify_call, ring, stop as stop_ring:
            daemon._poll_incoming_call()
        with mock.patch.object(daemon_mod, "ui_instance_running", return_value=True):
            with stop as stop_ring:
                daemon._poll_incoming_call()
        stop_ring.assert_called_with(ringtone)
        with mock.patch.object(daemon_mod, "ui_instance_running", return_value=False):
            with show as notify_call, ring, stop:
                daemon._poll_incoming_call()
        notify_call.assert_not_called()  # window closed while still ringing

    def test_a_new_call_after_the_first_rings_again(self) -> None:
        daemon = self._daemon(_Cloud(CALL, None, {**CALL, "id": 78}))
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring, stop:
            for _ in range(3):
                daemon._poll_incoming_call()
        self.assertEqual(notify_call.call_count, 2)

    def test_network_error_keeps_polling(self) -> None:
        cloud = _Cloud(CALL)
        cloud.incoming_call = mock.Mock(side_effect=RuntimeError("AidyChat network: x"))
        daemon = self._daemon(cloud)
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring, stop:
            daemon._poll_incoming_call()
        notify_call.assert_not_called()

    def test_answer_action_stops_ring_without_hanging_up(self) -> None:
        cloud = _Cloud(CALL)
        daemon = self._daemon(cloud)
        ui, show, ring, stop, ringtone = self._patches()
        with ui, show as notify_call, ring, stop as stop_ring:
            daemon._poll_incoming_call()
            on_action = notify_call.call_args.kwargs["on_action"]
            on_action("answer")
            stop_ring.assert_called_with(ringtone)
            # Until the window claims the socket the call must not ring again.
            daemon._poll_incoming_call()
        notify_call.assert_called_once()
        self.assertEqual(cloud.hangups, [])

    def test_decline_action_rejects_the_call(self) -> None:
        cloud = _Cloud(CALL)
        daemon = self._daemon(cloud)
        ui, show, ring, stop, _ = self._patches()
        with ui, show as notify_call, ring, stop:
            daemon._poll_incoming_call()
            notify_call.call_args.kwargs["on_action"]("decline")
        self.assertEqual(cloud.hangups, [(77, "declined")])


class CallNotificationTests(unittest.TestCase):
    def test_notification_offers_contestar_and_rechazar(self) -> None:
        proc = mock.Mock()
        with mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
            with mock.patch.object(notify.subprocess, "Popen", return_value=proc) as popen:
                with mock.patch.object(notify.threading, "Thread") as thread:
                    shown = notify.notify_incoming_call(
                        "María", video=True, target="cloud:142"
                    )
        self.assertTrue(shown)
        args = popen.call_args.args[0]
        self.assertIn("María te está llamando", args)
        self.assertIn("Videollamada entrante", args)
        self.assertIn("default=Contestar", args)
        self.assertIn("decline=Rechazar", args)
        self.assertEqual(args[args.index("-u") + 1], "critical")
        self.assertEqual(thread.call_args.kwargs["args"][:2], (proc, "cloud:142"))

    def test_contestar_opens_the_chat(self) -> None:
        for action in (b"default\n", b"answer\n"):
            proc = mock.Mock()
            proc.communicate.return_value = (action, None)
            callback = mock.Mock()
            with mock.patch.object(notify, "raise_or_open_ui") as open_ui:
                notify._call_action(proc, "cloud:142", callback)
            open_ui.assert_called_once_with("cloud:142")
            callback.assert_called_once_with("answer")

    def test_rechazar_does_not_open_the_window(self) -> None:
        proc = mock.Mock()
        proc.communicate.return_value = (b"decline\n", None)
        callback = mock.Mock()
        with mock.patch.object(notify, "raise_or_open_ui") as open_ui:
            notify._call_action(proc, "cloud:142", callback)
        open_ui.assert_not_called()
        callback.assert_called_once_with("decline")

    def test_dismissed_notification_does_nothing(self) -> None:
        proc = mock.Mock()
        proc.communicate.return_value = (b"", None)
        callback = mock.Mock()
        with mock.patch.object(notify, "raise_or_open_ui") as open_ui:
            notify._call_action(proc, "cloud:142", callback)
        open_ui.assert_not_called()
        callback.assert_not_called()


try:
    from aidylink import chat_window  # noqa: E402
except (ImportError, ValueError):  # GTK not installed on this runner
    chat_window = None


@unittest.skipIf(chat_window is None, "GTK no disponible")
class WindowStartupTests(unittest.TestCase):
    def test_window_checks_for_a_ringing_call_at_startup(self) -> None:
        engine = mock.Mock()
        window = mock.Mock(call_engine=engine)
        keep = chat_window.AidyChatWindow._check_incoming_now(window)
        engine.check_incoming.assert_called_once_with()
        self.assertFalse(keep)  # one-shot idle callback

    def test_ringing_call_opens_its_conversation(self) -> None:
        window = mock.Mock()
        window._active_chat_id.return_value = 0
        chat_window.AidyChatWindow._confirm_incoming(window, CALL)
        window.open_notification_target.assert_called_once_with("cloud:142")
        window.present.assert_called_once_with()


class UiInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def test_detects_a_running_window(self) -> None:
        self.assertFalse(notify.ui_instance_running())
        server = notify.UiRaiseServer()
        self.assertTrue(server.bind())
        window = mock.Mock()
        server.attach(window)
        try:
            self.assertTrue(notify.ui_instance_running())
        finally:
            server.close()
        window.present.assert_not_called()  # the probe never raises the window
        self.assertFalse(notify.ui_instance_running())

    def test_stale_socket_is_not_a_running_window(self) -> None:
        notify.ui_raise_socket_path().write_text("", encoding="utf-8")
        self.assertFalse(notify.ui_instance_running())


if __name__ == "__main__":
    unittest.main()
