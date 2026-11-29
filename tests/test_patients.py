"""Tests for web/patients.py (patients pages). Skipped when Flask is not installed."""
import importlib.util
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
class PatientPagesTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        from core.session_recorder import SessionRecorder
        import web.auth as auth
        import web.sessions as sessions
        from web.patients import init_patients

        self.tmp = tempfile.TemporaryDirectory()
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"), watch_interval=0)
        self.db = self.rec.db
        auth.get_db = lambda: self.db
        sessions.get_recorder = lambda: self.rec
        auth._failed.clear()
        base = os.path.dirname(auth.__file__)
        app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                    static_folder=os.path.join(base, "static"))
        app.config["TESTING"] = True
        app.add_url_rule("/", "dashboard", lambda: "DASHBOARD")
        auth.init_auth(app, secret_key="test-key")
        init_patients(app)
        sessions.init_sessions(app)
        self.client = app.test_client()
        self.db.create_therapist("dana", "Dana L", "password1", is_admin=True)
        self.db.create_therapist("yossi", "Yossi K", "password1")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def login(self, user="dana"):
        self.client.post("/login", data={"username": user, "password": "password1"})

    def test_needs_sign_in(self):
        r = self.client.get("/patients")
        self.assertIn("/login", r.headers["Location"])
        r = self.client.post("/patients/new")
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.db.query("SELECT * FROM patients"), [])

    def test_create_shows_key_once(self):
        self.login()
        r = self.client.post("/patients/new")
        self.assertTrue(r.headers["Location"].endswith("/patients/P01"))
        page = self.client.get("/patients/P01").data.decode()
        self.assertIn("New patient created", page)
        self.assertIn("by Dana L", page)
        page = self.client.get("/patients/P01").data.decode()
        self.assertNotIn("New patient created", page)  # message only right after creating
        self.client.post("/patients/new")
        self.assertEqual(self.db.next_patient_key(), "P03")

    def test_open_by_key_any_therapist(self):
        self.login()
        self.client.post("/patients/new")
        self.client.get("/logout")
        self.login("yossi")  # a different, non-admin therapist
        r = self.client.post("/patients/open", data={"key": " p01 "})
        self.assertTrue(r.headers["Location"].endswith("/patients/P01"))
        self.assertEqual(self.client.get("/patients/P01").status_code, 200)
        r = self.client.post("/patients/open", data={"key": "P42"})
        self.assertEqual(r.status_code, 404)
        self.assertIn(b"No patient with key", r.data)
        self.assertEqual(self.client.get("/patients/P42").status_code, 404)

    def test_no_list_of_all_patients(self):
        self.login()
        for _ in range(3):
            self.client.post("/patients/new")
        page = self.client.get("/patients").data.decode()
        self.assertNotIn("P03", page)  # the hint text mentions P01/P02 as examples only

    def test_save_movements(self):
        """Therapist ticks movements only; buttons get defaults until the patient picks."""
        self.login()
        self.client.post("/patients/new")
        pid = self.db.get_patient_by_key("P01")["id"]
        r = self.client.post("/patients/P01", data={"move_right_elbow_raise": "1",
                                                    "move_mouth_open": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Movements saved", r.data)
        saved = self.db.get_patient_movements(pid)
        self.assertEqual(set(saved), {"right_elbow_raise", "mouth_open"})
        self.assertEqual(len(set(saved.values())), 2)            # one button each
        self.assertNotIn(b'name="button_', r.data)                # no button choice for the therapist

    def test_patient_choice_kept_when_therapist_edits(self):
        self.login()
        self.client.post("/patients/new")
        pid = self.db.get_patient_by_key("P01")["id"]
        self.client.post("/patients/P01", data={"move_right_elbow_raise": "1", "move_mouth_open": "1"})
        self.db.set_patient_buttons(pid, {"right_elbow_raise": "TRIANGLE", "mouth_open": "R1"})
        # therapist adds a movement: the patient's existing choices stay, the new one gets a free default
        self.client.post("/patients/P01", data={"move_right_elbow_raise": "1", "move_mouth_open": "1",
                                                "move_left_elbow_raise": "1"})
        saved = self.db.get_patient_movements(pid)
        self.assertEqual(saved["right_elbow_raise"], "TRIANGLE")
        self.assertEqual(saved["mouth_open"], "R1")
        self.assertNotIn(saved["left_elbow_raise"], ("TRIANGLE", "R1"))

    def test_empty_refused(self):
        self.login()
        self.client.post("/patients/new")
        r = self.client.post("/patients/P01", data={})
        self.assertEqual(r.status_code, 400)
        self.assertIn(b"at least one movement", r.data)

    def test_hidden_patient_cannot_be_opened(self):
        self.login()
        self.client.post("/patients/new")
        self.db.hide_patient(self.db.get_patient_by_key("P01")["id"])
        self.assertEqual(self.client.get("/patients/P01").status_code, 404)


if __name__ == "__main__":
    unittest.main()
