"""AidyChat call engine: media pipeline and session isolation."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidylink"))

try:
    from aidylink import calls  # noqa: E402
except (ImportError, ValueError):  # GStreamer not installed on this runner
    calls = None


class _Bridge:
    def __init__(self) -> None:
        self.cfg = SimpleNamespace(cloud=SimpleNamespace(turn_server=""))
        self.hangups: list[tuple[int, str]] = []

    def hangup_call(self, call_id: int, reason: str = "ended") -> dict:
        self.hangups.append((call_id, reason))
        return {}


@unittest.skipIf(calls is None, "GStreamer no disponible")
class PipelineTests(unittest.TestCase):
    def test_audio_only_has_no_camera(self) -> None:
        description = calls.pipeline_description(send_video=False, local_preview=False)
        self.assertIn("webrtcbin", description)
        self.assertIn("opusenc", description)
        self.assertIn("volume name=micvol", description)
        self.assertNotIn("autovideosrc", description)

    def test_video_is_scaled_and_encoded_in_real_time(self) -> None:
        description = calls.pipeline_description(send_video=True, local_preview=True)
        self.assertIn("width=[160,640]", description)
        self.assertIn("cpu-used=8", description)
        self.assertIn("deadline=1", description)
        self.assertIn("gtksink name=localview", description)

    def test_no_preview_without_surface(self) -> None:
        description = calls.pipeline_description(send_video=True, local_preview=False)
        self.assertNotIn("gtksink", description)

    def test_missing_packages_names_debian_packages(self) -> None:
        for package in calls.missing_packages(video=True):
            self.assertTrue(package.startswith(("gir1.2-", "gstreamer1.0-")), package)


@unittest.skipIf(calls is None, "GStreamer no disponible")
class SessionTests(unittest.TestCase):
    def _engine(self) -> tuple[object, list[str], list[str]]:
        statuses: list[str] = []
        finished: list[str] = []
        engine = calls.NativeCall(
            _Bridge(),
            on_status=statuses.append,
            on_incoming=lambda _call: None,
            on_finished=lambda: finished.append("done"),
        )
        return engine, statuses, finished

    def test_late_end_from_previous_call_is_ignored(self) -> None:
        engine, statuses, finished = self._engine()
        old = engine._begin(video=False, push_to_talk=False, offerer=True, peer="Ana")
        engine.phase = calls.PHASE_OUTGOING
        engine._end(old, "fin 1", None)
        new = engine._begin(video=False, push_to_talk=False, offerer=True, peer="Luis")
        engine.phase = calls.PHASE_ACTIVE
        engine._end(old, "respuesta tardía", None)  # stale session id
        self.assertEqual(engine.phase, calls.PHASE_ACTIVE)
        self.assertEqual(finished, ["done"])
        engine._end(new, "fin 2", None)
        self.assertEqual(engine.phase, calls.PHASE_IDLE)
        self.assertEqual(statuses, ["fin 1", "fin 2"])

    def test_push_to_talk_opens_microphone_only_while_pressed(self) -> None:
        engine, _statuses, _finished = self._engine()
        engine._begin(video=False, push_to_talk=True, offerer=True, peer="Ana")
        self.assertTrue(engine.muted)
        engine.talk(True)
        self.assertFalse(engine.muted)
        engine.talk(False)
        self.assertTrue(engine.muted)

    def test_talk_does_not_mute_a_normal_call(self) -> None:
        engine, _statuses, _finished = self._engine()
        engine._begin(video=False, push_to_talk=False, offerer=True, peer="Ana")
        engine.talk(False)
        self.assertFalse(engine.muted)

    def test_hangup_tells_the_server(self) -> None:
        engine, _statuses, _finished = self._engine()
        engine._begin(video=False, push_to_talk=False, offerer=True, peer="Ana")
        engine.phase = calls.PHASE_ACTIVE
        engine.call = {"id": 42}
        engine.hangup()
        engine._sender.shutdown(wait=True)
        self.assertEqual(engine.bridge.hangups, [(42, "ended")])
        self.assertIsNone(engine.call)


if __name__ == "__main__":
    unittest.main()
