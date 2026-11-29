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
"""

import logging

from flask import Blueprint, jsonify, request

import web.sessions as sessions
from core.session_recorder import (DEFAULT_SESSION_MINUTES, read_mapping_thresholds,
                                   write_mappings_config)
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
    out = {
        "patient_key": p["patient_key"],
        "movements": movements,
        "labels": {m: MOVEMENT_LABELS.get(m, m) for m in movements},
        "buttons": list(VALID_BUTTONS),
        "session": st if mine else {"active": False},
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
            new = sessions.get_recorder().set_buttons(movements)
            kw = _mappings_kw()
            write_mappings_config(new, read_mapping_thresholds(**kw), **kw)
        new = db.set_patient_buttons(p["id"], movements)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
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
    try:
        minutes = float((request.get_json(silent=True) or {}).get("minutes") or DEFAULT_SESSION_MINUTES)
    except (TypeError, ValueError):
        minutes = DEFAULT_SESSION_MINUTES
    kw = _mappings_kw()
    thresholds = db.get_patient_thresholds(p["id"]) or read_mapping_thresholds(**kw)
    try:
        row = rec.start(p["id"], None, movements, thresholds, planned_minutes=minutes)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    write_mappings_config(movements, thresholds, **kw)  # vision reloads it within 3 s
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
    return jsonify({"ok": True, "session_id": row["id"] if row else None, "summary": summary})
