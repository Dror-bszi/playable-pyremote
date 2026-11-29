#!/usr/bin/env python3
"""
Summarize a latency run recorded with PLAYABLE_LATENCY_LOG (see core/latency.py).

Usage:
    python3 debugging_utils/analyze_latency.py <run_dir> [--csv out.csv]
                                               [--from HH:MM:SS] [--to HH:MM:SS]

--from/--to keep only frames/events inside that wall-clock window (same day as
the run start), using the monotonic/wall-clock pair saved in meta.txt.

Prints median / p95 / min / max (ms) for every stage. Standard library only.

Stage definitions (all per frame unless noted):
  camera_to_python  sensor_ts -> t_cap    exposure start until the frame is in Python
                                          (exposure, readout, ISP, buffer queueing)
  capture_wait      t_req -> t_cap        how long the loop blocked waiting for a frame
  inference         t_cap -> t_inf        BGR copy + MediaPipe Holistic
  decision          t_inf -> t_dec        gesture rules + debounce + pipe write
  loop_period       t_req[i] -> t_req[i+1]  1 / processed FPS

Per event (press/release that reached the PS5 path):
  debounce          onset frame exposure -> confirm frame exposure
  vision_total      onset frame exposure -> pipe write done
  pipe_hop          pipe write -> PipeReader parsed it
  rp_send           PipeReader parsed -> controller.button() returned
  software_total    onset frame exposure -> Remote Play send returned
"""

import argparse
import csv
import os
import sys


def pct(sorted_vals, p):
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def summarize(name, vals_ns):
    vals = sorted(v / 1e6 for v in vals_ns)
    if not vals:
        return [name, 0, "", "", "", ""]
    return [name, len(vals), round(pct(vals, 50), 1), round(pct(vals, 95), 1),
            round(vals[0], 1), round(vals[-1], 1)]


def window_ns(run_dir, t_from, t_to):
    """Convert wall-clock HH:MM:SS bounds to monotonic ns using meta.txt."""
    if not (t_from or t_to):
        return 0, float("inf")
    import datetime
    meta = dict(line.strip().split("=", 1)
                for line in open(os.path.join(run_dir, "meta.txt")) if "=" in line)
    start = datetime.datetime.strptime(meta["started"], "%Y-%m-%d %H:%M:%S")
    mono0 = int(meta["monotonic_ns"])

    def conv(hms):
        t = datetime.datetime.combine(start.date(),
                                      datetime.datetime.strptime(hms, "%H:%M:%S").time())
        return mono0 + int((t - start).total_seconds() * 1e9)

    return (conv(t_from) if t_from else 0), (conv(t_to) if t_to else float("inf"))


def to_int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--csv", help="also write the summary table to this CSV")
    ap.add_argument("--from", dest="t_from", help="window start, wall clock HH:MM:SS")
    ap.add_argument("--to", dest="t_to", help="window end, wall clock HH:MM:SS")
    args = ap.parse_args()
    lo_ns, hi_ns = window_ns(args.run_dir, args.t_from, args.t_to)

    with open(os.path.join(args.run_dir, "frames.csv")) as fh:
        frames = [r for r in csv.DictReader(fh)]
    events_path = os.path.join(args.run_dir, "events.csv")
    events = []
    if os.path.exists(events_path):
        with open(events_path) as fh:
            events = [r for r in csv.DictReader(fh)]

    frames = [r for r in frames if lo_ns <= int(r["t_cap_ns"]) <= hi_ns]
    events = [e for e in events if lo_ns <= int(e["t_ns"]) <= hi_ns]
    if args.t_from or args.t_to:
        print(f"window: {args.t_from or 'start'} - {args.t_to or 'end'}")

    if len(frames) < 2:
        sys.exit("not enough frames recorded")

    by_id = {}
    cam, wait, inf, dec, period = [], [], [], [], []
    prev_req = None
    bad_sensor = 0
    for r in frames:
        fid = to_int(r["frame_id"])
        s, q, c, i, d = (to_int(r[k]) for k in
                         ("sensor_ts_ns", "t_req_ns", "t_cap_ns", "t_inf_ns", "t_dec_ns"))
        by_id[fid] = r
        if s is not None and 0 < c - s < 2_000_000_000:
            cam.append(c - s)
        else:
            bad_sensor += 1
        wait.append(c - q)
        inf.append(i - c)
        dec.append(d - i)
        if prev_req is not None:
            period.append(q - prev_req)
        prev_req = q

    duration_s = (to_int(frames[-1]["t_cap_ns"]) - to_int(frames[0]["t_cap_ns"])) / 1e9
    fps = (len(frames) - 1) / duration_s if duration_s > 0 else float("nan")
    pose_rate = sum(r["pose"] == "1" for r in frames) / len(frames)
    face_ran = [r for r in frames if r.get("face", "") in ("0", "1")]
    face_rate = (sum(r["face"] == "1" for r in face_ran) / len(face_ran)) if face_ran else None

    rows = [
        summarize("camera_to_python", cam),
        summarize("capture_wait", wait),
        summarize("inference", inf),
        summarize("decision", dec),
        summarize("loop_period", period),
    ]

    # --- events: match each vision_write to the next rp_read / rp_sent of the same button+action
    deb, vis_total, pipe_hop, rp_send, sw_total = [], [], [], [], []
    unmatched = 0
    reads = [e for e in events if e["stage"] == "rp_read"]
    sents = [e for e in events if e["stage"] == "rp_sent"]
    used_r, used_s = set(), set()

    def next_match(lst, used, e, t0):
        for idx, x in enumerate(lst):
            if idx in used or x["button"] != e["button"] or x["action"] != e["action"]:
                continue
            t = int(x["t_ns"])
            # The reader thread can log a message a few microseconds before the
            # writer thread logs its own (older runs stamped the write after it
            # returned), so allow a small negative window.
            if t0 - 5_000_000 <= t < t0 + 1_000_000_000:
                used.add(idx)
                return t
        return None

    for e in (e for e in events if e["stage"] == "vision_write"):
        t_w = int(e["t_ns"])
        onset = by_id.get(to_int(e["onset_frame"]))
        confirm = by_id.get(to_int(e["confirm_frame"]))
        s_on = to_int(onset["sensor_ts_ns"]) if onset else None
        s_cf = to_int(confirm["sensor_ts_ns"]) if confirm else None
        if s_on is not None and s_cf is not None:
            deb.append(s_cf - s_on)
        if s_on is not None:
            vis_total.append(t_w - s_on)
        t_r = next_match(reads, used_r, e, t_w)
        if t_r is None:
            unmatched += 1
            continue
        pipe_hop.append(t_r - t_w)
        t_s = next_match(sents, used_s, e, t_r)
        if t_s is not None:
            rp_send.append(t_s - t_r)
            if s_on is not None:
                sw_total.append(t_s - s_on)

    rows += [
        summarize("event_debounce", deb),
        summarize("event_vision_total", vis_total),
        summarize("event_pipe_hop", pipe_hop),
        summarize("event_rp_send", rp_send),
        summarize("event_software_total", sw_total),
    ]

    print(f"run: {args.run_dir}")
    meta_path = os.path.join(args.run_dir, "meta.txt")
    if os.path.exists(meta_path):
        for line in open(meta_path):
            if line.startswith("vision_model="):
                print(f"vision model: {line.split('=', 1)[1].strip()}")
    print(f"frames: {len(frames)}  duration: {duration_s:.1f} s  processed FPS: {fps:.2f}  "
          f"pose found: {pose_rate:.0%}"
          + (f"  face found: {face_rate:.0%} (of {len(face_ran)} frames where it ran)"
             if face_rate is not None else ""))
    if bad_sensor:
        print(f"WARNING: {bad_sensor} frames had a missing/implausible SensorTimestamp "
              f"(clock mismatch?) - camera_to_python excludes them")
    n_writes = sum(e["stage"] == "vision_write" for e in events)
    print(f"events: {n_writes} vision writes, {unmatched} not seen by PipeReader "
          f"(PS5 not connected?)")
    print()
    hdr = ["stage", "n", "median_ms", "p95_ms", "min_ms", "max_ms"]
    print(f"{hdr[0]:<22}{hdr[1]:>6}{hdr[2]:>11}{hdr[3]:>9}{hdr[4]:>9}{hdr[5]:>9}")
    for r in rows:
        print(f"{r[0]:<22}{r[1]:>6}{str(r[2]):>11}{str(r[3]):>9}{str(r[4]):>9}{str(r[5]):>9}")

    if args.csv:
        with open(args.csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(hdr)
            w.writerows(rows)
            w.writerow([])
            w.writerow(["processed_fps", round(fps, 2)])
            w.writerow(["pose_rate", round(pose_rate, 3)])


if __name__ == "__main__":
    main()
