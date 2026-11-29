# Mission: Latency measurement and reduction

| Field | Value |
|---|---|
| Mission id | `latency-reduction` |
| Owner | Ido (backup: Yonatan) |
| Code branch | `feature/latency-reduction` |
| Report sections | Latency and FPS targets (median latency t0→t4 < 250 ms, ≥ 15 processed fps); latency budget and model comparison. Section numbers TBD |
| State | 🔄 in progress, paused until the Pi has a cooler |
| Last update | 2026-11-29 15:30 by Ido (Claude session) |
| Last code commit | `36dbdc4` on `feature/latency-reduction` (pushed: yes) |

## 1. Goal and definition of done
- Goal: measure where the time goes from movement to PS5 input on the Pi, and cut it with measured changes.
- Done when:
  - per-stage latency is measured on a **non-throttled** Pi (cooler installed) and the numbers are in the report
  - median software latency (exposure of the first gesture frame → Remote Play send) is **< 150 ms**, comfortably inside the report's t0→t4 < 250 ms
  - processed FPS ≥ 15 with a person in view
  - no button flicker: ≤ 0.5 false activations/min (report target)

## 2. Steps
| # | Step | State | Notes |
|---|---|---|---|
| 1 | Per-stage latency instrumentation + analyzer | ✅ | `core/latency.py`, `debugging_utils/analyze_latency.py` |
| 2 | Baseline measurement (Holistic) | ✅ | 375 ms software total, 8.9 FPS (throttled Pi) |
| 3 | Stop duplicate inference in the dashboard feed | ✅ dropped | Not real: only runs before the first frame. Feed costs ~9 ms |
| 4 | Pose-lite + on-demand FaceMesh instead of Holistic | ✅ | 375 → 176 ms, 8.9 → 19.6 FPS |
| 5 | mouth_open distance-independent (lip gap / face height) | ✅ | Threshold 0.10, first guess |
| 6 | Continuous autofocus + lens position logging | ✅ | Real blur cause was a dirty lens |
| 7 | Install Active Cooler, re-measure on a non-throttled Pi | ⛔ | Cooler ordered, arrives next week |
| 8 | Debounce rework: hysteresis + time-based confirm + min hold | ⬜ | Fixes mouth_open flicker, cuts the ~106 ms debounce |
| 9 | Tune mouth_open thresholds with data | ⬜ | After step 8 |
| 10 | 240 fps phone video for true end-to-end latency (incl. network, PS5, TV) | ⬜ | |
| 11 | Optional: capture thread + smaller ISP frame | ⬜ | Only if still needed after 7–8 |
| 12 | Merge into `main` | ⬜ | After step 8, agree with Yonatan |

## 3. Current state
- Works now: Pose-lite + FaceMesh pipeline; all gestures reach the PS5 (502/502 events in the last session).
  Software latency **176 ms median / 199 ms p95**, 19.6 FPS. Measured on a **thermally throttled** Pi (84.5 °C, 1.5 GHz).
- Half done: nothing.
- Known bugs:
  - mouth_open flickers around its threshold: 79 of 145 presses held < 250 ms, 39 re-presses < 400 ms after release.
    The ratio hovers near 0.10. Fix = step 8.
  - Analyzer edge case: one event showed debounce = 23 s (stale onset frame). Median and p95 unaffected.
  - Pre-existing (not this mission): `main.py` exits 0 on a fatal camera error, so systemd does not restart it.
    Broken pipe after a failed PS5 connect stops gesture output until the service restarts.

## 4. Work not in git
- On the Pi (`~/playable`): live `config/mappings.json` (current mappings, `mouth_open_minimum` 0.10) and
  `config/ps5_config.json`, uncommitted on purpose (live config).
- On the Pi: latency runs in `~/playable/latency_logs/` (git-ignored): run_20261129_125237 (Holistic),
  run_20261129_135730 (Pose+FaceMesh), run_20261129_140700 (mouth test), run_20261129_141321 (sharp image, last session).
- The Pi is on `feature/latency-reduction` at `36dbdc4` (switched 2026-11-29 15:26). Old local branches
  `perf/latency-instrumentation` and `perf/pose-plus-facemesh` are still on the Pi, unused, not deleted.

## 5. Next step
After the Active Cooler is installed: boot the Pi, check `vcgencmd measure_temp` and `vcgencmd get_throttled` under load,
then turn logging on (see §9) and record a 5-minute play session to get non-throttled numbers.
If the cooler is not here yet: start step 8 in `core/vision_sensor.py` `process_gesture_events()`.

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
| 2026-11-29 | Stay on Wi-Fi (no Ethernet), no TV Game Mode for now | Ido's choice; record the TV and its settings when measuring end-to-end |

## 7. Open questions and blockers
- [ ] ⛔ Pi overheats without a cooler (throttles to 1.5 GHz). Active Cooler arrives next week. Ido
- [ ] Were the face-lost stretches in the mouth test (14:07:22–56) while Ido was moving? Ido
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
| 2026-11-29 15:30 | Ido + Claude | Pi switched to `feature/latency-reduction` from GitHub (live config kept). Still no cooler: 85.1 °C, throttled at 1.5 GHz after 8 min | `36dbdc4` |
| 2026-11-29 | Ido + Claude | Camera reseated; PS5 connect fixed (PS5 was on a Guest user); instrumentation; Holistic → Pose+FaceMesh (375 → 176 ms); mouth_open fix; autofocus; lens cleaned; overheating found, Pi shut down | `36dbdc4` |

## 11. Detailed log (moved from docs/WORKLOG.md)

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

**15. Pi back on (15:16), switched to GitHub branch.** No cooler yet: 85.1 °C after 8 min, `get_throttled` = `0xe0006`
(frequency capped + throttled now), 1.5 GHz. Pi switched from the local `perf/pose-plus-facemesh` to
`feature/latency-reduction` @ `36dbdc4` from GitHub. Live `config/mappings.json` / `ps5_config.json` backed up and restored.
App restarted: `pose_face`, continuous AF. Latency logging off.

**14. Overheating.** 84.5 °C, `get_throttled` = `0xe0008`, ARM 1.5 GHz instead of 2.4 GHz, no fan. **All numbers
above were measured while throttled.** Active Cooler ordered. Pi shut down cleanly; latency logging is off after reboot.
