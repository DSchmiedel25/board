"""
signrain.py — rain or snow about to start, and a freeze on the way, from the
15-minute part of the Open-Meteo forecast.
"""

import datetime as dt

import signlink
import signsky

SOON = 60                             # minutes ahead worth mentioning
WET = 0.1                             # mm in 15 minutes; less is a stray drop
FREEZE_FROM = 14                      # 2 PM: "tonight" means something
MILD = 40                             # a freeze after a day this warm is news


def _rows(doc, part, *keys):
    """[(when, value, ...)]. Times are local, without a zone."""
    d = (doc or {}).get(part) or {}
    return [(dt.datetime.fromisoformat(r[0]),) + r[1:]
            for r in zip(*(d.get(k) or [] for k in ("time",) + keys)) if None not in r]


def coming(doc, now, sky):
    """(word, minutes) for rain or snow starting within the hour, else None.
    Each row covers the 15 minutes before its time."""
    now = now.replace(tzinfo=None)
    rows = [r for r in _rows(doc, "minutely_15", "precipitation", "weather_code") if r[0] > now]
    if not rows or rows[0][0] - now > dt.timedelta(minutes=15) or rows[0][1] >= WET:
        return None                       # too old to trust, or already falling
    for (when, much, code), after in zip(rows, rows[1:]):
        minutes = (when - now).total_seconds() / 60 - 15
        if minutes > SOON:
            break
        if much >= WET and after[1] >= WET:              # and it lasts
            _, word, wet = sky(code)
            return (word if wet else "RAIN"), max(5, 5 * round(minutes / 5))
    return None


def freezing(doc, now):
    """Tonight's low if it's freezing after a mild day, else None."""
    if now.hour < FREEZE_FROM:
        return None
    now = now.replace(tzinfo=None)
    day = (doc or {}).get("daily") or {}
    highs = dict(zip(day.get("time") or [], day.get("temperature_2m_max") or []))
    morning = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(9))
    night = [t for when, t in _rows(doc, "hourly", "temperature_2m") if now <= when <= morning]
    if not night or min(night) > 32 or (highs.get(now.strftime("%Y-%m-%d")) or 0) < MILD:
        return None
    return round(min(night))


def _picture(parts, word, big, lines, color):
    columns = signsky.small(word) + signlink.blank(5) + signlink.typeset(
        [(color, big)]) + signlink.blank(5) + signlink.ink(
            signlink.two_lines(*lines), signlink.rgb_of("white"))
    return signlink.Picture(parts, signlink.centered(columns))


def soon_parts(word, minutes, color):
    return _picture([(color, "%s IN %d MIN    " % (word, minutes))], word, str(minutes),
                    ("MIN TO", word), color)


def freeze_parts(low, color):
    return _picture([(color, "FREEZE TONIGHT %d\u00b0    " % low)], "SNOW", "%d\u00b0" % low,
                    ("FREEZE", "TONIGHT"), color)
