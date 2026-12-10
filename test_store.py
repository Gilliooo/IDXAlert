#!/usr/bin/env python3
"""
test_store.py - disclosures.csv schema: category columns, migration, status
rewrites. Offline, temp dirs only. Run:  python test_store.py
"""

import csv
import os
import shutil
import tempfile
import threading

import idx3dash

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


def item(key, ticker, title, url="https://www.idx.co.id/a/From_EREP/a.pdf"):
    return {"key": key, "ticker": ticker, "title": title,
            "posted": "2026-10-09 10:00:00", "files": [{"url": url}]}


LK = "https://www.idx.co.id/x/From_KSEI/LK-09102026-8858-00.pdf-0.pdf"
tmp = tempfile.mkdtemp(prefix="idx3store-")
print("store schema tests\n")

# -- columns ------------------------------------------------------------------
check("new columns are appended at the end",
      idx3dash.COLUMNS[:8] == idx3dash.OLD_COLUMNS
      and idx3dash.COLUMNS[8:] == ["category", "priority", "ownership_status"])

p = os.path.join(tmp, "a", "disclosures.csv")
s = idx3dash.Store(p)
rows = s.append([(item("1", "BBCA", "Pembagian dividen"), True, "all"),
                 (item("2", "CYBR", "LAPORAN KEPEMILIKAN ATAU SETIAP", LK), True, "all"),
                 (item("3", "ASLI", "Perubahan Struktur Pemegang Saham"), True, "all")],
                extract=True)
got = {r["key"]: r for r in idx3dash.load(p)}
check("every row has category and priority",
      all(r["category"] and r["priority"] for r in got.values()), got)
check("a dividend row is dividend / medium / n_a",
      (got["1"]["category"], got["1"]["priority"], got["1"]["ownership_status"])
      == ("dividend", "medium", "n_a"))
check("an LK report is ownership / high / pending",
      (got["2"]["category"], got["2"]["priority"], got["2"]["ownership_status"])
      == ("ownership", "high", "pending"))
check("category ownership without an LK form is n_a, not pending",
      got["3"]["category"] == "ownership" and got["3"]["ownership_status"] == "n_a")
check("append returns the rows it wrote",
      [r["key"] for r in rows] == ["1", "2", "3"]
      and rows[1]["ownership_status"] == "pending")

p2 = os.path.join(tmp, "b", "disclosures.csv")
r2 = idx3dash.Store(p2).append([(item("9", "CYBR", "Laporan Kepemilikan", LK), False,
                                 "seeded on first run")])
check("extraction off / seeded: an LK row is left blank, not pending",
      r2[0]["ownership_status"] == "" and idx3dash.load(p2)[0]["ownership_status"] == "")

# -- update_status -----------------------------------------------------------
n = s.update_status({"2": "extracted", "nope": "failed"})
got = {r["key"]: r for r in idx3dash.load(p)}
check("update_status changes only the named row",
      n == 1 and got["2"]["ownership_status"] == "extracted"
      and got["1"]["ownership_status"] == "n_a")
check("an unchanged status does not rewrite the file",
      s.update_status({"2": "extracted"}) == 0)
check("no tmp file is left behind", not os.path.exists(p + ".tmp"))

# -- migration -----------------------------------------------------------------
old = os.path.join(tmp, "c", "disclosures.csv")
os.makedirs(os.path.dirname(old))
with open(old, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(idx3dash.OLD_COLUMNS)
    for i in range(50):
        w.writerow(["2026-10-09 14:44:33", "k%d" % i, "BBCA", "2026-10-09 13:13:50",
                    'title, with "quotes" %d' % i, "alerted", "all", "https://x/%d.pdf" % i])
idx3dash.Store(old)
with open(old, newline="", encoding="utf-8") as fh:
    header = next(csv.reader(fh))
after = idx3dash.load(old)
check("old 8-column file is rewritten with the new header", header == idx3dash.COLUMNS)
check("no rows lost, content intact",
      len(after) == 50 and after[7]["title"] == 'title, with "quotes" 7'
      and after[7]["url"] == "https://x/7.pdf")
check("new columns are blank for migrated rows",
      all(r["category"] == r["priority"] == r["ownership_status"] == "" for r in after))
idx3dash.Store(old).append([(item("new", "BBCA", "Pembagian dividen"), True, "all")])
after = idx3dash.load(old)
check("a row appended after migration lines up under the new header",
      len(after) == 51 and after[-1]["category"] == "dividend"
      and after[-1]["url"] == "https://www.idx.co.id/a/From_EREP/a.pdf")
before = open(old, "rb").read()
idx3dash.Store(old)
check("migrating twice changes nothing", open(old, "rb").read() == before)

foreign = os.path.join(tmp, "d", "disclosures.csv")
os.makedirs(os.path.dirname(foreign))
open(foreign, "w").write("a,b,c\n1,2,3\n")
idx3dash.Store(foreign)
check("a file with some other header is left alone",
      open(foreign).read() == "a,b,c\n1,2,3\n")
check("a missing file migrates to nothing", idx3dash.Store(os.path.join(tmp, "z", "x.csv"))
      and not os.path.exists(os.path.join(tmp, "z", "x.csv")))

# -- trim keeps the new columns ----------------------------------------------------
t = idx3dash.Store(old)
t.update_status({"k3": "n_a"})
t.trim(max_rows=10)
kept = idx3dash.load(old)
check("trim keeps the newest rows and the new columns",
      len(kept) == 10 and kept[-1]["category"] == "dividend")

# -- append vs status rewrite never lose a row --------------------------------------
race = os.path.join(tmp, "e", "disclosures.csv")
rs = idx3dash.Store(race)
rs.append([(item("seed", "CYBR", "Laporan Kepemilikan", LK), True, "all")], extract=True)
stop = threading.Event()


def flipper():
    i = 0
    while not stop.is_set():
        rs.update_status({"seed": "extracted" if i % 2 else "pending"})
        i += 1


th = threading.Thread(target=flipper)
th.start()
for i in range(300):
    rs.append([(item("r%d" % i, "BBCA", "Pembagian dividen"), True, "all")])
stop.set()
th.join()
check("300 appends racing status rewrites lose no row",
      len(idx3dash.load(race)) == 301, len(idx3dash.load(race)))

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAILED:
    print("FAILED: %d" % len(FAILED))
    raise SystemExit(1)
print("all store tests passed")
