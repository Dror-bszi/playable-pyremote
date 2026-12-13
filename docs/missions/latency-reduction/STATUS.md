# Mission: Latency measurement and reduction

| Field | Value |
|---|---|
| Mission id | `latency-reduction` |
| Owner | Ido (backup: Yonatan) |
| Code branch | `feature/latency-reduction` |
| Report sections | O2 (p95 latency t0→t4 < 150 ms), O3 (release ≤ 200 ms on tracking loss), Table II processing rate (≥ 25 fps); 4.2 model choice, 4.5 state machine, 4.8 latency model; tests 3, 4, 7 |
| State | 🔄 in progress: cooler installed, re-measured (press 88 ms median / 105 ms p95, 26.7 FPS) |
| Last update | 2026-12-13 12:05 by Ido (Claude session) |
| Last code commit | `1f6e445` on `feature/latency-reduction` (pushed: yes), merged into `main` as `7a9ef76` |

## 1. Goal and definition of done
- Goal: measure where the time goes from movement to PS5 input on the Pi, and cut it with measured changes.
- Done when:
  - per-stage latency is measured on a **non-throttled** Pi (cooler installed) and the numbers are in the report
  - **p95 latency t0→t4 < 150 ms** (report O2). Our software measurement starts at the first detected frame, not t0, so t0→t4 is
    higher by about half a frame on average: keep software p95 well under 150 ms (currently 138 ms, throttled)
  - **≥ 25 processed fps** with a person in view (report Table II; currently ~20, throttled)
  - **release ≤ 200 ms after tracking loss**, 0 inputs during loss (report O3; currently 150 ms)
  - no flicker / false activations: **≤ 0.1 per minute** (report O1)

## 2. Steps
| # | Step | State | Notes |
|---|---|---|---|
| 1 | Per-stage latency instrumentation + analyzer | ✅ | `core/latency.py`, `debugging_utils/analyze_latency.py` |
| 2 | Baseline measurement (Holistic) | ✅ | 375 ms software total, 8.9 FPS (throttled Pi) |
| 3 | Stop duplicate inference in the dashboard feed | ✅ dropped | Not real: only runs before the first frame. Feed costs ~9 ms |
| 4 | Pose-lite + on-demand FaceMesh instead of Holistic | ✅ | 375 → 176 ms, 8.9 → 19.6 FPS |
| 5 | mouth_open distance-independent (lip gap / face height) | ✅ | Threshold 0.10, first guess |
| 6 | Continuous autofocus + lens position logging | ✅ | Real blur cause was a dirty lens |
| 7 | Install Active Cooler, re-measure on a non-throttled Pi | ✅ | 2026-12-13: 52–59 °C, 2.4 GHz, `throttled=0x0`. Press 116 → **88 ms** median, 138 → **105 ms** p95; 21 → **26.7 FPS** (run_20261213_114906) |
| 8 | Debounce rework: hysteresis + time-based confirm + min hold | ✅ | Press 177 → 116 ms; mouth flicker fixed; release on tracking loss |
| 9 | Tune mouth_open thresholds with data | ⬜ | 0.10 on / 0.06 off works for Ido; check with other people |
| 10 | 240 fps phone video for true end-to-end latency (incl. network, PS5, TV) | ⬜ | |
| 11 | Optional: capture thread + smaller ISP frame | ⬜ | Only if still needed after 7–8 |
| 12 | Merge into `main` | ✅ | Merged 2026-11-29 (`7a9ef76`) on Ido's explicit request. Later work continues on this branch and gets merged again |

## 3. Current state
- Works now: Pose-lite + FaceMesh, time-based debounce with hysteresis, release on tracking loss.
  **Press latency 88 ms median / 105 ms p95** (exposure of the first gesture frame → Remote Play send), **26.7 FPS**,
  inference 36 ms median. Release 224 ms median / 238 ms p95 (by design: 150 ms absence + min hold).
  Measured 2026-12-13 with the Active Cooler (52–59 °C, 2.4 GHz, not throttled), 56 presses (43 elbow, 13 mouth).
  Before the cooler (85 °C, 1.5 GHz): press 116 / 138 ms, 21 FPS.
- Half done: nothing.
- Known bugs (this mission):
  - Analyzer mixes press and release events in `event_*` rows. Split by action (done ad hoc on 2026-11-29, not in the script yet).
  - Analyzer edge case: one event showed debounce = 23 s (stale onset frame) in an older run.
- Known bugs (outside this mission, found 2026-11-29, not fixed):
  - ✅ Fixed on `fix/bt-pairing` (`b47eedb`, merged into `main` as `97db2b2`): Grab trusts the controller for ~60 s
    and untrusts it afterwards (a DualSense ignores Pi-initiated connects); Pair uses one bluetoothctl session with an agent
    (Bonded: yes, untrusted); the dashboard shows Connected only for the controller that is actually connected.
    Tested with `50:EE:32:19:FB:EC`. Not yet tested: pairing a controller through the dashboard Pair button; Grab after a Pi reboot.
  - Not fixed, Ido decided it is not needed: the scan still hides already-known devices.
  - **Dashboard BT scan ignores known devices:** `web/server.py` `_scan_worker` only parses `[NEW] Device` lines. A controller the
    Pi has seen before (e.g. after a failed pairing) shows as `[CHG]` and never appears. Workaround: `bluetoothctl remove <MAC>`, scan again.
    Proposed branch `fix/bt-scan`.
  - Decision 2026-11-29: anti-sniff is not needed for now (Ido). **Anti-sniff udev rule pinned to the old controller** (`/etc/udev/rules.d/99-dualsense-nosniff.rules`, `install.sh` `DUALSENSE_MAC`
    = `BC:C7:46:7D:51:0D`). The controller now in use is `14:3A:9A:8D:DD:D5`, so it does not get the fix (risk: lag or freeze over time).
  - ✅ Both controllers re-paired with a stored link key (`14:3A:9A:8D:DD:D5`, `50:EE:32:19:FB:EC`: Bonded yes, Trusted no).
  - **BUG (to handle later, Ido 2026-11-29): the PS5 cannot be turned on from the controller any more.** A DualSense remembers one
    host and its PS button wakes that host. Both controllers are now paired with the Pi (and untrusted, Grab-only), so PS does
    nothing for the PS5; Ido has to press the PS5's power button. The dashboard's "Connect to PS5" also fails if the PS5 is
    off or in rest mode (`Could not reach PS5` / `PS5 is not ready`): `web/server.py` connect only checks status, it never wakes.
    Fix options: (1) Connect sends a Remote Play wake-up first (pyremoteplay `RPDevice.wakeup()` in `pyremoteplay/device.py`, `wakeup()` in `ddp.py`) and waits for
    status 200; works only from **rest mode** with PS5 settings "Stay Connected to the Internet" + "Enable Turning On PS5 from
    Network" on, not from fully off. (2) Separate "Wake PS5" button. A fully-off PS5 still needs its power button.
  - `main.py` exits 0 on a fatal camera error, so systemd does not restart it. Broken pipe after a failed PS5 connect stops gesture output until restart.

## 4. Work not in git
- None on the Mac. All code is pushed (`1f6e445`).
- On the Pi (`~/playable`): live `config/mappings.json` (current mappings, `mouth_open_minimum` 0.10) and
  `config/ps5_config.json`, uncommitted on purpose (live config).
- On the Pi: latency runs in `~/playable/latency_logs/` (git-ignored): run_20261129_125237 (Holistic),
  run_20261129_135730 (Pose+FaceMesh), run_20261129_140700 (mouth test), run_20261129_141321 (sharp image),
  run_20261129_154053 (new debounce), **run_20261213_114906 (cooler, 2026-12-13)**. Logging is **ON** until the next reboot.
- Bluetooth on the Pi: old entries removed (incl. `BC:C7:46:7D:51:0D`). Paired, bonded, untrusted: `14:3A:9A:8D:DD:D5`, `50:EE:32:19:FB:EC`.
- The Pi is on **`therapist-ui` at `71c678c`** (contains all of `main`, incl. the latency code), no uncommitted code. Old local branches (`perf/*`, `feature/latency-reduction`) remain unused. Old local branches
  `perf/latency-instrumentation` and `perf/pose-plus-facemesh` are still on the Pi, unused, not deleted.

## 5. Next step
Cooler done (step 7). Press latency now meets the software target with margin (p95 105 ms), so step 11 (capture thread)
is **not needed**. Remaining: step 9 (mouth_open thresholds with other people), step 10 (240 fps phone video for true
end-to-end latency incl. network, PS5 and TV), fix the analyzer press/release split in the script, then close the mission.

## 6. Decisions
| Date | Decision | Why |
|---|---|---|
| 2026-11-29 | Measure before optimizing; one timestamp per stage on CLOCK_MONOTONIC, camera SensorTimestamp as start | Needed for the report and to know which fix helps |
| 2026-11-29 | Change the app directly and compare play-session logs, not a separate benchmark script | Ido's preference; real play data |
| 2026-11-29 | Pose-lite + FaceMesh (only when mouth_open is mapped) replaces Holistic as default; `PLAYABLE_VISION_MODEL=holistic` rolls back | 117 → 48 ms per frame |
| 2026-11-29 | mouth_open = lip gap / face height, threshold 0.10 | Raw gap shrank ~10× at play distance and never fired |
| 2026-11-29 | Continuous autofocus on | AF was never enabled |
| 2026-11-29 | Dashboard duplicate-inference fix dropped | Measured: not a per-frame cost |
| 2026-11-29 | Work tracked here (mission STATUS) instead of `docs/WORKLOG.md` | Team mission-sync rule; full log moved to §11 |
| 2026-11-29 | Keep feature branches; merge into `main` only when the mission is fully finished | Ido, after discussing branches vs main |
| 2026-11-29 | Debounce: press = 2 frames and ≥ 30 ms; release = absent ≥ 150 ms and held ≥ 150 ms; hysteresis OFF at 0.6 × threshold; no pose → release | Measured: press 177 → 116 ms, mouth flicker 91/266 → 9/135 short holds |
| 2026-11-29 | Merge `feature/latency-reduction` and `fix/bt-pairing` into `main` now | Ido's explicit request; both tested on the Pi, no overlapping files |
| 2026-11-29 | Controllers connect only via the dashboard Grab button (no automatic connection); no anti-sniff rule | Ido's choice |
| 2026-11-29 | Stay on Wi-Fi (no Ethernet), no TV Game Mode for now | Ido's choice; record the TV and its settings when measuring end-to-end |

## 7. Open questions and blockers
- [ ] ⛔ Pi overheats without a cooler (throttles to 1.5 GHz). Active Cooler arrives next week. Ido
- [ ] Were the face-lost stretches in the mouth test (14:07:22–56) while Ido was moving? Ido
- [ ] PS5 wake (bug in §3): add wake-up to "Connect to PS5"? Needs PS5 rest-mode network settings on. Ido
- [ ] Which game(s) will the pilot use? Some need a held button, others taps. Affects debounce tuning. Yonatan / Soroka
- [ ] Report latency endpoints: our "software total" is first-gesture-frame exposure → Remote Play send.
      Map it to the report's t0→t4 definition. Ido + Yonatan

## 8. Interfaces with other missions
- Gesture thresholds in `config/mappings.json`: `mouth_open_minimum` changed meaning (now a ratio of face height, 0.10).
  The dashboard API already accepts 0.10–1.0 (`web/server.py`). Any calibration UI must use the new scale.
- The debounce rework (step 8) changes how press/release events are produced. Relevant to session reports and
  repetition counting (Yonatan).
- Latency log format (`frames.csv`, `events.csv`, see `core/latency.py`) can feed lab-test reports.

## 9. How to run and test
```bash
# On the Pi (ssh drorb@playable-c0e1.local), logging on until the next reboot:
sudo systemctl set-environment PLAYABLE_LATENCY_LOG=/home/drorb/playable/latency_logs
sudo systemctl restart playable          # then reconnect the PS5 from the dashboard and play
# Analyze the latest run (optionally a time window):
cd ~/playable && venv/bin/python3 debugging_utils/analyze_latency.py latency_logs/$(ls -t latency_logs | head -1) [--from HH:MM:SS --to HH:MM:SS]
# Logging off:
sudo systemctl unset-environment PLAYABLE_LATENCY_LOG && sudo systemctl restart playable
# Roll back to Holistic:
sudo systemctl set-environment PLAYABLE_VISION_MODEL=holistic && sudo systemctl restart playable
# Temperature / throttling:
vcgencmd measure_temp; vcgencmd get_throttled; vcgencmd measure_clock arm
```

## 10. Session log
| Date | Who | What was done | Commit |
|---|---|---|---|
| 2026-12-13 12:05 | Ido + Claude | Active Cooler installed; re-measured: press 88 / 105 ms (median / p95), 26.7 FPS, not throttled | `71c678c` (no code change) |
| 2026-11-29 16:30 | Ido + Claude | BT fix (`fix/bt-pairing`): Grab-only connect, bonded pairing, per-MAC Connected; merged both branches into `main`; Pi on `main` | `97db2b2` |
| 2026-11-29 15:55 | Ido + Claude | Debounce rework + hysteresis + release on tracking loss; play-tested; BT pairing issue found (scan bug), controllers re-paired | `1f6e445` |
| 2026-11-29 15:30 | Ido + Claude | Pi switched to `feature/latency-reduction` from GitHub (live config kept). Still no cooler: 85.1 °C, throttled at 1.5 GHz after 8 min | `36dbdc4` |
| 2026-11-29 | Ido + Claude | Camera reseated; PS5 connect fixed (PS5 was on a Guest user); instrumentation; Holistic → Pose+FaceMesh (375 → 176 ms); mouth_open fix; autofocus; lens cleaned; overheating found, Pi shut down | `36dbdc4` |

## 11. Detailed log (moved from docs/WORKLOG.md)

### 2026-12-13

**19. Cooler installed, re-measured** (run_20261213_114906, ~12 min, Pi on `therapist-ui` @ `71c678c`, `pose_face`).
Thermals: 50–59 °C under load, fan ~2,000–2,100 RPM, 2.4 GHz, `get_throttled` = `0x0` (was 85 °C, 1.5 GHz).
Frames (19,080): **26.7 FPS** (was 21), inference 36.3 / 42.0 ms (median / p95), camera → Python 17.5 ms, pose found 97%,
face found 85% of FaceMesh frames. Events split by action (ad hoc script, analyzer still mixes them):
**press 88.4 / 104.6 ms** (median / p95, min 78, max 119, n = 56; elbow→CROSS 86 / 102, mouth→TRIANGLE 98 / 109),
debounce 42 / 45 ms; **release 224 / 238 ms** (debounce 167 / 179, by design). Pipe hop + Remote Play send < 2 ms.
Holds: elbow min 203 ms, median 371 ms (14 of 43 under 300 ms, all ≥ min hold); mouth min 310 ms. No flicker seen.
Other commands in the log (419 presses/releases) came from the physical controller `14:3A:9A:8D:DD:D5` (Grab worked;
`50:EE:32:19:FB:EC` did not connect within 60 s). Remote Play to PS5 192.168.1.8 as Roussoj123; ~10 "Version not accepted"
errors at connect, known and harmless. The game was played without a patient session (two failed patient sign-ins,
401), so nothing was recorded in `sessions`.

### 2026-11-29

**1. Camera not detected at boot → fixed (hardware).** Service crashed: `Failed to open camera 0: list index out of range`;
`rpicam-hello --list-cameras` → "No cameras available!". Boot config fine (`camera_auto_detect=1`), so it was the
ribbon cable. Reseated → IMX708 detected. Side bug: on that fatal error `main.py` exits 0, so systemd
(`Restart=on-failure`) does not restart it.

**2. PS5 Remote Play would not connect → PS5 was signed in as a Guest user.** Registration worked, but every session
init was rejected with `RP-Application-Reason` 0x80108B12 / 0x80108B13 / 0x80108B26 (undefined in pyremoteplay and
chiaki-ng). Ruled out: PSN account (Roussoj123 and Dror-z both failed), RP-Version (PS5 answers `1.0`), the Pi
(chiaki-ng 1.10.1 on the Mac failed with the same 0x80108b12). PS5 firmware 14.23.00 (2026-11-17) was not the cause.
After switching the PS5 to the real account: `Remote Play session READY (PS5: 192.168.1.8, user: Roussoj123)`.
**Lesson:** for 0x80108Bxx session errors when registration works, first check which user is active on the PS5.
Also seen: after failed connects, vision → pipe output stopped (`Failed to write event after 3 attempts`), i.e. the
broken-pipe bug. A service restart cleared it.

**3. Latency plan.** Estimated budget before measuring: ~40 ms frame wait, ~70–80 ms Holistic, ~170 ms debounce,
a few ms pipe → Remote Play (≈ 280 ms vs 150 ms target). Order: measure → (duplicate inference) → lighter model →
capture thread / smaller frame → time-based debounce + hysteresis → optional AI HAT+.

**4. Instrumentation.** `core/latency.py` (opt-in via `PLAYABLE_LATENCY_LOG=<dir>`; per process start a
`run_YYYYMMDD_HHMMSS/` with `frames.csv`, `events.csv`, `meta.txt`; clock `time.monotonic_ns()`).
`core/gestures.py`: `capture_request()` to get libcamera `SensorTimestamp` (exposure start); records t_req, t_cap,
t_inf, pose, frame_id. `core/vision_sensor.py`: one `frames.csv` row per loop (+ t_dec); `vision_write` events with
onset and confirm frame. `pyremoteplay/pipe_reader.py`: `rp_read` / `rp_sent`. `debugging_utils/analyze_latency.py`
(stdlib only): median/p95/min/max per stage + FPS; verified on synthetic data. `.gitignore`: `latency_logs/`.
SensorTimestamp is on the monotonic clock (exposure → Python 12–27 ms).

**5. First measurement** (no gestures, ~12 s): camera → Python 19.5 ms, frame wait 0.9 ms, **Holistic 101.8 ms**
(p95 117.1), decision 0.1 ms, **9.75 FPS**.

**6. First gesture run** (Holistic, dashboard closed, run_20261129_125237; mappings right_elbow_raise → TRIANGLE,
left_shoulder_shrug → CROSS, mouth_open → SQUARE):

| Stage | median | p95 |
|---|---|---|
| camera → Python | 18.2 ms | 25.5 ms |
| MediaPipe, person in frame | **112 ms** (8.9 FPS) | 126 ms |
| MediaPipe, nobody in frame | 44 ms (22.8 FPS) | 79 ms |
| debounce (onset → confirm frame) | **235 ms** | 256 ms |
| pipe hop | <0.1 ms | 0.5 ms |
| Remote Play send | 0.5 ms | 0.8 ms |
| **software total** | **373 ms** | 388 ms |

Debounce × slow frames ≈ 95% of the total. Possible shrug false positives around 13:00:28–30. Physical DualSense
presses appear as `rp_read` without `vision_write` (expected).

**7. Analyzer fix.** Phantom ~700 ms pipe hops: the reader thread logged `rp_read` µs before the vision thread logged
`vision_write`, so events were paired with the next one. Now stamped before the write, and the analyzer allows −5 ms.

**8. Dashboard closed vs open** (`--from/--to` added to the analyzer): FPS 8.87 vs 8.42, Holistic 117.4 vs 117.6 ms,
software total 375/391 vs 384/403 ms (median/p95). The feed costs ~9 ms. No per-frame duplicate inference
(`get_current_frame()` only runs the model before the first frame). Step dropped.

**9. Pose-lite + on-demand FaceMesh.** `_run_models()`: `Pose(model_complexity=0)` every frame,
`FaceMesh(max_num_faces=1)` only while mouth_open is mapped, no hands model. Rollback via `PLAYABLE_VISION_MODEL=holistic`.
Model name goes to `meta.txt`. MediaPipe 0.10.14. First 14 s: 43 ms / 21.5 FPS.

**10. Play test Pose + FaceMesh** (run_20261129_135730, dashboard open): MediaPipe 49/61 ms, 19.4 FPS,
debounce 107/126 ms, **software total 177/202 ms** (was 375/391), 170/170 events delivered. Many short holds
(< 250 ms) appeared, because release after 3 frames is now ~100 ms instead of ~350 ms. Elbow raise uses
`is_raised OR (moving_up AND above shoulder)`; `moving_up` is a per-frame delta, so it weakens at higher FPS.

**11. mouth_open missed at play distance.** Logged `face` and `lip_gap` per frame. Mouth test run_20261129_140700:
face found 100% at play distance but open-mouth gap only 0.006–0.010 (< 0.02); ~0.10 at ~1 m. Face lost while moving
(14:07:22–56, ~14:09:14–18, ~14:09:32–36). Cause: gap normalized to image height. Fix: `mouth_ratio()` =
(lm14.y − lm13.y) / (lm152.y − lm10.y), threshold 0.02 → 0.10 (code defaults, repo config, live config on the Pi).

**12. Blurry image.** AF had never been enabled → `AfMode=Continuous, AfSpeed=Fast` + `lens` column. Direct test:
photos at LensPosition 1.0 and 12.0 equally blurry → something on the lens.

**13. Lens cleaned → sharp.** Ido: "it runs really good". AF settles at ~12.0 with a sharp image (this module's
LensPosition range is 0–32, so 12.0 is not 8 cm). Session run_20261129_141321 (mappings mouth_open → CROSS,
right_elbow_raise → CIRCLE, left_elbow_raise → TRIANGLE, right_shoulder_shrug → SQUARE): 19.6 FPS, MediaPipe 47.6/61.0 ms,
pose/face found 93%/92%, debounce 106/122 ms, **software total 176/199 ms**, 502/502 delivered. Mouth ratio: closed
median 0.010, p99 0.139, max 0.248; face height 0.15–0.23. mouth_open flicker (see §3).

**18. Bluetooth fix and merge into main.** Grab failed after re-pairing because the controllers were untrusted: the log showed
the controller's own connection rejected (`Access denied`, no agent) and the Pi's connects failing with `Host is down`. So a
DualSense only connects on its own initiative. Manual test: trust → PS → connected → untrust, and the connection stays up.
Implemented on `fix/bt-pairing` (`b47eedb`): Grab = trust for ~60 s, wait for PS, untrust; Pair = one bluetoothctl session
with a NoInputNoOutput agent, refuse the HID authorization, untrust; `/api/status` returns `controller_macs` and cards match by
MAC (was: every card "Connected"). Ido tested Grab: works. Merged both branches into `main` with `--no-ff` (`7a9ef76`,
`97db2b2`) on Ido's explicit request. Pi switched to `main` (live config kept: backed up, switched, restored).
Yonatan should be told: mouth_open threshold meaning changed, Pair/Grab behaviour changed.

**17. Debounce rework** (commit `1f6e445`). `vision_sensor.py`: time-based per-button debounce (press = ≥ 2 consecutive
frames and ≥ 30 ms; release = absent ≥ 150 ms and held ≥ 150 ms); gestures on the same button OR-ed; frame capture time
used as the clock. `gestures.py`: `_hysteresis()` (OFF below 0.6 × threshold) for elbow raise, shrug, mouth_open; no pose →
all mapped gestures reported absent (fixes the stuck button). Simulated on the Mac first (blip ignored, flicker during a
hold → one press/release, short gesture held 150 ms, shared button OK). Play test run_20261129_154053 (8.3 min, 85 °C,
1.5 GHz, mappings left_elbow_raise → CROSS, mouth_open → TRIANGLE, right_elbow_raise → CIRCLE):

| | before (run_141321) | after (run_154053) |
|---|---|---|
| press: software total median / p95 | 177 / 207 ms | **116 / 138 ms** |
| press debounce median | 106 ms | 39 ms |
| release: software total median / p95 | 178 / 205 ms | 246 / 281 ms (by design) |
| mouth_open holds < 250 ms | 91 / 266 | **9 / 135** |
| mouth_open hold median | 276 ms | 484 ms |

Quick mouth re-presses (98 within 400 ms): all with the face found and ratio < 0.06 in between. Ido was opening and closing his mouth
quickly on purpose. Correct behaviour. Tracking loss while holding: CROSS released after 150 ms.

**16. Controller pairing.** Dashboard scan did not find the controller. Found 4 DualSense entries on the Pi: `BC:C7:46:7D:51:0D` paired
and bonded, plus 3 leftovers (Trusted, not paired); bluetoothd retried `50:EE:32:19:FB:EC` every 8 s ("Host is down").
Cause: `_scan_worker` only reads `[NEW]` lines, so known devices (`[CHG]`) never show. Removed all 4 (Ido's request);
re-scan found the controller; now `14:3A:9A:8D:DD:D5` is paired (Bonded: no). Anti-sniff rule still on the old MAC. Code fix deferred.

**15. Pi back on (15:16), switched to GitHub branch.** No cooler yet: 85.1 °C after 8 min, `get_throttled` = `0xe0006`
(frequency capped + throttled now), 1.5 GHz. Pi switched from the local `perf/pose-plus-facemesh` to
`feature/latency-reduction` @ `36dbdc4` from GitHub. Live `config/mappings.json` / `ps5_config.json` backed up and restored.
App restarted: `pose_face`, continuous AF. Latency logging off.

**14. Overheating.** 84.5 °C, `get_throttled` = `0xe0008`, ARM 1.5 GHz instead of 2.4 GHz, no fan. **All numbers
above were measured while throttled.** Active Cooler ordered. Pi shut down cleanly; latency logging is off after reboot.
