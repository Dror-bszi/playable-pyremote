"""Bug B1 (2026-12-13): every threshold in mappings.json must reach the gesture detector.

Before the fix only delta_threshold and raise_minimum were passed on a reload, so
mouth_open_minimum / shrug_minimum (incl. per-patient values written at session start)
were ignored and the detector kept its defaults.
"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _name in ("mediapipe", "cv2", "picamera2", "libcamera", "numpy"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = mock.MagicMock(name=_name)

from core.mappings import GestureMapping  # noqa: E402
from core.vision_sensor import VisionSensor  # noqa: E402


class FakeDetector:
    """Stands in for GestureDetector: same update_thresholds() as the real one."""

    def __init__(self):
        self.thresholds = {'delta_threshold': 0.03, 'raise_minimum': 0.10,
                           'shrug_minimum': 0.05, 'mouth_open_minimum': 0.10}

    def update_thresholds(self, delta, raise_min, shrug_min=None, mouth_open_min=None):
        self.thresholds['delta_threshold'] = delta
        self.thresholds['raise_minimum'] = raise_min
        if shrug_min is not None:
            self.thresholds['shrug_minimum'] = shrug_min
        if mouth_open_min is not None:
            self.thresholds['mouth_open_minimum'] = mouth_open_min


class ThresholdReloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "mappings.json")
        self._write({"delta_threshold": 0.03, "raise_minimum": 0.05,
                     "shrug_minimum": 0.05, "mouth_open_minimum": 0.10})
        self.detector = FakeDetector()
        self.sensor = VisionSensor(gesture_detector=self.detector,
                                   gesture_mapping=GestureMapping(self.path))
        self.sensor.write_button_event_with_retry = lambda *a, **k: True

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, thresholds):
        with open(self.path, "w") as fh:
            json.dump({"thresholds": thresholds, "mappings": {"mouth_open": "TRIANGLE"}}, fh)
        # make sure the mtime changes between two writes in the same second
        t = time.time() + getattr(self, "_bump", 0)
        self._bump = getattr(self, "_bump", 0) + 2
        os.utime(self.path, (t, t))

    def test_reload_applies_all_four_thresholds(self):
        self.sensor._reload_config_if_changed()
        self._write({"delta_threshold": 0.04, "raise_minimum": 0.07,
                     "shrug_minimum": 0.12, "mouth_open_minimum": 0.07})
        self.sensor._reload_config_if_changed()
        self.assertEqual(self.detector.thresholds, {
            'delta_threshold': 0.04, 'raise_minimum': 0.07,
            'shrug_minimum': 0.12, 'mouth_open_minimum': 0.07})

    def test_missing_keys_keep_their_values(self):
        self.sensor._reload_config_if_changed()
        self._write({"delta_threshold": 0.03, "raise_minimum": 0.08})
        self.sensor._reload_config_if_changed()
        self.assertEqual(self.detector.thresholds['raise_minimum'], 0.08)
        self.assertEqual(self.detector.thresholds['mouth_open_minimum'], 0.10)


if __name__ == "__main__":
    unittest.main()
