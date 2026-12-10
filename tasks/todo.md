# Todo

## Slice A: self-heal
- [ ] A1 Fetcher.reset() in idx3net.py
  - Acceptance: closes clients, new Health list, keeps Skew + preferred client, clears cooldowns
  - Verify: test_selfheal.py (new)
  - Files: idx3net.py, test_selfheal.py
- [ ] A2 Backoff by failure kind in Watcher.backoff()
  - Acceptance: 403/429 -> 150s doubling cap 600s; other -> 10s doubling cap 60s; reset() after block / 3 net failures; success clears state
  - Verify: test_selfheal.py; idx3.py --selftest (old 900s/<60 checks updated)
  - Files: idx3.py, test_selfheal.py
- [ ] A3 Clock-jump + watchdog
  - Acceptance: wake gap > 3x baseline -> reset + immediate poll; no success for max(10min,10x baseline) in active hours -> reset
  - Verify: test_selfheal.py with fake clock
  - Files: idx3.py, test_selfheal.py
- [ ] A4 Engine supervisor in tray
  - Acceptance: crashed Watcher.run restarts after 5s, traceback logged; stop does not restart
  - Verify: test_tray.py
  - Files: idx3tray.py, test_tray.py
- [ ] A5 Blue only in stale_feed_hours
  - Acceptance: stale age outside window stays green; inside goes blue; config key stale_feed_hours in example
  - Verify: test_tray.py
  - Files: idx3tray.py, idx3.py (default config), config.example.json, test_tray.py
- CHECKPOINT: test_all.bat green; manual network-unplug test

## Slice B: position
- [ ] B1 anchor() + popup uses it
  - Acceptance: 4 corners + unknown fallback; default pixel-identical to today
  - Verify: test_position.py (new), test_popup.py
  - Files: idx3popup.py, test_position.py
- [ ] B2 Options combobox + validation + config key
  - Acceptance: saves/loads channels.popup.position; invalid rejected; old config works
  - Verify: test_options.py
  - Files: idx3options.py, idx3.py (defaults), config.example.json, test_options.py
- CHECKPOINT: manual: each corner + Send test notification

## Slice C: dashboard
- [ ] C1 matches() -> (bool, reason)
  - Acceptance: reasons watchlist:/keyword:/excluded:/not in watchlist; all callers updated
  - Verify: test_filters.py, --selftest
  - Files: idx3.py, test_filters.py
- [ ] C2 disclosures.csv writer after submit
  - Acceptance: row per fresh item (alerted|rejected, reason); retention + 20,000 cap; temp dir in tests; alert latency unchanged
  - Verify: test_dash.py, --selftest
  - Files: idx3.py (or idx3dash.py), test_dash.py
- [ ] C3 idx3dash.py load/filter/sort
  - Acceptance: search, ticker, date, sort, alerted-only default
  - Verify: test_dash.py
  - Files: idx3dash.py, test_dash.py
- [ ] C4 Window: Alerts + Status tabs
  - Acceptance: toggle changes rows; row double-click opens https PDF; status refresh 2s; bar packed before notebook; vars bound to root
  - Verify: test_dashwindow.py (fake toolkit)
  - Files: idx3dashwindow.py, test_dashwindow.py
- [ ] C5 Tray Dashboard item (default) + test_all.bat/build3.bat/spec include new files
  - Acceptance: double-click opens dashboard; build includes new modules
  - Verify: test_tray.py; build3.bat
  - Files: idx3tray.py, test_all.bat, build3.bat, IDXAlert3.spec, test_tray.py
- CHECKPOINT: full suite, build3.bat, README/guide update
