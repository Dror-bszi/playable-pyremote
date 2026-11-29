# Mission: Therapist UI – patients, sessions, calibration and reports

| Field | Value |
|---|---|
| Mission id | `therapist-ui` |
| Owner | Yonatan (backup: Ido) |
| Code branch | `therapist-ui` (created by Yonatan; the team convention is `feature/<id>`) |
| Report sections | 4.4 calibration, 4.6 game profiles, 4.7 dashboard · Table I O4. Targets served: calibration ≤ 3 min per movement; 20-min session without failure; SUS ≥ 65 |
| State | 🔄 in progress |
| Last update | 2026-11-29 19:20 by Yonatan (Claude session) |
| Last code commit | `b353a62` on `therapist-ui` (pushed): patient chooses buttons (Ido). Before it: `506dce8` hook fix, `6a14bc3` merge of `main`, `c396d14` mission work |

## 1. Goal and definition of done
- Goal: turn the existing Flask dashboard into a tool physiotherapists use in a real session. They sign in, open a patient with the patient's key, set the patient's movements and thresholds, run a session with live repetition counts, and see a session summary and progress across sessions. Data is saved on the Pi and synced to an outside cloud service.
- Done when:
  - Therapist sign-in works for several therapists, and each session records who ran it.
  - A therapist can create a patient (the system gives the patient an ID key) and open any patient by entering the key.
  - Setting up one movement for a patient takes ≤ 3 min (report target), timed by the system.
  - Every command sent to the PS5 is counted as a repetition of its movement, with a separate count per movement.
  - A 20-min session runs without failure, and no data is lost if the internet drops during it.
  - Session summary, progress charts and CSV export work.
  - SUS ≥ 65 with physiotherapists (report target).

## 2. Steps
| # | Step | State | Notes |
|---|---|---|---|
| 1 | Agree the session-event format with Ido | ✅ | Agreed 2026-11-29, format in §8 |
| 2 | Data model: therapists, patients, sessions, reps, notes (SQLite on the Pi) | ✅ | `core/storage.py`, `docs/therapist-ui/data-model.md` |
| 3 | Therapist sign-in added to the existing dashboard | ✅ | `web/auth.py`, templates `login.html`, `first_run.html`, `therapists.html`. First run creates the admin; admin adds therapists |
| 4 | Patients: create a patient (system assigns the ID key); open a patient by key | ✅ | `web/patients.py`, `patients.html`, `patient.html`. No list of all patients (open by key only). Changed 2026-11-29 (Ido, `b353a62`): the therapist ticks movements only; buttons are the patient's (step 4b) |
| 4b | Patient chooses the button per movement on `/play`, also mid-session; last choice remembered | ✅ | Ido, `b353a62`. 5 new tests (54 total) |
| 5 | Per-frame movement values (range of motion) | ⏸ not now | Ido doesn't know yet if he will add them. Build without them |
| 6 | Repetition counter: count every press sent to the PS5, per movement | ✅ | `core/session_recorder.py`, hooked into `core/vision_sensor.py` (4 places a button event is sent) |
| 7 | Live session screen (therapist): counter per movement, Start / Pause / End, optional goal | ✅ | `web/sessions.py`, `session_live.html`. Also: time left, reps/min, "no rep for 60 s" warning, notes saved automatically |
| 8 | Patient-facing view: big counter and progress | ✅ | `/play` (`play.html`), on a separate device. Big timer + counters + goal bar, "Finish session" (asks to confirm), short summary at the end |
| 9 | Movement setup per patient (with a timer): choose movements, set thresholds with the existing mechanism | ⬜ | Target ≤ 3 min per movement. Keep `mappings.json` as it is |
| 10 | Session summary + therapist notes | ✅ | `/sessions/<id>` (`session_summary.html`, `core/session_summary.py`): reps, steady %, short reps, avg hold, reps/min, reps per minute chart, vs last session, goal, notes |
| 11 | Progress across sessions: reps per session, per movement | ⬜ | How to present it to physiotherapists is open (§7) |
| 12 | Cloud sync: local first, upload to an outside cloud service when online, retry after drops | ⬜ | Outside cloud for now; change it if Soroka asks |
| 13 | CSV export | 🔄 | Per session: `/sessions/<id>.csv` (all events). All-sessions export still to do |
| 14 | Demo mode (no camera / PS5) on Yonatan's Windows PC, replaying a recorded run | ⬜ | Ido is recording a run for this now. CLAUDE.md mentions a demo mode, but it does not exist in the code yet |
| 15 | SUS questionnaire form | ⬜ | Rep-count accuracy is checked in Ido's lab tests, not here |
| 16 | Pilot test with physiotherapists | ⬜ | |

## 3. Current state
- Works now: the existing PoC dashboard (`web/server.py`, `web/templates/dashboard.html`, `web/static/js/dashboard.js`). It covers PSN sign-in, Bluetooth, WiFi, gesture mappings and thresholds, and the video feed. It has no therapist sign-in, no patients, and no saved session data.
- Works now: therapist sign-in on the dashboard (first-run admin account, sign-in/out, admin adds therapists, 12 h sign-in, 1-min lock after 5 wrong passwords). WiFi setup page and captive portal stay open without sign-in.
- Works now: Patients page: create a patient (key shown once in a green box), open any patient by key, choose the patient's movements and buttons (same button twice is refused).
- Works now: full session flow: patient page → Start session (20 min default, optional goal per movement) → therapist live screen + patient screen `/play` → ends by time, by the patient (Finish) or by the therapist → summary for the therapist and a short one for the patient. 49 tests.
- Half done: progress across sessions (step 11) is only a table of sessions with total reps; no chart yet.
- Known bugs: none from this mission yet.
- Data saved today: only `run.log` (rewritten each time the system starts) and Ido's optional latency logs (`~/playable/latency_logs/`, kept out of git).

## 4. Work not in git
- ~~Hook fix in `core/vision_sensor.py`~~: committed and pushed as `506dce8`.
- A recorded run from Ido for demo mode is coming; record where it is saved when it arrives.

## 5. Next step
Run the checking guide §9 on the Pi (needs Yonatan to commit + push first), especially §9.11 with real movements. Then step 11: progress chart on the patient page (reps per session per movement) from `db.list_sessions` + `db.session_rep_counts`.

## 6. Decisions
| Date | Decision | Why |
|---|---|---|
| 2026-11-29 | ~~One rep = the movement passes the threshold, then returns near rest~~ replaced by the next line | |
| 2026-11-29 | One rep = one command sent to the PS5. Counted separately per movement | Yonatan + Ido: count what actually reached the game; no extra logic inside the movement detection |
| 2026-11-29 | We only read the final events (after all thresholds and debounce). Debounce internals are Ido's | Our counting doesn't depend on how debounce works, only on the event format |
| 2026-11-29 | Don't change how movements are detected (`arm_forward`, `shoulder_shrug`) or how thresholds are stored (`mappings.json`) | Not needed for counting; stays as it is |
| 2026-11-29 | No range-of-motion values for now; no out-of-view warning for now | Ido doesn't know yet if he will add per-frame values; out of view isn't relevant now |
| 2026-11-29 | No fixed rep target per session; the therapist can set an optional goal | Soroka: the number depends on many factors |
| 2026-11-29 | Several therapists, each with their own sign-in, added to the existing dashboard | Needed to record who ran each session |
| 2026-11-29 | Patient access: any signed-in therapist can open any patient by entering the patient's key. The key is the ID we give the patient, not a national ID | Agreed by Yonatan. No names stored on the Pi |
| 2026-11-29 | Storage: SQLite on the Pi first, then synced to an outside cloud service. The Pi is always online | No data lost on network drops; SD-card size and failure stop mattering |
| 2026-11-29 | Outside cloud from the start; switch to a Soroka-approved server only if Soroka asks | Don't block on Soroka. Keep the upload code behind one small interface so the target can be swapped |
| 2026-11-29 | Save sessions, reps and notes; no video | Reps and summaries are ~20–50 KB per session; video would be ~150–300 MB |
| 2026-11-29 | Patient key is unique and never changes; patients are never deleted (hidden instead), so a key is never reused | Yonatan. Enforced in the database (UNIQUE + triggers) and tested |
| 2026-11-29 | Only body movements are counted, never DualSense buttons or the touchpad | Yonatan. The recorder is called only from `core/vision_sensor.py`; a test fails if anything else calls it |
| 2026-11-29 | Every page and API needs a signed-in therapist, except WiFi setup (`/setup`, `/api/network/*`), captive-portal probes and static files | WiFi setup must work from the hotspot before anyone can sign in |
| 2026-11-29 | Sessions are 20 min by default (therapist can change it, 1–120); the session ends by itself when the active time is used up. Pause time doesn't count | Yonatan |
| 2026-11-29 | Two separate screens: therapist on their own computer (`/session`), patient on another device (`/play`) with only the timer, counters and a "Finish session" button | Yonatan: the therapist doesn't need the game UI, and may use a different computer |
| 2026-11-29 | Summary uses option A (timing only): reps, steady % (held ≥ 0.25 s), hold time, pace, per-minute chart, vs last session. "How far" the movement went comes later if Ido agrees | Yonatan: see it working first |
| 2026-11-29 | The patient device must be signed in by a therapist once (12 h) before opening `/play` | Keeps all data behind sign-in |
| 2026-11-29 | Starting a session writes the patient's movements to `config/mappings.json`; the old mappings are not restored after the session | Yonatan: OK |
| 2026-11-29 | English UI | Yonatan |
| 2026-11-29 | Each student merges into `main` when their mission is finished | Team rule (Yonatan + Ido) |
| 2026-11-29 | **The therapist chooses only the movements; the patient chooses which button each movement presses.** The patient can change it mid-session; the system remembers the patient's last choice; not per game. Replaces "movements + buttons per patient set by the therapist" (step 4) | Ido: the therapist decides what to practise, the patient decides how it plays in the game |

## 7. Open questions and blockers
- [ ] How should the data be presented to physiotherapists (session summary, progress)? (Yonatan, with Soroka input)
- [ ] Does Soroka require a different storage location than the outside cloud we start with? Not blocking. (Yonatan → Soroka / ethics committee)
- [ ] What does the ethics committee require for storage, encryption, how long data is kept and who can see it? (Yonatan → Soroka)
- [ ] Which game(s) will the pilot use? (Yonatan → Soroka)
- [ ] What do physiotherapists record today, so the reports match it? (Yonatan → Soroka)
- [ ] Which screen is used in the clinic (tablet, laptop, TV), and is there a second screen for the patient? (Yonatan → Soroka)
- [ ] Should a therapist be able to delete a patient or a session? (Yonatan)
- [ ] Add "how far" the movement went (movement size with each press) – small change in `core/gestures.py`; ask Ido (Yonatan + Ido)

## 8. Interfaces with other missions
- **`latency-reduction` (Ido):**
  - Agreed event format, one row per event sent to the PS5:
    `time, session_id, patient_id, movement, event (press|release), value, threshold`
    (`value` stays empty until per-frame values exist.)
  - `mouth_open_minimum` now means lip gap / face height, threshold 0.10 (it was 0.02). It is only on `feature/latency-reduction` until Ido merges into `main` at the end of his mission. The movement setup screen must use the new scale after that.
  - `core/latency.py` is an opt-in CSV logger that can serve as a model for session logging.
  - Ido is recording a run (`frames.csv`, `events.csv`) for the demo mode.
- Merging: each mission merges into `main` when it is finished; after Ido's merge, `main` is brought into `therapist-ui` (a git step for Yonatan).

## 9. How to run and test

> Written for whoever checks the work (e.g. Ido on the Pi). Tick each box and write problems under §7 or in the Session log.
> Steps 1–4, 7, 8, 10 are done; this guide covers them. Later steps add their own checks here.

### 9.0 Get the code
Branch `therapist-ui` (includes Ido's latency work from `main`, merged 2026-11-29). On the Pi (`ssh drorb@playable-c0e1.local`, `cd ~/playable`), which is on `main`:
```bash
git status                                     # must be clean except live config
cp config/mappings.json /tmp/mappings.json.bak # live config, keep it
cp config/ps5_config.json /tmp/ps5_config.json.bak
git fetch origin
git checkout therapist-ui && git pull --ff-only
git log --oneline -3                           # top commit = the hook fix after 6a14bc3
grep -c SESSION_RECORDER core/vision_sensor.py # must print 4 (import + 3 calls)
cp /tmp/mappings.json.bak config/mappings.json
cp /tmp/ps5_config.json.bak config/ps5_config.json
```
To go back afterwards: `git checkout main` (restore the config backups the same way).
Note: the first time the dashboard opens it asks to create the first therapist account (§9.3).

### 9.1 Automated tests (~10 s)
```bash
cd ~/playable && source venv/bin/activate
python3 -m unittest discover -s tests -v
```
- [ ] Result: `Ran 49 tests ... OK` with **no** "skipped" (the 10 sign-in tests are skipped only when Flask is missing).

### 9.2 Start the system
```bash
sudo systemctl restart playable
sudo journalctl -u playable -n 30      # no Python errors
ls ~/playable/data                     # after opening the dashboard: playable.db, secret_key
```
Open `http://playable-c0e1.local:5000` on a laptop or phone.

### 9.3 First run (only works while there are no accounts)
- [ ] The dashboard address opens **"Create the first account"**, not the dashboard.
- [ ] Password `abc` → error "at least 8 characters". Two different passwords → error "don't match". Nothing is created.
- [ ] Valid username + name + password (8+) → you land on the dashboard; the header shows **"Signed in as <name>"**, a **Therapists** link and **Sign out**.
- [ ] Open `/first-run` again → it sends you to the sign-in page (cannot create a second "first" admin).

### 9.4 Sign in / sign out
- [ ] **Sign out** → sign-in page.
- [ ] Wrong password → "Wrong username or password."
- [ ] 5 wrong passwords in a row, then the right one → "Too many failed attempts". After 1 minute the right password works.
- [ ] Username is not case-sensitive (`Dana` = `dana`).
- [ ] `sudo systemctl restart playable`, reload the page → still signed in.

### 9.5 Therapist accounts (admin)
- [ ] **Therapists** page lists the admin.
- [ ] Add a therapist (not admin) → "Account '…' created" and it appears in the list. Same username again → "That username is taken."
- [ ] Sign in as the new therapist → no **Therapists** link; opening `/therapists` by hand → **403 Forbidden**.

### 9.6 What is protected and what stays open
Use a private/incognito window (signed out):
- [ ] `/` → sign-in page.
- [ ] `/api/status` → `{"error": "sign-in required", "login": "/login"}` (401).
- [ ] `/video_feed` → 401 (no camera image without sign-in).
- [ ] `/setup` (WiFi setup) → opens **without** sign-in.
- [ ] Signed in, delete the site's cookie in the browser → within a few seconds the dashboard jumps to the sign-in page (status polling gets 401).

### 9.7 The old dashboard still works (signed in)
- [ ] Status panel updates, video feed shows, mappings and thresholds load and save, Bluetooth scan / paired list, PS5 connect / disconnect, QR code, Restart System.
- [ ] Play for 2 minutes with gestures → buttons reach the PS5 as before (the recorder does nothing until a session is started from the UI, which comes in step 7).

### 9.8 Data on disk
```bash
cd ~/playable && sqlite3 data/playable.db "SELECT username, display_name, is_admin FROM therapists;"
sqlite3 data/playable.db "SELECT password_hash FROM therapists LIMIT 1;"   # starts with pbkdf2_sha256$, no plain password
git status --short data/                                                       # nothing listed (data/ is git-ignored)
```
(`sudo apt install sqlite3` if the command is missing.)
- [ ] All three as described.

### 9.9 Patient key rules (database level)
```bash
cd ~/playable && venv/bin/python3 - <<'PY'
from core.storage import Database
db = Database("/tmp/keytest.db")
a, b = db.create_patient(None), db.create_patient(None)
print(a["patient_key"], b["patient_key"])            # P01 P02
for sql in ("UPDATE patients SET patient_key='P99' WHERE id=?", "DELETE FROM patients WHERE id=?"):
    try: db.execute(sql, (a["id"],)); print("NOT BLOCKED:", sql)
    except Exception as e: print("blocked:", e)
db.hide_patient(b["id"]); print(db.create_patient(None)["patient_key"])  # P03 (P02 never reused)
PY
rm /tmp/keytest.db*
```
- [ ] Output: `P01 P02`, two lines starting with `blocked:`, then `P03`.

### 9.10 Patients page (signed in)
- [ ] Dashboard header has a **Patients** link → page with "Open a patient" and "+ Create new patient".
- [ ] **+ Create new patient** → patient page for **P01** with a green box "New patient created. Key: P01". Reload → the green box is gone (shown once).
- [ ] Create two more → P02, P03. The Patients page does **not** list them (patients are opened by key only).
- [ ] Open patient: type `p02` (small letters, spaces around) → opens P02. Type `P99` → "No patient with key 'P99'".
- [ ] Sign in as the non-admin therapist → can open P01 too (any therapist can open any patient with the key).
- [ ] On P01 choose Right elbow raise = CIRCLE, Mouth open = CROSS → **Save movements** → "Movements saved"; reload → still selected.
- [ ] Choose CIRCLE for two movements → red "Each movement needs its own button." and nothing changes in the database.
- [ ] All movements "— not used —" → "Choose at least one movement."
- [ ] Database check:
  ```bash
  sqlite3 data/playable.db "SELECT p.patient_key, m.movement, m.button FROM patient_movements m JOIN patients p ON p.id = m.patient_id WHERE m.active = 1;"
  ```
  → `P01|right_elbow_raise|CIRCLE` and `P01|mouth_open|CROSS`.
- [ ] Saving the patient's movements does **not** change `config/mappings.json` (that happens only when a session starts).

### 9.11 A full session with real movements (two devices)
Needs: PS5 connected from the dashboard, the patient in front of the camera, a laptop for the therapist and a second device (tablet/phone/laptop) for the patient.
1. Therapist laptop: open patient **P01** (movements: Right elbow raise = CIRCLE, Mouth open = CROSS). Under "Start a session" leave **20** minutes, set a goal of **10** for Right elbow raise → **▶ Start session**.
   - [ ] The live screen opens: "Time left" counts down from 20:00, both movements listed with 0 reps, goal "0 / 10".
   - [ ] `cat config/mappings.json` on the Pi → mappings are exactly the patient's two movements (CIRCLE, CROSS).
2. Patient device: sign in with a therapist account, then open `http://playable-c0e1.local:5000/play`.
   - [ ] Big timer (same time as the therapist screen ±1 s), one big card per movement, green goal bar on Right elbow raise.
3. Patient does 5 right elbow raises, then 3 mouth opens (each clearly held about 1 s).
   - [ ] Both screens count 5 and 3 within ~1 s of each movement. The game gets CIRCLE / CROSS as before.
   - [ ] Press buttons on the **DualSense** (CIRCLE, CROSS): the game reacts, but the counts do **not** change.
4. Therapist: **Pause** → orange "Paused" banner; patient screen shows "Short break"; timer stops. Do 2 elbow raises → the game still gets them, the count does **not** change. **Resume** → timer continues.
5. Wait about 60 s without moving → red "No rep for 60 s" warning on the therapist screen. Move once → it disappears.
6. Type a note in the therapist's notes box; wait 2 s.
7. Patient device: **Finish session** → "Finish the session now?" → **No** → still running. **Finish session** → **Yes, finish**.
   - [ ] Patient screen: "Well done!", total movements and time, one card per movement with reps, steady %, average hold.
   - [ ] Therapist screen jumps to the **Session summary** by itself: "Patient finished early", reps 5 / 3, steady and hold numbers, "Reps per minute" bars, the note you typed.
8. Summary page: edit the notes → **Save notes** → "Notes saved." **Download events (CSV)** → file opens; one row per press/release, first column `P01`.
9. Patient page P01 → "Sessions" table shows the session (date, total reps 8, "Patient finished", link to the summary).
10. Start a second session with length **1** minute; do a few movements and wait.
    - [ ] After 1 minute (+ any paused time) the session ends by itself: summary shows "Time was up"; the patient screen shows the summary with "+N vs last time" if there were more reps than in the first session.
11. Start a session, then `sudo systemctl restart playable` in the middle.
    - [ ] After the restart the session is closed as "Restarted" in the patient's Sessions table; a new session can be started.

### 9.12 Reporting
Write what failed (step number + what you saw) under §7, and one line in §10 Session log: date, who checked, result, commit checked.

## 10. Session log
| Date | Who | What was done | Commit |
|---|---|---|---|
| 2026-11-29 | Yonatan + Claude | Planning: reviewed Ido's branch; agreed event format and rep definition with Ido; decided access by patient key, storage (Pi then outside cloud), English UI | `859d89f` (no code yet) |
| 2026-11-29 | Yonatan + Claude | Branch updated with Ido's work (Yonatan). Added SQLite storage, session recorder (reps per movement), vision hook, tests | not committed |
| 2026-11-29 | Yonatan + Claude | Patient key locked (unique, never changes, never reused); test that only movements are counted; therapist sign-in (step 3) | not committed |
| 2026-11-29 | Yonatan + Claude | Patients page (step 4); detailed checking guide in §9 for Ido | not committed |
| 2026-11-29 | Yonatan | Committed `c396d14`; merged `main` (Ido's latency work) → `6a14bc3` | `6a14bc3` |
| 2026-11-29 | Claude | Merge dropped the recorder hook in `core/vision_sensor.py`; restored in `_emit()` + release loops, 49 tests pass on the merged code | hook fix (not committed yet) |
| 2026-11-29 | Yonatan + Claude | Sessions: 20-min default with auto end, therapist live screen, patient screen `/play` with Finish, summaries (option A), per-session CSV (steps 7, 8, 10, part of 13). 49 tests | not committed |
| 2026-11-29 | Ido + Claude | Checking guide on the Pi: 9.0 ✅, 9.1 ✅ (49 tests), 9.2 ✅, 9.6 partly ✅, 9.8 ✅, 9.9 ✅; UI steps in progress by Ido. Then built "patient chooses the buttons" (§6 decision): therapist ticks movements; `/play` button choice per movement with swap, mid-session; `/api/session/buttons`; recorder `set_buttons()` closes a held press and keeps `button_changes`; last choice remembered. 54 tests pass on the Pi; Ido tried it in the browser: works | `b353a62` |
