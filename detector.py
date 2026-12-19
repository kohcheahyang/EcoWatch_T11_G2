#!/usr/bin/env python3
"""
detector.py - EcoWatch Desa Mentari prototype: AI illegal-dumping detection.

Runs continuously on a webcam (or video file / IP camera) until you quit.
When an object is left behind it will:
  * show an alert on screen (red = AI confident, purple = AI unsure -> staff must review),
  * save a snapshot and a RECORDING of the event (a few seconds before + after),
  * log the alert to alerts/alerts.csv (read by dashboard.py),
  * stream the live frame + camera data to the dashboard (alerts/live.jpg, live_status.json),
  * optionally send a Telegram message.

Keys (in the camera window): q = quit   f = fullscreen on/off   r = redraw zone   b = re-learn baseline
The camera window can also be resized by dragging its edges or pressing the maximise button.
The dashboard also has a "Stop camera" button.
"""
import argparse
import os
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime

import cv2
import numpy as np

import store
from monitor import DEFAULT_WASTE_CLASSES, PERSON, Det, DumpingMonitor

RED, ORANGE, GREEN, GREY, WHITE, YELLOW, MAGENTA = (
    (0, 0, 255), (0, 165, 255), (0, 200, 0), (160, 160, 160),
    (255, 255, 255), (0, 255, 255), (200, 0, 200))
WINDOW = "EcoWatch Desa Mentari - AI dumping detection (q = quit, f = fullscreen)"


def parse_args():
    p = argparse.ArgumentParser(description="AI illegal dumping detection demo")
    p.add_argument("--source", default="0", help="0 = webcam, or path/URL of a video / RTSP stream")
    p.add_argument("--model", default="yolov8n.pt", help="YOLO weights (use your own best.pt later)")
    p.add_argument("--location", default="Block A rubbish area (demo)", help="name saved in alerts")
    p.add_argument("--conf", type=float, default=0.35, help="detection confidence threshold")
    p.add_argument("--unsure-conf", type=float, default=0.50,
                   help="if the AI's average confidence on an object is below this, send it for manual review")
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--width", type=int, default=1280, help="processing width in pixels (lower = faster)")
    p.add_argument("--cam-width", type=int, default=1280, help="ask the webcam for this width (HD)")
    p.add_argument("--cam-height", type=int, default=720, help="ask the webcam for this height (HD)")
    p.add_argument("--win-width", type=int, default=1280, help="size of the camera window on screen")
    p.add_argument("--fullscreen", action="store_true", help="start the camera window in fullscreen")
    p.add_argument("--stationary", type=float, default=8.0, help="seconds an object must stay still")
    p.add_argument("--gone", type=float, default=3.0, help="seconds nobody must be near it")
    p.add_argument("--warmup", type=float, default=4.0, help="seconds used to learn the baseline")
    p.add_argument("--pre", type=float, default=15.0, help="seconds of video to keep BEFORE an alert")
    p.add_argument("--post", type=float, default=5.0, help="seconds of video to record AFTER an alert")
    p.add_argument("--live-fps", type=float, default=5.0, help="how often the dashboard live view updates")
    p.add_argument("--classes", default=",".join(sorted(DEFAULT_WASTE_CLASSES)),
                   help="comma-separated class names treated as waste")
    p.add_argument("--zone", default="", help="x1,y1,x2,y2 monitoring zone (skips the mouse selection)")
    p.add_argument("--blur", action="store_true", help="blur people in snapshots/recordings (privacy mode)")
    p.add_argument("--no-window", action="store_true", help="run without the camera window (dashboard only)")
    return p.parse_args()


# ---------------------------------------------------------------- camera
def open_source(src, cam_w=0, cam_h=0):
    live = src.isdigit() or "://" in src
    if src.isdigit():
        idx, cap = int(src), None
        if os.name == "nt":                      # DirectShow opens Windows webcams faster/more reliably
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = None
        if cap is None:
            cap = cv2.VideoCapture(idx)
    else:
        cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        sys.exit(f"Could not open source '{src}'. Is another app using the camera?")
    if src.isdigit() and cam_w and cam_h:         # ask the webcam for a bigger picture (it may refuse)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, cam_w)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cam_h)
    return cap, live


def read_frame(cap, width):
    ok, frame = cap.read()
    if not ok:
        return None
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, int(h * width / w)))
    return frame


def make_window(name, frame, win_w, fullscreen):
    """A resizable window (drag the edges / maximise) that can also start fullscreen."""
    cv2.namedWindow(name, cv2.WINDOW_NORMAL)
    h, w = frame.shape[:2]
    cv2.resizeWindow(name, win_w, max(240, int(win_w * h / w)))
    if fullscreen:
        cv2.setWindowProperty(name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)


def set_fullscreen(name, on):
    cv2.setWindowProperty(name, cv2.WND_PROP_FULLSCREEN,
                          cv2.WINDOW_FULLSCREEN if on else cv2.WINDOW_NORMAL)


ZONE_WINDOW = "Select the monitoring zone"


def select_zone(frame, win_w=1280, fullscreen=False):
    make_window(ZONE_WINDOW, frame, win_w, fullscreen)
    shown = frame.copy()
    cv2.putText(shown, "Drag a box over the area to monitor, then press ENTER  (ESC = whole frame)",
                (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, YELLOW, 2)
    r = cv2.selectROI(ZONE_WINDOW, shown, showCrosshair=False)
    cv2.destroyAllWindows()
    cv2.waitKey(1)
    x, y, w, h = [int(v) for v in r]
    if w < 20 or h < 20:
        return (0, 0, frame.shape[1], frame.shape[0])
    return (x, y, x + w, y + h)


# ---------------------------------------------------------------- drawing
def blur_people(img, boxes):
    for x1, y1, x2, y2 in boxes:
        x1, y1 = max(0, int(x1)), max(0, int(y1))
        x2, y2 = min(img.shape[1], int(x2)), min(img.shape[0], int(y2))
        if x2 - x1 > 4 and y2 - y1 > 4:
            img[y1:y2, x1:x2] = cv2.GaussianBlur(img[y1:y2, x1:x2], (99, 99), 0)


def label_box(img, box, text, color):
    x1, y1, x2, y2 = [int(v) for v in box]
    cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
    cv2.putText(img, text, (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)


def draw_scene(frame, monitor, persons, now, blur, fps, banner, recording):
    out = frame.copy()
    if blur:
        blur_people(out, persons)
    z = monitor.zone
    cv2.rectangle(out, (z[0], z[1]), (z[2], z[3]), YELLOW, 2)
    cv2.putText(out, "MONITORED ZONE", (z[0] + 4, z[1] + 18),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, YELLOW, 2)
    for p in persons:
        label_box(out, p, "person", GREEN)
    n_flag = 0
    for t in monitor.tracks.values():
        if now - t.last_seen > 1.0:              # not visible right now
            continue
        state, secs = monitor.track_state(t, now)
        if state == "DUMPED":
            n_flag += 1
            label_box(out, t.box, f"{t.label}: DUMPED", RED)
        elif state == "UNSURE":
            n_flag += 1
            label_box(out, t.box, f"{t.label}: UNSURE - staff review", MAGENTA)
        elif state == "stationary":
            label_box(out, t.box, f"{t.label} {secs:.0f}/{monitor.stationary_secs:.0f}s", ORANGE)
        elif state == "person near":
            label_box(out, t.box, f"{t.label} (person near)", WHITE)
        else:
            label_box(out, t.box, f"{t.label} (baseline)", GREY)
    warm = monitor._t0 is not None and (now - monitor._t0) < monitor.warmup_secs
    status = "LEARNING BASELINE..." if warm else "MONITORING"
    cv2.putText(out, f"{status} | FPS {fps:.0f} | flagged items: {n_flag}", (10, out.shape[0] - 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, WHITE, 2)
    if recording:
        cv2.circle(out, (out.shape[1] - 70, out.shape[0] - 18), 7, RED, -1)
        cv2.putText(out, "REC", (out.shape[1] - 55, out.shape[0] - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, WHITE, 2)
    if banner and now < banner[0]:
        cv2.rectangle(out, (0, 0), (out.shape[1], 40), banner[2], -1)
        cv2.putText(out, banner[1], (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, WHITE, 2)
    return out


# ---------------------------------------------------------------- recording
def write_clip(alert_id, frames):
    """Encode the buffered JPEG frames to an H.264 mp4 (plays inside the dashboard)."""
    try:
        if len(frames) < 2:
            return
        store.ensure_dirs()
        path = store.CLIP_DIR / f"{alert_id}.mp4"
        dur = max(frames[-1][0] - frames[0][0], 0.1)
        fps = max(2.0, min(30.0, (len(frames) - 1) / dur))   # real-time playback speed
        decode = lambda jpg: cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        try:
            import imageio.v2 as imageio
            writer = imageio.get_writer(str(path), fps=fps, codec="libx264", pixelformat="yuv420p",
                                        macro_block_size=1, quality=7)
            try:
                for _, jpg in frames:
                    img = decode(jpg)
                    h, w = img.shape[:2]
                    writer.append_data(cv2.cvtColor(img[:h // 2 * 2, :w // 2 * 2], cv2.COLOR_BGR2RGB))
            finally:
                writer.close()
        except ImportError:                       # fallback: may NOT play inside the browser
            print("WARNING: imageio-ffmpeg is not installed, so this recording may not play in the dashboard.")
            print("         Fix: pip install -r requirements.txt   (then python fix_clips.py for old clips)")
            first = decode(frames[0][1])
            size = (first.shape[1], first.shape[0])
            vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"avc1"), fps, size)   # H.264 if available
            if not vw.isOpened():
                vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
            for _, jpg in frames:
                vw.write(decode(jpg))
            vw.release()
        store.update_alert(alert_id, video=path.name)
        print(f"[REC] saved recording {path.name} ({len(frames)} frames, {dur:.0f}s)")
    except Exception as e:                       # never crash the camera loop
        print("Recording failed:", e)


class ClipRecorder:
    """Keeps the last few seconds in memory (as small JPEGs); on an alert it saves before + after."""

    def __init__(self, pre_secs, post_secs):
        self.pre, self.post = pre_secs, post_secs
        self.buf, self.pending, self.threads = deque(), [], []

    def add(self, t, img):
        ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            return
        item = (t, jpg.tobytes())
        self.buf.append(item)
        while self.buf and self.buf[0][0] < t - self.pre:
            self.buf.popleft()
        for p in list(self.pending):
            p["frames"].append(item)
            if t >= p["end"]:
                self._finish(p)

    def start(self, alert_id, t):
        self.pending.append({"id": alert_id, "frames": list(self.buf), "end": t + self.post})

    def _finish(self, p):
        self.pending.remove(p)
        th = threading.Thread(target=write_clip, args=(p["id"], p["frames"]))
        th.start()
        self.threads.append(th)

    @property
    def recording(self):
        return bool(self.pending)

    def flush(self):
        for p in list(self.pending):
            self._finish(p)
        for th in self.threads:
            th.join(timeout=90)


# ---------------------------------------------------------------- alerts
def send_telegram(text, photo_path):
    """Optional. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables."""
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return
    try:
        import requests
        with open(photo_path, "rb") as f:
            requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                          data={"chat_id": chat, "caption": text}, files={"photo": f}, timeout=10)
    except Exception as e:
        print("Telegram failed:", e)


def save_alert(alert, annotated, location):
    store.ensure_dirs()
    ts = datetime.now()
    snap = store.ALERT_DIR / f"snapshot_{ts:%Y%m%d_%H%M%S}_{alert.certainty}.jpg"
    cv2.imwrite(str(snap), annotated)
    items = ", ".join(f"{k} x{v}" for k, v in Counter(alert.labels).items())
    unsure = alert.certainty == "Unsure"
    alert_id = store.append_alert(
        timestamp=ts.strftime("%Y-%m-%d %H:%M:%S"), location=location, items=items,
        count=alert.count, severity=alert.severity, certainty=alert.certainty,
        reason=alert.reason, snapshot=snap.name,
        status="Pending review" if unsure else "Reported")
    tag = "AI UNSURE - needs staff review" if unsure else "Possible illegal dumping"
    print(f"[ALERT {alert_id}] {ts:%H:%M:%S} {location} | {items} | {alert.severity} | {tag}"
          + (f" ({alert.reason})" if alert.reason else ""))
    send_telegram(f"{tag}\nLocation: {location}\nItems: {items}\nSeverity: {alert.severity}"
                  + (f"\nReason: {alert.reason}" if alert.reason else "") + f"\nAlert ID: {alert_id}", snap)
    return alert_id


# ---------------------------------------------------------------- main
def main():
    args = parse_args()
    try:
        from ultralytics import YOLO
    except ImportError:
        sys.exit("Please run:  pip install -r requirements.txt")

    try:
        import imageio_ffmpeg  # noqa: F401
    except ImportError:
        print("WARNING: imageio-ffmpeg is missing - recordings will NOT play in the dashboard.")
        print("         Stop (q), run:  pip install -r requirements.txt   then start again.\n")
    print("Loading model (first run downloads ~6 MB)...")
    model = YOLO(args.model)
    waste = {c.strip() for c in args.classes.split(",") if c.strip()}
    cap, live = open_source(args.source, args.cam_width, args.cam_height)
    fps_src = cap.get(cv2.CAP_PROP_FPS) or 30

    frame = read_frame(cap, args.width)
    if frame is None:
        sys.exit("Could not read a frame from the source.")
    if args.zone:
        zone = tuple(int(v) for v in args.zone.split(","))
    elif args.no_window:
        zone = (0, 0, frame.shape[1], frame.shape[0])
    else:
        zone = select_zone(frame, args.win_width, args.fullscreen)

    def make_monitor(z):
        return DumpingMonitor(z, waste, stationary_secs=args.stationary,
                              person_gone_secs=args.gone, warmup_secs=args.warmup,
                              unsure_conf=args.unsure_conf)

    monitor = make_monitor(zone)
    recorder = ClipRecorder(args.pre, args.post)
    store.ensure_dirs()
    store.clear_command()

    started = time.time()
    status = {"location": args.location, "source": args.source, "model": args.model,
              "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "resolution": f"{frame.shape[1]}x{frame.shape[0]}", "alerts_this_session": 0,
              "last_alert_id": "", "last_alert_time": ""}
    fullscreen = args.fullscreen
    if not args.no_window:
        make_window(WINDOW, frame, args.win_width, fullscreen)
    banner, frame_idx, fps = None, 0, 0.0
    last_t, last_live, last_cmd = time.perf_counter(), 0.0, 0.0
    print("Camera running. Press q in the window (or Stop in the dashboard) to quit.")
    print("Step out of the frame during the first few seconds so it can learn the background.")

    try:
        while True:
            if time.time() - last_cmd > 0.5:      # commands from the dashboard
                last_cmd = time.time()
                if store.read_command() == "stop":
                    print("Stop command received from the dashboard.")
                    break
            frame = read_frame(cap, args.width)
            if frame is None:
                print("No more frames (video ended or camera disconnected).")
                break
            now = (time.time() if live else frame_idx / fps_src)
            frame_idx += 1

            res = model.predict(frame, imgsz=args.imgsz, conf=args.conf, verbose=False)[0]
            dets = []
            for b in res.boxes:
                label = res.names[int(b.cls[0])]
                if label == PERSON or label in waste:
                    dets.append(Det(label, float(b.conf[0]), tuple(b.xyxy[0].tolist())))
            persons = [d.box for d in dets if d.label == PERSON]

            alerts = monitor.update(dets, now)
            for a in alerts:
                if a.certainty == "High":
                    banner = (now + 6, f"POSSIBLE ILLEGAL DUMPING - severity {a.severity}", RED)
                else:
                    banner = (now + 6, "AI UNSURE - SENT FOR STAFF REVIEW", MAGENTA)

            t_perf = time.perf_counter()
            fps = 0.9 * fps + 0.1 * (1 / max(t_perf - last_t, 1e-6))
            last_t = t_perf
            display = draw_scene(frame, monitor, persons, now, args.blur, fps, banner, recorder.recording)

            recorder.add(now, display)
            for a in alerts:
                try:
                    alert_id = save_alert(a, display, args.location)
                    recorder.start(alert_id, now)
                    status["alerts_this_session"] += 1
                    status["last_alert_id"] = alert_id
                    status["last_alert_time"] = datetime.now().strftime("%H:%M:%S")
                except PermissionError as e:
                    print("Could not save alert:", e)

            if time.time() - last_live >= 1 / max(args.live_fps, 0.5):     # feed the dashboard
                last_live = time.time()
                ok, jpg = cv2.imencode(".jpg", display, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    store.write_live_frame(jpg.tobytes())
                visible = [t for t in monitor.tracks.values() if now - t.last_seen <= 1.0]
                status.update({
                    "state": "ONLINE", "heartbeat": time.time(),
                    "uptime_s": int(time.time() - started), "fps": round(fps, 1),
                    "persons": len(persons), "objects_in_zone": len(visible),
                    "flagged_items": sum(t.alerted for t in visible),
                    "learning_baseline": monitor._t0 is not None and (now - monitor._t0) < monitor.warmup_secs,
                    "recording": recorder.recording})
                store.write_json(store.STATUS_JSON, status)

            if not args.no_window:
                cv2.imshow(WINDOW, display)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q") or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                    break
                if key == ord("f"):
                    fullscreen = not fullscreen
                    set_fullscreen(WINDOW, fullscreen)
                if key == ord("r"):
                    monitor = make_monitor(select_zone(frame, args.win_width, fullscreen))
                    make_window(WINDOW, frame, args.win_width, fullscreen)
                if key == ord("b"):
                    monitor.reset()
    except KeyboardInterrupt:
        print("Interrupted.")
    finally:
        status.update({"state": "OFFLINE", "heartbeat": time.time(), "recording": False})
        store.write_json(store.STATUS_JSON, status)
        store.clear_command()
        print("Saving any recordings in progress...")
        recorder.flush()
        cap.release()
        cv2.destroyAllWindows()
        print("Camera stopped.")


if __name__ == "__main__":
    main()
