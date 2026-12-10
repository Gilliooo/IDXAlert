#!/usr/bin/env python3
"""
test_selfheal.py - the app recovers from blocks and outages on its own.

Offline: no network, no display. Run:  python test_selfheal.py
"""

import sys
from datetime import datetime

import idx3
import idx3net

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


def test_fetcher_reset():
    f = idx3net.Fetcher(allow=["keepalive", "urllib"], prefer="urllib",
                        log=lambda m: None)
    old_clients = [h.client for h in f.health]
    skew = f.skew
    for h in f.health:
        h.lost(idx3net.Refused(403, h.name), cool=300)
    check("setup: every client is cooling", not any(h.available for h in f.health))
    f.reset()
    check("reset: clients are rebuilt",
          all(h.client is not o for h, o in zip(f.health, old_clients)))
    check("reset: cooldowns and refusals are cleared",
          all(h.available and h.refusals == 0 and h.fail == 0 for h in f.health))
    check("reset: the clock-skew estimate is kept", f.skew is skew)
    check("reset: the preferred client keeps its head start",
          f.by_name["urllib"].ok == 1 and f.by_name["keepalive"].ok == 0)
    check("reset: same client set as before",
          [h.name for h in f.health] == ["keepalive", "urllib"])


class _W:
    """Just the fields Watcher.backoff reads."""
    def __init__(self, n, err):
        self.consecutive_failures, self.last_error = n, err


def wait(n, err):
    return idx3.Watcher.backoff(_W(n, err))


def test_backoff():
    block = "every client failed - curl: HTTP 403"
    check("no failures -> no wait", wait(0, None) == 0)
    check("a block waits 150s first", wait(1, block) == 150)
    check("a block doubles", wait(2, block) == 300)
    check("a block caps at 600s", wait(3, block) == 600 and wait(9, block) == 600)
    check("429 counts as a block", wait(1, "HTTP 429") == 150)
    dns = "every client failed - keepalive: [Errno 11001] getaddrinfo failed"
    check("an outage retries in 10s", wait(1, dns) == 10)
    check("an outage doubles", wait(2, dns) == 20 and wait(3, dns) == 40)
    check("an outage never waits more than 60s",
          wait(4, dns) == 60 and wait(30, dns) == 60)
    check("503 is an outage, not a block", wait(1, "HTTP 503") == 10)


class _Fetcher:
    def __init__(self):
        self.resets = 0

    def reset(self):
        self.resets += 1


def heal(n, err):
    w = _W(n, err)
    w.fetcher = _Fetcher()
    w._last_reset = 0.0
    w.rebuild = lambda why, now=None: idx3.Watcher.rebuild(w, why, now)
    idx3.Watcher.heal(w)
    return w.fetcher.resets


def test_heal():
    block = "every client failed - curl: HTTP 403"
    dns = "getaddrinfo failed"
    check("a block rebuilds the clients at once", heal(1, block) == 1)
    check("one blip does not", heal(1, dns) == 0 and heal(2, dns) == 0)
    check("the 3rd outage failure rebuilds", heal(3, dns) == 1)
    check("and every 3rd after", heal(6, dns) == 1 and heal(7, dns) == 0)


class _P:
    base = 22.0


class _S:
    """Fields the wake/stall checks read."""
    def __init__(self, last_tick, last_poll, last_reset=0.0):
        self.planner = _P()
        self._last_tick, self.last_poll_at, self._last_reset = (
            last_tick, last_poll, last_reset)
        self._started = 0.0
        self.fetcher = _Fetcher()
        self.consecutive_failures, self.last_error = 1, "x"


def test_wake_and_stall():
    s = _S(last_tick=1000.0, last_poll=1000.0)
    check("a normal tick gap is not a wake", not idx3.Watcher.woke_up(s, 1030.0))
    s = _S(last_tick=1000.0, last_poll=1000.0)
    check("a long gap (sleep/hibernate) is a wake", idx3.Watcher.woke_up(s, 1300.0))
    check("a wake moves the tick marker", s._last_tick == 1300.0)

    s = _S(last_tick=0, last_poll=1000.0)
    check("recent success is not a stall", not idx3.Watcher.stalled(s, 1500.0))
    check("10 min without a success is a stall",
          idx3.Watcher.stalled(s, 1000.0 + 601))
    s._last_reset = 1000.0 + 601
    check("after a rebuild the stall clock restarts",
          not idx3.Watcher.stalled(s, 1000.0 + 700))
    s = _S(last_tick=0, last_poll=None)
    s._started = 1000.0
    check("no success yet counts from start",
          idx3.Watcher.stalled(s, 1000.0 + 601))
    s = _S(last_tick=0, last_poll=1000.0)
    idx3.Watcher.rebuild(s, "test", 1234.0)
    check("rebuild resets the fetcher and stamps the time",
          s.fetcher.resets == 1 and s._last_reset == 1234.0)


def test_stale_window():
    cfg = idx3.DEFAULT_CONFIG
    at = lambda d, h, m=0: idx3.in_active_hours(
        cfg, "stale_feed_hours", datetime(2026, 10, d, h, m))
    check("weekday mid-morning is inside the window", at(7, 10))     # Wed
    check("weekday evening is outside", not at(7, 17))
    check("weekday early morning is outside", not at(7, 8))
    check("Saturday is outside", not at(10, 11))
    check("Sunday is outside", not at(11, 11))
    check("active_hours keeps its old default (always on)",
          idx3.in_active_hours(cfg, now=datetime(2026, 10, 10, 3)))

    class FW:
        cfg = idx3.DEFAULT_CONFIG
        feed_age_minutes = 5.0
        _stale_warned = 0.0

    old = idx3.in_active_hours
    try:
        idx3.in_active_hours = lambda cfg, key="active_hours", now=None: False
        w = FW()
        idx3.Watcher._check_freshness(w, [{"posted": "2020-01-01 09:00:00"}])
        check("outside the window a stale feed clears the age (icon stays green)",
              w.feed_age_minutes is None)
        idx3.in_active_hours = lambda cfg, key="active_hours", now=None: True
        w = FW()
        idx3.Watcher._check_freshness(w, [{"posted": "2020-01-01 09:00:00"}])
        check("inside the window a stale feed keeps its age (icon goes blue)",
              w.feed_age_minutes and w.feed_age_minutes > 90)
    finally:
        idx3.in_active_hours = old


if __name__ == "__main__":
    print("self-heal tests\n")
    test_fetcher_reset()
    test_backoff()
    test_heal()
    test_wake_and_stall()
    test_stale_window()
    if FAILED:
        print("\n%d FAILED" % len(FAILED))
        sys.exit(1)
    print("\nall checks passed")
