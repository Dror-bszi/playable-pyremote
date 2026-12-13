"""
Session screens for the therapist UI (steps 7, 8, 10).

Therapist (own computer):
- POST /patients/<key>/session/start   start a session (default 20 min, optional goal)
- GET  /session                        live screen: timer, counts, pause/resume/end, notes
- GET  /sessions/<id>                  summary after the session (+ notes, CSV)
Patient (separate screen, e.g. a tablet):
- GET  /play                           big timer + counters, "Finish session" button,
                                       short summary when the session ends
APIs used by both screens: /api/session/...

All pages need a signed-in therapist (web/auth.py); the therapist signs in once
on the patient's device and opens /play there.
"""

import csv
import io
import json
import logging

from flask import Blueprint, Response, jsonify, redirect, render_template, request, url_for

from core.session_recorder import (DEFAULT_SESSION_MINUTES, RECORDER, read_mapping_thresholds,
                                   write_mappings_config)
from core.session_summary import summarize
from core.storage import VALID_BUTTONS, now_iso
from web import auth
from web.patients import MOVEMENT_LABELS

sessions_bp = Blueprint("sessions", __name__)
logger = logging.getLogger(__name__)

# The recorder used by the screens; tests replace it.
get_recorder = lambda: RECORDER  # noqa: E731
# Where a starting session writes the patient's movements; tests replace it.
MAPPINGS_PATH = None


def init_sessions(app):
    app.register_blueprint(sessions_bp)
    rec = get_recorder()
    if clear_vision_mappings not in rec.on_end:
        rec.on_end.append(clear_vision_mappings)


def clear_vision_mappings(_session_id=None):
    """No session = no movement input to the PS5 (Ido, 2026-12-13).

    Empties the movement -> button mapping in config/mappings.json (thresholds stay).
    The vision sensor reloads it within ~3 s, releases any held button and stops
    sending movements; the DualSense keeps working. The next session writes the
    patient's movements again. Called after every session end and at start-up.
    """
    kw = {"path": MAPPINGS_PATH} if MAPPINGS_PATH else {}
    write_mappings_config({}, read_mapping_thresholds(**kw), **kw)
    logger.info("Movement input off (no session running)")


def _db():
    return auth.get_db()


def _patient_key(patient_id):
    p = _db().get_patient(patient_id)
    return p["patient_key"] if p else None


# ---------------------------------------------------------------- start

@sessions_bp.route("/patients/<key>/session/start", methods=["POST"])
def start_session(key):
    db = _db()
    patient = db.get_patient_by_key(key)
    if not patient:
        return redirect(url_for("patients.patients_home"))
    rec = get_recorder()
    if rec.status()["active"]:
        return redirect(url_for("sessions.live"))
    movements = db.get_patient_movements(patient["id"])
    if not movements:
        return redirect(url_for("patients.patient_page", key=key, error="nomovements"))
    try:
        minutes = float(request.form.get("minutes") or DEFAULT_SESSION_MINUTES)
    except ValueError:
        minutes = DEFAULT_SESSION_MINUTES
    goal = {}
    for m in movements:
        v = request.form.get(f"goal_{m}", "").strip()
        if v.isdigit() and int(v) > 0:
            goal[m] = int(v)
    kw = {"path": MAPPINGS_PATH} if MAPPINGS_PATH else {}
    thresholds = db.get_patient_thresholds(patient["id"]) or read_mapping_thresholds(**kw)
    write_mappings_config(movements, thresholds, **kw)  # vision reloads it within 3 s
    therapist = auth.current_therapist()
    try:
        rec.start(patient["id"], therapist["id"] if therapist else None, movements, thresholds,
                  goal=goal or None, planned_minutes=minutes)
    except (ValueError, RuntimeError):
        return redirect(url_for("patients.patient_page", key=key, error="start"))
    return redirect(url_for("sessions.live"))


# ---------------------------------------------------------------- pages

@sessions_bp.route("/session")
def live():
    st = get_recorder().status()
    if not st["active"]:
        if st.get("last_ended_session_id"):
            return redirect(url_for("sessions.summary_page", session_id=st["last_ended_session_id"]))
        return redirect(url_for("patients.patients_home"))
    return render_template("session_live.html", labels=MOVEMENT_LABELS,
                           patient_key=_patient_key(st["patient_id"]))


@sessions_bp.route("/play")
def play():
    return render_template("play.html", labels=MOVEMENT_LABELS, buttons=VALID_BUTTONS)


@sessions_bp.route("/sessions/<session_id>", methods=["GET", "POST"])
def summary_page(session_id):
    db = _db()
    if request.method == "POST":
        db.execute("UPDATE sessions SET notes = ?, updated_at = ?, synced_at = NULL WHERE id = ?",
                   (request.form.get("notes", "").strip(), now_iso(), session_id))
        return redirect(url_for("sessions.summary_page", session_id=session_id, saved=1))
    s = summarize(db, session_id)
    if not s:
        return redirect(url_for("patients.patients_home"))
    max_per_min = max([max(v) for v in s["per_minute"].values() if v] + [1])
    return render_template("session_summary.html", s=s, labels=MOVEMENT_LABELS,
                           max_per_min=max_per_min, saved=request.args.get("saved"))


@sessions_bp.route("/sessions/<session_id>.csv")
def summary_csv(session_id):
    db = _db()
    if not db.get_session(session_id):
        return Response("not found", status=404)
    out = io.StringIO()
    w = csv.writer(out)
    fields = ["time", "session_id", "patient_id", "movement", "event", "value", "threshold"]
    w.writerow(["patient_key"] + fields)
    for e in db.session_events(session_id):
        w.writerow([_patient_key(e["patient_id"])] + [e[f] for f in fields])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=session_{session_id[:8]}.csv"})


# ---------------------------------------------------------------- APIs

@sessions_bp.route("/api/session/status")
def api_status():
    st = get_recorder().status()
    if st["active"]:
        st["patient_key"] = _patient_key(st["patient_id"])
        st["labels"] = {m: MOVEMENT_LABELS.get(m, m) for m in st["movements"]}
    return jsonify(st)


@sessions_bp.route("/api/session/<session_id>/summary")
def api_summary(session_id):
    s = summarize(_db(), session_id)
    if not s:
        return jsonify({"error": "not found"}), 404
    s["labels"] = {m: MOVEMENT_LABELS.get(m, m) for m in s["movements"]}
    return jsonify(s)


@sessions_bp.route("/api/session/buttons", methods=["POST"])
def api_buttons():
    """Patient changes which button each movement presses (during the session).

    Body: {"movements": {movement: button}} for all of the session's movements.
    Updates the live counter, the game settings (config/mappings.json, picked
    up by the vision sensor within ~3 s) and the patient's remembered choice.
    """
    data = request.get_json(silent=True) or {}
    movements = data.get("movements")
    if not isinstance(movements, dict) or not movements:
        return jsonify({"error": "movements required"}), 400
    if any(str(b).upper() not in VALID_BUTTONS for b in movements.values()):
        return jsonify({"error": "unknown button"}), 400
    rec = get_recorder()
    st = rec.status()
    if not st["active"]:
        return jsonify({"error": "no session is running"}), 409
    try:
        new = rec.set_buttons(movements)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    kw = {"path": MAPPINGS_PATH} if MAPPINGS_PATH else {}
    write_mappings_config(rec.vision_mapping() or new, read_mapping_thresholds(**kw), **kw)
    try:
        _db().set_patient_buttons(st["patient_id"], new)
    except ValueError as e:  # the therapist changed the movement list meanwhile
        logger.warning(f"Could not remember the patient's buttons: {e}")
    return jsonify({"ok": True, "movements": new})


@sessions_bp.route("/api/session/pause", methods=["POST"])
def api_pause():
    get_recorder().pause()
    return jsonify(get_recorder().status())


@sessions_bp.route("/api/session/resume", methods=["POST"])
def api_resume():
    get_recorder().resume()
    return jsonify(get_recorder().status())


@sessions_bp.route("/api/session/notes", methods=["POST"])
def api_notes():
    get_recorder().set_notes((request.get_json(silent=True) or {}).get("notes", ""))
    return jsonify({"ok": True})


@sessions_bp.route("/api/session/end", methods=["POST"])
def api_end():
    """Therapist ends the session."""
    notes = (request.get_json(silent=True) or {}).get("notes")
    row = get_recorder().end(notes=notes, reason="therapist_ended")
    return jsonify({"ended": bool(row), "session_id": row["id"] if row else None})


@sessions_bp.route("/api/session/finish", methods=["POST"])
def api_finish():
    """Patient presses "Finish session" before the time is up."""
    row = get_recorder().end(reason="patient_finished")
    return jsonify({"ended": bool(row), "session_id": row["id"] if row else None})
