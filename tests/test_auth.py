"""Tests for web/auth.py (therapist sign-in). Skipped when Flask is not installed.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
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
class AuthTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask, jsonify
        from core.storage import Database
        import web.auth as auth

        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "t.db"))
        self.auth = auth
        auth.get_db = lambda: self.db
        auth._failed.clear()

        templates = os.path.join(os.path.dirname(auth.__file__), "templates")
        static = os.path.join(os.path.dirname(auth.__file__), "static")
        app = Flask(__name__, template_folder=templates, static_folder=static)
        app.config["TESTING"] = True

        @app.route("/")
        def dashboard():
            return "DASHBOARD"

        @app.route("/api/status")
        def api_status():
            return jsonify(ok=True)

        @app.route("/setup")
        def wifi_setup():
            return "SETUP"

        @app.route("/api/network/scan")
        def network_scan():
            return jsonify(networks=[])

        @app.route("/generate_204")
        def probe():
            return "", 204

        auth.init_auth(app, secret_key="test-key")
        from web.patients import init_patients
        init_patients(app)  # the page menu links to Patients
        self.client = app.test_client()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def make_admin(self):
        return self.db.create_therapist("dana", "Dana L", "password1", is_admin=True)

    def login(self, user="dana", pw="password1", next_=None):
        url = "/login" + (f"?next={next_}" if next_ else "")
        return self.client.post(url, data={"username": user, "password": pw})

    # -- first run

    def test_first_run_when_no_accounts(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/first-run", r.headers["Location"])
        self.assertEqual(self.client.get("/api/status").status_code, 401)

    def test_first_run_creates_admin_and_signs_in(self):
        r = self.client.post("/first-run", data={"username": "Dana", "display_name": "Dana L",
                                                 "password": "password1", "password2": "password1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/").data, b"DASHBOARD")
        self.assertTrue(self.db.authenticate("dana", "password1")["is_admin"])

    def test_first_run_checks_password(self):
        r = self.client.post("/first-run", data={"username": "dana", "password": "short",
                                                 "password2": "short"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/first-run", data={"username": "dana", "password": "password1",
                                                 "password2": "password2"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.db.therapist_count(), 0)

    def test_first_run_closed_once_accounts_exist(self):
        self.make_admin()
        r = self.client.post("/first-run", data={"username": "evil", "password": "password1",
                                                 "password2": "password1"})
        self.assertIn("/login", r.headers["Location"])
        self.assertIsNone(self.db.authenticate("evil", "password1"))

    # -- sign-in

    def test_pages_and_api_need_sign_in(self):
        self.make_admin()
        r = self.client.get("/")   # "/" is the patient dashboard (decision 2026-11-29)
        self.assertIn("/patient-login", r.headers["Location"])
        self.assertIn("/login", self.client.get("/therapists").headers["Location"])
        r = self.client.get("/api/status")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()["login"], "/patient-login")

    def test_public_paths_stay_open(self):
        self.make_admin()
        self.assertEqual(self.client.get("/setup").data, b"SETUP")
        self.assertEqual(self.client.get("/api/network/scan").status_code, 200)
        self.assertEqual(self.client.get("/generate_204").status_code, 204)
        self.assertEqual(self.client.get("/static/css/style.css").status_code, 200)

    def test_sign_in_and_out(self):
        self.make_admin()
        self.assertEqual(self.login(pw="wrong").status_code, 401)
        r = self.login(next_="/api/status")
        self.assertEqual(r.headers["Location"], "/api/status")
        self.assertEqual(self.client.get("/api/status").status_code, 200)
        page = self.client.get("/therapists").data.decode()
        self.assertIn("Dana L", page)
        self.client.get("/logout")
        self.assertEqual(self.client.get("/api/status").status_code, 401)

    def test_no_redirect_to_other_sites(self):
        self.make_admin()
        r = self.login(next_="//evil.example.com")
        self.assertEqual(r.headers["Location"], "/")

    def test_lockout_after_failed_attempts(self):
        self.make_admin()
        for _ in range(5):
            self.login(pw="wrong")
        r = self.login()  # right password, but locked for a minute
        self.assertEqual(r.status_code, 401)
        self.assertIn(b"Too many", r.data)

    # -- therapists page

    def test_only_admin_can_add_therapists(self):
        self.make_admin()
        self.db.create_therapist("yossi", "Yossi", "password1")
        self.login("yossi")
        self.assertEqual(self.client.get("/therapists").status_code, 403)
        self.client.get("/logout")
        self.login()
        r = self.client.post("/therapists", data={"username": "noa", "display_name": "Noa",
                                                  "password": "password9", "password2": "password9"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"created", r.data)
        self.assertFalse(self.db.authenticate("noa", "password9")["is_admin"])
        r = self.client.post("/therapists", data={"username": "noa", "password": "password9",
                                                  "password2": "password9"})
        self.assertIn(b"taken", r.data)


if __name__ == "__main__":
    unittest.main()
