"""
Session recorder: keeps the active therapy session and saves every gesture
event sent to the PS5 (press / release) into local storage.

One rep = one press sent to the PS5, counted per movement. Only body
movements are counted: the recorder is called only from core/vision_sensor.py,
never for DualSense buttons or the touchpad.

- The vision sensor calls `RECORDER.on_event(button, action)` right after it
  writes an event to the pipe. Cheap, never raises; ignored with no active
  session or while paused.
- The web screens call start / pause / resume / end / finish and poll status().
- A session ends by itself when its planned length (20 min by default) of
  active (not paused) time is used up.

End reasons: time_up, patient_finished, therapist_ended, crash.

All components run as threads in one process (main.py), so this module-level
singleton is shared without any extra IPC.
"""

import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.storage import (DEFAULT_DB_PATH, MOVEMENT_THRESHOLD_KEY, REPO_ROOT, THRESHOLD_KEYS,
                          Database, dumps, new_id, now_iso)

logger = logging.getLogger(__name__)

DEFAULT_MAPPINGS_PATH = os.path.join(REPO_ROOT, "config", "mappings.json")
DEFAULT_SESSION_MINUTES = 20
END_REASONS = ("time_up", "patient_finished", "therapist_ended", "crash")


def write_mappings_config(movements: Dict[str, str], thresholds: Dict[str, float],
                          path: str = DEFAULT_MAPPINGS_PATH):
    """Write a patient's movements and thresholds into config/mappings.json.

    The vision sensor reloads this file every 3 s, so detection itself is not
    changed. Thresholds the patient has no value for keep their current value.
    Written atomically (temp file + rename) so the reader never sees half a file.
    """
    current: Dict[str, Any] = {}
    try:
        with open(path) as fh:
            current = json.load(fh)
    except (OSError, ValueError):
        pass
    merged = dict(current.get("thresholds", {}))
    merged.update({k: v for k, v in thresholds.items() if k in THRESHOLD_KEYS and v is not None})
    config = {"thresholds": merged, "mappings": dict(movements)}
    tmp = f"{path}.tmp"
    with open(tmp, "w") as fh:
        json.dump(config, fh, indent=2)
    os.replace(tmp, path)


def read_mapping_thresholds(path: str = DEFAULT_MAPPINGS_PATH) -> Dict[str, float]:
    try:
        with open(path) as fh:
            return {k: v for k, v in json.load(fh).get("thresholds", {}).items() if k in THRESHOLD_KEYS}
    except (OSError, ValueError):
        return {}


class SessionRecorder:
    def __init__(self, db_path: str = DEFAULT_DB_PATH, clock: Callable[[], float] = time.monotonic,
                 watch_interval: float = 0.5):
        self._db_path = db_path
        self._db: Optional[Database] = None
        self._clock = clock
        self._watch_interval = watch_interval
        self._lock = threading.RLock()
        self._session: Optional[Dict[str, Any]] = None
        self._button_to_movement: Dict[str, str] = {}
        self._thresholds: Dict[str, float] = {}
        self._started_mono = 0.0
        self._paused_since: Optional[float] = None
        self._last_rep_mono: Optional[float] = None
        self._counts: Dict[str, int] = {}
        self._held: set = set()          # movements pressed and not yet released
        self._enabled: set = set()       # movements turned on (only these are counted)
        self._stop_watch = threading.Event()
        self.last_ended_session_id: Optional[str] = None
        # Called with the session id after every session end (patient, therapist, time up).
        # web/sessions.py uses it to stop movement input to the PS5 outside a session.
        self.on_end: List[Callable[[str], None]] = []
        self._last_ended_mono: Optional[float] = None

    # -- storage (opened on first use, so nothing is created unless used)

    @property
    def db(self) -> Database:
        with self._lock:
            if self._db is None:
                self._db = Database(self._db_path)
                closed = self._db.close_open_sessions("crash")
                if closed:
                    logger.warning(f"Closed {closed} session(s) left open by a previous run")
            return self._db

    # -- time

    def _paused_total(self) -> float:
        paused = self._session["paused_seconds"] if self._session else 0.0
        if self._paused_since is not None:
            paused += self._clock() - self._paused_since
        return paused

    def _active_seconds(self) -> float:
        if self._session is None:
            return 0.0
        return max(0.0, self._clock() - self._started_mono - self._paused_total())

    def _planned_seconds(self) -> float:
        return float(self._session["planned_minutes"]) * 60 if self._session else 0.0

    # -- session control (web screens)

    def start(self, patient_id: str, therapist_id: Optional[str], movements: Dict[str, str],
              thresholds: Dict[str, float], game: Optional[str] = None,
              goal: Optional[Dict[str, int]] = None,
              planned_minutes: float = DEFAULT_SESSION_MINUTES,
              enabled: Optional[List[str]] = None) -> Dict[str, Any]:
        """Start a session. movements = {movement: button} (all the patient's movements).

        `enabled` = the movements the patient has turned on (default: all). Only those are
        sent to the game; settings_json keeps "enabled" and "used" (turned on at any time
        during the session) so reports leave out movements that were never used.
        """
        buttons = [b.upper() for b in movements.values()]
        if not movements:
            raise ValueError("the patient has no movements")
        if len(buttons) != len(set(buttons)):
            raise ValueError("each movement needs its own button")
        if not 1 <= planned_minutes <= 120:
            raise ValueError("session length must be 1-120 minutes")
        with self._lock:
            if self._session is not None:
                raise RuntimeError("a session is already running")
            t = now_iso()
            on = [m for m in movements if enabled is None or m in enabled]
            if not on:
                raise ValueError("turn on at least one movement")
            settings = {"movements": movements, "thresholds": thresholds,
                        "enabled": on, "used": list(on)}
            row = self.db.insert("sessions", {
                "id": new_id(), "patient_id": patient_id, "therapist_id": therapist_id,
                "started_at": t, "paused_seconds": 0, "planned_minutes": planned_minutes,
                "game": game, "goal_json": dumps(goal) if goal else None,
                "settings_json": dumps(settings), "created_at": t, "updated_at": t,
            })
            self._session = row
            self._button_to_movement = {b.upper(): m for m, b in movements.items()}
            self._thresholds = dict(thresholds)
            self._started_mono = self._clock()
            self._paused_since = None
            self._last_rep_mono = None
            self._counts = {m: 0 for m in movements}
            self._held = set()
            self._enabled = set(on)
            self._stop_watch = threading.Event()
            if self._watch_interval:
                threading.Thread(target=self._watch, args=(self._stop_watch, row["id"]),
                                 daemon=True, name="SessionTimer").start()
            logger.info(f"Session started: {row['id']} (patient {patient_id}, {planned_minutes} min)")
            return dict(row)

    def _watch(self, stop: threading.Event, session_id: str):
        """End the session when its planned active time is used up."""
        while not stop.wait(self._watch_interval):
            self.check_time_up(session_id)

    def check_time_up(self, session_id: Optional[str] = None) -> bool:
        with self._lock:
            if self._session is None or (session_id and self._session["id"] != session_id):
                return False
            if self._paused_since is None and self._active_seconds() >= self._planned_seconds():
                self.end(reason="time_up")
                return True
            return False

    def pause(self):
        with self._lock:
            if self._session and self._paused_since is None:
                self._paused_since = self._clock()

    def resume(self):
        with self._lock:
            if self._session and self._paused_since is not None:
                self._session["paused_seconds"] += self._clock() - self._paused_since
                self._paused_since = None
                self.db.execute("UPDATE sessions SET paused_seconds = ?, updated_at = ?, "
                                "synced_at = NULL WHERE id = ?",
                                (self._session["paused_seconds"], now_iso(), self._session["id"]))

    def set_notes(self, notes: str):
        with self._lock:
            if self._session:
                self.db.execute("UPDATE sessions SET notes = ?, updated_at = ?, synced_at = NULL "
                                "WHERE id = ?", (notes, now_iso(), self._session["id"]))

    def end(self, notes: Optional[str] = None, reason: str = "therapist_ended") -> Optional[Dict[str, Any]]:
        if reason not in END_REASONS:
            raise ValueError(f"unknown end reason: {reason}")
        with self._lock:
            if self._session is None:
                return None
            self.resume()  # adds any open pause to paused_seconds
            sid = self._session["id"]
            t = now_iso()
            if notes is not None:
                self.db.execute("UPDATE sessions SET notes = ? WHERE id = ?", (notes, sid))
            self.db.execute("UPDATE sessions SET ended_at = ?, end_reason = ?, "
                            "updated_at = ?, synced_at = NULL WHERE id = ?", (t, reason, t, sid))
            self._stop_watch.set()
            self._session = None
            self._button_to_movement = {}
            self._counts = {}
            self._held = set()
            self.last_ended_session_id = sid
            self._last_ended_mono = self._clock()
            logger.info(f"Session ended: {sid} ({reason})")
            for hook in list(self.on_end):
                try:
                    hook(sid)
                except Exception as e:  # a hook must never stop the session from ending
                    logger.error(f"Session end hook failed: {e}")
            return self.db.get_session(sid)

    def set_buttons(self, movements: Dict[str, str]) -> Dict[str, str]:
        """The patient changes which button each movement presses, mid-session.

        `movements` = {movement: button} for exactly this session's movements,
        one button each. The change is stored in the session's settings_json
        ("button_changes": [{time, movements}]) so reports stay correct. A press
        that is held at the moment of the change is closed with a release now:
        the vision sensor releases held buttons when it reloads the new mapping
        (within ~3 s), and that release would otherwise land on the wrong
        movement. Returns the new mapping.
        """
        new = {m: b.upper() for m, b in movements.items()}
        with self._lock:
            if self._session is None:
                raise RuntimeError("no session is running")
            settings = json.loads(self._session["settings_json"])
            if set(new) != set(settings["movements"]):
                raise ValueError("buttons must be given for exactly this session's movements")
            if len(set(new.values())) != len(new):
                raise ValueError("each movement needs its own button")
            if new == settings["movements"]:
                return new
            t = now_iso()
            for movement in sorted(self._held):
                key = MOVEMENT_THRESHOLD_KEY.get(movement)
                self.db.insert("events", {
                    "id": new_id(), "time": t, "session_id": self._session["id"],
                    "patient_id": self._session["patient_id"], "movement": movement,
                    "event": "release", "value": None,
                    "threshold": self._thresholds.get(key) if key else None,
                })
            self._held = set()
            settings["movements"] = new
            settings.setdefault("button_changes", []).append({"time": t, "movements": new})
            self._session["settings_json"] = dumps(settings)
            self.db.execute("UPDATE sessions SET settings_json = ?, updated_at = ?, synced_at = NULL "
                            "WHERE id = ?", (self._session["settings_json"], t, self._session["id"]))
            self._button_to_movement = {b: m for m, b in new.items()}
            logger.info(f"Session {self._session['id']}: patient changed buttons to {new}")
            return new

    def set_enabled(self, enabled: List[str]) -> Dict[str, str]:
        """The patient turns movements on/off mid-session. Returns {movement: button} of the
        movements now on (what the game should get)."""
        with self._lock:
            if self._session is None:
                raise RuntimeError("no session is running")
            settings = json.loads(self._session["settings_json"])
            on = [m for m in settings["movements"] if m in enabled]
            if on != settings.get("enabled"):
                t = now_iso()
                settings["enabled"] = on
                settings["used"] = sorted(set(settings.get("used", [])) | set(on))
                settings.setdefault("enabled_changes", []).append({"time": t, "enabled": on})
                self._enabled = set(on)
                self._session["settings_json"] = dumps(settings)
                self.db.execute("UPDATE sessions SET settings_json = ?, updated_at = ?, synced_at = NULL "
                                "WHERE id = ?", (self._session["settings_json"], t, self._session["id"]))
                logger.info(f"Session {self._session['id']}: movements on = {on}")
            return {m: settings["movements"][m] for m in on}

    def vision_mapping(self) -> Optional[Dict[str, str]]:
        """{movement: button} the game should get right now (movements turned on), or None."""
        with self._lock:
            if self._session is None:
                return None
            settings = json.loads(self._session["settings_json"])
            on = settings.get("enabled", list(settings["movements"]))
            return {m: b for m, b in settings["movements"].items() if m in on}

    def status(self) -> Dict[str, Any]:
        """Live state for the screens (polled about once a second)."""
        self.check_time_up()
        with self._lock:
            if self._session is None:
                ago = (round(self._clock() - self._last_ended_mono, 1)
                       if self._last_ended_mono is not None else None)
                return {"active": False, "last_ended_session_id": self.last_ended_session_id,
                        "last_ended_seconds_ago": ago}
            s = self._session
            active = self._active_seconds()
            planned = self._planned_seconds()
            idle_from = self._last_rep_mono if self._last_rep_mono is not None else self._started_mono
            settings = json.loads(s["settings_json"])
            return {
                "active": True,
                "paused": self._paused_since is not None,
                "session_id": s["id"],
                "patient_id": s["patient_id"],
                "started_at": s["started_at"],
                "planned_seconds": planned,
                "active_seconds": round(active, 1),
                "remaining_seconds": round(max(0.0, planned - active), 1),
                "paused_seconds": round(self._paused_total(), 1),
                "seconds_since_last_rep": round(self._clock() - idle_from, 1),
                "movements": settings["movements"],
                "enabled": settings.get("enabled", list(settings["movements"])),
                "counts": dict(self._counts),
                "total": sum(self._counts.values()),
                "goal": json.loads(s["goal_json"]) if s["goal_json"] else None,
            }

    # -- events (vision thread)

    def on_event(self, button: str, action: str, value: Optional[float] = None):
        """Record one press/release sent to the PS5. Never raises."""
        try:
            with self._lock:
                if self._session is None or self._paused_since is not None:
                    return
                movement = self._button_to_movement.get(button.upper())
                if movement is None:
                    return  # button not part of this patient's movements
                if action == "press" and movement not in self._enabled:
                    return  # the patient turned this movement off
                if action == "release":
                    if movement not in self._held:
                        return  # no open press (e.g. already closed by set_buttons)
                    self._held.discard(movement)
                elif action == "press":
                    self._held.add(movement)
                key = MOVEMENT_THRESHOLD_KEY.get(movement)
                self.db.insert("events", {
                    "id": new_id(), "time": now_iso(), "session_id": self._session["id"],
                    "patient_id": self._session["patient_id"], "movement": movement,
                    "event": action, "value": value,
                    "threshold": self._thresholds.get(key) if key else None,
                })
                if action == "press":
                    self._counts[movement] = self._counts.get(movement, 0) + 1
                    self._last_rep_mono = self._clock()
        except Exception as e:  # recording must never break the game input
            logger.error(f"Session recorder failed to save {button} {action}: {e}")


RECORDER = SessionRecorder()
