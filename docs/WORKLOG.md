# PlayAble work log

Running log of every work step, so any session (human or Claude) can see what
was done, why, and where to continue. Newest entries at the bottom of each day.
**Update this file after every step.**

---

## 2026-11-29 (Sun)

### Status at end of entries
- Pi (`playable-c0e1.local`, user `drorb`) and Mac are on branch `perf/pose-plus-facemesh` (built on `perf/latency-instrumentation`).
  Running: Pose-lite + FaceMesh, mouth ratio threshold 0.10, continuous autofocus. Software latency ~176 ms median.
  Uncommitted local edits on the Pi: `config/mappings.json`, `config/ps5_config.json` (live config, leave them).
- Pi is **shut down** (overheating, waiting for the Active Cooler). Latency logging will be OFF after the next boot.
- Branches are committed on the Mac and the Pi but **not pushed to GitHub** (no GitHub auth on the Mac).
- **Next:** see "Next steps" at the bottom.

### 1. Camera not detected at boot → fixed (hardware)
- Service crashed on boot: `Failed to open camera 0: list index out of range`;
  `rpicam-hello --list-cameras` → "No cameras available!". Boot config was fine
  (`camera_auto_detect=1`), so it was the ribbon cable. After reseating + reboot the IMX708 was detected.
- Side bug noticed: on that fatal error `main.py` exits with status 0, so systemd
  (`Restart=on-failure`) does not restart it. Already in the fix plan (item 1.9: fatal → non-zero exit).

### 2. PS5 Remote Play would not connect → cause: PS5 signed in as Guest
- Registration (PIN link) succeeded, but every session init was rejected by the PS5 with
  `RP-Application-Reason` 0x80108B12 / 0x80108B13 / 0x80108B26 (codes not defined in
  pyremoteplay or chiaki-ng).
- Ruled out: PSN account (both Roussoj123 and Dror-z failed), RP-Version (PS5 answers `1.0`),
  the Pi itself (chiaki-ng 1.10.1 on the Mac failed with the same 0x80108b12).
- PS5 firmware at the time: 14.23.00 (released 2026-11-17). It was **not** the cause.
- **Real cause:** the PS5 was signed in as a **Guest** user. After switching to the real
  account, the Pi connected: `Remote Play session READY (PS5: 192.168.1.8, user: Roussoj123)`.
- **Lesson:** for 0x80108Bxx session errors when registration works, first check which user is
  active on the PS5.
- Also seen: after failed connects, vision → pipe output stopped (`Failed to write event after 3
  attempts`), i.e. plan item 1.1 (broken pipe never recovers). A service restart cleared it.

### 3. Latency plan (agreed with Ido)
Estimated budget before measuring: ~40 ms waiting for a frame, ~70–80 ms MediaPipe Holistic,
~170 ms debounce (3 frames at ~11 FPS), a few ms pipe → Remote Play. ≈ 280 ms on the Pi vs the 150 ms target.
Order of work:
1. **Measure** per-stage latency (done, see step 4).
2. Stop the duplicate MediaPipe inference in the dashboard video feed (`core/gestures.py` `get_current_frame`).
3. Replace Holistic with something lighter (Pose-lite + face only when `mouth_open` is mapped,
   or MediaPipe Tasks with the `jawOpen` blendshape). Measure both on the Pi.
4. Separate capture thread, always process the newest frame; use the ISP to deliver a smaller frame.
5. Time-based debounce + hysteresis instead of 3 fixed frames.
6. Optional: AI HAT+ accelerator.

### 4. Latency instrumentation (branch `perf/latency-instrumentation`, commit "perf: opt-in per-stage latency instrumentation")
- `core/latency.py` (new): opt-in logger. Active only when env `PLAYABLE_LATENCY_LOG=<dir>` is set;
  each process start creates `<dir>/run_YYYYMMDD_HHMMSS/` with `frames.csv`, `events.csv`, `meta.txt`.
  Clock: `time.monotonic_ns()`.
- `core/gestures.py`: capture via `capture_request()` (same frame as `capture_array()`, plus
  metadata) to get libcamera `SensorTimestamp` (exposure start). Records t_req, t_cap, t_inf, pose found, frame_id.
- `core/vision_sensor.py`: writes one `frames.csv` row per loop (adds t_dec after debounce);
  logs `vision_write` events with the onset frame (start of the debounce run) and the confirm frame.
- `pyremoteplay/pipe_reader.py`: logs `rp_read` (button parsed from pipe) and `rp_sent`
  (`controller.button()` returned).
- `debugging_utils/analyze_latency.py` (new, stdlib only): prints median/p95/min/max per stage and
  processed FPS. Usage on the Pi: `venv/bin/python3 debugging_utils/analyze_latency.py latency_logs/<run>`.
  Verified on synthetic data.
- `.gitignore`: `latency_logs/`.
- Deploy: push to GitHub failed (Mac has no GitHub credentials), so the commit was applied on the Pi
  with `git format-patch | git am` on the same branch name.
- Checked: SensorTimestamp is on the same clock as monotonic (exposure → Python 12–27 ms).

### 5. First measurement (no gestures, PS5 not connected, ~12 s)
| Stage | median | p95 |
|---|---|---|
| camera → Python | 19.5 ms | 25.3 ms |
| waiting for frame | 0.9 ms | 1.2 ms |
| MediaPipe Holistic | **101.8 ms** | 117.1 ms |
| gesture decision | 0.1 ms | 0.1 ms |
| processed FPS | **9.75** | |

Conclusion: MediaPipe is almost the entire frame time. Dashboard video may have been open
(possible duplicate inference), to be checked.

### 6. First gesture run (dashboard closed, PS5 connected, run_20261129_125237, ~10 min)
Live mappings during the run: `right_elbow_raise → TRIANGLE`, `left_shoulder_shrug → CROSS`,
`mouth_open → SQUARE` (Ido changed them in the dashboard). 112 vision events, 110 reached Remote Play.

| Stage | median | p95 |
|---|---|---|
| camera → Python | 18.2 ms | 25.5 ms |
| MediaPipe, **person in frame** | **112 ms** (8.9 FPS) | 126 ms |
| MediaPipe, nobody in frame | 44 ms (22.8 FPS) | 79 ms |
| debounce (onset frame → confirm frame) | **235 ms** | 256 ms |
| pipe hop (vision write → PipeReader) | <0.1 ms | 0.5 ms |
| Remote Play send (`controller.button()`) | 0.5 ms | 0.8 ms |
| **software total** (exposure of first gesture frame → sent to PS5) | **373 ms** | 388 ms |

Conclusions:
- The total is ~2.5× the 150 ms target. It is almost all **debounce (235 ms) + MediaPipe on the confirm frame (~112 ms)**.
  Debounce = 2 extra frames, and frames are slow (112 ms) when a person is in view, so the two problems multiply.
- Pipe and Remote Play send are negligible (<2 ms). Network + PS5 + TV are not measured yet (needs the 240 fps video).
- Possible false positives: `left_shoulder_shrug → CROSS` toggled press/release every ~350 ms around 13:00:28–30.
  To check (threshold 0.05, no hysteresis).
- Physical DualSense presses (CIRCLE, CROSS, OPTIONS) also show up as `rp_read` without a `vision_write`. Expected.

### 7. Fix: analysis mismatched events (instrumentation bug, not a system bug)
- First analysis showed ~700 ms "pipe hops". Cause: the PipeReader thread often logs `rp_read` a few µs
  **before** the vision thread logs `vision_write` (stamped after the write returned), so the analyzer skipped
  the true match and paired it with the next event ~700 ms later.
- Fix: `vision_sensor.py` now stamps `vision_write` just before the write (`LATENCY_LOG.event(..., t_ns=t_write)`),
  and `analyze_latency.py` accepts a read up to 5 ms before the write (for older runs). Re-analysis gave the table above.

### 8. Dashboard video closed vs open (same run, split by time window)
Added `--from HH:MM:SS --to HH:MM:SS` to `analyze_latency.py` (uses meta.txt to convert wall clock to monotonic).

| | dashboard closed (12:59:50–13:05:30) | dashboard video open (13:06:25–13:09:30) |
|---|---|---|
| processed FPS | 8.87 | 8.42 |
| MediaPipe, person in frame (median / p95) | 117.4 / 125.9 ms | 117.6 / 127.8 ms |
| debounce (median) | 237 ms | 242 ms |
| **software total** (median / p95) | **375 / 391 ms** (n=186) | **384 / 403 ms** (n=70) |

Conclusion: the video feed costs only ~5% FPS / ~9 ms (JPEG encoding + drawing in the web thread).
**Correction:** there is no per-frame duplicate inference. `get_current_frame()` runs Holistic only when
`current_frame is None` (before the first processed frame). Plan step 2 is dropped (cleanup only, as the
Nov-15 plan item 3.5 already said).

### 9. Pose-lite + on-demand FaceMesh instead of Holistic (branch `perf/pose-plus-facemesh`, off the instrumentation branch)
Ido preferred: change the app directly, play, then compare with the logs (instead of a separate benchmark script).
- `core/gestures.py`: new `_run_models()`. Default `pose_face` mode runs `mp.solutions.pose.Pose(model_complexity=0)`
  every frame and `mp.solutions.face_mesh.FaceMesh(max_num_faces=1)` only while `mouth_open` is mapped
  (`detect_gestures` sets `need_face`). Hands are no longer run at all. Lip landmarks 13/14 stay
  image-normalized, so `mouth_open_minimum` (0.02) keeps its meaning.
- **Rollback switch:** `sudo systemctl set-environment PLAYABLE_VISION_MODEL=holistic && sudo systemctl restart playable`
  (`unset-environment` to go back). The active model is logged at startup and written to the run's `meta.txt`;
  `analyze_latency.py` prints it.
- MediaPipe on the Pi: 0.10.14.
- First 14 s after restart (person in view, no gestures, mouth_open mapped so FaceMesh running):
  inference **43 ms median / 56 ms p95, 21.5 FPS** vs Holistic 117 ms / 8.9 FPS.
- Waiting for: a play session with gestures → compare debounce, software total, and check mouth_open
  and the other gestures still trigger correctly (no new false presses).

### 10. Play test with Pose + FaceMesh (run_20261129_135730, ~7 min, dashboard video open)
Mappings this run: `mouth_open → CROSS`, `right_elbow_raise → CIRCLE`, `left_elbow_raise → TRIANGLE`.

| | Holistic (run_125237, dashboard closed) | **Pose + FaceMesh** (run_135730, dashboard open) |
|---|---|---|
| MediaPipe per frame, median / p95 | 117 / 126 ms | **49 / 61 ms** |
| processed FPS | 8.9 | **19.4** |
| debounce, median / p95 | 237 / 254 ms | **107 / 126 ms** |
| **software total**, median / p95 | **375 / 391 ms** | **177 / 202 ms** |
| events reaching Remote Play | 186/186 | 170/170 |

- **−53% software latency** (375 → 177 ms). Pipe + send still <2 ms.
- mouth_open still works through FaceMesh (41 presses).
- Watch item: many short holds in the new run (press → release < 250 ms: CIRCLE 10/24, CROSS 18/41;
  old run had 0). Two possible causes: (a) Ido's own movements, or (b) brief detection drops now release
  the button faster, because the 3-frame release debounce is ~100 ms instead of ~350 ms. Need Ido's feedback.
  Either way, hysteresis + time-based release in the debounce step should handle (b).
- Note: elbow raise = `is_raised OR (moving_up AND above shoulder)`; the `moving_up` part compares
  per-frame deltas with `delta_threshold`, so it gets weaker at higher FPS. To be made per-second in the debounce step.

### 11. Ido: "a lot of the mouth opens didn't work" → diagnosed and fixed
- Added per-frame `face` (found / not found / face model not run) and `lip_gap` columns to `frames.csv`
  (commit "perf: log face found + lip gap per frame").
- Test run_20261129_140700: 10 mouth opens at play distance, then 10 at ~1 m.
  - Play distance (14:08:48–14:09:04): face found **100%**, but open-mouth lip gap only **0.006–0.010** (< 0.02 threshold) → never fired.
  - ~1 m (14:09:20–28): lip gap **~0.10** → fired.
  - Face lost completely for some stretches (14:07:22–56, ~14:09:14–18, ~14:09:32–36), probably while Ido was moving. To confirm.
- **Cause:** the lip gap is normalized to image height, so it scales with distance. Not caused by the model swap
  (Holistic's face landmarks use the same normalization). The old docstring claiming "face-scale invariant" was wrong.
- **Fix** (commit "fix: mouth_open uses lip gap / face height"): `GestureDetector.mouth_ratio()` =
  (lm14.y − lm13.y) / (lm152.y − lm10.y). `mouth_open_minimum` default 0.02 → **0.10** (gestures.py, mappings.py,
  repo `config/mappings.json`). Logs `face_h` per frame too.
- On the Pi: live `config/mappings.json` kept as is except `mouth_open_minimum` set to 0.10 (the patch was applied with
  the live file stashed and restored). Closed mouth right after restart: ratio ≈ 0.
- Note: the dashboard API accepts `mouth_open_minimum` 0.10–1.0 (`web/server.py:948`), which fits the new ratio scale.
- 0.10 is a first guess, to be tuned with data.

### 12. Blurry camera image (Ido noticed the dashboard feed is out of focus)
- Code never enabled autofocus; libcamera's default is manual focus at LensPosition 1.0 (1 m).
- Commit "fix: enable continuous autofocus on Camera Module 3; log lens position": `set_controls(AfMode=Continuous,
  AfSpeed=Fast)` after `start()`, plus a `lens` column (dioptres) in `frames.csv`.
- Result: AF runs (AfState 2 = focused) but always ends at **LensPosition 12.0** (~8 cm, near the macro end).
- Direct test (app stopped ~20 s): photos at lens 1.0 (default) and 12.0 are **equally blurry** over the whole frame.
  If the lens were working, 1.0 would look much sharper than 12.0. So the image does not respond to the lens position.
  Suspect something on the lens (protective film, fingerprint or smudge, maybe from reseating the cable this
  morning) or a stuck focus motor. Asked Ido to check and clean the lens.
- If AF still misbehaves after cleaning: use a fixed LensPosition for play distance (~0.4–0.5 = 2–2.5 m) instead of continuous AF.

### 13. Lens cleaned → image sharp; play session (run_20261129_141321, ~7 min, PS5 connected)
- Ido cleaned the lens. Dashboard image now sharp. Ido: "it runs really good".
- Correction to step 12: AF still settles at LensPosition ~12.0 with a sharp image, so on this module 12.0 is **not**
  "8 cm". The control range reported is 0–32, so the scale differs from the stock IMX708 (maybe a third-party AF module).
  The blur was the dirty lens, not the focus setting. Continuous AF stays on.
- Mappings: `mouth_open → CROSS`, `right_elbow_raise → CIRCLE`, `left_elbow_raise → TRIANGLE`, `right_shoulder_shrug → SQUARE` (added during the session).

| | value |
|---|---|
| processed FPS | 19.6 |
| MediaPipe median / p95 | 47.6 / 61.0 ms |
| pose found / face found | 93% / 92% |
| debounce median / p95 | 106 / 122 ms |
| **software total** median / p95 | **176 / 199 ms** (n=497) |
| events reaching Remote Play | 502/502 |

- mouth_open now fires at play distance. Face height 0.15–0.23 of the image. Mouth ratio: median 0.010 (closed),
  p99 0.139, max 0.248.
- **Problem found: mouth_open flickers.** CROSS: 145 presses, 79 held < 250 ms, 39 re-pressed < 400 ms after a
  release. The ratio hovers around the 0.10 threshold (p90 0.082), so the button toggles. Elbow and shrug are much
  cleaner (CIRCLE 18/75 short, 1 quick re-press; SQUARE 8/48, 1; TRIANGLE 1/19, 0).
  → Needs **hysteresis** (press at e.g. 0.10, release only below e.g. 0.06) + a minimum hold time. This is the next step.
- Instrumentation edge case: one event had debounce = 23 s (onset frame went stale, probably across no-pose frames
  or the mapping change). Median and p95 are unaffected. To fix in the analyzer or onset tracking.

### 14. Pi overheating → paused for the day
- 14:25: **84.5 °C**, `vcgencmd get_throttled` = `0xe0008` (soft temp limit active now; capping/throttling has
  happened before), ARM clock **1.5 GHz instead of 2.4 GHz**. No fan or cooling device present. App uses ~1.3 cores.
- **All of today's latency numbers were measured while the Pi was thermally throttled.** Re-measure once it's cooled.
- Ido ordered the official **Raspberry Pi 5 Active Cooler** (arrives next week).
- Pi shut down cleanly (`sudo shutdown -h now`) at the end of the day. On next boot latency logging will be **OFF**
  (set-environment does not survive a reboot) and the app starts from branch `perf/pose-plus-facemesh`.

### Next steps
0. After installing the Active Cooler: check `vcgencmd measure_temp` / `get_throttled` under load, then turn logging
   on and re-measure a play session (expect lower MediaPipe time at 2.4 GHz).
   Logging on: `sudo systemctl set-environment PLAYABLE_LATENCY_LOG=/home/drorb/playable/latency_logs && sudo systemctl restart playable`
1. **Debounce rework** on a new branch: hysteresis per gesture (separate press/release thresholds), time-based
   confirm (ms instead of 3 frames), minimum hold before release. Measure flicker + latency before/after.
2. Merge into `main` once the debounce is in (chain: main ← perf/latency-instrumentation ← perf/pose-plus-facemesh).
3. Push the branches to GitHub once auth is set up (`gh auth login`).
