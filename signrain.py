"""
signrain.py — rain or snow about to start, snow or ice later on, and a freeze on
the way, from the Open-Meteo forecast.
"""

import datetime as dt
import math

import signlink
import signsky

SOON = 60                             # minutes ahead worth mentioning
WET = 0.1                             # mm in 15 minutes; less is a stray drop
AHEAD = 18                            # hours ahead that snow or ice is worth knowing about
FLURRY = 0.1                          # cm in an hour; less isn't snow
ENOUGH = 0.5                          # cm in all, about a fifth of an inch: roads get slick
LIKELY = 50                           # % chance that makes it worth saying however little it is
GAP = 3                               # hours it can let up and still be the same snow
ICY = (56, 57, 66, 67)                # the forecast's numbers for freezing rain and drizzle
SNOWY = (71, 73, 75, 77, 85, 86)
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


def ahead(doc, now):
    """Snow or ice on the way, before the sign would say it's about to start:
    {"word", "at": when it starts, or None if it has, "cm"}, or None. Each row
    covers the hour before its time."""
    now = now.replace(tzinfo=None)
    rows = [r for r in _rows(doc, "hourly", "snowfall", "weather_code") if now < r[0] <= now + dt.timedelta(hours=AHEAD + 8)]
    chance = dict(_rows(doc, "hourly", "precipitation_probability"))
    spell = []
    for when, cm, code in rows:
        if cm >= FLURRY or code in ICY or code in SNOWY:
            if spell and when - spell[-1][0] > dt.timedelta(hours=GAP):
                break
            spell.append((when, cm, code))
    if not spell or spell[0][0] - dt.timedelta(hours=1) > now + dt.timedelta(hours=AHEAD):
        return None
    cm = sum(r[1] for r in spell)
    ice = sum(r[2] in ICY for r in spell)
    sure = len(spell) > 1 and max(chance.get(r[0]) or 0 for r in spell) >= LIKELY
    if not ice and cm < ENOUGH and not sure:
        return None
    at = spell[0][0] - dt.timedelta(hours=1)
    under_way = at <= now
    if under_way and cm < 2 * ENOUGH:     # nearly done
        return None
    return {"word": "SNOW" if cm >= ENOUGH or not ice else "ICE", "at": None if under_way else at, "cm": cm}


def inches(cm):
    """"1-2 INCHES". A forecast isn't surer than that."""
    much = cm / 2.54
    if much < .75:
        return "UNDER AN INCH"
    if much < 1.4:
        return "ABOUT AN INCH"
    low, high = max(1, int(much * .8)), math.ceil(much * 1.2)
    return "%d-%d INCHES" % (low, high)


def clock(at):
    return "%d %s" % (at.hour % 12 or 12, "AM" if at.hour < 12 else "PM")


def ahead_lines(got):
    ice = got["word"] == "ICE"
    top = "%s AT %s" % (got["word"], clock(got["at"])) if got["at"] else "MORE " + got["word"]
    return top, "SLICK ROADS" if ice else inches(got["cm"])


def ahead_parts(got, color, plain):
    if not got:
        return []
    top, low = ahead_lines(got)
    columns = signsky.small("SNOW") + signlink.blank(4) + signlink.ink(signlink.two_lines(top, low), signlink.rgb_of(color))
    return signlink.Picture([(color, top + "    "), (plain, low + "    ")], signlink.centered(columns))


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
