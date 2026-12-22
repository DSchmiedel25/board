#!/usr/bin/env python3
"""How dark can the LED sign go? Stop ticker first: one connection at a time.

    sudo systemctl stop ticker; python3 dimtest.py; sudo systemctl start ticker
"""
import datetime as dt
import time

import signlink
import signpage
import ticker
from config import SIGN_ADDR

SHADES = (255, 128, 64, 32, 16, 8, 4, 1)


def bars():
    """Eight white blocks, each darker than the one to its left."""
    columns = []
    for v in SHADES:
        columns += [[(v, v, v)] * signlink.HEIGHT for _ in range(10)] + signlink.blank(2)
    return signlink.Picture([("white", "BARS")], columns)


def main():
    now = dt.datetime.now().astimezone()
    sign = signpage.load()
    level = ticker.level_at(ticker.settings(sign), now)
    print("Set to %d%% right now, colors at %d%%, switched %s" % (
        level, round(100 * ticker.fade_of(level)), "off" if sign.get("off") else "on"))
    for name, brightness in (("A", 1), ("B", 0)):
        signlink.show(SIGN_ADDR, bars(), still=True, brightness=brightness)
        print("%s: 8 blocks, sign's dimmer at %d. Look for 20 seconds." % (name, brightness),
              flush=True)
        time.sleep(20)


if __name__ == "__main__":
    main()
