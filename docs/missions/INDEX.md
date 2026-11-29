# PlayAble – missions overview

Status files live only on this `sync` branch. Update with `/sync-save <id>`, read with `/sync-resume <id>`.
Plan source: preliminary report `pre-2027-098` (sections 4, 6, 8).

| Mission id | Title | Owner | Code branch | Report | State | Current step | Last update |
|---|---|---|---|---|---|---|---|
| `therapist-ui` | Therapist & patient interface: calibration flow, game profiles, live view | Yonatan | `feature/therapist-ui` | 4.4, 4.6, 4.7 · O4 | ⬜ not started | 1 – screen design | 2026-11-29 Yonatan |
| `session-reports` | Session logger + session reports (CSV) | Yonatan | `feature/session-reports` | 4.7 · O5 | ⬜ not started | – | – |
| `soroka` | Soroka contact, ethics request, recruitment, pilot sessions | Yonatan | – (no code) | 2.3, 6 | ⬜ not started | – | – |
| `latency-baseline` | Measurement tools, PoC baseline, Pose-only vs Holistic benchmark | Ido | `feature/latency-baseline` | 4.2, 4.8 · O2 | ⬜ not started | – | – |
| `movement-detection` | One Euro filter, calibrated thresholds, state machine, tracking loss | Ido | `feature/movement-detection` | 4.3–4.5 · O1, O3 | ⬜ not started | – | – |
| `evaluation` | Lab tests (April), pilot analysis, acceptance report | Ido (lab), Yonatan (pilot) | `feature/evaluation` | 6 · all targets | ⬜ not started | – | – |

## Shared interfaces between missions
| Interface | Producer → consumer | Status |
|---|---|---|
| Session event format (press/release, repetition, angle, timestamps t1–t4, tracking loss) | `movement-detection` (Ido) → `session-reports` / `therapist-ui` (Yonatan) | ⬜ to agree – first item to settle |
| Calibration result per patient/movement (θ0, θmax, kon, koff, Thold) | `therapist-ui` → `movement-detection` | ⬜ to agree |

## Key dates
- Preliminary report: 06.12.2026 · Semester A exams from 28.1.2027 · Progress presentation: early Apr. 2027
- Ido reserve duty 9.5–20.6.2027 (may be longer) – Ido's lab tests must finish by end of April
- Pilot (Yonatan): May–June 2027 · Final report: end of July 2027
