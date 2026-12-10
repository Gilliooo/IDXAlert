#!/usr/bin/env python3
"""
test_own.py - ownership extraction: normalisation, fetch/queue logic, and the
alert -> disclosures.csv -> worker -> ownership.csv chain, plus the real
parser against the 20 KSEI PDFs in tests/fixtures/lk/ (needs pypdf). No
network, no display. The worker tests use a fake fetcher and parser.

Run:  python test_own.py
"""

import csv
import json
import os
import shutil
import tempfile
import time
from datetime import datetime

import idx3
import idx3dash
import idx3own

FAILED = []


def check(name, ok, detail=""):
    print("  %-64s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


print("ownership tests\n")

# -- numbers -------------------------------------------------------------------
n = idx3own.num
check("1.234.567 -> 1234567", n("1.234.567") == 1234567 and isinstance(n("1.234.567"), int))
check("12,34 -> 12.34", n("12,34") == 12.34)
check("1.234,56 -> 1234.56", n("1.234,56") == 1234.56)
check("0,5% and Rp 1.500 lose their decoration", n("0,5 %") == 0.5 and n("Rp 1.500") == 1500)
check("plain integers and plain decimals", n("750") == 750 and n("12.5") == 12.5)
check("negative numbers", n("-1.000") == -1000 and n("-0,25") == -0.25)
check("KSEI share counts with ,00 stay integers",
      n("6.298.159,00") == 6298159 and isinstance(n("6.298.159,00"), int))
check("non-numbers are None",
      all(n(x) is None for x in ("", None, "abc", "1.2.3", "1,2,3", "12,", "-")))

# -- dates ---------------------------------------------------------------------
d = idx3own.parse_date
check("dd-mm-yyyy", d("09-10-2026") == "2026-10-09")
check("dd/mm/yyyy", d("9/10/2026") == "2026-10-09")
check("Indonesian month names", d("9 Oktober 2026") == "2026-10-09"
      and d("17 Agustus 2026") == "2026-08-17" and d("1 Mei 2026") == "2026-05-01"
      and d("31 Des 2026") == "2026-12-31")
check("the KSEI table's 07-Okt-2026", d("07-Okt-2026") == "2026-10-07"
      and d("02-Sep-2026") == "2026-09-02")
check("ISO passes through", d("2026-10-09") == "2026-10-09")
check("impossible or unknown dates are None",
      d("31-02-2026") is None and d("9 Foo 2026") is None and d("") is None
      and d(None) is None)

# -- transaction / finalize -----------------------------------------------------
check("buy / sell / other mapping",
      [idx3own.map_transaction(x) for x in ("Pembelian", "PENJUALAN saham", "Hibah", "")]
      == ["buy", "sell", "other", ""])
meta = {"key": "K1", "ticker": "CYBR", "posted": "2026-10-09 13:00:00"}
f = idx3own.finalize({"holder_name": "PT X", "transaction_raw": "Pembelian",
                      "shares_before": 1000, "pct_before": 5.0,
                      "shares_after": 1500, "pct_after": 7.5}, meta)
check("changes are computed and the row is full",
      f["shares_change"] == 500 and f["pct_change"] == 2.5
      and f["transaction"] == "buy" and f["parse_status"] == "full"
      and f["key"] == "K1" and f["extracted_at"], f)
f = idx3own.finalize({"holder_name": "PT X", "transaction_raw": "Penjualan",
                      "shares_before": 1000, "shares_after": 400}, meta)
check("a sell has a negative change; missing pct leaves pct_change blank",
      f["shares_change"] == -600 and f["pct_change"] == "")
f = idx3own.finalize({"holder_name": "PT X", "transaction_raw": "Pembelian",
                      "shares_before": 1000}, meta)
check("a missing core field makes the row partial",
      f["parse_status"] == "partial" and f["shares_change"] == "")
check("report status: all full / some partial / none",
      idx3own.overall(["full", "full"]) == "extracted"
      and idx3own.overall(["full", "partial"]) == "partial"
      and idx3own.overall(["partial"]) == "partial"
      and idx3own.overall(["failed"]) == "failed" and idx3own.overall([]) == "failed")

# -- url safety ---------------------------------------------------------------------
check("only https idx.co.id urls may be fetched",
      idx3own.safe_pdf_url("https://www.idx.co.id/StaticData/a.pdf")
      and not idx3own.safe_pdf_url("http://www.idx.co.id/a.pdf")
      and not idx3own.safe_pdf_url("https://evil.test/a.pdf")
      and not idx3own.safe_pdf_url("https://idx.co.id.evil.test/a.pdf")
      and not idx3own.safe_pdf_url("https://www.idx.co.id@evil.test/a.pdf")
      and not idx3own.safe_pdf_url("file:///c:/x.pdf") and not idx3own.safe_pdf_url(""))

# -- worker harness ---------------------------------------------------------------------
URL = "https://www.idx.co.id/StaticData/From_KSEI/LK-%s.pdf-0.pdf"
tmp = tempfile.mkdtemp(prefix="idx3own-")
PDF = b"%PDF-1.4 fake"


class Clock:
    t = datetime(2026, 12, 10, 9, 0, 0).timestamp()

    def __call__(self):
        return self.t


class Rig:
    """A worker on a temp dir with scripted fetch results."""

    def __init__(self, sub, script=None, text="Pemegang: PT X", cfg=None,
                 parse=None, ready=None):
        self.dir = os.path.join(tmp, sub)
        self.clock = Clock()
        self.statuses = []
        self.fetched = []
        self.script = list(script or [])
        self.cfg = dict({"extract_ownership": True, "pdf_rate_seconds": 5,
                         "pdf_daily_cap": 200}, **(cfg or {}))
        self.text = text
        self.parse = parse or (lambda t, m: [{
            "holder_name": "PT X", "transaction_raw": "Pembelian",
            "shares_before": 100, "shares_after": 200}])
        self.rows = []
        self.make(ready)

    def make(self, ready=None):
        self.w = idx3own.Worker(
            lambda: self.dir, lambda: self.cfg,
            lambda k, s: self.statuses.append((k, s)), lambda: self.rows,
            fetch=self._fetch, text=lambda p: self.text, parse=self.parse,
            ready=ready or (lambda: True), clock=self.clock)

    def _fetch(self, url):
        self.fetched.append((self.clock.t, url))
        r = self.script.pop(0) if self.script else PDF
        if isinstance(r, Exception):
            raise r
        return r

    def job(self, key, url=None):
        return {"key": key, "ticker": "CYBR", "posted": "2026-12-10 08:59:00",
                "url": url or URL % key}

    def csv_rows(self):
        try:
            with open(os.path.join(self.dir, "ownership.csv"), newline="",
                      encoding="utf-8") as fh:
                return list(csv.DictReader(fh))
        except OSError:
            return []

    def state(self):
        with open(os.path.join(self.dir, "own_queue.json"), encoding="utf-8") as fh:
            return json.load(fh)


# happy path
r = Rig("ok")
r.w.enqueue(r.job("A1"))
r.w.step()
check("a queued report is fetched, parsed and written",
      len(r.fetched) == 1 and len(r.csv_rows()) == 1
      and r.csv_rows()[0]["holder_name"] == "PT X"
      and r.csv_rows()[0]["shares_change"] == "100"
      and r.csv_rows()[0]["parse_status"] == "full", r.csv_rows())
check("the disclosure row is told `extracted`", r.statuses == [("A1", "extracted")], r.statuses)
check("the PDF is cached under a safe name",
      os.path.exists(os.path.join(r.dir, "pdf", "A1.pdf")))
check("the finished job leaves the queue file", r.state()["jobs"] == {})

# multi holder, partial
r = Rig("multi", parse=lambda t, m: [
    {"holder_name": "A", "transaction_raw": "Pembelian", "shares_before": 1, "shares_after": 2},
    {"holder_name": "B", "transaction_raw": "Penjualan", "shares_before": 5}])
r.w.enqueue(r.job("M1"))
r.w.step()
check("one PDF, two holders: two rows, report is `partial`",
      len(r.csv_rows()) == 2 and [x["parse_status"] for x in r.csv_rows()] == ["full", "partial"]
      and r.statuses == [("M1", "partial")], (r.csv_rows(), r.statuses))

# key with slashes
r = Rig("slash")
r.w.enqueue(r.job("20261009131350-CORSEC/L/2026/X-0136_id-id"))
r.w.step()
cached = os.listdir(os.path.join(r.dir, "pdf"))
check("keys with slashes cache to one plain filename",
      len(cached) == 1 and "/" not in cached[0] and cached[0].endswith(".pdf"), cached)

# parser returns nothing
r = Rig("empty", parse=lambda t, m: [])
r.w.enqueue(r.job("E1"))
r.w.step()
check("nothing parsed: one `failed` placeholder row, report `failed`",
      [x["parse_status"] for x in r.csv_rows()] == ["failed"] and r.statuses == [("E1", "failed")])

# parser raises / pypdf raises
def boom(t, m):
    raise ValueError("odd layout")


r = Rig("boom", parse=boom)
r.w.enqueue(r.job("B1"))
r.w.step()
check("a parser exception marks the report failed, never raises",
      r.statuses == [("B1", "failed")] and r.csv_rows() == [])

# image-only
r = Rig("img", text="  \n ")
r.w.enqueue(r.job("I1"))
r.w.step()
check("a PDF with no text is `no_text` (no OCR)", r.statuses == [("I1", "no_text")])

# not a PDF / bad url
r = Rig("html", script=[b"<html>captcha</html>"])
r.w.enqueue(r.job("H1"))
r.w.step()
check("a 200 that is not a PDF is a network failure, not parsed",
      r.statuses == [] and r.csv_rows() == [] and r.state()["jobs"]["H1"]["attempts"] == 1)
r = Rig("badurl")
r.w.enqueue(r.job("U1", "https://evil.test/a.pdf"))
r.w.step()
check("a non-IDX url is never requested", r.fetched == [] and r.statuses == [("U1", "failed")])

# no parser / no pypdf
r = Rig("noparser", ready=lambda: False)
r.w.enqueue(r.job("N1"))
r.w.step()
check("no pypdf or no parser: `no_parser`, nothing downloaded",
      r.fetched == [] and r.statuses == [("N1", "no_parser")])
idx3own_default = idx3own.Worker(lambda: tmp, lambda: {}, lambda k, s: None, lambda: [])
check("the real worker is ready exactly when pypdf is installed",
      idx3own_default.ready() == idx3own.have_pypdf())

# disabled in config
r = Rig("off", cfg={"extract_ownership": False})
r.w.enqueue(r.job("D1"))
r.w.step()
check("extract_ownership off: nothing is downloaded", r.fetched == [] and r.statuses == [])

# rate limit
r = Rig("rate")
for k in ("R1", "R2", "R3"):
    r.w.enqueue(r.job(k))
waits = []
for _ in range(12):
    waits.append(r.w.step())
    r.clock.t += 1.0
gaps = [b[0] - a[0] for a, b in zip(r.fetched, r.fetched[1:])]
check("downloads are at least pdf_rate_seconds apart",
      len(r.fetched) == 3 and all(g >= 5 for g in gaps), (gaps, waits))

# cache: never download a key twice
r = Rig("cache")
r.w.enqueue(r.job("C1"))
r.w.step()
r.w._state["jobs"].clear()
r.w._have.clear()
r.w.enqueue(r.job("C1"))
r.w.step()
check("a cached PDF is never downloaded twice", len(r.fetched) == 1)

# daily cap
r = Rig("cap", cfg={"pdf_daily_cap": 2, "pdf_rate_seconds": 0})
for k in ("P1", "P2", "P3"):
    r.w.enqueue(r.job(k))
for _ in range(8):
    r.w.step()
check("the daily cap stops downloads", len(r.fetched) == 2 and len(r.state()["jobs"]) == 1)
r.clock.t += 24 * 3600
for _ in range(3):
    r.w.step()
check("the cap resets the next day", len(r.fetched) == 3 and r.state()["jobs"] == {})

# 403 -> blocked -> one retry after 30 min -> stop
r = Rig("block", script=[idx3own.FetchError(403, "Forbidden")] * 2)
r.w.enqueue(r.job("X1"))
r.w.step()
check("a 403 marks the report `blocked` and queues one retry",
      r.statuses == [("X1", "blocked")] and r.state()["jobs"]["X1"]["blocks"] == 1)
t_block = r.clock.t
r.clock.t = t_block + 29 * 60
r.w.step()
check("nothing is retried before 30 minutes", len(r.fetched) == 1)
r.clock.t = t_block + 30 * 60 + 1
r.w.step()
check("the retry after 30 minutes is refused again: blocked, given up",
      len(r.fetched) == 2 and r.statuses[-1] == ("X1", "blocked")
      and "X1" not in r.state()["jobs"], (r.statuses, r.state()))
for _ in range(5):
    r.clock.t += 3600
    r.w.step()
check("a given-up report is never tried a third time", len(r.fetched) == 2)

# one refusal pauses every download, not just that report
r = Rig("pause", script=[idx3own.FetchError(403, "Forbidden")])
r.w.enqueue(r.job("X1"))
r.w.enqueue(r.job("X2"))
r.w.step()
t_block = r.clock.t
for _ in range(25):
    r.clock.t += 60
    r.w.step()
check("after a block ALL downloads pause (X2 is not tried either)",
      len(r.fetched) == 1, r.fetched)
r.clock.t = t_block + 30 * 60 + 1
for _ in range(6):
    r.w.step()
    r.clock.t += 6
check("downloads resume after 30 minutes",
      sorted(k for k, s in r.statuses if s == "extracted") == ["X1", "X2"], r.statuses)

# 429 then success on the retry
r = Rig("block2", script=[idx3own.FetchError(429, "Too Many"), PDF])
r.w.enqueue(r.job("Y1"))
r.w.step()
r.clock.t += 30 * 60 + 1
r.w.step()
check("a 429 that clears is extracted on the retry",
      r.statuses == [("Y1", "blocked"), ("Y1", "extracted")], r.statuses)

# network errors: retry 3 times, 60 s apart, then failed
net = idx3own.FetchError(0, "timed out")
r = Rig("net", script=[net] * 4)
r.w.enqueue(r.job("Z1"))
times = []
for _ in range(40):
    r.w.step()
    r.clock.t += 20
    if r.statuses:
        break
gaps = [b[0] - a[0] for a, b in zip(r.fetched, r.fetched[1:])]
check("a network error is retried 3 times, 60 s apart, then `failed`",
      len(r.fetched) == 4 and all(g >= 60 for g in gaps) and r.statuses == [("Z1", "failed")],
      (len(r.fetched), gaps, r.statuses))
r = Rig("net2", script=[net, PDF])
r.w.enqueue(r.job("Z2"))
for _ in range(10):
    r.w.step()
    r.clock.t += 30
check("a network error that clears is extracted", r.statuses == [("Z2", "extracted")], r.statuses)

# restart resumes from own_queue.json
r = Rig("restart", script=[idx3own.FetchError(429, "x")])
r.w.enqueue(r.job("S1"))
r.w.enqueue(r.job("S2"))
r.w.step()                                   # S1 blocked, S2 still waiting
r.make()                                     # "restart": new worker, same dir
r.clock.t += 30 * 60 + 1
for _ in range(10):
    r.w.step()
    r.clock.t += 6
check("a restart resumes both queued reports from own_queue.json",
      sorted(k for k, s in r.statuses if s == "extracted") == ["S1", "S2"], r.statuses)
check("...with the block counter intact (S1 had one refusal)",
      len(r.fetched) == 3)

# recover(): pending rows the queue file never heard of; crash after write
r = Rig("recover")
r.rows = [dict(r.job("Q1"), ownership_status="pending"),
          dict(r.job("Q2"), ownership_status="n_a"),
          dict(r.job("Q3"), ownership_status="no_parser"),
          dict(r.job("Q4"), ownership_status="pending")]
os.makedirs(r.dir)
with open(os.path.join(r.dir, "ownership.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=idx3own.COLUMNS)
    w.writeheader()
    w.writerow(dict({c: "" for c in idx3own.COLUMNS}, key="Q4", parse_status="full"))
r.w.recover()
check("recover queues pending (and, with a parser, no_parser) rows only",
      sorted(r.state()["jobs"]) == ["Q1", "Q3"], r.state()["jobs"].keys())
check("a report whose rows were written before a crash is not downloaded again",
      ("Q4", "extracted") in r.statuses and "Q4" not in r.state()["jobs"], r.statuses)
for _ in range(4):
    r.w.step()
    r.clock.t += 6
check("...and ownership.csv has no duplicate rows for it",
      [x["key"] for x in r.csv_rows()].count("Q4") == 1)
r2 = Rig("recover2", ready=lambda: False)
r2.rows = [dict(r2.job("Q9"), ownership_status="no_parser")]
r2.w.recover()
check("without a parser, no_parser rows are not re-queued", r2.state()["jobs"] == {})

# -- the real parser against the Step 0 fixtures ---------------------------------------
# Typed in by hand from each PDF's Indonesian half:
# holder, shares before, shares after, % before, % after, transaction,
# number of lines, domicile, repo
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests", "fixtures", "lk")
EXPECT = {
    "AKPI": ("HENRY LIEM", 6298159, 6222259, 1.0287, 1.0163, "sell", 2, "local", "no"),
    "ARKO": ("ALDO HENRY ARTOKO", 5100000, 5449200, 0.17, 0.19, "buy", 2, "local", "no"),
    "ASRI": ("MAYBANK SEKURITAS INDONESIA", 1432693200, 1582693200, 7.29, 8.05, "other", 1, "local", "yes"),
    "ATIC": ("PT INTI GLOBAL RESOURCES INDONESIA", 162383761, 162410161, 5.6107, 5.6115, "buy", 8, "local", "no"),
    "ATLA": ("RUDI R SUTANTRA", 2681254200, 2671254200, 43.25, 43.09, "sell", 1, "local", "yes"),
    "BBRI": ("ALEXANDER DIPPO PARIS Y S", 815000, 1915000, 0, 0, "buy", 1, "local", "no"),
    "BGTG": ("PRIMA TUNAS INVESTAMA", 788500000, 2167000000, 3.29, 9.04, "buy", 2, "local", "no"),
    "BMRI": ("YULIOT, IR", 192400, 221500, 0.0002, 0.0002, "buy", 1, "local", "no"),
    "BRMS": ("MUHAMMAD SULTHON", 400500, 500500, 0, 0, "buy", 1, "local", "no"),
    "BYAN": ("Low Tuck Kwong", 3316166832, 3316666832, 9.95, 9.95, "buy", 1, "local", "no"),
    "CYBR": ("ANDRI HUTAMA PUTRA", 32530800, 30768700, 0.244, 0.228, "sell", 13, "local", "no"),
    "DOOH": ("PRAMBANAN INVESTASI SUKSES", 1167507400, 933417400, 15.09, 12.06, "sell", 1, "local", "no"),
    "ENRG": ("TRIMEGAH SEKURITAS INDONESIA, TBK", 3223347222, 3430204922, 11.92, 12.68, "buy", 1, "local", "yes"),
    "JECX": ("DR.ADMAR ANWAR", 12500000, 12700000, 0.38, 0.39, "buy", 2, "local", "no"),
    "MBSS": ("PT GROUP CAPITAL", 1443766800, 1576605000, 82.50, 90.09, "other", 1, "local", "no"),
    "NSSS": ("SAMUEL SEKURITAS INDONESIA", 7922940300, 7515007900, 33.29, 31.75, "sell", 1, "local", "yes"),
    "PEGE": ("OPTIMUS VISION GLOBAL PTE.LTD", 197571074, 205639874, 5.23, 5.44, "buy", 14, "foreign", "yes"),
    "RLCO": ("SAMUEL SEKURITAS INDONESIA", 175686100, 183066300, 5.62, 5.86, "buy", 1, "local", "yes"),
    "SQMI": ("CGS INTERNATIONAL SECURITIES SINGAPORE PTE LTD", 2201569029, 2166569029, 14.17, 13.94, "sell", 1, "foreign", "no"),
    "TAPG": ("GEORGE OETOMO", 51056100, 52856100, 0.2572, 0.2662, "buy", 1, "local", "no"),
}
print("\nparser against tests/fixtures/lk/")
if not idx3own.have_pypdf():
    check("pypdf is installed (needed for the fixture tests)", False)
else:
    pdfs = sorted(f for f in os.listdir(FIX) if f.endswith(".pdf"))
    check("20 fixture PDFs are present", len(pdfs) == 20, len(pdfs))
    full = 0
    for f in pdfs:
        tk = f[:4]
        rows = idx3own.parse_report(idx3own.pdf_text(os.path.join(FIX, f)))
        r = idx3own.finalize(rows[0], {"key": f}) if len(rows) == 1 else {}
        full += r.get("parse_status") == "full"
        got = tuple(r.get(k) for k in ("holder_name", "shares_before", "shares_after",
                                       "pct_before", "pct_after", "transaction",
                                       "transactions", "domicile", "repo"))
        check("%s: one holder row, values match the PDF" % tk,
              got == EXPECT[tk], (got, EXPECT[tk]))
    check("success criterion: >= 90%% of fixtures reach full (%d/%d)" % (full, len(pdfs)),
          full >= 0.9 * len(pdfs))

    def one(tk):
        f = [x for x in os.listdir(FIX) if x.startswith(tk)][0]
        return idx3own.finalize(idx3own.parse_report(
            idx3own.pdf_text(os.path.join(FIX, f)))[0], {"key": f})

    r = one("AKPI")
    check("AKPI: controller selling, not keeping control; 2 lines summarised",
          r["controlling"] == "yes" and r["keeps_control"] == "no"
          and r["shares_traded"] == 75900 and r["price_per_share"] == 520
          and r["first_transaction_date"] == "2026-10-07"
          and r["transaction_date"] == "2026-10-08"
          and r["shares_change"] == -75900 and r["purpose"] == "jual saham", r)
    r = one("PEGE")
    check("PEGE: table split by a page break still gives all 14 lines",
          r["transactions"] == 14 and r["shares_traded"] == 8068800, r)
    check("PEGE: one repo line of 14 flags the report repo=yes",
          r["repo"] == "yes" and r["ownership_kind"] == "direct", r)
    r = one("ASRI")
    check("ASRI: a wrapped owner name and purpose; price '-' leaves VWAP blank",
          r["purpose"] == "Top Up Collateral Repo PT. Manunggal Prime Development"
          and r["price_per_share"] == "" and r["ownership_kind"] == "indirect", r)
    r = one("SQMI")
    check("SQMI: foreign, indirect, sale",
          (r["domicile"], r["ownership_kind"], r["transaction"]) == ("foreign", "indirect", "sell"))
    r = one("CYBR")
    check("CYBR: 13 lines, VWAP and the Sep-Okt date range",
          r["price_per_share"] == 500.19 and r["first_transaction_date"] == "2026-09-02"
          and r["transaction_date"] == "2026-10-13", r)
    check("BBRI: position is read; holder type is not on the form",
          one("BBRI")["position"] == "Direksi" and one("BBRI")["holder_type"] == "unknown")
    check("a non-KSEI text parses to nothing",
          idx3own.parse_report("Laporan Bulanan Registrasi Pemegang Efek") == [])

    from pypdf import PdfWriter
    blank = os.path.join(tmp, "blank.pdf")
    os.makedirs(tmp, exist_ok=True)
    pw = PdfWriter()
    pw.add_blank_page(595, 842)
    with open(blank, "wb") as fh:
        pw.write(fh)
    r = Rig("scan", text="")
    r.w.text = idx3own.pdf_text
    os.makedirs(os.path.join(r.dir, "pdf"))
    shutil.copy(blank, os.path.join(r.dir, "pdf", "SC1.pdf"))
    r.w.enqueue(r.job("SC1"))
    r.w.step()
    check("an image-only (textless) PDF is `no_text`",
          r.statuses == [("SC1", "no_text")] and r.fetched == [], r.statuses)

    r = Rig("realparse", parse=idx3own.parse_report)
    r.w.text = idx3own.pdf_text
    os.makedirs(os.path.join(r.dir, "pdf"))
    src = [x for x in os.listdir(FIX) if x.startswith("CYBR")][0]
    shutil.copy(os.path.join(FIX, src), os.path.join(r.dir, "pdf", "RP1.pdf"))
    r.w.enqueue(r.job("RP1"))
    r.w.step()
    got = r.csv_rows()
    check("worker + real parser on a cached fixture: one `full` row, extracted",
          len(got) == 1 and got[0]["holder_name"] == "ANDRI HUTAMA PUTRA"
          and got[0]["shares_change"] == "-1762100" and got[0]["transaction"] == "sell"
          and r.statuses == [("RP1", "extracted")], (got, r.statuses))

# -- the chain -------------------------------------------------------------------------------
print("\nchain: poll -> dispatcher -> disclosures.csv -> worker -> ownership.csv")
chain = os.path.join(tmp, "chain")
os.makedirs(chain)
saved = (idx3.CONFIG_PATH, idx3.DATA_DIR, idx3.STATE_PATH, idx3.LOG_DIR,
         idx3.LATENCY_PATH)
idx3.CONFIG_PATH = os.path.join(chain, "config.json")
idx3.DATA_DIR = chain
idx3.STATE_PATH = os.path.join(chain, "seen.json")
idx3.LOG_DIR = os.path.join(chain, "logs")
idx3.LATENCY_PATH = os.path.join(chain, "latency.csv")
real_log = idx3.log
idx3.log = lambda m: None
try:
    check("extraction is off by default (IDX refused the plain download)",
          idx3.DEFAULT_CONFIG["extract_ownership"] is False)
    cfg = idx3._merge(idx3.DEFAULT_CONFIG, {"log_summary_minutes": 0,
                                            "extract_ownership": True})
    w = idx3.Watcher(cfg)
    payload = idx3._fake_payload(2, start=500)
    items = payload["Replies"]
    # make the first item an LK report; leave the second an ordinary filing
    first = items[0]["pengumuman"]
    first["JudulPengumuman"] = "LAPORAN KEPEMILIKAN ATAU SETIAP PERUBAHAN KEPEMILIKAN SAHAM"
    items[0]["attachments"][0]["FullSavePath"] = (
        "https://www.idx.co.id/StaticData/ANNOUNCEMENTSTOCK/From_KSEI/LK-10122026-0001-00.pdf-0.pdf")
    w.fetcher.get_json = lambda *a, **k: payload
    fresh, hits = w.poll()
    check("poll sees both items", fresh == 2 and hits == 2, (fresh, hits))
    for _ in range(100):
        if w.dispatcher.q.empty():
            break
        time.sleep(0.05)
    time.sleep(0.3)
    rows = {r["key"]: r for r in idx3dash.load(idx3.disclosures_path())}
    lkrow = [r for r in rows.values() if r["category"] == "ownership"]
    other = [r for r in rows.values() if r["category"] != "ownership"]
    check("the LK row is ownership / high / pending, the other is n_a",
          len(lkrow) == 1 and lkrow[0]["priority"] == "high"
          and lkrow[0]["ownership_status"] == "pending"
          and other[0]["ownership_status"] == "n_a", rows)
    check("the alert still went out for both", w.dispatcher.sent == 2, w.dispatcher.sent)

    fetched = []
    w.ownership.fetch = lambda url: fetched.append(url) or PDF
    w.ownership.text = lambda p: "fixture text"
    w.ownership.parse = lambda t, m: [
        {"holder_name": "PT Contoh", "transaction_raw": "Pembelian",
         "shares_before": 1000, "shares_after": 3000, "pct_before": 1.0,
         "pct_after": 3.0}]
    w.ownership.ready = lambda: True
    for _ in range(3):
        w.ownership.step()
        w.ownership.clock = lambda: time.time() + 100
    with open(os.path.join(chain, "ownership.csv"), newline="", encoding="utf-8") as fh:
        orows = list(csv.DictReader(fh))
    check("ownership.csv gets the holder row, linked by key",
          len(orows) == 1 and orows[0]["key"] == lkrow[0]["key"]
          and orows[0]["ticker"] == lkrow[0]["ticker"]
          and orows[0]["shares_change"] == "2000" and orows[0]["transaction"] == "buy",
          orows)
    check("only the LK pdf was requested", len(fetched) == 1 and "From_KSEI" in fetched[0])
    after = {r["key"]: r for r in idx3dash.load(idx3.disclosures_path())}
    check("the disclosures row is updated to `extracted`",
          after[lkrow[0]["key"]]["ownership_status"] == "extracted"
          and len(after) == 2, after[lkrow[0]["key"]])
    wd = idx3.Watcher(idx3._merge(idx3.DEFAULT_CONFIG, {"log_summary_minutes": 0}))
    queued = []
    wd.ownership.enqueue = queued.append
    lkp = idx3._fake_payload(1, start=700)
    lkp["Replies"][0]["pengumuman"]["JudulPengumuman"] = "LAPORAN KEPEMILIKAN SAHAM"
    wd.fetcher.get_json = lambda *a, **k: lkp
    wd.poll()
    row = [r for r in idx3dash.load(idx3.disclosures_path()) if r["category"] == "ownership"
           and r["key"] not in rows][0]
    check("with the default config an LK row is categorised but not queued",
          row["ownership_status"] == "" and queued == [], (row, queued))
    wd.fetcher.close()
    check("start() was not called: heartbeat.csv stays absent for poll-only use",
          not os.path.exists(os.path.join(chain, "heartbeat.csv")))
    w.fetcher.close()
finally:
    idx3.log = real_log
    (idx3.CONFIG_PATH, idx3.DATA_DIR, idx3.STATE_PATH, idx3.LOG_DIR,
     idx3.LATENCY_PATH) = saved

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAILED:
    print("FAILED: %d" % len(FAILED))
    raise SystemExit(1)
print("all ownership tests passed")
