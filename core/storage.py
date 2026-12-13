"""
Local storage for the therapist UI (SQLite on the Pi).

All session data is written here first. A sync worker (later step) uploads
rows whose `synced_at` is NULL to the cloud service.

Design notes (see docs/therapist-ui/data-model.md):
- Every row has a UUID primary key made locally, so rows never collide when
  uploaded from more than one device.
- Times are ISO 8601 UTC strings with milliseconds.
- Patients are stored only by the key we give them (e.g. "P01"). No names.
- Stdlib only (sqlite3, hashlib), so it also runs in demo mode on Windows.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_PATH = os.path.join(REPO_ROOT, "data", "playable.db")

SCHEMA_VERSION = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (
    version     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS therapists (
    id              TEXT PRIMARY KEY,
    username        TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    is_admin        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    synced_at       TEXT
);

CREATE TABLE IF NOT EXISTS patients (
    id              TEXT PRIMARY KEY,
    patient_key     TEXT NOT NULL UNIQUE,
    password_hash   TEXT,
    created_by      TEXT REFERENCES therapists(id),
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    synced_at       TEXT
);

CREATE TABLE IF NOT EXISTS patient_movements (
    id              TEXT PRIMARY KEY,
    patient_id      TEXT NOT NULL REFERENCES patients(id),
    movement        TEXT NOT NULL,
    button          TEXT NOT NULL,
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    synced_at       TEXT
);

CREATE TABLE IF NOT EXISTS patient_thresholds (
    patient_id          TEXT PRIMARY KEY REFERENCES patients(id),
    delta_threshold     REAL,
    raise_minimum       REAL,
    shrug_minimum       REAL,
    mouth_open_minimum  REAL,
    updated_by          TEXT REFERENCES therapists(id),
    updated_at          TEXT NOT NULL,
    synced_at           TEXT
);

CREATE TABLE IF NOT EXISTS setup_timings (
    id              TEXT PRIMARY KEY,
    patient_id      TEXT NOT NULL REFERENCES patients(id),
    therapist_id    TEXT REFERENCES therapists(id),
    movement        TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    synced_at       TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT PRIMARY KEY,
    patient_id      TEXT NOT NULL REFERENCES patients(id),
    therapist_id    TEXT REFERENCES therapists(id),
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    paused_seconds  REAL NOT NULL DEFAULT 0,
    planned_minutes REAL NOT NULL DEFAULT 20,
    game            TEXT,
    goal_json       TEXT,
    settings_json   TEXT NOT NULL,
    notes           TEXT,
    end_reason      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    synced_at       TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id              TEXT PRIMARY KEY,
    time            TEXT NOT NULL,
    session_id      TEXT NOT NULL REFERENCES sessions(id),
    patient_id      TEXT NOT NULL REFERENCES patients(id),
    movement        TEXT NOT NULL,
    event           TEXT NOT NULL CHECK (event IN ('press', 'release')),
    value           REAL,
    threshold       REAL,
    synced_at       TEXT
);

-- Patient keys never change. (Until schema 3 patients could not be deleted either;
-- since schema 4 a patient deleted in the cloud is deleted here too, see
-- delete_patient_everything.)
CREATE TRIGGER IF NOT EXISTS patient_key_never_changes
BEFORE UPDATE OF patient_key ON patients
WHEN NEW.patient_key IS NOT OLD.patient_key
BEGIN
    SELECT RAISE(ABORT, 'patient_key cannot be changed');
END;


CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, time);
CREATE INDEX IF NOT EXISTS idx_sessions_patient ON sessions(patient_id, started_at);

CREATE TABLE IF NOT EXISTS sus_responses (
    id              TEXT PRIMARY KEY,
    therapist_id    TEXT REFERENCES therapists(id),
    answers_json    TEXT NOT NULL,
    score           REAL NOT NULL,
    created_at      TEXT NOT NULL,
    synced_at       TEXT
);
"""

# Movement name -> threshold key in config/mappings.json
MOVEMENT_THRESHOLD_KEY = {
    "left_elbow_raise": "raise_minimum",
    "right_elbow_raise": "raise_minimum",
    "left_shoulder_shrug": "shrug_minimum",
    "right_shoulder_shrug": "shrug_minimum",
    "mouth_open": "mouth_open_minimum",
    "left_arm_forward": "delta_threshold",
    "right_arm_forward": "delta_threshold",
}

# Same list as core/mappings.py GestureMapping.set_mapping()
VALID_BUTTONS = ("CROSS", "CIRCLE", "SQUARE", "TRIANGLE", "L1", "L2", "R1", "R2", "L3", "R3",
                 "UP", "DOWN", "LEFT", "RIGHT", "OPTIONS", "PS")

THRESHOLD_KEYS = ("delta_threshold", "raise_minimum", "shrug_minimum", "mouth_open_minimum")

# Buttons given to a newly prescribed movement until the patient picks their own
DEFAULT_BUTTON_ORDER = ("CROSS", "CIRCLE", "SQUARE", "TRIANGLE", "R1", "L1", "R2", "L2")


def now_iso() -> str:
    """Current time, ISO 8601 UTC with milliseconds."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- passwords

_PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt),
                                 _PBKDF2_ITERATIONS).hex()
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt),
                                   int(iterations)).hex()
        return hmac.compare_digest(test, digest)
    except (ValueError, TypeError):
        return False


# Patient passwords: generated by the system, shown once to the therapist, typed by
# the patient on the Pi. No 0/O/1/I/L, case-insensitive, so they are easy to read out.
PATIENT_PASSWORD_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PATIENT_PASSWORD_LENGTH = 8
PATIENT_MIN_PASSWORD = 6   # a password the patient chooses on the Pi


def new_patient_password() -> str:
    return "".join(secrets.choice(PATIENT_PASSWORD_ALPHABET) for _ in range(PATIENT_PASSWORD_LENGTH))


def _norm_patient_password(password: str) -> str:
    return password.strip().upper().replace(" ", "").replace("-", "")


# ---------------------------------------------------------------- database

class Database:
    """Thread-safe wrapper around one SQLite file.

    The vision thread, the web threads and the sync worker share one
    connection guarded by a lock. Writes are tiny (a few per second at most),
    so a single lock is simpler than a pool and fast enough.
    """

    def __init__(self, path: str = DEFAULT_DB_PATH):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")  # survives power loss better
            self._conn.executescript(SCHEMA)
            self._migrate()
            row = self._conn.execute("SELECT version FROM schema_info").fetchone()
            if row is None:
                self._conn.execute("INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,))
            else:
                self._conn.execute("UPDATE schema_info SET version = ?", (SCHEMA_VERSION,))
            self._conn.commit()

    def _migrate(self):
        """Add columns that newer versions need to a database made by an older version."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(sessions)")}
        if "planned_minutes" not in cols:  # added in schema version 2
            self._conn.execute("ALTER TABLE sessions ADD COLUMN planned_minutes REAL NOT NULL DEFAULT 20")
        pcols = {r[1] for r in self._conn.execute("PRAGMA table_info(patients)")}
        if "password_hash" not in pcols:  # added in schema version 3 (patient sign-in)
            self._conn.execute("ALTER TABLE patients ADD COLUMN password_hash TEXT")
        # schema version 4 (2026-12-13): patients come from the cloud therapist app
        for col, ddl in (
            ("full_name", "TEXT"),
            ("username", "TEXT"),
            ("must_change_password", "INTEGER NOT NULL DEFAULT 0"),
            ("password_changed_at", "TEXT"),
            ("password_pending", "INTEGER NOT NULL DEFAULT 0"),   # new password not uploaded yet
            ("source", "TEXT NOT NULL DEFAULT 'local'"),           # 'local' (old) or 'cloud'
        ):
            if col not in pcols:
                self._conn.execute(f"ALTER TABLE patients ADD COLUMN {col} {ddl}")
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_patients_username "
                           "ON patients(username) WHERE username IS NOT NULL")
        self._conn.execute("DROP TRIGGER IF EXISTS patients_never_deleted")
        # schema version 4 too: the patient turns single movements on/off (Ido, 2026-12-13)
        mcols = {r[1] for r in self._conn.execute("PRAGMA table_info(patient_movements)")}
        if "enabled" not in mcols:
            self._conn.execute("ALTER TABLE patient_movements ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
        # and: how hard it was / pain, asked at the end of the session (0-10, may stay empty)
        scols = {r[1] for r in self._conn.execute("PRAGMA table_info(sessions)")}
        for col in ("effort", "pain"):
            if col not in scols:
                self._conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} INTEGER")

    def close(self):
        with self._lock:
            self._conn.close()

    # -- low level

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, tuple(params)).fetchall()]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", row.values())
        return row

    # -- therapists

    def create_therapist(self, username: str, display_name: str, password: str,
                         is_admin: bool = False) -> Dict[str, Any]:
        username = username.strip().lower()
        if not username or not password:
            raise ValueError("username and password are required")
        t = now_iso()
        row = self.insert("therapists", {
            "id": new_id(), "username": username, "display_name": display_name.strip() or username,
            "password_hash": hash_password(password), "is_admin": int(is_admin),
            "created_at": t, "updated_at": t,
        })
        return {k: v for k, v in row.items() if k != "password_hash"}

    def authenticate(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        row = self.query_one("SELECT * FROM therapists WHERE username = ?",
                             (username.strip().lower(),))
        if row and check_password(password, row["password_hash"]):
            row.pop("password_hash")
            return row
        return None

    def therapist_count(self) -> int:
        return self.query_one("SELECT COUNT(*) AS n FROM therapists")["n"]

    # -- patients

    def next_patient_key(self) -> str:
        """Next free key: P01, P02, ... (P100 after P99).

        Counts hidden patients too, so a key is never given out twice.
        """
        nums = [int(m.group(1)) for r in self.query("SELECT patient_key FROM patients")
                if (m := re.fullmatch(r"P(\d+)", r["patient_key"]))]
        return f"P{(max(nums) + 1) if nums else 1:02d}"

    def create_patient(self, created_by: Optional[str]) -> Dict[str, Any]:
        """Create a patient with the next key and a new password.

        The returned dict has the plain `password` (to show once to the
        therapist); only its hash is stored.
        """
        t = now_iso()
        password = new_patient_password()
        with self._lock:  # key generation + insert must not interleave
            row = dict(self.insert("patients", {
                "id": new_id(), "patient_key": self.next_patient_key(),
                "password_hash": hash_password(password),
                "created_by": created_by, "active": 1, "created_at": t, "updated_at": t,
            }))
        row.pop("password_hash")
        row["password"] = password
        return row

    def reset_patient_password(self, patient_id: str) -> str:
        """Give the patient a new password; returns it (shown once)."""
        password = new_patient_password()
        self.execute("UPDATE patients SET password_hash = ?, updated_at = ?, synced_at = NULL WHERE id = ?",
                     (hash_password(password), now_iso(), patient_id))
        return password

    def authenticate_patient(self, login: str, password: str) -> Optional[Dict[str, Any]]:
        """Patient sign-in on the Pi. Hidden patients cannot sign in.

        `login` is the username the therapist gave (cloud patients, password is
        case-sensitive) or, for patients made on the Pi before the cloud app, the
        patient number (P01...) with the old case-insensitive generated password.
        """
        row = self.get_patient_by_username(login) or self.get_patient_by_key(login)
        if not row or not row.get("password_hash"):
            return None
        ok = check_password(password, row["password_hash"])
        if not ok and row.get("source") != "cloud":
            ok = check_password(_norm_patient_password(password), row["password_hash"])
        if ok:
            return {k: v for k, v in row.items() if k != "password_hash"}
        return None

    def get_patient_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        return self.query_one("SELECT * FROM patients WHERE username = ? AND active = 1",
                              (username.strip().lower(),))

    def set_own_password(self, patient_id: str, password: str):
        """The patient chose a new password on the Pi; uploaded by the cloud sync."""
        if len(password) < PATIENT_MIN_PASSWORD:
            raise ValueError(f"the password must be at least {PATIENT_MIN_PASSWORD} characters")
        self.execute("UPDATE patients SET password_hash = ?, must_change_password = 0, "
                     "password_changed_at = ?, password_pending = 1, updated_at = ? WHERE id = ?",
                     (hash_password(password), now_iso(), now_iso(), patient_id))

    def delete_patient_everything(self, patient_id: str):
        """Delete a patient and all their data (they were deleted in the cloud)."""
        with self._lock:
            sids = [r["id"] for r in self.query("SELECT id FROM sessions WHERE patient_id = ?",
                                                (patient_id,))]
            for sid in sids:
                self._conn.execute("DELETE FROM events WHERE session_id = ?", (sid,))
            for table in ("events", "sessions", "patient_movements", "patient_thresholds",
                          "setup_timings"):
                self._conn.execute(f"DELETE FROM {table} WHERE patient_id = ?", (patient_id,))
            self._conn.execute("DELETE FROM patients WHERE id = ?", (patient_id,))
            self._conn.commit()

    def hide_patient(self, patient_id: str):
        """Hide a patient (there is no delete: keys are never reused)."""
        self.execute("UPDATE patients SET active = 0, updated_at = ?, synced_at = NULL WHERE id = ?",
                     (now_iso(), patient_id))

    def get_patient(self, patient_id: str) -> Optional[Dict[str, Any]]:
        return self.query_one("SELECT * FROM patients WHERE id = ?", (patient_id,))

    def get_patient_by_key(self, patient_key: str) -> Optional[Dict[str, Any]]:
        return self.query_one("SELECT * FROM patients WHERE patient_key = ? AND active = 1",
                              (patient_key.strip().upper(),))

    def set_patient_movements(self, patient_id: str, movements: Dict[str, str]):
        """Replace the patient's active movements. movements = {movement: button}.

        Each movement must have its own button: the vision sensor works per
        button, so two movements on one button could not be counted apart.
        """
        buttons = [b.upper() for b in movements.values()]
        if len(buttons) != len(set(buttons)):
            raise ValueError("each movement needs its own button")
        unknown = set(movements) - set(MOVEMENT_THRESHOLD_KEY)
        if unknown:
            raise ValueError(f"unknown movement(s): {sorted(unknown)}")
        bad = {b for b in buttons if b.upper() not in VALID_BUTTONS}
        if bad:
            raise ValueError(f"unknown button(s): {sorted(bad)}")
        t = now_iso()
        with self._lock:
            enabled = self.get_movement_enabled(patient_id)  # the patient's on/off choice survives
            self.execute("UPDATE patient_movements SET active = 0, updated_at = ?, synced_at = NULL "
                         "WHERE patient_id = ? AND active = 1", (t, patient_id))
            for movement, button in movements.items():
                self.insert("patient_movements", {
                    "id": new_id(), "patient_id": patient_id, "movement": movement,
                    "button": button.upper(), "active": 1, "created_at": t, "updated_at": t,
                    "enabled": int(enabled.get(movement, True)),
                })

    def set_patient_movement_list(self, patient_id: str, movements: List[str]):
        """Therapist chooses WHICH movements the patient practises (no buttons).

        Decision 2026-11-29: the patient chooses the buttons (see
        set_patient_buttons). A movement the patient already had keeps the
        patient's last button; a new movement gets the first free default button.
        """
        if not movements:
            raise ValueError("choose at least one movement")
        unknown = set(movements) - set(MOVEMENT_THRESHOLD_KEY)
        if unknown:
            raise ValueError(f"unknown movement(s): {sorted(unknown)}")
        with self._lock:
            current = self.get_patient_movements(patient_id)
            chosen = {m: current[m] for m in movements if m in current}
            free = [b for b in DEFAULT_BUTTON_ORDER if b not in chosen.values()]
            for m in movements:
                if m not in chosen:
                    chosen[m] = free.pop(0)
            self.set_patient_movements(patient_id, chosen)
            return chosen

    def set_patient_buttons(self, patient_id: str, buttons: Dict[str, str]):
        """Patient chooses the button for each of their movements.

        `buttons` must cover exactly the patient's current movements, one
        button each. Stored as the patient's last choice (used next session).
        """
        current = self.get_patient_movements(patient_id)
        if set(buttons) != set(current):
            raise ValueError("buttons must be given for exactly the patient's movements")
        if buttons == {m: current[m] for m in buttons}:
            return current
        self.set_patient_movements(patient_id, {m: buttons[m] for m in current})
        return self.get_patient_movements(patient_id)

    def get_patient_movements(self, patient_id: str) -> Dict[str, str]:
        rows = self.query("SELECT movement, button FROM patient_movements "
                          "WHERE patient_id = ? AND active = 1 ORDER BY created_at", (patient_id,))
        return {r["movement"]: r["button"] for r in rows}

    def get_movement_enabled(self, patient_id: str) -> Dict[str, bool]:
        """Which of the patient's movements the patient has turned on."""
        rows = self.query("SELECT movement, enabled FROM patient_movements "
                          "WHERE patient_id = ? AND active = 1", (patient_id,))
        return {r["movement"]: bool(r["enabled"]) for r in rows}

    def get_enabled_movements(self, patient_id: str) -> Dict[str, str]:
        """{movement: button} for the movements the patient turned on."""
        on = self.get_movement_enabled(patient_id)
        return {m: b for m, b in self.get_patient_movements(patient_id).items() if on.get(m, True)}

    def set_movement_enabled(self, patient_id: str, movement: str, enabled: bool):
        """The patient turns one of their movements on or off (kept for next time)."""
        cur = self.execute("UPDATE patient_movements SET enabled = ? "
                           "WHERE patient_id = ? AND movement = ? AND active = 1",
                           (int(bool(enabled)), patient_id, movement))
        if cur.rowcount == 0:
            raise ValueError("not one of your movements")

    def set_patient_thresholds(self, patient_id: str, thresholds: Dict[str, float],
                               updated_by: Optional[str] = None):
        values = {k: thresholds.get(k) for k in THRESHOLD_KEYS}
        t = now_iso()
        self.execute(
            "INSERT INTO patient_thresholds (patient_id, delta_threshold, raise_minimum, "
            "shrug_minimum, mouth_open_minimum, updated_by, updated_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(patient_id) DO UPDATE SET delta_threshold=excluded.delta_threshold, "
            "raise_minimum=excluded.raise_minimum, shrug_minimum=excluded.shrug_minimum, "
            "mouth_open_minimum=excluded.mouth_open_minimum, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at, synced_at=NULL",
            (patient_id, *values.values(), updated_by, t))

    def get_patient_thresholds(self, patient_id: str) -> Dict[str, float]:
        row = self.query_one("SELECT * FROM patient_thresholds WHERE patient_id = ?", (patient_id,))
        if not row:
            return {}
        return {k: row[k] for k in THRESHOLD_KEYS if row[k] is not None}

    # -- sessions (written by SessionRecorder)

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        return self.query_one("SELECT * FROM sessions WHERE id = ?", (session_id,))

    def list_sessions(self, patient_id: str) -> List[Dict[str, Any]]:
        return self.query("SELECT * FROM sessions WHERE patient_id = ? ORDER BY started_at",
                          (patient_id,))

    def session_events(self, session_id: str) -> List[Dict[str, Any]]:
        return self.query("SELECT * FROM events WHERE session_id = ? ORDER BY time", (session_id,))

    def session_rep_counts(self, session_id: str) -> Dict[str, int]:
        """Reps per movement = number of presses sent to the PS5."""
        rows = self.query("SELECT movement, COUNT(*) AS n FROM events "
                          "WHERE session_id = ? AND event = 'press' GROUP BY movement", (session_id,))
        return {r["movement"]: r["n"] for r in rows}

    def previous_session(self, patient_id: str, before_started_at: str) -> Optional[Dict[str, Any]]:
        """The patient's last finished session that started before the given time."""
        return self.query_one("SELECT * FROM sessions WHERE patient_id = ? AND started_at < ? "
                              "AND ended_at IS NOT NULL ORDER BY started_at DESC LIMIT 1",
                              (patient_id, before_started_at))

    def set_session_feedback(self, session_id: str, effort: Optional[int], pain: Optional[int]):
        """The patient's answers after a session: effort (Borg CR10) and pain (0-10)."""
        for v in (effort, pain):
            if v is not None and not (isinstance(v, int) and 0 <= v <= 10):
                raise ValueError("answers must be whole numbers from 0 to 10")
        self.execute("UPDATE sessions SET effort = ?, pain = ?, updated_at = ?, synced_at = NULL "
                     "WHERE id = ? AND ended_at IS NOT NULL", (effort, pain, now_iso(), session_id))

    def close_open_sessions(self, reason: str = "crash") -> int:
        """Close sessions left open (e.g. the service restarted mid-session)."""
        open_rows = self.query("SELECT id FROM sessions WHERE ended_at IS NULL")
        t = now_iso()
        for r in open_rows:
            last = self.query_one("SELECT MAX(time) AS t FROM events WHERE session_id = ?", (r["id"],))
            ended = (last and last["t"]) or t
            self.execute("UPDATE sessions SET ended_at = ?, end_reason = ?, updated_at = ?, "
                         "synced_at = NULL WHERE id = ?", (ended, reason, t, r["id"]))
        return len(open_rows)


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)
