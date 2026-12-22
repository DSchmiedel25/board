#!/usr/bin/env python3
"""Which ways can the clock change on the LED sign? Stop ticker first.

    sudo systemctl stop ticker; python3 clocktest.py; sudo systemctl start ticker
"""
import datetime as dt
import time

import signlink
import ticker
from config import SIGN_ADDR

LOOK = 9
A, B = (dt.datetime(2026, 1, 1, 12, 59), dt.datetime(2026, 1, 1, 13, 0))


def roll(old, new, steps=6):
    """Whatever differs slides down out of the way, column by column."""
    out = []
    for n in range(1, steps + 1):
        d = round(n * signlink.HEIGHT / steps)
        out.append([a if a == b else (b + a)[signlink.HEIGHT - d:2 * signlink.HEIGHT - d]
                    for a, b in zip(old, new)])
    return out


def with_seconds(s):
    """12:59 with a small PM above small seconds."""
    left = signlink.typeset([("red", "12:59")]) + signlink.blank(2) + signlink.ink(
        signlink.two_lines("PM", "%02d" % s), signlink.rgb_of("red"))
    right = signlink.typeset([("green", "40\u00b0")])
    return left + signlink.blank(signlink.WIDTH - len(left) - len(right)) + right


def main():
    conf = ticker.settings({"settings": {"animate": True}})
    a, b = (ticker.ticking(ticker.clock_parts(40, t, "SUNNY"), t, conf) for t in (A, B))
    blink = signlink.program(b.frames, ms=b.ms)
    tests = [("1  colon blinks, sun moves", [blink])] + [
        ("%d  sign's own effect %d" % (n, e),
         [signlink.program([b.columns], ms=60000, effect=e)])
        for n, e in ((2, 1), (3, 2), (4, 5), (5, 6), (6, 7))] + [
        ("7  numbers roll, then the colon blinks",
         [signlink.program([a.columns] + roll(a.columns, b.columns), ms=120), blink]),
        ("8  seconds, counting by 5",
         [signlink.program([with_seconds(s) for s in range(0, 60, 5)], ms=5000)]),
        ("9  seconds, counting by 1 (slow to send)",
         [signlink.program([with_seconds(s) for s in range(60)], ms=1000)])]
    for name, contents in tests:
        signlink.show(SIGN_ADDR, ticker.clock_parts(40, A, "SUNNY"), still=True)
        time.sleep(2)
        began = time.time()
        print(name, end="", flush=True)
        try:
            signlink._send(SIGN_ADDR, contents, tries=2)
        except OSError as e:
            print("   (didn't work: %s)" % e, flush=True)
            time.sleep(3)
            continue
        print("   (sent in %.1f seconds)" % (time.time() - began), flush=True)
        time.sleep(LOOK if name[0] < "8" else 16)


if __name__ == "__main__":
    main()
