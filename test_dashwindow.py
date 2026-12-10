#!/usr/bin/env python3
"""
test_dashwindow.py - builds the dashboard against the fake toolkit.

No display, no network. Every data path is a temp dir.

Run:  python test_dashwindow.py
"""

import csv
import os
import shutil
import sys
import tempfile
import time

import test_window as TW


class FakeTree(TW.FW):
    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self.rows = {}
        self.tags = {}
        self.sel = []
        self.n = 0
        self.headings = {}

    def insert(self, parent, index, iid=None, values=(), tags=()):
        iid = "I%d" % self.n
        self.n += 1
        self.rows[iid] = list(values)
        self.tags[iid] = tuple(tags)

    def delete(self, *iids):
        for iid in iids:
            self.rows.pop(iid, None)
            self.tags.pop(iid, None)

    def get_children(self, *a):
        return list(self.rows)

    def selection(self):
        return list(self.sel)

    def heading(self, col, text=None, command=None):
        if text is not None:
            self.headings[col] = text
        if command:
            self.kw.setdefault("sorters", {})[col] = command


def main():
    tk, mb, wb = TW.install()
    sys.modules["tkinter.ttk"].Treeview = FakeTree
    sys.modules["tkinter.ttk"].Scrollbar = TW.FW
    sys.modules["tkinter"].Checkbutton = TW.FW
    import idx3
    import idx3dash
    import idx3dashwindow as D

    failures = []

    def check(name, cond, detail=""):
        print("  %-62s %s%s" % (name, "PASS" if cond else "FAIL",
                                "" if cond else "   <- " + str(detail)))
        if not cond:
            failures.append(name)

    print("dashboard window build test (fake toolkit)\n")

    tmp = tempfile.mkdtemp(prefix="idx3dashwin-")
    idx3.DATA_DIR = tmp
    idx3.STATE_PATH = os.path.join(tmp, "seen.json")
    idx3.LATENCY_PATH = os.path.join(tmp, "latency.csv")
    idx3.LOG_DIR = os.path.join(tmp, "logs")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(idx3.disclosures_path(), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(idx3dash.COLUMNS)
        w.writerow([now, "1", "BBCA", now, "Laporan A", "alerted", "watchlist:BBCA",
                    "https://x.test/a.pdf"])
        w.writerow([now, "2", "BBRI", now, "Laporan B", "alerted", "watchlist:BBRI",
                    "http://x.test/insecure.pdf"])
        w.writerow([now, "3", "TAPG", now, "Laporan C", "rejected",
                    "not in watchlist", "https://x.test/c.pdf"])

    cfg = idx3._merge(idx3.DEFAULT_CONFIG, {"log_summary_minutes": 0,
                                            "data_dir": tmp})
    watcher = idx3.Watcher(cfg)

    D._open["win"] = None
    D.open_window(lambda: watcher, {
        "Check now": lambda: watcher.request_check(),
        "Pause / Resume": lambda: watcher.set_paused(not watcher.paused),
        "Boom": lambda: 1 / 0})

    nb = [x for x in TW.CREATED["widgets"] if x.tabs]
    check("the window built", len(TW.CREATED["widgets"]) > 20)
    check("three tabs in JCIAlert's order: Alerts, Status, Actions",
          nb and nb[0].tabs == ["Alerts", "Status", "Actions"],
          nb[0].tabs if nb else None)

    bottom = [x for x in TW.CREATED["widgets"]
              if x.pack_args and x.pack_args.get("side") == "bottom"]
    expanding = [x for x in TW.CREATED["widgets"]
                 if x.pack_args and x.pack_args.get("expand")]
    order = TW.CREATED["widgets"].index
    check("the button bar is packed BEFORE the expanding notebook",
          bottom and expanding and order(bottom[0]) < order(expanding[0]))

    roots = [x for x in TW.CREATED["widgets"] if x.parent is None]
    check("every variable is bound to this window's root",
          TW.CREATED["vars"] and roots
          and all(v.master is roots[0] for v in TW.CREATED["vars"]),
          len(TW.CREATED["vars"]))

    trees = [x for x in TW.CREATED["widgets"] if isinstance(x, FakeTree)]
    alerts = trees[0]

    check("columns follow JCIAlert, title last and widest",
          alerts.kw["columns"] == ["seen_at", "ticker", "verdict", "reason", "title"],
          alerts.kw["columns"])
    check("filters: Search, Ticker, When, Show everything, Unopened only",
          all(t in TW.CREATED["labels"] for t in
              ("Search", "Ticker", "When", "Show everything", "Unopened only")),
          TW.CREATED["labels"])

    def col(n):
        return [r[n] for r in alerts.rows.values()]

    check("alerts only by default", len(alerts.rows) == 2, alerts.rows)
    check("unopened rows are tinted",
          all(t == ("unread",) for t in alerts.tags.values()), alerts.tags)
    bools = [v for v in TW.CREATED["vars"] if isinstance(v._v, bool)]
    every, unread = bools[0], bools[1]
    every.set(True)
    check("'Show everything' adds the rejected row", len(alerts.rows) == 3)
    check("the rejected row shows its status and reason",
          "rejected" in col(2) and "not in watchlist" in col(3), alerts.rows)
    every.set(False)
    text = next(v for v in TW.CREATED["vars"] if v._v == "")
    text.set("laporan a")
    check("search narrows the rows", len(alerts.rows) == 1, alerts.rows)
    text.set("")

    period = next(v for v in TW.CREATED["vars"] if v._v == "All")
    period.set("Today")
    check("the When dropdown filters (today still has these rows)",
          len(alerts.rows) == 2)
    period.set("All")

    alerts.kw["sorters"]["ticker"]()
    first = col(1)[0]
    alerts.kw["sorters"]["ticker"]()
    check("clicking a heading sorts, clicking again reverses",
          first == "BBCA" and col(1)[0] == "BBRI", alerts.rows)
    check("the sorted column carries an arrow",
          "v" in alerts.headings.get("ticker", ""), alerts.headings)

    # opening a row marks it read, persists, and un-tints it
    wb.opened.clear()
    alerts.sel = [next(i for i, r in alerts.rows.items() if r[1] == "BBCA")]
    alerts.bindings["<Double-1>"][0](None)
    check("double-click opens the https PDF",
          wb.opened == ["https://x.test/a.pdf"], wb.opened)
    check("opening marks the row opened and saves it",
          "https://x.test/a.pdf" in idx3dash.load_opened(
              os.path.join(tmp, "opened.json")))
    check("the opened row loses its tint",
          sorted(alerts.tags.values()) == [(), ("unread",)], alerts.tags)
    unread.set(True)
    check("'Unopened only' hides it", len(alerts.rows) == 1, alerts.rows)
    unread.set(False)
    wb.opened.clear()
    alerts.sel = [next(i for i, r in alerts.rows.items() if r[1] == "BBRI")]
    alerts.bindings["<Double-1>"][0](None)
    check("a non-https link is never opened", wb.opened == [], wb.opened)

    # footer lines
    texts = [str(x.kw.get("text", "")) for x in TW.CREATED["widgets"]]
    footer = [t for t in texts if "disclosures -" in t]
    check("the summary line counts what is shown",
          footer and "of 3 disclosures" in footer[-1], footer)
    every.set(True)
    texts = [str(x.kw.get("text", "")) for x in TW.CREATED["widgets"]]
    why = [t for t in texts if t.startswith("not alerted:")]
    check("the 'not alerted' line explains the rejections",
          why and "1x not in watchlist" in why[-1], why)
    every.set(False)

    # status tab
    labels = dict(idx3dash.status_rows(watcher, time.time()))
    check("status shows state and every client",
          labels.get("State") == "ok"
          and any(k.startswith("Client ") for k in labels), labels)
    watcher.last_error = "every client failed - curl: HTTP 403"
    watcher.consecutive_failures = 2
    watcher.retry_at = time.time() + 120
    for h in watcher.fetcher.health:
        h.lost(idx3.idx3net.Refused(403, h.name), cool=300)
    rows = dict(idx3dash.status_rows(watcher, time.time()))
    check("a forced failure shows error, retry countdown and cooling clients",
          rows["State"] == "error" and rows["Next retry"].startswith("in 1")
          and rows["Consecutive failures"] == "2"
          and any(v.startswith("cooling") for k, v in rows.items()
                  if k.startswith("Client ")), rows)
    check("the Status tab text carries those lines",
          "error" in D.status_text(watcher, time.time()))

    # bar = Close / Refresh / Open PDF / Mark all opened; the rest are Actions
    for label in ("Close", "Refresh", "Open PDF", "Mark all opened",
                  "Check now", "Pause / Resume"):
        check("the %r button exists" % label, label in TW.CREATED["buttons"],
              sorted(TW.CREATED["buttons"]))
    TW.CREATED["buttons"]["Pause / Resume"]()
    check("Pause / Resume pauses the engine", watcher.paused is True)
    TW.CREATED["buttons"]["Pause / Resume"]()
    check("and resumes it", watcher.paused is False)
    TW.CREATED["buttons"]["Check now"]()
    check("Check now asks the engine", watcher.wake.is_set())
    try:
        TW.CREATED["buttons"]["Boom"]()
        boom_ok = True
    except Exception:
        boom_ok = False
    check("a failing action is reported, never raised", boom_ok)
    TW.CREATED["buttons"]["Mark all opened"]()
    check("Mark all opened clears every tint",
          all(t == () for t in alerts.tags.values()), alerts.tags)

    D._open["win"] = None
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d checks failed" % len(failures) if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
