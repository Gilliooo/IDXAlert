#!/usr/bin/env python3
"""
test_portable.py - the portable zip, checked against the script that builds it.

make_portable.bat needs a PyInstaller build first, so it is checked statically,
against its own text, plus the one piece of logic it runs: the starting config.

Run:  python test_portable.py
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


bat = open(os.path.join(HERE, "make_portable.bat"), encoding="utf-8").read()
copies = [l for l in bat.splitlines() if l.lower().startswith("copy ")]

print("portable zip tests\n")
check("the folder is rebuilt from nothing every time",
      "rd /s /q" in bat and "mkdir" in bat)
for mine in ("seen.json", "latency.csv", "disclosures.csv", "opened.json",
             "logs", "config.json"):
    check("the ship list never copies the developer's %s" % mine,
          not any(mine in c and "installer" not in c.split('"')[1] or
                  (mine == "config.json" and c.split('"')[1] == "config.json")
                  for c in copies), copies)
check("it ships the exe, the README and the read-me",
      any("IDXAlert3.exe" in c for c in copies)
      and any("README.md" in c for c in copies)
      and any("READ-ME-FIRST.txt" in c for c in copies), copies)
check("autostart is forced off in the shipped config",
      "start_with_windows']=False" in bat)
check("the starting config comes from the clean template",
      "config.example.json" in bat)
check("the version is read from idx3, not hardcoded",
      "idx3.VERSION" in bat)
check("the read-me exists and says it is portable",
      "Double-click  IDXAlert3.exe" in open(os.path.join(
          HERE, "portable", "READ-ME-FIRST.txt"),
          encoding="utf-8").read())

tpl = json.load(open(os.path.join(HERE, "config.example.json"), encoding="utf-8"))
check("the template has no watchlist or secrets to leak",
      tpl["watchlist"] == [] and not tpl["channels"]["telegram"]["bot_token"]
      and not tpl["channels"]["email"]["password"])

if FAILED:
    print("\n%d FAILED" % len(FAILED))
    sys.exit(1)
print("\nall checks passed")
