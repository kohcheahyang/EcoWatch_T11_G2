"""Run: python test_monitor.py  - checks the dumping logic with fake detections (no camera needed)."""
from monitor import Det, DumpingMonitor

ZONE = (0, 0, 640, 480)
FPS = 10


def run(scenario, seconds):
    m = DumpingMonitor(ZONE, stationary_secs=5, person_gone_secs=2,
                       warmup_secs=2, cooldown_secs=1)
    alerts = []
    for i in range(int(seconds * FPS)):
        t = i / FPS
        for a in m.update(scenario(t), t):
            alerts.append((t, a))
    return alerts


def person(t0, t1):
    return lambda t: [Det("person", .9, (100, 100, 220, 420))] if t0 <= t < t1 else []


def bottle_dropped(t, conf=.8):
    """Bottle is carried in by a person (t=3-4), then dropped at x=300."""
    if t < 3:
        return []
    x = 200 + min(t - 3, 1) * 100
    return [Det("bottle", conf, (x, 350, x + 30, 410))]


# 1) person drops a bottle and leaves -> ONE confident alert ~5 s after it was dropped
def s1(t):
    return person(3, 5)(t) + bottle_dropped(t)

a = run(s1, 14)
assert len(a) == 1, a
assert 8.5 < a[0][0] < 10.5, a[0][0]
assert a[0][1].severity == "Low" and a[0][1].certainty == "High"

# 2) bottle was already there at start (baseline) -> NO alert, even if a person walks by
def s2(t):
    return [Det("bottle", .8, (300, 350, 330, 410))] + person(6, 8)(t)

assert run(s2, 16) == []

# 3) person stays next to the bottle the whole time -> NO alert
def s3(t):
    standing_beside_it = [Det("person", .9, (250, 100, 340, 420))] if t >= 3 else []
    return standing_beside_it + bottle_dropped(t)

assert run(s3, 16) == []

# 4) two items dropped -> second alert escalates to Medium
def s4(t):
    out = bottle_dropped(t)
    if 3 <= t < 4:
        out += person(3, 4)(t)
    elif 4 <= t < 7:                      # person stands between the two items
        out.append(Det("person", .9, (250, 100, 340, 420)))
    if t >= 6:
        out.append(Det("cup", .8, (330, 350, 360, 400)))
    return out

a = run(s4, 16)
assert len(a) == 2 and a[1][1].count == 2 and a[1][1].severity == "Medium", a

# 5) object appears and NOBODY was seen placing it -> UNSURE alert (needs staff review)
def s5(t):
    return [Det("bottle", .9, (300, 350, 330, 410))] if t >= 4 else []

a = run(s5, 16)
assert len(a) == 1 and a[0][1].certainty == "Unsure", a
assert "Nobody" in a[0][1].reason

# 6) person drops it but the AI confidence is low -> UNSURE alert
def s6(t):
    return person(3, 5)(t) + bottle_dropped(t, conf=.40)

a = run(s6, 14)
assert len(a) == 1 and a[0][1].certainty == "Unsure" and "confidence" in a[0][1].reason, a

# 7) a background object is lost for 3 s (flicker) then comes back -> still ignored
def s7(t):
    bottle = [] if 3 <= t < 6.5 else [Det("bottle", .8, (300, 350, 330, 410))]
    return bottle + person(8, 9)(t)

assert run(s7, 20) == []

# 8) a flagged object is hidden for 3 s then reappears -> NO duplicate alert
def s8(t):
    out = person(3, 5)(t)
    if not (10 <= t < 13):
        out += bottle_dropped(t)
    return out

a = run(s8, 20)
assert len(a) == 1, a

print("All 8 scenarios passed.")
