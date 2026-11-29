"""Tests for web/sessions.py (session screens). Skipped when Flask is not installed."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _name in ("mediapipe", "cv2", "picamera2", "libcamera"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = mock.MagicMock(name=_name)

HAVE_FLASK = importlib.util.find_spec("flask") is not None


@unittest.skipUnless(HAVE_FLASK, "flask not installed")
class SessionScreensTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        import web.auth as auth
        import web.sessions as sessions
        from core.session_recorder import SessionRecorder
        from web.patients import init_patients

        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"),
                                   clock=lambda: self.now[0], watch_interval=0)
        self.db = self.rec.db
        auth.get_db = lambda: self.db
        auth._failed.clear()
        sessions.get_recorder = lambda: self.rec
        self.mappings = os.path.join(self.tmp.name, "mappings.json")
        with open(self.mappings, "w") as fh:
            json.dump({"thresholds": {"raise_minimum": 0.05, "mouth_open_minimum": 0.1},
                       "mappings": {"left_elbow_raise": "TRIANGLE"}}, fh)
        sessions.MAPPINGS_PATH = self.mappings

        base = os.path.dirname(auth.__file__)
        app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                    static_folder=os.path.join(base, "static"))
        app.config["TESTING"] = True
        app.add_url_rule("/", "dashboard", lambda: "DASHBOARD")
        auth.init_auth(app, secret_key="test-key")
        init_patients(app)
        sessions.init_sessions(app)
        self.c = app.test_client()
        self.db.create_therapist("dana", "Dana L", "password1", is_admin=True)
        self.c.post("/login", data={"username": "dana", "password": "password1"})
        self.c.post("/patients/new")
        self.c.post("/patients/P01", data={"button_right_elbow_raise": "CIRCLE",
                                           "button_mouth_open": "CROSS"})

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def start(self, **form):
        return self.c.post("/patients/P01/session/start", data={"minutes": "20", **form})

    def test_start_writes_mappings_and_opens_live(self):
        r = self.start(goal_right_elbow_raise="10")
        self.assertTrue(r.headers["Location"].endswith("/session"))
        with open(self.mappings) as fh:
            cfg = json.load(fh)
        self.assertEqual(cfg["mappings"], {"right_elbow_raise": "CIRCLE", "mouth_open": "CROSS"})
        self.assertEqual(cfg["thresholds"]["raise_minimum"], 0.05)  # kept
        st = self.c.get("/api/session/status").get_json()
        self.assertTrue(st["active"])
        self.assertEqual(st["patient_key"], "P01")
        self.assertEqual(st["planned_seconds"], 1200)
        self.assertEqual(st["goal"], {"right_elbow_raise": 10})
        self.assertEqual(st["labels"]["mouth_open"], "Mouth open")
        self.assertEqual(self.c.get("/session").status_code, 200)
        self.assertIn(b"A session is running", self.c.get("/patients/P01").data)

    def test_cannot_start_without_movements(self):
        self.c.post("/patients/new")  # P02, no movements
        r = self.c.post("/patients/P02/session/start", data={"minutes": "20"})
        self.assertIn("error=nomovements", r.headers["Location"])
        self.assertFalse(self.rec.status()["active"])

    def test_patient_finishes_early_and_sees_summary(self):
        self.start()
        self.now[0] += 120
        for _ in range(3):
            self.rec.on_event("CIRCLE", "press")
            self.rec.on_event("CIRCLE", "release")
        self.assertEqual(self.c.get("/play").status_code, 200)
        r = self.c.post("/api/session/finish").get_json()
        self.assertTrue(r["ended"])
        sid = r["session_id"]
        self.assertEqual(self.db.get_session(sid)["end_reason"], "patient_finished")
        s = self.c.get(f"/api/session/{sid}/summary").get_json()
        self.assertEqual(s["total_reps"], 3)
        self.assertEqual(s["movements"]["right_elbow_raise"]["reps"], 3)
        self.assertEqual(s["labels"]["right_elbow_raise"], "Right elbow raise")
        # finishing again does nothing
        self.assertFalse(self.c.post("/api/session/finish").get_json()["ended"])

    def test_therapist_pause_end_with_notes_and_summary_page(self):
        self.start()
        self.assertTrue(self.c.post("/api/session/pause").get_json()["paused"])
        self.rec.on_event("CIRCLE", "press")  # paused: not counted
        self.assertFalse(self.c.post("/api/session/resume").get_json()["paused"])
        self.rec.on_event("CROSS", "press")
        self.c.post("/api/session/notes", json={"notes": "tired"})
        sid = self.c.post("/api/session/end", json={"notes": "tired after 5 min"}).get_json()["session_id"]
        row = self.db.get_session(sid)
        self.assertEqual((row["end_reason"], row["notes"]), ("therapist_ended", "tired after 5 min"))
        r = self.c.get("/session")  # no session running -> last summary
        self.assertTrue(r.headers["Location"].endswith(f"/sessions/{sid}"))
        page = self.c.get(f"/sessions/{sid}").data.decode()
        self.assertIn("Ended by the therapist", page)
        self.assertIn("Reps per minute", page)
        self.c.post(f"/sessions/{sid}", data={"notes": "edited"})
        self.assertEqual(self.db.get_session(sid)["notes"], "edited")
        patient_page = self.c.get("/patients/P01").data.decode()
        self.assertIn("Therapist ended", patient_page)
        self.assertIn(f"/sessions/{sid}", patient_page)

    def test_time_up_after_20_minutes(self):
        self.start()
        self.now[0] += 20 * 60
        st = self.c.get("/api/session/status").get_json()
        self.assertFalse(st["active"])
        self.assertEqual(self.db.get_session(st["last_ended_session_id"])["end_reason"], "time_up")

    def test_csv_export(self):
        self.start()
        self.rec.on_event("CIRCLE", "press")
        sid = self.c.post("/api/session/end", json={}).get_json()["session_id"]
        r = self.c.get(f"/sessions/{sid}.csv")
        self.assertEqual(r.mimetype, "text/csv")
        lines = r.data.decode().strip().splitlines()
        self.assertEqual(lines[0], "patient_key,time,session_id,patient_id,movement,event,value,threshold")
        self.assertTrue(lines[1].startswith("P01,"))
        self.assertIn("right_elbow_raise,press", lines[1])

    def test_screens_need_sign_in(self):
        self.c.get("/logout")
        self.assertIn("/login", self.c.get("/play").headers["Location"])
        self.assertEqual(self.c.post("/api/session/finish").status_code, 401)
        self.assertEqual(self.c.get("/api/session/status").status_code, 401)


if __name__ == "__main__":
    unittest.main()
