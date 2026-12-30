"""
pixooscenes.py — moving pictures for the Pixoo that go with a moment on the
sign: a storm coming, the sun going down, something to see in the sky.

Each takes what the sign said, a dict, and gives a picture, or (frames, ms).
"""

import math
import random

from PIL import Image, ImageChops, ImageFilter

import pixoomodern as px
from pixoomodern import WHITE, Shapes, write

FRAMES, MS = 48, 120
SOFT = (196, 206, 228)
FALLS = {"RAIN": "rain", "STORMS": "storms", "SNOW": "snow", "ICE": "snow"}


def _words(img, top, low, fill=WHITE, y=50):
    """Two lines across the bottom, the first as large as fits."""
    px.heading(img, 32, y, top, 62, fill, "m", 12)
    write(img, 32, y + 11, px.fit(low, 62, 9), 9, SOFT, align="m")
    return img


def _night(top=(6, 10, 30), bottom=(20, 28, 62)):
    return px._gradient(top, bottom).copy()


def _stars(s, f, n=26, floor=38, seed=3):
    rnd = random.Random(seed)
    for _ in range(n):
        x, y, turn = rnd.uniform(1, 63), rnd.uniform(1, floor), rnd.randrange(FRAMES)
        s.dot(x, y, rnd.choice((.5, .6, .8)), (255, 255, 255, round(150 + 80 * math.sin((f + turn) / FRAMES * 4 * math.pi))))


# ---------------------------------------------------------------- weather

def storm(said):
    """Clouds rolling in over a darkening sky, and what they're bringing."""
    kind = FALLS.get(said.get("word"), "rain")
    frames = []
    for f in range(FRAMES):
        t = min(1, f / 26)                                    # in over three seconds, and then it pours
        t = 1 - (1 - t) ** 2
        img = px._gradient(px.blend((52, 74, 112), (14, 20, 38), t), px.blend((104, 122, 150), (40, 48, 72), t)).copy()
        flash = kind == "storms" and f in (32, 33, 41)
        with Shapes(img) as s:
            if flash:
                s.pill(0, 0, 64, 64, (214, 218, 255, 110 if f != 33 else 50), 0)
            if t > .8:
                px.falling(s, kind, f * 2)
            for x, y, k, shade, late in ((14, 6, 1.5, (74, 84, 112), 0), (50, 4, 1.7, (62, 70, 98), 5), (32, 12, 1.6, (92, 102, 132), 10)):
                go = 1 - (1 - max(0, min(1, (f - late) / 22))) ** 2
                px.cloud(s, x + (70 if x > 30 else -46) * (1 - go), y, k, shade)
            if flash:
                px.bolt(s, 34, 27, .9, (255, 226, 120))
            s.pill(0, 39, 64, 64, (6, 10, 24, 120), 0)
        name = {"STORMS": "Storms", "SNOW": "Snow", "ICE": "Ice"}.get(said.get("word"), "Rain")
        frames.append(_words(img, said.get("top") or name, said.get("low") or ("in %d min" % said["mins"] if said.get("mins") else "on the way")))
    return frames, MS


def air(said):
    """Haze drifting past the number."""
    bad = (said.get("aqi") or 0) > 150
    tint = (196, 92, 60) if bad else (206, 150, 74)
    frames = []
    for f in range(FRAMES):
        img = px._gradient(px.blend((20, 20, 28), tint, .55), px.blend((20, 20, 28), tint, .25)).copy()
        with Shapes(img) as s:
            for i, y in enumerate((8, 20, 33, 46)):
                off = (f / FRAMES * 64 * (1 if i % 2 else -1)) % 64
                for x in (off - 64, off, off + 64):
                    s.pill(x + 4 + i * 5, y, x + 44 + i * 5, y + 5, (*px.blend(tint, WHITE, .35), 52))
        img = img.filter(ImageFilter.GaussianBlur(1))
        write(img, 32, 32, str(said.get("aqi")), 18, WHITE, True, "m")
        frames.append(_words(img, str(said.get("word") or "Poor").capitalize(), "Air quality"))
    return frames, MS


# ---------------------------------------------------------------- the sun and the night

def sunset(said=None):
    """A minute of the sun going down behind the hills."""
    frames = []
    for f in range(60):
        t = f / 59
        top = px.blend(px.blend((70, 104, 190), (120, 62, 130), min(1, t * 2)), (18, 16, 58), max(0, t * 2 - 1))
        low = px.blend(px.blend((255, 190, 92), (255, 110, 54), min(1, t * 2)), (92, 40, 104), max(0, t * 2 - 1))
        img = px._gradient(top, low).copy()
        y = 16 + 40 * t
        with Shapes(img) as s:
            if t > .7:
                rnd = random.Random(5)
                for _ in range(14):
                    s.dot(rnd.uniform(1, 63), rnd.uniform(1, 30), .6, (255, 255, 255, round(200 * (t - .7) / .3)))
            for r, a in ((17, 26), (13.5, 46)):
                s.dot(32, y, r, (255, 196, 96, a))
            s.dot(32, y, 10, px.blend((255, 226, 130), (255, 104, 48), t))
            s.shape([(0, 50), (12, 43), (26, 51), (40, 44), (54, 50), (64, 45), (64, 64), (0, 64)], px.blend((74, 52, 96), (20, 16, 44), t))
            s.shape([(0, 58), (16, 52), (34, 58), (50, 53), (64, 58), (64, 64), (0, 64)], px.blend((44, 32, 70), (10, 8, 28), t))
        frames.append(img)
    return frames, 1000


def iss(said):
    """A steady light crossing the stars, the way it will."""
    west = "WEST" in str(said.get("from")) or said.get("from") in ("SOUTH", "NORTH") and "EAST" in str(said.get("to"))
    frames = []
    for f in range(FRAMES):
        img, t = _night(), f / (FRAMES - 1)
        with Shapes(img) as s:
            _stars(s, f)
            at = lambda u: ((4 + 56 * u) if west else (60 - 56 * u), 32 - 24 * math.sin(math.pi * u))
            for i in range(9):
                u = t - i * .018
                if u > 0:
                    s.dot(*at(u), 1.5 - i * .13, (255, 250, 226, 220 - i * 24))
            s.dot(*at(t), 1.9, (255, 253, 240))
        frames.append(_words(img, str(said.get("top") or "ISS"), str(said.get("low") or "")))
    return frames, MS


def meteors(said):
    rnd = random.Random(11)
    paths = [(rnd.uniform(16, 62), rnd.uniform(0, 14), i * 5 + rnd.randrange(3)) for i in range(9)]
    frames = []
    for f in range(FRAMES):
        img = _night((4, 6, 24), (18, 20, 54))
        with Shapes(img) as s:
            _stars(s, f)
            for x, y, start in paths:
                age = f - start
                if 0 <= age < 7:
                    head, tail = age * 4.6, max(0, age * 4.6 - 13)
                    for i in range(7):
                        a, b = (tail + (head - tail) * v / 7 for v in (i, i + 1))
                        s.line([(x - a, y + a * .62), (x - b, y + b * .62)], (255, 250, 220, round((40 + 30 * i) * (1 if age < 5 else .5))), .5 + i * .11)
        frames.append(_words(img, str(said.get("top") or "Meteors"), str(said.get("low") or "")))
    return frames, MS


def aurora(said):
    frames = []
    for f in range(FRAMES):
        img, turn = _night((4, 8, 26), (8, 22, 40)), f / FRAMES * 2 * math.pi
        glow = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        dots = glow.load()
        for x in range(64):
            edge = 27 + 4 * math.sin(x / 9 + turn) + 2.5 * math.sin(x / 4.3 - turn * 2)
            tall = 17 + 5 * math.sin(x / 7 - turn)
            shine = .62 + .38 * math.sin(x / 3.1 + turn * 2) * math.sin(x / 11 - turn)
            for y in range(max(0, int(edge - tall)), min(40, int(edge) + 2)):
                k = 1 - (edge - y) / tall
                if 0 <= k <= 1.1:
                    dots[x, y] = (*px.blend((150, 80, 220), (70, 240, 150), min(1, k * 1.25)), round(215 * min(1, k) * shine))
        with Shapes(img) as s:
            _stars(s, f, 18)
        img.paste(glow, (0, 0), glow)
        frames.append(_words(img, str(said.get("top") or "Aurora"), str(said.get("low") or "")))
    return frames, MS


def eclipse(said):
    """The shadow crossing the moon, which goes red."""
    frames = []
    for f in range(FRAMES):
        img, t = _night((4, 5, 18), (12, 14, 38)), min(1 if said.get("total", True) else .6, f / 36)
        with Shapes(img) as s:
            _stars(s, f, 16)
            s.dot(32, 20, 14, (238, 236, 222))
            for x, y, r in ((27, 15, 3), (36, 23, 4), (30, 27, 2), (38, 13, 2)):
                s.dot(x, y, r, (212, 208, 194))
        shade = img.copy()
        with Shapes(shade) as s:
            s.dot(32, 20, 14.4, (150, 52, 30))
        hide = Image.new("RGB", (64, 64))
        with Shapes(hide) as s:
            s.dot(32 - 44 * (1 - t), 20, 21, WHITE)
        disc = Image.new("RGB", (64, 64))
        with Shapes(disc) as s:
            s.dot(32, 20, 14.4, WHITE)
        img.paste(shade, (0, 0), ImageChops.multiply(hide, disc).convert("L"))
        frames.append(_words(img, str(said.get("top") or "Eclipse"), str(said.get("low") or "")))
    return frames, MS


# ---------------------------------------------------------------- the rest

def update(said):
    img = px.back("blue" if "blue" in px.BACK else "night")
    with Shapes(img) as s:
        s.ring(32, 19, 14, 2, WHITE)
        s.pill(30.4, 11, 33.6, 21, WHITE, 1)
        s.shape([(25.5, 19.5), (38.5, 19.5), (32, 27)], WHITE)
    new = said.get("new") or [{"name": "Jellyfin", "v": "13.0"}]
    one = len(new) == 1
    return _words(img, new[0]["name"] if one else "%d updates" % len(new), new[0]["v"] + " is out" if one else ", ".join(n["name"] for n in new))


def battery(said):
    """The backup battery, down to what's left."""
    pct = max(0, min(100, said.get("pct") or 0))
    bad = pct <= 10
    img, color = px.back("red" if bad else "amber"), px.RED if bad else px.AMBER
    with Shapes(img) as s:
        s.pill(9, 7, 52, 31, WHITE, 5)
        s.pill(11, 9, 50, 29, px.blend(color, (10, 10, 16), .82), 3.5)
        s.pill(53, 14, 56, 24, WHITE, 1.4)
        s.pill(13, 11, 13 + max(3, 35 * pct / 100), 27, color, 2)
    return _words(img, "%d%%" % pct, str(said.get("low") or "Charge it").capitalize())


def starlink(said=None):
    """The dish, with nothing getting through."""
    img = px.back("amber")
    with Shapes(img) as s:
        s.shape([(15, 14), (43, 8), (46, 15), (18, 21)], WHITE)
        s.line([(31, 16), (33, 31)], WHITE, 2.4)
        s.line([(24, 32), (42, 32)], WHITE, 2.4)
        for a, b in (((48, 20), (57, 29)), ((57, 20), (48, 29))):
            s.line([a, b], px.AMBER, 2.4)
    return _words(img, "Starlink", "is down")


SCENES = {"storm": storm, "air": air, "battery": battery, "starlink": starlink, "sunset": sunset, "iss": iss, "meteors": meteors, "aurora": aurora, "eclipse": eclipse, "update": update}


def draw(said):
    return SCENES[said["scene"]](said)
