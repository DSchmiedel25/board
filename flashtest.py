#!/usr/bin/env python3
"""How short can the LED sign's blackout get? Stop ticker first.

    sudo systemctl stop ticker; python3 flashtest.py; sudo systemctl start ticker
"""
import datetime as dt
import time

import signlink
import signpage
import signsky
import ticker
from config import SIGN_ADDR

TIMES, WAIT = 4, 3


def picture(n, now):
    return [signlink.program([ticker.clock_parts(34, now, "SUNNY").columns])]


def letters(n, now):
    """The same clock as text: one color a shape, one dot between shapes."""
    left = signlink.compose([("red", now.strftime("%-I:%M %p"))])
    right = signlink.compose([("green", "34\u00b0")])
    sun = signlink._trim(["".join("1" if any(c[y]) else "0" for c in signsky.small("SUNNY", False, n % 4))
                          for y in range(signlink.HEIGHT)])
    used = signlink.width(left) + signlink.width(right) + len(sun[0])
    shapes = left + signlink._spacer(signlink.WIDTH - used - 3) + [((255, 200, 0), sun)] \
        + signlink._spacer(3) + right
    return signlink.encode(signlink._items(shapes), still=True)


def main():
    level = max(6, ticker.level_at(ticker.settings(signpage.load()), dt.datetime.now().astimezone()))
    tests = (("A  picture, dark while it loads (now)", picture, True),
             ("B  letters, dark while it loads", letters, True),
             ("C  letters, nothing hidden", letters, False))
    try:
        for i, (name, make, hide) in enumerate(tests):
            print(name, end="", flush=True)
            for n in range(TIMES):
                contents = make(n, dt.datetime(2026, 6, 1, 12, 10 * (i + 1) + n).astimezone())
                began = time.time()
                signlink._send(SIGN_ADDR, contents, level, hide=hide)
                print("  %.1fs" % (time.time() - began), end="", flush=True)
                time.sleep(WAIT)
            print()
    finally:                              # never leave it dark
        signlink.dim(SIGN_ADDR, level)


if __name__ == "__main__":
    main()
