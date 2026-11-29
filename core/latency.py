"""
Opt-in latency instrumentation.

Enabled only when the environment variable PLAYABLE_LATENCY_LOG is set to a
directory path. Each process start creates a new run folder inside it with:

  frames.csv  - one row per vision-loop iteration (camera -> pose -> decision)
  events.csv  - one row per button event at each software hop
                (vision pipe write -> PipeReader read -> Remote Play send)

All times are time.monotonic_ns() (CLOCK_MONOTONIC), except sensor_ts_ns,
which is libcamera's SensorTimestamp for the frame (start of exposure). The
two clocks are compared in meta.txt so the analysis can check they agree.

When the variable is not set, every call here is a cheap no-op.
"""

import csv
import os
import threading
import time

now_ns = time.monotonic_ns

FRAME_FIELDS = [
    "frame_id",
    "sensor_ts_ns",     # libcamera SensorTimestamp (exposure start)
    "t_req_ns",         # vision loop asked the camera for a frame
    "t_cap_ns",         # frame array available in Python
    "t_inf_ns",         # MediaPipe finished
    "t_dec_ns",         # debounce/decision finished (and any pipe writes done)
    "pose",             # 1 if pose landmarks were found
    "face",             # 1 face found, 0 face model ran but found none, "" face model not run
    "lip_gap",          # lower_lip.y - upper_lip.y (landmarks 14 - 13), image-normalized
    "face_h",           # chin.y - forehead.y (landmarks 152 - 10), image-normalized
    "lens",             # LensPosition in dioptres (1/m); 0 = infinity, 1 = 1 m, 0.33 = 3 m
]

EVENT_FIELDS = [
    "t_ns",             # vision_write: just BEFORE the pipe write
    "stage",            # vision_write | rp_read | rp_sent
    "button",
    "action",
    "onset_frame",      # first frame of the debounce run (vision_write only)
    "confirm_frame",    # frame that confirmed the event (vision_write only)
]


class _CsvSink:
    """Thread-safe CSV appender that flushes every `flush_every` rows."""

    def __init__(self, path, fields, flush_every=30):
        self._lock = threading.Lock()
        self._fh = open(path, "w", newline="")
        self._writer = csv.writer(self._fh)
        self._writer.writerow(fields)
        self._fh.flush()
        self._pending = 0
        self._flush_every = flush_every

    def write(self, row):
        with self._lock:
            self._writer.writerow(row)
            self._pending += 1
            if self._pending >= self._flush_every:
                self._fh.flush()
                self._pending = 0

    def close(self):
        with self._lock:
            self._fh.flush()
            self._fh.close()


class _LatencyLog:
    def __init__(self):
        self.enabled = False
        self.frames = None
        self.events = None
        base = os.environ.get("PLAYABLE_LATENCY_LOG")
        if not base:
            return
        run_dir = os.path.join(base, time.strftime("run_%Y%m%d_%H%M%S"))
        os.makedirs(run_dir, exist_ok=True)
        self.run_dir = run_dir
        self.frames = _CsvSink(os.path.join(run_dir, "frames.csv"), FRAME_FIELDS)
        # Events are rare and matter most: flush each one.
        self.events = _CsvSink(os.path.join(run_dir, "events.csv"), EVENT_FIELDS,
                               flush_every=1)
        with open(os.path.join(run_dir, "meta.txt"), "w") as fh:
            fh.write(f"started={time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            fh.write(f"monotonic_ns={time.monotonic_ns()}\n")
            fh.write(f"boottime_ns={time.clock_gettime_ns(time.CLOCK_BOOTTIME)}\n")
        self.enabled = True

    def note(self, key, value):
        """Append a key=value line to meta.txt (e.g. which vision model ran)."""
        if self.enabled:
            with open(os.path.join(self.run_dir, "meta.txt"), "a") as fh:
                fh.write(f"{key}={value}\n")

    def frame(self, row):
        if self.enabled:
            self.frames.write(row)

    def event(self, stage, button, action, onset_frame="", confirm_frame="", t_ns=None):
        if self.enabled:
            self.events.write([t_ns if t_ns is not None else now_ns(), stage, button,
                               action, onset_frame, confirm_frame])


LOG = _LatencyLog()
