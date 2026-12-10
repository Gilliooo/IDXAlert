#!/usr/bin/env python3
"""
test_heartbeat.py - heartbeat.csv rows, spacing and counters. Fake clock,
temp dir, no network. Run:  python test_heartbeat.py
"""

import csv
import os
import shutil
import tempfile
import time
from datetime import datetime

import idx3hb

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


class Src:
    polls = failures = new_items = 0
    newest_posted = ""
    last_error = None
    paused = False


class Clock:
    t = datetime(2026, 12, 10, 9, 0, 0).timestamp()

    def __call__(self):
        return self.t

    def advance(self, minutes):
        self.t += minutes * 60


tmp = tempfile.mkdtemp(prefix="idx3hb-")
path = os.path.join(tmp, "sub", "heartbeat.csv")
src, clock, mins = Src(), Clock(), [60]
hb = idx3hb.Heartbeat(lambda: path, src, "9.9", lambda: mins[0], clock)


def rows():
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


print("heartbeat tests\n")
hb.check()
check("nothing is written before start()", rows() == [])

src.polls, src.failures, src.new_items = 50, 1, 7      # before start: ignored
hb.start()
r = rows()
check("start writes one row with header, version and local time",
      len(r) == 1 and r[0]["event"] == "start" and r[0]["version"] == "9.9"
      and r[0]["ts"] == "2026-12-10 09:00:00", r)
check("the file header is the documented columns",
      open(path, encoding="utf-8").readline().strip().split(",") == idx3hb.COLUMNS)

clock.advance(59)
hb.check()
check("no tick before heartbeat_minutes", len(rows()) == 1)

src.polls, src.failures, src.new_items = 80, 3, 12
src.newest_posted, src.last_error = "2026-12-10 09:58:00", None
clock.advance(1)
hb.check()
r = rows()
check("a tick lands at 60 minutes", len(r) == 2 and r[1]["event"] == "tick")
check("counters are deltas since the previous row",
      (r[1]["polls_ok"], r[1]["polls_failed"], r[1]["new_items"]) == ("30", "2", "5"), r[1])
check("newest_posted is copied through", r[1]["newest_posted"] == "2026-12-10 09:58:00")

clock.advance(60)
hb.check()
r = rows()
check("the next tick's deltas restart from zero",
      r[2]["event"] == "tick" and (r[2]["polls_ok"], r[2]["new_items"]) == ("0", "0"))

# -- state changes ---------------------------------------------------------------
clock.advance(10)
src.paused = True
hb.check()
check("pausing writes a pause row", rows()[-1]["event"] == "pause")
hb.check()
check("...once", [x["event"] for x in rows()].count("pause") == 1)
src.paused = False
hb.check()
check("resuming writes a resume row", rows()[-1]["event"] == "resume")

src.last_error = "HTTP 403\nblocked " + "x" * 300
hb.check()
last = rows()[-1]
check("an error writes one error row, text shortened to one line",
      last["event"] == "error" and "\n" not in last["last_error"]
      and 0 < len(last["last_error"]) <= 120, last)
hb.check()
check("the same error does not repeat", [x["event"] for x in rows()].count("error") == 1)
src.last_error = None
hb.check()
src.last_error = "boom"
hb.check()
check("a new error after recovery writes a new row",
      [x["event"] for x in rows()].count("error") == 2)

src.paused, src.last_error = True, "boom"
n = len(rows())
hb.check()
check("paused wins over error (the tray shows amber)",
      [x["event"] for x in rows()][n:] == ["pause"])
src.paused = False

# -- tick spacing survives event rows ------------------------------------------------
src.last_error = None
hb.check()
before = [x["event"] for x in rows()].count("tick")
last_tick = hb._last_tick
clock.t = last_tick + 59 * 60
hb.check()
check("event rows do not reset the tick timer",
      [x["event"] for x in rows()].count("tick") == before)
clock.t = last_tick + 60 * 60
hb.check()
check("the tick is on time despite the events in between",
      [x["event"] for x in rows()].count("tick") == before + 1)

# -- stop ------------------------------------------------------------------------------
hb.stop()
check("stop writes a stop row", rows()[-1]["event"] == "stop")
hb.stop()
n = len(rows())
clock.advance(600)
hb.check()
check("stop is written once and ticks end after it", len(rows()) == n)

# -- a gap is visible ---------------------------------------------------------------------
ticks = [datetime.fromisoformat(x["ts"]) for x in rows() if x["event"] in ("tick", "start")]
check("tick spacing is 60 min in this run",
      all(abs((b - a).total_seconds() - 3600) < 1 for a, b in zip(ticks, ticks[1:])
          if (b - a).total_seconds() > 1800))

# -- config ---------------------------------------------------------------------------------
off = os.path.join(tmp, "off.csv")
mins[0] = 0
hb2 = idx3hb.Heartbeat(lambda: off, Src(), "9.9", lambda: mins[0], Clock())
hb2.start()
hb2.check()
hb2.stop()
check("heartbeat_minutes 0 writes nothing", not os.path.exists(off))

mins[0] = 5
hb3 = idx3hb.Heartbeat(lambda: path, Src(), "9.9", lambda: mins[0], clock)
hb3.start()
n = len(rows())
clock.advance(5)
hb3.check()
check("a changed interval applies without a restart",
      rows()[-1]["event"] == "tick" and len(rows()) == n + 1)

bad = idx3hb.Heartbeat(lambda: os.path.join(tmp, "x.txt", "y", "h.csv"),
                       Src(), "9.9", lambda: 60, clock)
open(os.path.join(tmp, "x.txt"), "w").close()
try:
    bad.start()
    bad.check()
    bad.stop()
    ok = True
except Exception:
    ok = False
check("an unwritable path never raises", ok)

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAILED:
    print("FAILED: %d" % len(FAILED))
    raise SystemExit(1)
print("all heartbeat tests passed")
