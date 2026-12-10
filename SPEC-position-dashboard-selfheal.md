# Spec: IDXAlert v3 — popup position, dashboard, self-healing

Status: DRAFT for review. Intent confirmed in chat 2026-10-09.

## Objective

Three changes, built in this order (smallest/most painful first):

1. **Self-healing.** The tray gets stuck blue or red until the user quits and
   reopens. It must recover by itself.
2. **Popup position.** Options setting: which screen corner the popup uses.
3. **Dashboard.** A tray-opened window like JCIAlert's (`jcialert/jcidashwindow.py`):
   Alerts tab + Status tab.

User: one person running this on a Windows PC to catch IDX disclosures fast.
Success: see Success Criteria.

### What the logs show (evidence for #1)

- 470 `HTTP 403` refusals (all four clients at once) + 22 `HTTP 503` + ~18 DNS
  failures (`getaddrinfo failed`) across all logs.
- `Watcher.backoff()` (`idx3.py:828`): `min(3600, 5 * 2**n)`, and **>= 900 s on
  any 403/429**. After ~10 consecutive network failures a plain DNS outage
  backs off a full **hour**. A restart resets `consecutive_failures`, which is
  why restarting "fixes" it. This is the red case.
- **Blue is not a failure.** `refresh_icon` (`idx3tray.py:68`) goes blue when
  the newest feed item is older than `stale_feed_warn_minutes` (90). IDX
  publishes nothing overnight, at weekends or on holidays, so blue is
  legitimate then. A restart "fixes" it only because `feed_age_minutes`
  resets to `None` until the first poll. This is a false alarm, not a stall.
  (Real stalls are still possible; see Watchdog.)

## Assumptions (correct me now)

1. Windows, Python 3.10+, tkinter popup, pystray tray. No new dependencies.
2. Local PC clock is WIB (UTC+7), as `_check_freshness` already assumes.
3. "Position" = four corners of the primary monitor. The popup is **one window**
   holding up to `max_visible` rows, so "anchor corner" is the whole feature.
4. Defaults keep today's behaviour: popup bottom-right, 24 px from the right,
   72 px above the bottom (taskbar clearance).
5. A 403 block is IDX's decision. We recover faster once it lifts; we cannot
   bypass it.
6. Rejected disclosures are not stored today (`latency.csv` holds alerts only),
   so the dashboard's "Show everything" needs new storage.

## Design

### 1. Self-healing (`idx3.py`, `idx3net.py`, `idx3tray.py`)

Replace the one-size backoff with a policy keyed on failure kind:

| Failure | Wait before next try | Also |
|---|---|---|
| 403/429 (block) | 150 s, doubling per consecutive block, cap 600 s | rebuild all clients (new sockets, cookies) before the retry |
| DNS / connect / timeout / 5xx | 10 s, doubling, **cap 60 s** | rebuild clients after 3 in a row |
| Clock jump (wake from sleep: wall-clock gap > 3x baseline) | none | rebuild clients, poll immediately |

- `Fetcher.reset()` (new): close clients, build fresh `Health` list, **keep**
  `Skew` and the remembered preferred client. Cooldowns cleared.
- **Watchdog:** if `paused` is false, inside active hours, and no successful
  poll for `max(10 min, 10 x baseline)`, log it and `reset()` the fetcher.
- **Supervisor:** the engine thread must not die silently. If `Watcher.run`
  exits for any reason other than `stop`, the tray restarts it after 5 s and
  logs the traceback. (Check `idx3tray.engine()` first; add only if missing.)
- Every recovery path logs one line: `recovered via <client> after <n> failures`.
- The retry floor means a block is never hammered faster than one try per 150 s.

**Blue fix (separate from the above):** only evaluate "feed stale" on weekdays
09:00–16:30 local. Outside that window the icon stays green when polls succeed.
`stale_feed_warn_minutes` keeps its meaning; new `stale_feed_hours` config
(`{"start":"09:00","end":"16:30","days":[0,1,2,3,4]}`) holds the window.
Holidays inside the window still show blue; acceptable, documented.

### 2. Popup position (`idx3popup.py`, `idx3options.py`, `config.example.json`)

- New `channels.popup.position`: one of `top-left`, `top-right`,
  `bottom-left`, `bottom-right` (default `bottom-right`).
- `idx3popup.py:282` currently hard-codes
  `+%d+%d % (sw - W - 24, sh - H - 72)`. Replace with a small
  `anchor(position, sw, sh, W, H)` pure function returning `(x, y)`.
  Bottom corners keep 72 px clearance, top corners use 24 px.
- Options: a read-only combobox in the popup section, saved by the existing
  `Save`/`Apply` path, validated against the four values. Unknown/missing
  value falls back to `bottom-right`.
- Takes effect on the next popup (config is re-read per tick already).

### 3. Dashboard (new `idx3dash.py` + `idx3dashwindow.py`, `idx3tray.py`, `idx3.py`)

Model on `jcidashwindow.py` (button bar packed `side="bottom"` **before** the
notebook; every Tk variable created with `master=root`; see the two comments at
the top of that file — they are real bugs we already hit in `idx3options.py`).

**Data.** New file `disclosures.csv` beside `latency.csv`. One row per fresh
disclosure the engine sees, appended off the hot path (after
`dispatcher.submit`, never before):
`seen_at, key, ticker, posted, title, verdict (alerted|rejected), reason, url`.
`reason` comes from `matches()`; refactor it to return `(bool, reason)` where
`reason` is e.g. `watchlist:BBCA`, `keyword:dividen`, `not in watchlist`,
`excluded:rups`. Retention follows the existing `log_retention_days`
(0 = keep), plus a hard cap of 20,000 rows.

**Alerts tab.** Default view = `verdict == alerted`. "Show everything"
toggle adds rejected rows. Columns: time, ticker, title, reason. Filters:
search text, ticker, date. Click header to sort. Double-click row opens the PDF
(https-only, same rule as popup). The first run and `--selftest` use a temp
`data_dir`, never the user's real file.

**Status tab.** Read-only, refreshed every 2 s from `Watcher.stats()` plus
`Fetcher.health`: active client, per-client state (ok / cooling Ns / failing),
last error, last successful poll, feed age, consecutive failures, next retry
in Ns, polls/failures counters. Buttons: Check now, Pause/Resume, Open folder.

**Tray.** New item `Dashboard` (becomes `default=True`, so double-click opens
it). `Check now` stays in the menu, no longer the default.

## Commands

```
Run tray (source):   python idx3tray.py
Run headless:        python idx3.py
Selftest:            python idx3.py --selftest
All offline suites:  test_all.bat
Single suite:        python test_<name>.py
Build exe:           build3.bat          (runs every suite first)
```

## Project structure

```
idx3.py            engine, watcher, backoff, channels, selftest   (grows; see Boundaries)
idx3net.py         clients, Health, Fetcher                       (+ reset())
idx3popup.py       popup window                                   (+ anchor())
idx3options.py     Options window                                 (+ position combobox)
idx3tray.py        tray, menu, icon colour                        (+ Dashboard item, supervisor)
idx3dash.py        NEW: load/filter/sort disclosures.csv (pure, no Tk)
idx3dashwindow.py  NEW: Tk window (Alerts + Status tabs)
test_selfheal.py   NEW   test_position.py NEW   test_dash.py NEW   test_dashwindow.py NEW
```

## Code style

Match the repo: standard library only, short docstrings that explain *why*,
logic in pure functions and Tk in a thin shell, tests as plain scripts that
print `PASS`/`FAIL` and exit non-zero on failure.

```python
def anchor(position, sw, sh, w, h):
    """Top-left pixel for the popup. Unknown names fall back to bottom-right."""
    right = position.endswith("right")
    top = position.startswith("top")
    x = sw - w - 24 if right else 24
    y = 24 if top else sh - h - 72
    return x, y
```

## Testing strategy

All offline, no network, no display (fake toolkit, as `test_options.py`).
Write the failing test first.

- **Self-heal (`test_selfheal.py`):** fake fetcher raising 403 / DNS / 503
  sequences; assert wait values (150/300/600 cap; 10/20/40/60 cap), that
  `reset()` runs, that cooldowns clear, that a success resets
  `consecutive_failures` and `last_error`, watchdog trips after the idle
  threshold, clock-jump triggers an immediate poll. Supervisor restarts a
  crashed engine thread.
- **Blue fix:** stale age outside `stale_feed_hours` stays green; inside it
  goes blue (extend `test_tray.py`).
- **Position:** `anchor()` for all four values + unknown + tiny screen;
  Options round-trips the value; invalid value rejected on save; engine can
  still load the saved config.
- **Dashboard:** `idx3dash` load/filter/sort/retention/cap on fixture CSVs;
  `matches()` reasons; window builds with the fake toolkit, button bar packed
  before notebook, vars bound to root, toggle changes row count.
- **Regression:** every existing suite still passes; `--selftest` timings
  unchanged (alert latency must not get worse: the CSV append happens after
  `dispatcher.submit`).
- **Manual (once, before ship):** unplug network 2 min → tray goes red then
  green by itself; Options → each corner → Send test notification.

## Boundaries

- **Always:** tests first; run `test_all.bat` before any build; keep the
  alert path (`poll` → `dispatcher.submit`) free of new work; keep https-only
  links and HTML escaping in channels; write test data to a temp dir.
- **Ask first:** adding any dependency; changing the poll schedule or request
  budget; changing `latency.csv` columns; splitting `idx3.py` (it is 1,500+
  lines — new logic goes in new modules, not into it, where possible).
- **Never:** retry faster than the 150 s floor after a 403; hide failures
  (every swallowed exception on the recovery path logs a line); delete or
  rewrite the user's real `config.json`, `seen.json`, `latency.csv`; commit
  secrets; remove a failing test.

## Success criteria

1. Simulated 403 on all clients: no request for >= 150 s, then clients are
   rebuilt and the next success clears red without a restart.
2. Simulated DNS outage of 30 min: wait never exceeds 60 s; first poll after
   the network returns succeeds and the tray is green within 60 s.
3. Machine sleeps then wakes: a poll happens immediately, no 15-minute hang.
4. Icon is green overnight and at weekends when polls succeed; blue only when
   stale inside `stale_feed_hours`.
5. All four position values place the popup in the right corner on a 1920x1080
   fake screen; Options saves/loads them; old configs without the key still
   work.
6. Dashboard opens from tray (double-click and menu). Alerts tab shows alerts
   by default and rejected rows with a reason under "Show everything"; search,
   ticker, date and sort work; Status tab reflects a forced failure within 2 s.
7. All old and new suites pass; `--selftest` latency checks unchanged.

## Open questions

1. 403 wait: 150 s start, cap 600 s. Okay, or want a different cap?
2. Stale window 09:00–16:30 Mon–Fri local. Right for you (IDX trades roughly
   09:00–16:00 WIB)?
3. `disclosures.csv`: keep forever (0) or default to 30 days? Default proposed:
   follow `log_retention_days`, cap 20,000 rows.
4. Dashboard row double-click: open PDF (proposed) or open the IDX page?
