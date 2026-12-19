"""
monitor.py - the "brain" of the prototype (no camera or AI code in here).

It takes object detections frame by frame and decides when something
looks like ILLEGAL DUMPING:

  1. an object (bottle, bag, chair...) appears inside the monitored zone
     while a person is next to it,
  2. the person walks away,
  3. the object stays in the same place for N seconds.

Each alert has a CERTAINTY:
  * "High"   - the AI saw the whole story (person put it down and left) and the
               detections were confident  -> reported automatically.
  * "Unsure" - something is not clear (nobody was seen placing the object, or the
               detection confidence is low) -> sent to staff for MANUAL REVIEW.

Objects already in the zone when monitoring starts (the "baseline") are ignored,
so bins, benches, etc. do not trigger false alarms.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

Box = Tuple[float, float, float, float]  # x1, y1, x2, y2
PERSON = "person"
NEG_INF = float("-inf")

# Classes the stock YOLO (COCO) model knows that can stand in for "dumped waste".
# A custom-trained model (garbage bag, mattress, furniture...) replaces this later.
DEFAULT_WASTE_CLASSES = {
    "bottle", "cup", "bowl", "backpack", "handbag", "suitcase",
    "umbrella", "chair", "couch",
}


@dataclass
class Det:
    label: str
    conf: float
    box: Box


@dataclass
class Track:
    id: int
    label: str
    box: Box
    anchor: Tuple[float, float]   # centre where the object last "settled"
    first_seen: float
    last_seen: float
    last_moved: float
    last_person_near: float
    arrived_with_person: bool
    baseline: bool
    alerted: bool = False
    certainty: str = ""           # "High" / "Unsure" once decided
    reason: str = ""              # why the AI is unsure
    conf_sum: float = 0.0
    conf_n: int = 0

    @property
    def mean_conf(self) -> float:
        return self.conf_sum / self.conf_n if self.conf_n else 0.0


@dataclass
class Alert:
    time: float
    count: int
    severity: str
    labels: List[str]
    boxes: List[Box]
    certainty: str = "High"
    reason: str = ""


# ---------- small geometry helpers ----------
def _iou(a: Box, b: Box) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area = lambda r: max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


def _center(b: Box) -> Tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _dist(p: Tuple[float, float], q: Tuple[float, float]) -> float:
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5


def _in_zone(box: Box, zone: Box) -> bool:
    cx, cy = _center(box)
    return zone[0] <= cx <= zone[2] and zone[1] <= cy <= zone[3]


def _near(item: Box, person: Box, margin: float) -> bool:
    return not (
        item[2] + margin < person[0] or person[2] + margin < item[0]
        or item[3] + margin < person[1] or person[3] + margin < item[1]
    )


def severity_for(count: int) -> str:
    if count >= 4:
        return "High"
    if count >= 2:
        return "Medium"
    return "Low"


class DumpingMonitor:
    def __init__(
        self,
        zone: Box,
        waste_classes: Optional[set] = None,
        stationary_secs: float = 8.0,    # object must stay still this long
        person_gone_secs: float = 3.0,   # ...and nobody nearby for this long
        warmup_secs: float = 4.0,        # objects seen in this window = baseline
        lost_secs: float = 2.0,          # forget a track after this long unseen
        alert_lost_secs: float = 15.0,   # ...but remember FLAGGED objects longer (occlusion)
        move_tol: float = 40.0,          # pixels of movement that count as "moved"
        near_margin: float = 60.0,       # how close a person must be to an object
        match_dist: float = 80.0,        # max pixel jump when matching detections
        cooldown_secs: float = 10.0,     # min gap between alerts of the same kind
        unsure_conf: float = 0.50,       # mean detection confidence below this = unsure
    ):
        self.zone = zone
        self.waste_classes = set(waste_classes or DEFAULT_WASTE_CLASSES)
        self.stationary_secs = stationary_secs
        self.person_gone_secs = person_gone_secs
        self.warmup_secs = warmup_secs
        self.lost_secs = lost_secs
        self.alert_lost_secs = alert_lost_secs
        self.move_tol = move_tol
        self.near_margin = near_margin
        self.match_dist = match_dist
        self.cooldown_secs = cooldown_secs
        self.unsure_conf = unsure_conf
        self.reset()

    def reset(self) -> None:
        """Forget everything and start a new warm-up (re-learn the baseline)."""
        self.tracks: Dict[int, Track] = {}
        self._next_id = 1
        self._t0: Optional[float] = None
        self._last_alert = {"High": NEG_INF, "Unsure": NEG_INF}
        self._baseline_mem: List[Tuple[str, Tuple[float, float]]] = []

    # ---------- main entry point ----------
    def update(self, dets: List[Det], now: float) -> List[Alert]:
        if self._t0 is None:
            self._t0 = now
        persons = [d.box for d in dets if d.label == PERSON]
        items = [d for d in dets
                 if d.label in self.waste_classes and _in_zone(d.box, self.zone)]

        # match this frame's detections to existing tracks (greedy, best first)
        cands = []
        for i, d in enumerate(items):
            for tid, t in self.tracks.items():
                if t.label != d.label:
                    continue
                iou = _iou(d.box, t.box)
                dist = _dist(_center(d.box), _center(t.box))
                if iou >= 0.15 or dist <= self.match_dist:
                    cands.append((dist - 200 * iou, i, tid))
        cands.sort()
        used_i, used_t = set(), set()
        for _, i, tid in cands:
            if i in used_i or tid in used_t:
                continue
            used_i.add(i)
            used_t.add(tid)
            self._update_track(self.tracks[tid], items[i], persons, now)
        for i, d in enumerate(items):
            if i not in used_i:
                self._new_track(d, persons, now)

        # drop tracks that disappeared (picked up / left the zone)
        for tid in [k for k, t in self.tracks.items()
                    if now - t.last_seen > (self.alert_lost_secs if t.alerted else self.lost_secs)]:
            del self.tracks[tid]

        return self._check_alerts(now)

    # ---------- helpers ----------
    def _person_near(self, box: Box, persons: List[Box]) -> bool:
        return any(_near(box, p, self.near_margin) for p in persons)

    def _new_track(self, d: Det, persons: List[Box], now: float) -> None:
        near = self._person_near(d.box, persons)
        c = _center(d.box)
        baseline = (now - self._t0) < self.warmup_secs
        if baseline:
            self._baseline_mem.append((d.label, c))
        elif any(lbl == d.label and _dist(c, mc) <= self.move_tol
                 for lbl, mc in self._baseline_mem):
            baseline = True   # a background object that was briefly lost (flicker/occlusion)
        self.tracks[self._next_id] = Track(
            id=self._next_id, label=d.label, box=d.box, anchor=c,
            first_seen=now, last_seen=now, last_moved=now,
            last_person_near=now if near else NEG_INF,
            arrived_with_person=near and not baseline,
            baseline=baseline, conf_sum=d.conf, conf_n=1,
        )
        self._next_id += 1

    def _update_track(self, t: Track, d: Det, persons: List[Box], now: float) -> None:
        t.box = d.box
        t.last_seen = now
        t.conf_sum += d.conf
        t.conf_n += 1
        near = self._person_near(d.box, persons)
        if near:
            t.last_person_near = now
        c = _center(d.box)
        if _dist(c, t.anchor) > self.move_tol:      # the object was moved
            t.anchor = c
            t.last_moved = now
            if t.baseline:                          # someone moved a baseline object
                t.baseline = False
                t.arrived_with_person = near
            elif near:
                t.arrived_with_person = True

    def _check_alerts(self, now: float) -> List[Alert]:
        ready = [
            t for t in self.tracks.values()
            if not t.baseline and not t.alerted
            and now - t.last_moved >= self.stationary_secs
            and now - t.last_person_near >= self.person_gone_secs
        ]
        for t in ready:
            if not t.arrived_with_person:
                t.certainty, t.reason = "Unsure", "Nobody was seen placing this object"
            elif t.mean_conf < self.unsure_conf:
                t.certainty, t.reason = "Unsure", f"AI detection confidence is low ({t.mean_conf:.0%})"
            else:
                t.certainty, t.reason = "High", ""

        alerts: List[Alert] = []
        for kind in ("High", "Unsure"):
            group = [t for t in ready if t.certainty == kind]
            if not group or now - self._last_alert[kind] < self.cooldown_secs:
                continue
            for t in group:
                t.alerted = True
            self._last_alert[kind] = now
            flagged = [t for t in self.tracks.values() if t.alerted and t.certainty == kind]
            reasons = sorted({t.reason for t in group if t.reason})
            alerts.append(Alert(now, len(flagged), severity_for(len(flagged)),
                                [t.label for t in flagged], [t.box for t in flagged],
                                kind, "; ".join(reasons)))
        return alerts

    def track_state(self, t: Track, now: float) -> Tuple[str, float]:
        """For drawing: returns (state, seconds_stationary)."""
        if t.alerted:
            return ("DUMPED" if t.certainty == "High" else "UNSURE"), now - t.last_moved
        if t.baseline:
            return "baseline", 0.0
        if now - t.last_person_near < self.person_gone_secs:
            return "person near", 0.0
        return "stationary", now - t.last_moved
