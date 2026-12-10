#!/usr/bin/env python3
"""
test_position.py - where the popup lands. Pure arithmetic, no display.

Run:  python test_position.py
"""

import sys

import idx3
import idx3popup

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


SW, SH, W, H = 1920, 1080, 440, 300
a = lambda p: idx3popup.anchor(p, SW, SH, W, H)

print("popup position tests\n")
check("bottom-right matches the pre-3.4 placement",
      a("bottom-right") == (SW - W - 24, SH - H - 72))
check("bottom-left", a("bottom-left") == (24, SH - H - 72))
check("top-right", a("top-right") == (SW - W - 24, 24))
check("top-left", a("top-left") == (24, 24))
check("an unknown name falls back to bottom-right",
      a("middle") == a("bottom-right") and a(None) == a("bottom-right"))
check("a popup bigger than the screen never goes off the top/left",
      idx3popup.anchor("bottom-right", 300, 200, 440, 300) == (0, 0))
check("the four names are exactly the supported set",
      set(idx3popup.POSITIONS) == {"top-left", "top-right",
                                   "bottom-left", "bottom-right"})
check("the default config uses bottom-right",
      idx3.DEFAULT_CONFIG["channels"]["popup"]["position"] == "bottom-right")

if FAILED:
    print("\n%d FAILED" % len(FAILED))
    sys.exit(1)
print("\nall checks passed")
