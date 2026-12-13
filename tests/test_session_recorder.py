"""Tests for core/storage.py and core/session_recorder.py (stdlib only).

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# core/__init__.py imports the camera/vision stack. These tests don't need it,
# so stub the heavy modules when they are not installed (e.g. Windows demo PC).
import importlib.util  # noqa: E402
from unittest import mock  # noqa: E402
for _name in ("mediapipe", "cv2", "picamera2", "libcamera"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = mock.MagicMock(name=_name)

from core.storage import Database, check_password, hash_password  # noqa: E402
from core.session_recorder import SessionRecorder, write_mappings_config  # noqa: E402


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_password_hash(self):
        h = hash_password("secret")
        self.assertNotIn("secret", h)
        self.assertTrue(check_password("secret", h))
        self.assertFalse(check_password("wrong", h))
        self.assertFalse(check_password("secret", "garbage"))

    def test_therapist_sign_in(self):
        t = self.db.create_therapist("Dana", "Dana L", "pw1", is_admin=True)
        self.assertNotIn("password_hash", t)
        self.assertEqual(self.db.authenticate("dana", "pw1")["id"], t["id"])
        self.assertIsNone(self.db.authenticate("dana", "bad"))
        with self.assertRaises(Exception):
            self.db.create_therapist("dana", "dup", "x")  # username is unique

    def test_patient_keys(self):
        self.assertEqual(self.db.create_patient(None)["patient_key"], "P01")
        self.assertEqual(self.db.create_patient(None)["patient_key"], "P02")
        self.assertIsNotNone(self.db.get_patient_by_key(" p02 "))
        self.assertIsNone(self.db.get_patient_by_key("P99"))

    def test_patient_key_unique_and_never_changes(self):
        p1 = self.db.create_patient(None)
        p2 = self.db.create_patient(None)
        with self.assertRaises(Exception):  # unique
            self.db.execute("UPDATE patients SET patient_key = ? WHERE id = ?", (p1["patient_key"], p2["id"]))
        with self.assertRaises(Exception):  # never changes
            self.db.execute("UPDATE patients SET patient_key = 'P77' WHERE id = ?", (p1["id"],))
        # Since schema 4 (Ido, 2026-12-13) therapists may delete patients in the cloud app,
        # so the old "never deleted" trigger is gone; hiding still keeps the key taken.
        self.db.hide_patient(p2["id"])
        self.assertIsNone(self.db.get_patient_by_key(p2["patient_key"]))
        self.assertEqual(self.db.create_patient(None)["patient_key"], "P03")  # P02 not reused
        self.assertEqual(self.db.query_one("SELECT patient_key FROM patients WHERE id = ?",
                                           (p1["id"],))["patient_key"], "P01")

    def test_movements_need_own_button(self):
        p = self.db.create_patient(None)
        with self.assertRaises(ValueError):
            self.db.set_patient_movements(p["id"], {"mouth_open": "CROSS", "right_elbow_raise": "CROSS"})
        with self.assertRaises(ValueError):
            self.db.set_patient_movements(p["id"], {"jump": "CROSS"})
        self.db.set_patient_movements(p["id"], {"mouth_open": "cross", "right_elbow_raise": "CIRCLE"})
        self.db.set_patient_movements(p["id"], {"left_elbow_raise": "TRIANGLE"})  # replaces
        self.assertEqual(self.db.get_patient_movements(p["id"]), {"left_elbow_raise": "TRIANGLE"})

    def test_thresholds_upsert(self):
        p = self.db.create_patient(None)
        self.db.set_patient_thresholds(p["id"], {"raise_minimum": 0.1})
        self.db.set_patient_thresholds(p["id"], {"raise_minimum": 0.08, "mouth_open_minimum": 0.12})
        self.assertEqual(self.db.get_patient_thresholds(p["id"]),
                         {"raise_minimum": 0.08, "mouth_open_minimum": 0.12})


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "t.db")
        self.now = [1000.0]
        self.rec = SessionRecorder(self.db_path, clock=lambda: self.now[0], watch_interval=0)
        self.therapist = self.rec.db.create_therapist("dana", "Dana", "pw")
        self.patient = self.rec.db.create_patient(self.therapist["id"])
        self.moves = {"right_elbow_raise": "CIRCLE", "mouth_open": "CROSS"}
        self.thr = {"raise_minimum": 0.1, "mouth_open_minimum": 0.1}

    def tearDown(self):
        self.rec.db.close()
        self.tmp.cleanup()

    def start(self, **kw):
        return self.rec.start(self.patient["id"], self.therapist["id"], self.moves, self.thr, **kw)

    def test_no_session_records_nothing(self):
        self.rec.on_event("CIRCLE", "press")
        self.assertEqual(self.rec.db.query("SELECT * FROM events"), [])

    def test_counts_reps_per_movement(self):
        s = self.start(goal={"right_elbow_raise": 10})
        for _ in range(3):
            self.rec.on_event("CIRCLE", "press")
            self.rec.on_event("CIRCLE", "release")
        self.rec.on_event("CROSS", "press")
        self.rec.on_event("SQUARE", "press")  # not this patient's button: ignored
        st = self.rec.status()
        self.assertEqual(st["counts"], {"right_elbow_raise": 3, "mouth_open": 1})
        self.assertEqual(st["goal"], {"right_elbow_raise": 10})
        self.rec.end(notes="good session")
        self.assertEqual(self.rec.db.session_rep_counts(s["id"]),
                         {"right_elbow_raise": 3, "mouth_open": 1})
        ev = self.rec.db.session_events(s["id"])
        self.assertEqual(len(ev), 7)
        self.assertEqual(ev[0]["threshold"], 0.1)
        row = self.rec.db.get_session(s["id"])
        self.assertEqual(row["notes"], "good session")
        self.assertEqual(row["end_reason"], "therapist_ended")
        self.assertEqual(json.loads(row["settings_json"])["movements"], self.moves)

    def test_pause_ignores_events(self):
        s = self.start()
        self.rec.pause()
        self.rec.on_event("CIRCLE", "press")
        self.assertTrue(self.rec.status()["paused"])
        self.rec.resume()
        self.rec.on_event("CIRCLE", "press")
        self.rec.end()
        self.assertEqual(self.rec.db.session_rep_counts(s["id"]), {"right_elbow_raise": 1})
        self.assertGreaterEqual(self.rec.db.get_session(s["id"])["paused_seconds"], 0)

    def test_one_session_at_a_time_and_own_buttons(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.start()
        self.rec.end()
        with self.assertRaises(ValueError):
            self.rec.start(self.patient["id"], None, {"mouth_open": "X", "right_elbow_raise": "X"}, {})

    def test_crash_closes_open_session(self):
        s = self.start()
        self.rec.on_event("CIRCLE", "press")
        # Simulate a restart: a new recorder on the same file
        rec2 = SessionRecorder(self.db_path)
        row = rec2.db.get_session(s["id"])
        self.assertEqual(row["end_reason"], "crash")
        self.assertIsNotNone(row["ended_at"])
        rec2.db.close()

    def test_on_event_never_raises(self):
        self.start()
        self.rec.db.close()  # broken storage
        self.rec.on_event("CIRCLE", "press")  # must not raise

    def test_threads(self):
        s = self.start()
        def worker():
            for _ in range(50):
                self.rec.on_event("CIRCLE", "press")
        ts = [threading.Thread(target=worker) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.rec.end()
        self.assertEqual(self.rec.db.session_rep_counts(s["id"]), {"right_elbow_raise": 200})


class SessionTimeTests(unittest.TestCase):
    """Session length, auto end, pause, idle time (fake clock)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"),
                                   clock=lambda: self.now[0], watch_interval=0)
        self.patient = self.rec.db.create_patient(None)

    def tearDown(self):
        self.rec.db.close()
        self.tmp.cleanup()

    def start(self, minutes=20):
        return self.rec.start(self.patient["id"], None, {"right_elbow_raise": "CIRCLE"}, {},
                              planned_minutes=minutes)

    def test_default_20_minutes_then_time_up(self):
        s = self.start()
        self.assertEqual(self.rec.status()["planned_seconds"], 1200)
        self.now[0] += 1199
        self.assertTrue(self.rec.status()["active"])
        self.assertAlmostEqual(self.rec.status()["remaining_seconds"], 1, places=1)
        self.now[0] += 1
        st = self.rec.status()
        self.assertFalse(st["active"])
        self.assertEqual(st["last_ended_session_id"], s["id"])
        self.now[0] += 30
        self.assertEqual(self.rec.status()["last_ended_seconds_ago"], 30)
        self.assertEqual(self.rec.db.get_session(s["id"])["end_reason"], "time_up")

    def test_paused_time_does_not_count(self):
        s = self.start(minutes=1)
        self.now[0] += 30
        self.rec.pause()
        self.now[0] += 600  # long pause
        self.assertTrue(self.rec.status()["active"])
        self.rec.resume()
        self.assertAlmostEqual(self.rec.status()["remaining_seconds"], 30, places=1)
        self.now[0] += 30
        self.assertFalse(self.rec.status()["active"])
        self.assertAlmostEqual(self.rec.db.get_session(s["id"])["paused_seconds"], 600, places=1)

    def test_patient_finishes_early(self):
        s = self.start()
        self.now[0] += 300
        self.rec.end(reason="patient_finished")
        self.assertEqual(self.rec.db.get_session(s["id"])["end_reason"], "patient_finished")
        with self.assertRaises(ValueError):
            self.rec.end(reason="whatever")

    def test_idle_time(self):
        self.start()
        self.now[0] += 40
        self.assertEqual(self.rec.status()["seconds_since_last_rep"], 40)
        self.rec.on_event("CIRCLE", "press")
        self.now[0] += 5
        self.assertEqual(self.rec.status()["seconds_since_last_rep"], 5)

    def test_length_limits(self):
        with self.assertRaises(ValueError):
            self.start(minutes=0)
        with self.assertRaises(ValueError):
            self.rec.start(self.patient["id"], None, {}, {})

    def test_timer_thread_ends_session(self):
        import time as _t
        rec = SessionRecorder(os.path.join(self.tmp.name, "t2.db"), watch_interval=0.05)
        p = rec.db.create_patient(None)
        s = rec.start(p["id"], None, {"mouth_open": "CROSS"}, {}, planned_minutes=1)
        rec._started_mono -= 61  # pretend a minute has passed
        _t.sleep(0.3)
        self.assertEqual(rec.db.get_session(s["id"])["end_reason"], "time_up")
        rec.db.close()


class SummaryTests(unittest.TestCase):
    def setUp(self):
        from core.session_summary import summarize
        self.summarize = summarize
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "t.db"))
        self.patient = self.db.create_patient(None)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def make_session(self, start, end, events, paused=0, goal=None):
        sid = f"s-{start}"
        self.db.insert("sessions", {
            "id": sid, "patient_id": self.patient["id"], "therapist_id": None,
            "started_at": f"2026-11-29T{start}.000+00:00", "ended_at": f"2026-11-29T{end}.000+00:00",
            "paused_seconds": paused, "planned_minutes": 20, "end_reason": "time_up",
            "goal_json": json.dumps(goal) if goal else None,
            "settings_json": json.dumps({"movements": {"right_elbow_raise": "CIRCLE",
                                                       "mouth_open": "CROSS"}, "thresholds": {}}),
            "created_at": "x", "updated_at": "x"})
        for i, (t, m, ev) in enumerate(events):
            self.db.insert("events", {"id": f"{sid}-{i}", "time": f"2026-11-29T{t}+00:00",
                                      "session_id": sid, "patient_id": self.patient["id"],
                                      "movement": m, "event": ev})
        return sid

    def test_summary_numbers(self):
        sid = self.make_session("10:00:00", "10:03:00", [
            ("10:00:10.000", "right_elbow_raise", "press"), ("10:00:11.000", "right_elbow_raise", "release"),
            ("10:00:20.000", "right_elbow_raise", "press"), ("10:00:20.100", "right_elbow_raise", "release"),
            ("10:01:30.000", "right_elbow_raise", "press"), ("10:01:32.000", "right_elbow_raise", "release"),
            ("10:02:59.000", "mouth_open", "press"),  # no release: hold unknown
        ], paused=60, goal={"right_elbow_raise": 3, "mouth_open": 5})
        s = self.summarize(self.db, sid)
        e = s["movements"]["right_elbow_raise"]
        self.assertEqual(s["total_reps"], 4)
        self.assertEqual(s["active_seconds"], 120)
        self.assertEqual((e["reps"], e["short_reps"], e["steady_reps"]), (3, 1, 2))
        self.assertEqual(e["steady_percent"], 67)
        self.assertEqual(e["median_hold_s"], 1.0)
        self.assertEqual(e["reps_per_min"], 1.5)
        self.assertTrue(e["goal_reached"])
        mo = s["movements"]["mouth_open"]
        self.assertEqual((mo["reps"], mo["short_reps"], mo["avg_hold_s"]), (1, 0, None))
        self.assertFalse(mo["goal_reached"])
        self.assertEqual(s["per_minute"]["right_elbow_raise"], [2, 1, 0])
        self.assertEqual(s["per_minute"]["mouth_open"], [0, 0, 1])
        self.assertIsNone(s["vs_previous"])

    def test_compares_with_previous_session(self):
        self.make_session("09:00:00", "09:01:00", [("09:00:10.000", "mouth_open", "press")])
        sid = self.make_session("10:00:00", "10:01:00", [
            ("10:00:10.000", "mouth_open", "press"), ("10:00:20.000", "mouth_open", "press"),
            ("10:00:30.000", "right_elbow_raise", "press")])
        v = self.summarize(self.db, sid)["vs_previous"]
        self.assertEqual(v["total_change"], 2)
        self.assertEqual(v["per_movement_change"], {"right_elbow_raise": 1, "mouth_open": 1})

    def test_empty_session(self):
        sid = self.make_session("10:00:00", "10:00:30", [])
        s = self.summarize(self.db, sid)
        self.assertEqual(s["total_reps"], 0)
        self.assertIsNone(s["movements"]["mouth_open"]["steady_percent"])


class OnlyMovementsAreCounted(unittest.TestCase):
    """Reps come only from body movements, never from DualSense buttons.

    Controller buttons go C++ producer -> pipe -> PS5 (and the touchpad goes
    main.py TouchpadReader -> pipe); neither passes through the vision sensor.
    The recorder must only be called from core/vision_sensor.py.
    """

    def test_recorder_called_only_from_vision_sensor(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        callers = []
        for folder, _dirs, files in os.walk(root):
            if any(part in folder for part in ("venv", ".git", "tests", "__pycache__")):
                continue
            for f in files:
                if f.endswith((".py", ".cpp")) and f != "session_recorder.py":
                    path = os.path.join(folder, f)
                    with open(path, encoding="utf-8", errors="ignore") as fh:
                        if "RECORDER.on_event(" in fh.read():
                            callers.append(os.path.relpath(path, root).replace(os.sep, "/"))
        self.assertEqual(callers, ["core/vision_sensor.py"])


class MappingsConfigTests(unittest.TestCase):
    def test_write_keeps_other_thresholds(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mappings.json")
            with open(path, "w") as fh:
                json.dump({"thresholds": {"delta_threshold": 0.01, "raise_minimum": 0.05},
                           "mappings": {"mouth_open": "CROSS"}}, fh)
            write_mappings_config({"right_elbow_raise": "CIRCLE"}, {"raise_minimum": 0.12}, path)
            with open(path) as fh:
                cfg = json.load(fh)
            self.assertEqual(cfg["mappings"], {"right_elbow_raise": "CIRCLE"})
            self.assertEqual(cfg["thresholds"], {"delta_threshold": 0.01, "raise_minimum": 0.12})


if __name__ == "__main__":
    unittest.main()
