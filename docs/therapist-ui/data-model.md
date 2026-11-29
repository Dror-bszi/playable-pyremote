# Therapist UI – data model (draft)

Status: draft for review (Yonatan), 2026-11-29. Mission: `therapist-ui`.

## 1. Principles
- **Local first.** Every write goes to SQLite on the Pi (`data/playable.db`, git-ignored). A sync worker uploads to the outside cloud service when online. A network drop never loses data.
- **IDs that work offline and in the cloud.** Every row has a UUID primary key made on the Pi, so rows never collide when uploaded.
- **Append, don't overwrite.** Events are only ever inserted. Edits (notes, patient settings) bump `updated_at` so sync knows what changed.
- **No personal details.** Patients are stored only by the key we give them (e.g. `P01`). No names, no national IDs.
- **Thresholds stay in `mappings.json`.** A patient's movements and thresholds are stored with the patient. When a session starts, they are written to `config/mappings.json`, which the vision sensor already reloads every 3 s. Nothing changes in the detection code.
- **Rep = one press sent to the PS5**, counted per movement. Reps are not stored separately; they are the `press` rows in `events`.

## 2. Tables

### `therapists`
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| username | TEXT | unique, used to sign in |
| display_name | TEXT | shown in the UI and on reports |
| password_hash | TEXT | hashed with PBKDF2-SHA256 (Python standard library, random salt). Never plain text |
| is_admin | INTEGER (0/1) | admin can add therapists |
| created_at, updated_at | TEXT (ISO 8601 UTC) | |
| synced_at | TEXT / NULL | NULL = not uploaded yet |

### `patients`
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| patient_key | TEXT | unique, e.g. `P01`. Created by the system; the therapist enters it to open the patient |
| created_by | TEXT | FK → therapists.id |
| active | INTEGER (0/1) | hide instead of delete (open question: delete allowed?) |
| created_at, updated_at, synced_at | TEXT | |

### `patient_movements` – the patient's setup (usually two movements)
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| patient_id | TEXT | FK → patients.id |
| movement | TEXT | one of the 7 gesture names, e.g. `right_elbow_raise` |
| button | TEXT | PS5 button, e.g. `CIRCLE` |
| active | INTEGER (0/1) | |
| created_at, updated_at, synced_at | TEXT | |

### `patient_thresholds` – the patient's threshold values
| Field | Type | Notes |
|---|---|---|
| patient_id | TEXT | PK, FK → patients.id |
| delta_threshold, raise_minimum, shrug_minimum, mouth_open_minimum | REAL | same names and scales as `mappings.json` (they are global, not per movement, in the current code) |
| updated_by | TEXT | FK → therapists.id |
| updated_at, synced_at | TEXT | |

### `setup_timings` – for the "≤ 3 min per movement" target
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| patient_id, therapist_id | TEXT | FKs |
| movement | TEXT | |
| started_at, finished_at | TEXT | duration = finished − started |
| synced_at | TEXT | |

### `sessions`
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| patient_id, therapist_id | TEXT | FKs; who ran it |
| started_at, ended_at | TEXT | `ended_at` NULL while running |
| paused_seconds | REAL | total time paused |
| planned_minutes | REAL | session length, 20 by default; the session ends by itself when this much active (not paused) time is used |
| game | TEXT / NULL | optional |
| goal_json | TEXT / NULL | optional goal per movement, e.g. `{"right_elbow_raise": 20}` |
| settings_json | TEXT | snapshot of the movements, buttons and thresholds used, so old reports stay correct after settings change |
| notes | TEXT / NULL | therapist notes |
| end_reason | TEXT | `time_up` / `patient_finished` / `therapist_ended` / `crash` (a session left open after a restart is closed as `crash` on next start) |
| created_at, updated_at, synced_at | TEXT | |

### `events` – the agreed format with Ido, one row per event sent to the PS5
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| time | TEXT | ISO 8601 UTC with ms |
| session_id | TEXT | FK → sessions.id |
| patient_id | TEXT | FK → patients.id (kept for simple exports) |
| movement | TEXT | gesture name |
| event | TEXT | `press` / `release` |
| value | REAL / NULL | empty until per-frame values exist |
| threshold | REAL / NULL | threshold in force for this movement |
| synced_at | TEXT | |

Only gesture events are logged here (written at the same place where Ido logs `vision_write`). Presses from the physical DualSense are **not** counted (open question 1).

The vision sensor works per **button**, not per movement (Ido's debounce combines movements mapped to the same button). The recorder finds the movement from the session's settings snapshot (button → movement). Rule: **each movement of a patient gets its own button**, enforced on the setup screen; if a button still has two movements, the event is stored with both names joined by `+`.

### `sus_responses`
| Field | Type | Notes |
|---|---|---|
| id | TEXT (UUID) | PK |
| therapist_id | TEXT | FK; who answered |
| answers_json | TEXT | the 10 answers, 1–5 |
| score | REAL | SUS score 0–100, computed |
| created_at, synced_at | TEXT | |

## 3. Derived numbers (computed, not stored)
| Number | How |
|---|---|
| Reps per movement in a session | count of `press` rows per `movement` |
| Hold time per rep | `release.time − press.time` for the same movement |
| Reps per minute | reps / (session length − paused time) |
| Progress across sessions | reps per movement per session, by date |
| Goal reached | reps vs `goal_json` |
| Setup time per movement | `finished_at − started_at` in `setup_timings` |

Summary numbers (option A, timing only, `core/session_summary.py`): reps, hold time (press → release), short reps (held < 0.25 s), steady % (not short), reps/min over active time, reps per minute of the session, change vs the previous session, goal reached. "How far" the movement went is not measured yet.

## 4. How events get in
```
vision_sensor.process_gesture_events()  --press/release-->  session_recorder.record(movement, event, threshold)
                                                              |  (no active session -> ignored)
web/server.py  --start / pause / end-->  session_recorder      v
                                                         SQLite (data/playable.db)
                                                              |
                                              sync worker (background thread) --> outside cloud service
```
- `core/session_recorder.py` (new) holds the active session in memory and writes to SQLite. It is the only new call inside `vision_sensor.py`: one line next to Ido's `LATENCY_LOG.event(...)`.
- All components already run as threads in one process (`main.py`), so no new IPC is needed.
- While paused, events are still sent to the PS5 but not recorded (open question 3).

## 5. Sync to the cloud
- A background thread every ~30 s: select rows with `synced_at IS NULL` (or `updated_at > synced_at`), upload them, then set `synced_at`.
- Upload code sits behind one small interface (`upload(table, rows)`), so the cloud service can be swapped if Soroka asks.
- Service choice (to decide): Supabase (Postgres) is the closest match to these tables.
- Only the Pi writes; the cloud is a copy for backup and for viewing reports elsewhere (phase 1).

## 6. Size
About 2 events per rep at ~150 bytes each. A busy 20-min session (300 reps) ≈ 90 KB. 1,000 sessions ≈ 90 MB. Fine for the SD card even without cleanup.

## 7. Open questions
1. Should presses on the physical DualSense also count as reps, or only gestures? (Draft: only gestures.)
2. Do we need per-movement thresholds? The current code has one global `raise_minimum` for both elbows, etc. (Draft: keep global, as today.)
3. While a session is paused, should gestures still reach the PS5? (Draft: yes, just not counted.)
4. Can a therapist delete a patient or a session? (Draft: hide only, `active = 0`.)
5. Which cloud service? (Draft: Supabase.)
6. Who creates therapist accounts? (Draft: an admin therapist, from the dashboard.)
