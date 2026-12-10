#!/usr/bin/env python3
"""
idx3own - ownership-report (Laporan Kepemilikan) extraction into ownership.csv.

Everything here runs on ONE worker thread, after the alert and the
disclosures.csv row are already written. The poll thread only calls
Worker.enqueue(), which is a Queue.put.

IDX blocks: PDFs are fetched with one plain urllib request, rate limited and
capped per day. A 403/429 marks the report `blocked` and starts a 30 minute
cooldown for ALL downloads (the clients share one IP, so the next PDF would be
refused too). The report is retried once after that, then given up on. There is
no second client, no header rotation, no curl_cffi. A blocked row is still
useful: the analyst can open the PDF by hand.

The parser (`parse_report`) is built against 20 real KSEI "AKSes" forms in
tests/fixtures/lk/. What they showed, against the spec's guesses:
  - one holder per report, never several; a report holds one or more
    TRANSACTION lines. So ownership.csv stays one row per holder per report,
    and the lines are summarised into it (count, total shares, VWAP price,
    first and last date, repo flag).
  - every form is bilingual; only the Indonesian half is read.
  - holder type (individual / institution) is NOT on the form: always
    "unknown". Citizenship is (WNI / WNA).
Without pypdf the worker marks reports `no_parser` and downloads nothing.
"""

import csv
import importlib.util
import json
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime

import idx3net

COLUMNS = ["key", "ticker", "posted", "holder_name", "holder_type", "domicile",
           "ownership_kind", "transaction_raw", "transaction",
           "transaction_date", "shares_before", "pct_before", "shares_after",
           "pct_after", "shares_change", "pct_change", "price_per_share",
           "purpose", "position", "controlling", "keeps_control", "repo",
           "transactions", "shares_traded", "first_transaction_date",
           "parse_status", "extracted_at"]
# fields a parser fills in; the rest are added by finalize()
PARSED = ["holder_name", "holder_type", "domicile", "ownership_kind",
          "transaction_raw", "transaction", "transaction_date",
          "shares_before", "pct_before", "shares_after", "pct_after",
          "price_per_share", "purpose", "position", "controlling",
          "keeps_control", "repo", "transactions", "shares_traded",
          "first_transaction_date"]
CORE = ["holder_name", "shares_before", "shares_after", "transaction"]

BLOCK_RETRY_SECONDS = 1800
NET_RETRY_SECONDS = 60
NET_RETRIES = 3
MAX_PDF_BYTES = 25 * 1024 * 1024
IDLE_SECONDS = 30.0


# ------------------------------------------------------------ normalisation

def num(text):
    """Indonesian number to int/float: '1.234.567' -> 1234567, '12,34' -> 12.34,
    '1.234,5' -> 1234.5. None when it is not a number."""
    s = re.sub(r"(?i)\b(rp|idr)\b\.?|%", "", str(text or "")).strip()
    s = s.replace(" ", "").replace(" ", "")
    if not re.fullmatch(r"-?\d[\d.,]*", s):
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "," in s:
        whole, _, frac = s.rpartition(",")
        whole = whole.replace(".", "")
        if not whole.isdigit() or not frac.isdigit():
            return None
        # KSEI prints share counts as "6.298.159,00": keep those integers
        v = int(whole) if not frac.strip("0") else float(whole + "." + frac)
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        v = int(s.replace(".", ""))
    elif re.fullmatch(r"\d+", s):
        v = int(s)
    elif re.fullmatch(r"\d+\.\d+", s):
        v = float(s)            # already a plain decimal
    else:
        return None
    return -v if neg else v


MONTHS = {
    "januari": 1, "jan": 1, "january": 1,
    "februari": 2, "feb": 2, "pebruari": 2, "february": 2,
    "maret": 3, "mar": 3, "march": 3,
    "april": 4, "apr": 4,
    "mei": 5, "may": 5,
    "juni": 6, "jun": 6, "june": 6,
    "juli": 7, "jul": 7, "july": 7,
    "agustus": 8, "agu": 8, "agt": 8, "ags": 8, "aug": 8, "august": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10, "oct": 10, "october": 10,
    "november": 11, "nov": 11, "nopember": 11,
    "desember": 12, "des": 12, "dec": 12, "december": 12,
}


def parse_date(text):
    """dd-mm-yyyy, dd/mm/yyyy, yyyy-mm-dd or '5 Oktober 2026' -> 'YYYY-MM-DD'.
    None when it is not a real date."""
    s = str(text or "").strip().lower().rstrip(".")
    m = (re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
         or re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s))
    try:
        if m:
            a, b, c = (int(x) for x in m.groups())
            d, mo, y = (c, b, a) if a > 31 else (a, b, c)
        else:
            # "9 Oktober 2026" or the KSEI table's "07-Okt-2026"
            m = re.fullmatch(r"(\d{1,2})(?:\s+|-)([a-z]+)\.?(?:\s+|-)(\d{4})", s)
            if not m or m.group(2) not in MONTHS:
                return None
            d, mo, y = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3))
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


# Wording is unconfirmed until Step 0: check against the fixture PDFs.
BUY_WORDS = ("pembelian", "beli", "buy", "purchase")
SELL_WORDS = ("penjualan", "jual", "sell", "sale")


def map_transaction(raw):
    t = (raw or "").lower()
    if any(w in t for w in BUY_WORDS):
        return "buy"
    if any(w in t for w in SELL_WORDS):
        return "sell"
    return "other" if t.strip() else ""


def finalize(row, meta, now=None):
    """Parser output -> ownership.csv row: links, computed changes, status."""
    out = {c: "" for c in COLUMNS}
    out.update({k: row.get(k, "") for k in PARSED})
    out.update(key=meta["key"], ticker=meta.get("ticker", ""),
               posted=meta.get("posted", ""))
    if not out["transaction"]:
        out["transaction"] = map_transaction(out["transaction_raw"])
    sb, sa = row.get("shares_before"), row.get("shares_after")
    pb, pa = row.get("pct_before"), row.get("pct_after")
    if sb not in (None, "") and sa not in (None, ""):
        out["shares_change"] = sa - sb
    if pb not in (None, "") and pa not in (None, ""):
        out["pct_change"] = round(pa - pb, 6)
    out["parse_status"] = ("full" if all(out[c] not in (None, "") for c in CORE)
                           else "partial")
    out["extracted_at"] = datetime.fromtimestamp(
        now or time.time()).isoformat(" ", "seconds")
    return out


def overall(statuses):
    """parse_status of each holder row -> ownership_status of the report."""
    if not statuses or all(s == "failed" for s in statuses):
        return "failed"
    return "extracted" if all(s == "full" for s in statuses) else "partial"


# ------------------------------------------------------------------- parsing

def _label(text, label):
    """Value after 'label :' up to the end of that line, or ''."""
    m = re.search(r"^" + re.escape(label) + r"\s*:[ \t]*(.*)$", text, re.M)
    return m.group(1).strip() if m else ""


# The transaction table's column headings; repeated after a page break.
_HEADER = re.compile(r"Jenis\s+Transaksi\s+Repurchase.*?Tujuan\s+Transaksi", re.S)
_TABLE_END = re.compile(r"Saya bertanggung jawab|Pemberi Kuasa|Keterangan Pengendali")
_D = r"\d{1,2}-[A-Za-z]{3}-\d{4}"
_N = r"\d[\d.]*,\d+"
# One line: type, repo (Ya/Tidak), status (Langsung/Tidak Langsung), direct
# owner, unexercised EBE, exercise end date, shares, class, price, date, purpose.
# "Penjualan Tidak Langsung" reads repo=Tidak, status=Langsung: the English
# half of the same form says "Sales No Direct Ownership".
_START = r"(?P<type>\S+) (?P<repo>Ya|Tidak) (?P<status>Tidak Langsung|Langsung) "
_LINE = re.compile(
    _START + r"(?P<owner>.*?) ?(?P<ebe>-|" + _N + r") (?P<end>-|" + _D + r") "
    r"(?P<shares>" + _N + r") (?P<cls>Saham [A-Za-z]+) (?P<price>-|" + _N + r") "
    r"(?P<date>" + _D + r") ?(?P<purpose>.*?)"
    r"(?= \S+ (?:Ya|Tidak) (?:Tidak Langsung|Langsung) |$)")


def _uniq(values):
    return "; ".join(dict.fromkeys(v for v in values if v and v != "-"))


def parse_report(text, meta=None):
    """KSEI ownership report text -> [one dict of PARSED fields], or [] when
    the text is not that form."""
    text = text.split("REPORT OF OWNERSHIP")[0]        # Indonesian half only
    name = _label(text, "Nama (sesuai SID)")
    if not name:
        return []
    row = {"holder_name": name, "holder_type": "unknown",
           "position": _label(text, "Jabatan")}
    nat = _label(text, "Kewarganegaraan").upper()
    row["domicile"] = {"WNI": "local", "WNA": "foreign"}.get(nat, "unknown")
    for key, label in (("shares_before", "Jumlah Saham Sebelum Transaksi"),
                       ("pct_before", "Hak Suara Sebelum Transaksi"),
                       ("shares_after", "Jumlah Saham Setelah Transaksi"),
                       ("pct_after", "Hak Suara Setelah Transaksi")):
        row[key] = num(_label(text, label).replace("Unit", ""))
    ctrl = _label(text, "Keterangan Pengendali").lower()
    row["controlling"] = {"ya": "yes", "tidak": "no"}.get(ctrl, "")
    keep = _label(text, "Jika ya, apakah akan mempertahankan pengendalian?").lower()
    # the form answers this for everyone; it only means something for a controller
    row["keeps_control"] = ({"ya": "yes", "tidak": "no"}.get(keep, "")
                            if row["controlling"] == "yes" else "")

    head = _HEADER.search(text)
    lines = []
    if head:
        body = text[head.start():]
        end = _TABLE_END.search(body)
        body = _HEADER.sub(" ", body[:end.start()] if end else body)
        lines = [m.groupdict() for m in
                 _LINE.finditer(" ".join(body.split()))]
    if not lines:
        return [row]                    # header fields only: a partial row

    kinds = {map_transaction(l["type"]) for l in lines}
    row["transaction_raw"] = _uniq(l["type"] for l in lines)
    row["transaction"] = kinds.pop() if len(kinds) == 1 else "other"
    status = {"direct" if l["status"] == "Langsung" else "indirect" for l in lines}
    row["ownership_kind"] = status.pop() if len(status) == 1 else "mixed"
    row["repo"] = "yes" if any(l["repo"] == "Ya" for l in lines) else "no"
    row["purpose"] = _uniq(l["purpose"].strip() for l in lines)
    row["transactions"] = len(lines)
    shares = [num(l["shares"]) or 0 for l in lines]
    row["shares_traded"] = sum(shares)
    priced = [(s, num(l["price"])) for s, l in zip(shares, lines)
              if num(l["price"]) is not None]
    if priced and sum(s for s, _ in priced):
        row["price_per_share"] = round(sum(s * p for s, p in priced)
                                       / sum(s for s, _ in priced), 2)
    dates = sorted(d for d in (parse_date(l["date"]) for l in lines) if d)
    if dates:
        row["first_transaction_date"], row["transaction_date"] = dates[0], dates[-1]
    return [row]


def have_pypdf():
    return importlib.util.find_spec("pypdf") is not None


def pdf_text(path):
    from pypdf import PdfReader          # optional dependency, imported late
    return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)


# ------------------------------------------------------------------- fetching

class FetchError(Exception):
    def __init__(self, status, detail=""):
        Exception.__init__(self, "HTTP %s %s" % (status, detail) if status
                           else detail)
        self.status = status            # 0 = no HTTP answer


def safe_pdf_url(url):
    """The URL comes from the feed, so it is untrusted: https on idx.co.id
    only. Anything else is never requested."""
    p = urllib.parse.urlsplit(url or "")
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "idx.co.id"
                                    or host.endswith(".idx.co.id"))


def fetch_pdf(url, timeout=20.0):
    """One plain urllib GET. No retry, no fallback client."""
    if not safe_pdf_url(url):
        raise FetchError(0, "not an https idx.co.id url")
    req = urllib.request.Request(url, headers={
        "User-Agent": idx3net.HEADERS["User-Agent"],
        "Accept": "application/pdf,*/*",
        "Accept-Language": idx3net.HEADERS["Accept-Language"],
        "Referer": idx3net.PAGE})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_PDF_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise FetchError(exc.code, str(exc.reason))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise FetchError(0, str(exc))
    if len(data) > MAX_PDF_BYTES:
        raise FetchError(0, "pdf larger than %d MB" % (MAX_PDF_BYTES >> 20))
    return data


def safe_name(key):
    return re.sub(r"[^A-Za-z0-9._-]", "_", key)[:150]


# --------------------------------------------------------------------- worker

class Worker:
    """Queue -> download -> text -> parse -> ownership.csv + status.

    step() does at most one job and returns the seconds to wait before it is
    worth calling again, so tests drive it with a fake clock and fake fetcher
    and never start the thread.
    """

    def __init__(self, data_dir, cfg, status, rows, fetch=fetch_pdf,
                 text=pdf_text, parse=None, ready=None, clock=time.time,
                 log=lambda m: None):
        self.data_dir = data_dir        # callable -> folder
        self.cfg = cfg                  # callable -> config dict
        self.status = status            # callable(key, ownership_status)
        self.rows = rows                # callable -> disclosures.csv rows
        self.fetch, self.text, self.clock, self.log = fetch, text, clock, log
        self.parse = parse if parse is not None else parse_report
        self.ready = ready if ready is not None else (
            lambda: self.parse is not None and have_pypdf())
        self._inbox = queue.Queue()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._last_dl = 0.0
        self._state = None
        self._have = None               # {key: [parse_status]} in ownership.csv

    # ---- called from the poll thread: O(1), no disk
    def enqueue(self, row):
        self._inbox.put(row)
        self._wake.set()

    # ---- paths and state
    def _path(self, name):
        return os.path.join(self.data_dir(), name)

    def _load(self):
        if self._state is not None and self._state["dir"] == self.data_dir():
            return
        st = {"day": "", "downloads": 0, "cool_until": 0.0, "jobs": {}}
        try:
            with open(self._path("own_queue.json"), encoding="utf-8") as fh:
                st.update(json.load(fh))
        except (OSError, ValueError):
            pass
        if not isinstance(st.get("jobs"), dict):
            st["jobs"] = {}
        st["dir"] = self.data_dir()
        self._state = st
        self._have = {}
        try:
            with open(self._path("ownership.csv"), newline="",
                      encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    self._have.setdefault(r.get("key", ""), []).append(
                        r.get("parse_status", ""))
        except OSError:
            pass

    def _save(self):
        tmp = self._path("own_queue.json") + ".tmp"
        try:
            os.makedirs(self.data_dir(), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({k: v for k, v in self._state.items() if k != "dir"},
                          fh)
            os.replace(tmp, self._path("own_queue.json"))
        except OSError as exc:
            self.log("own_queue.json not saved: %s" % exc)

    # ---- queue management
    def _add(self, row):
        key = row.get("key", "")
        jobs = self._state["jobs"]
        if key and key not in jobs:
            jobs[key] = {"ticker": row.get("ticker", ""),
                         "posted": row.get("posted", ""),
                         "url": row.get("url", ""),
                         "attempts": 0, "blocks": 0, "not_before": 0.0}

    def recover(self):
        """After a restart or crash: pick up reports still marked pending in
        disclosures.csv that the queue file does not know about. Also retries
        `no_parser` ones once a parser exists."""
        self._load()
        want = {"pending"} | ({"no_parser"} if self.ready() else set())
        for r in self.rows():
            key = r.get("key", "")
            if r.get("ownership_status") not in want or key in self._state["jobs"]:
                continue
            if key in self._have:           # rows written, status was not
                self.status(key, overall(self._have[key]))
            else:
                self._add(r)
        self._save()

    def _finish(self, key, status):
        self._state["jobs"].pop(key, None)
        self.status(key, status)
        self._save()
        self.log("ownership %s: %s" % (key, status))

    def _retry(self, key, job, seconds, now):
        job["not_before"] = now + seconds
        self._save()

    # ---- one unit of work
    def step(self):
        self._load()
        added = False
        while True:
            try:
                self._add(self._inbox.get_nowait())
                added = True
            except queue.Empty:
                break
        if added:
            self._save()
        jobs = self._state["jobs"]
        if not jobs:
            return IDLE_SECONDS
        if not self.cfg().get("extract_ownership", False):
            return IDLE_SECONDS
        now = self.clock()

        if not self.ready():                 # no pypdf, or no parser yet
            for key in list(jobs):
                self._finish(key, "no_parser")
            return IDLE_SECONDS

        due = [(j["not_before"], k) for k, j in jobs.items()
               if j["not_before"] <= now]
        if not due:
            return max(1.0, min(j["not_before"] for j in jobs.values()) - now)
        key = min(due)[1]
        job = jobs[key]
        path = os.path.join(self._path("pdf"), safe_name(key) + ".pdf")

        if not os.path.exists(path):
            if not safe_pdf_url(job["url"]):
                self._finish(key, "failed")
                return 0.0
            today = datetime.fromtimestamp(now).date().isoformat()
            if self._state["day"] != today:
                self._state.update(day=today, downloads=0)
            cap = int(self.cfg().get("pdf_daily_cap", 200))
            if self._state["downloads"] >= cap:
                return 300.0                 # resumes after midnight
            if now < self._state["cool_until"]:
                return min(60.0, self._state["cool_until"] - now)
            rate = float(self.cfg().get("pdf_rate_seconds", 5))
            if now - self._last_dl < rate:
                return rate - (now - self._last_dl)
            self._last_dl = now
            self._state["downloads"] += 1
            try:
                data = self.fetch(job["url"])
                if not data.startswith(b"%PDF"):
                    raise FetchError(0, "response is not a PDF")
            except FetchError as exc:
                self._fetch_failed(key, job, exc, now)
                return rate
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(path + ".tmp", path)

        self._extract(key, job, path, now)
        return 0.0

    def _fetch_failed(self, key, job, exc, now):
        if exc.status in (403, 429):
            job["blocks"] += 1
            self._state["cool_until"] = now + BLOCK_RETRY_SECONDS
            self.log("IDX refused the PDF download (%s): all downloads "
                     "paused %d min" % (exc, BLOCK_RETRY_SECONDS // 60))
            if job["blocks"] >= 2:
                self._finish(key, "blocked")        # give up, no third try
            else:
                job["not_before"] = now + BLOCK_RETRY_SECONDS
                self.status(key, "blocked")         # visible while it waits
                self._save()
            return
        job["attempts"] += 1
        if job["attempts"] > NET_RETRIES:
            self._finish(key, "failed")
        else:
            self._retry(key, job, NET_RETRY_SECONDS, now)

    def _extract(self, key, job, path, now):
        meta = {"key": key, "ticker": job["ticker"], "posted": job["posted"]}
        if key in self._have:                       # crash after the write
            self._finish(key, overall(self._have[key]))
            return
        try:
            text = self.text(path)
            if not text.strip():
                self._finish(key, "no_text")        # scanned image; no OCR
                return
            parsed = self.parse(text, meta) or []
            rows = [finalize(r, meta, now) for r in parsed]
            if not rows:
                rows = [dict({c: "" for c in COLUMNS}, key=key,
                             ticker=meta["ticker"], posted=meta["posted"],
                             parse_status="failed",
                             extracted_at=datetime.fromtimestamp(now)
                             .isoformat(" ", "seconds"))]
            self._append(rows)
        except OSError as exc:                      # ownership.csv locked
            job["attempts"] += 1
            if job["attempts"] > NET_RETRIES:
                self._finish(key, "failed")
            else:
                self.log("ownership.csv not written: %s" % exc)
                self._retry(key, job, NET_RETRY_SECONDS, now)
            return
        except Exception as exc:                    # unreadable or odd PDF
            self.log("ownership %s: %s: %s" % (key, type(exc).__name__,
                                               str(exc)[:120]))
            self._finish(key, "failed")
            return
        statuses = [r["parse_status"] for r in rows]
        self._have[key] = statuses
        self._finish(key, overall(statuses))

    def _append(self, rows):
        path = self._path("ownership.csv")
        new = not os.path.exists(path) or os.path.getsize(path) == 0
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUMNS)
            if new:
                w.writeheader()
            w.writerows(rows)

    # ---- thread
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _run(self):
        try:
            self.recover()
        except Exception as exc:
            self.log("ownership recover failed: %s" % exc)
        while not self._stop.is_set():
            try:
                delay = self.step()
            except Exception as exc:
                self.log("ownership worker error: %s" % exc)
                delay = IDLE_SECONDS
            self._wake.wait(max(0.2, delay))
            self._wake.clear()
