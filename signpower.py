"""
signpower.py — how likely the weather is to knock the power out.

An estimate, not a forecast from the power company. It goes by what brings
lines down: gusts, ice, heavy wet snow, and whether the National Weather
Service mentions outages in its own alerts.

The gust levels follow PowerOutage.com's study of the March 13, 2026 windstorm:
few customers lost power below 50 mph, more from 50 to 60, and past 60 it
climbed steeply. Trees come down sooner in soaked ground, so that counts too.
"""

import datetime as dt
import re

import signhome
import signlink
import signrain

ELEVATED, HIGH = 1, 2
GUSTS = (45, 58)                      # mph, for each level
SOAKED, SOONER = 25, 5                # mm of rain in a day; mph sooner after it
ICE = (3, 9)                          # mm of freezing rain; about 1/10 and 1/3 inch
SNOW = (12, 25)                       # cm of snow falling at 30 degrees or more
WET_SNOW = 30
AHEAD = 36                            # hours of notice
JOIN = 6                              # hours apart and still the same weather
HOUR = dt.timedelta(hours=1)
SURE = {"ICE STORM WARNING", "HURRICANE WARNING", "EXTREME WIND WARNING"}


def mentions(text):
    """The level a Weather Service alert's own words come to, 0 for none."""
    level = 0
    for s in re.split(r"(?<=[.!])\s+|\n\s*\n", " ".join(str(text or "").split())):
        s = s.lower()
        if not re.search(r"(power|electrical) (outages?|failures?)|loss of power", s) or \
                re.search(r"\b(not expected|unlikely|no (widespread )?power)", s):
            continue
        many = re.search(r"widespread|numerous|extensive|extended|prolonged|long.duration|significant", s)
        level = max(level, HIGH if many else ELEVATED)
    return level


def _spells(hours):
    """[(when, level)] -> [(level, start, end)], joining what's close together.
    Each reading covers the hour before it."""
    out = []
    for at, level in hours:
        if level:
            if out and at - HOUR - out[-1][2] <= HOUR * JOIN:
                out[-1] = (max(level, out[-1][0]), out[-1][1], at)
            else:
                out.append((level, at - HOUR, at))
    return out


def _level(value, steps):
    return sum(value >= s for s in steps)


def _piled(rows, wanted, steps):
    """A spell for ice or snow, which count by how much builds up."""
    rows = [(at, much) for at, much, ok in rows if ok and much > 0]
    spells, out = _spells([(at, 1) for at, _ in rows]), []
    for _, start, end in spells:
        level = _level(sum(m for at, m in rows if start < at <= end), steps)
        if level:
            out.append((level, start, end, wanted))
    return out


def risk(doc, alerts, now):
    """{"level", "start", "end", "why", "gust"} for the next bad spell, or None.
    doc is Open-Meteo's hourly forecast; alerts is alerts.json."""
    tz = now.tzinfo
    rows = [(r[0].replace(tzinfo=tz),) + r[1:] for r in signrain._rows(
        doc, "hourly", "wind_gusts_10m", "precipitation", "snowfall", "temperature_2m", "weather_code")]
    live = [a for a in (alerts or {}).get("alerts") or []] if now.timestamp() - (
        (alerts or {}).get("ts") or 0) < 6 * 3600 else []
    flood = any("FLOOD" in str(a.get("event")).upper() for a in live)

    def soaked(at):
        return flood or sum(r[2] for r in rows if at - HOUR * 24 < r[0] <= at and r[4] > 32) >= SOAKED
    found = [(level, start, end, "wind") for level, start, end in _spells(
        [(r[0], _level(r[1] + (SOONER if r[1] >= GUSTS[0] - SOONER and soaked(r[0]) else 0), GUSTS))
         for r in rows if r[0] > now])]
    found += _piled([(r[0], r[2], r[5] in (56, 57, 66, 67)) for r in rows], "ice", ICE)
    found += _piled([(r[0], r[3], r[4] >= WET_SNOW) for r in rows], "snow", SNOW)
    for a in live:
        level = HIGH if str(a.get("event")).upper() in SURE else a.get("power") or 0
        try:
            start = dt.datetime.fromisoformat(a.get("onset") or now.isoformat()).astimezone(tz)
            end = dt.datetime.fromisoformat(a["ends"]).astimezone(tz)
        except (KeyError, TypeError, ValueError):
            continue
        if level:
            found.append((min(HIGH, int(level)), start, end, "nws"))
    found = sorted((f for f in found if f[2] > now and f[1] < now + HOUR * AHEAD), key=lambda f: f[1])
    if not found:
        return None
    level, start, end, why = found[0][0], found[0][1], found[0][2], {found[0][3]}
    for lv, a, b, w in found[1:]:
        if a - end <= HOUR * JOIN:
            level, end = max(level, lv), max(end, b)
            why.add(w)
    gust = max([r[1] for r in rows if start < r[0] <= end + HOUR] or [0])
    return {"level": level, "start": start.isoformat(), "end": end.isoformat(),
            "why": [w for w in ("wind", "ice", "snow", "nws") if w in why], "gust": round(gust)}


def read(saved, now):
    """What was saved, with real times, or None once it's over."""
    try:
        start, end = (dt.datetime.fromisoformat(saved[k]).astimezone(now.tzinfo) for k in ("start", "end"))
        if end <= now or saved["level"] not in (ELEVATED, HIGH):
            return None
        return {**saved, "start": start, "end": end}
    except (KeyError, TypeError, ValueError):
        return None


def _clock(t):
    return t.strftime("%-I%p").upper()


def when(found, now, room=13):
    """"THU 1AM-7PM", or "UNTIL 7PM" once it's here."""
    start, end = found["start"], found["end"]
    day = "" if start.date() == now.date() else start.strftime("%a ").upper()
    if start <= now:
        last = "" if end.date() == now.date() else end.strftime("%a ").upper()
        return "UNTIL " + last + _clock(end)
    if end - start < dt.timedelta(hours=20):
        both = "%s%s-%s" % (day or ("TODAY " if room > 16 else ""), _clock(start), _clock(end))
        if len(both) <= room:
            return both
    return "FROM " + day + _clock(start)


def reasons(found):
    """Why, in words for the page."""
    out = []
    if found.get("gust", 0) >= GUSTS[0] - SOONER:
        out.append("gusts to %d mph" % found["gust"])
    if "ice" in found["why"]:
        out.append("freezing rain")
    if "snow" in found["why"]:
        out.append("heavy, wet snow")
    if "nws" in found["why"]:
        out.append("the Weather Service mentions outages")
    text = ", ".join(out) or "the forecast"
    return text[0].upper() + text[1:] + "."


BOLT = """
.......yy
......yy.
.....yy..
....yyy..
...yyy...
..yyy....
.yyyyyyy.
yyyyyyy..
...yyy...
..yyy....
..yy.....
.yy......
.y.......
y........""".strip("\n").split("\n")


def parts(found, now, ink):
    if not found:
        return []
    high = found["level"] == HIGH
    color = ink("power.text", "red" if high else "yellow")
    words, times = "HIGH OUTAGE RISK" if high else "OUTAGE RISK", when(found, now)
    icon = [] if high else signlink.ink(
        ["0" * 9] + [r.replace(".", "0").replace("y", "1") for r in BOLT] + ["0" * 9], signlink.rgb_of("yellow"))
    return signlink.Picture([(color, words + "    "), ("white", times + "    ")],
                            signhome.beside(icon, (words, times), (color, "white")))


def screen(b, found, now):
    """The Pixoo's version: how bad, when, and what to do about it."""
    img, d = b.canvas()
    if not found:
        b.draw_bar(d, b.GREEN, "POWER", b.LOAM)
        b.draw_centered(d, "OUTAGE RISK", 28, b.SLATE, 1)
        b.draw_centered(d, "LOW", 38, b.GREEN, 2)
        return img
    high = found["level"] == HIGH
    b.draw_bar(d, b.RED if high else b.YELLOW, "POWER", b.DUST if high else b.LOAM)
    for y, row in enumerate(BOLT):
        for x, dot in enumerate(row):
            if dot == "y":
                d.rectangle([3 + x, 20 + y, 3 + x, 20 + y], fill=b.RED if high else b.YELLOW)
    b.draw_text(d, "OUTAGE", 16, 20, b.DUST, 1)
    b.draw_text(d, "RISK", 16, 28, b.DUST, 1)
    word = "HIGH" if high else "RAISED"
    b.draw_text(d, word, 62 - b.text_width(word, 1), 28, b.RED if high else b.YELLOW, 1)
    b.draw_centered(d, when(found, now), 39, b.DUST, 1)
    if found.get("gust", 0) >= GUSTS[0] - SOONER:
        b.draw_centered(d, "GUSTS %d MPH" % found["gust"], 47, b.SLATE, 1)
    else:
        b.draw_centered(d, "ICE" if "ice" in found["why"] else "WET SNOW" if "snow" in found["why"]
                        else "NWS ALERT", 47, b.SLATE, 1)
    b.draw_centered(d, "CHARGE UP", 56, b.SODIUM, 1)
    return img
