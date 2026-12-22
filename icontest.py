#!/usr/bin/env python3
"""What hides the LED sign's play icon while it loads? Stop ticker first.

    sudo systemctl stop ticker; python3 icontest.py; sudo systemctl start ticker
"""
import datetime as dt
import time

import signlink
import signpage
import ticker
from config import SIGN_ADDR

TIMES, WAIT = 3, 4


def clock(minute, moving):
    now = dt.datetime(2026, 6, 1, 12, minute).astimezone()
    conf = ticker.settings({"settings": {"animate": True}})
    parts = ticker.clock_parts(40, now, "SUNNY")
    if not moving:
        return signlink.program([parts.columns])
    parts = ticker.ticking(parts, now, conf)
    return signlink.program(parts.frames, ms=parts.ms)


def connect(job):
    """Run job(link) on a fresh connection, trying again if it won't take."""
    for left in (3, 2, 1, 0):
        try:
            sock = signlink._dial(SIGN_ADDR)
            try:
                link = signlink.Link(sock)
                link.open()
                return job(link)
            finally:
                sock.close()
        except OSError:
            if not left:
                raise
            time.sleep(2)


def main():
    level = max(6, ticker.level_at(ticker.settings(signpage.load()), dt.datetime.now().astimezone()))

    def plain(moving):
        return lambda n: connect(lambda link: link.show([clock(n, moving)]))

    def hidden(n):
        def job(link):
            link.brightness(0)
            try:
                link.show([clock(n, True)])
            finally:
                link.brightness(level)
        connect(job)
    tests = (("A  still clock", plain(False)), ("B  moving clock, the way it is now", plain(True)),
             ("C  moving clock, dark while it loads", hidden))
    try:
        for i, (name, send) in enumerate(tests):
            print(name, end="", flush=True)
            for n in range(TIMES):
                began = time.time()
                send(10 * i + 10 + n)
                print("  %.1fs" % (time.time() - began), end="", flush=True)
                time.sleep(WAIT)
            print()
    finally:                              # never leave it dark
        connect(lambda link: link.brightness(level))


if __name__ == "__main__":
    main()
