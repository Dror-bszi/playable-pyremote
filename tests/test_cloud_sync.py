"""Pi <-> cloud sync (core/cloud_sync.py) against an in-memory fake of the Supabase functions.

The fake follows the device_* functions in supabase/migrations/20261213000000_therapist_app.sql
(last change wins, safe re-uploads, deleted patients). The real functions are tested by
supabase/tests/device_test.py.
"""
import json
import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.cloud_sync import CloudError, CloudSync, load_config, save_config  # noqa: E402
from core.session_recorder import SessionRecorder  # noqa: E402
from core.storage import hash_password  # noqa: E402


def iso(dt):
    return dt.isoformat()


def now():
    return datetime.now(timezone.utc)


class FakeCloud:
    def __init__(self):
        self.patients = {}
        self.sessions = {}
        self.offline = False
        self.calls = []

    def add_patient(self, username, password, movements, full_name="Test Patient"):
        pid = str(uuid.uuid4())
        self.patients[pid] = {"id": pid, "full_name": full_name, "username": username,
                              "password_hash": hash_password(password), "must_change_password": True,
                              "password_changed_at": iso(now()), "movements": list(movements),
                              "buttons": {}}
        return pid

    def rpc(self, name, args):
        if self.offline:
            raise CloudError("cloud not reachable: offline")
        self.calls.append(name)
        return getattr(self, name)(**args)

    def device_pull(self):
        return {"server_time": iso(now()), "patients": [
            dict(p, movements=sorted(p["movements"])) for p in self.patients.values()]}

    def device_set_password(self, p_patient, p_hash, p_changed_at):
        p = self.patients.get(p_patient)
        t = min(datetime.fromisoformat(p_changed_at), now())
        if not p or datetime.fromisoformat(p["password_changed_at"]) >= t:
            return False
        p.update(password_hash=p_hash, must_change_password=False, password_changed_at=iso(t))
        return True

    def device_set_button(self, p_patient, p_movement, p_button, p_changed_at):
        p = self.patients.get(p_patient)
        if p is None:  # the real function hits the foreign key: HTTP 409
            raise CloudError("HTTP 409: violates foreign key constraint", 409)
        t = min(datetime.fromisoformat(p_changed_at), now())
        cur = p["buttons"].get(p_movement)
        if cur and datetime.fromisoformat(cur["updated_at"]) >= t:
            return False
        p["buttons"][p_movement] = {"button": p_button, "updated_at": iso(t)}
        return True

    def device_patient_sessions(self, p_patient):
        return [{"id": sid} for sid, x in self.sessions.items() if x["patient_id"] == p_patient]

    def device_upload_session(self, p_session):
        if p_session["patient_id"] not in self.patients:
            return "patient_gone"
        if p_session["id"] in self.sessions:   # the real function updates it (answers come later)
            self.sessions[p_session["id"]] = p_session
            return "updated"
        self.sessions[p_session["id"]] = p_session
        return "ok"


class CloudSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rec = SessionRecorder(os.path.join(self.tmp.name, "t.db"), watch_interval=0)
        self.db = self.rec.db
        self.cloud = FakeCloud()
        self.busy = None
        self.sync = CloudSync(lambda: self.db, self.cloud, busy_patient=lambda: self.busy)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_pull_creates_patient_who_can_sign_in(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise", "mouth_open"], "Dana Levi")
        self.assertTrue(self.sync.sync_once())
        p = self.db.get_patient(pid)
        self.assertEqual((p["full_name"], p["username"], p["source"], p["must_change_password"]),
                         ("Dana Levi", "dana", "cloud", 1))
        self.assertIsNotNone(self.db.authenticate_patient("DANA ", "First123"))
        self.assertIsNone(self.db.authenticate_patient("dana", "first123"))  # case-sensitive
        moves = self.db.get_patient_movements(pid)
        self.assertEqual(set(moves), {"right_elbow_raise", "mouth_open"})
        self.assertEqual(len(set(moves.values())), 2)  # each movement got its own button

    def test_default_buttons_are_pushed_once(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise", "mouth_open"])
        self.sync.sync_once()
        self.sync.sync_once()  # second round pushes the default buttons the Pi gave
        self.assertEqual(set(self.cloud.patients[pid]["buttons"]), {"right_elbow_raise", "mouth_open"})
        self.assertEqual(self.sync.pending(self.db), {"passwords": 0, "buttons": 0, "sessions": 0})
        before = self.cloud.calls.count("device_set_button")
        self.sync.sync_once()
        self.assertEqual(self.cloud.calls.count("device_set_button"), before)  # nothing re-sent

    def test_patient_new_password_goes_up(self):
        pid = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.db.set_own_password(pid, "MyOwnPass")
        self.assertTrue(self.sync.sync_once())
        self.assertFalse(self.cloud.patients[pid]["must_change_password"])
        self.assertIsNotNone(self.db.authenticate_patient("dana", "MyOwnPass"))
        self.assertEqual(self.db.get_patient(pid)["password_pending"], 0)

    def test_therapist_reset_beats_older_offline_change(self):
        pid = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.cloud.offline = True
        self.db.set_own_password(pid, "OfflinePass")
        self.db.execute("UPDATE patients SET password_changed_at = ? WHERE id = ?",
                        (iso(now() - timedelta(minutes=10)), pid))
        self.assertFalse(self.sync.sync_once())                  # offline: stays queued
        self.assertEqual(self.sync.pending(self.db)["passwords"], 1)
        self.cloud.offline = False
        p = self.cloud.patients[pid]                             # therapist resets meanwhile
        p.update(password_hash=hash_password("Reset999"), must_change_password=True,
                 password_changed_at=iso(now()))
        self.assertTrue(self.sync.sync_once())
        self.assertIsNotNone(self.db.authenticate_patient("dana", "Reset999"))
        self.assertIsNone(self.db.authenticate_patient("dana", "OfflinePass"))
        self.assertEqual(self.db.get_patient(pid)["must_change_password"], 1)

    def test_button_choice_newest_wins(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise", "mouth_open"])
        self.sync.sync_once()
        self.sync.sync_once()
        self.db.set_patient_buttons(pid, {"right_elbow_raise": "TRIANGLE", "mouth_open": "R1"})
        self.sync.sync_once()
        self.assertEqual(self.cloud.patients[pid]["buttons"]["mouth_open"]["button"], "R1")
        # a newer choice arrives from the cloud (e.g. made on another Pi)
        self.cloud.patients[pid]["buttons"]["mouth_open"] = {"button": "L1",
                                                             "updated_at": iso(now() + timedelta(seconds=5))}
        self.sync.sync_once()
        self.assertEqual(self.db.get_patient_movements(pid)["mouth_open"], "L1")

    def test_therapist_changes_movements(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise"])
        self.sync.sync_once()
        self.db.set_patient_buttons(pid, {"right_elbow_raise": "SQUARE"})
        self.sync.sync_once()
        self.cloud.patients[pid]["movements"] = ["right_elbow_raise", "left_elbow_raise"]
        self.sync.sync_once()
        moves = self.db.get_patient_movements(pid)
        self.assertEqual(moves["right_elbow_raise"], "SQUARE")   # patient's choice kept
        self.assertIn("left_elbow_raise", moves)
        self.assertNotEqual(moves["left_elbow_raise"], "SQUARE")

    def test_on_off_survives_cloud_changes_and_unused_movement_not_uploaded(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise", "mouth_open"])
        self.sync.sync_once()
        self.db.set_movement_enabled(pid, "mouth_open", False)
        self.cloud.patients[pid]["movements"].append("left_elbow_raise")   # therapist adds one
        self.sync.sync_once()
        self.assertEqual(self.db.get_movement_enabled(pid),
                         {"right_elbow_raise": True, "mouth_open": False, "left_elbow_raise": True})
        moves = self.db.get_patient_movements(pid)
        self.rec.start(pid, None, moves, {}, enabled=list(self.db.get_enabled_movements(pid)))
        self.rec.on_event(moves["right_elbow_raise"], "press")
        sid = self.rec.end(reason="patient_finished")["id"]
        self.sync.sync_once()
        counts = {c["movement"]: c["reps"] for c in self.cloud.sessions[sid]["counts"]}
        self.assertEqual(counts, {"right_elbow_raise": 1, "left_elbow_raise": 0})  # mouth_open left out

    def test_finished_session_is_uploaded_once_with_reps(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise", "mouth_open"])
        self.sync.sync_once()
        moves = self.db.get_patient_movements(pid)
        self.rec.start(pid, None, moves, {})
        b = moves["right_elbow_raise"]
        for _ in range(3):
            self.rec.on_event(b, "press")
            self.rec.on_event(b, "release")
        self.sync.sync_once()
        self.assertEqual(self.cloud.sessions, {})   # still running: not uploaded
        row = self.rec.end(reason="patient_finished")
        self.sync.sync_once()
        up = self.cloud.sessions[row["id"]]
        self.assertEqual({c["movement"]: c["reps"] for c in up["counts"]},
                         {"right_elbow_raise": 3, "mouth_open": 0})
        self.assertEqual(up["end_reason"], "patient_finished")
        n = self.cloud.calls.count("device_upload_session")
        self.sync.sync_once()
        self.assertEqual(self.cloud.calls.count("device_upload_session"), n)

    def test_answers_after_upload_are_sent_and_rom_goes_up(self):
        pid = self.cloud.add_patient("dana", "First123", ["right_elbow_raise"])
        self.sync.sync_once()
        b = self.db.get_patient_movements(pid)["right_elbow_raise"]
        self.rec.start(pid, None, {"right_elbow_raise": b}, {})
        for v in (90, 110):
            self.rec.on_event(b, "press")
            self.rec.on_event(b, "release", v)
        sid = self.rec.end(reason="patient_finished")["id"]
        self.sync.sync_once()
        up = self.cloud.sessions[sid]
        self.assertIsNone(up["effort"])
        c = up["counts"][0]
        self.assertEqual((c["rom_median"], c["rom_max"], c["rom_unit"]), (100, 110, "deg"))
        self.assertIn("moving_seconds", up)
        self.db.set_session_feedback(sid, 7, 0)           # the patient answers afterwards
        self.sync.sync_once()
        self.assertEqual((self.cloud.sessions[sid]["effort"], self.cloud.sessions[sid]["pain"]), (7, 0))
        self.assertEqual(self.sync.pending(self.db)["sessions"], 0)

    def test_offline_session_uploads_later(self):
        pid = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.cloud.offline = True
        self.rec.start(pid, None, self.db.get_patient_movements(pid), {})
        self.rec.on_event(self.db.get_patient_movements(pid)["mouth_open"], "press")
        sid = self.rec.end(reason="patient_finished")["id"]
        self.assertFalse(self.sync.sync_once())
        self.assertEqual(self.sync.status["online"], False)
        self.assertEqual(self.sync.pending(self.db)["sessions"], 1)
        self.cloud.offline = False
        self.assertTrue(self.sync.sync_once())
        self.assertIn(sid, self.cloud.sessions)

    def test_session_deleted_in_cloud_is_pruned_here(self):
        pid = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        moves = self.db.get_patient_movements(pid)
        ids = []
        for _ in range(2):
            self.rec.start(pid, None, moves, {})
            ids.append(self.rec.end(reason="patient_finished")["id"])
        self.sync.sync_once()
        self.cloud.offline = True                       # a third one is not uploaded yet
        self.rec.start(pid, None, moves, {})
        waiting = self.rec.end(reason="patient_finished")["id"]
        self.cloud.offline = False
        del self.cloud.sessions[ids[0]]                 # therapist deletes the first one
        self.assertEqual(self.sync.prune_deleted_sessions(self.db, pid), 1)
        left = {r["id"] for r in self.db.list_sessions(pid)}
        self.assertEqual(left, {ids[1], waiting})       # not-yet-uploaded one is kept

    def test_deleted_patient_is_deleted_here_but_not_mid_session(self):
        pid = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.rec.start(pid, None, self.db.get_patient_movements(pid), {})
        self.busy = pid
        del self.cloud.patients[pid]
        self.sync.sync_once()
        self.assertIsNotNone(self.db.get_patient(pid))           # session running: kept for now
        self.rec.end(reason="patient_finished")
        self.busy = None
        self.sync.sync_once()                                    # upload -> patient_gone, then delete
        self.assertIsNone(self.db.get_patient(pid))
        self.assertEqual(self.db.query("SELECT * FROM sessions WHERE patient_id = ?", (pid,)), [])

    def test_username_moves_between_patients(self):
        a = self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.cloud.patients[a]["username"] = "dana.old"
        b = self.cloud.add_patient("dana", "Second123", ["mouth_open"])
        # make sure the new patient is processed first in the pull (sorted by username)
        self.assertTrue(self.sync.sync_once())
        self.assertEqual(self.db.get_patient(a)["username"], "dana.old")
        self.assertEqual(self.db.get_patient(b)["username"], "dana")
        self.assertEqual(self.db.authenticate_patient("dana", "Second123")["id"], b)

    def test_local_patients_are_left_alone(self):
        legacy = self.db.create_patient(None)
        self.cloud.add_patient("dana", "First123", ["mouth_open"])
        self.sync.sync_once()
        self.assertIsNotNone(self.db.get_patient(legacy["id"]))
        self.assertIsNotNone(self.db.authenticate_patient(legacy["patient_key"], legacy["password"].lower()))

    def test_disabled_without_client(self):
        s = CloudSync(lambda: self.db, None)
        self.assertFalse(s.sync_once())
        self.assertFalse(s.status["enabled"])

    def test_config_file_round_trip_and_private(self):
        path = os.path.join(self.tmp.name, "cloud.json")
        self.assertIsNone(load_config(path))
        save_config({"url": "https://x.supabase.co", "key": "k", "device_email": "e",
                     "device_password": "p"}, path)
        self.assertEqual(load_config(path)["url"], "https://x.supabase.co")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        save_config({"url": "https://x.supabase.co", "key": "", "device_email": "e",
                     "device_password": "p"}, path)
        self.assertIsNone(load_config(path))  # incomplete config = sync off


if __name__ == "__main__":
    unittest.main()
