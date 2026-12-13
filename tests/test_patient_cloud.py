"""Patients from the cloud therapist app on the Pi (decision 2026-12-13).

Username sign-in, forced password change, "My sessions", staff-only cloud screen.
Skipped when Flask is not installed.
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
import uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _name in ("mediapipe", "cv2", "picamera2", "libcamera"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = mock.MagicMock(name=_name)

HAVE_FLASK = importlib.util.find_spec("flask") is not None


@unittest.skipUnless(HAVE_FLASK, "flask not installed")
class PatientCloudTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        import web.auth as auth
        import web.sessions as sessions
        from core import cloud_sync
        from core.session_recorder import SessionRecorder
        from core.storage import hash_password, now_iso
        from web.cloud import init_cloud
        from web.patient_api import init_patient_api
        from web.patients import init_patients

        self.tmp = tempfile.TemporaryDirectory()
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"), clock=lambda: 1000.0,
                                   watch_interval=0)
        self.db = self.rec.db
        auth.get_db = lambda: self.db
        auth._failed.clear()
        sessions.get_recorder = lambda: self.rec
        self.mappings = os.path.join(self.tmp.name, "mappings.json")
        with open(self.mappings, "w") as fh:
            json.dump({"thresholds": {"raise_minimum": 0.05}, "mappings": {}}, fh)
        sessions.MAPPINGS_PATH = self.mappings
        self.triggers = []
        cloud_sync.SYNC = mock.MagicMock(status={"enabled": True, "online": False})
        cloud_sync.SYNC.trigger.side_effect = lambda: self.triggers.append(1)
        self.addCleanup(setattr, cloud_sync, "SYNC", None)

        base = os.path.dirname(auth.__file__)
        app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                    static_folder=os.path.join(base, "static"))
        app.config["TESTING"] = True
        app.add_url_rule("/", "dashboard", lambda: "DASHBOARD")
        app.add_url_rule("/api/status", "status", lambda: {"ok": True})
        auth.init_auth(app, secret_key="test-key")
        init_patients(app)
        sessions.init_sessions(app)
        init_patient_api(app)
        init_cloud(app, start=False)
        self.app = app

        # The Pi has a staff account (else signed-out visitors go to /first-run)
        self.db.create_therapist("staff", "Staff", "password1", is_admin=True)
        # A patient as the cloud sync stores it
        self.pid = str(uuid.uuid4())
        t = now_iso()
        self.db.insert("patients", {
            "id": self.pid, "patient_key": self.pid, "password_hash": hash_password("First123"),
            "active": 1, "created_at": t, "updated_at": t, "synced_at": t,
            "full_name": "Dana Levi", "username": "dana", "must_change_password": 1,
            "password_changed_at": t, "password_pending": 0, "source": "cloud"})
        self.db.set_patient_movements(self.pid, {"right_elbow_raise": "CROSS", "mouth_open": "TRIANGLE"})
        self.c = app.test_client()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def sign_in(self, username="dana", password="First123"):
        return self.c.post("/patient-login", data={"username": username, "password": password})

    def choose_password(self, pw="MyOwn99", pw2=None):
        return self.c.post("/patient/password", data={"password": pw, "password2": pw2 or pw})

    def test_wrong_password_is_case_sensitive_and_friendly(self):
        r = self.sign_in(password="first123")
        self.assertEqual(r.status_code, 401)
        self.assertIn(b"case-sensitive", r.data)
        self.assertEqual(self.sign_in(username="nobody").status_code, 401)

    def test_first_sign_in_forces_new_password(self):
        r = self.sign_in(username=" Dana ")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/patient/password", r.headers["Location"])
        self.assertIn("/patient/password", self.c.get("/").headers["Location"])  # dashboard blocked
        self.assertEqual(self.c.get("/api/patient/me").status_code, 403)          # API blocked
        self.assertIn(b"Dana Levi", self.c.get("/patient/password").data)

    def test_choose_password_rules(self):
        self.sign_in()
        self.assertEqual(self.choose_password("abc").status_code, 400)                 # too short
        self.assertEqual(self.choose_password("Abcdef1", "Abcdef2").status_code, 400)  # not the same
        r = self.choose_password("MyOwn99")
        self.assertEqual(r.status_code, 302)
        p = self.db.get_patient(self.pid)
        self.assertEqual((p["must_change_password"], p["password_pending"]), (0, 1))
        self.assertTrue(self.triggers)                                   # sync asked to upload it
        self.assertEqual(self.c.get("/").data, b"DASHBOARD")
        self.c.get("/logout")
        self.assertEqual(self.sign_in(password="First123").status_code, 401)
        self.assertEqual(self.sign_in(password="MyOwn99").status_code, 302)

    def test_voluntary_change_needs_current_password(self):
        self.sign_in()
        self.choose_password("MyOwn99")
        r = self.c.post("/patient/password", data={"current": "wrong", "password": "Next1234",
                                                   "password2": "Next1234"})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/patient/password", data={"current": "MyOwn99", "password": "Next1234",
                                                   "password2": "Next1234"})
        self.assertEqual(r.status_code, 302)

    def test_me_has_name_and_cloud_state(self):
        self.sign_in()
        self.choose_password()
        me = self.c.get("/api/patient/me").get_json()
        self.assertEqual((me["full_name"], me["username"]), ("Dana Levi", "dana"))
        self.assertEqual(me["cloud"], {"enabled": True, "online": False, "last_ok_at": None})

    def test_my_sessions_reps_and_time_only(self):
        self.sign_in()
        self.choose_password()
        self.assertEqual(self.c.get("/api/patient/sessions").get_json(), {"sessions": []})
        self.c.post("/api/patient/session/start", json={})
        for _ in range(4):
            self.rec.on_event("CROSS", "press")
            self.rec.on_event("CROSS", "release")
        self.rec.on_event("TRIANGLE", "press")
        n = len(self.triggers)
        self.c.post("/api/patient/session/end")
        self.assertGreater(len(self.triggers), n)                        # upload asked for
        s = self.c.get("/api/patient/sessions").get_json()["sessions"]
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["reps"], {"Mouth open": 1, "Right elbow raise": 4})
        self.assertEqual(s[0]["total_reps"], 5)
        self.assertEqual(set(s[0]), {"id", "started_at", "active_seconds", "reps", "total_reps", "uploaded"})

    def test_button_choice_triggers_sync(self):
        self.sign_in()
        self.choose_password()
        n = len(self.triggers)
        r = self.c.post("/api/patient/buttons", json={"movements": {"right_elbow_raise": "SQUARE",
                                                                    "mouth_open": "TRIANGLE"}})
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(self.triggers), n)

    def test_cloud_screen_is_staff_only(self):
        self.assertIn("/login", self.c.get("/cloud").headers["Location"])  # signed out
        self.sign_in()
        self.choose_password()
        self.assertEqual(self.c.get("/cloud").status_code, 403)              # patient
        self.assertEqual(self.c.get("/api/cloud/status").status_code, 403)
        self.c.get("/logout")
        self.c.post("/login", data={"username": "staff", "password": "password1"})
        self.assertEqual(self.c.get("/cloud").status_code, 200)

    def test_new_patient_is_fetched_from_cloud_at_sign_in(self):
        from core import cloud_sync
        import web.auth as auth
        from core.storage import hash_password, now_iso
        db = self.db

        def fake_sync():  # the cloud has a patient the Pi has not pulled yet
            t = now_iso()
            db.insert("patients", {
                "id": "p-new", "patient_key": "p-new", "password_hash": hash_password("Brand9new"),
                "active": 1, "created_at": t, "updated_at": t, "full_name": "New One",
                "username": "newone", "must_change_password": 1, "source": "cloud"})
            return True
        cloud_sync.SYNC.client = object()
        cloud_sync.SYNC.sync_once.side_effect = fake_sync
        auth._cloud_fetch_new.last = -1e9
        r = self.sign_in(username="newone", password="Brand9new")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/patient/password", r.headers["Location"])
        cloud_sync.SYNC.sync_once.assert_called_once()
        # a known username with a wrong password does not hit the cloud
        self.c.get("/logout")
        self.assertEqual(self.sign_in(username="dana", password="nope").status_code, 401)
        cloud_sync.SYNC.sync_once.assert_called_once()

    # -- the patient turns movements on/off (Ido, 2026-12-13)

    def _mapping_file(self):
        with open(self.mappings) as fh:
            return json.load(fh)["mappings"]

    def _ready(self):
        self.sign_in()
        self.choose_password()

    def toggle(self, m, on):
        return self.c.post("/api/patient/movement", json={"movement": m, "enabled": on})

    def test_turn_off_one_movement_before_session(self):
        self._ready()
        self.assertEqual(self.toggle("mouth_open", False).status_code, 200)
        me = self.c.get("/api/patient/me").get_json()
        self.assertEqual(me["enabled"], {"right_elbow_raise": True, "mouth_open": False})
        self.assertEqual(self.c.post("/api/patient/session/start", json={}).status_code, 200)
        self.assertEqual(self._mapping_file(), {"right_elbow_raise": "CROSS"})   # game gets 1 movement
        self.rec.on_event("CROSS", "press")
        self.rec.on_event("TRIANGLE", "press")      # not mapped any more; would not happen, ignored anyway
        self.c.post("/api/patient/session/end")
        s = self.c.get("/api/patient/sessions").get_json()["sessions"][0]
        self.assertEqual(list(s["reps"]), ["Right elbow raise"])                 # mouth open not listed

    def test_all_off_means_no_session(self):
        self._ready()
        self.toggle("mouth_open", False)
        self.toggle("right_elbow_raise", False)
        r = self.c.post("/api/patient/session/start", json={})
        self.assertEqual(r.status_code, 400)
        self.assertIn("at least one movement", r.get_json()["error"])

    def test_toggle_during_session_changes_game_input(self):
        self._ready()
        self.toggle("mouth_open", False)
        self.c.post("/api/patient/session/start", json={})
        self.toggle("mouth_open", True)                                         # turned on mid-session
        self.assertEqual(self._mapping_file(), {"right_elbow_raise": "CROSS", "mouth_open": "TRIANGLE"})
        self.toggle("right_elbow_raise", False)
        self.assertEqual(self._mapping_file(), {"mouth_open": "TRIANGLE"})
        self.toggle("mouth_open", False)                                        # 0 movements mid-session
        self.assertEqual(self._mapping_file(), {})
        row = self.rec.end(reason="patient_finished")
        settings = json.loads(row["settings_json"])
        self.assertEqual(sorted(settings["used"]), ["mouth_open", "right_elbow_raise"])
        self.assertEqual(settings["enabled"], [])

    def test_on_off_is_remembered_and_survives_button_change(self):
        self._ready()
        self.toggle("mouth_open", False)
        self.c.post("/api/patient/buttons", json={"movements": {"right_elbow_raise": "SQUARE",
                                                                "mouth_open": "TRIANGLE"}})
        self.assertEqual(self.db.get_movement_enabled(self.pid), {"right_elbow_raise": True,
                                                                  "mouth_open": False})
        self.assertEqual(self.toggle("left_elbow_raise", True).status_code, 400)   # not prescribed

    def test_questions_after_session(self):
        self._ready()
        self.c.post("/api/patient/session/start", json={})
        self.assertIsNone(self.c.get("/api/patient/me").get_json()["feedback_due"])  # running: not yet
        sid = self.c.post("/api/patient/session/end").get_json()["session_id"]
        due = self.c.get("/api/patient/me").get_json()["feedback_due"]
        self.assertEqual(due["session_id"], sid)
        n = len(self.triggers)
        bad = self.c.post("/api/patient/session/feedback", json={"session_id": sid, "effort": 11, "pain": 0})
        self.assertEqual(bad.status_code, 400)
        r = self.c.post("/api/patient/session/feedback", json={"session_id": sid, "effort": 4, "pain": None})
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(self.triggers), n)                     # uploaded again
        self.assertIsNone(self.c.get("/api/patient/me").get_json()["feedback_due"])
        row = self.db.get_session(sid)
        self.assertEqual((row["effort"], row["pain"]), (4, None))
        other = self.c.post("/api/patient/session/feedback", json={"session_id": "nope", "effort": 1})
        self.assertEqual(other.status_code, 404)

    def test_no_movement_input_after_session_ends(self):
        self._ready()
        self.c.post("/api/patient/session/start", json={})
        self.assertEqual(self._mapping_file(), {"right_elbow_raise": "CROSS", "mouth_open": "TRIANGLE"})
        self.c.post("/api/patient/session/end")
        with open(self.mappings) as fh:
            cfg = json.load(fh)
        self.assertEqual(cfg["mappings"], {})                       # nothing goes to the PS5
        self.assertEqual(cfg["thresholds"]["raise_minimum"], 0.05)  # thresholds kept
        # the same after a session that ends because its time is up
        self.c.post("/api/patient/session/start", json={})
        self.assertNotEqual(self._mapping_file(), {})
        self.rec.end(reason="time_up")
        self.assertEqual(self._mapping_file(), {})

    def test_patient_deleted_in_cloud_is_signed_out(self):
        self.sign_in()
        self.choose_password()
        self.db.delete_patient_everything(self.pid)
        self.assertIn("/patient-login", self.c.get("/").headers["Location"])


if __name__ == "__main__":
    unittest.main()
