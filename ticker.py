"""
ticker.py — clock and info ticker on the Bluetooth LED sign.

    python3 ticker.py --print     # everything it would show, no sign needed
    python3 ticker.py --once      # put the clock up
    python3 ticker.py --tour      # clock, then every card for 30 seconds
    python3 ticker.py --loop      # what ticker.service runs

The clock, with the weather outside, is on most of the time. Every few minutes
one card takes its place. Which cards, for how long and how bright are set on the control panel's /sign page. A new outage, weather alert or
stream shows right away. At night it's the clock, plus whatever is playing,
unless something breaks.

Most of it comes from the state.json board.py already writes, so the sign
can't disagree with the Pixoo or the wall. The seven-day forecast and the
stocks are fetched here.

Messages and countdowns come from the control panel's /sign page, by way of
sign.json. A message goes up within ten seconds and stays as long as asked.
"""

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import threading
import time

import backon
import guestphotos
import jellyfin
import movies
import needed
import safefile
import signair
import signbattery
import signholiday
import signhome
import signlink
import signpage
import signpages
import signpower
import signrain
import signsky
import signsplit
import signstocks
import signtimer
import signweather
import skywatch
import sundown
import together
import updates
from sundown import is_dark
from config import (DATA_DIR, JELLYFIN_KEY, JELLYFIN_URL, JELLYFIN_USER, LAT, LON, NIGHT_END, NIGHT_START, SIGN_ADDR,
                    SIGN_BRIGHTNESS, SIGN_CARD_EVERY, SIGN_DOTS_A_SECOND, SIGN_NIGHT_BRIGHTNESS,
                    SIGN_SPEED, STOCKS_KEY)

FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,"
    "precipitation_probability_max"
    "&minutely_15=precipitation,weather_code&forecast_minutely_15=12"
    "&hourly=temperature_2m,cloud_cover,snowfall,weather_code,precipitation_probability&forecast_hours=27"
    "&temperature_unit=fahrenheit&timezone=auto&forecast_days=7"
)
# What could bring power lines down, and the last day's rain. On its own, so a
# problem with it can't cost the sign its forecast.
OUTLOOK_URL = (
    "https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}"
    "&hourly=wind_gusts_10m,precipitation,snowfall,temperature_2m,weather_code"
    "&past_hours=24&forecast_hours=60"
    "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
)

TICK = 10                             # seconds between looks
SUNSET_FOR = 60                       # seconds of golden hour. It's a short one
SNAP_FOR = 180                        # how long a guest's photo is just in
URGENT = ("warning", "outage", "battery", "air", "power", "pi", "sunset", "snap", "sky", "snow", "chore", "soon", "watch", "holiday", "playing", "new",
          "update")                   # worst first, and what's only there for a moment before what can wait
BACK_FOR = 120                        # seconds to say something is back up
DAYTIME = ("soon", "chore", "pi", "holiday", "power", "new", "air", "snap", "update")       # these can wait for morning
# The alerts. While one lasts it breaks through again after this many minutes,
# whatever else is going on, and stays up for HOLD seconds each time.
AGAIN = {"warning": 2, **dict.fromkeys(("soon", "watch", "power", "snow", "outage"), 5), **dict.fromkeys(("freeze", "air", "pi", "battery"), 15)}
AGAIN_AT_NIGHT = {"warning": 10}
HOLD = {k: 600 if k == "warning" else 300 for k in AGAIN}
NEWS_LEAST = 30                       # seconds a new outage or stream holds, at least
DIM = 5                               # % brightness and under: small red letters
SEND_TIME = 3                         # seconds before the sign starts showing it
SCROLL_TEST = [("white", "SCROLL TEST 1 2 3 4 5")]
RETRY = 30                            # after the sign couldn't be reached
FORECAST_EVERY, FORECAST_OLD = 900, 6 * 3600
EVENING = 19                          # today's high is old news after this
STATE_OLD = 2700                      # state.json not updated: board is stuck
ALERTS_OLD = 3600
FETCH_LATE, FETCH_AGAIN = 1200, 600   # seconds: cron's is every 900

GAP = " " * 4                         # between sections of a scrolling card


# What the usual colors mean. Everything on the sign goes by these.
#   white   the words themselves
#   red     something's wrong; also a stock that fell
#   orange  needs a look; also hot
#   yellow  for you to do or watch out for: reminders, timers, watches
#   green   good; also mild
#   COLD    cold, and rain. ICY is freezing and below
#   PINK    counting down to something
#   TEAL    the house's own business: Pi-hole
#   VIOLET  who or what it's from: a message's sender, a film with no poster
ICY, COLD, HOT = "#50e6ff", "#008cff", "#ff6e00"
PINK, TEAL, VIOLET = "#ff50c8", "#00e6b4", "#b478ff"

# Every color that can be picked: name on the settings page, and the usual one.
# None means it follows the news: temperature, or how serious an alert is.
SLOTS = {
    "clock.time": ("Time", "white"), "clock.temp": ("Temperature", None),
    "now.temp": ("Temperature", None), "now.text": ("Feels like, wind", "white"),
    "weather.day": ("Days", "white"), "weather.high": ("Highs", HOT),
    "weather.low": ("Lows", COLD),
    "soon.text": ("Minutes", None), "snow.text": ("Words", None), "freeze.text": ("Low", ICY),
    "warning.text": ("Alert", None), "watch.text": ("Words", "yellow"),
    "playing.label": ("Label", None), "playing.title": ("Title", None),
    "playing.sub": ("Episode or year", None),
    "paused.label": ("Intermission", None), "paused.left": ("Time left", "white"),
    "new.label": ("Label", VIOLET), "new.title": ("Titles", "white"),
    "sky.label": ("What", None), "sky.text": ("When, or where", "white"), "air.text": ("Number", None),
    "snap.label": ("Words", "white"), "snap.name": ("Name", VIOLET),
    "update.label": ("Label", "yellow"), "update.name": ("Name", "white"),
    "stocks.label": ("Label", "white"), "stocks.up": ("Up", "green"),
    "stocks.down": ("Down", "red"),
    "countdown.days": ("Number", PINK), "countdown.name": ("Name", "white"),
    "outage.text": ("Outage", "red"),
    "pihole.label": ("Label", TEAL), "pihole.text": ("Number", "white"),
    "bathroom.label": ("Label", TEAL), "bathroom.text": ("Numbers", "white"),
    "chore.text": ("Words", "yellow"), "power.text": ("Words", None), "battery.text": ("Words", None), "pi.text": ("Words", "orange"),
}


class Ink:
    """ink("clock.time") -> the color picked for it, or its usual one."""

    def __init__(self, picked=None):
        self.picked = {k: v for k, v in (picked or {}).items()
                       if k in SLOTS and re.fullmatch(r"#[0-9a-f]{6}", str(v)) and v != "#000000"}

    def __call__(self, slot, usual=None):
        return self.picked.get(slot) or usual or SLOTS[slot][1]


INK = Ink()


def _when(s):
    try:
        t = dt.datetime.fromisoformat(str(s))
        return t if t.tzinfo else t.astimezone()
    except ValueError:
        return None


def is_night(now, conf=None):
    """By the hours picked for the sign, or without conf the board's own."""
    conf = conf or {"from": "%02d:00" % (NIGHT_START % 24), "to": "%02d:00" % (NIGHT_END % 24)}
    at, start, end = now.strftime("%H:%M"), conf["from"], conf["to"]
    if start <= end:                      # the same time twice means no night
        return start <= at < end
    return at >= start or at < end


# ---------------------------------------------------------------- cards
#
# Each returns parts, [(color, text), ...], or [] when it has nothing to say.

def clock_parts(temp, now, word=None, ink=INK, colors=None):
    """Time on the left, temperature on the right, and the sky between them if
    there's room."""
    t = "%d:%02d %s" % (now.hour % 12 or 12, now.minute, now.strftime("%p"))
    if colors:                            # each letter takes the next color every minute
        turn = now.minute % len(colors)
        colors = colors[turn:] + colors[:turn]
    if temp is None:
        return signholiday.paint(t, colors) if colors else [(ink("clock.time"), t)]
    parts = [(ink("clock.time"), t), (ink("clock.temp", warmth(temp)), "%d\u00b0" % temp)]
    if word:
        left, right = (signlink.typeset([p]) for p in parts)
        if colors:
            left = signlink.typeset(signholiday.paint(t, colors))
        # It holds still, since every load puts the sign out for a moment, but
        # each minute brings its next picture.
        # One color, so the whole clock can go as letters, which load at once.
        icon = signsky.plain(word, is_dark(now), now.minute % 4)
        room = signlink.WIDTH - len(left) - len(right) - len(icon) - 3
        if room >= 3:
            return signlink.Picture(parts, left + signlink.blank(room) + icon
                                    + signlink.blank(3) + right)
    return parts


def sky(code):
    if code >= 95:
        return "yellow", "STORMS", True
    if code in (71, 73, 75, 77, 85, 86):
        return "white", "SNOW", True
    if code in (56, 57, 66, 67):
        return ICY, "ICE", True
    if 51 <= code <= 82:
        return COLD, "RAIN", True
    if code in (45, 48):
        return "white", "FOG", False
    if code == 3:
        return "white", "CLOUDY", False
    return ("yellow", "PARTLY SUNNY", False) if code == 2 else ("yellow", "SUNNY", False)


def warmth(temp):
    return ICY if temp <= 32 else COLD if temp < 50 else "green" if temp < 80 else HOT


def now_parts(wx, now, ink=INK):
    """Conditions right now, from the board's own weather. Today's high and low
    take over halfway through its time (see second_half)."""
    if not wx or None in (wx.get("temp"), wx.get("code")):
        return []
    temp, feels = wx["temp"], wx.get("feels", wx["temp"])
    wind = signsky.breeze(wx.get("wind") or 0, wx.get("wind_dir"))
    color, word, _ = sky(wx["code"])
    night = is_dark(now)
    label = {"SUNNY": "CLEAR", "PARTLY SUNNY": "PARTLY CLOUDY"}.get(word, word) if night else word
    parts = [(color, "NOW %d %s FEELS %d WIND %s%s" % (temp, label, feels, wind, GAP))]
    heat = ink("now.temp", warmth(temp))
    out = signsky.now_picture(parts, word, night, temp, heat, feels, wind, ink("now.text"))
    high, low = wx.get("high"), wx.get("low")
    if None not in (high, low) and now.hour < EVENING:
        out.then = signsky.today_picture(
            [(color, "NOW %d %s TODAY HIGH %d LOW %d%s" % (temp, label, high, low, GAP))], word, night, temp, heat,
            high, low, [signlink.rgb_of(ink("weather." + k)) for k in ("high", "low")])
    return out


def second_half(pick, conf, ts):
    """What a card with two sides shows by now. pick is Director.pick's."""
    key, parts, still = pick
    other = getattr(parts, "then", None)
    if other is None or key[0] not in ("card", "show") or ts - key[2] < conf["secs"][base(key[1])] / 2 - 1:
        return pick
    return key + ("then",), other, still


def forecast_parts(doc, now, ink=INK):
    """Two still pictures of three days each, from tomorrow. Today is on the
    card for the weather now."""
    day = (doc or {}).get("daily") or {}
    start = (now + dt.timedelta(days=1)).strftime("%Y-%m-%d")
    words, drawn = [], []
    for date, code, hi, lo, pct in zip(*(day.get(k) or [] for k in (
            "time", "weather_code", "temperature_2m_max", "temperature_2m_min",
            "precipitation_probability_max"))):
        if date < start or None in (code, hi, lo):
            continue
        color, word, wet = sky(code)
        name = dt.date.fromisoformat(date).strftime("%a").upper()
        hi, lo = round(hi), round(lo)
        drawn.append((name, word, hi, lo))
        words.append((color, "%s %d/%d %s%s" % (
            name, hi, lo, word + (" %d%%" % pct if wet and pct else ""), GAP)))
    colors = [signlink.rgb_of(ink("weather." + k)) for k in ("day", "high", "low")]
    out = [signlink.Picture(words[i:i + 3], *(
        signweather.draw(drawn[i:i + 3], colors),
        [signweather.draw(drawn[i:i + 3], colors, f) for f in range(4)])) for i in (0, 3)]
    if drawn:                             # for when it shares the sign
        out[0].days = lambda n, f=None: [signweather._day(*d, colors, f) for d in drawn[:n]]
    return out



def countdown_parts(name, date, now, ink=INK):
    """A big number beside "DAYS TO / CHRISTMAS", or scrolling if it's long."""
    days = (dt.date.fromisoformat(date) - now.date()).days
    name = str(name).strip().upper()
    if days < 0 or not name:
        return []
    if days == 0:
        return [(ink("countdown.days"), name), (ink("countdown.name"), " IS TODAY!" + GAP)]
    unit = "DAY TO" if days == 1 else "DAYS TO"
    parts = [(ink("countdown.days"), "%d " % days), (ink("countdown.name"), "%s %s%s" % (unit, name, GAP))]
    small = signlink.two_lines(unit, name)
    if small:
        columns = (signlink.typeset([(ink("countdown.days"), str(days))]) + signlink.blank(5)
                   + signlink.ink(small, signlink.rgb_of(ink("countdown.name"))))
        if len(columns) <= signlink.WIDTH:
            return signlink.Picture(parts, signlink.centered(columns))
    return parts


def countdown_cards(sign, now, ink=INK):
    """The two nearest dates set on the control panel."""
    out = []
    for c in sorted((sign or {}).get("countdowns") or [], key=lambda c: c["date"]):
        parts = countdown_parts(c["name"], c["date"], now, ink)
        if parts:
            out.append(("countdown %d" % (len(out) + 1), parts, None))
    return out[:2]


def playing_parts(jf, ink=INK):
    jf = jf or {}
    if not jf.get("playing") or jf.get("paused"):
        return []
    art = {"label": VIOLET, "title": "white", "sub": "white", **(jf.get("inks") or {})}      # the poster's, if it has one
    parts = [(ink("playing.label", art["label"]), "NOW PLAYING    "),
             (ink("playing.title", art["title"]), str(jf["title"]).upper()[:60] + GAP)]
    if jf.get("sub"):
        parts.append((ink("playing.sub", art["sub"]), str(jf["sub"]).upper()[:30] + GAP))
    if jf.get("streams", 1) > 1:
        parts.append(("white", "+%d MORE    " % (jf["streams"] - 1)))
    return parts


class Statement(str):
    """An alert known by its headline, such as BLACK ICE THIS MORNING. "Special
    weather statement" doesn't say what to look out for."""


class Told(list):
    """A card's parts, with .words for the Pixoo to lay out its own way."""


def statement_parts(name, ends, now, color):
    """The headline and when it's over: still if it fits, or scrolling."""
    when = ["UNTIL " + t for t in _hour(ends, now)] if ends else []
    if when and when[0][6:] in name:                          # it says so itself
        when = []
    text = name + (" " + when[0] if when else "")
    parts = Told([(color, text + GAP)])
    words = text.split()
    for i in range(1, len(words)):
        top, bottom = " ".join(words[:i]), " ".join(words[i:])
        rows = signlink.two_lines(top.center(len(bottom)), bottom.center(len(top)))
        columns = signlink.ink(rows, signlink.rgb_of(color)) if rows else []
        if 0 < len(columns) <= signlink.WIDTH and len(top) >= len(bottom) - 6:
            parts = signlink.Picture(list(parts), signlink.centered(columns))
            break
    parts.words = {"about": str(name), "when": when[0] if when else ""}
    return parts


def _alerts(doc, now):
    """[(name, when it begins, when it ends)], worst first, no repeats. A
    statement goes by what it's about, if that's known: see Statement."""
    if now.timestamp() - ((doc or {}).get("ts") or 0) > ALERTS_OLD:
        return []
    out = {}
    for a in doc.get("alerts") or []:
        ends = _when(a.get("ends"))
        if not (ends and ends < now):
            name, about = a["event"].upper(), signpage.tidy(str(a.get("about") or ""), 200)
            if about and name.endswith("STATEMENT"):
                name = Statement(about)
            out.setdefault(name, (_when(a.get("onset")), ends))
    return [(name, *times) for name, times in out.items()]


def _minor(name):
    """Worth knowing, not worth interrupting for. Warnings and anything
    unfamiliar are the big ones, and so is a tornado watch."""
    return isinstance(name, Statement) or name.split()[-1] in ("WATCH", "ADVISORY", "STATEMENT", "OUTLOOK") and \
        "TORNADO" not in name or name == "AIR QUALITY ALERT"


def warning_parts(doc, now, ink=INK):
    return [(ink("warning.text", "red" if "WARNING" in n else "orange"),
             n + (" FROM " + _hour(starts, now)[0] if starts and starts > now else "") + GAP)
            for n, starts, _ in _alerts(doc, now) if not _minor(n)][:3]


def _hour(t, now):
    """Ways to say when, longest first: "6 PM" today, "WED 6PM" after that."""
    t = t.astimezone(now.tzinfo)
    return [t.strftime(f).upper() for f in (
        ("%-I %p", "%-I%p") if t.date() == now.date() else ("%a %-I%p", "%a"))]


def watch_parts(name, ends, now, ink=INK, starts=None):
    """"WINTER STORM" over "WATCH TO WED 6PM", small and standing still. Before
    it begins, "WATCH WED 1AM" instead."""
    if isinstance(name, Statement):
        return statement_parts(name, ends, now, ink("watch.text"))
    what, kind = name.replace("THUNDERSTORM", "T-STORM").rsplit(" ", 1)
    times = [""]
    if starts and starts > now:
        times = [" " + t for t in _hour(starts, now)] + times
    elif ends:
        times = [" TO " + t for t in _hour(ends, now)] + times
    color = ink("watch.text")
    parts = [(color, "%s %s%s%s" % (what, kind, times[0], GAP))]
    for bottom in (kind + t for t in times):
        rows = signlink.two_lines(what.center(len(bottom)), bottom.center(len(what)))
        columns = signlink.ink(rows, signlink.rgb_of(color)) if rows else []
        if 0 < len(columns) <= signlink.WIDTH:
            return signlink.Picture(parts, signlink.centered(columns))
    return parts


def watch_cards(doc, now, ink=INK):
    got = [a for a in _alerts(doc, now) if _minor(a[0])][:3]
    return [("watch %d" % (i + 1), watch_parts(n, ends, now, ink, starts), str(n))
            for i, (n, starts, ends) in enumerate(got)]


def soon_parts(forecast, now, ink=INK):
    got = signrain.coming(forecast, now, sky)
    if not got:
        return []
    usual = {"SNOW": "white", "ICE": ICY, "STORMS": "yellow"}.get(got[0], COLD)
    return signrain.soon_parts(*got, ink("soon.text", usual))


SNOW_EXAMPLE = {"word": "SNOW", "at": dt.datetime(2026, 12, 30, 1), "cm": 4}


def snow_parts(forecast, now, ink=INK):
    """(what it says, what makes it news). Not once it's an hour off: "soon" has it then."""
    got = None if signrain.coming(forecast, now, sky) else signrain.ahead(forecast, now)
    if not got:
        return [], None
    color = ink("snow.text", ICY if got["word"] == "ICE" else "white")
    return signrain.ahead_parts(got, color, color), got["word"]


def sunset_parts():
    """A minute of amber giving way to indigo, in eight steps."""
    stops = [signlink.rgb_of(c) for c in ("#ffc040", "#ff7a18", "#e0305a", "#7a28a0", "#281478")]

    def at(x):
        x = max(0, min(len(stops) - 1.001, x))
        a, b, t = stops[int(x)], stops[int(x) + 1], x % 1
        return tuple(round(p + (q - p) * t) for p, q in zip(a, b))
    # The dark comes up from the right, and the last of the light goes on the left.
    frames = [[[at(col / 95 * 1.6 + f * .4 - (15 - y) / 15 * .35 + .2) for y in range(16)] for col in range(signlink.WIDTH)] for f in range(8)]
    return signlink.Picture([("#ff7a18", "SUNSET    ")], frames[0], frames, SUNSET_FOR * 1000 // 8, always=True)


def freeze_parts(forecast, now, ink=INK):
    low = signrain.freezing(forecast, now)
    return [] if low is None else signrain.freeze_parts(low, ink("freeze.text"))


def bathroom_parts(br, ink=INK):
    """BATHROOMREPORT 72 PEOPLE +18%  45 GOOGLE CLICKS"""
    if (br or {}).get("people") is None or br.get("stale"):
        return []
    out = [(ink("bathroom.label"), "BATHROOMREPORT "), (ink("bathroom.text"), "%d PEOPLE " % br["people"])]
    if br.get("pct") is not None:
        out.append(("green" if br["pct"] >= 0 else "red", "%+d%% " % br["pct"]))
    if br.get("record"):
        out.append(("yellow", "BEST DAY YET "))
    if br.get("clicks") is not None:
        out.append((ink("bathroom.text"), "  %d GOOGLE CLICKS" % br["clicks"]))
    out[-1] = (out[-1][0], out[-1][1].rstrip() + "    ")
    return out


def pihole_parts(ph, ink=INK):
    if not (ph or {}).get("total"):
        return []
    if not ph.get("enabled", True):
        return [("red", "PI-HOLE IS PAUSED    ")]
    return [(ink("pihole.label"), "PI-HOLE "), (ink("pihole.text"), "%d%% BLOCKED TODAY    " % round(ph.get("pct") or 0))]


# key, name on the settings page, on unless told otherwise
CARDS = [
    ("now", "Weather now", True),
    ("weather", "3-day forecast", True),
    ("weather 2", "The 3 days after that", False),
    ("soon", "Rain or snow soon", True),
    ("snow", "Snow or ice later", True),
    ("freeze", "Freeze tonight", True),
    ("warning", "Weather warnings", True),
    ("watch", "Watches and advisories", True),
    ("air", "Air quality", True),
    ("sky", "Look up tonight", True),
    ("sunset", "Golden hour", True),
    ("power", "Power outage risk", True),
    ("battery", "Backup battery and Starlink", True),
    ("playing", "Now playing on Jellyfin", True),
    ("paused", "Intermission", True),
    ("new", "New movies", True),
    ("stocks", "Biggest stock movers", True),
    ("countdown", "Countdowns", True),
    ("outage", "Outages at home", True),
    ("pihole", "Pi-hole", False),
    ("bathroom", "BathroomReport yesterday", True),
    ("chore", "Reminders", True),
    ("pi", "Pi needs attention", True),
    ("holiday", "Holiday greeting", True),
    ("snap", "Guest photo arrives", True),
    ("update", "Updates available", True),
]


def least(parts, conf, still=False):
    """Seconds it takes to go by the wanted number of times, scrolling or in
    pages, plus a little for the sign to receive it. Rounded up to the tens the
    loop wakes on. 0 for what stands still."""
    once = getattr(parts, "seconds", 0) or signlink.travel(parts, still) / conf["pps"]
    return math.ceil((once * conf["scrolls"] + SEND_TIME) / TICK) * TICK if once else 0


def is_alert(name, news):
    """Whether a card is one, rather than saying all's well."""
    return any(base(k) in AGAIN for k in name.split("+")) and news != () and not (
        name == "outage" and news and news[0] is True)


def kinds_of(name, news):
    """{(kind, news)} for each alert on a card, two if it's shared."""
    each = news if "+" in name and isinstance(news, tuple) else [news] * 2
    return {(base(k), n) for k, n in zip(name.split("+"), each) if base(k) in AGAIN}


def urgency(name):
    return min(URGENT.index(k) if k in URGENT else len(URGENT) for k in map(base, name.split("+")))


def together_now(up):
    """[(names, parts)]: every alert in one scroll, or more if they won't fit.
    One by itself keeps its picture."""
    def joined(cards):
        if len(cards) == 1:
            return cards[0][1]
        parts = [(color, text) for _, parts, _ in cards for color, text in [*parts[:-1], (parts[-1][0], parts[-1][1].rstrip() + GAP)]]
        return dim(parts) if isinstance(cards[0][1], signlink.Dim) else parts
    runs = []
    for card in up:
        if runs and len(signlink.compose(joined(runs[-1] + [card]))) <= signlink.MAX_SHAPES:
            runs[-1].append(card)
        else:
            runs.append([card])
    return [("+".join(name for name, _, _ in cards), joined(cards)) for cards in runs]


def base(name):
    """"countdown 2" -> "countdown" and "weather+watch 1" -> "weather", but "weather 2" is a card of its own."""
    name = name.split("+")[0]             # two sharing go by the first
    return next((k for k in ("countdown", "watch", "chore") if name.startswith(k)), name)


def settings(sign):
    """What the settings page saved, with anything missing or odd made sane."""
    s = (sign or {}).get("settings") or {}

    def number(key, default, low, high):
        v = s.get(key, default)
        return max(low, min(high, int(v))) if isinstance(v, (int, float)) else default
    chosen = s.get("cards") or {}
    back = backon.saved(s.get("back"), [k for k, _, _ in CARDS])
    pages = s.get("pages") if isinstance(s.get("pages"), dict) else {}
    share = s.get("split") if isinstance(s.get("split"), dict) else {}
    secs = s.get("secs") if isinstance(s.get("secs"), dict) else {}

    def seconds(key):
        v = secs.get(key, 60)
        return max(10, min(300, int(v))) if isinstance(v, (int, float)) else 60
    def hour(key, default):
        v = s.get(key)
        ok = isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v)
        return v if ok else "%02d:00" % (default % 24)
    pps = s.get("pps")
    pps = max(4, min(200, float(pps))) if isinstance(pps, (int, float)) else SIGN_DOTS_A_SECOND
    # Older settings had "a card every N minutes", each lasting one of them.
    wait = (number("every", SIGN_CARD_EVERY, 2, 15) - 1) * 60
    return {"day": number("day", SIGN_BRIGHTNESS, 0, 100),
            "night": number("night", SIGN_NIGHT_BRIGHTNESS, 0, 100),
            "pixoo_day": number("pixoo_day", None, 0, 100), "pixoo_night": number("pixoo_night", None, 0, 100),
            "from": hour("from", NIGHT_START), "to": hour("to", NIGHT_END),
            "clock": number("clock", wait, 10, 900),
            "secs": {**{k: seconds(k) for k, _, _ in CARDS}, "stale": 60, "test": 180, "clock": 60,
                     "roulette": movies.PICKS * movies.EACH * movies.ROUNDS},
            "hold": {k: max(60, min(900, int(v))) if isinstance(v := (s.get("hold") if isinstance(s.get("hold"), dict) else {}).get(k), (int, float)) else usual
                     for k, usual in HOLD.items()},
            "pps": pps, "scrolls": number("scrolls", 2, 1, 4),
            "guests": bool(s.get("guests", True)), "lamp": bool(s.get("lamp", True)),
            "msg_for": number("msg_for", 120, 10, 300), "msg_gap": number("msg_gap", 60, 10, 1800),
            "animate": bool(s.get("animate", False)),
            "pixoo": s["pixoo"] if s.get("pixoo") in dict(together.MODES) else "photos",
            "always": needed.saved(s.get("always"), needed.CARDS),
            "pages": {k: bool(pages.get(k, False)) for k in signpages.CAN},
            "split": {k: bool(share.get(k, on)) for k, on in signsplit.CAN.items()},
            "cards": {k: backon.is_on(chosen.get(k, on), back.get(k), time.time()) for k, _, on in CARDS}, "back": back,
            "holidays": signholiday.choices(s.get("holidays")),
            "festive": {k: bool((s.get("festive") if isinstance(s.get("festive"), dict) else {}).get(k, True)) for k in ("sign", "pixoo")},
            "sign_days": signholiday.shown(s, "sign"),
            "pixoo_days": signholiday.shown(s, "pixoo"),
            "order": together.in_order(s.get("order"), [k for k, _, _ in CARDS]),
            "match": {k: together.match(s.get("match"), k) for k in [*(k for k, _, _ in CARDS), "message", "roulette"]},
            "colors": Ink(s.get("colors") if isinstance(s.get("colors"), dict) else None).picked}


def weather_now(state):
    """The weather, unless it's what was kept from before its source went quiet."""
    wx = (state or {}).get("weather") or {}
    return {} if wx.get("status") in ("STALE", "OFFLINE", "UNKNOWN") else wx


def all_cards(state, forecast, alerts, now, sign=None, stocks=None, home=None):
    """[(key, parts, news)] for everything with something to say, wanted or not.
    news identifies something worth interrupting for, or is None."""
    conf = settings(sign)
    ink = Ink(conf["colors"])
    state = state or {}
    stamp = _when(state.get("generated"))
    fresh = bool(stamp and (now - stamp).total_seconds() < STATE_OLD)
    if not fresh:                         # Jellyfin is asked directly, so it stays
        state = {"jellyfin": state.get("jellyfin")}
    state = {**state, "weather": weather_now(state)}
    down = sorted((state.get("services") or {}).get("down") or [])
    warn = warning_parts(alerts, now, ink)
    week = forecast_parts(forecast, now, ink)
    home = home or {}
    danger = signpower.read(home.get("power"), now)
    ill = signhome.troubles(state.get("sysnet"))
    back = [] if down else (state.get("services") or {}).get("back") or []
    out = [
        ("outage", [(ink("outage.text"), "DOWN: %s    " % ", ".join(down[:4]))] if down else
         [("green", "BACK UP: %s    " % ", ".join(back[:4]))] if back else [],
         (bool(back), *(back or down))),
        ("warning", warn, tuple(a[0] for a in _alerts(alerts, now) if not _minor(a[0]))[:3]),
        *watch_cards(alerts, now, ink),
        ("power", signpower.parts(danger, now, ink), danger and (danger["level"], danger["start"].date().isoformat())),
        ("soon", soon_parts(forecast, now, ink), (signrain.coming(forecast, now, sky) or "?")[0]),
        ("snow", *snow_parts(forecast, now, ink)),
        ("freeze", freeze_parts(forecast, now, ink), None),
        ("now", now_parts(state.get("weather"), now, ink), None),
        ("playing", playing_parts(state.get("jellyfin"), ink),
         (state.get("jellyfin") or {}).get("title")),
        ("paused", movies.paused_parts(state.get("jellyfin"), ink), None),
        ("new", movies.new_parts(home.get("new"), ink), home.get("new") and home["new"][0]["id"]),
        ("air", signair.parts(home.get("air"), ink), signair.level(home.get("air"))),
        ("battery", signbattery.parts(home.get("battery"), ink), signbattery.news(home.get("battery"))),
        ("sky", skywatch.parts(home.get("sky"), ink), home.get("sky") and (home["sky"]["kind"], home["sky"]["at"])),
        ("sunset", sunset_parts() if home.get("sunset") and not playing_parts(state.get("jellyfin")) else [], home.get("sunset")),
        ("snap", signhome.snap_parts(home.get("snap"), ink), home.get("snap") and home["snap"]["names"][-1]),
        ("update", updates.parts(home.get("updates"), ink), str(home.get("updates"))),
        ("weather", week[0], None),
        ("weather 2", week[1], None),
        ("stocks", signstocks.parts(
            stocks, now, GAP, tuple(ink("stocks." + k) for k in ("label", "up", "down"))), None),
        *countdown_cards(sign, now, ink),
        ("pihole", pihole_parts(state.get("pihole"), ink), None),
        ("bathroom", bathroom_parts(state.get("bathroom"), ink), (state.get("bathroom") or {}).get("day")),
        *signhome.chore_cards(sign, now, ink),
        ("pi", signhome.pi_parts(state.get("sysnet"), ink), tuple(kind for kind, _ in ill)),
        ("holiday", signholiday.parts(signholiday.today(now, conf["sign_days"])), now.date().isoformat()),
        ("stale", [] if fresh else [("orange", "BOARD NOT UPDATING    ")], None),
    ]
    return [(name, styled(name, parts, conf), news) for name, parts, news in out if parts]


def styled(name, parts, conf):
    """The card the way the owner likes it: scrolling, or in pages."""
    return signpages.turn(parts) if parts and conf["pages"].get(name) else parts


def halves(state, forecast, alerts, now, sign=None, stocks=None, home=None):
    """{card name: a short version, or None if it won't go in half the sign}."""
    ink, state, small = Ink(settings(sign)["colors"]), state or {}, signsplit.small
    out = {"watch %d" % (i + 1): None if isinstance(n, Statement)
           else signsplit.watch(n, ink("watch.text")) for i, (n, *_) in enumerate(
        x for x in _alerts(alerts, now) if _minor(x[0]))}
    low = signrain.freezing(forecast, now)
    if low is not None:
        out["freeze"] = small("FREEZE", "%d\u00b0" % low, ink("freeze.text"))
    moved = [(abs(p), s, p) for k in ("up", "down") for s, p in (stocks or {}).get(k) or []]
    if moved:
        _, name, p = max(moved)
        out["stocks"] = small(name, "%+.1f%%" % p, ink("stocks.up" if p > 0 else "stocks.down"))
    dates = sorted((sign or {}).get("countdowns") or [], key=lambda c: c["date"])
    for i, c in enumerate([c for c in dates if c["date"] >= now.strftime("%Y-%m-%d")][:2]):
        days = (dt.date.fromisoformat(c["date"]) - now.date()).days
        out["countdown %d" % (i + 1)] = small(c["name"], "%d DAY%s" % (days, "S" * (days != 1))
                                              if days else "TODAY", ink("countdown.name"))
    if (state.get("pihole") or {}).get("total"):
        out["pihole"] = small("PI-HOLE", "%d%%" % round(state["pihole"].get("pct") or 0),
                              ink("pihole.text"))
    return out


def cards(*args, conf=None, **kw):
    """The ones that are switched on, two to a screen where they may share."""
    conf = conf or settings(kw.get("sign"))
    state, week, now = args[0], args[1], args[3]
    deck = [c for c in all_cards(*args, **kw) if conf["cards"].get(base(c[0]), True)
            and (base(c[0]) in conf.get("always", []) or needed.card(c[0], state, now, week, kw.get("sign")))]
    share = conf.get("split") or {}
    if not any(share.values()):
        return deck
    short = {k: v for k, v in halves(*args, **kw).items() if share.get(base(k))}
    days = next((getattr(p, "days", None) for n, p, _ in deck if n == "weather"), None)
    return signsplit.pair(deck, short, days if share.get("weather") else None)


def samples(now, ink=INK):
    """Stand-ins for cards with nothing to say, so they can still be previewed."""
    days = [(now + dt.timedelta(days=i + 1)).strftime("%Y-%m-%d") for i in range(7)]
    week = forecast_parts({"daily": {
        "time": days, "weather_code": [2, 61, 73, 0, 95, 3, 2],
        "temperature_2m_max": [41, 48, 30, 35, 52, 44, 40],
        "temperature_2m_min": [28, 35, 19, 21, 38, 33, 29],
        "precipitation_probability_max": [0, 80, 70, 0, 60, 10, 0]}}, now, ink)
    return {
        "now": now_parts({"temp": 34, "feels": 27, "wind": 12, "wind_dir": 225, "code": 73, "high": 38, "low": 21}, now, ink),
        "weather": week[0], "weather 2": week[1] or week[0],
        "soon": signrain.soon_parts("RAIN", 20, ink("soon.text", COLD)),
        "snow": signrain.ahead_parts(SNOW_EXAMPLE, ink("snow.text", "white"), "white"),
        "freeze": signrain.freeze_parts(28, ink("freeze.text")),
        "watch": watch_parts("WINTER STORM WATCH", now + dt.timedelta(hours=30), now, ink),
        "warning": [(ink("warning.text", "red"), "WINTER STORM WARNING    ")],
        "playing": playing_parts({"playing": True, "title": "Movie title", "sub": "2024", "inks": jellyfin.colors_of(jellyfin.example())}, ink),
        "paused": movies.paused_parts({"rest": 1, "left": 48, "inks": jellyfin.colors_of(jellyfin.example())}, ink),
        "new": movies.new_parts([{"title": "Movie title", "year": 2026}], ink),
        "air": signair.parts(125, ink), "sky": skywatch.parts({**skywatch.EXAMPLE, "at": now.timestamp() + 600}, ink), "sunset": sunset_parts(),
        "snap": signhome.snap_parts({"who": "GUEST", "names": ["x"]}, ink), "update": updates.parts([{"name": "Jellyfin", "v": "13.0"}], ink),
        "stocks": signstocks.parts({"at": now.timestamp(), "up": [["ABC", 9.4], ["XYZ", 7.1]],
                                    "down": [["DEF", -8.2], ["QRS", -6.5]]}, now, GAP,
                                   tuple(ink("stocks." + k) for k in ("label", "up", "down"))),
        "countdown": countdown_parts("Christmas", "%d-12-25" % (
            now.year + (now.month == 12 and now.day > 25)), now, ink),
        "outage": [(ink("outage.text"), "DOWN: SERVICE NAME    ")],
        "pihole": pihole_parts({"total": 1, "pct": 21}, ink),
        "bathroom": bathroom_parts({"people": 72, "pct": 18, "clicks": 45}, ink),
        "power": signpower.parts({"level": 1, "start": now + dt.timedelta(hours=9), "end": now + dt.timedelta(hours=20),
                                  "why": ["wind"], "gust": 50}, now, ink),
        "battery": signbattery.parts(signbattery.EXAMPLE, ink),
        "chore": signhome.chore_parts("TRASH TONIGHT", ink),
        "pi": signhome.pi_parts({"temp_c": 82}, ink),
        "holiday": signholiday.parts(("christmas", ("red", "green"), "tree", "MERRY CHRISTMAS")),
    }


# ---------------------------------------------------------------- deciding

class Director:
    """Picks what should be on the sign. Holds no Bluetooth, so it's testable."""

    def __init__(self):
        self.seen = {}                # card name -> news last announced
        self.turn = 0
        self.place = (-1, "")         # where in the order the last card was
        self.card = None              # (name, parts, when it went up)
        self.clock_at = None          # when the clock last came back
        self.news, self.until = None, None
        self.waiting = {}             # card name -> news held up by something worse
        self.told = set()             # {(kind, news)} of the alerts there were last time
        self.spell, self.eased = None, None   # (since, until) alerts are up, or when they last came down
        self.tonight = set()          # those getting their one go at night
        self.leg, self.leg_at = 0, None       # which run of alerts is up, and since when
        self.alert_on = None          # since when nothing has come between them
        self.between = False          # whether a message has
        self.said = {}                # message -> when it last went up
        self.saying, self.quiet = None, 0     # (sender, when each was sent) up now, or when one last was
        self.resting = None           # since when there's been an intermission
        self.back = None              # when "Clock" was last tapped

    def _card_busy(self, ts, conf, deck):
        if not self.card:
            return False
        name, parts, began = self.card
        return (ts - began < max(conf["secs"][base(name)], least(parts, conf)) - 1
                and name in {c[0] for c in deck})

    def _alerts(self, ts, held, night, conf, first_look):
        """The alerts to have up now, worst first, or []. They go up together
        when one is new, stay a good while, and come back for as long as they
        last. At night that's only for severe weather; others get the one go."""
        kinds = {name: kinds_of(name, news) for name, _, news in held}
        now_on = set().union(*kinds.values())
        fresh, self.told = now_on - self.told, now_on
        if night:
            fresh = {(k, n) for k, n in fresh if k in ("warning", "outage") or not first_look and (
                k not in DAYTIME + ("freeze",) or k == "soon" and n in ("SNOW", "ICE"))}
        if self.spell and ts >= self.spell[1]:
            self.spell, self.eased, self.tonight = None, ts, set()
        self.tonight = (self.tonight | fresh) & now_on
        up = [c for c in held if not night or any(t in self.tonight or t[0] == "warning" for t in kinds[c[0]])]
        if not up:
            self.spell, self.eased = None, self.eased or ts if held else None
            return []
        self.eased = self.eased or ts
        if fresh:
            began, until = self.spell or (ts, 0)
            self.spell = began, max(until, ts + max(conf["hold"][k] for k, _ in fresh))
        elif not self.spell:
            every, on = AGAIN_AT_NIGHT if night else AGAIN, {k for c in up for k, _ in kinds[c[0]]}
            if ts - self.eased < 60 * min(every[k] for k in on if k in every) or self.saying and "warning" not in on:
                return []                 # not yet, or a message is still going by
            self.spell = ts, ts + max(conf["hold"][k] for k in on)
        return up

    def _alert_turn(self, ts, up, conf):
        """The same as pick, for alerts: all in one scroll, or as many as fit
        taking turns."""
        runs = together_now(up)
        if self.leg_at is None or ts - self.leg_at >= max(60, least(runs[self.leg % len(runs)][1], conf)) - 1 and len(runs) > 1:
            self.leg, self.leg_at = self.leg + (self.leg_at is not None), ts
        name, parts = runs[self.leg % len(runs)]
        return ("news", name, (self.spell[0], self.leg), tuple(t for _, t in parts)), parts, False

    def _next_news(self, now, present, conf, below=None):
        """Put up the worst of what's new. Something worse cuts in; the rest
        wait, and what was cut short gets its time afterwards. While alerts are
        up, only what's worse than below."""
        rank = urgency
        if below is not None and self.until and now < self.until and rank(self.news[0]) >= below:
            self.waiting.setdefault(*self.news)
            self.until = None
        self.waiting = {n: p for n, p in self.waiting.items() if n in present}
        ready = [n for n in self.waiting if below is None or rank(n) < below]
        if not ready:
            return
        name = min(ready, key=rank)
        if self.until and now < self.until and self.news[0] in present:
            if self.news[0] in self.waiting:
                name = min(name, self.news[0], key=rank)     # it changed: show it as it is now
            elif rank(name) >= rank(self.news[0]):
                return
            if name != self.news[0]:
                self.waiting.setdefault(*self.news)
        parts = self.waiting.pop(name)
        self.news = (name, parts)
        self.until = now + dt.timedelta(seconds=max(
            NEWS_LEAST, conf["secs"].get(base(name), 60), least(parts, conf)))

    def _message_turn(self, messages, ts, conf, deck, just_new=False):
        """The message that's up now, or None. A new one shows at once, at any
        hour, since someone is waiting to see it, though what's already up gets
        its full scrolls first. After that they take turns, one every so often,
        once whatever is on has had its time, until they're erased. A guest's
        go by together, as many as one scroll holds."""
        live = {(m.get("from", ""), m["sent"]): m for m in messages if m["sent"] <= ts}
        self.said = {k: began for k, began in self.said.items() if k in live}
        new = [k for k in live if k not in self.said and ts < live[k]["until"]
               and not live[k].get("wait")]
        run = [live.get((self.saying[0], sent)) for sent in self.saying[1]] if self.saying else []
        if run and all(run):
            need = least(run_parts(run), conf, True)
            up = max(TICK, need) if new else max(conf["msg_for"], need)
            if ts - self.said[self.saying[0], run[0]["sent"]] < up - 1:
                return run                # finishes, even if its time runs out
            self.saying, self.quiet = None, ts
        self.saying = None
        if not new and just_new:
            return None
        if not new:
            if ts - self.quiet < conf["msg_gap"] - 1 or self._card_busy(ts, conf, deck):
                return None
            new = [k for k in live if ts < live[k]["until"]]
            if not new:
                return None
        # Oldest new one, or whoever has waited longest. Some guests' new ones
        # aren't in a hurry, and only join in here.
        new.sort(key=lambda k: self.said.get(k, k[1]))
        run = one_run([live[k] for k in new if k[0] == new[0][0]])
        self.saying = (new[0][0], tuple(m["sent"] for m in run))
        self.said.update({(new[0][0], m["sent"]): ts for m in run})
        return run

    def pick(self, now, clock, deck, messages=(), conf=None, show=None):
        """(key, parts, still). The sign is only touched when key changes."""
        conf = conf or settings(None)
        clock = (("clock", tuple(clock)), clock, True)
        night = is_night(now, conf)

        back = show if show and show["card"] == "clock" else None
        if back:                          # drop what's up, but not what's new
            show = None
            if self.back != back["at"]:
                self.back, self.quiet = back["at"], now.timestamp()
                self.card = self.saying = self.news = self.until = None
                self.waiting = {}
                self.spell, self.eased, self.told = None, now.timestamp(), None

        first_look, ts = not self.seen, now.timestamp()
        held = sorted((c for c in deck if is_alert(c[0], c[2])), key=lambda c: urgency(c[0]))
        if self.told is None:             # the clock was asked for, so none of these is new
            self.told = set().union(*(kinds_of(name, news) for name, _, news in held))
        alerts = self._alerts(ts, held, night, conf, first_look)
        if not alerts:
            self.leg, self.leg_at, self.alert_on = 0, None, None
        once = lambda name: base(name) in needed.ONCE and base(name) not in conf.get("always", [])
        for name, parts, news in deck:
            if news is None or self.seen.get(name) == news:
                continue
            if is_alert(name, news):
                self.seen[name] = news
                continue
            if base(name) in DAYTIME and night and not (name == "soon" and news in ("SNOW", "ICE")):
                if not once(name):        # else it's still to come in the morning
                    self.seen[name] = news
                continue
            self.seen[name] = news
            if not first_look:
                self.waiting[name] = parts
        present = {name for name, _, _ in deck}
        self._next_news(now, present, conf, urgency(alerts[0][0]) if alerts else None)
        # Forget what ended, so it counts as news if it comes back.
        self.seen = {k: v for k, v in self.seen.items() if k in present or k == ""}
        self.seen[""] = True

        if show and 0 <= now.timestamp() - show["at"] < max(
                conf["secs"][show["card"]], least(show["parts"], conf)):
            self.card, self.clock_at, self.alert_on = None, ts, None          # asked for
            return ("show", show["card"], (show["at"], show["step"]) if "step" in show else show["at"]), show["parts"], False

        if self.until and now < self.until and self.news[0] in present:
            self.card, self.clock_at, self.alert_on = None, ts, None
            return ("news", self.news[0], self.until), self.news[1], False

        if alerts:
            self.card, self.clock_at = None, ts
            got = self._alert_turn(ts, alerts, conf)
            self.alert_on = self.alert_on or ts
            # Somebody's new message doesn't wait for all of it.
            run = (self.between or ts - self.alert_on >= max(NEWS_LEAST, min(60, least(got[1], conf))) - 1) and self._message_turn(
                messages, ts, conf, deck, True)
            self.between = bool(run)
            if not run:
                return got
            self.alert_on = None
            return ("message", self.saying, self.said[self.saying[0], run[0]["sent"]]), run_parts(run), True
        if back and ts - back["at"] < conf["secs"]["clock"] and not any(
                m["sent"] > back["at"] and not m.get("wait") for m in messages):
            self.clock_at = ts
            return clock
        run = self._message_turn(messages, ts, conf, deck)
        if run:
            self.card, self.clock_at = None, None
            return (("message", self.saying, self.said[self.saying[0], run[0]["sent"]]),
                    run_parts(run), True)

        rest = next((parts for name, parts, _ in deck if name == "paused"), None)
        self.resting = (self.resting or ts) if rest else None
        if rest:                          # up for as long as it's paused
            self.card, self.clock_at = None, ts
            return ("card", "paused", self.resting), rest, False
        if night:                         # only what somebody is watching
            deck = [c for c in deck if c[0] == "playing"]
        deck = [c for c in deck if c not in held and not once(c[0])]
        if self.card:
            name, parts, began = self.card
            if self._card_busy(ts, conf, deck):
                return ("card", name, began), parts, False
            self.card, self.clock_at = None, ts
        if self.clock_at is None:
            self.clock_at = ts
        if not deck or ts - self.clock_at < conf["clock"] - 1:
            return clock
        # While something is playing, it gets every other turn.
        playing = [c for c in deck if c[0] == "playing"]
        others = [c for c in deck if c[0] != "playing"]
        if playing and (self.turn % 2 == 0 or not others):
            card = playing[0]
        else:
            # The next one along from the last, in the owner's order. Going by
            # place rather than counting, none is missed as cards come and go.
            rank = {k: i for i, k in enumerate(conf["order"])}
            place = lambda c: (rank.get(base(c[0].split("+")[0]), len(rank)), c[0])
            others.sort(key=place)
            card = next((c for c in others if place(c) > self.place), others[0])
            self.place = place(card)
        self.turn += 1
        self.card = (card[0], card[1], ts)
        return ("card", card[0], ts), card[1], False


# ---------------------------------------------------------------- gathering

def _file(name):
    try:
        return safefile.read(os.path.join(DATA_DIR, name))
    except FileNotFoundError:
        return None                       # not every board makes every file
    except (OSError, ValueError) as e:
        print("%s: %s" % (name, e), file=sys.stderr)
        return None


def _web(url, what):
    import requests
    try:
        r = requests.get(url, timeout=8)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as e:
        print("%s: %s" % (what, e), file=sys.stderr)
        return None


def _save(name, doc):
    try:
        path = os.path.join(DATA_DIR, name)
        with open(path + ".tmp", "w") as f:
            json.dump(doc, f)
        os.replace(path + ".tmp", path)
    except OSError as e:
        print("%s: %s" % (name, e), file=sys.stderr)


class Now:
    """Everything the loop needs for one decision."""

    def __init__(self, clock, deck, sign, conf, show, alerts=None, new=(), home=None, soon=None, snow=None):
        self.snow = snow
        self.home, self.soon = home or {}, soon       # what's behind the cards the Pixoo draws its own way
        self.new = new                    # movies
        self.alerts = deck if alerts is None else alerts         # as they are before any share a screen
        self.clock, self.deck = clock, deck
        self.sign, self.conf, self.show = sign, conf, show


def _fetch():
    """What cron runs: weather alerts and headlines."""
    import fetch
    try:
        fetch.write_alerts()
        fetch.headlines()
    except Exception as e:                # it's in the background: say and go on
        print("fetch: %r" % e, file=sys.stderr)


class Sources:
    """signdata.json keeps the forecast and stocks, for the settings page and
    for the next restart."""

    def __init__(self):
        saved = _file("signdata.json") or {}
        self.forecast, self.forecast_at = saved.get("forecast"), saved.get("forecast_at", 0)
        self.forecast_try = None
        self.stocks = signstocks.Movers(STOCKS_KEY, saved.get("stocks"))
        self.library, self.rest = movies.Library(DATA_DIR, JELLYFIN_URL, JELLYFIN_KEY), jellyfin.Rest()
        self.watch, self.air, self.battery = skywatch.Watch(DATA_DIR), signair.Air(), signbattery.Battery()
        self.releases = updates.Releases(DATA_DIR, {"Jellyfin": jellyfin_version} if JELLYFIN_KEY else {})
        self.fetch_at = self.stocks_job = None
        self.down, self.back, self.back_at = [], [], 0
        self.outlook, self.outlook_at, self.outlook_try, self.danger = None, 0, None, None

    def _outlook(self, alerts, now):
        """Work out the chance of losing power, for the sign, the Pixoo and the
        page. If the forecast won't load, the last one does for a while."""
        clock = time.monotonic()
        if self.outlook_try is None or clock - self.outlook_try >= FORECAST_EVERY:
            self.outlook_try = clock
            doc = _web(OUTLOOK_URL, "outlook")
            if doc:
                self.outlook, self.outlook_at = doc, now.timestamp()
        if now.timestamp() - self.outlook_at > FORECAST_OLD:
            self.outlook = None
        try:
            found = signpower.risk(self.outlook, alerts, now) or {}
        except (TypeError, ValueError, KeyError, AttributeError, IndexError) as e:
            print("outlook changed shape? %r" % e, file=sys.stderr)
            return
        if found != self.danger:
            self.danger = found
            _save("power.json", found)

    def _recovered(self, services, ts):
        """Note what has just come back up, for a couple of minutes."""
        if services.get("rows") and not services.get("offline"):    # no answer isn't good news
            down = services.get("down") or []
            if gone := sorted(set(self.down) - set(down)):
                self.back, self.back_at = gone, ts
            self.down = down
        if not services or ts - self.back_at > BACK_FOR:
            self.back = []

    def _around(self, on, now):
        """What's outside and what's new, each only if its card is on."""
        ts, out = now.timestamp(), {}
        if on["sky"]:
            self.watch.look(ts)
            out["sky"] = self.watch.up(self.forecast, now)
        if on["air"]:
            out["air"] = self.air.now(_web, ts)
        if on["battery"]:
            out["battery"] = self.battery.now(ts)
        if on["update"]:
            self.releases.look(ts)
            out["updates"] = self.releases.news(ts)
        if on["sunset"]:
            down = sundown.sets(now)
            out["sunset"] = down if down and 0 <= ts - down < SUNSET_FOR + TICK else None
        if on["snap"]:
            out["snap"] = snapped(now)
        return out

    def look(self, now):
        clock, news = time.monotonic(), False
        if self.forecast_try is None or clock - self.forecast_try >= (
                FORECAST_EVERY if self.forecast else 120):
            self.forecast_try = clock
            doc = _web(FORECAST_URL, "forecast")
            if doc:
                self.forecast, self.forecast_at, news = doc, now.timestamp(), True
        if self.forecast and now.timestamp() - self.forecast_at > FORECAST_OLD:
            self.forecast = None
        sign = _file("sign.json") or {}
        conf = settings(sign)
        if conf["cards"]["stocks"]:
            # Dozens of small requests, so not while the clock waits.
            if self.stocks.due(now) and not (self.stocks_job and self.stocks_job.is_alive()):
                self.stocks_job = threading.Thread(target=self.stocks.refresh, args=(now,), daemon=True)
                self.stocks_job.start()
            news = self.stocks.changed() or news
        if news:
            _save("signdata.json", {"forecast": self.forecast, "forecast_at": self.forecast_at,
                                    "stocks": self.stocks.data})

        state = _file("state.json") or {}
        if conf["cards"]["playing"] or conf["cards"]["paused"]:
            state = with_jellyfin(state)
            state["jellyfin"] = {**(state.get("jellyfin") or {}), "rest": self.rest.on(state.get("jellyfin"), now.timestamp())}
        if conf["cards"]["new"]:
            self.library.look(now.timestamp())
        self._recovered(state.get("services") or {}, now.timestamp())
        if self.back:
            state = {**state, "services": {**state["services"], "back": self.back}}
        alerts = _file("alerts.json")
        # Cron should keep this fresh. If it isn't there or isn't running, the
        # sign would drop a watch still in effect, so it asks for itself.
        late = now.timestamp() - ((alerts or {}).get("ts") or 0) > FETCH_LATE
        if late and (self.fetch_at is None or time.monotonic() - self.fetch_at > FETCH_AGAIN):
            self.fetch_at = time.monotonic()
            threading.Thread(target=_fetch, daemon=True).start()
        args = (state, self.forecast, alerts, now)
        self._outlook(alerts, now)
        kw = {"sign": sign, "stocks": self.stocks.data, "home": {**home_now(now, self.library), **self._around(conf["cards"], now)}}
        show = sign.get("show")
        if show and 0 <= now.timestamp() - show["at"] < 600:
            real = {c[0]: c[1] for c in reversed(all_cards(*args, **kw))}
            key = show["card"]
            if key == "roulette":
                picks = (sign.get("roulette") or {}).get("picks")
                n = movies.turn(picks, show["at"], now.timestamp())
                if n is not None:
                    real[key], show = signpages.turn(movies.pick_parts(picks, n)), {**show, "step": n}
            parts = [("white", "")] if key == "clock" else real.get(key) or real.get(key + " 1") or styled(
                key, samples(now, Ink(conf["colors"])).get(key), conf) or (
                SCROLL_TEST if key == "test" else None)
            show = {**show, "parts": parts} if parts else None
        else:
            show = None
        return Now(face(state, now, Ink(conf["colors"]), signholiday.today(now, conf["sign_days"])), cards(*args, conf=conf, **kw), sign, conf, show,
                   [c for c in all_cards(*args, **kw) if base(c[0]) in together.ALERTS], kw["home"]["new"],
                   kw["home"], signrain.coming(self.forecast, now, sky), signrain.ahead(self.forecast, now))


def jellyfin_version():
    """The one that's running here."""
    return jellyfin._get(JELLYFIN_URL, JELLYFIN_KEY, "/System/Info/Public")["Version"]


def snapped(now):
    """{"who", "names", "clip"} for photos a guest has just had put up, or None."""
    ts, saved = now.timestamp(), _file("screens.json") or {}
    if not together.whose(saved, ts)["guests"]:
        return None
    new = [n for n in guestphotos.listing(guestphotos.SHOWN, ts) if 0 <= ts - int(n[:13]) / 1000 < SNAP_FOR]
    if not new:
        return None
    who = guestphotos.about(guestphotos.SHOWN, new[-1])[0]
    return {"who": who, "names": [n for n in new if guestphotos.about(guestphotos.SHOWN, n)[0] == who][-3:]}


def with_jellyfin(state):
    """state.json is up to five minutes old, so ask Jellyfin itself. It's on
    this network and answers at once."""
    if not JELLYFIN_KEY:
        return state
    try:
        got = jellyfin.build(jellyfin.sessions(JELLYFIN_URL, JELLYFIN_KEY), None,
                             user=JELLYFIN_USER)
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        print("jellyfin: %r" % e, file=sys.stderr)
        return state
    if got.get("playing"):
        got["inks"] = jellyfin.inks(JELLYFIN_URL, JELLYFIN_KEY, got.get("art_id"))
    return {**state, "jellyfin": got}


def home_now(now, library=None):
    """What the cards about the house need that isn't in state.json."""
    return {"power": _file("power.json"),
            "new": (library or movies.Library(DATA_DIR, "", "")).news(now.timestamp())}


def face(state, now, ink=INK, holiday=None):
    """The clock, with the weather if the board's is recent, in the colors of
    the day if it's a holiday."""
    stamp = _when((state or {}).get("generated"))
    fresh = stamp and (now - stamp).total_seconds() < STATE_OLD
    wx = weather_now(state) if fresh else {}
    code = wx.get("code")
    return clock_parts(wx.get("temp"), now, sky(code)[1] if code is not None else None,
                       ink, holiday and holiday[1])


def message_parts(message):
    """The words, after the sender's name when more than one guest has a link."""
    who = [(VIOLET if message["color"] == "white" else "white", message["who"] + ": ")
           ] if message.get("who") else []
    parts = who + [(message["color"], message["text"] + GAP)]
    return dim(parts) if message.get("dim") else parts


def sent_at(message):
    """When it was sent, "6:42 PM", with the day if that wasn't today."""
    at = dt.datetime.fromtimestamp(message["sent"]).astimezone()
    return at.strftime("%-I:%M %p" if at.date() == dt.datetime.now().date() else "%a %-I:%M %p").upper()


def run_parts(messages):
    """Several from one person: the name once, then each after the time it was sent."""
    if len(messages) == 1:
        return message_parts(messages[0])
    parts = [part for m in messages for part in (
        (VIOLET if m["color"] == "white" else "white", sent_at(m) + " "), (m["color"], m["text"] + GAP))]
    who = next((m["who"] for m in reversed(messages) if m.get("who")), "")
    if who:
        parts.insert(0, (parts[0][0], who + ": "))
    return dim(parts) if messages[0].get("dim") else parts


def on_pixoo(messages):
    """What the Pixoo shows for a run: [one screen], a list if there are several."""
    if len(messages) < 2:
        return [{"text": m["text"], "color": m["color"], "who": m.get("from", "")} for m in messages]
    return [{"who": messages[0]["from"], "list": [
        {"text": m["text"], "color": m["color"], "at": sent_at(m).split(" ")[-2]} for m in messages]}]


def one_run(messages):
    """As many of someone's messages as one scroll holds, oldest first. The
    earlier in the list, the surer to be in it. My own go one at a time."""
    run = messages[:1]
    for m in messages[1:] if run and run[0].get("from") else []:
        more = sorted(run + [m], key=lambda m: m["sent"])
        if len(signlink.compose(run_parts(more))) > signlink.MAX_SHAPES:
            break
        run = more
    return run


def level_at(conf, now):
    return conf["night" if is_night(now, conf) else "day"]


def dim(parts):
    """Small and red, for the lowest brightness. Emoji alone stay as they are."""
    small = signlink.Dim(parts)
    return small if small[0][1].strip() else parts


def dim_clock(now, timer=None):
    text = "%d:%02d" % (now.hour % 12 or 12, now.minute)
    if timer:
        text += "  " + signtimer.words(timer["ends"] - now.timestamp())
    return dim([("red", text)])


def choose(n, now, director):
    """(key, parts, still) for this moment: nothing lit if it's switched off or at 0%."""
    level, ts = level_at(n.conf, now), now.timestamp()
    if n.sign.get("off") or not level:
        return ("off",), signlink.Picture([("white", "")], signlink.blank(signlink.WIDTH)), True
    low = level <= DIM
    party = signholiday.takeover(now) if n.conf["sign_days"]["newyear"] else None
    if party:
        return party + (True,)
    timer = next(iter(signtimer.live(n.sign, ts)), None)
    if timer:
        got = signtimer.takeover(timer, ts)
        if got and low and got[0][-1] != 0:           # every other flash is full size
            got = got[0], dim(got[1])
        if got:
            return got + (True,)
    clock = (dim_clock(now, timer) if low else
             signtimer.beside(timer, now, Ink(n.conf["colors"])("clock.time")) if timer else n.clock)
    deck, show = n.deck, n.show
    messages = [m for m in signpage.messages(n.sign) if n.conf["guests"] or not m.get("from")]
    if low:
        deck = [(name, dim(parts), news) for name, parts, news in deck]
        messages = [{**m, "dim": True} for m in messages]
        if show and show["card"] != "test":           # that one measures the full size
            show = {**show, "parts": dim(show["parts"])}
    pick = director.pick(now, clock, deck, messages, n.conf, show)
    return second_half(pick, n.conf, ts)


def alert_words(parts):
    """What an alert card says in full, for the Pixoo to show large."""
    if getattr(parts, "words", None):
        return [parts.words]
    return list(dict.fromkeys(t for t in (" ".join(text.split()) for _, text in parts or []) if t))


def companion(pick, n, ts):
    """What the Pixoo needs to go with what's on the sign."""
    kind, cards, names, key = pick[0], [], [], repr(pick[:3])
    if kind in ("card", "news", "show"):
        names = pick[1].split("+")
        cards = list(dict.fromkeys(base(name) for name in names))
    words = {}                            # what each alert card up there says in full
    said = {name: parts for name, parts, _ in n.alerts}
    if kind == "show" and n.show:         # one picked by hand may be an example
        said.setdefault(names[0], n.show["parts"])
    for name in names:
        if base(name) in together.ALERTS and name in said:
            held = words.setdefault(base(name), [])
            held += [w for w in alert_words(said[name]) if w not in held]
    also = {}                             # ones switched off here that the Pixoo shows by itself
    for name, parts in said.items():
        card = base(name)
        if card in together.ALERTS and not n.conf["cards"][card] and card not in cards and n.conf["match"][card][0] == "alert":
            also.setdefault(card, []).extend(alert_words(parts))
    if kind == "message":
        cards = ["message"]
        who, sent = pick[1]
        words["message"] = on_pixoo([m for m in signpage.messages(n.sign) if m.get("from", "") == who and m["sent"] in sent])
    if "new" in cards and n.new:
        words["new"] = movies.posters(n.new)
    if "roulette" in cards:
        picks = n.sign["roulette"]["picks"]
        words["roulette"] = movies.posters([picks[pick[2][1] % len(picks)]])
    for card in cards:
        said = scene(card, n, ts)
        if said:
            words[card] = said
    timer = next(iter(signtimer.live(n.sign, ts)), None)
    # The Pixoo counts the last seconds itself, whether or not the sign joins in.
    at = signholiday.midnight(dt.datetime.fromtimestamp(ts).astimezone()) if n.conf["pixoo_days"]["newyear"] else None
    if at:
        timer = {"name": str(at.year), "secs": signholiday.LAST, "ends": at.timestamp()}
        key = "party"
    return {"mode": n.conf["pixoo"], "off": kind == "off", "cards": cards, "id": key,
            "hold": kind == "news" and any(c in AGAIN for c in cards),
            "break": any(c[0] == "paused" for c in n.deck) and n.conf["match"]["paused"][0] == "jellyfin",
            "match": {c: n.conf["match"][c] for c in cards if c in n.conf["match"]},
            "solo": together.solo(n.conf), "also": [[c, n.conf["match"][c][1], w] for c, w in also.items()], "words": words,
            "timer": timer and {k: timer.get(k) for k in ("name", "secs", "ends")}, "party": bool(at)}


def scene(card, n, ts):
    """[what the Pixoo needs to draw the picture that goes with a card], or
    None. One that's up by hand with nothing behind it gets an example."""
    home, soon = n.home, n.soon
    if card == "soon":
        soon = soon or (n.show and ("RAIN", 20))
        return [{"scene": "storm", "word": soon[0], "mins": soon[1]}] if soon else None
    if card == "snow":
        top, low = signrain.ahead_lines(n.snow or SNOW_EXAMPLE)
        return [{"scene": "storm", "word": (n.snow or SNOW_EXAMPLE)["word"], "top": top.replace(" AT", "").capitalize(), "low": low.capitalize()}]
    if card == "sky":
        got = home.get("sky") or {**skywatch.EXAMPLE, "at": ts + 600}
        top, low = skywatch.lines(got)
        words = {"iss": (top.replace(" AT", ""), got.get("from", "").capitalize()), "meteors": ("Meteors", low.capitalize()),
                 "aurora": ("Aurora?", low.capitalize()), "eclipse": ("Eclipse", low.replace("AT", "at"))}[got["kind"]]
        return [{"scene": got["kind"], "top": words[0], "low": words[1], **{k: got[k] for k in ("from", "to", "total") if k in got}}]
    if card == "air":
        aqi = home["air"] if signair.level(home.get("air")) else 125
        return [{"scene": "air", "aqi": aqi, "word": signair.level(aqi)[0]}]
    if card == "battery":
        return signbattery.scenes(home.get("battery") or signbattery.EXAMPLE)
    if card == "update":
        return [{"scene": "update", "new": home.get("updates") or [{"name": "Jellyfin", "v": "13.0"}]}]
    if card == "sunset":
        return [{"scene": "sunset"}]
    if card == "snap":
        return [{"photo": name} for name in (home.get("snap") or {}).get("names") or []] or None
    return None


CUE = "lampcue.json"
CUES = {"soon": 300, "snap": 120, "sunset": 90}        # seconds the lamp joins in for


def cue(pick, n, ts):
    """{"color", "until"} for the lamp as one of those goes up, or None."""
    card = next((k for k in map(base, str(pick[1]).split("+")) if k in CUES), None) if pick[0] in ("news", "show") else None
    if not card or not n.conf["lamp"]:
        return None
    color = {"soon": "#1440ff", "sunset": "#ff7a18"}.get(card)
    if card == "snap":
        names = (n.home.get("snap") or {}).get("names")
        if not names:
            return None
        try:
            from PIL import Image
            with Image.open(guestphotos.path(guestphotos.SHOWN, names[-1])) as img:
                color = jellyfin.colors_of(img.convert("RGB"))["title"]
        except (OSError, ValueError, TypeError, KeyError):
            return None
    return {"color": color, "until": ts + CUES[card]}


def only_degrees(key, sent):
    """Whether the clock is the same but for the temperature. Every load puts
    the sign out for a moment, so that can wait for the minute to turn."""
    return bool(sent) and key[0] == sent[0] == "clock" and key[2:] == sent[2:] and all(
        len(k[1]) == 2 and k[1][1][1].endswith("\u00b0") for k in (key, sent)) and \
        key[1][0] == sent[1][0]


def label(key):
    """What's on, in words, for the settings page."""
    kind = key[0]
    if kind in ("card", "news", "show"):
        known = {**{k: words for k, words, _ in CARDS}, "test": "Scroll test", "roulette": "Movie picks",
                 "stale": "Board not updating"}
        return " and ".join(dict.fromkeys(known.get(base(n), n) for n in key[1].split("+")))
    if kind == "message":
        who, sent = key[1]
        return ("%d messages from %s" % (len(sent), who) if len(sent) > 1 else
                "Message from %s" % who if who else "Your message")
    return {"clock": "Clock", "timer": "Timer", "off": "Dark", "party": "New Year's"}[kind]


def wait_for_time(at="/run/systemd/timesync", longest=180):
    """A Pi has no clock of its own. After a power cut it carries on from when
    it stopped until it hears the time, so hold off showing one."""
    if not os.path.isdir(at) or os.path.exists(at + "/synchronized"):
        return
    print("waiting for the time", flush=True)
    sign = _file("sign.json") or {}
    level = min(settings(sign)[k] for k in ("day", "night"))
    if level and not sign.get("off"):     # else it still shows the time it lost power
        try:
            signlink.show(SIGN_ADDR, [("white", "STARTING")], still=True, brightness=level, tries=2)
        except OSError as e:
            print("sign: %s" % e, file=sys.stderr)
    for _ in range(longest // 2):
        if os.path.exists(at + "/synchronized"):
            return
        time.sleep(2)


def loop():
    wait_for_time()
    sources, director, sent, lit = Sources(), Director(), None, None
    told, told_at, cued, rained = None, 0, None, 0
    while True:
        rest = None
        try:
            now = dt.datetime.now().astimezone()
            n = sources.look(now)
            pick, parts, still = choose(n, now, director)
            key = pick + (n.conf["animate"],) if getattr(parts, "frames", None) else pick
            tell = companion(pick, n, time.time())
            if tell != told or time.time() - told_at >= together.BEAT:
                told, told_at = tell, time.time()     # before the sign, which takes a while
                _save(together.FILE, {"at": told_at, **tell})
            if pick != cued:
                cued, lamp = pick, cue(pick, n, time.time())
                rain = lamp and lamp["until"] - time.time() > CUES["snap"]
                if lamp and not (rain and time.time() - rained < 3600):        # that alert keeps coming back
                    _save(CUE, lamp)
                    rained = time.time() if rain else rained
            level = level_at(n.conf, now)
            if pick[0] == "party" and level:
                level = max(level, n.conf["day"])
            if level <= DIM:
                level = 1
            if key != sent and not only_degrees(key, sent):
                signlink.show(SIGN_ADDR, parts, still=still, speed=SIGN_SPEED,
                              brightness=level, animate=n.conf["animate"], hide=True)
                sent, lit = key, level
                _save("signnow.json", {"at": time.time(), "label": label(pick),
                                       "pic": signlink.preview(parts, still, n.conf["animate"])})
                if not still:
                    print("".join(t for _, t in parts), flush=True)
            elif level != lit:
                signlink.dim(SIGN_ADDR, level)
                lit = level
            rest = signtimer.wake(n.sign, time.time(), TICK)
            if n.conf["sign_days"]["newyear"]:
                rest = min(rest, signholiday.wake(dt.datetime.now().astimezone(), TICK) or rest)
        except OSError as e:
            print("sign: %s" % e, file=sys.stderr)
            _save("signnow.json", {"at": time.time(), "lost": True})
            sent, rest = None, RETRY      # no telling what it shows now
        except Exception as e:                     # never let bad data end it
            print("ticker: %r" % e, file=sys.stderr)
        # Wake on the tens, so the clock turns over with the minute.
        time.sleep(rest or TICK - time.time() % TICK)


def main():
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    for flag in ("--loop", "--once", "--tour", "--print"):
        g.add_argument(flag, action="store_true", dest=flag[2:] + "_")
    a = p.parse_args()
    if not a.print_ and not SIGN_ADDR:
        print("Set SIGN_ADDR in local_config.py first", file=sys.stderr)
        return                       # exits cleanly, so systemd won't retry
    if a.loop_:
        return loop()
    now = dt.datetime.now().astimezone()
    n = Sources().look(now)
    if a.once_:
        return signlink.show(SIGN_ADDR, n.clock, still=True)
    shown = [("clock", n.clock, None)] + n.deck
    for name, parts, _ in shown:
        print("%-10s %s" % (name, (" " if name == "clock" else "").join(
            t for _, t in parts)), flush=True)
        if a.tour_:
            try:
                signlink.show(SIGN_ADDR, parts, still=name == "clock", speed=SIGN_SPEED,
                              animate=n.conf["animate"])
                time.sleep(30)
            except OSError as e:
                print("  skipped: %s" % e, file=sys.stderr)


if __name__ == "__main__":
    main()
