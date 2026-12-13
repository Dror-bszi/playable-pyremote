"""Range of motion (Ido, 2026-12-13): per-frame value, peak per repetition, summary."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _name in ("mediapipe", "cv2", "picamera2", "libcamera", "numpy"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = mock.MagicMock(name=_name)

from core.gestures import FRAME_H, FRAME_W, compute_rom  # noqa: E402
import core.vision_sensor as vs  # noqa: E402
from core.session_recorder import SessionRecorder  # noqa: E402
from core.session_summary import moving_seconds, summarize  # noqa: E402


def pose_with(points):
    """33 landmarks at the origin, then the given {index: (x_px, y_px)} (pixels)."""
    lm = [NS(x=0.0, y=0.0) for _ in range(33)]
    for i, (x, y) in points.items():
        lm[i] = NS(x=x / FRAME_W, y=y / FRAME_H)
    return NS(landmark=lm)


class ComputeRomTests(unittest.TestCase):
    def test_elbow_angle_degrees(self):
        # right shoulder (12) at (300,200), hip (24) straight below
        base = {12: (300, 200), 24: (300, 400)}
        down = pose_with({**base, 14: (300, 300)})       # arm along the body
        side = pose_with({**base, 14: (200, 200)})       # arm sideways
        up = pose_with({**base, 14: (300, 100)})         # arm overhead
        self.assertAlmostEqual(compute_rom("right_elbow_raise", down, None), 0.0, places=1)
        self.assertAlmostEqual(compute_rom("right_elbow_raise", side, None), 90.0, places=1)
        self.assertAlmostEqual(compute_rom("right_elbow_raise", up, None), 180.0, places=1)
        diag = pose_with({11: (300, 200), 23: (300, 400), 13: (400, 100)})
        self.assertAlmostEqual(compute_rom("left_elbow_raise", diag, None), 135.0, places=1)

    def test_mouth_percent_of_face(self):
        lm = [NS(x=0.5, y=0.0) for _ in range(468)]
        lm[10].y, lm[152].y, lm[13].y, lm[14].y = 0.2, 0.6, 0.40, 0.44   # face 0.4, gap 0.04
        self.assertAlmostEqual(compute_rom("mouth_open", None, NS(landmark=lm)), 10.0, places=1)
        self.assertIsNone(compute_rom("mouth_open", None, None))

    def test_shrug_and_no_rom(self):
        pose = pose_with({11: (400, 190), 12: (200, 200)})   # left shoulder 10 px higher, 200 px apart
        self.assertAlmostEqual(compute_rom("left_shoulder_shrug", pose, None), 5.0, places=0)
        self.assertIsNone(compute_rom("right_arm_forward", pose, None))
        self.assertIsNone(compute_rom("right_elbow_raise", None, None))


class PeakPerRepTests(unittest.TestCase):
    def test_peak_is_saved_with_the_release(self):
        rec = mock.MagicMock()
        with mock.patch.object(vs, "SESSION_RECORDER", rec):
            s = vs.VisionSensor(gesture_detector=mock.MagicMock(frame_id=1),
                                gesture_mapping=mock.MagicMock())
            s.write_button_event_with_retry = lambda *a, **k: True
            t, ms = 0, 1_000_000
            frames = [("press", 40), ("press", 70), ("press", 95), ("press", 80),
                      ("release", 30), ("release", 10), ("release", 10), ("release", 10),
                      ("release", 10), ("release", 10), ("release", 10)]
            for action, value in frames:
                s.process_gesture_events([("CROSS", action)], t, {"CROSS": value})
                t += 40 * ms
            for action, value in [("press", 50), ("press", 60)] + [("release", 5)] * 6:
                s.process_gesture_events([("CROSS", action)], t, {"CROSS": value})
                t += 40 * ms
        calls = [c.args for c in rec.on_event.call_args_list]
        self.assertEqual(calls, [("CROSS", "press", None), ("CROSS", "release", 95),
                                 ("CROSS", "press", None), ("CROSS", "release", 60)])


class SummaryRomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"), watch_interval=0)
        self.db = self.rec.db
        self.pid = self.db.create_patient(None)["id"]

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_rom_median_max_moving_time_and_answers(self):
        self.rec.start(self.pid, None, {"right_elbow_raise": "CROSS", "mouth_open": "TRIANGLE"}, {})
        for v in (80, 100, 120):
            self.rec.on_event("CROSS", "press")
            self.rec.on_event("CROSS", "release", v)
        sid = self.rec.end(reason="patient_finished")["id"]
        self.db.set_session_feedback(sid, 6, 2)
        s = summarize(self.db, sid)
        m = s["movements"]["right_elbow_raise"]
        self.assertEqual((m["rom_median"], m["rom_max"], m["rom_unit"]), (100, 120, "deg"))
        self.assertIsNone(s["movements"]["mouth_open"]["rom_median"])
        self.assertEqual((s["effort"], s["pain"]), (6, 2))
        with self.assertRaises(ValueError):
            self.db.set_session_feedback(sid, 11, None)

    def test_moving_seconds_ignores_long_breaks(self):
        from datetime import datetime, timedelta
        t = datetime(2026, 12, 13, 10, 0, 0)
        times = [t, t + timedelta(seconds=5), t + timedelta(seconds=10),
                 t + timedelta(seconds=200), t + timedelta(seconds=210)]
        self.assertEqual(moving_seconds(times), 5 + 5 + 30 + 10)
        self.assertEqual(moving_seconds([t]), 0)


if __name__ == "__main__":
    unittest.main()
