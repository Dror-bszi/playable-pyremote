"""
Patient dashboard API (the patient is signed in on the Pi, see web/auth.py).

Decision 2026-11-29 (Ido + Yonatan's plan): the therapist chooses the movements;
the patient signs in on the clinic Pi with their key + password, chooses the
button for each movement, and starts / ends their own session from the
dashboard. The therapist site moves to the cloud later; the session data is
stored locally first (SQLite) and synced up after the session.

- GET  /api/patient/me              movements, buttons, own session state
- POST /api/patient/buttons         {"movements": {movement: button}}
- POST /api/patient/session/start   {"minutes": 20} (optional)
- POST /api/patient/session/end     ends the patient's own session
- POST /api/patient/movement        {"movement": m, "enabled": bool} turn one movement on/off
                                    (also mid-session; Ido, 2026-12-13)
- POST /api/patient/session/feedback {"session_id", "effort": 0-10|null, "pain": 0-10|null}
                                    answers after the session (Ido, 2026-12-13)
- GET  /api/patient/sessions        the patient's own past sessions: reps and time only
                                    (decision 2026-12-13)

Patients come from the cloud therapist app (core/cloud_sync.py); every change made
here (buttons, finished sessions) is pushed to the cloud by the sync worker.
"""

import json
import logging
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

import web.sessions as sessions
from core.session_recorder import (DEFAULT_SESSION_MINUTES, read_mapping_thresholds,
                                   write_mappings_config)
from core import cloud_sync
from core.session_summary import summarize
from core.storage import VALID_BUTTONS
from web import auth
from web.patients import MOVEMENT_LABELS

logger = logging.getLogger(__name__)
patient_api_bp = Blueprint("patient_api", __name__)


def init_patient_api(app):
    app.register_blueprint(patient_api_bp)


def _mappings_kw():
    return {"path": sessions.MAPPINGS_PATH} if sessions.MAPPINGS_PATH else {}


def _me():
    p = auth.current_patient()
    if not p:
        return None, (jsonify({"error": "patient sign-in required"}), 403)
    return p, None


def _own_session(patient_id):
    st = sessions.get_recorder().status()
    return st, (st["active"] and st["patient_id"] == patient_id)


@patient_api_bp.route("/api/patient/me")
def me():
    p, err = _me()
    if err:
        return err
    db = auth.get_db()
    st, mine = _own_session(p["id"])
    movements = st["movements"] if mine else db.get_patient_movements(p["id"])
    on = st["enabled"] if mine else [m for m, e in db.get_movement_enabled(p["id"]).items() if e]
    out = {
        "enabled": {m: m in on for m in movements},
        "patient_key": p["patient_key"],
        "full_name": p.get("full_name"),
        "username": p.get("username"),
        "display_name": p.get("display_name"),
        "cloud": _cloud_state(),
        "movements": movements,
        "labels": {m: MOVEMENT_LABELS.get(m, m) for m in movements},
        "buttons": list(VALID_BUTTONS),
        "session": st if mine else {"active": False},
        "feedback_due": None if mine else _feedback_due(db, p["id"]),
        "other_session_running": st["active"] and not mine,
    }
    return jsonify(out)


@patient_api_bp.route("/api/patient/buttons", methods=["POST"])
def buttons():
    """Patient picks the button for each movement (before or during their session)."""
    p, err = _me()
    if err:
        return err
    movements = (request.get_json(silent=True) or {}).get("movements")
    if not isinstance(movements, dict) or not movements:
        return jsonify({"error": "movements required"}), 400
    movements = {m: str(b).upper() for m, b in movements.items()}
    if any(b not in VALID_BUTTONS for b in movements.values()):
        return jsonify({"error": "unknown button"}), 400
    if len(set(movements.values())) != len(movements):
        return jsonify({"error": "each movement needs its own button"}), 400
    db = auth.get_db()
    st, mine = _own_session(p["id"])
    try:
        if mine:
            rec = sessions.get_recorder()
            new = rec.set_buttons(movements)
            kw = _mappings_kw()
            write_mappings_config(rec.vision_mapping() or new, read_mapping_thresholds(**kw), **kw)
        new = db.set_patient_buttons(p["id"], movements)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    _trigger()
    return jsonify({"ok": True, "movements": new})


@patient_api_bp.route("/api/patient/session/start", methods=["POST"])
def start():
    p, err = _me()
    if err:
        return err
    db = auth.get_db()
    rec = sessions.get_recorder()
    st, mine = _own_session(p["id"])
    if st["active"]:
        return jsonify({"error": "a session is already running" if mine
                        else "another patient's session is running"}), 409
    movements = db.get_patient_movements(p["id"])
    if not movements:
        return jsonify({"error": "your therapist has not chosen your movements yet"}), 400
    on = db.get_enabled_movements(p["id"])
    if not on:
        return jsonify({"error": "Turn on at least one movement to start a session."}), 400
    try:
        minutes = float((request.get_json(silent=True) or {}).get("minutes") or DEFAULT_SESSION_MINUTES)
    except (TypeError, ValueError):
        minutes = DEFAULT_SESSION_MINUTES
    kw = _mappings_kw()
    thresholds = db.get_patient_thresholds(p["id"]) or read_mapping_thresholds(**kw)
    try:
        row = rec.start(p["id"], None, movements, thresholds, planned_minutes=minutes,
                        enabled=list(on))
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    write_mappings_config(on, thresholds, **kw)  # only movements that are on; reloaded within 3 s
    logger.info(f"Patient {p['patient_key']} started session {row['id']}")
    return jsonify({"ok": True, "session_id": row["id"]})


@patient_api_bp.route("/api/patient/session/end", methods=["POST"])
def end():
    p, err = _me()
    if err:
        return err
    st, mine = _own_session(p["id"])
    if not mine:
        return jsonify({"error": "no session of yours is running"}), 409
    row = sessions.get_recorder().end(reason="patient_finished")
    summary = summarize(auth.get_db(), row["id"]) if row else None
    if summary:
        summary["labels"] = {m: MOVEMENT_LABELS.get(m, m) for m in summary["movements"]}
    _trigger()  # upload the session now
    return jsonify({"ok": True, "session_id": row["id"] if row else None, "summary": summary})


FEEDBACK_WINDOW_S = 30 * 60   # ask about a session that ended in the last 30 minutes


def _feedback_due(db, patient_id):
    """The patient's last session, if it ended recently and has no answers yet."""
    s = db.query_one("SELECT id, ended_at, effort, pain FROM sessions WHERE patient_id = ? "
                     "AND ended_at IS NOT NULL ORDER BY ended_at DESC LIMIT 1", (patient_id,))
    if not s or s["effort"] is not None or s["pain"] is not None:
        return None
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(s["ended_at"])).total_seconds()
    return {"session_id": s["id"], "ended_at": s["ended_at"]} if age <= FEEDBACK_WINDOW_S else None


@patient_api_bp.route("/api/patient/session/feedback", methods=["POST"])
def feedback():
    """How hard was it (effort, Borg CR10) and did it hurt (pain), both 0-10 or empty."""
    p, err = _me()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    db = auth.get_db()
    s = db.query_one("SELECT id FROM sessions WHERE id = ? AND patient_id = ? AND ended_at IS NOT NULL",
                     (str(data.get("session_id")), p["id"]))
    if not s:
        return jsonify({"error": "not one of your finished sessions"}), 404
    vals = []
    for k in ("effort", "pain"):
        v = data.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10):
            return jsonify({"error": f"{k} must be a whole number from 0 to 10"}), 400
        vals.append(v)
    db.set_session_feedback(s["id"], *vals)
    _trigger()  # upload the answers
    return jsonify({"ok": True})


@patient_api_bp.route("/api/patient/movement", methods=["POST"])
def movement_on_off():
    """The patient turns one of their movements on or off (remembered; also mid-session)."""
    p, err = _me()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    movement, enabled = data.get("movement"), data.get("enabled")
    if not isinstance(movement, str) or not isinstance(enabled, bool):
        return jsonify({"error": "movement and enabled (true/false) required"}), 400
    db = auth.get_db()
    try:
        db.set_movement_enabled(p["id"], movement, enabled)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    st, mine = _own_session(p["id"])
    if mine:  # change the game input now
        rec = sessions.get_recorder()
        on = rec.set_enabled([m for m, e in db.get_movement_enabled(p["id"]).items() if e])
        kw = _mappings_kw()
        write_mappings_config(on, read_mapping_thresholds(**kw), **kw)
    return jsonify({"ok": True, "enabled": db.get_movement_enabled(p["id"])})


@patient_api_bp.route("/api/patient/sessions")
def my_sessions():
    """The patient's own finished sessions on this Pi, newest first: reps and time only."""
    p, err = _me()
    if err:
        return err
    db = auth.get_db()
    sync = cloud_sync.SYNC
    if sync is not None and sync.client is not None and p.get("source") == "cloud":
        try:  # sessions a therapist deleted in the cloud disappear here too
            sync.prune_deleted_sessions(db, p["id"])
        except cloud_sync.CloudError:
            pass  # offline: show what this Pi has
    out = []
    for s in reversed(db.list_sessions(p["id"])):
        if not s["ended_at"]:
            continue
        reps = db.session_rep_counts(s["id"])
        settings = json.loads(s["settings_json"] or "{}")
        moves = settings.get("movements", {})
        if "used" in settings:  # movements turned off the whole session are not listed
            moves = {m: b for m, b in moves.items() if m in settings["used"]}
        total = (datetime.fromisoformat(s["ended_at"]) -
                 datetime.fromisoformat(s["started_at"])).total_seconds()
        out.append({
            "id": s["id"], "started_at": s["started_at"],
            "active_seconds": round(max(0.0, total - float(s["paused_seconds"] or 0)), 1),
            "reps": {MOVEMENT_LABELS.get(m, m): int(reps.get(m, 0))
                     for m in sorted(set(moves) | set(reps))},
            "total_reps": sum(reps.values()),
            "uploaded": s["synced_at"] is not None,
        })
    return jsonify({"sessions": out})


def _trigger():
    if cloud_sync.SYNC is not None:
        cloud_sync.SYNC.trigger()


def _cloud_state():
    s = cloud_sync.SYNC.status if cloud_sync.SYNC is not None else None
    if not s or not s.get("enabled"):
        return {"enabled": False}
    return {"enabled": True, "online": s.get("online"), "last_ok_at": s.get("last_ok_at")}
