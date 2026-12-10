#!/usr/bin/env python3
"""
idx3hb - heartbeat.csv: proof the app was running.

A silent gap (13 October to 10 December 2026) is indistinguishable from a quiet
market in disclosures.csv. This file makes it visible: one `tick` row per
heartbeat_minutes while the process is alive. A power cut leaves no `stop` row,
so the rule downstream is: no `tick` for more than 75 minutes = a gap.

Threads: check() is called from the dispatcher thread's idle loop, never from
the poll thread. start() runs once at the top of Watcher.run(); stop() runs on
whichever thread quits the app (the tray's os._exit follows it immediately, so
it must write synchronously).
"""

import csv
import os
import threading
import time
from datetime import datetime

COLUMNS = ["ts", "event", "version", "polls_ok", "polls_failed", "new_items",
           "newest_posted", "last_error"]

class Heartbeat:
    """`source` is the Watcher (or anything with .polls .failures .new_items
    .newest_posted .last_error .paused). `minutes` is a callable so a change in
    Options applies without a restart; 0 or less switches the file off."""

    def __init__(self, path, source, version, minutes, clock=time.time):
        self.path = path            # callable: the data dir can move at runtime
        self.source = source
        self.version = version
        self.minutes = minutes
        self.clock = clock
        self.running = False
        self._lock = threading.Lock()
        self._last_tick = 0.0
        self._snap = (0, 0, 0)
        self._paused = False
        self._errored = False

    def _enabled(self):
        try:
            return float(self.minutes() or 0) > 0
        except (TypeError, ValueError):
            return False

    def _counters(self):
        s = self.source
        return (s.polls, s.failures, s.new_items)

    def _write(self, event):
        """Caller holds the lock. Never raises: a locked or full disk must not
        take the engine down."""
        now = self.clock()
        cur = self._counters()
        d = [a - b for a, b in zip(cur, self._snap)]
        self._snap = cur
        row = [datetime.fromtimestamp(now).isoformat(" ", "seconds"), event,
               self.version, d[0], d[1], d[2],
               self.source.newest_posted or "",
               (self.source.last_error or "").replace("\n", " ")[:120]]
        try:
            path = self.path()
            new = not os.path.exists(path) or os.path.getsize(path) == 0
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(COLUMNS)
                w.writerow(row)
        except Exception:
            pass

    def start(self):
        with self._lock:
            if not self._enabled():
                return
            self.running = True
            self._last_tick = self.clock()
            self._snap = self._counters()
            self._paused = bool(self.source.paused)
            self._errored = bool(self.source.last_error) and not self._paused
            self._write("start")

    def stop(self):
        with self._lock:
            if self.running:
                self.running = False
                self._write("stop")

    def check(self):
        """Idle-loop hook: state changes first, then the periodic tick."""
        with self._lock:
            if not self.running or not self._enabled():
                return
            paused = bool(self.source.paused)
            if paused != self._paused:
                self._paused = paused
                self._write("pause" if paused else "resume")
            # the tray shows red for an error unless paused (paused wins)
            errored = bool(self.source.last_error) and not paused
            if errored and not self._errored:
                self._write("error")
            self._errored = errored
            if self.clock() - self._last_tick >= float(self.minutes()) * 60.0:
                self._last_tick = self.clock()
                self._write("tick")
