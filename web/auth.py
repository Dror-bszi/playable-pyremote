"""
Therapist sign-in for the PlayAble dashboard.

- First run (no therapist accounts yet): /first-run creates the first admin.
- Every dashboard page and API needs a signed-in therapist, except the WiFi
  setup page, its API and the captive-portal probes (they must work from the
  hotspot before anyone can sign in), and static files.
- Admins can add therapists at /therapists.
- Signed-out API calls get 401 JSON; pages redirect to /patient-login (or /login
  for therapist pages).
- Patients sign in at /patient-login with the username + password their therapist
  set in the cloud therapist app (decision 2026-12-13; patients made on the Pi
  before that still use their patient number). On the first sign-in, and after a
  therapist resets the password, the patient must choose a new password
  (/patient/password) before anything else. A signed-in patient may use only the patient
  dashboard (/), the PS5 / controller / status APIs and /api/patient/...
  (see PATIENT_ALLOWED); everything else gives 403.

Accounts live in the local SQLite database (core/storage.py), shared with the
session recorder.
"""

import os
import secrets
import time
from datetime import timedelta
from functools import wraps
from typing import Callable, Dict, List, Optional

from flask import (Blueprint, Flask, abort, g, jsonify, redirect, render_template,
                   request, session, url_for)

from core.session_recorder import RECORDER
from core.storage import PATIENT_MIN_PASSWORD, REPO_ROOT, Database

auth_bp = Blueprint("auth", __name__)

SECRET_KEY_PATH = os.path.join(REPO_ROOT, "data", "secret_key")
SESSION_HOURS = 12
MIN_PASSWORD_LENGTH = 8

# Paths that work without signing in (prefix match)
PUBLIC_PREFIXES = (
    "/static/",
    "/login", "/logout", "/first-run", "/patient-login",
    "/setup", "/api/network/",                       # WiFi setup (hotspot mode)
    "/hotspot-detect.html", "/library/test/success.html", "/generate_204",
    "/ncsi.txt", "/connecttest.txt", "/canonical.html", "/success.txt",  # captive portal probes
)

# What a signed-in patient may open (prefix match). The dashboard page itself is "/".
PATIENT_ALLOWED = (
    "/api/status", "/api/ps5/", "/api/controller/", "/api/bluetooth/", "/api/psn/",
    "/api/remoteplay/", "/video_feed", "/api/patient/", "/api/session/status",
    "/api/system/restart",
)
# Read-only for patients: the dashboard script loads them, only therapists change them.
PATIENT_READ_ONLY = ("/api/thresholds", "/api/mappings")
# Pages that belong to therapists: signed-out visitors go to the therapist sign-in.
THERAPIST_PAGES = ("/patients", "/therapists", "/sessions", "/session", "/play", "/cloud")
# A patient who must choose a new password may only open these
PASSWORD_CHANGE_ALLOWED = ("/patient/password", "/logout", "/static/")

# Database getter; tests replace it.
get_db: Callable[[], Database] = lambda: RECORDER.db

# Simple brute-force brake: 5 failed sign-ins for a username -> wait 60 s.
_failed: Dict[str, List[float]] = {}
MAX_FAILS, FAIL_WINDOW_S, LOCK_S = 5, 300, 60


def _load_secret_key(path: str = SECRET_KEY_PATH) -> str:
    """Persist the cookie-signing key so sign-ins survive a restart."""
    try:
        with open(path) as fh:
            key = fh.read().strip()
            if key:
                return key
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    key = secrets.token_hex(32)
    with open(path, "w") as fh:
        fh.write(key)
    return key


def init_auth(app: Flask, secret_key: Optional[str] = None):
    app.secret_key = secret_key or _load_secret_key()
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=SESSION_HOURS),
    )
    app.register_blueprint(auth_bp)
    app.before_request(_require_sign_in)
    app.context_processor(lambda: {"current_therapist": getattr(g, "therapist", None),
                                   "current_patient": getattr(g, "patient", None)})


def current_therapist() -> Optional[dict]:
    return getattr(g, "therapist", None)


def current_patient() -> Optional[dict]:
    return getattr(g, "patient", None)


def _patient_may(path: str, method: str) -> bool:
    if path == "/" or any(path == p or path.startswith(p) for p in PATIENT_ALLOWED):
        return True
    return method == "GET" and any(path == p for p in PATIENT_READ_ONLY)


def _is_public(path: str) -> bool:
    return any(path == p or path.startswith(p) for p in PUBLIC_PREFIXES)


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.path == "/video_feed"


def _require_sign_in():
    g.therapist = None
    g.patient = None
    tid = session.get("therapist_id")
    pid = session.get("patient_id")
    if tid:
        row = get_db().query_one(
            "SELECT id, username, display_name, is_admin FROM therapists WHERE id = ?", (tid,))
        if row:
            g.therapist = row
        else:
            session.clear()  # account no longer exists
    elif pid:
        row = get_db().query_one(
            "SELECT id, patient_key, full_name, username, must_change_password, source "
            "FROM patients WHERE id = ? AND active = 1", (pid,))
        if row:
            row["display_name"] = row["full_name"] or row["patient_key"]
            g.patient = row
        else:
            session.clear()  # patient hidden or deleted in the cloud
    if g.therapist or _is_public(request.path):
        return None
    if g.patient:
        if g.patient["must_change_password"] and not any(
                request.path.startswith(p) for p in PASSWORD_CHANGE_ALLOWED):
            return (jsonify({"error": "choose a new password first",
                             "change_password": "/patient/password"}), 403) if _wants_json() \
                else redirect(url_for("auth.patient_password"))
        if request.path.startswith("/patient/password") or _patient_may(request.path, request.method):
            return None
        return (jsonify({"error": "not allowed for patients"}), 403) if _wants_json() else abort(403)
    if get_db().therapist_count() == 0:
        return (jsonify({"error": "no accounts yet", "setup": "/first-run"}), 401) if _wants_json() \
            else redirect(url_for("auth.first_run"))
    if _wants_json():
        return jsonify({"error": "sign-in required", "login": "/patient-login"}), 401
    if any(request.path.startswith(p) for p in THERAPIST_PAGES):
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
    return redirect(url_for("auth.patient_login"))


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        t = current_therapist()
        if not t or not t["is_admin"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def _safe_next(target: Optional[str]) -> str:
    # Only allow local paths, so the login page can't send people to another site.
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("dashboard")


def _sign_in(therapist: dict):
    session.clear()
    session.permanent = True
    session["therapist_id"] = therapist["id"]


def _locked(username: str) -> bool:
    now = time.monotonic()
    recent = [t for t in _failed.get(username, []) if now - t < FAIL_WINDOW_S]
    _failed[username] = recent
    return len(recent) >= MAX_FAILS and now - recent[-1] < LOCK_S


# ---------------------------------------------------------------- routes

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if get_db().therapist_count() == 0:
        return redirect(url_for("auth.first_run"))
    error = None
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        if _locked(username):
            error = "Too many failed attempts. Wait a minute and try again."
        else:
            therapist = get_db().authenticate(username, password)
            if therapist:
                _failed.pop(username, None)
                _sign_in(therapist)
                return redirect(_safe_next(request.args.get("next")))
            _failed.setdefault(username, []).append(time.monotonic())
            error = "Wrong username or password."
    return render_template("login.html", error=error, username=username), (401 if error else 200)


@auth_bp.route("/patient-login", methods=["GET", "POST"])
def patient_login():
    """Patient sign-in on the Pi: username + password from the therapist."""
    error = None
    username = ""
    if request.method == "POST":
        username = (request.form.get("username") or request.form.get("key") or "").strip()
        brake = "patient:" + username.lower()
        if _locked(brake):
            error = "Too many wrong tries. Please wait one minute and try again."
        elif not username or not request.form.get("password"):
            error = "Please type your username and your password."
        else:
            patient = get_db().authenticate_patient(username, request.form.get("password", ""))
            if not patient and _cloud_fetch_new(username):
                # A patient the therapist created a moment ago: fetched now, try again
                patient = get_db().authenticate_patient(username, request.form.get("password", ""))
            if patient:
                _failed.pop(brake, None)
                session.clear()
                session.permanent = True
                session["patient_id"] = patient["id"]
                _cloud_trigger()  # fetch any change the therapist just made
                if patient.get("must_change_password"):
                    return redirect(url_for("auth.patient_password"))
                return redirect(url_for("dashboard"))
            _failed.setdefault(brake, []).append(time.monotonic())
            error = ("That username and password don't match. Check the spelling – "
                     "the password is case-sensitive. Still stuck? Ask your therapist to reset it.")
    return render_template("patient_login.html", error=error, username=username), (401 if error else 200)


@auth_bp.route("/patient/password", methods=["GET", "POST"])
def patient_password():
    """The patient chooses their own password (forced on the first sign-in)."""
    p = current_patient()
    if not p:
        return redirect(url_for("auth.patient_login"))
    forced = bool(p["must_change_password"])
    error = None
    if request.method == "POST":
        new = request.form.get("password", "")
        if not forced and not get_db().authenticate_patient(
                p["username"] or p["patient_key"], request.form.get("current", "")):
            error = "Your current password is not right."
        elif len(new) < PATIENT_MIN_PASSWORD:
            error = f"Choose a password with at least {PATIENT_MIN_PASSWORD} characters."
        elif new != request.form.get("password2", ""):
            error = "The two passwords are not the same. Please type them again."
        else:
            get_db().set_own_password(p["id"], new)
            _cloud_trigger()
            return redirect(url_for("dashboard", password_changed=1))
    return render_template("patient_password.html", error=error, forced=forced,
                           min_length=PATIENT_MIN_PASSWORD), (400 if error else 200)


def _cloud_fetch_new(username: str) -> bool:
    """Unknown username: sync with the cloud right now (the regular sync runs only once a
    minute, so a patient created a moment ago may not be on the Pi yet). At most once
    every 10 s. Returns True if the username exists after the sync."""
    from core import cloud_sync
    sync = cloud_sync.SYNC
    db = get_db()
    if sync is None or sync.client is None or db.get_patient_by_username(username):
        return False
    now = time.monotonic()
    if now - getattr(_cloud_fetch_new, "last", -1e9) < 10:
        return False
    _cloud_fetch_new.last = now
    sync.sync_once()
    return db.get_patient_by_username(username) is not None


def _cloud_trigger():
    from core import cloud_sync  # late import: tests run without the sync worker
    if cloud_sync.SYNC is not None:
        cloud_sync.SYNC.trigger()


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    was_patient = "patient_id" in session
    session.clear()
    return redirect(url_for("auth.patient_login" if was_patient else "auth.login"))


@auth_bp.route("/first-run", methods=["GET", "POST"])
def first_run():
    """Create the first (admin) therapist. Only works while there are no accounts."""
    db = get_db()
    if db.therapist_count() > 0:
        return redirect(url_for("auth.login"))
    error = None
    form = {"username": "", "display_name": ""}
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in form}
        error = _check_new_account(form["username"], request.form.get("password", ""),
                                   request.form.get("password2", ""))
        if not error:
            t = db.create_therapist(form["username"], form["display_name"],
                                    request.form["password"], is_admin=True)
            _sign_in(t)
            return redirect(url_for("dashboard"))
    return render_template("first_run.html", error=error, form=form), (400 if error else 200)


@auth_bp.route("/therapists", methods=["GET", "POST"])
@admin_required
def therapists():
    db = get_db()
    error = message = None
    form = {"username": "", "display_name": ""}
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in form}
        error = _check_new_account(form["username"], request.form.get("password", ""),
                                   request.form.get("password2", ""))
        if not error and db.query_one("SELECT 1 FROM therapists WHERE username = ?",
                                      (form["username"].lower(),)):
            error = "That username is taken."
        if not error:
            db.create_therapist(form["username"], form["display_name"], request.form["password"],
                                is_admin=bool(request.form.get("is_admin")))
            message = f"Account '{form['username'].lower()}' created."
            form = {"username": "", "display_name": ""}
    rows = db.query("SELECT username, display_name, is_admin, created_at FROM therapists "
                    "ORDER BY created_at")
    return render_template("therapists.html", therapists=rows, error=error, message=message,
                           form=form), (400 if error else 200)


def _check_new_account(username: str, password: str, password2: str) -> Optional[str]:
    if not username or not username.replace("_", "").replace(".", "").replace("-", "").isalnum():
        return "Username: letters, numbers, '.', '-' or '_' only."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password != password2:
        return "The two passwords don't match."
    return None
