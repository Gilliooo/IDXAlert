#!/usr/bin/env python3
"""
test_dash.py - the disclosures log behind the dashboard, and its filters.

Pure data, no display. Every path is a temp dir: the user's real
disclosures.csv must never see a test row.

Run:  python test_dash.py
"""

import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta

import idx3
import idx3dash

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


def item(key, ticker, title, url="https://x.test/a.pdf"):
    return {"key": key, "ticker": ticker, "title": title,
            "posted": "2026-10-09 10:00:00", "files": [{"url": url, "name": "a"}]}


tmp = tempfile.mkdtemp(prefix="idx3dash-")
path = os.path.join(tmp, "disclosures.csv")
print("dashboard data tests\n")

# -- the reason text --------------------------------------------------------
cfg = {"watchlist": ["BBCA"], "keywords": [], "exclude_keywords": ["kepemilikan"]}
check("a watchlist hit says which ticker",
      idx3.filter_reason(item("1", "BBCA", "Laporan"), cfg) == (True, "watchlist:BBCA"))
check("a ticker outside the watchlist is rejected with that reason",
      idx3.filter_reason(item("2", "TAPG", "Laporan"), cfg) == (False, "not in watchlist"))
check("an excluded keyword names the keyword",
      idx3.filter_reason(item("3", "BBCA", "Laporan Kepemilikan Saham"), cfg)
      == (False, "excluded:kepemilikan"))
check("a missing keyword is rejected with that reason",
      idx3.filter_reason(item("4", "BBCA", "Laporan"), {"keywords": ["dividen"]})
      == (False, "no keyword match"))
check("a keyword hit names the keyword",
      idx3.filter_reason(item("5", "BBCA", "Pembagian Dividen"), {"keywords": ["dividen"]})
      == (True, "keyword:dividen"))
check("empty filters admit everything with reason 'all'",
      idx3.filter_reason(item("6", "ZZZZ", "x"), {}) == (True, "all"))
check("matches() agrees with filter_reason()",
      idx3.matches(item("2", "TAPG", "x"), cfg) is False
      and idx3.matches(item("1", "BBCA", "x"), cfg) is True)

# -- writing -----------------------------------------------------------------
store = idx3dash.Store(path)
store.append([(item("1", "BBCA", "Laporan"), True, "watchlist:BBCA"),
              (item("2", "TAPG", "Lain, \"dengan\" koma"), False, "not in watchlist")])
rows = idx3dash.load(path)
check("two decisions make two rows", len(rows) == 2, rows)
check("verdict is alerted/rejected",
      [r["verdict"] for r in rows] == ["alerted", "rejected"])
check("commas and quotes survive the CSV",
      rows[1]["title"] == 'Lain, "dengan" koma')
check("the first attachment url is kept", rows[0]["url"] == "https://x.test/a.pdf")
check("a missing file loads as empty", idx3dash.load(os.path.join(tmp, "no.csv")) == [])
store.append([])
check("appending nothing is a no-op", len(idx3dash.load(path)) == 2)

# -- never raises ------------------------------------------------------------
bad = idx3dash.Store(os.path.join(tmp, "file.txt", "sub", "d.csv"))
open(os.path.join(tmp, "file.txt"), "w").close()
try:
    bad.append([(item("9", "A", "t"), True, "all")])
    ok = True
except Exception as exc:
    ok = False
check("an unwritable path never raises (a full disk must not cost an alert)", ok)

# -- retention and cap -------------------------------------------------------
old = datetime.now() - timedelta(days=40)
with open(path, "a", newline="", encoding="utf-8") as fh:
    import csv
    csv.writer(fh).writerow([old.isoformat(" ", "seconds"), "old", "OLD", "2026-08-01 10:00:00",
                             "old one", "alerted", "all", ""])
check("setup: the old row is there", len(idx3dash.load(path)) == 3)
store.trim(max_rows=20000, keep_days=30)
check("rows older than the retention are dropped",
      [r["key"] for r in idx3dash.load(path)] == ["1", "2"])
store.trim(max_rows=20000, keep_days=0)
check("retention 0 keeps everything", len(idx3dash.load(path)) == 2)
store.append([(item(str(n), "A", "t"), True, "all") for n in range(10, 20)])
store.trim(max_rows=5, keep_days=0)
kept = idx3dash.load(path)
check("the row cap keeps the newest rows", len(kept) == 5
      and kept[-1]["key"] == "19", [r["key"] for r in kept])

# -- filtering and sorting ---------------------------------------------------
data = [
    {"seen_at": "2026-10-09 10:00:00", "ticker": "BBCA", "title": "Laporan Dividen",
     "verdict": "alerted", "reason": "watchlist:BBCA"},
    {"seen_at": "2026-10-09 10:05:00", "ticker": "TAPG", "title": "RUPS",
     "verdict": "rejected", "reason": "not in watchlist"},
    {"seen_at": "2026-10-08 09:00:00", "ticker": "BBRI", "title": "Dividen Interim",
     "verdict": "alerted", "reason": "keyword:dividen"},
]
F = idx3dash.filter_rows
check("default view is alerts only", [r["ticker"] for r in F(data)] == ["BBCA", "BBRI"])
check("show everything adds the rejected rows", len(F(data, show_all=True)) == 3)
check("search matches title, ticker and reason, any case",
      [r["ticker"] for r in F(data, show_all=True, text="dividen")] == ["BBCA", "BBRI"]
      and [r["ticker"] for r in F(data, show_all=True, text="not in")] == ["TAPG"])
check("ticker filter is a case-insensitive contains match",
      [r["ticker"] for r in F(data, show_all=True, ticker="tapg")] == ["TAPG"]
      and [r["ticker"] for r in F(data, show_all=True, ticker="bb")] == ["BBCA", "BBRI"]
      and [r["ticker"] for r in F(data, show_all=True, ticker="ca")] == ["BBCA"]
      and F(data, show_all=True, ticker="zzz") == [])
from datetime import date
T = date(2026, 10, 9)                               # a Friday
P = lambda p: sorted(r["ticker"] for r in F(data + [
    {"seen_at": "2026-10-05 09:00:00", "ticker": "MON", "title": "", "verdict": "alerted", "reason": ""},
    {"seen_at": "2026-10-04 09:00:00", "ticker": "SUN", "title": "", "verdict": "alerted", "reason": ""},
    {"seen_at": "2026-09-30 09:00:00", "ticker": "SEP", "title": "", "verdict": "alerted", "reason": ""},
    {"seen_at": "2025-12-31 09:00:00", "ticker": "LAST", "title": "", "verdict": "alerted", "reason": ""},
], show_all=True, period=p, today=T))
check("Today", P("Today") == ["BBCA", "TAPG"], P("Today"))
check("This week starts Monday", P("This week") == ["BBCA", "BBRI", "MON", "TAPG"], P("This week"))
check("This month", P("This month") == ["BBCA", "BBRI", "MON", "SUN", "TAPG"], P("This month"))
check("This year", "SEP" in P("This year") and "LAST" not in P("This year"))
check("All and unknown names mean no limit",
      len(P("All")) == 7 and len(P("nope")) == 7)
check("filters combine",
      len(F(data, show_all=True, text="dividen", period="Today", today=T)) == 1)
S = idx3dash.sort_rows
check("newest first by default", [r["seen_at"] for r in S(data)][0] == "2026-10-09 10:05:00")
check("sorting by a column works both ways",
      [r["ticker"] for r in S(data, "ticker")] == ["BBCA", "BBRI", "TAPG"]
      and [r["ticker"] for r in S(data, "ticker", reverse=True)] == ["TAPG", "BBRI", "BBCA"])
check("an unknown column falls back to time", S(data, "nope")[0]["ticker"] == "TAPG")

shutil.rmtree(tmp, ignore_errors=True)
if FAILED:
    print("\n%d FAILED" % len(FAILED))
    sys.exit(1)
print("\nall checks passed")
