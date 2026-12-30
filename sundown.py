"""
sundown.py — whether it's dark out, for every picture of the sky.

The sign, the Pixoo and the wall board all ask here, so none of them has the sun
up after the others have put it to bed.
"""

import datetime as dt
import math

from config import LAT, LON


def is_dark(now):
    """Whether the sun is down where the board is, so the sky gets a moon.
    Worked out from the date and place; good to a minute or two."""
    days = now.timestamp() / 86400 - 10957.5                  # since noon, Jan 1 2000
    turn = math.radians(357.529 + 0.98560028 * days)
    along = math.radians(280.459 + 0.98564736 * days + 1.915 * math.sin(turn)
                         + 0.020 * math.sin(2 * turn))
    tilt = math.radians(23.439)
    up = math.asin(math.sin(tilt) * math.sin(along))
    across = math.atan2(math.cos(tilt) * math.sin(along), math.cos(along))
    spin = math.radians(280.4606 + 360.9856474 * days + LON)
    lat = math.radians(LAT)
    height = math.asin(math.sin(lat) * math.sin(up)
                       + math.cos(lat) * math.cos(up) * math.cos(spin - across))
    return math.degrees(height) < -0.833


_last = [None, None]                  # a day, and when its sun goes down


def sets(now):
    """When the sun goes down today, as a timestamp, or None if it doesn't."""
    if _last[0] != now.date():
        noon = dt.datetime.combine(now.date(), dt.time(12)).astimezone(now.tzinfo)
        late = lambda s: is_dark(noon + dt.timedelta(seconds=s))
        low, high = 0, 12 * 3600
        found = not late(low) and late(high)
        while found and high - low > 5:
            mid = (low + high) // 2
            low, high = (low, mid) if late(mid) else (mid, high)
        _last[:] = now.date(), noon.timestamp() + high if found else None
    return _last[1]
