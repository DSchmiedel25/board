"""
pixoomodern.py — the Pixoo's modern look: smooth type, soft gradients, round
corners. board.py's own drawings are the classic look, and the owner picks.

Shapes are drawn eight times too big and shrunk, which is what makes them
smooth at 64 dots. Type is the other way round: every stroke is whole dots, so
it stays crisp (see pixootype.py). size and bold only pick which face.

Everything here is handed board.py as b, for its data helpers.
"""

import datetime as dt
import functools
import math
import random
import re

from PIL import Image, ImageDraw, ImageFilter

import pixoohome
import pixooterm
import pixootype
import signholiday
import signhome
import signlink
import signpower
from signemoji import EMOJI

BIG = 8
WHITE, SOFT, DIM = (255, 255, 255), (184, 196, 218), (134, 146, 172)
BLUE, GREEN, AMBER, RED, PURPLE = ((86, 156, 255), (64, 210, 130), (255, 180, 64), (255, 84, 84), (166, 120, 255))
TRACK = (40, 48, 68)                  # the unfilled part of a bar
BACK = {"night": ((16, 22, 44), (8, 10, 22)), "green": ((10, 38, 36), (6, 12, 18)),
        "red": ((66, 14, 22), (18, 6, 12)), "amber": ((54, 36, 10), (14, 10, 12)),
        "purple": ((38, 20, 66), (10, 8, 24)), "blue": ((12, 34, 72), (6, 10, 24))}
SKY = {"clear": ((36, 112, 210), (120, 186, 240)), "cloudy": ((62, 78, 104), (120, 136, 160)),
       "rain": ((26, 42, 70), (62, 86, 120)), "snow": ((70, 92, 130), (150, 170, 200)),
       "storms": ((24, 22, 52), (74, 62, 108)), "night": ((8, 12, 38), (36, 34, 82))}
AFTER_DARK = {"cloudy": ((14, 18, 36), (44, 50, 74)), "rain": ((10, 16, 34), (32, 44, 70)),
              "snow": ((20, 28, 54), (62, 74, 106)), "storms": ((12, 10, 30), (42, 34, 66))}


# ---------------------------------------------------------------- tools

def face(size, bold=False):
    for least, name in ((26, "helvB24"), (18, "helvB18"), (14, "helvB14"), (12, "helvB10"), (10, "helvB08")):
        if bold and size >= least:
            return name
    return "tiny" if size == 6 else "small"


def wide(text, size, bold=False):
    return pixootype.wide(text, face(size, bold))


def fit(text, room, size, bold=False):
    """As much as fits, ending in a word if it can and a dot if it can't."""
    if wide(text, size, bold) <= room:
        return text
    cut = text
    while cut and wide(cut.rstrip() + ".", size, bold) > room:
        cut = cut[:-1]
    head = cut.rpartition(" ")[0]
    if text[len(cut):len(cut) + 1] == " ":
        head = cut
    return head.rstrip(" -,&+/") if len(head) >= .6 * len(cut) and len(head) > 5 else cut.rstrip() + "."


KEEP = {"NASCAR", "ISS", "USA", "TV", "NBC", "FOX", "CBS", "ESPN", "FS1", "TNT", "CW", "PI", "MPH", "NY", "II", "III"}


def nice(text):
    """ALL CAPS, the way the data comes, as people write it."""
    text = " ".join(str(text or "").split())
    if text != text.upper():
        return text
    return " ".join(w if w in KEEP else "-".join(p[:1] + p[1:].lower() for p in w.split("-"))
                    for w in text.split(" ")).replace("Pi-Hole", "Pi-hole").replace("Jellyfin", "Jellyfin")


def blend(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


@functools.lru_cache(maxsize=32)
def _gradient(top, bottom):
    img = Image.new("RGB", (64, 64))
    d = ImageDraw.Draw(img)
    for y in range(64):
        d.line([0, y, 63, y], fill=blend(top, bottom, y / 63))
    return img


THEME = None                          # the holiday a screen is being dressed for


def back(name="night"):
    """A screen's background. Holidays color the plain ones; green, amber and
    red still mean what they say."""
    if THEME and name in ("night", "blue", "purple"):
        return _gradient(*GROUND.get(THEME[2], ((30, 20, 74), (10, 8, 30)))).copy()
    return _gradient(*BACK[name]).copy()


BULBS = {"christmas": ((255, 64, 64), (50, 214, 104), (255, 206, 84), (84, 168, 255))}


def lights(img, found, lit):
    """A string of lights along the top, every other one bright."""
    colors = BULBS.get(found[0]) or [signlink.rgb_of(c) for c in found[1]]
    for x in range(64):
        img.putpixel((x, 0), (34, 44, 44))
    for i in range(10):
        color = colors[i % len(colors)]
        color = color if i % 2 == lit else blend((14, 16, 26), color, .4)
        for dx in range(3):               # one dot tall, so it never touches the words
            img.putpixel((3 + i * 6 + dx, 0), color)
    return img


class Shapes:
    """Draw in dots, eight times finer: with Shapes(img) as s: s.dot(...)"""

    def __init__(self, img):
        self.img = img

    def __enter__(self):
        self.big = Image.new("RGBA", (64 * BIG, 64 * BIG), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.big)
        return self

    def __exit__(self, *a):
        # Shrunk with its see-through part taken along, so edges don't go dark.
        small = self.big.convert("RGBa").resize((64, 64), Image.BOX).convert("RGBA")
        self.img.paste(small, (0, 0), small)

    def _in(self, box):
        return [v * BIG for v in box]

    def dot(self, x, y, r, fill):
        self.d.ellipse(self._in((x - r, y - r, x + r, y + r)), fill=fill)

    def pill(self, x0, y0, x1, y1, fill, r=None):
        self.d.rounded_rectangle(self._in((x0, y0, x1, y1)), radius=BIG * (min(x1 - x0, y1 - y0) / 2 if r is None else r), fill=fill)

    def ring(self, x, y, r, w, fill, start=-90, share=1.0):
        box = self._in((x - r, y - r, x + r, y + r))
        if share >= 1:
            self.d.ellipse(box, outline=fill, width=round(w * BIG))
        elif share > 0:
            self.d.arc(box, start, start + 360 * share, fill=fill, width=round(w * BIG))
            for a in (start, start + 360 * share):            # round ends
                a = math.radians(a)
                self.dot(x + (r - w / 2) * math.cos(a), y + (r - w / 2) * math.sin(a), w / 2, fill)

    def shape(self, points, fill):
        self.d.polygon([(x * BIG, y * BIG) for x, y in points], fill=fill)

    def line(self, points, fill, w):
        self.d.line([(x * BIG, y * BIG) for x, y in points], fill=fill, width=round(w * BIG), joint="curve")
        for x, y in points:
            self.dot(x, y, w / 2, fill)

    def bar(self, x0, x1, y, share, fill, h=2, track=TRACK):
        self.pill(x0, y, x1, y + h, track)
        if share > 0:
            self.pill(x0, y, x0 + max(h, (x1 - x0) * min(1, share)), y + h, fill)


def write(img, x, y, text, size=9, fill=WHITE, bold=False, align="l"):
    """Type sitting on the line y. align: l, m or r."""
    name = face(size, bold)
    letters, up = pixootype.mask(text, name)
    x = round(x - {"l": 0, "m": pixootype.wide(text, name) / 2, "r": pixootype.wide(text, name)}[align])
    img.paste(Image.new(img.mode, letters.size, fill), (x - 1, round(y) - up), letters)


def heading(img, x, y, text, room, fill=WHITE, align="l", most=10):
    """Bold, as large as fits, down to the plain small letters."""
    for size in (12, 10):
        if size <= most and wide(text, size, True) <= room:
            return write(img, x, y, text, size, fill, True, align)
    write(img, x, y, fit(text, room, 9), 9, fill, align=align)


def title(img, text, right="", fill=SOFT, right_fill=DIM):
    heading(img, 3, 10, text, 58 - (wide(right, 9) + 4 if right else 0), fill)
    if right:
        write(img, 61, 10, right, 9, right_fill, align="r")


def tick(s, x, y, r, good=True):
    s.dot(x, y, r, GREEN if good else RED)
    if good:
        s.line([(x - r * .45, y + r * .05), (x - r * .1, y + r * .4), (x + r * .5, y - r * .35)], WHITE, r * .28)
    else:
        s.line([(x, y - r * .5), (x, y + r * .1)], WHITE, r * .3)
        s.dot(x, y + r * .55, r * .18, WHITE)


def empty(text, more="", colors="night", icon=None):
    img = back(colors)
    if icon:
        with Shapes(img) as s:
            icon(s)
    heading(img, 32, 45 if icon else 34, text, 62, align="m")
    if more:
        write(img, 32, 56 if icon else 45, fit(more, 62, 9), 9, SOFT, align="m")
    return img


def slide(img, text, x0, x1, y, size, fill, phase, bold=False):
    """A line that moves if it's too long, fading out at its ends."""
    w, room = wide(text, size, bold), x1 - x0
    if w <= room:
        return write(img, x0, y, text, size, fill, bold)
    span = round(w) + 14
    off = max(0, phase % (span + 12) - 12)                    # rests before it goes
    strip = Image.new("L", (room, 14), 0)
    letters, up = pixootype.mask(text, face(size, bold))
    for x in (-off, span - off):
        strip.paste(255, (x - 1, 10 - up), letters)
    for i in range(4):                                        # soft edges
        for x in ((i,) if off else ()) + (room - 1 - i,):
            column = strip.crop((x, 0, x + 1, 14)).point(lambda v, k=(i + 1) / 5: int(v * k))
            strip.paste(column, (x, 0))
    img.paste(Image.new("RGB", (room, 14), fill), (x0, y - 10), strip)


# ---------------------------------------------------------------- weather

def cloud(s, x, y, k, fill):
    for dx, dy, r in ((-6, 2, 4.2), (0, -1.5, 5.8), (6.4, 1.6, 4.4)):
        s.dot(x + dx * k, y + dy * k, r * k, fill)
    s.pill(x - 10 * k, y + 1 * k, x + 10.6 * k, y + 6.2 * k, fill)


def sky_icon(s, kind, x, y, phase=0, k=1.0, dark=False, moon=True):
    """dark: the sun's down, so nothing peeks out but the moon, if moon."""
    if kind == "clear":
        s.dot(x, y, 9 * k, (255, 206, 84, 70))
        s.dot(x, y, 6.4 * k, (255, 206, 84, 255))
        for i in range(8):
            a = i * math.pi / 4 + phase * .02
            s.line([(x + math.cos(a) * r * k, y + math.sin(a) * r * k) for r in (8.4, 10.2)], (255, 220, 120), 1.4 * k)
    elif kind == "night":
        s.dot(x, y, 7.6 * k, (236, 238, 255))
    else:
        if kind == "cloudy" and (moon or not dark):
            s.dot(x + 5 * k, y - 4 * k, 5 * k, (236, 238, 255) if dark else (255, 206, 84))
        cloud(s, x, y, k, {"rain": (150, 162, 190), "storms": (128, 132, 166)}.get(kind, (168, 178, 206)) if dark else
              {"rain": (196, 208, 228), "storms": (164, 168, 198)}.get(kind, (246, 249, 255)))
        if kind == "storms":
            s.shape([(x + a * k, y + b * k) for a, b in ((1, 5), (-3, 11), (0, 11), (-2, 16), (4, 9), (1, 9), (3, 5))], (255, 214, 74))


def falling(s, kind, phase):
    rnd = random.Random(7)
    if kind in ("rain", "storms"):
        for _ in range(20 if kind == "rain" else 30):
            x, y, v = rnd.uniform(-6, 64), rnd.uniform(0, 80), rnd.choice((1.4, 1.9, 2.5))
            y = (y + phase * v) % 80 - 10
            s.line([(x + (y / 9), y), (x + (y + 3.4) / 9, y + 3.4)], (190, 215, 250, 105), .8)
    elif kind == "snow":
        for _ in range(26):
            x, y, v = rnd.uniform(0, 64), rnd.uniform(0, 74), rnd.choice((.35, .5, .7))
            y = (y + phase * v) % 74 - 5
            s.dot((x + math.sin((y + x) / 8) * 2) % 64, y, rnd.choice((.7, .9, 1.2)), (255, 255, 255, 190))
    elif kind == "night":
        for _ in range(18):
            x, y = rnd.uniform(1, 63), rnd.uniform(1, 38)
            s.dot(x, y, .65, (255, 255, 255, round(110 + 90 * math.sin((phase + x * 9) / 14))))


# A day's weather, nine dots across.
DAYS = {
    "sun": ("....y....", ".y.....y.", "...yyy...", "y..yyy..y", "...yyy...", ".y.....y.", "....y...."),
    "part": (".........", "......yy.", "...wwwyyy", "..wwwwwy.", ".wwwwwww.", "wwwwwwwww", "........."),
    "cloud": (".........", "...www...", "..wwwww..", ".wwwwwww.", "wwwwwwwww", "wwwwwwwww", "........."),
    "rain": ("...www...", "..wwwww..", ".wwwwwww.", "wwwwwwwww", ".........", "..b..b..b", ".b..b..b."),
    "snow": ("...www...", "..wwwww..", ".wwwwwww.", "wwwwwwwww", ".........", ".s..s..s.", "...s..s.."),
    "storm": ("...www...", "..wwwww..", ".wwwwwww.", "wwwwwwwww", "....yy...", "...yy....", "....y....")}
INK = {"w": (224, 233, 248), "b": (104, 178, 255), "s": WHITE, "y": (255, 206, 84)}


def day_kind(day):
    """Which picture: from the forecast's code, or the chance of rain if an
    older forecast has no code."""
    code = day[4] if len(day) > 4 else None
    if code is None:
        return ("snow" if day[1] <= 34 else "rain") if len(day) > 3 and (day[3] or 0) >= 50 else "part"
    return ("storm" if code >= 95 else "snow" if 71 <= code <= 77 or code in (85, 86) else "rain" if code >= 51
            else "cloud" if code >= 3 else "part" if code == 2 else "sun")


LOOK = {"typed": False, "seed": 0}     # how the weather looks this time


def next_look(style):
    """Called as the weather comes up. style: "modern", "typed", or "both" to
    take turns."""
    LOOK["typed"] = style == "typed" or style != "modern" and not LOOK["typed"]
    LOOK["seed"] += LOOK["typed"]         # a new remark each time


def weather(b, dirt, bath, wx, phase=0):
    if wx.get("status") in ("OFFLINE", "UNKNOWN") or "temp" not in wx:
        return empty("No weather", "Trying again")
    if LOOK["typed"]:
        return pixooterm.screen(write, wide, wx, phase * b.WEATHER_STEP, LOOK["seed"],
                                b.is_dark(), THEME and THEME[0])
    kind, dark = b.sky_name(wx.get("code", 0)), b.is_dark()
    img = _gradient(*(dark and AFTER_DARK.get(kind) or SKY[kind])).copy()
    with Shapes(img) as s:
        falling(s, kind, phase)
        if kind == "storms" and phase % 40 < 3:
            s.pill(0, 0, 64, 31, (210, 214, 255, (90, 50, 24)[phase % 40]), 0)
        sky_icon(s, kind, 50, 12, phase, .85, dark, wx.get("code") == 2)
        s.pill(1, 30, 63, 64, (6, 10, 24, 135), 4)
    if kind == "night":                                       # bite the moon
        big = Image.new("L", (512, 512), 0)
        ImageDraw.Draw(big).ellipse([v * 8 for v in (47.4, 1.4, 58.9, 12.9)], fill=255)
        img.paste(_gradient(*SKY[kind]), (0, 0), big.resize((64, 64), Image.BOX))
    big = str(wx["temp"])
    size = 18 if len(big) < 3 else 14
    write(img, 2, 21, big, size, WHITE, True)
    x, y = 4 + wide(big, size, True), 3 if size == 18 else 7
    for dx, dy in ((1, 0), (2, 0), (0, 1), (3, 1), (0, 2), (3, 2), (1, 3), (2, 3)):       # the degree sign
        img.putpixel((x + dx, y + dy), WHITE)
    hi, lo = wx.get("high"), wx.get("low")
    if hi is not None and lo is not None:
        write(img, 3, 29, "H %s  L %s" % (hi, lo), 9, (232, 240, 255))
    if wx.get("status") == "STALE":
        with Shapes(img) as s:
            s.dot(60.5, 26, 1.6, AMBER)
    for i, day in enumerate(wx.get("days", [])[:3]):
        x = 12 + i * 20
        write(img, x, 38, nice(day[0]), 9, (206, 216, 238), align="m")
        for dy, row in enumerate(DAYS[day_kind(day)]):
            for dx, dot in enumerate(row):
                if dot in INK:
                    img.putpixel((x - 5 + dx, 40 + dy), INK[dot])
        write(img, x, 55, str(day[1]), 9, WHITE, align="m")
        write(img, x, 63, str(day[2]), 9, (166, 178, 204), align="m")
    return img


# ---------------------------------------------------------------- racing

SERIES = {"CUP": (255, 196, 40), "XFN": (70, 160, 255), "TRK": (255, 90, 80)}
STATE = {"racing": (GREEN, "On"), "watch": (AMBER, "Watch"), "rained": (RED, "Rained out"), "rain": (RED, "Rained out")}


def dirt_tracks(b, dirt, bath, wx, phase=0):
    if dirt.get("status") in ("OFFLINE", "UNKNOWN") or not dirt.get("rows"):
        return empty("No track news", "Trying again", "amber")
    rows, img = dirt["rows"][:3], back("amber")
    title(img, nice(b.race_date(rows)) or "Dirt tracks", "old" if dirt.get("status") == "STALE" else "", (255, 214, 150), AMBER)
    with Shapes(img) as s:
        for i, r in enumerate(rows):
            color, _ = STATE.get(r.get("state"), ((110, 100, 96), ""))
            s.pill(2, 14.5 + i * 16.5, 62, 29.5 + i * 16.5, (255, 255, 255, 18), 3)
            s.pill(3.5, 17 + i * 16.5, 5.7, 27 + i * 16.5, color)
    for i, r in enumerate(rows):
        color, word = STATE.get(r.get("state"), ((150, 140, 132), ""))
        y, right = 14 + i * 16.5, "%d%%" % r["prob"] if r.get("prob") is not None else ""
        write(img, 8, round(y + 7.4), {"LV": "Lebanon", "FON": "Fonda", "AS": "Albany"}.get(r["code"], nice(r["code"])), 9,
              WHITE if word else SOFT, True)
        write(img, 60, round(y + 7.4), right, 9, (130, 190, 255) if (r.get("prob") or 0) >= 30 else SOFT, align="r")
        write(img, 8, round(y + 15.4), fit(word if r.get("state") in ("rained", "rain") else nice(r.get("name") or r.get("when") or word), 52, 8),
              8, color if r.get("state") in ("rained", "rain") else (186, 170, 148) if word else DIM)
    return img


def nascar(b, dirt, bath, wx, phase=0):
    nc = wx.get("nascar") or {}
    rows = nc.get("rows") or []
    if not rows:
        return empty("NASCAR", "Nothing scheduled")
    img = back("night")
    if nc.get("live"):
        with Shapes(img) as s:
            s.pill(2, 2.5, 23, 11.5, RED)
        write(img, 12, 10, "LIVE", 8, WHITE, True, "m")
        slide(img, nice(nc.get("venue") or "NASCAR"), 26, 62, 10, 10, WHITE, phase, True)
    else:
        slide(img, nice(nc.get("venue") or "NASCAR"), 3, 62, 10, 10, WHITE, phase, True)
    with Shapes(img) as s:
        for i, r in enumerate(rows[:3]):
            s.pill(2, 14.5 + i * 16.5, 62, 29.5 + i * 16.5, (255, 255, 255, 20), 3)
            s.pill(3.5, 17 + i * 16.5, 5.7, 27 + i * 16.5, SERIES.get(r["label"], BLUE))
    for i, r in enumerate(rows[:3]):
        y = 14 + i * 16.5
        name = {"CUP": "Cup", "XFN": "Xfinity", "TRK": "Trucks"}.get(r["label"], nice(r["label"]))
        write(img, 8, round(y + 7), name, 8, SOFT)
        write(img, 60, round(y + 7), r.get("net", ""), 8, DIM, align="r")
        write(img, 8, round(y + 15.4), "Racing now" if r.get("live") else nice(r.get("when", "")), 9,
              GREEN if r.get("live") else WHITE, True)
    return img


FIELD_TOP, FIELD_ROW = 23, 11


def field_span(rows):
    return len(rows) * FIELD_ROW + FIELD_ROW


def race_field(b, dirt, bath, wx, phase=0):
    rows, info = b.race_order(wx.get("nascar") or {})
    if not rows:
        return empty("Race field", "Nothing yet")
    img = back("night")
    series, live = info.get("series", "CUP"), info.get("state") == "in"
    name = {"CUP": "Cup", "XFN": "Xfinity", "TRK": "Trucks"}.get(series, nice(series))
    label = "Finish" if info.get("kind") == "result" else nice(info.get("label") or "Last race")
    height = 64 - FIELD_TOP
    panel = img.crop((0, FIELD_TOP, 64, 64))
    span, moving = field_span(rows), len(rows) * FIELD_ROW > height
    offset = (phase // b.MARQUEE_PX) % span if moving else 0
    for start in ((-offset, span - offset) if moving else (0,)):
        for i, row in enumerate(rows):
            y = start + i * FIELD_ROW
            if not -FIELD_ROW < y < height:
                continue
            medal = {0: (255, 206, 72), 1: (206, 214, 228), 2: (226, 150, 92)}.get(i, DIM)
            write(panel, 12, y + 9, str(row[0]), 9, medal, i < 3, "r")
            write(panel, 16, y + 9, fit(nice(row[1]), 46, 9), 9, WHITE if i < 3 else (214, 222, 238), i < 3)
    if moving:                                                # rows melt away at the edges
        clear = img.crop((0, FIELD_TOP, 64, 64))
        mask = Image.new("L", (64, height), 0)
        for i in range(5):
            for y in (i, height - 1 - i):
                ImageDraw.Draw(mask).line([0, y, 63, y], fill=230 - i * 46)
        panel.paste(clear, (0, 0), mask)
    img.paste(panel, (0, FIELD_TOP))
    with Shapes(img) as s:
        s.dot(5, 6.8, 2.2, RED if live else SERIES.get(series, BLUE))
    heading(img, 10, 10, "%s %s" % (name, nice(info.get("venue"))), 52)
    write(img, 3, 19, "Live" if live else label, 9, RED if live else SOFT)
    return img


# ---------------------------------------------------------------- house

def services(b, dirt, bath, wx, phase=0):
    svc = wx.get("services") or {}
    if svc.get("offline") or not svc.get("rows"):
        return empty("No answer", "Uptime Kuma", "night", lambda s: tick(s, 32, 20, 9, False))
    rows, down = svc["rows"], svc.get("down") or []
    img = back("red" if down else "green")
    with Shapes(img) as s:
        tick(s, 8, 8, 5, not down)
        for i, r in enumerate(rows[:5]):
            s.dot(5, 22.4 + i * 9.4, 1.8, DIM if r.get("unknown") else GREEN if r["up"] else RED)
    heading(img, 16, 12, "%d down" % len(down) if down else "All good", 46)
    extra = len(rows) - 5
    for i, r in enumerate(rows[:5]):
        y = round(25.6 + i * 9.4)
        if extra > 0 and i == 4:
            write(img, 10, y, "and %d more" % (extra + 1), 9, SOFT)
            break
        write(img, 10, y, fit(nice(r["name"]), 52, 9), 9, SOFT if r["up"] else WHITE, not r["up"])
    return img


GLIDE_MS, GLIDE_HOLD = 150, 14            # a frame, and how many it rests at each end


def glide(art):
    """A picture that fills the screen, moving along whichever side is too long
    for it and back, so all of it gets seen."""
    art = art.convert("RGB")
    far = max(art.size) - 64
    at = lambda n: art.crop((n, 0, n + 64, 64) if art.width > 64 else (0, n, 64, n + 64))
    if far < 1:
        return art
    steps = min(16, far)
    stops = [round(far * k / steps) for k in range(steps + 1)]
    return [at(n) for n in [0] * GLIDE_HOLD + stops[1:-1] + [far] * GLIDE_HOLD + stops[-2:0:-1]], GLIDE_MS


def intermission(art, left):
    """Its poster gone dark behind a pause sign, with how long is left."""
    if art is None:
        img = back("purple").copy()
    else:
        art = art.convert("RGB")
        x, y = (art.width - 64) // 2, (art.height - 64) // 2
        img = art.crop((x, y, x + 64, y + 64)).filter(ImageFilter.GaussianBlur(1.2))
        img = Image.blend(img, Image.new("RGB", (64, 64), (6, 6, 14)), .66)
    y = 26 if left else 32
    with Shapes(img) as s:
        s.ring(32, y, 17, 2, WHITE)
        s.pill(25, y - 8, 30, y + 8, WHITE, 1.4)
        s.pill(34, y - 8, 39, y + 8, WHITE, 1.4)
    if left:
        write(img, 32, 57, "%d min left" % left if left < 100 else "%dh %dm left" % divmod(left, 60), 10, WHITE, True, "m")
    return img


def poster(art, title):
    """A movie's poster, or its name if it hasn't one."""
    return glide(art) if art is not None else spread(str(title).upper(), WHITE, 2, 61, (14, 12, 10, 6), lambda: back("purple").copy())


def jellyfin(b, dirt, bath, wx, phase=0):
    """The poster, filling the screen, with nothing on it. The sign has the
    words. They're only here for something with no poster."""
    art, name = bath.get("art"), str(bath.get("title") or "Jellyfin")
    if bath.get("rest"):
        return intermission(art, bath.get("left"))
    if art is not None:
        return glide(art)
    img = back("purple")
    with Shapes(img) as s:
        s.dot(32, 21, 13, (*PURPLE, 60))
        s.dot(32, 21, 10, PURPLE)
        s.shape([(29, 15.6), (29, 26.4), (37.6, 21)], WHITE)
    sub = "  ".join(x for x in (bath.get("sub"), "paused" if bath.get("paused") else "") if x)
    slide(img, name, 3, 61, 49 if sub else 56, 10, WHITE, phase, True)
    if sub:
        write(img, 3, 58, fit(sub, 58, 9), 9, (200, 208, 226))
    if bath.get("pct") is not None:
        with Shapes(img) as s:
            s.bar(3, 61, 60.6, bath["pct"] / 100, DIM if bath.get("paused") else PURPLE, 1.8, (255, 255, 255, 60))
    return img


def reminders(now, found):
    img, rows = back("blue"), []                  # rows: (words, whether it starts one)
    for n, what in enumerate(found[:4]):
        words, lines = nice(what).split(), [""]
        for word in words:
            if lines[-1] and wide(lines[-1] + " " + word, 9) > 51:
                lines.append("")
            lines[-1] = (lines[-1] + " " + word).strip()
        most = 4 - len(rows) - (len(found[:4]) - n - 1)               # leave a line for each of the others
        if len(lines) > most:
            lines = lines[:most - 1] + [" ".join(lines[most - 1:])]
        rows += [(fit(line, 51, 9), not k) for k, line in enumerate(lines)]
    title(img, "To do", now.strftime("%-m/%-d"), WHITE, SOFT)
    with Shapes(img) as s:
        if not found:
            tick(s, 32, 28, 9)
        for i, (_, first) in enumerate(rows):
            if first:
                s.ring(5.6, 20.5 + i * 11, 3, 1, AMBER)
    if not found:
        write(img, 32, 52, "All clear", 10, SOFT, align="m")
    for i, (line, _) in enumerate(rows):
        write(img, 11, 24 + i * 11, line, 9, WHITE)
    return img


def pi(b, sysnet):
    s_, img = sysnet or {}, None
    ill = signhome.troubles(s_)
    rows = []
    if s_.get("temp_c"):
        rows.append(("Temp", "%d\u00b0C" % round(s_["temp_c"]), s_["temp_c"] / 90, s_["temp_c"] >= signhome.HOT))
    for x in s_.get("disks") or []:
        main = x["mount"] == "/"
        gone = x.get("missing")
        rows.append(("Storage" if main else nice(signhome.plain(x["mount"].rstrip("/").split("/")[-1]))[:9],
                     "Missing" if gone else "%d%%" % x["pct"], 0 if gone else x["pct"] / 100,
                     gone or x["pct"] >= (signhome.FULL if main else signhome.PACKED)))
    if s_.get("mem"):
        rows.append(("Memory", "%d%%" % s_["mem"]["pct"], s_["mem"]["pct"] / 100, False))
    if not rows:
        return empty("Raspberry Pi", "No readings yet", "green")
    img = back("red" if ill else "green")
    other = {"power": "Low power", "internet": "No internet", "tailscale": "Tailscale off"}
    word = next((other[k] for k, _ in ill if k in other), "Needs a look" if ill else "Healthy")
    with Shapes(img) as s:
        tick(s, 8, 8, 5, not ill)
        for i, (_n, _v, share, bad) in enumerate(rows[:4]):
            s.bar(3, 61, 25 + i * 11.6, share, RED if bad else GREEN, 1.8, (255, 255, 255, 38))
    heading(img, 16, 12, word, 47)
    for i, (name, value, _s, bad) in enumerate(rows[:4]):
        write(img, 3, round(23.6 + i * 11.6), fit(name, 55 - wide(value, 9), 9), 9, SOFT)
        write(img, 61, round(23.6 + i * 11.6), value, 9, RED if bad else WHITE, True, "r")
    return img


def count(n):
    """8,925, or 41.9K once there isn't room to care."""
    return "{:,}".format(n) if n < 10000 else "%.1fK" % (n / 1000) if n < 99950 else "%dK" % round(n / 1000) if n < 999500 else "%.1fM" % (n / 1e6)


def pihole(b, dirt, bath, wx, phase=0):
    """How much it has blocked, over a day of what the house looked up."""
    ph = wx.get("pihole") or {}
    if not ph.get("total"):
        return empty("No answer", "Pi-hole", "night", lambda s: tick(s, 32, 20, 9, False))
    on = ph.get("enabled", True)
    img = back("green" if on else "red")
    past, wide_ = [(a, z) for a, z in ph.get("history") or [] if a >= 0], 58
    if len(past) >= 12 and max(a for a, _ in past) > 0:
        cols = []
        for i in range(wide_):                    # the day in as many columns as there's room for
            part = past[i * len(past) // wide_:max(i * len(past) // wide_ + 1, (i + 1) * len(past) // wide_)]
            cols.append([sum(v[k] for v in part) / len(part) for k in (0, 1)])
        most = max(a for a, _ in cols) or 1
        d = ImageDraw.Draw(img)
        for i, (every, cut) in enumerate(cols):
            tall = [0 if v <= 0 else max(1, round(v / most * 20)) for v in (every, min(cut, every))]
            for h, color in zip(tall, ((52, 84, 92), GREEN if on else RED)):
                if h:
                    d.line([3 + i, 62 - h, 3 + i, 61], fill=color)
    if not on:
        with Shapes(img) as s:
            tick(s, 8, 8, 5, False)
        heading(img, 16, 12, "Paused", 46)
        write(img, 3, 24, "Pi-hole isn't", 9, SOFT)
        write(img, 3, 34, "blocking", 9, SOFT)
        return img
    share = "%d%%" % round(ph.get("pct") or 0)
    write(img, 3, 20, share, next((z for z in (18, 14) if wide(share, z, True) <= 47), 12), WHITE, True)
    with Shapes(img) as s:
        tick(s, 56.4, 10, 4.4)
    write(img, 3, 30, "Pi-hole", 9, GREEN)
    blocked = "Blocked %s" % count(ph.get("blocked") or 0)
    write(img, 3, 39, blocked if wide(blocked, 9) <= 58 else blocked[8:], 9, WHITE)
    return img


def bathroom(b, dirt, bath, wx, phase=0):
    """How BathroomReport did on its last whole day: visitors against the week
    before, eight days of them as a line, and what Google sent. A best-ever
    day gets a gold title; numbers more than a day old say which day."""
    br = wx.get("bathroom") or {}
    if br.get("people") is None:
        return empty("No numbers", "Bathroom site", "night", lambda s: tick(s, 32, 20, 9, False))
    img = back("blue")
    day = dt.date.fromisoformat(br["day"])
    when = "%d/%d" % (day.month, day.day) if br.get("stale") else day.strftime("%a")
    if br.get("record"):
        title(img, "Best day!", when, AMBER, AMBER if br.get("stale") else DIM)
    else:
        title(img, "Old data" if br.get("stale") else "Bathroom", when, AMBER if br.get("stale") else SOFT, AMBER if br.get("stale") else DIM)
    people = count(br["people"])
    size = next((z for z in (18, 14) if wide(people, z, True) + 2 + wide("people", 9) <= 58), 12)
    write(img, 3, 31, people, size, WHITE, True)
    write(img, 5 + wide(people, size, True), 31, "people", 9, SOFT)
    pct = br.get("pct")
    if pct is not None:
        up = pct >= 0
        line = ("+%d%%" if up else "%d%%") % pct + " vs week"
        write(img, 3, 40, fit(line, 58, 9), 9, GREEN if up else RED)
    spark = [v for v in br.get("spark") or []][-8:]
    if len(spark) >= 2:
        lo, hi = min(spark), max(spark)
        top, bottom = 43.5, 50.5
        pts = [(4 + i * 56 / (len(spark) - 1), bottom - (v - lo) / ((hi - lo) or 1) * (bottom - top))
               for i, v in enumerate(spark)]
        with Shapes(img) as s:
            s.line(pts, (*BLUE, 200), 1.1)
            s.dot(*pts[-1], 1.8, AMBER if br.get("record") else WHITE)
    if br.get("clicks") is not None:
        g = "%s clicks" % count(br["clicks"])        # from Google; how often it was shown, dimmer
        write(img, 3, 61, g, 9, WHITE)
        seen = count(br.get("shown") or 0)
        if wide(g, 9) + wide(seen, 9) + 4 <= 58:
            write(img, 61, 61, seen, 9, DIM, align="r")
    elif br.get("taps") is not None:
        write(img, 3, 61, "%d taps in app" % br["taps"], 9, SOFT)
    return img


def bolt(s, x, y, k, fill):
    s.shape([(x + a * k, y + b * k) for a, b in ((1.6, -8), (-5, 1.4), (-.6, 1.4), (-1.8, 8), (5, -2), (.6, -2))], fill)


def time_words(found, now):
    """signpower's times, as people write them: "Thu 1 AM - 7 PM"."""
    clock = lambda t: t.strftime("%-I %p")
    start, end = found["start"], found["end"]
    day = lambda t: "" if t.date() == now.date() else t.strftime("%a ")
    if start <= now:
        return "Until %s%s" % (day(end), clock(end))
    if end - start < dt.timedelta(hours=20):
        both = "%s%s\u2013%s" % (day(start), clock(start).replace(" ", "").lower(), clock(end).replace(" ", "").lower())
        if wide(both, 9) <= 58:
            return both
    return "From %s%s" % (day(start), clock(start))


def power(b, found, now):
    if not found:
        return empty("Low risk", "Power outage", "green", lambda s: [s.dot(32, 20, 12, (*GREEN, 50)), bolt(s, 32, 20, 1, GREEN)])
    high = found["level"] == signpower.HIGH
    color = RED if high else AMBER
    img = back("red" if high else "amber")
    with Shapes(img) as s:
        s.dot(13, 20.5, 8, (*color, 60))
        bolt(s, 13, 20.5, .8, color)
        s.pill(2, 50, 62, 62.5, (255, 255, 255, 24), 4)
    write(img, 32, 9, "Outage risk", 9, SOFT, align="m")
    heading(img, 25, 24, "High" if high else "Raised", 37, color)
    write(img, 32, 38, time_words(found, now), 9, WHITE, align="m")
    why = ("Gusts %d mph" % found["gust"] if found.get("gust", 0) >= 40 else "Freezing rain" if "ice" in found["why"]
           else "Wet snow" if "snow" in found["why"] else "Weather alert")
    write(img, 32, 47, why, 9, SOFT, align="m")
    write(img, 32, 59, "Charge up", 9, WHITE, align="m")
    return img


KIND = re.compile(r"^(.*?)\s*\b(WARNING|WATCH|ADVISORY|STATEMENT|OUTLOOK|ALERT)\b\s*(.*)$")


def hours(text):
    """"FROM THU 1AM" -> "from Thu 1 AM"."""
    text = re.sub(r"(\d)([AP]M)\b", r"\1 \2", text)
    return " ".join(w.lower() if w in ("FROM", "TO", "IN", "MIN", "UNTIL") else w if w in ("AM", "PM") else nice(w) for w in text.split())


def alert(b, words):
    """What the sign is saying about the weather, large."""
    if words and isinstance(words[0], dict):
        return statement(b, words[0])
    text = " ".join(" ".join(words).split())
    found = KIND.match(text)
    if found:
        what, kind, when = found.groups()
        what, foot = nice(what or "Weather"), [nice(kind), hours(when)]
        serious = kind == "WARNING" or what == "Tornado"
        color, img = (RED, back("red")) if serious else (AMBER, back("amber"))
    else:                                                     # "RAIN IN 20 MIN"
        what, _, when = text.partition(" IN ")
        what, foot, color, img = nice(what or "Rain"), ["in " + hours(when)] if when else [], BLUE, back("blue")
    with Shapes(img) as s:
        if color == BLUE:
            cloud(s, 32, 12, 1, (236, 243, 255))
            for i in range(3):
                x = 26 + i * 6
                if what == "Snow":
                    s.dot(x, 22, 1.4, WHITE)
                else:
                    s.line([(x + .8, 20.6), (x - .4, 24)], BLUE, 1.5)
        else:
            s.line([(32, 4), (42.2, 20.6), (21.8, 20.6), (32, 4)], color, 2)
            s.shape([(32, 4), (42.2, 20.6), (21.8, 20.6)], color)
            s.line([(32, 9.5), (32, 14.6)], WHITE if color == RED else (40, 24, 4), 2)
            s.dot(32, 18, 1.2, WHITE if color == RED else (40, 24, 4))
    foot = [f for f in foot if f]
    if wide(what, 10, True) <= 62:
        heading(img, 32, 37 if len(foot) > 1 else 40, what, 62, align="m", most=12)
    else:
        parts = what.split()
        cuts = [(" ".join(parts[:i]), " ".join(parts[i:])) for i in range(1, len(parts))] or [(what,)]
        lines = min(cuts, key=lambda p: max(wide(x, 9) for x in p))
        size = 10 if max(wide(x, 10, True) for x in lines) <= 62 else 9
        for i, line in enumerate(lines):
            write(img, 32, 34 + i * 11, fit(line, 63, size, size == 10), size, WHITE, size == 10, "m")
        foot = foot[-1:]                                      # when, if there's a when
    tint = blend(color, WHITE, .45)
    for i, line in enumerate(foot):
        write(img, 32, 59 - 11 * (len(foot) - 1 - i), fit(line, 63, 9), 9, tint if i else blend(tint, WHITE, .3), align="m")
    return img


def _tokens(text):
    """Words and emoji: (what it is, whether it follows a space)."""
    out, spaced = [], False
    for ch in text:
        if ch == " ":
            spaced = True
        elif ch in EMOJI or not out or spaced or out[-1][0] in EMOJI:
            out.append([ch, spaced])
            spaced = False
        else:
            out[-1][0] += ch
    return out


def _wrap(text, size, room):
    """Lines of [(piece, x)], each with how wide it is. None if a word won't fit."""
    lines, x, neat = [[]], 0, True
    for piece, spaced in _tokens(text):
        while piece:
            w = 16 if piece in EMOJI else wide(piece, size, True)
            gap = (4 if spaced else 2 if piece in EMOJI or lines[-1][-1][0] in EMOJI else 1) if lines[-1] else 0
            if x + gap + w <= room:
                lines[-1].append((piece, x + gap))
                x += gap + w
                break
            if w > room:                                      # one long word: break it where it fills
                neat, n = False, len(piece)
                if lines[-1]:
                    lines.append([])
                while wide(piece[:n], size, True) > room:
                    n -= 1
                lines[-1].append((piece[:n], 0))
                x, piece = wide(piece[:n], size, True), piece[n:]
                if not piece:
                    break
                lines.append([])
                x = 0
                continue
            lines.append([])
            x = 0
    ends = lambda line: line[-1][1] + (16 if line[-1][0] in EMOJI else wide(line[-1][0], size, True))
    return [(line, ends(line)) for line in lines if line], neat


# How far down to the next line, and how tall a capital is.
STEP, CAP = {18: 21, 14: 16, 12: 13, 10: 11, 6: 8}, {18: 19, 14: 14, 12: 11, 10: 8, 6: 6}


def _tall(line, size, step=STEP):
    return max(18, step[size]) if any(p in EMOJI for p, _ in line) else step[size]


def _line(img, line, left, y, high, size, ink, first=None):
    """One of _wrap's lines. first is another color for its first piece."""
    for i, (piece, x) in enumerate(line):
        if piece in EMOJI:
            for dx, column in enumerate(signlink.typeset([("white", piece)])[:16]):
                for dy, dot in enumerate(column):
                    if any(dot) and 0 <= left + x + dx < 64 and 0 <= y + 1 + dy < 64:
                        img.putpixel((left + x + dx, y + 1 + dy), tuple(dot))
        else:
            write(img, left + x, y + (high + CAP[size]) // 2, piece, size, first if first and not i else ink, True)


def spread(text, ink, top, room, sizes, ground):
    """Words as large as fits between top and top + room, or a few pages if
    there are a lot. ground() draws what's behind them."""
    step = {**STEP}
    high = lambda line, size: _tall(line[0], size, step)
    text = " ".join(str(text or "").split())
    for size in sizes:
        lines, neat = _wrap(text, size, 60)
        if neat and sum(high(x, size) for x in lines) <= room:
            break
    else:
        step[6] = 7                                           # closer together, if that's what it takes

    def split(limit):
        out = [[]]
        for line in lines:
            if out[-1] and sum(high(x, size) for x in out[-1]) + high(line, size) > limit:
                out.append([])
            out[-1].append(line)
        return out
    fewest = len(split(room))                                 # and about as much on each
    pages = next(p for p in map(split, range(1, room + 1)) if len(p) == fewest)
    out = []
    for page in pages:
        img = ground()
        y = top + (room - sum(high(x, size) for x in page)) // 2
        for line, w in page:
            h = high((line, w), size)
            _line(img, line, 32 - w // 2, y, h, size, ink)
            y += h
        out.append(img)
    return out[0] if len(out) == 1 else (out[:8], 4000)


def _ink(color):
    ink = signlink.rgb_of(color or "white")
    return blend(ink, WHITE, .3 if ink[2] > 150 and max(ink[:2]) < 120 else 0)         # blue is hard to read on dark


def _listed(said, ground):
    """Several from one person, oldest first, each after the time it was sent.
    A list too long for the screen slides up to bring in the next."""
    top, room, gap = 14, 49, 3
    for size in (12, 10, 6, 10):
        lines, spans, y, neat = [], [], 0, True               # [(line, y, height, color, whether it begins one)]
        for m in said["list"]:
            wrapped, fits = _wrap("%s %s" % (m["at"], m["text"]), size, 60)
            neat, began = neat and fits, y
            for n, (line, _) in enumerate(wrapped):
                lines.append((line, y, _tall(line, size), _ink(m.get("color")), not n))
                y += _tall(line, size)
            spans.append((began, y))
            y += gap
        if neat and y - gap <= room:
            break

    def at(offset, moving=False):
        """Lines cut off by an edge are only for while it's moving."""
        img = ground()
        head = img.crop((0, 0, 64, 12))
        for line, y, high, ink, new in lines:
            if -high < y - offset < room if moving else 0 <= y - offset <= room - high:
                _line(img, line, 2, top + y - offset, high, size, ink, SOFT if new else None)
        img.paste(head, (0, 0))
        return img
    if spans[-1][1] <= room:
        return at(-((room - spans[-1][1]) // 2))
    # Where it stops: with the next one all in view, and a whole line at the top.
    stops, tops = [0], [y for _, y, _, _, _ in lines]
    for began, end in spans:
        while end - stops[-1] > room:
            want = end - room if end - began <= room else max(began, stops[-1] + room - 2 * STEP[size])
            stops.append(min((t for t in tops if t >= min(want, end - room) and t > stops[-1]), default=end - room))
    frames, stay = [], max(1, 60 // len(stops) - 3)
    for was, stop in zip([None] + stops, stops):
        frames += [at(round(was + (stop - was) * k / 4), True) for k in (1, 2, 3)] if was is not None and stay > 1 else []
        frames += [at(stop)] * stay
    return frames[-60:], 250


def message(b, said):
    """Somebody's message in the color they picked, under their name, or a
    list of them if they've sent several."""
    who, ink = " ".join(str(said.get("who") or "").split()), _ink(said.get("color"))
    name = nice(who)
    if wide(name, 10, True) > 62:                             # too long, so just the first
        name = name.split(" ")[0]

    def ground():
        img = _gradient(blend((18, 22, 44), ink, .16), (7, 8, 18)).copy()
        if who:
            with Shapes(img) as s:
                s.pill(0, 0, 64, 12, (*blend((10, 12, 22), ink, .3), 255), 0)
            write(img, 32, 9, fit(name, 62, 10, True), 10, WHITE, True, "m")
        return img
    if said.get("list"):
        return _listed(said, ground)
    top = 15 if who else 2
    return spread(said.get("text"), ink, top, 63 - top, (18, 14, 12, 10, 6), ground)


def statement(b, told):
    """A weather statement: what it's about, and when it's over."""
    when = hours(str(told.get("when") or ""))

    def ground():
        img = back("amber")
        with Shapes(img) as s:
            s.line([(32, 2.6), (37.6, 11.6), (26.4, 11.6), (32, 2.6)], AMBER, 1.4)
            s.shape([(32, 2.6), (37.6, 11.6), (26.4, 11.6)], AMBER)
            s.line([(32, 5.6), (32, 8.2)], (40, 24, 4), 1.2)
            s.dot(32, 10.4, .7, (40, 24, 4))
        if when:
            write(img, 32, 61, fit(when, 63, 9), 9, blend(AMBER, WHITE, .45), align="m")
        return img
    return spread(told.get("about"), WHITE, 14, 39 if when else 49, (12, 10, 6), ground)


def timer(b, t, now):
    left = t["ends"] - now
    if left <= 0:
        lit = int(now) % 2
        img = _gradient((255, 96, 84), (196, 36, 60)).copy() if lit else back("red")
        write(img, 32, 31, "Time's", 15, WHITE, True, "m")
        write(img, 32, 46, "up", 15, WHITE, True, "m")
        return img
    color = RED if left <= 60 else AMBER
    img = back("night")
    with Shapes(img) as s:
        s.ring(32, 32, 30, 3.6, TRACK)
        s.ring(32, 32, 30, 3.6, color, share=max(.004, min(1, left / max(1, t.get("secs") or left))))
    left = math.ceil(left)
    words = "%d:%02d" % divmod(left, 60) if left < 3600 else "%d:%02d h" % (left // 3600, left % 3600 // 60)
    write(img, 32, 37, words, 14, WHITE, True, "m")
    write(img, 32, 48, nice(t.get("name") or "Timer"), 9, SOFT, align="m")
    return img


# ---------------------------------------------------------------- holidays

def _star(x, y, r, inner=.42, n=5):
    return [(x + (r if i % 2 == 0 else r * inner) * math.sin(i * math.pi / n),
             y - (r if i % 2 == 0 else r * inner) * math.cos(i * math.pi / n)) for i in range(2 * n)]


def picture(s, name, x, y, k, f, frames):
    """The day's picture, about 40 dots tall at k = 1, centered on x, y."""
    at = lambda a, c: (x + a * k, y + c * k)
    beat = math.sin(f * math.tau / frames)
    if name == "tree":
        s.pill(*at(-2.4, 13), *at(2.4, 20), (122, 74, 40), 1)
        for top, bottom, w, c in ((-1, 15, 15, (18, 120, 66)), (-9, 6, 12, (24, 146, 80)), (-17, -3, 8.6, (34, 170, 96))):
            s.shape([at(0, top), at(w, bottom), at(-w, bottom)], c)
            s.line([at(-w + 1, bottom), at(w - 1, bottom)], c, 1.6 * k)
        lights = ((-4, -5), (3.4, -8), (5, 1), (-6, 3), (0, 0), (9, 11), (-9.6, 12), (1.6, 9), (-3.6, 9.6), (5.4, 6.6))
        for i, (a, c) in enumerate(lights):
            glow = (math.sin(f * math.tau / frames + i * 2.1) + 1) / 2
            color = ((255, 70, 70), (255, 214, 90), (90, 190, 255), (255, 130, 220))[i % 4]
            s.dot(*at(a, c), 2.3 * k, blend((24, 140, 78), color, .35 * glow))
            s.dot(*at(a, c), 1.35 * k, blend(blend(color, (20, 90, 50), .55), color, glow))
        s.dot(*at(0, -18), 5.4 * k, (255, 220, 110, 70))
        s.shape(_star(*at(0, -18), 4.2 * k), (255, 220, 110))
    elif name == "heart":
        k2 = k * (1 + .06 * beat)
        for a, c in ((-6.6, -5), (6.6, -5)):
            s.dot(x + a * k2, y + c * k2, 8.4 * k2, (255, 70, 110))
        s.shape([(x + a * k2, y + c * k2) for a, c in ((-14.2, -1.4), (14.2, -1.4), (0, 15.5))], (255, 70, 110))
        s.shape([(x + a * k2, y + c * k2) for a, c in ((-8, -4), (8, -4), (0, 6))], (255, 70, 110))
        s.dot(x - 8 * k2, y - 7.4 * k2, 2.4 * k2, (255, 170, 190))
    elif name == "clover":
        s.line([at(1, 4), at(2.4, 11), at(6, 16)], (28, 150, 74), 2 * k)
        for turn in (0, 120, 240):
            a = math.radians(turn - 90)
            mx, my = x + 7.4 * k * math.cos(a), y - 1 * k + 7.4 * k * math.sin(a)
            for side in (-1, 1):
                s.dot(mx - side * 3.4 * k * math.sin(a), my + side * 3.4 * k * math.cos(a), 5 * k, (46, 190, 98))
        s.dot(x, y - 1 * k, 4 * k, (46, 190, 98))
    elif name == "egg":
        body = [(x + 11.5 * k * math.sin(t) * (1 + .13 * -math.cos(t)), y - 15 * k * math.cos(t)) for t in
                (i * math.tau / 48 for i in range(48))]
        s.shape(body, (255, 150, 196))
        for yy, c in ((-5, (255, 224, 120)), (3, (130, 214, 255))):
            half = 11.5 * math.sqrt(max(0, 1 - (yy / 15) ** 2)) * (1.09 if yy > 0 else .93)
            s.line([(x + a * k, y + (yy + 1.3 * (1 if i % 2 else -1)) * k) for i, a in enumerate(
                (-half + 1.4 + j * (2 * half - 2.8) / 8 for j in range(9)))], c, 2 * k)
    elif name == "star":
        s.shape(_star(x, y, 17 * k), (255, 255, 255))
        s.shape(_star(x, y, 14.4 * k), (52, 106, 226))
        s.shape(_star(x, y, 9.4 * k), (236, 64, 72))
        s.shape(_star(x, y, 5.6 * k), (255, 255, 255))
    elif name == "pumpkin":
        s.line([at(0, -11), at(1.4, -16)], (76, 150, 70), 3 * k)
        for a, w, c in ((-8, 8, (226, 104, 20)), (8, 8, (226, 104, 20)), (-4.4, 8, (244, 124, 28)), (4.4, 8, (244, 124, 28)), (0, 7, (255, 142, 40))):
            s.d.ellipse([v * BIG for v in (*at(a - w, -12), *at(a + w, 13))], fill=c)
        glow = blend((255, 196, 60), (255, 240, 150), (beat + 1) / 2)
        for m in (-1, 1):
            s.shape([at(m * 9, -1.4), at(m * 3, -1.4), at(m * 6.2, -6.6)], glow)
        s.shape([at(-1.6, 2.4), at(1.6, 2.4), at(0, -.4)], glow)
        s.shape([at(-9.6, 4), at(-5, 5.4), at(-3.6, 4), at(-1.6, 5.8), at(1.6, 5.8), at(3.6, 4), at(5, 5.4), at(9.6, 4),
                 at(5.6, 9.4), at(2.6, 8.2), at(0, 10.2), at(-2.6, 8.2), at(-5.6, 9.4)], glow)
    elif name == "leaf":
        s.line([at(0, 6), at(1.2, 18)], (150, 70, 30), 1.8 * k)
        half = ((0, -17), (3, -10.4), (6.4, -12), (5.6, -5), (10.4, -8.4), (11.4, -4.6), (15.4, -4), (11.6, 1.6), (13, 4.6), (5, 6.4), (5.6, 9.6), (0, 8))
        s.shape([at(a, c) for a, c in half] + [at(-a, c) for a, c in reversed(half)], (236, 104, 34))
        for a, c in ((0, -13), (9.6, -4.6), (-9.6, -4.6)):
            s.line([at(0, 7), at(a, c)], (255, 172, 84), 1 * k)
    elif name == "candle":
        s.pill(*at(-14, 13), *at(14, 16.4), (214, 170, 74))
        s.pill(*at(-1.4, 0), *at(1.4, 14), (214, 170, 74))
        for i in range(9):
            a = (i - 4) * 3.3
            top = -8 if i == 4 else -3.4
            s.pill(*at(a - 1, top), *at(a + 1, 8 if i != 4 else 2), (120, 170, 255) if i % 2 else WHITE)
            lift = .5 * math.sin(f * math.tau / frames * 2 + i)
            s.dot(*at(a, top - 2.4 + lift), 1.9 * k, (255, 190, 60, 110))
            s.dot(*at(a, top - 2.2 + lift), 1.1 * k, (255, 236, 150))


def _firework(s, x, y, age, color):
    if -7 < age < 0:
        s.line([(x, y - age * 5), (x, y - age * 5 + 3)], (255, 230, 170, 200), .9)
    elif 0 <= age < 12:
        fade, r = max(0, 1 - age / 12), 17 * (1 - (1 - age / 12) ** 2.4)
        for i in range(14):
            a = i * math.tau / 14
            drop = age * age * .035
            tail = max(0, r - 4.5)
            p = lambda q: (x + q * math.cos(a), y + q * math.sin(a) + drop)
            s.line([p(tail), p(r)], (*color, round(150 * fade)), .8)
            s.dot(*p(r), .95, (*blend(color, WHITE, .4), round(255 * fade)))
        if age < 3:
            s.dot(x, y, 3.5 - age, (255, 255, 255, round(200 * (1 - age / 3))))


def fireworks(colors, lines=(), frames=36):
    rnd, out = random.Random(11), []
    shows = [(rnd.uniform(12, 52), rnd.uniform(12, 24 if lines else 40), i * frames // 6, colors[i % len(colors)]) for i in range(6)]
    for f in range(frames):
        img = _gradient((12, 10, 40), (6, 6, 18)).copy()
        with Shapes(img) as s:
            for x, y, start, color in shows:
                _firework(s, x, y, (f - start + 7) % frames - 7, color)
        for i, line in enumerate(lines):
            write(img, 32, 60 - 11 * (len(lines) - 1 - i), line, 11, WHITE, True, "m")
        out.append(img)
    return out, 90


GROUND = {"tree": ((14, 26, 58), (6, 10, 28)), "heart": ((74, 12, 46), (24, 6, 26)), "clover": ((8, 52, 40), (4, 18, 22)),
          "egg": ((62, 58, 110), (30, 26, 62)), "star": ((16, 30, 74), (8, 10, 30)), "pumpkin": ((48, 20, 70), (14, 8, 28)),
          "leaf": ((70, 34, 16), (24, 12, 12)), "candle": ((14, 26, 74), (6, 10, 32))}


def holiday(b, found):
    if not found:
        return empty("No holiday", "right now")
    _key, names, name, words = found
    colors = [signlink.rgb_of(c) for c in names]
    lines = [nice(w) for w in (signhome.wrap(words, 13) or ()) if w] if words else []
    if len(lines) == 2 and wide(" ".join(lines), 11, True) <= 60:
        lines = [" ".join(lines)]
    lines = [w.replace("Of", "of").replace("4Th", "4th") for w in lines]
    size = 10 if all(wide(w, 10, True) <= 63 for w in lines) else 9
    if name == "fireworks":
        return fireworks(colors, lines)
    out, frames, rnd = [], 24, random.Random(5)
    k = (1.45, 1.05, .82)[len(lines)]
    y = (33, 26, 20)[len(lines)]
    bits = [(rnd.uniform(0, 64), rnd.uniform(0, 64), rnd.choice((1, 1, 2)), rnd.randrange(len(colors)), rnd.uniform(.5, 1.1)) for _ in range(24)]
    for f in range(frames):
        img = _gradient(*GROUND[name]).copy()
        with Shapes(img) as s:
            for x, y0, turns, c, r in bits:                   # each ends where it began
                yy = (y0 + 64 * turns * f / frames) % 64
                if lines and yy > 60 - 11 * len(lines):      # not over the words
                    continue
                s.dot(x + math.sin(yy / 64 * math.tau) * 2, yy, r, (255, 255, 255, 170) if name == "tree" else (*colors[c], 90))
            picture(s, name, 32, y + (2 if name == "tree" and lines else 0), k, f, frames)
        for i, line in enumerate(lines):
            write(img, 32, 60 - 11 * (len(lines) - 1 - i), line, size, WHITE if i else blend(colors[0], WHITE, .35), size == 10, "m")
        out.append(img)
    return out, 110


def party(b, year, left):
    hot = left <= 10
    img = back("purple")
    with Shapes(img) as s:
        s.ring(32, 32, 30, 3, TRACK)
        s.ring(32, 32, 30, 3, RED if hot else AMBER, share=max(.004, min(1, left / signholiday.LAST)))
    text = str(max(1, math.ceil(left)))
    write(img, 32, 19, str(year), 10, SOFT, True, "m")
    write(img, 32, 46, text, 34 if hot else 28, WHITE, True, "m")
    return img


# ---------------------------------------------------------------- for board.py

def _plans(b):
    now = dt.datetime.now().astimezone()
    return reminders(now, pixoohome.plans(b.DATA_DIR, now))


def _power(b):
    now = dt.datetime.now().astimezone()
    return power(b, pixoohome.power_now(b.DATA_DIR, now), now)


SCREENS = {
    "flag": dirt_tracks, "weather": weather, "nascar": nascar, "podium": race_field,
    "services": services, "jellyfin": jellyfin,
    "agenda": lambda b, dirt, bath, wx, phase=0: _plans(b),
    "pi": lambda b, dirt, bath, wx, phase=0: pi(b, wx.get("sysnet")),
    "holiday": lambda b, dirt, bath, wx, phase=0: holiday(b, pixoohome.holiday_now(b.DATA_DIR, dt.datetime.now())),
    "power": lambda b, dirt, bath, wx, phase=0: _power(b), "pihole": pihole,
    "bathroom": bathroom,
}


def slides(name, bath, wx):
    """Seconds a too-long line takes to go by once, or 0."""
    if name == "jellyfin" and (bath.get("art") is not None or bath.get("rest")):
        return 0
    if name == "jellyfin":
        w, room = wide(str(bath.get("title") or ""), 10, True), 58
    elif name == "nascar":
        nc = wx.get("nascar") or {}
        w, room = wide(nice(nc.get("venue") or "NASCAR"), 10, True), 36 if nc.get("live") else 59
    else:
        return 0
    return (w + 26) / 2 * .22 if w > room else 0


def moves(b, name, wx):
    if name == "podium":
        return len(b.race_order(wx.get("nascar") or {})[0]) * FIELD_ROW > 64 - FIELD_TOP
    return name == "weather" and "temp" in wx and (
        LOOK["typed"] or b.sky_name(wx.get("code", 0)) not in ("clear", "cloudy"))
