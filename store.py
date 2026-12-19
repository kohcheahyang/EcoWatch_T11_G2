"""
store.py - shared storage used by BOTH detector.py and dashboard.py.

Everything lives in the "alerts" folder:
  alerts.csv          one row per alert (open it in Excel if you like - but close it before saving changes)
  snapshot_*.jpg      evidence photo for each alert
  clips/A0001.mp4     recording of the detection (replay button in the dashboard)
  live.jpg            latest camera frame (for the dashboard's live view)
  live_status.json    live camera data (fps, uptime, counts...)
  control.json        commands from the dashboard to the camera (e.g. stop)

Old alerts.csv files from the first version are upgraded automatically.
"""
import csv
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

BASE = Path(__file__).resolve().parent
ALERT_DIR = BASE / "alerts"
CLIP_DIR = ALERT_DIR / "clips"
CSV_PATH = ALERT_DIR / "alerts.csv"
LOCK_PATH = ALERT_DIR / ".alerts.lock"
LIVE_JPG = ALERT_DIR / "live.jpg"
STATUS_JSON = ALERT_DIR / "live_status.json"
CONTROL_JSON = ALERT_DIR / "control.json"

COLUMNS = [
    "alert_id", "timestamp", "location", "items", "count", "severity",
    "certainty", "reason", "snapshot", "video", "status",
    "reviewed_by", "review_time", "review_note",
    "action_type", "action_note", "action_by", "action_time",
    "penalty_amount", "penalty_ref",
]

# Status flow:
#   Pending review (AI unsure) -> Confirmed / Rejected   (staff decision)
#   Reported (AI confident) or Confirmed -> Action taken -> Closed
LEGACY_STATUS = {"Cleared": "Closed", "False alarm": "Rejected", "Assigned": "Reported"}


def ensure_dirs():
    CLIP_DIR.mkdir(parents=True, exist_ok=True)


@contextmanager
def _lock(timeout=5.0):
    """Tiny cross-platform file lock so the detector and dashboard never overwrite each other."""
    ensure_dirs()
    start = time.time()
    while True:
        try:
            os.close(os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.time() - start > timeout:     # stale lock from a crash
                try:
                    os.remove(LOCK_PATH)
                except OSError:
                    pass
                start = time.time()
            else:
                time.sleep(0.05)
    try:
        yield
    finally:
        try:
            os.remove(LOCK_PATH)
        except OSError:
            pass


def read_rows():
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        raw = list(csv.DictReader(f))
    rows = []
    for r in raw:
        row = {c: (r.get(c) or "") for c in COLUMNS}
        row["status"] = LEGACY_STATUS.get(row["status"], row["status"])
        if not row["certainty"]:
            row["certainty"] = "High"
        rows.append(row)
    return rows


def _write_rows(rows):
    ensure_dirs()
    tmp = CSV_PATH.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    last_err = None
    for _ in range(5):                       # Excel may briefly lock the file
        try:
            os.replace(tmp, CSV_PATH)
            return
        except PermissionError as e:
            last_err = e
            time.sleep(0.3)
    raise PermissionError(f"Cannot write {CSV_PATH.name}. Close it in Excel and try again.") from last_err


def _next_id(rows):
    nums = [int(r["alert_id"][1:]) for r in rows if r["alert_id"][1:].isdigit()]
    return f"A{(max(nums) + 1 if nums else 1):04d}"


def append_alert(**fields):
    """Add a new alert row; returns its alert_id."""
    with _lock():
        rows = read_rows()
        row = {c: "" for c in COLUMNS}
        row.update({k: v for k, v in fields.items() if k in COLUMNS})
        row["alert_id"] = _next_id(rows)
        rows.append(row)
        _write_rows(rows)
        return row["alert_id"]


def update_alert(alert_id, **fields):
    """Change some fields of one alert (only that row is touched)."""
    with _lock():
        rows = read_rows()
        for r in rows:
            if r["alert_id"] == alert_id:
                r.update({k: ("" if v is None else str(v)) for k, v in fields.items() if k in COLUMNS})
                _write_rows(rows)
                return True
    return False


# ---------- live camera helpers ----------
def write_json(path, data):
    try:
        ensure_dirs()
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_live_frame(jpeg_bytes):
    try:
        ensure_dirs()
        tmp = Path(str(LIVE_JPG) + ".tmp")
        tmp.write_bytes(jpeg_bytes)
        os.replace(tmp, LIVE_JPG)
    except OSError:
        pass


def send_command(cmd):
    write_json(CONTROL_JSON, {"command": cmd, "ts": time.time()})


def read_command():
    return read_json(CONTROL_JSON).get("command")


def clear_command():
    try:
        os.remove(CONTROL_JSON)
    except OSError:
        pass
