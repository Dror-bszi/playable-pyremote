"""Patient sign-in on the Pi and the patient dashboard API (decision 2026-11-29).

Skipped when Flask is not installed.
"""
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
class PatientAccessTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        import web.auth as auth
        import web.sessions as sessions
        from core.session_recorder import SessionRecorder
        from web.patients import init_patients
        from web.patient_api import init_patient_api

        self.tmp = tempfile.TemporaryDirectory()
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"), clock=lambda: 1000.0,
                                   watch_interval=0)
        self.db = self.rec.db
        auth.get_db = lambda: self.db
        auth._failed.clear()
        sessions.get_recorder = lambda: self.rec
        self.mappings = os.path.join(self.tmp.name, "mappings.json")
        with open(self.mappings, "w") as fh:
            json.dump({"thresholds": {"raise_minimum": 0.05, "mouth_open_minimum": 0.1},
                       "mappings": {}}, fh)
        sessions.MAPPINGS_PATH = self.mappings

        base = os.path.dirname(auth.__file__)
        app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                    static_folder=os.path.join(base, "static"))
        app.config["TESTING"] = True
        app.add_url_rule("/", "dashboard", lambda: "DASHBOARD")
        app.add_url_rule("/api/status", "status", lambda: {"ok": True})
        app.add_url_rule("/api/thresholds", "thr", lambda: {"t": 1}, methods=["GET", "POST"])
        auth.init_auth(app, secret_key="test-key")
        init_patients(app)
        sessions.init_sessions(app)
        init_patient_api(app)
        self.app = app

        # A therapist creates P01 with two movements; we keep the shown password.
        self.db.create_therapist("dana", "Dana L", "password1", is_admin=True)
        t = app.test_client()
        t.post("/login", data={"username": "dana", "password": "password1"})
        t.post("/patients/new")
        page = t.get("/patients/P01").data.decode()
        self.password = page.split("password <strong")[1].split(">")[1].split("<")[0]
        t.post("/patients/P01", data={"move_right_elbow_raise": "1", "move_mouth_open": "1"})
        self.pid = self.db.get_patient_by_key("P01")["id"]
        self.c = app.test_client()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def sign_in(self, key="P01", password=None):
        return self.c.post("/patient-login", data={"key": key, "password": password or self.password})

    # -- sign-in

    def test_password_shown_once_and_hashed(self):
        self.assertEqual(len(self.password), 8)
        row = self.db.query_one("SELECT password_hash FROM patients WHERE id = ?", (self.pid,))
        self.assertTrue(row["password_hash"].startswith("pbkdf2_sha256$"))
        self.assertNotIn(self.password, row["password_hash"])

    def test_sign_in_and_wrong_password(self):
        r = self.sign_in(password="WRONGPWD")
        self.assertEqual(r.status_code, 401)
        self.assertIn(b"don&#39;t match", r.data)  # wording changed 2026-12-13
        r = self.sign_in(key=" p01 ", password=self.password.lower())   # case-insensitive
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.c.get("/").data, b"DASHBOARD")

    def test_signed_out_goes_to_patient_login(self):
        r = self.c.get("/")
        self.assertIn("/patient-login", r.headers["Location"])
        self.assertIn("/login", self.c.get("/patients").headers["Location"])  # therapist page

    def test_reset_password(self):
        old = self.password
        new = self.db.reset_patient_password(self.pid)
        self.assertEqual(self.sign_in(password=old).status_code, 401)
        self.assertEqual(self.sign_in(password=new).status_code, 302)

    def test_hidden_patient_cannot_sign_in(self):
        self.db.hide_patient(self.pid)
        self.assertEqual(self.sign_in().status_code, 401)

    # -- what a patient may open

    def test_patient_permissions(self):
        self.sign_in()
        self.assertEqual(self.c.get("/api/status").status_code, 200)
        self.assertEqual(self.c.get("/api/thresholds").status_code, 200)       # read-only
        self.assertEqual(self.c.post("/api/thresholds").status_code, 403)      # therapist only
        self.assertEqual(self.c.get("/patients").status_code, 403)
        self.assertEqual(self.c.get("/patients/P01").status_code, 403)
        self.assertEqual(self.c.get("/therapists").status_code, 403)
        self.assertEqual(self.c.post("/api/session/buttons", json={}).status_code, 403)

    # -- patient dashboard API

    def test_me_and_buttons_outside_session(self):
        self.sign_in()
        me = self.c.get("/api/patient/me").get_json()
        self.assertEqual(me["patient_key"], "P01")
        self.assertEqual(set(me["movements"]), {"right_elbow_raise", "mouth_open"})
        self.assertFalse(me["session"]["active"])
        r = self.c.post("/api/patient/buttons",
                        json={"movements": {"right_elbow_raise": "TRIANGLE", "mouth_open": "R1"}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.db.get_patient_movements(self.pid),
                         {"right_elbow_raise": "TRIANGLE", "mouth_open": "R1"})
        r = self.c.post("/api/patient/buttons",
                        json={"movements": {"right_elbow_raise": "R1", "mouth_open": "R1"}})
        self.assertEqual(r.status_code, 400)

    def test_start_change_buttons_and_end(self):
        self.sign_in()
        self.c.post("/api/patient/buttons",
                    json={"movements": {"right_elbow_raise": "CIRCLE", "mouth_open": "CROSS"}})
        r = self.c.post("/api/patient/session/start", json={"minutes": 20})
        self.assertEqual(r.status_code, 200)
        with open(self.mappings) as fh:
            self.assertEqual(json.load(fh)["mappings"], {"right_elbow_raise": "CIRCLE", "mouth_open": "CROSS"})
        self.assertEqual(self.c.post("/api/patient/session/start", json={}).status_code, 409)
        self.rec.on_event("CIRCLE", "press")
        self.rec.on_event("CIRCLE", "release")
        # change buttons mid-session
        self.c.post("/api/patient/buttons",
                    json={"movements": {"right_elbow_raise": "SQUARE", "mouth_open": "CROSS"}})
        self.rec.on_event("SQUARE", "press")
        me = self.c.get("/api/patient/me").get_json()
        self.assertTrue(me["session"]["active"])
        self.assertEqual(me["session"]["counts"]["right_elbow_raise"], 2)
        self.assertEqual(me["movements"]["right_elbow_raise"], "SQUARE")
        r = self.c.post("/api/patient/session/end")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertEqual(d["summary"]["total_reps"], 2)
        row = self.db.get_session(d["session_id"])
        self.assertEqual(row["end_reason"], "patient_finished")
        self.assertIsNone(row["therapist_id"])
        self.assertEqual(self.db.get_patient_movements(self.pid)["right_elbow_raise"], "SQUARE")

    def test_cannot_start_without_movements_or_during_other_session(self):
        t = self.app.test_client()
        t.post("/login", data={"username": "dana", "password": "password1"})
        t.post("/patients/new")                                     # P02, no movements
        pw2 = self.db.reset_patient_password(self.db.get_patient_by_key("P02")["id"])
        self.sign_in()
        self.assertEqual(self.c.post("/api/patient/session/start", json={}).status_code, 200)
        other = self.app.test_client()
        other.post("/patient-login", data={"key": "P02", "password": pw2})
        r = other.post("/api/patient/session/start", json={})
        self.assertIn(r.status_code, (400, 409))
        self.assertEqual(other.post("/api/patient/session/end").status_code, 409)  # not theirs


if __name__ == "__main__":
    unittest.main()
