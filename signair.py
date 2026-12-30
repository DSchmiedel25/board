"""
signair.py — how clean the air is outside, from Open-Meteo. Only worth saying
when it's bad: wildfire smoke, or a hazy summer day.
"""

import sys
import time

import signlink
from config import LAT, LON

URL = ("https://air-quality-api.open-meteo.com/v1/air-quality"
       f"?latitude={LAT}&longitude={LON}&current=us_aqi&timezone=auto")
EVERY, OLD, BAD = 1800, 3 * 3600, 101           # seconds, seconds, and where the EPA starts to worry
# AQI from, word, color
LEVELS = ((301, "HAZARDOUS", "red"), (201, "VERY BAD", "red"), (151, "UNHEALTHY", "red"), (BAD, "POOR", "orange"))
HAZE = ["0" * 13] * 3 + ["0011100011100", "0100010100010", "1000001000001"] + ["0" * 13] + ["0011100011100", "0100010100010", "1000001000001"] + [
    "0" * 13] + ["0011100011100", "0100010100010", "1000001000001"] + ["0" * 13] * 2


def level(aqi):
    """(word, color) if it's bad, else None."""
    return next(((word, color) for low, word, color in LEVELS if (aqi or 0) >= low), None)


def parts(aqi, ink):
    got = level(aqi)
    if not got:
        return []
    word, color = got
    color = ink("air.text", color)
    return signlink.Picture([(color, "AIR QUALITY %d %s    " % (aqi, word))], signlink.centered(
        signlink.ink(HAZE, signlink.rgb_of(color)) + signlink.blank(3) + signlink.typeset([(color, str(aqi))]) + signlink.blank(3)
        + signlink.ink(signlink.two_lines("AIR IS".ljust(len(word)), word.ljust(6)), signlink.rgb_of("white"))))


class Air:
    def __init__(self):
        self.aqi, self.at, self.tried = None, 0, None

    def now(self, web, ts):
        """The number, or None if there hasn't been one lately. web is ticker's."""
        clock = time.monotonic()
        if self.tried is None or clock - self.tried >= EVERY:
            self.tried = clock
            try:
                got = ((web(URL, "air") or {}).get("current") or {}).get("us_aqi")
                if got is not None:
                    self.aqi, self.at = round(float(got)), ts
            except (AttributeError, TypeError, ValueError) as e:
                print("air changed shape? %r" % e, file=sys.stderr)
        return self.aqi if 0 <= ts - self.at < OLD else None
