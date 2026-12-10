# Plan: position, dashboard, self-heal  (spec: ../SPEC-position-dashboard-selfheal.md)

Order: self-heal -> position -> dashboard. Each slice ships green on its own
(`test_all.bat` passes after every task). No slice touches the poll->submit hot path.

## Slice A: self-heal (fixes the restarts)
Fetcher.reset() -> failure-kind backoff -> clock-jump + watchdog -> supervisor -> blue-window fix.
Risk: faster retry worsens a 403 block. Mitigation: 150 s floor, tested.
Risk: reset() drops preferred client / skew. Mitigation: keep both, tested.

## Slice B: popup position
anchor() pure fn -> popup uses it -> Options combobox + validation + config.example.
Risk: low. Old configs lack the key -> default bottom-right.

## Slice C: dashboard
matches() returns reason -> disclosures.csv writer (off hot path) -> idx3dash.py pure
load/filter/sort -> window (Alerts, Status) -> tray item + default.
Risk: CSV append delays alert. Mitigation: append after dispatcher.submit; selftest latency unchanged.
Risk: Tk layout bugs seen before. Mitigation: pack bar before notebook, vars bound to root, fake-toolkit test.

## Checkpoints
After A: manual unplug-network test. After B: manual corner test. After C: full suite + build3.bat.
