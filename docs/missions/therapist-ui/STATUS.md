# Mission: Therapist & patient interface

| Field | Value |
|---|---|
| Mission id | `therapist-ui` |
| Owner | Yonatan (backup: Ido) |
| Code branch | `feature/therapist-ui` (not created yet) |
| Report sections | 4.4 calibration, 4.6 game profiles, 4.7 dashboard · Table I O4 |
| State | ⬜ not started |
| Last update | 2026-11-29 by Yonatan (with Claude) |
| Last code commit | – (branch will start from `main` at `c0ed4b7`) |

## 1. Goal and definition of done
- Goal: a simple web interface for the physiotherapist (calibrate each movement for a patient, choose a game profile, watch the session live) and a clear screen for the patient during play.
- Done when:
  - O4: a physiotherapist calibrates one movement alone in ≤ 3 min (guided flow: rest pose → maximum pose → test repetitions with a live angle bar)
  - game profile editor: movement → PS5 button, tap/hold, physical-button policy (disabled / allowed / logged as bypass)
  - live view shows tracking status and repetitions
  - patients stored by code, not name; no video saved by default
  - works in a demo mode without camera/PS5 (recorded or simulated landmarks)

## 2. Steps
| # | Step | State | Notes |
|---|---|---|---|
| 1 | Screen design (mockups) for therapist and patient; review with Yonatan | ⬜ | Flows: calibrate / play / review |
| 2 | Agree data formats with Ido (calibration result, session events) | ⬜ | See INDEX "Shared interfaces" |
| 3 | Demo mode: simulated landmarks / recorded clip feeding the UI | ⬜ | Lets UI work run without the Pi |
| 4 | Calibration flow (backend API + page) | ⬜ | Eq. (3)–(4) in report |
| 5 | Game-profile editor | ⬜ | Replaces current mappings panel |
| 6 | Live play view + patient screen | ⬜ | |
| 7 | Test with a physiotherapist (time the calibration, SUS) | ⬜ | Via Soroka mission |

## 3. Current state
- Works now: PoC dashboard in `web/` (Flask, `web/server.py` ~1200 lines, `web/templates/dashboard.html`, `web/static/js/dashboard.js`) with mappings, threshold steppers, video feed, PSN, Bluetooth, Wi-Fi.
- Half done: nothing yet for this mission.
- Known bugs (from code review, 2026-11-29):
  - API rejects `mouth_open_minimum` < 0.10 while the default is 0.02 – `web/server.py` thresholds route
  - shrug / mouth thresholds from `mappings.json` are not applied on reload – `core/vision_sensor.py` `_reload_config_if_changed`

## 4. Work not in git
None.

## 5. Next step
Start a new session with `/sync-resume therapist-ui`, then design the therapist screens (calibrate / play / review) and the patient screen as mockups for review – before writing any code.

## 6. Decisions
| Date | Decision | Why |
|---|---|---|
| 2026-11-29 | Design first, then build in the existing Flask dashboard | Avoid rework; keep one web stack |
| 2026-11-29 | UI work must run in a demo mode without the Pi | Yonatan works on his own computer |

## 7. Open questions and blockers
- [ ] Which 2 movements and which games? – Soroka (Yonatan), due mid-Jan 2027
- [ ] Session event / calibration data format – agree with Ido

## 8. Interfaces with other missions
- Consumes session events from `movement-detection` (format to agree).
- Produces calibration results (θ0, θmax, kon, koff, Thold per patient & movement) for `movement-detection`.

## 9. How to run and test
```bash
# on the Pi (current PoC):  source venv/bin/activate && python main.py   → http://playable-c0e1.local:5000
# demo mode on a laptop: to be added in step 3
```

## 10. Session log
| Date | Who | What was done | Commit |
|---|---|---|---|
| 2026-11-29 | Yonatan + Claude | Mission opened; plan from preliminary report | – |
