#!/usr/bin/env python3
"""
idx3dash - the data behind the dashboard window. No Tk in here.

latency.csv only ever holds alerts, so "what did my filters reject, and did I
want it" had no answer. disclosures.csv holds one row per disclosure the
engine saw, alerted or not, with the reason. The window reads it back; the
engine appends to it after the alert has gone out, never before.
"""

import csv
import json
import os
import threading
from datetime import datetime, timedelta

import idx3cat

OLD_COLUMNS = ["seen_at", "key", "ticker", "posted", "title", "verdict",
               "reason", "url"]
COLUMNS = OLD_COLUMNS + ["category", "priority", "ownership_status"]
MAX_ROWS = 20000

# ownership_status: n_a (not an ownership report), pending, extracted, partial,
# failed, blocked, no_text, no_parser. Blank = an ownership report that was not
# scheduled for extraction (first-run seed, or extract_ownership off).

# The poll thread appends while the ownership worker rewrites a row's status,
# and a rewrite that races an append loses the appended row. One lock for every
# Store (a Store is re-created when data_dir changes) keeps that impossible.
_LOCK = threading.RLock()


class Store:
    def __init__(self, path):
        self.path = path
        self.migrate()

    def append(self, decisions, extract=False):
        """decisions: (item, matched, reason) triples. Never raises - a full
        disk must not cost an alert. Returns the rows written as dicts, so the
        caller can queue the ones whose ownership_status is "pending"."""
        if not decisions:
            return []
        out = []
        try:
            now = datetime.now().isoformat(" ", "seconds")
            for it, matched, reason in decisions:
                files = it.get("files") or []
                url = files[0].get("url", "") if files else ""
                title, ticker = it.get("title", ""), it.get("ticker", "")
                cat, prio = idx3cat.categorize(title, ticker)
                if not idx3cat.is_ownership_report(title, url):
                    status = "n_a"
                else:
                    status = "pending" if extract else ""
                out.append({"seen_at": now, "key": it.get("key", ""),
                            "ticker": ticker, "posted": it.get("posted", ""),
                            "title": title,
                            "verdict": "alerted" if matched else "rejected",
                            "reason": reason, "url": url, "category": cat,
                            "priority": prio, "ownership_status": status})
            with _LOCK:
                new = (not os.path.exists(self.path)
                       or os.path.getsize(self.path) == 0)
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "a", newline="", encoding="utf-8") as fh:
                    w = csv.DictWriter(fh, fieldnames=COLUMNS)
                    if new:
                        w.writeheader()
                    w.writerows(out)
            return out
        except Exception:
            return []

    def _rewrite(self, rows):
        tmp = self.path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, self.path)

    def migrate(self):
        """A file with the old 8-column header is rewritten once with the new
        header and blank new columns. Must run before the first append: a
        short header with long rows underneath reads back misaligned."""
        try:
            with _LOCK:
                with open(self.path, newline="", encoding="utf-8") as fh:
                    header = next(csv.reader(fh), None)
                if (not header or header == COLUMNS
                        or any(c not in COLUMNS for c in header)):
                    return
                self._rewrite(load(self.path))
        except Exception:
            pass

    def update_status(self, updates):
        """{key: ownership_status}. Rewrites the file only if a row changes
        (tmp file + os.replace, like trim). Returns how many rows changed."""
        try:
            with _LOCK:
                rows = load(self.path)
                n = 0
                for r in rows:
                    new = updates.get(r["key"])
                    if new is not None and r["ownership_status"] != new:
                        r["ownership_status"] = new
                        n += 1
                if n:
                    self._rewrite(rows)
                return n
        except Exception:
            return 0

    def trim(self, max_rows=MAX_ROWS, keep_days=0):
        """Drop rows older than keep_days (0 = keep) and anything beyond the
        newest max_rows. Rewrites the file only when something goes."""
        try:
            with _LOCK:
                rows = load(self.path)
                kept = rows
                if keep_days:
                    cutoff = (datetime.now() - timedelta(days=keep_days)
                              ).isoformat(" ", "seconds")
                    kept = [r for r in kept if r["seen_at"] >= cutoff]
                kept = kept[-max_rows:]
                if len(kept) == len(rows):
                    return
                self._rewrite(kept)
        except Exception:
            pass


def load(path):
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return [{c: (r.get(c) or "") for c in COLUMNS}
                    for r in csv.DictReader(fh)]
    except OSError:
        return []


PERIODS = ("Today", "This week", "This month", "This year", "All")


def period_start(period, today=None):
    """First day (YYYY-MM-DD) a row may have, or "" for no limit."""
    d = today or datetime.now().date()
    if period == "Today":
        return d.isoformat()
    if period == "This week":                       # weeks start Monday
        return (d - timedelta(days=d.weekday())).isoformat()
    if period == "This month":
        return d.replace(day=1).isoformat()
    if period == "This year":
        return d.replace(month=1, day=1).isoformat()
    return ""


def filter_rows(rows, show_all=False, text="", ticker="", period="All",
                today=None, unread_only=False, opened=()):
    text, ticker = text.strip().lower(), ticker.strip().upper()
    start = period_start(period, today)
    out = []
    for r in rows:
        if not show_all and r["verdict"] != "alerted":
            continue
        if ticker and ticker not in r["ticker"].upper():
            continue
        if unread_only and (not r["url"] or r["url"] in opened):
            continue
        if start and r["seen_at"][:10] < start:
            continue
        if text and text not in " ".join(
                (r["ticker"], r["title"], r["reason"])).lower():
            continue
        out.append(r)
    return out


def sort_rows(rows, column=None, reverse=False):
    """No column (or an unknown one): newest first."""
    if column not in COLUMNS:
        return sorted(rows, key=lambda r: r["seen_at"], reverse=True)
    return sorted(rows, key=lambda r: r[column].lower(), reverse=reverse)


DRAW_LIMIT = 2000


def summary(rows):
    return {"total": len(rows),
            "alerts": sum(r["verdict"] == "alerted" for r in rows),
            "rejected": sum(r["verdict"] != "alerted" for r in rows),
            "tickers": len({r["ticker"] for r in rows if r["ticker"]})}


def why_summary(rows, top=6):
    """[(reason, count)] for the rejected rows, most common first."""
    counts = {}
    for r in rows:
        if r["verdict"] != "alerted":
            counts[r["reason"]] = counts.get(r["reason"], 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])[:top]


def load_opened(path):
    """{url: when} of disclosures already opened from the dashboard."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_opened(path, opened):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(opened, fh)
        os.replace(tmp, path)
    except OSError:
        pass


def safe_url(url):
    """Feed data is untrusted: only https links are ever opened."""
    return bool(url) and str(url).lower().startswith("https://")


def status_rows(w, now):
    """(label, value) pairs for the Status tab, from a live Watcher."""
    s = w.stats()
    state = "paused" if w.paused else ("error" if w.last_error else "ok")
    last = ("never" if not w.last_poll_at
            else "%s (%ds ago)" % (datetime.fromtimestamp(w.last_poll_at)
                                   .strftime("%H:%M:%S"), now - w.last_poll_at))
    age = s["feed_age_min"]
    rows = [
        ("State", state),
        ("Last successful poll", last),
        ("Newest feed item", "n/a (market closed)" if age is None
         else "%d min old" % age),
        ("Active client", "%s, %s ms" % (s["client"] or "-", s["fetch_ms"] or "-")),
        ("Consecutive failures", str(w.consecutive_failures)),
        ("Last error", w.last_error or "none"),
        ("Next retry", "in %ds" % (w.retry_at - now) if w.retry_at > now
         else "-"),
        ("Polls / failures", "%d / %d" % (s["polls"], s["failures"])),
        ("Alerts sent", str(s["alerts"])),
    ]
    for h in w.fetcher.health:
        if not h.available:
            val = "cooling %ds (%d refusals)" % (h.cool_until - now, h.refusals)
        elif h.fail:
            val = "failing: %s" % (h.last_error or "?")[:60]
        else:
            val = "ok" + (", %d ms" % (h.last_ms * 1000) if h.last_ms else "")
        rows.append(("Client %s" % h.name, val))
    return rows
