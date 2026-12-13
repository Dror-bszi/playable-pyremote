"""
Cloud sync between the clinic Pi and the therapist app (Supabase).

Decided by Ido, 2026-12-13 (therapist-ui mission, step 4f):
- Therapists work in the cloud app (therapist-app/). Patients sign in on the clinic Pi.
- DOWN (cloud -> Pi): patients (full name, username, password hash, must-change flag),
  their movements and the buttons they chose. A patient missing from the cloud was
  deleted there and is deleted here too (unless their session is running right now).
- UP (Pi -> cloud): a password the patient chose on the Pi, button choices, and every
  finished session with its reps per movement. Uploads are safe to repeat.
- Conflicts: the later change wins (a therapist's password reset beats an older change
  made offline on the Pi; the newer button choice wins).
- Works offline: everything is stored in SQLite first and pushed when the cloud is
  reachable again (rows with synced_at = NULL / password_pending = 1 are the queue).

The Pi signs in as a Supabase Auth user registered in public.devices and only calls
the device_* functions in supabase/migrations/20261213000000_therapist_app.sql.

Config: config/cloud.json (git-ignored), written by the staff screen on the Pi:
    {"url": "https://<ref>.supabase.co", "key": "<publishable key>",
     "device_email": "pi-...@devices.playable.local", "device_password": "...",
     "interval_s": 60}
"""

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core.storage import (DEFAULT_BUTTON_ORDER, REPO_ROOT, VALID_BUTTONS, Database, new_id,
                          now_iso)

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(REPO_ROOT, "config", "cloud.json")
DEFAULT_INTERVAL_S = 60


class CloudError(Exception):
    """A call to the cloud failed. `status` is the HTTP status (0 = no connection)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- config

def load_config(path: str = CONFIG_PATH) -> Optional[Dict[str, Any]]:
    try:
        with open(path) as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return None
    needed = ("url", "key", "device_email", "device_password")
    return cfg if all(cfg.get(k) for k in needed) else None


def save_config(cfg: Dict[str, Any], path: str = CONFIG_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w") as fh:
        json.dump(cfg, fh, indent=2)
    os.chmod(tmp, 0o600)  # holds the device password
    os.replace(tmp, path)


# ---------------------------------------------------------------- Supabase client

class SupabaseClient:
    """Tiny Supabase client: password sign-in, token refresh, RPC calls (stdlib only)."""

    def __init__(self, url: str, key: str, email: str, password: str, timeout: float = 10):
        self.url = url.rstrip("/")
        self.key = key
        self.email = email
        self.password = password
        self.timeout = timeout
        self._access: Optional[str] = None
        self._refresh: Optional[str] = None
        self._expires = 0.0

    def _request(self, path: str, body: Any, token: Optional[str] = None) -> Any:
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                text = r.read().decode()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise CloudError(f"HTTP {e.code} on {path}: {detail}", e.code) from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise CloudError(f"cloud not reachable: {e}") from None

    def _store(self, tokens: Dict[str, Any]):
        self._access = tokens["access_token"]
        self._refresh = tokens.get("refresh_token")
        self._expires = time.time() + float(tokens.get("expires_in", 3600))

    def sign_in(self):
        self._store(self._request("/auth/v1/token?grant_type=password",
                                  {"email": self.email, "password": self.password}))

    def _token(self) -> str:
        if self._access and time.time() < self._expires - 60:
            return self._access
        if self._refresh:
            try:
                self._store(self._request("/auth/v1/token?grant_type=refresh_token",
                                          {"refresh_token": self._refresh}))
                return self._access
            except CloudError as e:
                if e.status == 0:
                    raise
        self.sign_in()
        return self._access

    def rpc(self, name: str, args: Optional[Dict[str, Any]] = None) -> Any:
        try:
            return self._request(f"/rest/v1/rpc/{name}", args or {}, self._token())
        except CloudError as e:
            if e.status != 401:
                raise
            self._access = None  # token rejected: sign in again once
            self.sign_in()
            return self._request(f"/rest/v1/rpc/{name}", args or {}, self._access)


# ---------------------------------------------------------------- helpers

def _ts(value: Optional[str]) -> datetime:
    """Parse an ISO time from SQLite or Postgres; missing = the distant past."""
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def session_payload(db: Database, session: Dict[str, Any]) -> Dict[str, Any]:
    """What device_upload_session expects for one finished local session.

    Counts per movement come from core.session_summary (the same numbers the Pi shows):
    reps, median hold time and range of motion (median / max). Movements the patient had
    turned off for the whole session are left out ("used" in settings_json).
    """
    from core.session_summary import summarize
    summary = summarize(db, session["id"]) or {"movements": {}}
    total = (_ts(session["ended_at"]) - _ts(session["started_at"])).total_seconds()
    active = max(0.0, total - float(session.get("paused_seconds") or 0))
    counts = []
    for m, v in sorted(summary["movements"].items()):
        counts.append({
            "movement": m,
            "button": v["button"] if v["button"] in CLOUD_BUTTONS else None,
            "reps": int(v["reps"]),
            "hold_median_s": v.get("median_hold_s"),
            "rom_median": v.get("rom_median"), "rom_max": v.get("rom_max"),
            "rom_unit": v.get("rom_unit"),
        })
    return {
        "id": session["id"], "patient_id": session["patient_id"],
        "started_at": session["started_at"], "ended_at": session["ended_at"],
        "active_seconds": round(active, 1), "planned_minutes": session.get("planned_minutes"),
        "end_reason": session.get("end_reason"), "counts": counts,
        "moving_seconds": summary.get("moving_seconds"),
        "effort": session.get("effort"), "pain": session.get("pain"),
    }


# Same lists as the domains in the Supabase migration
CLOUD_BUTTONS = {"UP", "DOWN", "LEFT", "RIGHT", "CROSS", "CIRCLE", "SQUARE", "TRIANGLE",
                 "L1", "R1", "L2", "R2", "L3", "R3", "OPTIONS", "SHARE", "TOUCHPAD"}


# ---------------------------------------------------------------- sync

class CloudSync:
    """Background worker. Call trigger() after a local change to sync soon."""

    def __init__(self, db_getter: Callable[[], Database], client=None,
                 interval_s: float = DEFAULT_INTERVAL_S,
                 busy_patient: Callable[[], Optional[str]] = lambda: None):
        self._db_getter = db_getter
        self.client = client
        self.interval_s = interval_s
        self._busy_patient = busy_patient
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.status: Dict[str, Any] = {
            "enabled": client is not None, "online": None, "last_ok_at": None,
            "last_attempt_at": None, "last_error": None, "patients": 0,
            "uploaded_sessions": 0, "pending": {},
        }

    # -- thread

    def start(self):
        if self._thread or self.client is None:
            return
        self._thread = threading.Thread(target=self._run, name="CloudSync", daemon=True)
        self._thread.start()
        logger.info(f"Cloud sync started (every {self.interval_s:.0f} s)")

    def stop(self):
        self._stop.set()
        self._wake.set()

    def trigger(self):
        self._wake.set()

    def _run(self):
        while not self._stop.is_set():
            self.sync_once()
            self._wake.wait(self.interval_s)
            self._wake.clear()

    # -- one round

    def sync_once(self) -> bool:
        """Push, then pull. Returns True when the cloud was reached and all went well."""
        if self.client is None:
            return False
        with self._lock:
            self.status["last_attempt_at"] = now_iso()
            db = self._db_getter()
            try:
                self._push_passwords(db)
                self._push_buttons(db)
                self._push_sessions(db)
                self._pull(db)
            except CloudError as e:
                self.status.update(online=e.status != 0, last_error=str(e))
                logger.warning(f"Cloud sync failed: {e}")
                return False
            except Exception as e:  # never let the worker die
                self.status.update(last_error=f"{type(e).__name__}: {e}")
                logger.error(f"Cloud sync error: {e}", exc_info=True)
                return False
            finally:
                self.status["pending"] = self.pending(db)
            self.status.update(online=True, last_ok_at=now_iso(), last_error=None)
            return True

    def pending(self, db: Database) -> Dict[str, int]:
        q = lambda sql: db.query_one(sql)["n"]
        return {
            "passwords": q("SELECT COUNT(*) AS n FROM patients WHERE source = 'cloud' "
                           "AND password_pending = 1"),
            "buttons": q("SELECT COUNT(*) AS n FROM patient_movements pm JOIN patients p "
                         "ON p.id = pm.patient_id WHERE p.source = 'cloud' AND pm.active = 1 "
                         "AND pm.synced_at IS NULL"),
            "sessions": q("SELECT COUNT(*) AS n FROM sessions s JOIN patients p ON p.id = s.patient_id "
                          "WHERE p.source = 'cloud' AND s.ended_at IS NOT NULL AND s.synced_at IS NULL"),
        }

    # -- up

    def _push_passwords(self, db: Database):
        rows = db.query("SELECT id, password_hash, password_changed_at FROM patients "
                        "WHERE source = 'cloud' AND password_pending = 1")
        for r in rows:
            won = self.client.rpc("device_set_password", {
                "p_patient": r["id"], "p_hash": r["password_hash"],
                "p_changed_at": r["password_changed_at"] or now_iso()})
            # won = False: a newer change in the cloud (therapist reset) wins; the pull below
            # brings it down. Either way this change is done.
            db.execute("UPDATE patients SET password_pending = 0 WHERE id = ?", (r["id"],))
            if not won:
                logger.info(f"Patient {r['id']}: a newer password change in the cloud wins")

    def _push_buttons(self, db: Database):
        rows = db.query("SELECT pm.id, pm.patient_id, pm.movement, pm.button, pm.updated_at "
                        "FROM patient_movements pm JOIN patients p ON p.id = pm.patient_id "
                        "WHERE p.source = 'cloud' AND pm.active = 1 AND pm.synced_at IS NULL")
        for r in rows:
            if r["button"] in CLOUD_BUTTONS:
                try:
                    self.client.rpc("device_set_button", {
                        "p_patient": r["patient_id"], "p_movement": r["movement"],
                        "p_button": r["button"], "p_changed_at": r["updated_at"]})
                except CloudError as e:
                    if e.status == 0 or e.status >= 500 or e.status == 401:
                        raise
                    logger.warning(f"Button {r['movement']}={r['button']} refused by the cloud: {e}")
            db.execute("UPDATE patient_movements SET synced_at = ? WHERE id = ?", (now_iso(), r["id"]))

    def _push_sessions(self, db: Database):
        rows = db.query("SELECT s.* FROM sessions s JOIN patients p ON p.id = s.patient_id "
                        "WHERE p.source = 'cloud' AND s.ended_at IS NOT NULL AND s.synced_at IS NULL "
                        "ORDER BY s.started_at")
        for s in rows:
            result = self.client.rpc("device_upload_session", {"p_session": session_payload(db, s)})
            db.execute("UPDATE sessions SET synced_at = ? WHERE id = ?", (now_iso(), s["id"]))
            if result == "ok":
                self.status["uploaded_sessions"] += 1
            logger.info(f"Session {s['id']} uploaded: {result}")

    def prune_deleted_sessions(self, db: Database, patient_id: str) -> int:
        """Delete local sessions of a cloud patient that a therapist deleted in the cloud.

        Only uploaded sessions (synced_at set) are compared; ones still waiting to be
        uploaded are kept. Raises CloudError when the cloud can't be reached.
        """
        cloud = self.client.rpc("device_patient_sessions", {"p_patient": patient_id})
        keep = {s["id"] for s in cloud or []}
        gone = [r["id"] for r in db.query(
            "SELECT id FROM sessions WHERE patient_id = ? AND synced_at IS NOT NULL "
            "AND ended_at IS NOT NULL", (patient_id,)) if r["id"] not in keep]
        for sid in gone:
            with db._lock:
                db._conn.execute("DELETE FROM events WHERE session_id = ?", (sid,))
                db._conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
                db._conn.commit()
        if gone:
            logger.info(f"Deleted {len(gone)} session(s) of patient {patient_id} that were deleted in the cloud")
        return len(gone)

    # -- down

    def _pull(self, db: Database):
        data = self.client.rpc("device_pull", {})
        cloud = data.get("patients", []) if isinstance(data, dict) else []
        busy = self._busy_patient()
        ids = {p["id"] for p in cloud}
        with db._lock:
            for cp in cloud:
                self._upsert_patient(db, cp)
            gone = db.query("SELECT id FROM patients WHERE source = 'cloud'")
            for row in gone:
                if row["id"] in ids:
                    continue
                if row["id"] == busy:
                    logger.info(f"Patient {row['id']} was deleted in the cloud; "
                                "waiting for their session to end")
                    continue
                db.delete_patient_everything(row["id"])
                logger.info(f"Patient {row['id']} was deleted in the cloud: deleted here too")
        self.status["patients"] = len(cloud)

    def _upsert_patient(self, db: Database, cp: Dict[str, Any]):
        t = now_iso()
        # A username can move between patients (renamed in the cloud): free it first.
        # The other patient gets its own new username later in the same pull.
        db.execute("UPDATE patients SET username = NULL WHERE username = ? AND id != ?",
                   (cp["username"], cp["id"]))
        local = db.get_patient(cp["id"])
        if local is None:
            db.insert("patients", {
                "id": cp["id"], "patient_key": cp["id"], "password_hash": cp["password_hash"],
                "created_by": None, "active": 1, "created_at": t, "updated_at": t, "synced_at": t,
                "full_name": cp["full_name"], "username": cp["username"],
                "must_change_password": int(bool(cp["must_change_password"])),
                "password_changed_at": cp["password_changed_at"], "password_pending": 0,
                "source": "cloud",
            })
        else:
            db.execute("UPDATE patients SET full_name = ?, username = ?, active = 1, synced_at = ?, "
                       "source = 'cloud' WHERE id = ?",
                       (cp["full_name"], cp["username"], t, cp["id"]))
            if not local.get("password_pending"):
                db.execute("UPDATE patients SET password_hash = ?, must_change_password = ?, "
                           "password_changed_at = ? WHERE id = ?",
                           (cp["password_hash"], int(bool(cp["must_change_password"])),
                            cp["password_changed_at"], cp["id"]))
        self._merge_movements(db, cp["id"], cp.get("movements") or [], cp.get("buttons") or {})

    def _merge_movements(self, db: Database, patient_id: str, movements: List[str],
                         cloud_buttons: Dict[str, Dict[str, str]]):
        """Movements come from the therapist; each keeps the newest button choice."""
        rows = {r["movement"]: r for r in db.query(
            "SELECT * FROM patient_movements WHERE patient_id = ? AND active = 1", (patient_id,))}
        chosen: Dict[str, Optional[str]] = {}
        pending = set()
        for m in movements:
            lr, cb = rows.get(m), cloud_buttons.get(m)
            cloud_ok = cb and cb.get("button") in VALID_BUTTONS
            local_pending = lr is not None and lr["synced_at"] is None
            if local_pending and (not cloud_ok or _ts(lr["updated_at"]) >= _ts(cb.get("updated_at"))):
                chosen[m] = lr["button"]
                pending.add(m)
            elif cloud_ok:
                chosen[m] = cb["button"]
            elif lr is not None:
                chosen[m] = lr["button"]
                if local_pending:
                    pending.add(m)
            else:
                chosen[m] = None
        used = set()
        for m in movements:  # each movement needs its own button (the recorder works per button)
            b = chosen[m]
            if b is None or b in used:
                b = next((x for x in DEFAULT_BUTTON_ORDER
                          if x not in used and x not in chosen.values()), None) \
                    or next(x for x in VALID_BUTTONS if x not in used)
                chosen[m] = b
                pending.add(m)  # tell the cloud which button this movement got
            used.add(b)
        current = {m: r["button"] for m, r in rows.items()}
        t = now_iso()
        if current == chosen:
            for m in movements:  # same buttons: mark what the cloud already has as synced
                if m not in pending and rows[m]["synced_at"] is None:
                    db.execute("UPDATE patient_movements SET synced_at = ? WHERE id = ?",
                               (t, rows[m]["id"]))
            return
        db.execute("UPDATE patient_movements SET active = 0, updated_at = ?, synced_at = ? "
                   "WHERE patient_id = ? AND active = 1", (t, t, patient_id))
        for m in movements:
            db.insert("patient_movements", {
                "id": new_id(), "patient_id": patient_id, "movement": m, "button": chosen[m],
                "active": 1, "created_at": t,
                "enabled": rows[m]["enabled"] if m in rows else 1,  # patient's on/off stays
                "updated_at": rows[m]["updated_at"] if m in pending and m in rows else t,
                "synced_at": None if m in pending else t,
            })


# ---------------------------------------------------------------- the one instance

SYNC: Optional[CloudSync] = None


def make_sync(db_getter: Callable[[], Database], busy_patient: Callable[[], Optional[str]],
              config_path: str = CONFIG_PATH) -> CloudSync:
    cfg = load_config(config_path)
    client = (SupabaseClient(cfg["url"], cfg["key"], cfg["device_email"], cfg["device_password"])
              if cfg else None)
    interval = float(cfg.get("interval_s", DEFAULT_INTERVAL_S)) if cfg else DEFAULT_INTERVAL_S
    return CloudSync(db_getter, client, interval, busy_patient)
