#!/usr/bin/env python3
"""
board.py — DirtCheck + BathroomReport on a Divoom Pixoo-64.

Four screens, drawn at 64x64 with a built-in pixel font (no font file,
no anti-aliasing):

  flag      track status, or the countdown to the next green flag
  sites     BathroomReport location count and today's scans
  trend     7-day scan sparkline
  queue     FlushPanel moderation backlog

Screens rotate. On Friday and Saturday evenings the flag screen takes
most of the dwell time; the rest of the week it's mostly BathroomReport.

  pip3 install pixoo pillow
  python3 board.py --preview out/    # render PNGs, no device needed
  python3 board.py --once            # push one frame (good for cron)
  python3 board.py --loop            # rotate forever (good for systemd)
"""

import argparse
import datetime as dt
import io
import math
import random
import json
import os
import sys
import time

import requests
from PIL import Image, ImageDraw

import pixoohome
import together

from config import (
    PIXOO_IP, LAT, LON, DIRTCHECK_BASE, DATA_DIR,
    PIHOLE_HOST, PIHOLE_PASSWORD, PIHOLE_TOKEN,
    SYS_MOUNTS, SYS_WAN_HOST, SYS_TAILSCALE, SYS_NET_EVERY,
    JELLYFIN_URL, JELLYFIN_KEY, JELLYFIN_USER,
    DAY_BRIGHTNESS, NIGHT_BRIGHTNESS, NIGHT_START, NIGHT_END,
    MORNING, RACE_DAYS, RACE_WINDOW,
)

# Radar frames for the wall display. Free, no key, attribution required.
RADAR_URL = "https://api.rainviewer.com/public/weather-maps.json"
RADAR_FRAMES = 10          # about the last 50 minutes at 5-minute steps

WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}"
    "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,wind_direction_10m"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
    "&forecast_days=4"
)
CALENDAR_URL = f"file://{DATA_DIR}/next.json"

# palette — same values as the wall dashboard
LOAM   = (28, 21, 18)
DUST   = (232, 220, 200)
SLATE  = (139, 122, 108)
RAIL   = (58, 44, 37)
SODIUM = (242, 167, 59)
GREEN  = (63, 163, 77)
RED    = (196, 52, 43)
YELLOW = (229, 195, 74)

# BathroomReport's own palette, from its stylesheet. The project screens use
# it so they read as a different place from the track and weather screens.

# flag states: bar color, bar text color, word
STATES = {
    "racing":  (GREEN,  LOAM,  "RACING"),
    "rained":  (RED,    DUST,  "RAINOUT"),
    "watch":   (YELLOW, LOAM,  "WATCH"),
    "standby": (LOAM,   SLATE, "STANDBY"),
}

DEMO_DIRT = {
    "state": "racing",
    "track": "ALBANY-SARATOGA",
    "town": "MALTA NY",
    "countdown": "2:48",
    "label": "HOT LAPS",
    "rows": [
        {"code": "AS",  "when": "NOW", "state": "racing", "prob": 5,
         "name": "Kids giveaway / weekly", "date": "2026-08-21"},
        {"code": "LV",  "when": "NOW", "state": "watch",  "prob": 45,
         "name": "Weekly + LaRochelle Memorial", "date": "2026-08-21"},
        {"code": "FON", "when": "NOW", "state": "rained", "prob": 85,
         "name": "Benjamin Moore Championship", "date": "2026-08-21"},
    ],
}

DEMO_WX = {
    "temp": 68, "feels": 66, "high": 84, "low": 61,
    "code": 1, "wind": 7, "rain": 20,
    "days": [("SAT", 84, 61, 80), ("SUN", 79, 58, 20), ("MON", 71, 55, 5)],
    "services": {"rows": [{"name": "BATHROOMREPORT", "up": False, "uptime": 87.1},
                          {"name": "JELLYFIN", "up": True, "uptime": 99.9},
                          {"name": "PI-HOLE", "up": True, "uptime": 100.0},
                          {"name": "INTERNET", "up": True, "uptime": 99.9}],
                 "total": 4, "up": 3, "down": ["BATHROOMREPORT"], "ok": False},
    "nascar": {"live": False, "venue": "RICHMOND",
        "podium": {"venue": "IOWA", "top": [("1","GIBBS"),("2","BELL"),("3","BLANEY")]},
        "rows": [
        {"label": "CUP", "when": "SAT 10:00", "net": "USA", "live": False},
        {"label": "XFN", "when": "SAT 7:30", "net": "CW", "live": False},
        {"label": "TRK", "when": "FRI 9:00", "net": "FS1", "live": False}]},
}

DEMO_CAL = {
    "title": "CREW HUDDLE",
    "where": "ERIE ST SITE",
    "time": "7:30",
    "minutes": 48,
    "more": 3,
}

DEMO_JF = {
    "playing": True, "title": "The Bear", "sub": "S3E5", "user": "Dave",
    "paused": False, "pct": 42, "art_id": None, "transcoding": False,
    "streams": 1, "watchers": 1,
    "movies": 812, "episodes": 6104, "series": 137,
}

DEMO_BATH = {
    "health": ("ok", "CLEAN"), "day": "2026-08-11",
    "users": 3, "sessions": 4, "views": 5, "delta": -1,
    "series": [9, 13, 12, 1, 2, 4, 4],
    "series_days": ["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-08",
                    "2026-08-09", "2026-08-10", "2026-08-11"],
    "new_users": 1, "errors": 0, "dead": 0, "bots": 1,
    "bot_share": 100, "engage": 62, "clarity_day": "2026-08-11",
    "week_sessions": 45, "top_source": "facebook.com", "top_sessions": 8,
    "signups": 1,
}

# ---------------------------------------------------------------- 3x5 font

_GLYPHS = """
A ### #.# ### #.# #.#
B ##. #.# ##. #.# ##.
C ### #.. #.. #.. ###
D ##. #.# #.# #.# ##.
E ### #.. ##. #.. ###
F ### #.. ##. #.. #..
G ### #.. #.# #.# ###
H #.# #.# ### #.# #.#
I ### .#. .#. .#. ###
J ..# ..# ..# #.# ###
K #.# #.# ##. #.# #.#
L #.. #.. #.. #.. ###
M #..# #### #### #..# #..#
N #..# ##.# #.## #..# #..#
O ### #.# #.# #.# ###
P ### #.# ### #.. #..
Q ### #.# #.# ### ..#
R ### #.# ##. #.# #.#
S ### #.. ### ..# ###
T ### .#. .#. .#. .#.
U #.# #.# #.# #.# ###
V #.# #.# #.# #.# .#.
W #..# #..# #### #### #..#
X #.# #.# .#. #.# #.#
Y #.# #.# .#. .#. .#.
Z ### ..# .#. #.. ###
0 ### #.# #.# #.# ###
1 .#. ##. .#. .#. ###
2 ### ..# ### #.. ###
3 ### ..# ### ..# ###
4 #.# #.# ### ..# ..#
5 ### #.. ### ..# ###
6 ### #.. ### #.# ###
7 ### ..# ..# ..# ..#
8 ### #.# ### #.# ###
9 ### #.# ### ..# ###
- ... ... ### ... ...
. ... ... ... ... .#.
, ... ... ... .#. #..
: ... .#. ... .#. ...
/ ..# ..# .#. #.. #..
! .#. .#. .#. ... .#.
% #.# ..# .#. #.. #.#
+ ... .#. ### .#. ...
° ##. #.# ##. ... ...
"""

FONT = {}
for _line in _GLYPHS.strip().splitlines():
    _ch, *_rows = _line.split(" ")
    FONT[_ch] = _rows
FONT[" "] = ["..."] * 5

GH = 5                 # every glyph is 5 rows; width varies (M/N/W are 4)
GAP = 1


def glyph(ch):
    return FONT.get(ch, FONT[" "])


def text_width(s, scale):
    if not s:
        return 0
    return (sum(len(glyph(c)[0]) + GAP for c in s.upper()) - GAP) * scale


def text_height(scale):
    return GH * scale


def draw_text(d, s, x, y, color, scale=1):
    cx = x
    for ch in s.upper():
        rows = glyph(ch)
        for ry, row in enumerate(rows):
            for rx, cell in enumerate(row):
                if cell == "#":
                    px, py = cx + rx * scale, y + ry * scale
                    d.rectangle([px, py, px + scale - 1, py + scale - 1], fill=color)
        cx += (len(rows[0]) + GAP) * scale


def draw_centered(d, s, y, color, scale=1, width=64):
    draw_text(d, s, (width - text_width(s, scale)) // 2, y, color, scale)


def fit_scale(s, max_scale, width=64, pad=2):
    for sc in range(max_scale, 0, -1):
        if text_width(s, sc) <= width - pad * 2:
            return sc
    return 1


def commas(n):
    return f"{n:,}"


# ---------------------------------------------------------------- sprites

# 11x11, drawn on the same grid as the font so they sit level with the type
SPRITES = {
"CLEAR": """
.....#.....
.#...#...#.
..#.....#..
....###....
...#####...
#..#####..#
...#####...
....###....
..#.....#..
.#...#...#.
.....#.....""",
"CLOUDY": """
...........
...........
....###....
..##...##..
.#.......#.
#.........#
#.........#
.#########.
...........
...........
...........""",
"RAIN": """
...........
....###....
..##...##..
.#.......#.
#.........#
.#########.
...........
..#..#..#..
.#..#..#...
..#..#..#..
.#..#..#...""",
"SNOW": """
...........
....###....
..##...##..
.#.......#.
#.........#
.#########.
...........
..#.#.#.#..
...#.#.#...
..#.#.#.#..
...........""",
"NASCAR": """
...........
.##..##..##
.##..##..##
##..##..##.
##..##..##.
.##..##..##
.##..##..##
##..##..##.
##..##..##.
...........
...........""",
"STORMS": """
...........
....###....
..##...##..
.#.......#.
#.........#
.#########.
.....###...
....##.....
...#####...
.....##....
....#......""",
}
SPRITE_W = 11


def draw_sprite(d, key, x, y, color):
    rows = SPRITES[key].strip("\n").split("\n")
    for ry, row in enumerate(rows):
        for rx, c in enumerate(row):
            if c == "#":
                d.point((x + rx, y + ry), fill=color)


# ---------------------------------------------------------------- chrome

BAR_H = 16
LABEL_Y = 58

WEATHER_STEP = 0.08      # target 12.5 fps; one motion unit per frame

MARQUEE_STEP = 0.22      # seconds between frames while a title scrolls
MARQUEE_PX = 2           # pixels per frame
MARQUEE_MAX = 34         # seconds; cap so one long title can't own the board
MARQUEE_X0, MARQUEE_X1 = 1, 63
SCRIM_TOP = 57           # poster shows above this; text row below

# bar text is drawn at one fixed scale so it never jitters between screens
BAR_SCALE = 2


def draw_bar(d, color, text, text_color, rule=False):
    d.rectangle([0, 0, 63, BAR_H], fill=color)
    if rule:
        d.line([0, BAR_H, 63, BAR_H], fill=SLATE)
    sc = min(BAR_SCALE, fit_scale(text, BAR_SCALE, pad=1))
    draw_centered(d, text, (BAR_H - text_height(sc)) // 2 + 1, text_color, sc)


def queue_bar(bath):
    """The bar always answers 'is there something happening'. On project
    screens that's whether the nightly analytics bake is healthy."""
    kind, word = bath["health"]
    if kind == "bad":
        return RED, DUST, word
    if kind == "stale":
        return YELLOW, LOAM, word
    return GREEN, LOAM, word


# WMO weather codes, collapsed to words short enough for the bar
def wx_word(code):
    """Four buckets. A wall board doesn't need drizzle-versus-showers; it
    needs to know whether water is falling."""
    if code in (0, 1):
        return "CLEAR"
    if code in (2, 3) or code in (45, 48):
        return "CLOUDY"
    if 71 <= code <= 77 or code in (85, 86):
        return "SNOW"
    if code >= 95:
        return "STORMS"
    if code >= 51:
        return "RAIN"
    return "CLEAR"


def wx_bar(wx):
    """Same question as every other bar: is something happening. Here that's
    whether the sky is about to interfere with anything."""
    word = wx_word(wx["code"])
    kind = sky_name(wx["code"])
    return {
        "clear":  ((250, 196, 64),  (28, 22, 16)),
        "cloudy": ((136, 146, 162), (22, 24, 30)),
        "rain":   ((92, 130, 178),  (240, 248, 255)),
        "snow":   ((176, 196, 220), (24, 30, 42)),
        "storms": ((250, 196, 64),  (28, 22, 16)),
        "night":  ((62, 52, 100),   (238, 234, 255)),
    }[kind] + (word,)


def cal_bar(cal):
    if cal["minutes"] is None:
        return LOAM, SLATE, "CLEAR"
    if cal["minutes"] <= 60:
        return SODIUM, LOAM, f"IN {cal['minutes']}M"
    return LOAM, SLATE, "NEXT UP"


def draw_footer(img, label, phase=0, color=SLATE):
    """Bottom row: whatever context the screen wants, centred. No clock —
    there are three of those in this room already. Long labels scroll rather
    than getting trimmed, so nothing is silently lost."""
    if not label:
        return
    _marquee(img, label, LABEL_Y, color, 1, phase)


def canvas():
    img = Image.new("RGB", (64, 64), LOAM)
    return img, ImageDraw.Draw(img)


def draw_unavailable(img, d, what, status):
    """One look for every dead source. Grey, never green — the eye reads
    colour before words, and green here would be a lie."""
    d.rectangle([0, 0, 63, BAR_H], fill=RAIL)
    word = {"OFFLINE": "OFFLINE", "STALE": "STALE",
            "UNKNOWN": "NO KEY"}.get(status, "UNKNOWN")
    draw_centered(d, word, 4, DUST, BAR_SCALE)
    draw_centered(d, what, 28, SLATE, 1)
    draw_centered(d, "NO DATA" if status != "STALE" else "LAST KNOWN",
                  40, SLATE, 1)
    return img


def stale_note(status):
    """Footer text that admits what the screen is actually showing."""
    return "" if status == "OK" else status


HERO_CLOUD = ["......####......", "....########....", "..###########...",
              ".##############.", "################", "################",
              "################", ".##############."]

HI_INK = (255, 186, 84)          # daily high
LO_INK = (120, 186, 255)         # daily low / wet
WET_INK = (120, 186, 255)


def hero_cloud(d, x, y, col):
    for r, row in enumerate(HERO_CLOUD):
        for c, ch in enumerate(row):
            if ch == "#":
                d.point((x + c, y + r), fill=col)


def hero_sun(d, cx, cy, col, phase):
    """Disc plus eight rays that rotate slowly — the only motion a clear sky
    has to offer, and enough to show the board is alive."""
    d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=col)
    for i in range(8):
        a = i * math.pi / 4 + phase * 0.04
        for t in (9, 10):
            d.point((round(cx + math.cos(a) * t), round(cy + math.sin(a) * t)),
                    fill=col)


def dotted_rule(d, y, col=(96, 102, 128)):
    """Cheaper on the eye than a solid line at this size."""
    for x in range(1, 63, 2):
        d.point((x, y), fill=col)


def marquee_at(img, text, y, col, scale, phase, x0=1, x1=63):
    """Scroll text through a window, preserving whatever is behind it."""
    win, w = x1 - x0, text_width(text, scale)
    if w <= win:
        draw_text(ImageDraw.Draw(img), text, x0, y, col, scale)
        return
    h = text_height(scale)
    strip = img.crop((x0, y, x1, y + h))
    sd = ImageDraw.Draw(strip)
    gap = 6 * scale
    span = w + gap
    off = phase % span
    draw_text(sd, text, -off, 0, col, scale)
    draw_text(sd, text, -off + span, 0, col, scale)
    img.paste(strip, (x0, y))


# ------------------------------------------------------------ atmosphere

# Each track keeps the same colour everywhere, so you find yours by colour
# before you read the letters.
TRACK_INK = {"AS": (86, 198, 255), "LV": (255, 122, 92), "FON": (168, 230, 110)}

# Sky behind the weather screen. The background says the weather before any
# text does.
SKIES = {
    "clear":  ((32, 74, 132), (108, 152, 196)),
    "cloudy": ((66, 74, 88),  (132, 140, 156)),
    "rain":   ((22, 34, 52),  (66, 84, 106)),
    "snow":   ((48, 56, 76),  (104, 114, 136)),
    "storms": ((28, 28, 44),  (72, 68, 100)),
    "night":  ((8, 10, 34),   (48, 36, 76)),
}

TEMP_STOPS = [(10, (120, 170, 255)), (32, (150, 205, 255)), (55, (190, 235, 215)),
              (72, (255, 232, 150)), (88, (255, 158, 80)), (100, (255, 92, 72))]


def temp_ink(f):
    """Cold reads blue, hot reads red. The number carries its own meaning
    before you've focused on the digits."""
    try:
        f = float(f)
    except (TypeError, ValueError):
        return DUST
    if f <= TEMP_STOPS[0][0]:
        return TEMP_STOPS[0][1]
    for (a, ca), (b, cb) in zip(TEMP_STOPS, TEMP_STOPS[1:]):
        if f <= b:
            t = (f - a) / (b - a)
            return tuple(round(x + (y - x) * t) for x, y in zip(ca, cb))
    return TEMP_STOPS[-1][1]


def sky(name):
    top, bot = SKIES.get(name, SKIES["clear"])
    img = Image.new("RGB", (64, 64))
    d = ImageDraw.Draw(img)
    for y in range(64):
        t = y / 63
        d.line([0, y, 63, y],
               fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bot)))
    return img, d


def sky_name(code, hour=None):
    """Open-Meteo weather code -> which sky. Night wins over clear, because a
    blue noon sky at 11pm looks broken."""
    hour = dt.datetime.now().hour if hour is None else hour
    dark = hour >= NIGHT_START or hour < NIGHT_END
    if code in (95, 96, 99):
        return "storms"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (51, 53, 55, 61, 63, 65, 80, 81, 82):
        return "rain"
    if dark:
        return "night"
    if code in (2, 3, 45, 48):
        return "cloudy"
    return "clear"


def precip(d, kind, phase, seed=7):
    """Falling weather. Drops at three speeds so it reads as depth rather
    than a marching grid."""
    rnd = random.Random(seed)
    if kind in ("rain", "storm"):
        heavy = kind == "storm"
        count = 46 if heavy else 24
        speeds = (4, 5, 7) if heavy else (2, 3, 4)
        length = 4 if heavy else 2
        ink = (176, 206, 245) if heavy else (150, 190, 235)
        for _ in range(count):
            x, y0, sp = rnd.randrange(64), rnd.randrange(64), rnd.choice(speeds)
            y = (y0 + phase * sp) % 84 - 10
            if y > BAR_H:
                # storm rain slants, which sells wind without drawing any
                dx = 1 if heavy else 0
                d.line([x, y, x + dx, y + length], fill=ink)
    elif kind == "snow":
        for _ in range(28):
            x0, y0, sp = rnd.randrange(64), rnd.randrange(64), rnd.choice((1, 2))
            y = (y0 + phase * sp) % 78 - 8
            x = (x0 + math.sin((y + x0) / 7) * 2) % 64
            if y > BAR_H:
                d.point((x, y), fill=(255, 255, 255))
    elif kind == "night":
        for _ in range(20):
            x, y = rnd.randrange(64), rnd.randrange(BAR_H + 2, 62)
            tw = (math.sin((phase + x * 7) / 6) + 1) / 2
            v = round(110 + 130 * tw)
            d.point((x, y), fill=(v, v, 255))


STRIKE_EVERY = 17          # frames between strikes
STRIKE_FRAMES = 3          # how long a bolt stays lit


def bolt_path(rnd, x, top, bottom):
    """A jagged descent. Each segment steps down and jinks sideways, which is
    what makes it read as lightning rather than a scribble."""
    pts, y = [(x, top)], top
    while y < bottom:
        y += rnd.randint(4, 8)
        x += rnd.choice((-5, -4, -3, 3, 4, 5))
        pts.append((max(2, min(61, x)), min(y, bottom)))
    return pts


def draw_lightning(d, phase, top=BAR_H + 1, bottom=43):
    """Bolts behind the numbers rather than a full-panel flash. On an LED
    matrix in a dark room, blanking the whole thing to white is genuinely
    unpleasant; a bolt reads as a storm without lighting up the room."""
    if phase % STRIKE_EVERY >= STRIKE_FRAMES:
        return False

    strike = phase // STRIKE_EVERY
    rnd = random.Random(strike * 977)
    age = phase % STRIKE_EVERY                     # 0,1,2 — fades as it goes
    core = [(255, 255, 240), (226, 232, 255), (150, 168, 220)][age]
    halo = [(120, 134, 190), (86, 98, 150), (56, 64, 104)][age]

    for _ in range(rnd.choice((1, 1, 2))):
        pts = bolt_path(rnd, rnd.randrange(10, 54), top,
                        rnd.randint(30, bottom))
        d.line(pts, fill=halo, width=3)
        d.line(pts, fill=core, width=1)
        if len(pts) > 3 and rnd.random() < 0.7:     # a fork off the main bolt
            i = rnd.randrange(1, len(pts) - 1)
            fork = bolt_path(rnd, pts[i][0], pts[i][1],
                             min(pts[i][1] + 10, bottom))
            d.line(fork, fill=core, width=1)
    return True


def checker_flanks(d, word, phase, bar_color):
    """Checkers either side of the word, marching outward. Under the text
    they destroy it; on the flanks they read as a flag and stay legible."""
    tw = text_width(word, BAR_SCALE)
    x0 = (64 - tw) // 2
    dark = tuple(round(v * 0.45) for v in bar_color)

    # Both flanks get the same width, snapped to the 4px checker grid. Left
    # ran to x0-3 and right to the panel edge, which left 8px one side and 5
    # the other — enough to make a centred word look shifted.
    fw = max(0, ((x0 - 2) // 4) * 4)
    for span in (range(0, fw, 4), range(64 - fw, 64, 4)):
        for x in span:
            for y in range(0, BAR_H + 1, 4):
                on = ((x // 4) + (y // 4) + phase // 3) % 2 == 0
                d.rectangle([x, y, x + 3, min(y + 3, BAR_H)],
                            fill=(248, 248, 248) if on else dark)


def draw_car(d, phase):
    """A little stock car on a dashed track along the bottom row."""
    road = 63
    d.line([0, road, 63, road], fill=RAIL)
    for x in range(-((phase * 3) % 12), 64, 12):
        d.line([x, road, x + 5, road], fill=SLATE)

    # six pixels tall, so the track rows above it stay untouched
    cx = (phase * 2) % 84 - 18
    d.rectangle([cx, road - 3, cx + 12, road - 1], fill=(228, 62, 58))
    d.rectangle([cx + 3, road - 5, cx + 8, road - 3], fill=(46, 40, 58))
    d.point((cx + 2, road), fill=(22, 20, 28))
    d.point((cx + 10, road), fill=(22, 20, 28))


def _marquee(img, text, y, color, scale, phase,
             x0=MARQUEE_X0, x1=MARQUEE_X1):
    """Scroll long text through a window without spilling past its edges.

    Drawn onto a crop of the panel rather than the panel itself, so the poster
    behind it survives and the clipping is free.
    """
    win = x1 - x0
    w = text_width(text, scale)
    h = text_height(scale)

    if w <= win:
        draw_text(ImageDraw.Draw(img), text,
                  x0 + (win - w) // 2, y, color, scale)
        return

    strip = img.crop((x0, y, x1, y + h))
    sd = ImageDraw.Draw(strip)
    gap = 6 * scale
    span = w + gap
    off = phase % span
    draw_text(sd, text, -off, 0, color, scale)
    draw_text(sd, text, -off + span, 0, color, scale)   # wrap seam
    img.paste(strip, (x0, y))


def marquee_span(text, scale=1):
    """Pixels in one full loop, including the gap between repeats."""
    return text_width(text, scale) + 6 * scale


def scrolling_text(name, dirt, bath, wx):
    """What each screen would scroll, and at what scale and window width.
    Returns None when a screen has nothing that could overflow."""
    if name == "jellyfin":
        return jf_line(bath), 1, MARQUEE_X1 - MARQUEE_X0
    if name == "nascar":
        nc = wx.get("nascar") or {}
        return nc.get("venue", ""), BAR_SCALE, 62 - (2 + SPRITE_W + 3)
    if name == "weather":
        return f"{wx['rain']}% RAIN  {wx['wind']} MPH", 1, MARQUEE_X1 - MARQUEE_X0
    if name == "flag":
        return dirt.get("label", ""), 1, MARQUEE_X1 - MARQUEE_X0
    return None


def is_animated(name, dirt, bath, wx):
    """Screens that move on their own, independently of scrolling text.
    Weather moves whenever there's something to see in the sky; the flag
    screen moves only when a track is actually green."""
    if name == "podium":
        rows, _ = race_order(wx.get("nascar") or {})
        return len(rows) * ORDER_ROW_H > 64 - ORDER_TOP
    if name == "weather":
        return sky_name(wx.get("code", 0)) in ("rain", "snow", "storms", "night")
    if name == "flag":
        return dirt.get("status") == "OK" and dirt.get("state") not in (
            "standby", "unknown")
    return False


def needs_marquee(name, dirt, bath, wx):
    got = scrolling_text(name, dirt, bath, wx)
    if not got:
        return False
    text, scale, window = got
    return text_width(text, scale) > window


def marquee_seconds(text, scale, floor):
    """Run for one whole cycle where it fits in a sane dwell, so you see the
    title rather than a third of it. Capped, or a very long name would hold
    the board hostage."""
    cycle = marquee_span(text, scale) / (MARQUEE_PX / MARQUEE_STEP)
    return min(max(cycle, floor), MARQUEE_MAX)


PHOTO_DIR = "photos"
_photo_at = [0]


def photo_list():
    """Uploaded photos, already sized to 64x64 by the control panel.

    .gif entries are animated — screen_photo() returns a list of frames for
    those instead of a single Image, and push() forwards a list straight to
    push_frames() rather than push_image().
    """
    try:
        d = os.path.join(DATA_DIR, PHOTO_DIR)
        return sorted(f for f in os.listdir(d)
                       if f.endswith(".png") or f.endswith(".gif"))
    except OSError:
        return []


def screen_photo(dirt, bath, wx, cal, phase=0):
    """One uploaded photo, full bleed — or one animated loop's frames.

    The control panel does the resizing (and, for animated uploads, the
    frame extraction) on upload, so this is a file read rather than image
    work inside the display loop. Advances one photo each time the screen
    comes round.
    """
    shots = photo_list()
    img, d = canvas()
    if not shots:
        draw_centered(d, "NO PHOTOS", 28, SLATE, 1)
        return img
    pick = shots[_photo_at[0] % len(shots)]
    try:
        if pick.endswith(".gif"):
            src = Image.open(os.path.join(DATA_DIR, PHOTO_DIR, pick))
            # Read the encoded per-frame duration rather than assuming the
            # 8fps this session's generator used — anything that ever lands
            # in this folder some other way still plays at its own speed
            # instead of silently wrong.
            speed_ms = max(20, src.info.get("duration", 125))
            frames = []
            try:
                while True:
                    frames.append(src.convert("RGB").copy())
                    src.seek(src.tell() + 1)
            except EOFError:
                pass
            return (frames, speed_ms) if frames else img   # empty/unreadable gif falls through
        img.paste(Image.open(os.path.join(DATA_DIR, PHOTO_DIR, pick))
                  .convert("RGB"), (0, 0))
    except Exception:
        draw_centered(d, "BAD PHOTO", 28, SLATE, 1)
    return img


def screen_radar(dirt, bath, wx, cal, phase=0):
    """The pre-composed radar loop, or a plain status card while there's
    nothing to show yet.

    All the actual work — tile fetch, mosaic, downsample, echo distance —
    happens once per poll in fetch_radar_pixoo(), not here. This just reads
    the result, matching screen_photo()'s pattern of returning a plain
    Image for the single-frame case and (frames, speed_ms) for the
    animated one, which push() already knows how to tell apart.
    """
    pr = wx.get("radar_pixoo")
    if pr and pr.get("frames"):
        return (pr["frames"], pr.get("speed_ms", 550))
    img, d = canvas()
    draw_bar(d, SLATE, "RADAR", DUST)
    draw_centered(d, "WAITING ON", 30, SLATE, 1)
    draw_centered(d, "FIRST FETCH", 40, SLATE, 1)
    return img


def screen_services(dirt, bath, wx, cal, phase=0):
    """Service health. Green bar and a count when everything answers; red bar
    naming what died when it doesn't — the failures are what you'd walk over
    to read, so they sort to the top."""
    svc = wx.get("services") or {}
    img, d = canvas()

    if svc.get("offline") or not svc.get("rows"):
        why = svc.get("reason") or "NO ANSWER"
        draw_bar(d, RAIL, "NO KUMA", DUST)
        if why == "NO MONITORS":
            draw_centered(d, "STATUS PAGE", 26, SLATE, 1)
            draw_centered(d, "HAS NO", 34, SLATE, 1)
            draw_centered(d, "MONITORS", 42, SLATE, 1)
        else:
            draw_centered(d, "NO ANSWER ON", 26, SLATE, 1)
            draw_centered(d, ":3001", 34, SLATE, 1)
            draw_centered(d, "CHECK SERVICE", 42, SLATE, 1)
        return img

    rows, down = svc["rows"], svc.get("down") or []
    if down:
        draw_bar(d, RED, "%d DOWN" % len(down) if len(down) > 1 else "DOWN", DUST)
    else:
        draw_bar(d, GREEN, "ALL UP", LOAM)

    # Every monitor, every time. The count alone was quicker to read but told
    # you nothing you couldn't get from the LED being green, and the whole
    # point of walking past this thing is seeing what's on it.
    #
    # Seven rows at a 6px pitch fill 18..60, so the footer is dropped when
    # everything fits — its only job here was carrying the count, which the
    # bar already has. Past FIT rows the footer comes back to say how many
    # are hidden, and failures sort first so they're never the hidden ones.
    FIT = 7
    over = len(rows) - FIT
    shown = rows[:FIT - 1] if over > 0 else rows[:FIT]

    y = 19
    for r in shown:
        dot = SLATE if r.get("unknown") else (GREEN if r["up"] else RED)
        d.rectangle([0, y, 2, y + 4], fill=dot)
        # Down names go bright, up names stay quiet — the eye lands on trouble
        # before it reads a word.
        draw_text(d, r["name"][:14], 5, y, SLATE if r["up"] else DUST, 1)
        y += 6

    if over > 0:
        draw_footer(img, "+%d MORE" % (over + 1), phase)
    return img


# ---------------------------------------------------------------- screens

FLAG_INK = {"racing": (60, 206, 104), "watch": (238, 200, 60),
            "rained": (226, 72, 68), "rain": (226, 72, 68),
            "dark": (96, 92, 104), "standby": (96, 92, 104)}


def race_date(rows):
    """The date the board is talking about — the soonest race among the
    tracks, not today, so a Thursday still says FRI AUG 21."""
    dates = sorted(r["date"] for r in rows if r.get("date"))
    if not dates:
        return ""
    y, m, d = (int(x) for x in dates[0].split("-"))
    return dt.date(y, m, d).strftime("%a %b %-d").upper()


def screen_flag(dirt, bath, wx, cal, phase=0):
    """Three tracks: status colour, rain chance, and what's running.

    Start times are deliberately absent — you know when your tracks go green.
    What you don't know is whether it's on and whether it'll rain, so those
    get the space instead.
    """
    img, d = canvas()
    status = dirt.get("status", "OK")
    if status in ("OFFLINE", "UNKNOWN") or not dirt.get("rows"):
        return draw_unavailable(img, d, "DIRTCHECK", status)

    rows = dirt["rows"][:3]
    head = race_date(rows) or "NO RACES"
    draw_text(d, head, 1, 0, RAIL if status == "STALE" else SODIUM, 1)
    if status == "STALE":
        draw_text(d, "STALE", 62 - text_width("STALE", 1), 0, SODIUM, 1)
    dotted_rule(d, 6, RAIL)

    y = 8
    for r in rows:
        st = r.get("state", "dark")
        col = FLAG_INK.get(st, FLAG_INK["dark"])
        dark = st in ("dark", "standby")

        d.rectangle([0, y, 6, y + 15], fill=col)
        draw_text(d, r["code"], 10, y, SLATE if dark else DUST, 2)

        prob = r.get("prob")
        if prob is not None:
            ps = "%d%%" % prob
            draw_text(d, ps, 62 - text_width(ps, 2), y,
                      SLATE if dark else col, 2)

        # The event name only moves on a track that's actually running —
        # three scrolling lines at once is noise, not information.
        label = r.get("name") or ("" if dark else r.get("when", ""))
        if label:
            if dark:
                draw_text(d, label[:13], 10, y + 11, SLATE, 1)
            else:
                marquee_at(img, label.upper(), y + 11, SLATE, 1, phase, 10, 63)
                d = ImageDraw.Draw(img)
        elif dark:
            draw_text(d, r.get("when", ""), 10, y + 11, SLATE, 1)

        y += 19
        if y < 60:
            dotted_rule(d, y - 2, RAIL)
    return img


def screen_weather(dirt, bath, wx, cal, phase=0):
    """Hero icon and temperature up top, hi/lo under it, three days below.

    No header bar: it cost a quarter of the panel to say one word the icon
    already says. Rain chance only prints in blue when it's 30% or more —
    "5%" on a clear Monday is noise, and a number appearing is the signal.
    """
    status = wx.get("status", "OK")
    if status in ("OFFLINE", "UNKNOWN") or "temp" not in wx:
        return draw_unavailable(*canvas(), "WEATHER", status)

    kind = sky_name(wx.get("code", 0))
    img, d = canvas()

    if kind == "storms":
        draw_lightning(d, phase, top=1, bottom=30)
    precip(d, "storm" if kind == "storms" else kind, phase)

    col = {"clear": (255, 214, 110), "cloudy": (200, 208, 228),
           "rain": (172, 198, 234), "snow": (230, 240, 255),
           "storms": (192, 198, 232), "night": (206, 212, 240)}[kind]
    if kind == "clear":
        hero_sun(d, 13, 13, col, phase)
    elif kind == "night":
        d.ellipse([7, 7, 19, 19], fill=col)
        d.ellipse([4, 4, 15, 15], fill=LOAM)      # crescent
    else:
        hero_cloud(d, 4, 6, col)

    big = str(wx["temp"])
    draw_text(d, big, 61 - text_width(big, 4), 2, DUST, 4)

    hi, lo = wx.get("high"), wx.get("low")
    if hi is not None:
        draw_text(d, str(hi), 27, 24, HI_INK, 2)
    if lo is not None:
        draw_text(d, str(lo), 47, 24, LO_INK, 2)

    dotted_rule(d, 34)

    for i, day in enumerate(wx.get("days", [])[:3]):
        name, dhi, dlo = day[0], day[1], day[2]
        prob = day[3] if len(day) > 3 else None
        cx = 11 + i * 21
        draw_text(d, name, cx - text_width(name, 1) // 2, 38, SLATE, 1)
        hs, ls = str(dhi), str(dlo)
        draw_text(d, hs, cx - text_width(hs, 1) - 1, 46, HI_INK, 1)
        draw_text(d, ls, cx + 2, 46, LO_INK, 1)
        if prob is not None:
            ps = "%d%%" % prob
            draw_text(d, ps, cx - text_width(ps, 1) // 2, 55,
                      WET_INK if prob >= 30 else SLATE, 1)

    if stale_note(status):
        draw_text(d, "STALE", 1, 1, SODIUM, 1)
    return img


def jf_line(jf):
    """Title, episode and watcher on one line — the same row the clock uses
    on every other screen."""
    return "  ".join(x for x in (jf.get("title", ""),
                                 jf.get("sub", ""),
                                 jf.get("user", "")) if x).upper()


def screen_jellyfin(dirt, bath, wx, cal, phase=0):
    """Poster art gets everything above the footer row. The text sits exactly
    where the clock sits on the other screens, on a thin scrim — an outline
    instead reads as a black blob around each glyph at this size.
    """
    jf = bath              # the jellyfin bag rides in the same slot
    img, d = canvas()
    art = jf.get("art")

    if art is not None:
        img.paste(art, (0, 0))
        strip = Image.new("RGB", (64, 64 - SCRIM_TOP), LOAM)
        img.paste(Image.blend(img.crop((0, SCRIM_TOP, 64, 64)), strip, 0.82),
                  (0, SCRIM_TOP))
    else:
        draw_centered(d, "JELLYFIN", 26, SLATE, 2)

    _marquee(img, jf_line(jf), LABEL_Y, DUST, 1, phase)
    d = ImageDraw.Draw(img)

    # progress runs along the very bottom edge, full width
    pct = jf.get("pct")
    if pct is not None:
        d.line([0, 63, 63, 63], fill=RAIL)
        d.line([0, 63, int(63 * pct / 100), 63],
               fill=SLATE if jf.get("paused") else SODIUM)
    return img


ORDER_TOP = 20
ORDER_ROW_H = 9
ORDER_STEP = 1             # animation frames per vertical pixel


_race_at = [0]            # advances once per Race field visit


def race_candidates(nc):
    """Prefer live races; otherwise cycle available grids and results."""
    fields = [f for f in nc.get("race_fields") or [] if f.get("rows")]
    if fields:
        live = [f for f in fields if f.get("state") == "in"]
        return live or fields
    fld = nc.get("field") or {}
    pod = nc.get("podium") or {}
    rows = fld.get("rows") or [list(row) + [""] for row in pod.get("top", [])]
    return [{**(fld if fld.get("rows") else pod), "series": "CUP", "rows": rows}] if rows else []


def race_order(nc):
    """Selected series, with compatibility for older Cup-only data."""
    fields = race_candidates(nc)
    if not fields:
        return [], {}
    field = fields[_race_at[0] % len(fields)]
    return field["rows"], field


def order_span(rows):
    return len(rows) * ORDER_ROW_H + ORDER_ROW_H


def screen_podium(dirt, bath, wx, cal, phase=0):
    """Fixed compact context above a clipped, vertically scrolling field."""
    rows, info = race_order(wx.get("nascar") or {})
    img, d = canvas()
    # The large coloured header is gone. Context never moves with the field.
    venue = info.get("series", "CUP") + " " + (info.get("venue") or "")
    while text_width(venue, 1) > 62:
        venue = venue[:-1]
    draw_centered(d, venue, 2, SODIUM, 1)
    label = info.get("label") or "Last race"
    if info.get("kind") == "result":
        label = "FINISH ORDER"
    draw_centered(d, label.upper(), 11, SLATE, 1)
    d.line([1, 18, 62, 18], fill=RAIL)
    if not rows:
        draw_centered(d, "NO ORDER", 36, SLATE, 1)
        return img

    height = 64 - ORDER_TOP
    panel = Image.new("RGB", (64, height), LOAM)
    pd = ImageDraw.Draw(panel)
    moving = len(rows) * ORDER_ROW_H > height
    span = order_span(rows)
    offset = (phase // (MARQUEE_PX * ORDER_STEP)) % span if moving else 0
    for base in ((-offset, span - offset) if moving else (0,)):
        for i, row in enumerate(rows):
            pos, name = str(row[0]), str(row[1])
            y = base + i * ORDER_ROW_H
            if y + GH <= 0 or y >= height:
                continue
            draw_text(pd, pos, 1, y, SODIUM, 1)
            # Keep the rank and as much of the driver's name as fits.
            while text_width(name, 1) > 50:
                name = name[:-1]
            draw_text(pd, name, 13, y, DUST, 1)
    img.paste(panel, (0, ORDER_TOP))
    return img


def screen_nascar(dirt, bath, wx, cal, phase=0):
    """All three national series as rows: when the next race is and what
    channel. Same row grammar as the dirt tracks, so the eye already knows
    how to read it."""
    nc = wx.get("nascar") or {}
    rows = nc.get("rows") or []
    img, d = canvas()

    if not rows:
        draw_bar(d, LOAM, "NASCAR", SLATE, rule=True)
        draw_centered(d, "NO DATA", 32, SLATE, 1)
        return img

    # bar carries the weekend's track, or LIVE when anything is running
    if nc.get("live"):
        d.rectangle([0, 0, 63, BAR_H], fill=GREEN)
        word, ink = "LIVE", LOAM
    else:
        d.rectangle([0, 0, 63, BAR_H], fill=SODIUM)
        word, ink = nc.get("venue") or "NASCAR", LOAM
    # Sprite stays put; the track name scrolls in the space beside it rather
    # than shrinking to illegibility or getting clipped.
    draw_sprite(d, "NASCAR", 2, 3, ink)
    _marquee(img, word, 4, ink, BAR_SCALE, phase,
             x0=2 + SPRITE_W + 3, x1=62)
    d = ImageDraw.Draw(img)

    # one row per series: label left, network right, time filling the middle
    y = 22
    for r in rows[:3]:
        live = r.get("live")
        draw_text(d, r["label"], 1, y, DUST if live else SLATE, 1)

        net = r.get("net", "")
        if net:
            draw_text(d, net, 63 - text_width(net, 1), y, SODIUM, 1)

        when = r.get("when", "")
        lx = 1 + text_width(r["label"], 1) + 2
        rx = 63 - (text_width(net, 1) + 2 if net else 0)
        draw_text(d, when, lx + max(0, (rx - lx - text_width(when, 1)) // 2),
                  y, GREEN if live else DUST, 1)
        y += 12

    return img


# ---------------------------------------------------------------- starlink
#
# Polar sky plot: rim is the horizon, centre is straight up, north at the
# top, east to the right — the sky as you'd see it lying on your back with
# your head to the north. About a minute of motion loops on the device itself,
# the same way the radar does, so it's one burst of POSTs per visit rather
# than a frame every 200ms for the whole dwell.

SKY_BG    = (6, 8, 20)
SKY_RIM   = (54, 66, 110)
SKY_DISH  = (40, 52, 92)          # 25° ring: inside it is what the dish uses
SKY_BAR   = (26, 38, 78)
SKY_INK   = (200, 215, 255)
SAT_LIT   = (240, 244, 255)       # in sunlight
SAT_DARK  = (70, 96, 170)         # in Earth's shadow
ISS_INK   = (255, 196, 64)
SKY_FOOT  = (120, 134, 180)

SKY_CX, SKY_CY, SKY_R = 32, 38, 21
SKY_FRAMES = 20                   # under the device's ~60-frame ceiling
SKY_STEP = 4                      # seconds of sky per frame: 80s per loop
SKY_SPEED_MS = 200                # so the loop plays at roughly 20x
SKY_TRAIL = 2                     # earlier frames drawn fading behind


def _sky_xy(az, el):
    """Azimuth/elevation arrays to pixel arrays. Linear in elevation, which
    gives the rim more room than an equal-area plot would — and the rim is
    where most of them are."""
    rr = SKY_R * (90.0 - el) / 90.0
    a = [math.radians(x) for x in az]
    xs = [round(SKY_CX + r * math.sin(t)) for r, t in zip(rr, a)]
    ys = [round(SKY_CY - r * math.cos(t)) for r, t in zip(rr, a)]
    return xs, ys


def _sky_base(got):
    img = Image.new("RGB", (64, 64), SKY_BG)
    d = ImageDraw.Draw(img)
    if got["iss_up"]:
        draw_bar(d, ISS_INK, "ISS UP", LOAM)
    else:
        draw_bar(d, SKY_BAR, "%d UP" % got["up"], SKY_INK)

    # dotted 25° ring, then the horizon
    rd = SKY_R * (90 - 25) / 90
    for deg in range(0, 360, 6):
        t = math.radians(deg)
        d.point((round(SKY_CX + rd * math.sin(t)), round(SKY_CY - rd * math.cos(t))),
                fill=SKY_DISH)
    d.ellipse([SKY_CX - SKY_R, SKY_CY - SKY_R, SKY_CX + SKY_R, SKY_CY + SKY_R],
              outline=SKY_RIM)
    draw_text(d, "N", SKY_CX - 1, SKY_CY - SKY_R + 2, SKY_RIM, 1)

    # Bottom corners sit outside the circle. Left is what the dish could
    # use; right, after dark, is how many you could actually see.
    draw_text(d, "DISH %d" % got["dish"], 1, LABEL_Y, SKY_FOOT, 1)
    right = ("OLD" if got.get("status") == "OLD"
             else "VIS %d" % got["visible"] if got["dark"] else "")
    if right:
        draw_text(d, right, 63 - text_width(right, 1), LABEL_Y, SKY_FOOT, 1)
    return img


def _fade(col, k):
    """k=1 is one frame back. Linear toward the sky, not toward black, so a
    trail never reads as a separate darker dot."""
    f = 1 - k / (SKY_TRAIL + 1)
    return tuple(int(b + (c - b) * f * 0.6) for c, b in zip(col, SKY_BG))


def screen_starlink(dirt, bath, wx, cal, phase=0):
    """Every Starlink satellite above the house, moving. Computed here rather
    than in fetch() because positions are only true for the moment they're
    shown; the elements behind them are fetched twice a day."""
    import starlink
    try:
        got = starlink.sky(DATA_DIR, LAT, LON, frames=SKY_FRAMES, step=SKY_STEP)
    except Exception as e:
        print(f"starlink failed ({e})", file=sys.stderr)
        got = None
    if not got:
        img, d = canvas()
        return draw_unavailable(img, d, "STARLINK", starlink.status(DATA_DIR))

    base = _sky_base(got)
    pts = []
    for fr in got["frames"]:
        xs, ys = _sky_xy(fr["az"], fr["el"])
        cols = [ISS_INK if i else (SAT_LIT if l else SAT_DARK)
                for l, i in zip(fr["lit"], fr["iss"])]
        pts.append((xs, ys, cols, fr["iss"]))

    frames = []
    for k in range(len(pts)):
        img = base.copy()
        px = img.load()
        for back in range(min(SKY_TRAIL, k), 0, -1):
            xs, ys, cols, _ = pts[k - back]
            for x, y, c in zip(xs, ys, cols):
                px[x, y] = _fade(c, back)
        xs, ys, cols, iss = pts[k]
        for x, y, c, i in zip(xs, ys, cols, iss):
            px[x, y] = c
            if i:                     # the ISS gets a plus, it earned it
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if 0 <= x + dx < 64 and 17 <= y + dy < 64:
                        px[x + dx, y + dy] = c
        frames.append(img)
    return (frames, SKY_SPEED_MS)


def screen_agenda(dirt, bath, wx, cal, phase=0):
    return pixoohome.today_screen(sys.modules[__name__], DATA_DIR, dt.datetime.now().astimezone())


def screen_pi(dirt, bath, wx, cal, phase=0):
    return pixoohome.pi_screen(sys.modules[__name__], wx.get("sysnet"))


def screen_power(dirt, bath, wx, cal, phase=0):
    now = dt.datetime.now().astimezone()
    return pixoohome.signpower.screen(sys.modules[__name__], pixoohome.power_now(DATA_DIR, now), now)


def screen_holiday(dirt, bath, wx, cal, phase=0):
    return pixoohome.holiday_screen(sys.modules[__name__], pixoohome.holiday_now(DATA_DIR, dt.datetime.now()))


SCREENS = {
    "flag": screen_flag,
    "weather": screen_weather,
    "jellyfin": screen_jellyfin,
    "nascar": screen_nascar,
    "podium": screen_podium,
    "photo": screen_photo,
    "services": screen_services,
    "radar": screen_radar,
    "starlink": screen_starlink,
    "agenda": screen_agenda,
    "pi": screen_pi,
    "holiday": screen_holiday,
    "power": screen_power,
}


# ---------------------------------------------------------------- rotation

def is_race_night(now=None):
    now = now or dt.datetime.now()
    return now.weekday() in RACE_DAYS and RACE_WINDOW[0] <= now.hour < RACE_WINDOW[1]


def poll_secs(now=None):
    """How often to re-fetch. A rainout called at 5:55 shouldn't wait five
    minutes to reach the wall, so race nights poll hard."""
    return 60 if is_race_night(now) else 300


SCREENS_FILE = "screens.json"


def settings():
    """Everything the control panel can change, read fresh each rotation.

    Any failure returns defaults rather than raising. A settings file should
    never be able to stop the board — that is the whole reason the panel runs
    as a separate process in the first place.
    """
    d = {"screens": None, "pin": None, "brightness": "auto",
         "dwell": {}, "race_scroll_speed": 5, "command": None, "command_id": 0, "order": None}
    try:
        with open(os.path.join(DATA_DIR, SCREENS_FILE)) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return d
    if not isinstance(saved, dict):
        return d

    # A screen is on unless it was explicitly switched off. Building the set
    # from only the keys present meant any screen added after the last save
    # was invisible until the panel got saved again — which is how the photo
    # screen never appeared.
    scr = saved.get("screens")
    if isinstance(scr, dict):
        off = {k for k, v in scr.items() if not v}
        keep = set(SCREENS) - off
        if keep:
            d["screens"] = keep
    if saved.get("pin") in SCREENS:
        d["pin"] = saved["pin"]
    b = saved.get("brightness", "auto")
    if b == "auto" or (isinstance(b, (int, float)) and 0 <= b <= 100):
        d["brightness"] = b
    dw = saved.get("dwell")
    if isinstance(dw, dict):
        d["dwell"] = {k: int(v) for k, v in dw.items()
                      if k in SCREENS and str(v).isdigit()
                      and DWELL_MIN <= int(v) <= DWELL_MAX}

    speed = saved.get("race_scroll_speed", 5)
    if isinstance(speed, int) and not isinstance(speed, bool):
        d["race_scroll_speed"] = max(2, min(12, speed))
    if isinstance(saved.get("order"), list):
        d["order"] = [k for k in saved["order"] if k in SCREENS]
    d["command"] = saved.get("command")
    d["command_id"] = saved.get("command_id") or 0
    return d


def enabled_screens():
    return settings()["screens"]


DWELL_MIN, DWELL_MAX = 4, 90


def rotation(now=None, dwell=None, order=None):
    """(screen, seconds) pairs. Race nights hand most of the time to the
    tracks; mornings lead with the sky; otherwise it spreads evenly.

    `dwell` overrides individual screens from the control panel. Anything not
    overridden keeps the time-of-day default, so setting one slider doesn't
    flatten the rest.
    """
    now = now or dt.datetime.now()
    if is_race_night(now):
        plan = [("flag", 30), ("weather", 10), ("nascar", 8), ("podium", 10), ("radar", 8),
                ("starlink", 8), ("photo", 8), ("services", 7), ("jellyfin", 16)]
    elif MORNING[0] <= now.hour < MORNING[1]:
        plan = [("weather", 18), ("flag", 12), ("nascar", 10), ("podium", 8),
                ("radar", 10), ("starlink", 10), ("photo", 10), ("services", 8),
                ("jellyfin", 16)]
    else:
        plan = [("flag", 14), ("weather", 14), ("nascar", 12), ("podium", 10),
                ("radar", 10), ("starlink", 12), ("photo", 12), ("services", 10),
                ("jellyfin", 18)]

    plan += [("agenda", 12), ("holiday", 12), ("power", 12), ("pi", 8)]
    if order:
        order = together.in_order(order, [name for name, _ in plan])
        plan.sort(key=lambda p: order.index(p[0]))

    # Clamped here as well as in settings(): rotation() is called directly
    # from --once and the preview, which never go through the settings file.
    over = dwell or {}
    return [(name, max(DWELL_MIN, min(DWELL_MAX, int(over.get(name, secs)))))
            for name, secs in plan]


# ---------------------------------------------------------------- data

# Deliberately no User-Agent override. Measured against ESPN from the Pi:
#
#   python-requests (default)  200      board/1.0        403
#   curl/8.5.0                 200      spoofed Chrome   403
#   Python-urllib/3.11         200      empty, Wget      403
#
# It allows recognised script agents and refuses unknown or spoofed ones, so
# a browser-shaped header reads as a bot and an honest default sails through.
# Open-Meteo and GitHub Pages don't care either way.


HEALTH = {}                 # source name -> {ok, when, error}


def note_health(name, ok, err=""):
    """Per-source record of the last attempt.

    Half the debugging this project has needed was working out which of four
    feeds had quietly stopped answering. The panel shows it instead.
    """
    prev = HEALTH.get(name) or {}
    HEALTH[name] = {
        "ok": ok,
        "last_try": time.time(),
        "last_ok": time.time() if ok else prev.get("last_ok"),
        "error": "" if ok else str(err)[:120],
    }


def _get(url, fallback, name):
    """Uses requests rather than urllib. The python.org macOS build ships
    without a wired-up CA bundle, so urllib fails every HTTPS call with
    CERTIFICATE_VERIFY_FAILED until you run Install Certificates.command.
    requests carries its own bundle and just works."""
    try:
        if url.startswith("file://"):
            with open(url[7:], "r") as f:
                return json.load(f)
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        doc = r.json()
        note_health(name, True)
        return doc
    except Exception as e:
        note_health(name, False, e)
        # No demo fallback in production — the caller decides between last
        # known good and an explicit offline state.
        print(f"{name} fetch failed ({e})", file=sys.stderr)
        return fallback


CACHE = {}                 # name -> (value, unix_seconds)
STALE_AFTER = 3600         # an hour old stops counting as current


def remember(name, value):
    CACHE[name] = (value, time.time())
    return value


def recall(name):
    """Last good value and its state. Anything older than STALE_AFTER is
    reported as STALE so the screen can say so rather than implying it's now."""
    got = CACHE.get(name)
    if not got:
        return None, "OFFLINE"
    value, when = got
    return value, ("STALE" if time.time() - when > STALE_AFTER else "OK")


def snapshot(dirt, bath, wx, path=None):
    """Write what the board is showing to a JSON file the wall page reads.

    The page deliberately does not call DirtCheck, Open-Meteo or ESPN itself.
    Two clients interpreting the same feeds is how a Pixoo and a wall display
    end up disagreeing about whether there's racing — and it would put the
    Jellyfin key in a page served over the LAN. One fetch, one interpretation,
    two screens.
    """
    path = path or os.path.join(DATA_DIR, "state.json")

    doc = {
        "generated": dt.datetime.now().astimezone().isoformat(),
        "hour": dt.datetime.now().hour,
        "dirt": {k: v for k, v in dirt.items() if k != "art"},
        "weather": {k: v for k, v in wx.items()
                    if k not in ("nascar", "radar", "services", "pihole",
                                 "sysnet")},
        "nascar": wx.get("nascar") or {},
        "radar": wx.get("radar") or {},
        "services": wx.get("services") or {},
        "pihole": wx.get("pihole") or {},
        "sysnet": wx.get("sysnet") or {},
        "health": HEALTH,
        "jellyfin": {k: v for k, v in bath.items() if k != "art"},
    }
    doc["weather"]["sky"] = sky_name(wx.get("code", 0)) if "code" in wx else None

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # The wall page gets its own full-resolution poster at native
        # aspect. Reusing the 64px panel art here meant a 1080p screen was
        # showing a five-times upscale of a thumbnail.
        if bath.get("playing") and bath.get("art_id") and JELLYFIN_KEY:
            import jellyfin as _jf
            full = _jf.poster_full(JELLYFIN_URL, JELLYFIN_KEY,
                                   bath["art_id"], width=600)
            if full is not None:
                full.save(os.path.join(os.path.dirname(path), "poster.jpg"),
                          quality=90)
                doc["jellyfin"]["poster"] = "data/poster.jpg"
                doc["jellyfin"]["art_w"] = full.width
                doc["jellyfin"]["art_h"] = full.height
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            # default=str so an un-serialisable value degrades to a string
            # instead of raising. The wall page is a convenience; it must
            # never be able to stop the Pixoo.
            json.dump(doc, f, default=str)
        os.replace(tmp, path)              # atomic, so the page never reads half
    except Exception as e:
        print(f"snapshot failed ({e})", file=sys.stderr)
    return doc


def fetch():
    """Adjust the two mappings below to match your real JSON.
    Nothing else in the file needs to change."""
    ev_doc = _get(f"{DIRTCHECK_BASE}/events.json", None, "dirtcheck events")
    st_doc = _get(f"{DIRTCHECK_BASE}/status.json", None, "dirtcheck status")
    raw_w = _get(WEATHER_URL, None, "weather")
    raw_n = fetch_nascar()
    radar = fetch_radar()
    svc = fetch_services()

    # NEVER fall back to demo data here. A demo Albany is green and racing,
    # so a failed fetch would put a confident "RACING" on the wall when the
    # truth is that we cannot reach DirtCheck. Last known good, clearly aged,
    # or an explicit offline state.
    if ev_doc and st_doc:
        import dirtcheck
        dirt = dirtcheck.build(ev_doc, st_doc)
        dirt["rows"] = dirtcheck.track_rows(ev_doc, st_doc)
        dirt["status"] = "OK"
        remember("dirt", dirt)
    else:
        cached, state = recall("dirt")
        dirt = dict(cached) if cached else {"state": "unknown", "rows": [],
                                           "label": ""}
        dirt["status"] = state
    bath = fetch_jellyfin()
    if raw_w and "current" in raw_w:
        cur, day = raw_w["current"], raw_w["daily"]
        wx = {
            "temp": round(cur["temperature_2m"]),
            "feels": round(cur["apparent_temperature"]),
            "high": round(day["temperature_2m_max"][0]),
            "low": round(day["temperature_2m_min"][0]),
            "code": cur["weather_code"],
            "wind": round(cur["wind_speed_10m"]),
            "wind_dir": cur.get("wind_direction_10m"),   # degrees it comes from
            "rain": day["precipitation_probability_max"][0] or 0,
            # Per-day rain chance was already in the API call and thrown
            # away; the forecast strip prints it when it's worth knowing.
            "days": [
                (_day_name(raw_w["daily"]["time"][i]),
                 round(day["temperature_2m_max"][i]),
                 round(day["temperature_2m_min"][i]),
                 round((day.get("precipitation_probability_max") or [0] * 9)[i]))
                for i in range(1, min(4, len(day["temperature_2m_max"])))
            ],
        }
        wx["status"] = "OK"
        remember("wx", wx)
    else:
        cached, state = recall("wx")
        wx = dict(cached) if cached else {}
        wx["status"] = state

    if raw_n:
        import nascar as _nascar
        wx["nascar"] = keep_podium(_nascar.build(raw_n, get=_get))
    if radar:
        wx["radar"] = radar
        # The Pixoo's own composed frames, not the wall's frame-path list —
        # gated inside fetch_radar_pixoo() itself, so this call is cheap
        # (one settings() read) on every poll where the screen's off, and
        # only does the real tile-fetching work when it's actually on.
        pixoo_radar = fetch_radar_pixoo()
        if pixoo_radar:
            wx["radar_pixoo"] = pixoo_radar
    wx["services"] = svc or {"offline": True, "reason": "NO ANSWER"}

    # Starlink orbital elements. Twice a day at most, and only while the
    # screen is on — CelesTrak blocks addresses that pull the same data too
    # often, and the positions themselves are computed at display time.
    allowed = settings().get("screens")
    if allowed is None or "starlink" in allowed:
        try:
            import starlink as _starlink
            _starlink.refresh(DATA_DIR, get=requests.get, note=note_health)
        except Exception as e:
            note_health("starlink", False, e)

    # Pi-hole. Blank PIHOLE_HOST drops it entirely — pihole.py returns None on
    # any failure rather than partial data, so last-known-good is kept instead
    # of putting an invented "0% blocked" on the wall.
    #
    # Bug fix: this used to fall back to the bare name `cached`, left over
    # from the dirt/weather blocks above. Two problems with that, not one —
    # `cached` is only assigned in *their* failure branches, so on the
    # common night where dirt and weather both succeed, `cached` was never
    # bound at all and this raised UnboundLocalError, taking the whole
    # fetch() cycle down with it (not just the pihole card — nascar, radar
    # and everything else queued after it in this function never ran
    # either). And even on the rare occasion `cached` WAS bound, it held
    # dirt's or weather's cache, which has no "pihole" key — so the
    # fallback silently found nothing even when it didn't crash. Pi-hole
    # gets its own remember()/recall() slot instead, the same as every
    # other source in this function.
    if PIHOLE_HOST:
        import pihole as _pihole
        ph, err = None, ""
        try:
            ph = _pihole.build(PIHOLE_HOST, PIHOLE_PASSWORD, PIHOLE_TOKEN)
        except Exception as e:
            ph, err = None, e
        # Same _get() does for every other source — pihole.py talks to its
        # own host over urllib rather than requests, so nothing else on this
        # path was marking the panel. Without this the control page's
        # Sources list simply omits pihole instead of showing it red, which
        # reads as "not configured" when the real story is "not answering".
        if ph:
            note_health("pihole", True)
            remember("pihole", ph)
            wx["pihole"] = ph
        else:
            pihole_cached, _pihole_state = recall("pihole")
            if pihole_cached:
                note_health("pihole", False, err or "no answer, using cached")
                keep = dict(pihole_cached)
                keep["stale"] = True
                wx["pihole"] = keep
            else:
                note_health("pihole", False, err or "no answer")
                wx["pihole"] = {"offline": True}

    # System and network health. Purely local except for two pings, which
    # sysnet rate-limits itself, so unlike the remote feeds there's no cached
    # last-known-good path here: if this raises, the card goes to its own
    # unknown state rather than showing yesterday's temperature.
    try:
        import sysnet as _sysnet
        wx["sysnet"] = _sysnet.build(mounts=SYS_MOUNTS,
                                     wan_host=SYS_WAN_HOST,
                                     want_tailscale=SYS_TAILSCALE,
                                     net_every=SYS_NET_EVERY)
    except Exception:
        wx["sysnet"] = {"level": "unknown", "notes": []}

    snapshot(dirt, bath, wx)

    return dirt, bath, wx, {}


def fetch_jellyfin():
    """Split out from fetch() because it's a call to a box on the same LAN —
    cheap enough to run every rotation step, so the screen appears within
    seconds of someone pressing play rather than at the next remote poll."""
    if not JELLYFIN_KEY:
        return {"playing": False, "status": "UNKNOWN"}
    import jellyfin
    sess = jellyfin.sessions(JELLYFIN_URL, JELLYFIN_KEY)
    cnts = jellyfin.counts(JELLYFIN_URL, JELLYFIN_KEY)
    jf = jellyfin.build(sess, cnts, user=JELLYFIN_USER)
    jf["art"] = (jellyfin.poster(JELLYFIN_URL, JELLYFIN_KEY, jf["art_id"],
                                 clear=SCRIM_TOP)
                 if jf.get("art_id") else None)
    return jf


PODIUM_FILE = "last_podium.json"


def _keep_cup_podium(nc):
    """Remember the most recent finished race.

    ESPN's events[0] is the *current* race, so a result only lives there
    between the checkers falling and the next race weekend becoming current.
    Once Richmond flips to `pre`, last week's Iowa result is simply gone. So
    the podium is written to disk when it appears and read back when it isn't
    — which is also what makes it survive a restart.
    """
    path = os.path.join(DATA_DIR, PODIUM_FILE)
    pod, fld = (nc or {}).get("podium"), (nc or {}).get("field")

    # only results get saved — a starting grid is stale within hours
    if pod and pod.get("kind") == "result":
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(path, "w") as f:
                json.dump({"podium": pod, "field": fld}, f)
        except OSError:
            pass
        return nc

    if pod:
        return nc                      # a live grid beats a stored result

    try:
        with open(path) as f:
            saved = json.load(f)
        nc["podium"] = saved.get("podium")
        nc["field"] = saved.get("field")
    except (OSError, ValueError):
        pass
    return nc


RACE_FIELDS_FILE = "last_race_fields.json"


def keep_podium(nc):
    """Keep a finished field per series without caching live running orders."""
    nc = _keep_cup_podium(nc)
    path = os.path.join(DATA_DIR, RACE_FIELDS_FILE)
    try:
        with open(path) as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}
    current = {f["series"]: f for f in nc.get("race_fields") or []
               if f.get("series") in ("CUP", "XFN", "TRK") and f.get("rows")}
    # Migrate a previous Cup-only result cache when upgrading.
    cup = nc.get("field") or {}
    if "CUP" not in current and cup.get("rows"):
        current["CUP"] = {**cup, "series": "CUP",
                          "state": cup.get("state") or ("post" if cup.get("kind") == "result" else "pre")}
    for series, field in current.items():
        if field.get("state") == "post":
            saved[series] = field
    if saved:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(saved, f)
            os.replace(tmp, path)
        except OSError:
            pass
    nc["race_fields"] = [current.get(series) or saved[series]
                         for series in ("CUP", "XFN", "TRK")
                         if series in current or (isinstance(saved.get(series), dict)
                                                  and saved[series].get("rows"))]
    return nc


def fetch_services():
    """Uptime Kuma via its public status page. Two public routes exist and
    both are needed: the page config carries the monitor names, the heartbeat
    call carries their current state and 24h uptime."""
    import kuma
    u = kuma.urls()
    config = _get(u["config"], None, "services")
    beat = _get(u["beat"], None, "services beat")
    return kuma.build(config=config, beat=beat)


def fetch_radar():
    """Frame list for the radar loop.

    The board fetches this, not the page: RainViewer's JSON endpoint doesn't
    send CORS headers, so a browser request would be blocked. Tiles are plain
    images and load fine from the page.

    Paths are opaque hashes now — the old timestamp-based URLs return 410 —
    so they must come from this document rather than being constructed.
    """
    doc = _get(RADAR_URL, None, "radar")
    if not doc:
        return None
    past = ((doc.get("radar") or {}).get("past") or [])[-RADAR_FRAMES:]
    if not past:
        return None
    return {
        "host": doc.get("host", "https://tilecache.rainviewer.com"),
        "frames": [{"path": f.get("path"), "time": f.get("time")}
                   for f in past if f.get("path")],
    }


# ---------------------------------------------------------------- pixoo radar
#
# Prototyped once already as radar_mock.py — three throwaway layouts judged
# against synthetic data, "B" (full-bleed, furniture floated on a dimmed
# scrim) picked as the winner. That file never became real: no live tile
# fetch, no wiring into SCREENS. This is that follow-through, same design,
# real data.
#
# Same Web Mercator projection index.html's own radar map already uses
# (project() there, RZ=7) — ported rather than reinvented, so the Pixoo and
# the wall agree on what "zoomed in this far" means.
RADAR_TILE_Z = 7
RADAR_TILE_PX = 256
# Fewer than the wall's RADAR_FRAMES (10): each wall frame is one tile
# fetch, each Pixoo frame can be up to four (see _radar_mosaic) since home
# isn't guaranteed to fall near a tile's center. 6 frames covers the last
# half hour at RainViewer's 10-minute cadence without multiplying that cost
# past what a 64x64 loop justifies.
PIXOO_RADAR_FRAMES = 6


def _mercator_px(lat, lon, z):
    """Lat/lon to Web Mercator world pixels at zoom z. Identical math to
    project() in index.html — ported, not reinvented, so both displays
    agree on where things are."""
    n = 2 ** z
    x = (lon + 180) / 360 * n
    r = math.radians(lat)
    y = (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n
    return x * RADAR_TILE_PX, y * RADAR_TILE_PX


def _radar_mosaic(host, path, size):
    """Two `size`x`size` windows centered on home, stitched from however
    many tiles that takes: the CartoDB dark basemap (RGB, geography — same
    tiles the wall's own radar map already uses) and the RainViewer radar
    overlay (RGBA, rain only, transparent everywhere else — RainViewer
    doesn't bake geography into these at all, they're designed to be
    layered onto someone else's map, which the wall does and this
    originally didn't).

    Home is essentially never centered in its own native tile — for this
    board it lands 182px into a 256px tile horizontally and only 32px in
    vertically, barely inside the top edge. Fetching just that one tile
    would show 86km north of home and almost nothing south of it, which
    defeats the actual point of a radar screen: seeing weather coming.
    Fetching the 2x2 (sometimes fewer) neighborhood and cropping a properly
    centered window out of it costs a few extra small HTTP calls in
    exchange for not silently blinding one direction.
    """
    cx, cy = _mercator_px(LAT, LON, RADAR_TILE_Z)
    half = size / 2
    left, top = cx - half, cy - half
    tx0, ty0 = int(left // RADAR_TILE_PX), int(top // RADAR_TILE_PX)
    tx1 = int((left + size) // RADAR_TILE_PX)
    ty1 = int((top + size) // RADAR_TILE_PX)

    mosaic_w = (tx1 - tx0 + 1) * RADAR_TILE_PX
    mosaic_h = (ty1 - ty0 + 1) * RADAR_TILE_PX
    # Solid, not transparent: this is the fallback the crop shows if a
    # basemap tile fails to fetch, and a hole in a map reads as more
    # obviously broken than a solid dark tile blending into the rest.
    base_mosaic = Image.new("RGB", (mosaic_w, mosaic_h), (24, 24, 26))
    radar_mosaic = Image.new("RGBA", (mosaic_w, mosaic_h), (0, 0, 0, 0))

    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            xy = ((tx - tx0) * RADAR_TILE_PX, (ty - ty0) * RADAR_TILE_PX)
            base_url = f"https://basemaps.cartocdn.com/dark_all/{RADAR_TILE_Z}/{tx}/{ty}.png"
            try:
                r = requests.get(base_url, timeout=6)
                r.raise_for_status()
                base_mosaic.paste(Image.open(io.BytesIO(r.content)).convert("RGB"), xy)
            except Exception:
                pass    # leaves this cell at the solid fallback color

            radar_url = f"{host}{path}/{RADAR_TILE_PX}/{RADAR_TILE_Z}/{tx}/{ty}/4/1_1.png"
            try:
                r = requests.get(radar_url, timeout=6)
                r.raise_for_status()
                radar_mosaic.paste(Image.open(io.BytesIO(r.content)).convert("RGBA"), xy)
            except Exception:
                pass    # a missing tile at the edge of coverage: leave it transparent

    crop_left = int(left - tx0 * RADAR_TILE_PX)
    crop_top = int(top - ty0 * RADAR_TILE_PX)
    box = (crop_left, crop_top, crop_left + size, crop_top + size)
    return base_mosaic.crop(box), radar_mosaic.crop(box)


def _radar_maxpool(base, radar, ow, oh):
    """Strongest echo pixel per block where there's real rain, the basemap
    otherwise — averaging a bright cell against mostly-transparent
    neighbors washes it down to nothing, which is exactly the light-but-
    real echo a glance at this screen most needs to catch. Falling back to
    solid black here (the original version, before a basemap existed to
    fall back to) is what made a quiet sky look like a dead screen instead
    of a map with nothing on it."""
    sw, sh = radar.size
    nx, ny = max(1, sw // ow), max(1, sh // oh)
    rpx, bpx = radar.load(), base.load()
    dst = Image.new("RGB", (ow, oh), (0, 0, 0))
    dp = dst.load()
    for oy in range(oh):
        for ox in range(ow):
            best, score = None, -1
            for yy in range(oy * ny, min((oy + 1) * ny, sh)):
                for xx in range(ox * nx, min((ox + 1) * nx, sw)):
                    r, g, b, a = rpx[xx, yy]
                    if a <= 40:
                        continue
                    s = a * (r + g + b)
                    if s > score:
                        score, best = s, (r, g, b)
            if best is None:
                # No echo anywhere in this block: sample the basemap at its
                # center rather than averaging the whole block — a 1px
                # sample keeps faint road/label detail legible at 64x64,
                # where averaging would blur it to uniform grey anyway.
                cx = min(sw - 1, ox * nx + nx // 2)
                cy = min(sh - 1, oy * ny + ny // 2)
                best = bpx[cx, cy]
            dp[ox, oy] = best
    return dst


def _radar_home_pin(d, x, y):
    """A white pixel vanishes into yellow echo, so it gets a dark moat —
    found by having it disappear, in the original mockup session."""
    d.rectangle([x - 2, y - 2, x + 2, y + 2], fill=(0, 0, 0))
    d.rectangle([x - 1, y - 1, x + 1, y + 1], fill=(255, 255, 255))
    d.point((x, y), fill=(0, 0, 0))


def _radar_dim(img, amt):
    return Image.blend(img, Image.new("RGB", img.size, (0, 0, 0)), 1 - amt)


def _radar_nearest_echo(mosaic_rgba, size, km_per_px):
    """Distance in miles to the nearest real echo pixel, and whether it
    reads as heavy. Alpha, not a decoded dBZ color table: RainViewer's
    scheme-4 hex values for this endpoint aren't documented anywhere I
    found, but transparency reliably means "no precipitation here" on every
    RainViewer tile regardless of which color scheme drew it — the same
    signal _radar_maxpool already keys off (alpha > 40).

    "Heavy" is a red/green channel comparison rather than a specific
    threshold, for the same reason: red-dominant colors sit at the hot end
    of every RainViewer ramp variant, green-dominant at the cool end, and
    that ordering holds without needing the exact palette.
    """
    px = mosaic_rgba.load()
    cx, cy = size // 2, size // 2
    best_d2, best_rgb = None, None
    for y in range(size):
        for x in range(size):
            r, g, b, a = px[x, y]
            if a <= 40:
                continue
            d2 = (x - cx) ** 2 + (y - cy) ** 2
            if best_d2 is None or d2 < best_d2:
                best_d2, best_rgb = d2, (r, g, b)
    if best_d2 is None:
        return None
    miles = (best_d2 ** 0.5) * km_per_px * 0.621371
    r, g, _b = best_rgb
    heavy = r > g + 20
    return miles, heavy


def _radar_compose(tile_rgb, label, bar_color, bar_text):
    """Layout B, unchanged from the validated mockup: full-bleed radar, a
    dimmed scrim top and bottom so the text reads over any echo color
    underneath it, home pinned dead center."""
    img = tile_rgb.copy()
    d = ImageDraw.Draw(img)
    img.paste(_radar_dim(img.crop((0, 0, 64, 11)), .30), (0, 0))
    img.paste(_radar_dim(img.crop((0, 56, 64, 64)), .30), (0, 56))
    d.line([0, 11, 63, 11], fill=bar_color)
    draw_centered(d, bar_text, 3, bar_color, 1)
    _radar_home_pin(d, 32, 32)
    draw_centered(d, label, 58, DUST, 1)
    return img


def fetch_radar_pixoo():
    """The Pixoo's own radar loop — separate from fetch_radar() above, which
    only gathers frame paths for the wall's Leaflet map to fetch tiles for
    itself. The Pixoo has no browser to do that; this fetches, crops, and
    composes actual images here instead.

    Gated on the radar screen actually being enabled: each frame can cost
    up to four tile fetches (see _radar_mosaic), and there's no reason to
    pay that on every poll cycle for a screen nobody's looking at.
    """
    allowed = settings().get("screens")
    if allowed is not None and "radar" not in allowed:
        return None

    doc = fetch_radar()
    if not doc or not doc.get("frames"):
        return None

    km_per_px = (156543.03392 * math.cos(math.radians(LAT))
                 / (2 ** RADAR_TILE_Z) * (RADAR_TILE_PX / 64) / 1000)

    frames, labels_ago = [], []
    recent = doc["frames"][-PIXOO_RADAR_FRAMES:]
    now = time.time()
    for f in recent:
        base, radar_ov = _radar_mosaic(doc["host"], f["path"], RADAR_TILE_PX)
        tile64 = _radar_maxpool(base, radar_ov, 64, 64)
        echo = _radar_nearest_echo(radar_ov, RADAR_TILE_PX, km_per_px)
        if echo is None:
            bar_color, bar_text = GREEN, "CLEAR"
        else:
            miles, heavy = echo
            bar_color = RED if heavy else YELLOW
            bar_text = "RAIN %dMI" % round(miles) if miles >= 1 else "RAIN HERE"
        mins_ago = round((now - f.get("time", now)) / 60)
        label = "NOW" if mins_ago <= 1 else "-%dM" % mins_ago
        frames.append(_radar_compose(tile64, label, bar_color, bar_text))
        labels_ago.append(mins_ago)

    if not frames:
        return None
    return {"frames": frames, "speed_ms": 550}


def fetch_nascar():
    """One call per series. A series that fails is simply left out rather
    than failing the whole screen."""
    import nascar
    docs = {}
    for _, slug, _f in nascar.SERIES:
        doc = _get(nascar.url(slug), None, f"nascar {slug}")
        if doc:
            docs[slug] = doc
    return docs or None


def _day_name(iso):
    y, m, d = (int(x) for x in iso.split("-"))
    return dt.date(y, m, d).strftime("%a").upper()


def brightness_now(override="auto"):
    if override != "auto":
        return int(override)
    h = dt.datetime.now().hour
    return NIGHT_BRIGHTNESS if (h >= NIGHT_START or h < NIGHT_END) else DAY_BRIGHTNESS


# ---------------------------------------------------------------- main

def connect():
    if not PIXOO_IP:
        sys.exit(
            "PIXOO_IP is not set.\n"
            "\n"
            "It belongs in local_config.py, which git ignores — so a pull can\n"
            "never overwrite it. On this machine:\n"
            "\n"
            "  cd ~/board\n"
            "  cp local_config.example.py local_config.py\n"
            "  nano local_config.py\n"
            "\n"
            "Find the IP in the Divoom app under your device's settings, or:\n"
            "  curl -s -X POST https://app.divoom-gz.com/Device/ReturnSameLANDevice")
    from pixoo_client import Pixoo
    return Pixoo(PIXOO_IP)


MIRROR_EVERY = 2.0          # seconds; animated screens push ~5x that fast
_last_mirror = [0.0]
_mirror_warned = [False]


def mirror(img):
    """Save what was just pushed so the control panel can show the board.

    Rate-limited: an animated screen pushes five frames a second and writing
    every one would be pointless disk churn for a page that polls once a
    second anyway.
    """
    if time.time() - _last_mirror[0] < MIRROR_EVERY:
        return
    _last_mirror[0] = time.time()
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, "frame.png")
        tmp = path + ".tmp"
        # format is explicit: the temp name ends in .tmp and PIL refuses to
        # guess a format from an unknown extension
        img.resize((256, 256), Image.NEAREST).save(tmp, format="PNG")
        os.replace(tmp, path)
    except Exception as e:
        # Never fatal — but say so once, or a missing preview looks like the
        # feature was never wired up at all.
        if not _mirror_warned[0]:
            _mirror_warned[0] = True
            print("mirror failed (%s): %s" % (type(e).__name__, e),
                  file=sys.stderr)


def push(dev, img, bright="auto"):
    dev.set_brightness(brightness_now(bright))
    if isinstance(img, tuple):
        frames, speed_ms = img
        dev.push_frames(frames, speed_ms)
        mirror(frames[0])       # a static preview of a moving thing beats none
    else:
        dev.push_image(img)
        mirror(img)


def alert_picture(words, phase=0):
    """A weather warning in words, as large as they'll go."""
    img, d = canvas()
    draw_bar(d, RED, "WARNING", DUST)
    lines = []
    what, _, when = " ".join(words).partition(" FROM ")
    for word in what.replace(" WARNING", "").split():
        if lines and text_width(lines[-1] + " " + word, 2) <= 60:
            lines[-1] += " " + word
        else:
            lines.append(word)
    lines = lines[:2 if when else 3]
    y = BAR_H + (64 - BAR_H - 14 * len(lines) - 9 * bool(when)) // 2 + 2
    for line in lines:
        draw_centered(d, line, y, DUST, fit_scale(line, 2))
        y += 14
    if when:
        draw_centered(d, "FROM " + when, y, SODIUM, 1)
    d.rectangle([0, 0, 63, 63], outline=RED)
    return img


def timer_picture(timer, now):
    """A kitchen timer: the ring empties as the time goes."""
    img, d = canvas()
    left = timer["ends"] - now
    if left <= 0:
        lit = int(now) % 2
        if lit:
            d.rectangle([0, 0, 63, 63], fill=RED)
        for y, line in ((18, "TIME"), (34, "IS UP")):
            draw_centered(d, line, y, DUST if lit else RED, 2)
        return img
    share = min(1, left / max(1, timer.get("secs") or left))
    d.ellipse([2, 2, 61, 61], outline=RAIL, width=5)
    d.arc([2, 2, 61, 61], -90, -90 + max(4, 360 * share), fill=RED if left <= 60 else SODIUM, width=5)
    left = math.ceil(left)
    words = ("%d:%02d" % divmod(left, 60) if left < 3600
             else "%dH%02d" % (left // 3600, left % 3600 // 60))
    draw_centered(d, words, 25, DUST, fit_scale(words, 2, pad=9))
    draw_centered(d, timer.get("name") or "TIMER", 41, SLATE, 1)
    return img


def run(dev):
    """Show things forever. The LED sign leads when it's there to (see
    together.py); otherwise this is a plain rotation."""
    dirt, bath, wx, cal = fetch()
    last_fetch, last_state, last_cmd = time.time(), dirt.get("state"), 0
    race_visits, flag_due, alone = 0, False, None
    partner = together.Partner(os.path.join(DATA_DIR, together.FILE))
    queue, plan, matched = [], [], False

    def refresh():
        nonlocal dirt, wx, cal, last_fetch, last_state, flag_due
        dirt, _, wx, cal = fetch()
        last_fetch = time.time()
        if dirt.get("state") != last_state:       # show it next, whatever is up
            last_state, flag_due = dirt.get("state"), True

    def can(name):
        """Whether a screen is switched on and has something to show."""
        if name in ("alert", "timer"):
            return True
        if cfg["screens"] is not None and name not in cfg["screens"]:
            return False
        return bool({"jellyfin": lambda: bath.get("playing"),
                     "podium": lambda: race_candidates(wx.get("nascar") or {}),
                     "photo": photo_list,
                     "agenda": lambda: pixoohome.plans(DATA_DIR, dt.datetime.now().astimezone()),
                     "pi": lambda: (wx.get("sysnet") or {}).get("temp_c") or (wx.get("sysnet") or {}).get("disks"),
                     "power": lambda: pixoohome.power_now(DATA_DIR, dt.datetime.now().astimezone()),
                     "holiday": lambda: pixoohome.holiday_now(DATA_DIR, dt.datetime.now()),
                     }.get(name, lambda: True)())

    def cut(rank):
        return partner.cuts(time.time(), rank, can)

    def nap(seconds, rank):
        """Sleep, but True as soon as something shouldn't wait."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > .001:
            if cut(rank) or flag_due and rank >= together.MATCH:
                return True
            time.sleep(min(1, left))
            if time.time() - last_fetch >= poll_secs():
                refresh()
        return False

    def choose():
        """(screen, seconds, rank), or None."""
        nonlocal queue, plan, matched, flag_due
        now = time.time()
        if queue:
            return queue.pop(0)
        if cfg["pin"]:                    # only a warning beats a pin
            queue = partner.take(now, can, together.WARNING)
            return queue.pop(0) if queue else (
                cfg["pin"], cfg["dwell"].get(cfg["pin"], 30), together.OUTAGE)
        queue = partner.take(now, can)
        if queue:
            matched = True
            return queue.pop(0)
        if flag_due:
            flag_due = False
            return "flag", 20, together.MATCH
        doc, racing = partner.look(now), is_animated("flag", dirt, bath, wx)
        photo = "photo", dict(rotation(dwell=cfg["dwell"]))["photo"], together.FILL
        if doc and can("photo") and (matched or doc["mode"] == "photos" and not racing):
            matched = False
            return photo
        for _ in range(2):                # what's left of this round, then a new one
            while plan:
                name, secs = plan.pop(0)
                if can(name):
                    return name, secs, together.FILL
            plan = rotation(dwell=cfg["dwell"], order=cfg.get("order"))
        return None

    def show(name, dwell, rank):
        nonlocal race_visits, alone
        if name == "timer":
            return count_down()
        if name == "alert":
            words = (partner.look(time.time()) or {}).get("words") or ["WEATHER"]
            push(dev, alert_picture(words), cfg["brightness"])
            return nap(dwell, rank)
        if name == "podium":
            _race_at[0] = race_visits
            race_visits += 1
        if name == "photo":
            _photo_at[0] += 1             # next one each time round
            if len(photo_list()) == 1:    # leave it up rather than send it again
                if alone:
                    return nap(dwell, rank)
                alone = True
        if name != "photo":
            alone = None

        # A long title has to move to be read, which means pushing frames
        # instead of one still. Only when it doesn't fit.
        if needs_marquee(name, dirt, bath, wx) or is_animated(name, dirt, bath, wx):
            return animate(name, dwell, rank)
        img = SCREENS[name](dirt, bath, wx, cal)
        if name == "radar" and rank == together.WARNING:
            frames, ms = img if isinstance(img, tuple) else ([img], 1000)
            frames = [f.copy() for f in frames]
            for f in frames:
                ImageDraw.Draw(f).rectangle([0, 0, 63, 63], outline=RED, width=2)
            img = (frames, ms) if len(frames) > 1 else frames[0]
        push(dev, img, cfg["brightness"])
        nap(dwell, rank)

    def count_down():
        nonlocal alone
        alone, lit = None, False
        dev.set_brightness(brightness_now(cfg["brightness"]))
        while (timer := partner.timer(time.time())) and not cut(together.TIMER):
            left = timer["ends"] - time.time()
            if (partner.look(time.time()) or {}).get("party"):
                if left <= 0:
                    if not lit:               # it loops by itself from here
                        lit = True
                        push(dev, pixoohome.fireworks(
                            sys.modules[__name__], [(255, 200, 0), (255, 60, 160), (0, 255, 255), (80, 255, 80)],
                            ("HAPPY", "NEW YEAR")), cfg["brightness"])
                    time.sleep(1)
                    continue
                frame = pixoohome.party_picture(sys.modules[__name__], timer["name"], left)
            else:
                frame = timer_picture(timer, time.time())
            dev.push_image(frame)
            mirror(frame)
            time.sleep(max(.05, 1 - time.time() % 1))        # on the second
            if time.time() - last_fetch >= poll_secs():
                refresh()

    def animate(name, dwell, rank):
        got = scrolling_text(name, dirt, bath, wx)
        length = dwell
        if got and needs_marquee(name, dirt, bath, wx):
            # For scrolling text the setting is a floor, not a ceiling:
            # cutting a title off mid-word to honour a slider is worse than
            # running a second or two long.
            length = marquee_seconds(got[0], got[1], dwell)
        dev.set_brightness(brightness_now(cfg["brightness"]))
        speed = cfg["race_scroll_speed"]
        if name == "podium":
            # Show every position before moving on, even at the default short
            # dwell. No title-length cap here.
            length = max(length, order_span(race_order(wx.get("nascar") or {})[0]) / speed)
        interval = WEATHER_STEP if name == "weather" else MARQUEE_STEP
        steps = math.ceil(length / interval)
        started = time.monotonic()
        scroll_epoch = 0
        i = -1
        while i + 1 < steps:
            i += 1
            if cut(rank):
                return
            if name in ("weather", "podium"):
                elapsed = time.monotonic() - started
                if elapsed >= length:
                    break
                phase = (int(elapsed / WEATHER_STEP) if name == "weather"
                         else int((elapsed - scroll_epoch) * speed) * MARQUEE_PX * ORDER_STEP)
            else:
                phase = i * MARQUEE_PX
            if name == "podium" and time.time() - last_fetch >= 60:
                previous = race_order(wx.get("nascar") or {})[1].get("series")
                refresh()
                rows, info = race_order(wx.get("nascar") or {})
                if info.get("series") != previous:
                    # A newly live series starts at the leader, and gets
                    # enough time to show its full field.
                    scroll_epoch = elapsed
                    phase = 0
                    length = max(length, elapsed + order_span(rows) / speed)
                    steps = math.ceil(length / interval)
            frame = SCREENS[name](dirt, bath, wx, cal, phase=phase)
            dev.push_image(frame)
            mirror(frame)
            if name == "weather":
                # Sending the image already takes time. Avoid adding a full
                # interval on top of that latency.
                remaining = interval - (time.monotonic() - started) % interval
                time.sleep(min(remaining, max(0, length - (time.monotonic() - started))))
            else:
                time.sleep(interval)

    while True:
        refresh_after = 60 if (wx.get("nascar") or {}).get("live") else poll_secs()
        if time.time() - last_fetch >= refresh_after:
            refresh()
        cfg = settings()

        # A command is a one-shot: acted on once, then remembered by id so it
        # doesn't fire again.
        if cfg["command_id"] and cfg["command_id"] != last_cmd:
            last_cmd = cfg["command_id"]
            if cfg["command"] == "refresh":
                refresh()
            elif cfg["command"] == "restart":
                print("restart requested from control panel", file=sys.stderr)
                return                    # systemd brings it straight back

        # Jellyfin is a LAN call, so ask every step rather than on the remote
        # poll. Playback shows up within a few seconds.
        bath = fetch_jellyfin()
        step = choose()
        if step:
            show(*step)
        else:
            nap(5, together.FILL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", metavar="DIR", help="render PNGs, no device")
    ap.add_argument("--once", action="store_true", help="push one frame and exit")
    ap.add_argument("--loop", action="store_true", help="rotate screens forever")
    ap.add_argument("--screen", choices=list(SCREENS), help="force one screen")
    args = ap.parse_args()

    if args.preview:
        os.makedirs(args.preview, exist_ok=True)
        dirt, bath, wx, cal = DEMO_DIRT, DEMO_JF, DEMO_WX, {}
        dirt["status"] = wx["status"] = "DEMO"
        dark = {**dirt, "state": "standby", "countdown": "1D 17H",
                "label": "TO GREEN",
                "rows": [{"code": "AS",  "when": "FRI", "state": "dark", "prob": 5},
                         {"code": "LV",  "when": "SAT", "state": "dark", "prob": 2},
                         {"code": "FON", "when": "SAT", "state": "dark", "prob": 2}]}
        sat = {**dirt, "state": "racing", "label": "HOT LAPS",
               "rows": [{"code": "AS",  "when": "FRI",    "state": "dark",   "prob": 18},
                        {"code": "LV",  "when": "NOW", "state": "racing", "prob": 2},
                        {"code": "FON", "when": "NOW", "state": "watch",  "prob": 45}]}
        rain = {**dirt, "state": "rained", "countdown": "4:12", "label": "CALLED",
                "rows": [{"code": "AS",  "when": "NOW", "state": "rained", "prob": 85},
                         {"code": "LV",  "when": "SAT",    "state": "dark",   "prob": 2},
                         {"code": "FON", "when": "SAT",    "state": "dark",   "prob": 2}]}
        for name, dd in (("flag-friday", dirt), ("flag-dark", dark),
                         ("flag-saturday", sat), ("flag-rainout", rain)):
            SCREENS["flag"](dd, bath, wx, cal).save(
                os.path.join(args.preview, f"{name}.png"))
            print(name)
        for name in ("weather", "nascar", "podium", "photo", "services", "jellyfin"):
            SCREENS[name](dirt, bath, wx, cal).save(
                os.path.join(args.preview, f"{name}.png"))
            print(name)
        # Real positions if elements are on disk (python3 starlink.py fetches
        # them); otherwise the offline card, which is also worth seeing.
        sky = SCREENS["starlink"](dirt, bath, wx, cal)
        if isinstance(sky, tuple):
            frames, ms = sky
            big = [f.resize((256, 256), Image.NEAREST) for f in frames]
            big[0].save(os.path.join(args.preview, "starlink.gif"), save_all=True,
                        append_images=big[1:], duration=ms, loop=0)
            frames[0].save(os.path.join(args.preview, "starlink.png"))
        else:
            sky.save(os.path.join(args.preview, "starlink.png"))
        print("starlink")
        return

    dirt, bath, wx, cal = fetch()

    if args.screen:
        push(connect(), SCREENS[args.screen](dirt, bath, wx, cal))
        return

    if args.once:
        name = next((n for n, _ in rotation()
                     if n != "jellyfin" or bath.get("playing")), "flag")
        push(connect(), SCREENS[name](dirt, bath, wx, cal))
        return

    if args.loop:
        return run(connect())

    ap.print_help()


if __name__ == "__main__":
    main()
