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

If live NASCAR is switched on, a race in progress replaces the cards.

Most of it comes from the state.json board.py already writes, so the sign
can't disagree with the Pixoo or the wall. The seven-day forecast, NASCAR's live
feed (undocumented) and the stocks are fetched here.

Messages and countdowns come from the control panel's /sign page, by way of
sign.json. A message goes up within ten seconds and stays as long as asked.

While a NASCAR race is on, flag, lap and top five replace the cards.

Most of it comes from the state.json board.py already writes, so the sign
can't disagree with the Pixoo or the wall. Two things aren't in there: the
seven-day forecast, and NASCAR's live flags and laps. The NASCAR feed is
undocumented; if it breaks, the sign simply never shows a race.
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

import agenda
import backon
import needed
import safefile
import signholiday
import signhome
import signlink
import signpage
import signpages
import signpower
import signrain
import signsky
import signsplit
import signterm
import signstocks
import signtimer
import signweather
import together
from config import (DATA_DIR, JELLYFIN_KEY, JELLYFIN_URL, JELLYFIN_USER, LAT, LON, NIGHT_END, NIGHT_START, SIGN_ADDR,
                    SIGN_BRIGHTNESS, SIGN_CARD_EVERY, SIGN_DOTS_A_SECOND, SIGN_NIGHT_BRIGHTNESS,
                    SIGN_SPEED, STOCKS_KEY)

LIVE_URL = "https://cf.nascar.com/live/feeds/live-feed.json"
FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,"
    "precipitation_probability_max"
    "&minutely_15=precipitation,weather_code&forecast_minutely_15=12"
    "&hourly=temperature_2m&forecast_hours=20"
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
RACE = 3                              # run_type: 1 practice, 2 qualifying
FLAGS = {1: ("green", "GREEN"), 2: ("yellow", "CAUTION"), 3: ("red", "RED FLAG"),
         4: ("white", "CHECKERED"), 6: ("red", "STOPPED"), 8: ("orange", "PACE LAPS")}
SERIES = {1: "CUP", 2: "XFN", 3: "TRK"}

TICK = 10                             # seconds between looks
URGENT = ("warning", "outage", "power", "pi", "agenda", "chore", "soon", "watch", "holiday", "playing")     # worst first
AGENDA_EVERY = 600                    # seconds between looks at the calendars
BACK_FOR = 120                        # seconds to say something is back up
DAYTIME = ("soon", "agenda", "chore", "pi", "holiday", "power")       # these can wait for morning
NEWS_LEAST = 30                       # seconds a new outage or stream holds, at least
NEWS_OLD, NEWS_LONG = 3 * 3600, 90     # seconds; characters of a headline
DIM = 5                               # % brightness and under: small red letters
SEND_TIME = 3                         # seconds before the sign starts showing it
SCROLL_TEST = [("white", "SCROLL TEST 1 2 3 4 5")]
RETRY = 30                            # after the sign couldn't be reached
FORECAST_EVERY, FORECAST_OLD = 900, 6 * 3600
EVENING = 19                          # today's high is old news after this
LIVE_KEEP = 120                       # hold the last good answer if a poll fails
LIVE_IDLE = 60                        # live feed poll when no race is on
FEED_OLD = 600                        # live feed not updated: race is over
STATE_OLD = 2700                      # state.json not updated: board is stuck
ALERTS_OLD = 3600
FETCH_LATE, FETCH_AGAIN = 1200, 600   # seconds: cron's is every 900

GAP = " " * 4                         # between sections of a scrolling card


# Every color that can be picked: name on the settings page, and the usual one.
# None means it follows the news: temperature, or how serious an alert is.
SLOTS = {
    "clock.time": ("Time", "white"), "clock.temp": ("Temperature", None),
    "now.temp": ("Temperature", None), "now.text": ("Feels like, wind", "white"),
    "weather.day": ("Days", "white"), "weather.high": ("Highs", "#ff6e00"),
    "weather.low": ("Lows", "#008cff"),
    "soon.text": ("Minutes", None), "freeze.text": ("Low", "cyan"),
    "news.source": ("Source", "cyan"), "news.text": ("Headline", "white"),
    "warning.text": ("Alert", None), "watch.text": ("Words", "yellow"),
    "playing.label": ("Label", "purple"), "playing.title": ("Title", "white"),
    "playing.sub": ("Episode or year", "cyan"),
    "stocks.label": ("Label", "white"), "stocks.up": ("Up", "green"),
    "stocks.down": ("Down", "red"),
    "countdown.days": ("Number", "orange"), "countdown.name": ("Name", "white"),
    "outage.text": ("Outage", "red"),
    "race.names": ("Drivers", "white"), "race.places": ("Places", "orange"),
    "nascar.race": ("Race", "yellow"), "nascar.days": ("Countdown", "green"),
    "nascar.date": ("Date", "white"),
    "dirt.track": ("Track", "orange"),
    "pihole.label": ("Label", "white"), "pihole.text": ("Number", "green"),
    "agenda.title": ("Event", "white"), "agenda.when": ("When", "cyan"),
    "chore.text": ("Words", "yellow"), "power.text": ("Words", None), "pi.text": ("Words", "orange"),
    "inside.text": ("Labels", "white"), "inside.temp": ("Temperatures", None),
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


def _last_name(vehicle):
    drv = vehicle.get("driver") or {}
    name = drv.get("last_name") or str(drv.get("full_name") or "").split(" (")[0]
    # The feed decorates names: "* Kyle Larson", "Larson #", "Larson(i)"
    name = name.split("(")[0].replace("*", "").replace("#", "").strip().upper()
    if not drv.get("last_name") and name:
        bits = name.split()
        name = " ".join(bits[-2:]) if bits[-1] in ("JR", "JR.", "SR.", "II", "III") else bits[-1]
    return name


def race_parts(live, now, ink=INK):
    """(key, parts) while a race is on, else None. A new key sends at once."""
    live = live or {}
    flag = FLAGS.get(live.get("flag_state"))
    if live.get("run_type") != RACE or not flag:
        return None
    stamp = _when(live.get("time_of_day_os"))
    if stamp and (now - stamp).total_seconds() > FEED_OLD:
        return None

    cars = sorted((v for v in live.get("vehicles") or []
                   if v.get("running_position")),
                  key=lambda v: v["running_position"])[:5]
    if not cars:
        return None

    color, word = flag
    series = SERIES.get(live.get("series_id"), "NASCAR")
    parts = [(color, "%s    " % word)]
    if live["flag_state"] == 4:
        parts.append(("white", "%s WINNER " % series))
        parts.append(("yellow", _last_name(cars[0]) + GAP))
        cars = cars[1:]
    elif live.get("laps_in_race"):
        parts.append(("white", "%s LAP %s/%s    " % (
            series, live.get("lap_number") or 0, live["laps_in_race"])))
    for v in cars:
        parts.append((ink("race.places"), "%d " % v["running_position"]))
        parts.append((ink("race.names"), _last_name(v) + GAP))
    return ("race", live.get("race_id"), live["flag_state"]), parts


def _race_time(row, now):
    """state.json has 'Sun Feb 14' and '2:30 PM' but no year."""
    for year in (now.year, now.year + 1):
        try:
            t = dt.datetime.strptime("%s %d %s" % (row["date"], year, row["time"]),
                                     "%a %b %d %Y %I:%M %p").astimezone()
        except (KeyError, ValueError):
            continue
        if t > now:
            return t
    return None


def _countdown(target, now):
    days = (target.date() - now.astimezone().date()).days
    return {0: "TODAY", 1: "TOMORROW"}.get(days, "%d DAYS" % days)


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
        return "purple", "ICE", True
    if 51 <= code <= 82:
        return "cyan", "RAIN", True
    if code in (45, 48):
        return "white", "FOG", False
    if code == 3:
        return "white", "CLOUDY", False
    return ("yellow", "PARTLY SUNNY", False) if code == 2 else ("yellow", "SUNNY", False)


def warmth(temp):
    return "cyan" if temp <= 32 else "orange" if temp >= 80 else "green"


def now_parts(wx, now, ink=INK, typeface="vga"):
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
    out.typed = signterm.line(wx, night, typeface)
    return out


def second_half(pick, conf, ts, typing=0):
    """What a card with two sides shows by now. pick is Director.pick's.
    typing is how many seconds it spends typing itself out first, if it does:
    then it leaves a cursor blinking, for the Pixoo to answer."""
    key, parts, still = pick
    if typing:
        done = ts - key[2] >= typing - .05
        return key + ("prompt" if done else "typed",), parts.typed.prompt if done else parts.typed, False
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


def news_parts(doc, now, ink=INK):
    """One headline from the wall's list, a different one each minute."""
    items = (doc or {}).get("items") or []
    if not items or now.timestamp() - (doc.get("ts") or 0) > NEWS_OLD:
        return []
    it = items[int(now.timestamp() // 60) % len(items)]
    title = signpage.tidy(str(it.get("title") or ""), 400)
    if len(title) > NEWS_LONG:            # end on a whole word
        title = title[:NEWS_LONG - 3].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    source = signpage.tidy(str(it.get("source") or ""), 12)
    return ([(ink("news.source"), source + ": ")] if source else []) + [
        (ink("news.text"), title + GAP)] if title else []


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
    parts = [(ink("playing.label"), "NOW PLAYING    "), (ink("playing.title"), str(jf["title"]).upper()[:60] + GAP)]
    if jf.get("sub"):
        parts.append((ink("playing.sub"), str(jf["sub"]).upper()[:30] + GAP))
    if jf.get("streams", 1) > 1:
        parts.append(("orange", "+%d MORE    " % (jf["streams"] - 1)))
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
    return [("watch %d" % (i + 1), watch_parts(n, ends, now, ink, starts), None)
            for i, (n, starts, ends) in enumerate(got)]


def soon_parts(forecast, now, ink=INK):
    got = signrain.coming(forecast, now, sky)
    if not got:
        return []
    usual = "white" if got[0] == "SNOW" else "cyan"
    return signrain.soon_parts(*got, ink("soon.text", usual))


def freeze_parts(forecast, now, ink=INK):
    low = signrain.freezing(forecast, now)
    return [] if low is None else signrain.freeze_parts(low, ink("freeze.text"))


def nascar_parts(nascar, now, ink=INK):
    rows = [(t, r) for r in (nascar or {}).get("rows") or []
            if (t := _race_time(r, now))]
    if not rows:
        return []
    t, r = min(rows, key=lambda x: x[0])
    where = " AT " + r["venue"] if r.get("venue") else ""
    parts = [(ink("nascar.race"), "%s%s    " % (r["label"], where)),
             (ink("nascar.days"), _countdown(t, now) + GAP),
             (ink("nascar.date"), ("%s %s" % (r["date"], r["time"])).upper() + GAP)]
    if r.get("net"):
        parts.append(("cyan", r["net"] + GAP))
    return parts


def dirt_parts(dirt, ink=INK):
    dirt = dirt or {}
    state, track = dirt.get("state"), str(dirt.get("track") or "").upper()
    if state in (None, "unknown") or track in ("", "SEASON OVER"):
        return []
    if state == "rained":
        return [("red", "%s RAINED OUT    " % track)]
    color = {"racing": "green", "watch": "yellow"}.get(state, "white")
    tail = " ".join(str(dirt.get(k) or "") for k in ("countdown", "label")).strip()
    return [(ink("dirt.track"), track + GAP), (color, tail + GAP)]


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
    ("freeze", "Freeze tonight", True),
    ("warning", "Weather warnings", True),
    ("watch", "Watches and advisories", True),
    ("power", "Power outage risk", True),
    ("playing", "Now playing on Jellyfin", True),
    ("stocks", "Biggest stock movers", True),
    ("news", "News headlines", True),
    ("countdown", "Countdowns", True),
    ("outage", "Outages at home", True),
    ("race", "Live NASCAR race", False),
    ("nascar", "Next NASCAR race", False),
    ("dirt", "Dirt tracks", False),
    ("pihole", "Pi-hole", False),
    ("agenda", "Next on the calendar", True),
    ("chore", "Reminders", True),
    ("inside", "Inside temperature", True),
    ("pi", "Pi needs attention", True),
    ("holiday", "Holiday greeting", True),
]


def least(parts, conf, still=False):
    """Seconds it takes to go by the wanted number of times, scrolling or in
    pages, plus a little for the sign to receive it. Rounded up to the tens the
    loop wakes on. 0 for what stands still."""
    once = getattr(parts, "seconds", 0) or signlink.travel(parts, still) / conf["pps"]
    return math.ceil((once * conf["scrolls"] + SEND_TIME) / TICK) * TICK if once else 0


def base(name):
    """"countdown 2" -> "countdown" and "weather+watch 1" -> "weather", but "weather 2" is a card of its own."""
    name = name.split("+")[0]             # two sharing go by the first
    return next((k for k in ("countdown", "watch", "chore", "inside") if name.startswith(k)), name)


LOOKS = (("both", "Take turns"), ("modern", "Regular"), ("typed", "Typed out"))
TYPEFACES = (("vga", "Old DOS computer"), ("sign", "Same as the rest"))


def weather_look(conf):
    """How the weather now comes up. Until it's chosen for the sign, it goes by
    the Pixoo's, which used to be for both."""
    look = conf.get("look") or (_file("screens.json") or {}).get("weather_look")
    return look if look in dict(LOOKS) else "both"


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
            "secs": {**{k: seconds(k) for k, _, _ in CARDS}, "stale": 60, "test": 180, "clock": 60},
            "pps": pps, "scrolls": number("scrolls", 2, 1, 4),
            "guests": bool(s.get("guests", True)), 
            "msg_for": number("msg_for", 120, 10, 300), "msg_gap": number("msg_gap", 60, 10, 1800),
            "animate": bool(s.get("animate", False)),
            "pixoo": s["pixoo"] if s.get("pixoo") in dict(together.MODES) else "photos",
            "look": s["look"] if s.get("look") in dict(LOOKS) else None,
            "always": needed.saved(s.get("always"), needed.CARDS),
            "typeface": s["typeface"] if s.get("typeface") in dict(TYPEFACES) else "vga",
            "pages": {k: bool(pages.get(k, False)) for k in signpages.CAN},
            "split": {k: bool(share.get(k, on)) for k, on in signsplit.CAN.items()},
            "cards": {k: backon.is_on(chosen.get(k, on), back.get(k), time.time()) for k, _, on in CARDS}, "back": back,
            "lead": s["lead"] if s.get("lead") in (0, 15, 30, 60, 120) else 60,
            "holidays": signholiday.choices(s.get("holidays")),
            "festive": {k: bool((s.get("festive") if isinstance(s.get("festive"), dict) else {}).get(k, True)) for k in ("sign", "pixoo")},
            "sign_days": signholiday.shown(s, "sign"),
            "pixoo_days": signholiday.shown(s, "pixoo"),
            "order": together.in_order(s.get("order"), [k for k, _, _ in CARDS]),
            "match": {k: together.match(s.get("match"), k) for k in [*(k for k, _, _ in CARDS), "message"]},
            "colors": Ink(s.get("colors") if isinstance(s.get("colors"), dict) else None).picked}


def all_cards(state, forecast, alerts, now, sign=None, stocks=None, news=None, home=None):
    """[(key, parts, news)] for everything with something to say, wanted or not.
    news identifies something worth interrupting for, or is None."""
    conf = settings(sign)
    ink = Ink(conf["colors"])
    state = state or {}
    stamp = _when(state.get("generated"))
    fresh = bool(stamp and (now - stamp).total_seconds() < STATE_OLD)
    if not fresh:                         # Jellyfin is asked directly, so it stays
        state = {"jellyfin": state.get("jellyfin")}
    down = sorted((state.get("services") or {}).get("down") or [])
    warn = warning_parts(alerts, now, ink)
    week = forecast_parts(forecast, now, ink)
    home = home or {}
    event = agenda.next_up(home.get("events") or [], now)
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
        ("soon", soon_parts(forecast, now, ink), "soon"),
        ("freeze", freeze_parts(forecast, now, ink), None),
        ("now", now_parts(state.get("weather"), now, ink, conf["typeface"]), None),
        ("playing", playing_parts(state.get("jellyfin"), ink),
         (state.get("jellyfin") or {}).get("title")),
        ("weather", week[0], None),
        ("weather 2", week[1], None),
        ("stocks", signstocks.parts(
            stocks, now, GAP, tuple(ink("stocks." + k) for k in ("label", "up", "down"))), None),
        ("news", news_parts(news, now, ink), None),
        *countdown_cards(sign, now, ink),
        ("dirt", dirt_parts(state.get("dirt"), ink), None),
        ("nascar", nascar_parts(state.get("nascar"), now, ink), None),
        ("pihole", pihole_parts(state.get("pihole"), ink), None),
        ("agenda", signhome.agenda_parts(event, now, ink), signhome.soon_enough(event, now, conf["lead"])),
        *signhome.chore_cards(sign, now, ink),
        *signhome.inside_cards(signhome.rooms(home.get("rooms")),
                               (state.get("weather") or {}).get("temp"), ink, warmth),
        ("pi", signhome.pi_parts(state.get("sysnet"), ink), tuple(kind for kind, _ in ill)),
        ("holiday", signholiday.parts(signholiday.today(now, conf["sign_days"])), now.date().isoformat()),
        ("stale", [] if fresh else [("orange", "BOARD NOT UPDATING    ")], None),
    ]
    return [(name, styled(name, parts, conf), news) for name, parts, news in out if parts]


def styled(name, parts, conf):
    """The card the way the owner likes it: scrolling, or in pages."""
    return signpages.turn(parts) if parts and conf["pages"].get(name) else parts


def halves(state, forecast, alerts, now, sign=None, stocks=None, news=None, home=None):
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
    races = [(t, r) for r in (state.get("nascar") or {}).get("rows") or [] if (t := _race_time(r, now))]
    if races:
        t, r = min(races, key=lambda x: x[0])
        out["nascar"] = small(r["label"], _countdown(t, now), ink("nascar.days"))
    if (state.get("pihole") or {}).get("total"):
        out["pihole"] = small("PI-HOLE", "%d%%" % round(state["pihole"].get("pct") or 0),
                              ink("pihole.text"))
    return out


def cards(*args, conf=None, **kw):
    """The ones that are switched on, two to a screen where they may share."""
    conf = conf or settings(kw.get("sign"))
    state, now = args[0], args[3]
    deck = [c for c in all_cards(*args, **kw) if conf["cards"].get(base(c[0]), True)
            and (c[0] in conf.get("always", []) or needed.card(c[0], state, now))]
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
        "soon": signrain.soon_parts("RAIN", 20, ink("soon.text", "cyan")),
        "freeze": signrain.freeze_parts(28, ink("freeze.text")),
        "watch": watch_parts("WINTER STORM WATCH", now + dt.timedelta(hours=30), now, ink),
        "warning": [(ink("warning.text", "red"), "WINTER STORM WARNING    ")],
        "playing": playing_parts({"playing": True, "title": "Movie title", "sub": "2024"}, ink),
        "stocks": signstocks.parts({"at": now.timestamp(), "up": [["ABC", 9.4], ["XYZ", 7.1]],
                                    "down": [["DEF", -8.2], ["QRS", -6.5]]}, now, GAP,
                                   tuple(ink("stocks." + k) for k in ("label", "up", "down"))),
        "news": [(ink("news.source"), "SOURCE: "), (ink("news.text"), "HEADLINES SCROLL BY LIKE THIS    ")],
        "countdown": countdown_parts("Christmas", "%d-12-25" % (
            now.year + (now.month == 12 and now.day > 25)), now, ink),
        "outage": [(ink("outage.text"), "DOWN: SERVICE NAME    ")],
        "race": [("green", "GREEN    "), ("white", "CUP LAP 42/267    "),
                 (ink("race.places"), "1 "), (ink("race.names"), "LEADER    ")],
        "nascar": [(ink("nascar.race"), "CUP AT TRACK    "), (ink("nascar.days"), "9 DAYS    "),
                   (ink("nascar.date"), "SUN 2:30 PM    ")],
        "dirt": [(ink("dirt.track"), "TRACK    "), ("white", "2D 4H TO GATES    ")],
        "pihole": pihole_parts({"total": 1, "pct": 21}, ink),
        "power": signpower.parts({"level": 1, "start": now + dt.timedelta(hours=9), "end": now + dt.timedelta(hours=20),
                                  "why": ["wind"], "gust": 50}, now, ink),
        "agenda": signhome.agenda_parts((now.replace(hour=18, minute=0) if now.hour < 18 else
                                         now + dt.timedelta(minutes=45), "Dentist", False), now, ink),
        "chore": signhome.chore_parts("TRASH TONIGHT", ink),
        "inside": signhome.inside_cards([("INSIDE", 70, 41)], 28, ink, warmth)[0][1],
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
        self.said = {}                # message -> when it last went up
        self.saying, self.quiet = None, 0     # the one up now, or when one last was
        self.slot = None              # the race turn that's up
        self.back = None              # when "Clock" was last tapped
        self.look = (None, False)     # the weather card last up, and whether it typed itself
        self.done = 0                 # when that finishes

    def typing(self, name, parts, began, conf):
        """Seconds the weather spends typing itself out, or 0. It takes turns
        with the usual card, unless the owner picked one."""
        typed, style = getattr(parts, "typed", None), conf.get("look", "modern")
        if not typed or style == "modern":
            return 0
        if began != self.look[0]:
            self.look = began, style == "typed" or not self.look[1]
        if not self.look[1]:
            return 0
        took = SEND_TIME + signlink.travel(typed) / conf["pps"]
        self.done = began + took
        return took

    def _card_busy(self, ts, conf, deck):
        if not self.card:
            return False
        name, parts, began = self.card
        return (ts - began < self.typing(name, parts, began, conf) + max(conf["secs"][base(name)], least(parts, conf)) - 1
                and name in {c[0] for c in deck})

    def _next_news(self, now, present, conf):
        """Put up the worst of what's new. Something worse cuts in; the rest
        wait, and what was cut short gets its time afterwards."""
        rank = lambda name: URGENT.index(base(name)) if base(name) in URGENT else len(URGENT)
        self.waiting = {n: p for n, p in self.waiting.items() if n in present}
        if not self.waiting:
            return
        name = min(self.waiting, key=rank)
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

    def _message_turn(self, messages, ts, conf, slot, deck):
        """The message that's up now, or None. A new one shows at once, at any
        hour, since someone is waiting to see it, though what's already up gets
        its full scrolls first. After that they take turns, one every so often,
        once whatever is on has had its time, until they're erased."""
        live = {(m.get("from", ""), m["sent"]): m for m in messages if m["sent"] <= ts}
        self.said = {k: began for k, began in self.said.items() if k in live}
        new = [k for k in live if k not in self.said and ts < live[k]["until"]
               and not live[k].get("wait")]
        if self.saying in live:
            message = live[self.saying]
            need = least(message_parts(message), conf, True)
            up = max(TICK, need) if new else max(conf["msg_for"], need)
            if ts - self.said[self.saying] < up - 1:
                return message            # finishes, even if its time runs out
            self.saying, self.quiet = None, ts
        self.saying = None
        if not new:
            if ts - self.quiet < conf["msg_gap"] - 1 or (
                    slot == self.slot if slot else self._card_busy(ts, conf, deck)):
                return None
            new = [k for k in live if ts < live[k]["until"]]
            if not new:
                return None
        # Oldest new one, or whoever has waited longest. Some guests' new ones
        # aren't in a hurry, and only join in here.
        self.saying = min(new, key=lambda k: self.said.get(k, k[1]))
        self.said[self.saying] = ts
        return live[self.saying]

    def pick(self, now, clock, deck, race, messages=(), conf=None, show=None):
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

        first_look = not self.seen
        for name, parts, news in deck:
            if news is None or self.seen.get(name) == news:
                continue
            self.seen[name] = news
            if base(name) in DAYTIME and night:
                continue
            if name == "outage" or not first_look:
                self.waiting[name] = parts
        present = {name for name, _, _ in deck}
        self._next_news(now, present, conf)
        # Forget what ended, so it counts as news if it comes back.
        self.seen = {k: v for k, v in self.seen.items() if k in present or k == ""}
        self.seen[""] = True

        if show and 0 <= now.timestamp() - show["at"] < max(
                conf["secs"][show["card"]], least(show["parts"], conf)) + self.typing(
                show["card"], show["parts"], show["at"], conf):
            self.card, self.clock_at = None, now.timestamp()          # asked for
            return ("show", show["card"], show["at"]), show["parts"], False

        if self.until and now < self.until and self.news[0] in present:
            self.card, self.clock_at = None, now.timestamp()
            return ("news", self.news[0], self.until), self.news[1], False

        ts = now.timestamp()
        if back and ts - back["at"] < conf["secs"]["clock"] and not any(
                m["sent"] > back["at"] and not m.get("wait") for m in messages):
            self.clock_at = ts
            return clock
        slot = race and (race[0], int(ts // max(60, least(race[1], conf))))
        message = self._message_turn(messages, ts, conf, slot, deck)
        if message:
            self.card, self.clock_at = None, None
            return (("message", self.saying, self.said[self.saying]),
                    message_parts(message), True)

        self.slot = slot
        if race:                          # refreshed each turn; a new flag at once
            if slot[1] % 3 == 0:
                return clock
            return ("race",) + slot, race[1], False

        if night:                         # only what somebody is watching
            deck = [c for c in deck if c[0] == "playing"]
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

    def __init__(self, clock, deck, race, sign, conf, show, alerts=None):
        self.alerts = deck if alerts is None else alerts         # as they are before any share a screen
        self.clock, self.deck, self.race = clock, deck, race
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
        self.live, self.live_at, self.racing = None, None, False
        self.live_got = 0
        self.fetch_at = self.stocks_job = self.agenda_at = None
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
        conf = {**settings(sign), "look": weather_look(settings(sign))}
        if conf["cards"]["stocks"]:
            # Dozens of small requests, so not while the clock waits.
            if self.stocks.due(now) and not (self.stocks_job and self.stocks_job.is_alive()):
                self.stocks_job = threading.Thread(target=self.stocks.refresh, args=(now,), daemon=True)
                self.stocks_job.start()
            news = self.stocks.changed() or news
        if news:
            _save("signdata.json", {"forecast": self.forecast, "forecast_at": self.forecast_at,
                                    "stocks": self.stocks.data})

        race = None
        if conf["cards"]["race"]:
            if self.racing or self.live_at is None or clock - self.live_at >= LIVE_IDLE:
                got, self.live_at = _web(LIVE_URL, "nascar live"), clock
                if got:
                    self.live, self.live_got = got, clock
                elif clock - self.live_got > LIVE_KEEP:
                    self.live = None
            try:
                race = race_parts(self.live, now, Ink(conf["colors"]))
            except (TypeError, ValueError, KeyError, AttributeError, IndexError) as e:
                print("nascar live changed shape? %r" % e, file=sys.stderr)
        self.racing = bool(race)

        state = _file("state.json") or {}
        if conf["cards"]["playing"]:
            state = with_jellyfin(state)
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
        if agenda.links() and (self.agenda_at is None or time.monotonic() - self.agenda_at > AGENDA_EVERY):
            self.agenda_at = time.monotonic()
            threading.Thread(target=agenda.refresh, daemon=True).start()
        self._outlook(alerts, now)
        kw = {"sign": sign, "stocks": self.stocks.data, "news": _file("news.json"), "home": home_now(now)}
        show = sign.get("show")
        if show and 0 <= now.timestamp() - show["at"] < 600:
            real = {c[0]: c[1] for c in reversed(all_cards(*args, **kw))}
            key = show["card"]
            parts = [("white", "")] if key == "clock" else real.get(key) or real.get(key + " 1") or styled(
                key, samples(now, Ink(conf["colors"])).get(key), conf) or (
                SCROLL_TEST if key == "test" else None)
            show = {**show, "parts": parts} if parts else None
        else:
            show = None
        return Now(face(state, now, Ink(conf["colors"]), signholiday.today(now, conf["sign_days"])), cards(*args, conf=conf, **kw), race, sign, conf, show,
                   [c for c in all_cards(*args, **kw) if base(c[0]) in together.ALERTS])


def with_jellyfin(state):
    """state.json is up to five minutes old, so ask Jellyfin itself. It's on
    this network and answers at once."""
    if not JELLYFIN_KEY:
        return state
    import jellyfin
    try:
        got = jellyfin.build(jellyfin.sessions(JELLYFIN_URL, JELLYFIN_KEY), None,
                             user=JELLYFIN_USER)
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        print("jellyfin: %r" % e, file=sys.stderr)
        return state
    return {**state, "jellyfin": got}


def home_now(now):
    """What the cards about the house need that isn't in state.json."""
    return {"events": agenda.events(now), "rooms": _file("homekit.json"), "power": _file("power.json")}


def face(state, now, ink=INK, holiday=None):
    """The clock, with the weather if the board's is recent, in the colors of
    the day if it's a holiday."""
    stamp = _when((state or {}).get("generated"))
    fresh = stamp and (now - stamp).total_seconds() < STATE_OLD
    wx = ((state or {}).get("weather") or {}) if fresh else {}
    code = wx.get("code")
    return clock_parts(wx.get("temp"), now, sky(code)[1] if code is not None else None,
                       ink, holiday and holiday[1])


def message_parts(message):
    """The words, after the sender's name when more than one guest has a link."""
    who = [("cyan" if message["color"] == "white" else "white", message["who"] + ": ")
           ] if message.get("who") else []
    parts = who + [(message["color"], message["text"] + GAP)]
    return dim(parts) if message.get("dim") else parts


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
    deck, race, show = n.deck, n.race, n.show
    messages = [m for m in signpage.messages(n.sign) if n.conf["guests"] or not m.get("from")]
    if low:
        deck = [(name, dim(parts), news) for name, parts, news in deck]
        race = race and (race[0], dim(race[1]))
        messages = [{**m, "dim": True} for m in messages]
        if show and show["card"] != "test":           # that one measures the full size
            show = {**show, "parts": dim(show["parts"])}
    pick = director.pick(now, clock, deck, race, messages, n.conf, show)
    key = pick[0]
    return second_half(pick, n.conf, ts, director.typing(key[1], pick[1], key[2], n.conf)
                       if key[0] in ("card", "show") else 0)


def alert_words(parts):
    """What an alert card says in full, for the Pixoo to show large."""
    if getattr(parts, "words", None):
        return [parts.words]
    return list(dict.fromkeys(t for t in (" ".join(text.split()) for _, text in parts or []) if t))


def companion(pick, n, ts, done=0):
    """What the Pixoo needs to go with what's on the sign. done:
    when the weather finishes typing itself. The Pixoo waits, then answers."""
    kind, cards, names, key = pick[0], [], [], repr(pick[:3])
    if kind in ("card", "news", "show"):
        names = pick[1].split("+")
        cards = [base(name) for name in names]
    elif kind == "race":
        cards, key = ["race"], repr(pick[1])          # the same until the flag changes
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
        words["message"] = [{"text": m["text"], "color": m["color"], "who": m.get("from", "")}
                            for m in signpage.messages(n.sign) if (m.get("from", ""), m["sent"]) == pick[1]]
    timer = next(iter(signtimer.live(n.sign, ts)), None)
    # The Pixoo counts the last seconds itself, whether or not the sign joins in.
    at = signholiday.midnight(dt.datetime.fromtimestamp(ts).astimezone()) if n.conf["pixoo_days"]["newyear"] else None
    if at:
        timer = {"name": str(at.year), "secs": signholiday.LAST, "ends": at.timestamp()}
        key = "party"
    return {"mode": n.conf["pixoo"], "off": kind == "off", "cards": cards, "id": key,
            "match": {c: n.conf["match"][c] for c in cards if c in n.conf["match"]},
            "solo": together.solo(n.conf), "also": [[c, n.conf["match"][c][1], w] for c, w in also.items()], "words": words, "look": pick[-1] in ("typed", "prompt") and "typed" or "",
            "after": done if pick[-1] in ("typed", "prompt") else 0,
            "timer": timer and {k: timer.get(k) for k in ("name", "secs", "ends")}, "party": bool(at)}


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
        known = {**{k: words for k, words, _ in CARDS}, "test": "Scroll test",
                 "stale": "Board not updating"}
        return " and ".join(dict.fromkeys(known.get(base(n), n) for n in key[1].split("+")))
    if kind == "message":
        who = key[1][0]
        return "Message from %s" % who if who else "Your message"
    return {"clock": "Clock", "race": "Live NASCAR race", "timer": "Timer", "off": "Dark", "party": "New Year's"}[kind]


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
    told, told_at = None, 0
    while True:
        rest = None
        try:
            now = dt.datetime.now().astimezone()
            n = sources.look(now)
            pick, parts, still = choose(n, now, director)
            key = pick + (n.conf["animate"],) if getattr(parts, "frames", None) else pick
            tell = companion(pick, n, time.time(), director.done)
            if tell != told or time.time() - told_at >= together.BEAT:
                told, told_at = tell, time.time()     # before the sign, which takes a while
                _save(together.FILE, {"at": told_at, **tell})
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
            if pick[-1] == "typed":         # leave the cursor blinking as soon as it's gone by
                rest = max(.1, min(rest, director.done - time.time()))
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
    if n.race:
        shown.append(("race", n.race[1], None))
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
