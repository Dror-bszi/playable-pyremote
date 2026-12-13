"""
Session summary (option A, timing only): numbers computed from the saved
press/release events. No movement size is used yet (see data-model.md).

Per movement:
- reps          number of presses sent to the PS5
- hold times    press -> next release of the same movement
- short reps    held < SHORT_REP_S (quick, possibly accidental)
- steady reps   reps that are not short (reps with an unknown hold count as steady)
- reps/minute   over active (not paused) time
- ROM           range of motion per repetition (peak, saved with the release event's
                value; unit in core.gestures.ROM_UNITS): median and max (2026-12-13)
- reps/active minute  reps over the moving time (see moving_seconds)
Whole session: per-minute reps, comparison with the previous session, goal,
moving time (time between reps, a gap longer than IDLE_GAP_S counts as a break,
e.g. menus or loading in the game), effort and pain the patient reported (0-10).
"""

import json
import statistics
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.storage import Database

SHORT_REP_S = 0.25
IDLE_GAP_S = 30.0
ROM_UNITS = {  # same as core.gestures.ROM_UNITS (not imported: that module needs mediapipe)
    "left_elbow_raise": "deg", "right_elbow_raise": "deg", "mouth_open": "% face",
    "left_shoulder_shrug": "% shoulders", "right_shoulder_shrug": "% shoulders",
}


def moving_seconds(press_times: List[datetime]) -> float:
    """Time between consecutive reps (any movement); gaps over IDLE_GAP_S count as breaks."""
    ts = sorted(press_times)
    return sum(min((b - a).total_seconds(), IDLE_GAP_S) for a, b in zip(ts, ts[1:]))


def _t(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def _hold_times(events: List[Dict[str, Any]]) -> Dict[str, List[Optional[float]]]:
    """Hold time per press, per movement (None if the release is missing)."""
    holds: Dict[str, List[Optional[float]]] = {}
    open_press: Dict[str, datetime] = {}
    for e in events:
        m = e["movement"]
        if e["event"] == "press":
            if m in open_press:  # press without a release before it
                holds.setdefault(m, []).append(None)
            open_press[m] = _t(e["time"])
        elif e["event"] == "release" and m in open_press:
            holds.setdefault(m, []).append((_t(e["time"]) - open_press.pop(m)).total_seconds())
    for m in open_press:
        holds.setdefault(m, []).append(None)
    return holds


def summarize(db: Database, session_id: str) -> Optional[Dict[str, Any]]:
    s = db.get_session(session_id)
    if not s:
        return None
    events = db.session_events(session_id)
    settings = json.loads(s["settings_json"])
    movements: Dict[str, str] = settings.get("movements", {})
    if "used" in settings:  # movements the patient kept turned off are not part of the summary
        movements = {m: b for m, b in movements.items() if m in settings["used"]}
    goal = json.loads(s["goal_json"]) if s["goal_json"] else {}

    start = _t(s["started_at"])
    end = _t(s["ended_at"]) if s["ended_at"] else datetime.now(start.tzinfo)
    wall = max(0.0, (end - start).total_seconds())
    active = max(0.0, wall - (s["paused_seconds"] or 0))

    holds = _hold_times(events)
    moving = moving_seconds([_t(e["time"]) for e in events if e["event"] == "press"])
    per_movement = {}
    for m in movements:
        reps = sum(1 for e in events if e["movement"] == m and e["event"] == "press")
        known = [h for h in holds.get(m, []) if h is not None]
        short = sum(1 for h in known if h < SHORT_REP_S)
        per_movement[m] = {
            "button": movements[m],
            "reps": reps,
            "short_reps": short,
            "steady_reps": reps - short,
            "steady_percent": round(100 * (reps - short) / reps) if reps else None,
            "avg_hold_s": round(statistics.mean(known), 2) if known else None,
            "median_hold_s": round(statistics.median(known), 2) if known else None,
            "reps_per_min": round(reps / (active / 60), 1) if active >= 1 else None,
            "reps_per_active_min": round(reps / (moving / 60), 1) if moving >= 30 else None,
            "rom_unit": ROM_UNITS.get(m),
            "rom_median": _rom(events, m, statistics.median),
            "rom_max": _rom(events, m, max),
            "goal": goal.get(m),
            "goal_reached": (reps >= goal[m]) if goal.get(m) else None,
        }

    # Reps per minute of the session (wall-clock minutes from the start)
    n_min = max(1, int(wall // 60) + (1 if wall % 60 else 0))
    per_minute = {m: [0] * n_min for m in movements}
    for e in events:
        if e["event"] == "press" and e["movement"] in per_minute:
            i = min(n_min - 1, int((_t(e["time"]) - start).total_seconds() // 60))
            per_minute[e["movement"]][i] += 1

    total = sum(v["reps"] for v in per_movement.values())
    prev = db.previous_session(s["patient_id"], s["started_at"])
    vs_previous = None
    if prev:
        prev_counts = db.session_rep_counts(prev["id"])
        vs_previous = {
            "session_id": prev["id"],
            "started_at": prev["started_at"],
            "total_change": total - sum(prev_counts.values()),
            "per_movement_change": {m: per_movement[m]["reps"] - prev_counts.get(m, 0)
                                    for m in movements},
        }

    therapist = db.query_one("SELECT display_name FROM therapists WHERE id = ?", (s["therapist_id"],)) \
        if s["therapist_id"] else None
    patient = db.get_patient(s["patient_id"])
    return {
        "session_id": s["id"],
        "patient_key": patient["patient_key"] if patient else None,
        "therapist": therapist["display_name"] if therapist else None,
        "started_at": s["started_at"],
        "ended_at": s["ended_at"],
        "end_reason": s["end_reason"],
        "planned_minutes": s["planned_minutes"],
        "active_seconds": round(active),
        "moving_seconds": round(moving),
        "effort": s.get("effort"),
        "pain": s.get("pain"),
        "paused_seconds": round(s["paused_seconds"] or 0),
        "total_reps": total,
        "movements": per_movement,
        "per_minute": per_minute,
        "vs_previous": vs_previous,
        "notes": s["notes"],
        "short_rep_seconds": SHORT_REP_S,
    }


def _rom(events: List[Dict[str, Any]], movement: str, fn) -> Optional[float]:
    """fn (median / max) of the peak ROM saved with each release of the movement."""
    vals = [e["value"] for e in events
            if e["movement"] == movement and e["event"] == "release" and e["value"] is not None]
    return round(fn(vals), 1) if vals else None
