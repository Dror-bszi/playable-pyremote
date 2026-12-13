"""RLS test for the PlayAble therapist app schema (phase 1: therapists only)."""
import hashlib, json, secrets, sys, urllib.request, urllib.error

URL = "https://jgtpbxtnkwmttjgfhnym.supabase.co"
KEY = "sb_publishable_0aKNgRvmmiEMEjfjJRv9mg_Y3LswUEK"
RUN = secrets.token_hex(3)
results = []


def call(method, path, token=None, body=None, prefer=None):
    h = {"apikey": KEY, "Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if prefer:
        h["Prefer"] = prefer
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt)
        except ValueError:
            return e.code, txt


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   -> {detail}"))


def pw_hash(pw):
    salt = secrets.token_hex(16)
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"pbkdf2_sha256$200000${salt}${d}"


def signup(tag):
    email = f"rls-{tag}-{RUN}@example.com"
    s, r = call("POST", "/auth/v1/signup", body={
        "email": email, "password": secrets.token_urlsafe(16),
        "data": {"display_name": f"Test {tag.upper()}"}})
    if s != 200 or not r.get("access_token"):
        sys.exit(f"signup {tag} failed: {s} {r}")
    return email, r["access_token"], r["user"]["id"]


a_email, A, a_id = signup("a")
b_email, B, b_id = signup("b")
c_email, C, c_id = signup("c")
print(f"run {RUN}: therapists A, B, C signed up\n")

s, r = call("GET", "/rest/v1/therapists?select=id,email,display_name", A)
check("sign-up creates a therapist row; A sees only own row",
      s == 200 and len(r) == 1 and r[0]["id"] == a_id and r[0]["display_name"] == "Test A", (s, r))

# --- A creates a patient
uname = f"pt{RUN}"
s, r = call("POST", "/rest/v1/rpc/create_patient", A,
            {"p_full_name": " Dana Levi ", "p_username": uname.upper(), "p_hash": pw_hash("first123"),
             "p_movements": ["right_elbow_raise", "mouth_open"]})
check("A creates a patient with movements (create_patient)", s == 200 and isinstance(r, str), (s, r))
pid = r if s == 200 else sys.exit("cannot continue")
s, r = call("GET", f"/rest/v1/patients?id=eq.{pid}&select=*", A)
ok = s == 200 and len(r) == 1 and r[0]["owner_id"] == a_id and r[0]["must_change_password"] is True \
     and r[0]["full_name"] == "Dana Levi" and r[0]["username"] == uname
check("patient row: owner A, name trimmed, username lower-case, must change password", ok, (s, r))
s, r = call("GET", f"/rest/v1/patient_movements?patient_id=eq.{pid}&select=movement", A)
check("its 2 movements were saved", s == 200 and sorted(x["movement"] for x in r) == ["mouth_open", "right_elbow_raise"], (s, r))

s, r = call("GET", "/rest/v1/patient_secrets?select=password_hash", A)
check("A cannot read password hashes", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/patients", A, {"full_name": "X", "username": f"own{RUN}", "owner_id": b_id})
check("direct insert into patients is refused", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/create_patient", A,
            {"p_full_name": "X", "p_username": f"bad name {RUN}", "p_hash": pw_hash("x")})
check("bad username is refused", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/create_patient", A,
            {"p_full_name": "X", "p_username": f"nohash{RUN}", "p_hash": "plaintext"})
check("a password that is not a hash is refused", s >= 400, (s, r))
s, r = call("GET", f"/rest/v1/patients?username=eq.nohash{RUN}&select=id", A)
check("...and no half-created patient is left behind", s == 200 and r == [], (s, r))

s, r = call("POST", "/rest/v1/patient_movements", A, {"patient_id": pid, "movement": "jump"})
check("unknown movement is refused", s >= 400, (s, r))

# --- B before sharing
s, r = call("GET", "/rest/v1/patients?select=id", B)
check("B does not see A's patient", s == 200 and r == [], (s, r))
s, r = call("GET", f"/rest/v1/patient_movements?patient_id=eq.{pid}", B)
check("B does not see A's patient's movements", s == 200 and r == [], (s, r))
s, r = call("POST", "/rest/v1/patient_movements", B, {"patient_id": pid, "movement": "left_elbow_raise"})
check("B cannot add movements to A's patient", s >= 400, (s, r))
s, r = call("PATCH", f"/rest/v1/patients?id=eq.{pid}", B, {"full_name": "Hacked"}, prefer="return=representation")
check("B cannot rename A's patient", s == 200 and r == [], (s, r))
s, r = call("POST", "/rest/v1/rpc/set_patient_password", B, {"p_patient": pid, "p_hash": pw_hash("evil")})
check("B cannot reset A's patient's password", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/create_patient", B, {"p_full_name": "Dup", "p_username": uname, "p_hash": pw_hash("x")})
check("username must be unique (B reuses A's patient username)", s == 409 or (isinstance(r, dict) and r.get("code") == "23505"), (s, r))

# --- sharing
s, r = call("POST", "/rest/v1/rpc/share_patient", B, {"p_patient": pid, "p_email": c_email})
check("B cannot share A's patient", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/share_patient", A, {"p_patient": pid, "p_email": "nobody-" + RUN + "@example.com"})
check("sharing with an unknown email gives an error", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/share_patient", A, {"p_patient": pid, "p_email": b_email.upper()})
check("A shares the patient with B (email case ignored)", s in (200, 204), (s, r))

s, r = call("GET", "/rest/v1/patients?select=id,full_name,owner_id", B)
check("B now sees the shared patient", s == 200 and len(r) == 1 and r[0]["id"] == pid, (s, r))
s, r = call("PATCH", f"/rest/v1/patients?id=eq.{pid}", B, {"full_name": "Dana Levi-Cohen"}, prefer="return=representation")
check("B (shared) can edit the name", s == 200 and len(r) == 1 and r[0]["full_name"] == "Dana Levi-Cohen", (s, r))
s, r = call("POST", "/rest/v1/patient_movements", B, {"patient_id": pid, "movement": "left_elbow_raise"})
check("B (shared) can add a movement", s == 201, (s, r))
s, r = call("POST", "/rest/v1/rpc/set_patient_password", B, {"p_patient": pid, "p_hash": pw_hash("reset456")})
check("B (shared) can reset the password", s in (200, 204), (s, r))
s, r = call("PATCH", f"/rest/v1/patients?id=eq.{pid}", B, {"owner_id": b_id})
check("B cannot take ownership", s >= 400, (s, r))
s, r = call("DELETE", f"/rest/v1/patients?id=eq.{pid}", B, prefer="return=representation")
check("B (shared) cannot delete the patient", s == 200 and r == [], (s, r))
s, r = call("POST", "/rest/v1/rpc/share_patient", B, {"p_patient": pid, "p_email": c_email})
check("B (shared) cannot re-share to C", s >= 400, (s, r))

s, r = call("POST", "/rest/v1/rpc/patient_team", B, {"p_patient": pid})
team = {t["email"]: t["is_owner"] for t in r} if s == 200 else {}
check("patient_team shows A as owner and B", team == {a_email: True, b_email: False}, (s, r))
s, r = call("POST", "/rest/v1/rpc/patient_team", C, {"p_patient": pid})
check("C gets nothing from patient_team", s == 200 and r == [], (s, r))

s, r = call("GET", "/rest/v1/patients?select=id", C)
check("C still sees nothing", s == 200 and r == [], (s, r))
s, r = call("GET", "/rest/v1/therapists?select=id", B)
check("B still sees only own therapist row", s == 200 and len(r) == 1 and r[0]["id"] == b_id, (s, r))

# --- device functions are closed to therapists
s, r = call("POST", "/rest/v1/rpc/device_pull", A, {})
check("a therapist cannot call device_pull", s >= 400, (s, r))
s, r = call("POST", "/rest/v1/rpc/device_upload_session", A, {"p_session": {"id": "00000000-0000-0000-0000-000000000001", "patient_id": pid, "started_at": "2026-12-13T10:00:00Z"}})
check("a therapist cannot upload a session", s >= 400, (s, r))
s, r = call("GET", "/rest/v1/devices?select=id", A)
check("a therapist cannot read devices", s >= 400 or r == [], (s, r))

# --- unshare + delete
s, r = call("DELETE", f"/rest/v1/patient_shares?patient_id=eq.{pid}&therapist_id=eq.{b_id}", A, prefer="return=representation")
check("A removes the share", s == 200 and len(r) == 1, (s, r))
s, r = call("GET", "/rest/v1/patients?select=id", B)
check("B no longer sees the patient", s == 200 and r == [], (s, r))
s, r = call("DELETE", f"/rest/v1/patients?id=eq.{pid}", A, prefer="return=representation")
check("A (owner) deletes the patient", s == 200 and len(r) == 1, (s, r))
s, r = call("GET", f"/rest/v1/patient_movements?patient_id=eq.{pid}", A)
check("its movements are deleted with it", s == 200 and r == [], (s, r))

print(f"\n{sum(results)}/{len(results)} passed. Test users: rls-*-{RUN}@example.com")
