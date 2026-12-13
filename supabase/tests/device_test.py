"""Device (Pi) side test for the PlayAble cloud schema."""
import json, os, sys, uuid, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = ["x"]
src = open(os.path.join(HERE, "rls_test.py")).read().split("a_email, A, a_id = signup")[0]
exec(src)  # call, check, pw_hash, signup, RUN, results

dev = json.load(open(os.environ.get("PLAYABLE_TEST_DEVICE", os.path.join(HERE, "test_device.json"))))
s, r = call("POST", "/auth/v1/token?grant_type=password", body=dev)
D = r["access_token"] if s == 200 else sys.exit(f"device sign-in failed {s} {r}")

a_email, A, a_id = signup("da")
b_email, B, b_id = signup("db")
now = lambda: dt.datetime.now(dt.timezone.utc)
iso = lambda t: t.isoformat()

s, r = call("GET", "/rest/v1/therapists?select=id", D)
check("device account has no therapist row", s == 200 and r == [], (s, r))
s, r = call("POST", "/rest/v1/rpc/create_patient", D, {"p_full_name": "X", "p_username": f"dv{RUN}", "p_hash": pw_hash("x")})
check("device cannot create patients", s >= 400, (s, r))

uname = f"dp{RUN}"
first_hash = pw_hash("first123")
s, pid = call("POST", "/rest/v1/rpc/create_patient", A,
              {"p_full_name": "Yossi Cohen", "p_username": uname, "p_hash": first_hash,
               "p_movements": ["right_elbow_raise", "mouth_open"]})
check("A creates a patient", s == 200, (s, pid))

s, r = call("POST", "/rest/v1/rpc/device_pull", D, {})
me = [p for p in r.get("patients", [])] if s == 200 else []
mine = [p for p in me if p["id"] == pid]
check("device_pull returns the patient with hash + movements",
      len(mine) == 1 and mine[0]["password_hash"] == first_hash and mine[0]["must_change_password"] is True
      and mine[0]["movements"] == ["mouth_open", "right_elbow_raise"] and mine[0]["full_name"] == "Yossi Cohen", (s, r))
s, r = call("GET", "/rest/v1/patients?select=id", D)
check("device cannot read the patients table directly", s >= 400 or r == [], (s, r))

# password: patient changes it on the Pi
new_hash = pw_hash("mynewpass")
s, r = call("POST", "/rest/v1/rpc/device_set_password", D,
            {"p_patient": pid, "p_hash": new_hash, "p_changed_at": iso(now())})
check("device saves the patient's new password", s == 200 and r is True, (s, r))
s, r = call("GET", f"/rest/v1/patients?id=eq.{pid}&select=must_change_password", A)
check("...therapist sees it no longer needs changing", s == 200 and r[0]["must_change_password"] is False, (s, r))

# therapist resets, then an OLDER offline change from the Pi arrives: reset must win
old_time = iso(now() - dt.timedelta(minutes=10))
s, r = call("POST", "/rest/v1/rpc/set_patient_password", A, {"p_patient": pid, "p_hash": pw_hash("reset999")})
check("therapist resets the password", s in (200, 204), (s, r))
s, r = call("POST", "/rest/v1/rpc/device_set_password", D,
            {"p_patient": pid, "p_hash": pw_hash("stale"), "p_changed_at": old_time})
check("an older change from the Pi loses to the reset", s == 200 and r is False, (s, r))
s, r = call("POST", "/rest/v1/rpc/device_pull", D, {})
p = [x for x in r["patients"] if x["id"] == pid][0]
check("...pull shows must_change_password again", p["must_change_password"] is True, p)

# buttons
t1 = now()
s, r = call("POST", "/rest/v1/rpc/device_set_button", D,
            {"p_patient": pid, "p_movement": "mouth_open", "p_button": "TRIANGLE", "p_changed_at": iso(t1)})
check("device saves the patient's button", s == 200 and r is True, (s, r))
s, r = call("POST", "/rest/v1/rpc/device_set_button", D,
            {"p_patient": pid, "p_movement": "mouth_open", "p_button": "CROSS", "p_changed_at": iso(t1 - dt.timedelta(minutes=1))})
check("an older button change is ignored", s == 200 and r is False, (s, r))
s, r = call("GET", f"/rest/v1/patient_buttons?patient_id=eq.{pid}&select=movement,button", A)
check("therapist sees the button", s == 200 and r == [{"movement": "mouth_open", "button": "TRIANGLE"}], (s, r))
s, r = call("POST", "/rest/v1/rpc/device_set_button", D,
            {"p_patient": pid, "p_movement": "mouth_open", "p_button": "BANANA", "p_changed_at": iso(now())})
check("an unknown button is refused", s >= 400, (s, r))

# sessions
sid = str(uuid.uuid4())
sess = {"id": sid, "patient_id": pid, "started_at": iso(now() - dt.timedelta(minutes=20)),
        "ended_at": iso(now()), "active_seconds": 1180, "planned_minutes": 20, "end_reason": "time_up",
        "counts": [{"movement": "right_elbow_raise", "button": "CROSS", "reps": 43},
                   {"movement": "mouth_open", "button": "TRIANGLE", "reps": 13}]}
s, r = call("POST", "/rest/v1/rpc/device_upload_session", D, {"p_session": sess})
check("device uploads a session", s == 200 and r == "ok", (s, r))
s, r = call("POST", "/rest/v1/rpc/device_upload_session", D, {"p_session": sess})
check("uploading it again updates it (no duplicate)", s == 200 and r == "updated", (s, r))
s, r = call("GET", f"/rest/v1/sessions?patient_id=eq.{pid}&select=id", A)
check("...still one session", s == 200 and len(r) == 1, (s, r))
# the patient answers after the upload; counts carry hold time + range of motion
sess = dict(sess, effort=6, pain=1, moving_seconds=812.5, counts=[
    {"movement": "right_elbow_raise", "button": "CROSS", "reps": 43, "hold_median_s": 0.52,
     "rom_median": 96.5, "rom_max": 131.0, "rom_unit": "deg"},
    {"movement": "mouth_open", "button": "TRIANGLE", "reps": 13, "hold_median_s": 0.46,
     "rom_median": 14.2, "rom_max": 21.0, "rom_unit": "% face"}])
s, r = call("POST", "/rest/v1/rpc/device_upload_session", D, {"p_session": sess})
check("re-upload with the answers", s == 200 and r == "updated", (s, r))
s, r = call("GET", f"/rest/v1/sessions?id=eq.{sid}&select=effort,pain,moving_seconds,session_counts(movement,rom_median,rom_max,hold_median_s)", A)
ok = s == 200 and r[0]["effort"] == 6 and r[0]["pain"] == 1 and float(r[0]["moving_seconds"]) == 812.5 and \
     {c["movement"]: float(c["rom_max"]) for c in r[0]["session_counts"]} == {"right_elbow_raise": 131.0, "mouth_open": 21.0}
check("therapist sees answers, moving time and range of motion", ok, (s, r))
s, r = call("POST", "/rest/v1/rpc/device_upload_session", D, {"p_session": dict(sess, effort=11)})
check("an answer above 10 is refused", s >= 400, (s, r))
s, r = call("GET", f"/rest/v1/sessions?patient_id=eq.{pid}&select=id,active_seconds,session_counts(movement,reps)", A)
ok = s == 200 and len(r) == 1 and {c["movement"]: c["reps"] for c in r[0]["session_counts"]} == {"right_elbow_raise": 43, "mouth_open": 13}
check("therapist sees the session with reps per movement", ok, (s, r))
s, r = call("GET", f"/rest/v1/sessions?patient_id=eq.{pid}&select=id", B)
check("B (not shared) does not see the session", s == 200 and r == [], (s, r))
s, r = call("POST", "/rest/v1/rpc/device_patient_sessions", D, {"p_patient": pid})
check("device gets the patient's own sessions (My sessions)",
      s == 200 and len(r) == 1 and r[0]["counts"] == {"mouth_open": 13, "right_elbow_raise": 43}, (s, r))

call("POST", "/rest/v1/rpc/share_patient", A, {"p_patient": pid, "p_email": b_email})
s, r = call("DELETE", f"/rest/v1/sessions?id=eq.{sid}", B, prefer="return=representation")
check("B (shared) cannot delete the session", s == 200 and r == [], (s, r))
s, r = call("DELETE", f"/rest/v1/sessions?id=eq.{sid}", A, prefer="return=representation")
check("A (owner) deletes the session", s == 200 and len(r) == 1, (s, r))
s, r = call("POST", "/rest/v1/rpc/device_patient_sessions", D, {"p_patient": pid})
check("...and it is gone for the Pi too", s == 200 and r == [], (s, r))

# patient deleted while the Pi had an unsent session
s, r = call("DELETE", f"/rest/v1/patients?id=eq.{pid}", A, prefer="return=representation")
check("A deletes the patient", s == 200 and len(r) == 1, (s, r))
sess2 = dict(sess, id=str(uuid.uuid4()))
s, r = call("POST", "/rest/v1/rpc/device_upload_session", D, {"p_session": sess2})
check("a late session for a deleted patient returns patient_gone", s == 200 and r == "patient_gone", (s, r))
s, r = call("POST", "/rest/v1/rpc/device_pull", D, {})
check("pull no longer contains the deleted patient", s == 200 and all(x["id"] != pid for x in r["patients"]), (s, r))

print(f"\n{sum(results)}/{len(results)} passed")
