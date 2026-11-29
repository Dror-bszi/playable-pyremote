"""
Patients pages for the therapist UI (step 4).

- /patients               create a new patient, or open one by its key
- /patients/<key>         the patient's page: key and the movements to practise

Decision 2026-11-29 (Ido): the therapist chooses only WHICH movements the patient
practises; the patient chooses the button for each one on /play (also mid-session).
The patient's last choice is remembered.

Access rule (decided 2026-11-29): any signed-in therapist can open any patient
by typing the patient's key. There is deliberately no list of all patients.
Sign-in itself is enforced for every page by web/auth.py.
"""

from flask import Blueprint, redirect, render_template, request, session, url_for

from core.storage import MOVEMENT_THRESHOLD_KEY, VALID_BUTTONS
from web import auth

patients_bp = Blueprint("patients", __name__)

MOVEMENT_LABELS = {
    "left_elbow_raise": "Left elbow raise",
    "right_elbow_raise": "Right elbow raise",
    "left_arm_forward": "Left arm forward",
    "right_arm_forward": "Right arm forward",
    "left_shoulder_shrug": "Left shoulder shrug",
    "right_shoulder_shrug": "Right shoulder shrug",
    "mouth_open": "Mouth open",
}
assert set(MOVEMENT_LABELS) == set(MOVEMENT_THRESHOLD_KEY)


def init_patients(app):
    app.register_blueprint(patients_bp)


def _db():
    return auth.get_db()


@patients_bp.route("/patients", methods=["GET"])
def patients_home():
    new_key = session.pop("new_patient_key", None)
    return render_template("patients.html", error=None, key="", new_key=new_key)


@patients_bp.route("/patients/new", methods=["POST"])
def patients_new():
    therapist = auth.current_therapist()
    patient = _db().create_patient(therapist["id"] if therapist else None)
    session["new_patient_key"] = patient["patient_key"]
    session["new_patient_password"] = patient["password"]  # shown once on the patient page
    return redirect(url_for("patients.patient_page", key=patient["patient_key"]))


@patients_bp.route("/patients/open", methods=["POST"])
def patients_open():
    key = request.form.get("key", "").strip().upper()
    if key and _db().get_patient_by_key(key):
        return redirect(url_for("patients.patient_page", key=key))
    return render_template("patients.html", key=key, new_key=None,
                           error=f"No patient with key '{key}'." if key else "Enter a patient key."), 404


@patients_bp.route("/patients/<key>/reset-password", methods=["POST"])
def reset_password(key):
    db = _db()
    patient = db.get_patient_by_key(key)
    if not patient:
        return redirect(url_for("patients.patients_home"))
    session["new_patient_password"] = db.reset_patient_password(patient["id"])
    return redirect(url_for("patients.patient_page", key=patient["patient_key"]))


@patients_bp.route("/patients/<key>", methods=["GET", "POST"])
def patient_page(key):
    db = _db()
    patient = db.get_patient_by_key(key)
    if not patient:
        return render_template("patients.html", key=key.upper(), new_key=None,
                               error=f"No patient with key '{key.upper()}'."), 404
    error = message = None
    movements = db.get_patient_movements(patient["id"])
    if request.method == "POST":
        chosen = [m for m in MOVEMENT_LABELS if request.form.get(f"move_{m}")]
        if not chosen:
            error = "Choose at least one movement."
            movements = {}
        else:
            try:
                movements = db.set_patient_movement_list(patient["id"], chosen)
                message = "Movements saved."
            except ValueError as e:
                error = str(e)
                movements = {m: "" for m in chosen}  # keep what the therapist ticked
    created_by = None
    if patient["created_by"]:
        row = db.query_one("SELECT display_name FROM therapists WHERE id = ?", (patient["created_by"],))
        created_by = row["display_name"] if row else None
    just_created = session.pop("new_patient_key", None) == patient["patient_key"]
    new_password = session.pop("new_patient_password", None)
    sessions = db.list_sessions(patient["id"])
    for s in sessions:
        s["total_reps"] = sum(db.session_rep_counts(s["id"]).values())
    from web.sessions import get_recorder  # late import: sessions imports this module
    start_error = {"nomovements": "Save at least one movement first.",
                   "start": "Could not start the session (check the length: 1-120 minutes)."
                   }.get(request.args.get("error"))
    return render_template("patient.html", patient=patient, created_by=created_by,
                           movements=movements, labels=MOVEMENT_LABELS, buttons=VALID_BUTTONS,
                           error=error, message=message, just_created=just_created,
                           new_password=new_password,
                           has_password=bool(patient.get("password_hash")),
                           movements_saved=db.get_patient_movements(patient["id"]),
                           session_running=get_recorder().status()["active"],
                           start_error=start_error, sessions=sessions), (400 if error else 200)
