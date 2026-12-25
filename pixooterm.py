"""
pixooterm.py — the Pixoo's weather, typed out like a terminal.

Clouds and suns made of punctuation, after wttr.in. It takes turns with the
other weather screen (see pixoomodern.LOOK). It types itself in, the weather
moves, and now and then somebody goes by.
"""

import math
import random

from PIL import Image

import pixootype
import signsky

BLACK = (5, 6, 10)
WHITE, GRAY, DIM = (226, 230, 238), (128, 136, 152), (74, 82, 98)
YELLOW, ORANGE, RED = (255, 214, 84), (255, 166, 77), (255, 104, 92)
GREEN, CYAN, BLUE, ICE = (110, 226, 130), (90, 222, 232), (92, 160, 255), (160, 212, 255)

CLOUD = ("   .--.    ", " .-(    ). ", "(___.__)__)")
SUN = (("   \\   /   ", "    .-.    ", " - (   ) - ", "    `-'    ", "   /   \\   "),
       ("     |     ", "  \\ .-. /  ", "   (   )   ", "  / `-' \\  ", "     |     "))
MOON = ("     .--.  ", "    /  /   ", "   (  (    ", "    \\  \\   ", "     `--'  ")
PEEK = ("  \\ | /    ", "   .-.     ", " - ( .--.  ", "  .-(    ).", " (___.__)_)")
FOG = ("_ - _ - _ -", " _ - _ - _ ", "- _ - _ - _", " _ - _ - _ ", "_ - _ - _ -")

SLEIGH = ("b.b................rr..",
          ".bb...............rrrw.",
          "nbb........b......wss..",
          "..bbbbbbbbb.......wwrr.",
          "...bbbbbbbb----y..wrrrr",
          "...bbbbbbbb.....yyyyyyy",
          "...b.b..b.b......y...y.",
          "...b.b..b.b....yyyyyyyy")
SPRITE = {"b": (196, 132, 76), "n": (255, 40, 40), "r": (240, 44, 52), "w": WHITE, "s": (255, 196, 150), "y": YELLOW,
          "-": GRAY}

NAMES = {0: "SUNNY", 1: "MOSTLY SUN", 2: "SOME CLOUDS", 3: "OVERCAST", 45: "FOG", 48: "ICY FOG", 51: "LIGHT DRIZZLE",
         53: "DRIZZLE", 55: "DRIZZLE", 56: "ICY DRIZZLE", 57: "ICY DRIZZLE", 61: "LIGHT RAIN", 63: "RAIN", 65: "HEAVY RAIN",
         66: "ICY RAIN", 67: "ICY RAIN", 71: "LIGHT SNOW", 73: "SNOW", 75: "HEAVY SNOW", 77: "SNOW GRAINS", 80: "SHOWERS",
         81: "SHOWERS", 82: "DOWNPOUR", 85: "SNOW SHOWER", 86: "HEAVY SNOW", 95: "T-STORM", 96: "HAIL STORM", 99: "HAIL STORM"}

QUIPS = {
    "storm": ("KABOOM!", "HIDE!", "NOPE.", "STAY INSIDE"),
    "ice": ("WALK SLOW", "EASY NOW", "WADDLE!"),
    "snow": ("BOOTS ON", "SHOVEL TIME", "SNOW DAY?", "BRUSH CAR"),
    "rain": ("UMBRELLA!", "DUCKS WIN", "PUDDLE TIME", "SOGGY."),
    "fog": ("WHERE AM I?", "HELLO?", "SPOOKY."),
    "arctic": ("NOPE.", "STAY IN BED", "TOO COLD", "MOVE SOUTH"),
    "cold": ("BRRR!", "HAT TIME", "COFFEE TIME", "STAY COZY"),
    "hot": ("TOO HOT", "I'M MELTING", "AC ON FULL", "ICE CREAM?"),
    "wind": ("HOLD ON!", "WHOOSH!", "HATS OFF!"),
    "nice": ("GO OUTSIDE!", "NICE ONE", "10 OUT OF 10", "GRILL TIME"),
    "gray": ("MEH.", "NAP TIME", "SO GRAY"),
    "night": ("GO TO BED", "SHH...", "LOOK UP!"),
    "christmas": ("HO HO HO!",), "halloween": ("BOO!",), "july4": ("BOOM!",)}


def kind(code, dark):
    if code in (95, 96, 99):
        return "storm"
    if code in (56, 57, 66, 67):
        return "ice"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if 51 <= code <= 82:
        return "rain"
    if code in (45, 48):
        return "fog"
    if code == 3:
        return "cloud"
    return "night" if dark else "part" if code == 2 else "sun"


def mood(what, temp, wind, theme):
    """Which of the QUIPS suit it, most telling first."""
    if theme in ("christmas", "halloween", "july4"):
        return theme
    if what in ("storm", "ice", "snow", "rain", "fog"):
        return what
    if temp <= 10:
        return "arctic"
    if wind >= 25:
        return "wind"
    return "cold" if temp <= 35 else "hot" if temp >= 88 else "night" if what == "night" else "gray" if what == "cloud" \
        else "nice" if temp >= 50 else "cold"


def warmth(t):
    return CYAN if t <= 32 else GREEN if t <= 65 else YELLOW if t <= 80 else ORANGE if t <= 90 else RED


def _dots(img, x, y, ch, color, low=2, high=31):
    """One character, kept inside the picture's part of the screen."""
    w, dots = pixootype._face("tiny")[ch]
    for dx, dy in dots:
        if 0 <= x + dx < 64 and low <= y + dy <= high:
            img.putpixel((x + dx, y + dy), color)
    return w


def _art(img, rows, color, shift=0, top=6, first=0):
    """Characters on a grid, five dots by six."""
    for r, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch != " ":
                w = pixootype._face("tiny")[ch][0]
                _dots(img, 4 + i * 5 + (6 - w) // 2 + shift, top + (r + first) * 6, ch, color)


def _sky(img, what, t, shown, wind, seed, temp):
    """The picture: t seconds in, with only the first shown rows typed yet."""
    rnd = random.Random(seed)
    blow = max(1, min(4, wind / 7))
    sway = round(math.sin(t * .9) * min(3, wind / 6))
    if what == "sun":
        _art(img, SUN[int(t * 1.6) % 2][:shown], YELLOW)
        if shown >= 5:                                        # it has a face, and sunglasses when it's hot
            blink = t % 3.4 < .18
            if temp >= 80:
                for x in range(27, 37):
                    img.putpixel((x, 15), WHITE)
                for x in (28, 29, 30, 33, 34, 35):
                    img.putpixel((x, 16), WHITE)
            elif not blink:
                img.putpixel((30, 15), YELLOW)
                img.putpixel((34, 15), YELLOW)
            for x, y in ((30, 18), (31, 19), (32, 19), (33, 19), (34, 18)):
                img.putpixel((x, y), YELLOW)
    elif what == "night":
        _art(img, MOON[:shown], YELLOW)
        for i in range(9):
            x, y = rnd.choice((rnd.randrange(2, 17), rnd.randrange(46, 62))), rnd.randrange(4, 30)
            glow = math.sin(t * 2.2 + i * 1.7)
            if shown >= 5 and glow > -.5:
                if glow > .55 and i % 3 == 0:
                    for dx, dy in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                        img.putpixel((x + dx, y + dy), GRAY)
                img.putpixel((x, y), WHITE if glow > .3 else GRAY)
    elif what == "fog":
        for r, row in enumerate(FOG[:shown]):
            k = int(t * (2 + r % 3)) * (1 if r % 2 else -1)
            _art(img, [(row[k % 11:] + row[:k % 11])], (GRAY, WHITE)[r % 2], first=r)
    elif what == "part":
        _art(img, PEEK[:2] + (PEEK[2][:5],) if shown > 2 else PEEK[:shown], YELLOW)
        _art(img, [(" " * 5 + PEEK[2][5:]), *PEEK[3:]][:max(0, shown - 2)], WHITE, sway, first=2)
    else:
        flash = what == "storm" and t % 2.6 < .5 and t % .2 < .12
        _art(img, CLOUD[:shown], WHITE if what != "storm" or flash else GRAY, sway, top=12 if what == "cloud" else 6)
        if shown < 5:
            return
        if what == "snow":
            for i in range(11):
                y = 21 + (rnd.uniform(0, 12) + t * rnd.uniform(3, 5.5)) % 13
                x = 5 + (rnd.uniform(0, 56) + math.sin(t * 1.5 + i) * 1.6 + t * blow * .5) % 53
                if i % 3:
                    if y < 30:
                        img.putpixel((int(x), int(y)), ICE)
                else:
                    _dots(img, int(x) - 1, int(y) + 3, "*", WHITE, 21, 29)
            for x in range(64):                               # and it settles
                deep = min(2, t * .22 * (.55 + .45 * math.sin(x * .37 + seed) + .3 * math.sin(x * 1.3)))
                for y in range(int(deep + .5)):
                    img.putpixel((x, 30 - y), WHITE)
        elif what in ("rain", "storm", "ice"):
            for i in range(13):
                y = 21 + (rnd.uniform(0, 11) + t * rnd.uniform(16, 22)) % 11
                x = 6 + (rnd.uniform(0, 52) - (y - 21) * blow * .3) % 52
                color = ICE if what == "ice" and i % 2 else BLUE
                for k in (0, 1):
                    if y + k < 30:
                        img.putpixel((int(x), int(y) + k), color)
                if y > 29.4:                                  # a splash
                    for dx in (-1, 1):
                        img.putpixel((max(0, min(63, int(x) + dx)), 30), color)
            if flash:
                x = 14 + int(t / 2.6) * 17 % 34
                for dx, dy in ((4, 0), (3, 1), (3, 2), (2, 3), (1, 4), (2, 4), (3, 4), (4, 4), (3, 5), (2, 6), (2, 7), (1, 8), (0, 9)):
                    for w in (0, 1):
                        img.putpixel((x + dx + w, 21 + dy), YELLOW)


def _visitor(img, what, t, seed, theme):
    """Somebody goes by, once, a few seconds in."""
    t -= 4.5
    if t < 0:
        return
    if theme == "christmas":
        x, y = round(66 - t * 15), 3 + round(math.sin(t * 3) * 1.2)
        if x > -24:
            for dy, row in enumerate(SLEIGH):
                for dx, dot in enumerate(row):
                    for a, b in ((0, 0), (1, 0), (-1, 0), (0, 1)):       # clear a little room round it
                        if dot != "." and 0 <= x + dx + a < 64:
                            img.putpixel((x + dx + a, y + dy + b), BLACK)
            for dy, row in enumerate(SLEIGH):
                for dx, dot in enumerate(row):
                    if dot != "." and 0 <= x + dx < 64:
                        img.putpixel((x + dx, y + dy), SPRITE[dot])
        return
    if theme == "halloween":
        for i in range(3):
            x, y = round(-6 - i * 11 + t * 13), 8 + round(math.sin(t * 4 + i * 2) * 4)
            _shape(img, x, y, (("x...x", ".xxx.", "..x.."), (".x.x.", "xxxxx", "x...x"))[int(t * 6 + i) % 2], (170, 120, 255))
        return
    if theme == "july4":
        for i in range(3):
            age = (t - i * .7) % 2.1
            for k in range(10):
                x = 12 + i * 19 + math.cos(k * .628) * age * 7
                y = 13 + (i % 2) * 5 + math.sin(k * .628) * age * 7 + age * age * 1.5
                if age < 1.4 and 0 <= x < 64 and 2 <= y < 31:
                    img.putpixel((int(x), int(y)), (RED, WHITE, BLUE)[i])
        return
    if what == "night" and seed % 2:                          # a UFO, having a look around
        x = round(-14 + t * 14 if t < 2.4 else 20 + math.sin((t - 2.4) * 3) * 3 if t < 4.6 else 20 + (t - 4.6) * 40)
        _shape(img, x, 6, ("....xxx....", "..xxxxxxx..", "xxxxxxxxxxx"), GREEN)
        for i in (1, 5, 9):
            if 0 <= x + i < 64 and int(t * 6 + i) % 2:
                img.putpixel((x + i, 8), YELLOW)
    elif what in ("sun", "part", "cloud"):
        for i, (dx, dy) in enumerate(((0, 0), (-7, 3), (-8, -3))[:1 + seed % 3]):
            x, y = round(-4 + dx + t * 12), 5 + dy + round(math.sin(t * 2 + i))
            _shape(img, x, max(2, y), (("x...x", ".x.x.", "..x.."), (".....", ".xxx.", "x.x.x"))[int(t * 4 + i) % 2], GRAY)


def _shape(img, x, y, rows, color):
    for dy, row in enumerate(rows):
        for dx, dot in enumerate(row):
            if dot == "x" and 0 <= x + dx < 64 and 0 <= y + dy < 64:
                img.putpixel((x + dx, y + dy), color)


def screen(write, wide, wx, t, seed=0, dark=False, theme=None):
    """The screen t seconds after it comes up."""
    img = Image.new("RGB", (64, 64), BLACK)
    code, temp = int(wx.get("code") or 0), wx["temp"]
    feels, wind = wx.get("feels", temp), wx.get("wind") or 0
    what = kind(code, dark)
    cursor = lambda x, y: [img.putpixel((x + dx, y - 5 + dy), GREEN) for dx in range(3) for dy in range(6)
                           if x + dx < 64 and t % .6 < .36]

    def line(x, y, pieces, much):
        """Colored words, as far as they've been typed. Says where it got to."""
        for text, color in pieces:
            part = text[:max(0, much)]
            much -= len(text)
            if part.strip():
                write(img, x + 3 * (len(part) - len(part.lstrip())), y, part.strip(), 6, color, True)
            x += 3 * (len(part) - len(part.strip())) + (wide(part.strip(), 6, True) + 1 if part.strip() else 0)
            if much < 0:
                break
        return x

    if t < 1.3:                                               # somebody types a command
        x = line(3, 10, [("> ", GREEN), ("WEATHER", WHITE)], 2 + int(t * 9) if t < 1 else 99)
        cursor(x + 1, 10)
        return img
    t -= 1.3
    _sky(img, what, t, min(5, int(t / .12)), wind, seed, temp)
    _visitor(img, what, t, seed, theme)

    name = NAMES.get(code, "WEATHER")
    if dark:
        name = {0: "CLEAR", 1: "MOSTLY CLEAR"}.get(code, name)
    if wind < 1:
        gust = [("CALM", GREEN)]
    else:
        side = signsky.breeze(wind, wx.get("wind_dir")).split()[:-2]
        gust = ([(side[0] + " ", YELLOW)] if side else []) + [
            (str(wind), GREEN if wind < 15 else YELLOW if wind < 25 else RED), (" MPH", GRAY)]
    rows = [[(name, WHITE)],
            [(str(temp), warmth(temp)), ("(%s)" % feels, GRAY), (" \u00b0F", WHITE)],
            gust]
    hi, lo = wx.get("high"), wx.get("low")
    last = [("H", GRAY), (" %s" % hi, ORANGE), ("  L", GRAY), (" %s" % lo, ICE)] if None not in (hi, lo) else []
    choices = QUIPS[mood(what, temp, wind, theme)]
    quip = [("> ", GREEN), (choices[seed % len(choices)], YELLOW)]
    typed = int((t - .7) * 34)
    for i, row in enumerate(rows):
        if typed > 0:
            line(3, 39 + i * 8, row, typed)
        typed -= sum(len(x) for x, _ in row)
    # The bottom line takes turns: today's high and low, then a remark.
    since = t - 2.4
    turn, into = divmod(max(0, since), 4)
    row = quip if int(turn) % 2 or not last else last
    if since > 0:
        x = line(3, 63, row, int(into * 16))
        if row is quip or into * 16 < sum(len(w) for w, _ in row):
            cursor(min(61, x + 1), 63)
    if wx.get("status") == "STALE":
        for x, y in ((60, 60), (61, 60), (60, 61), (61, 61)):
            img.putpixel((x, y), ORANGE)
    return img
