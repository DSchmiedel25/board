"""
pixooterm.py — the Pixoo's weather, typed out like a terminal.

Solid little pictures over DOS-like lettering, after wttr.in. It takes turns with the
other weather screen (see pixoomodern.LOOK). It types itself in, the weather
moves, and now and then somebody goes by.
"""

import math

from PIL import Image

import pixelart
import signsky

BLACK = (5, 6, 10)
WHITE, GRAY, DIM = (226, 230, 238), (128, 136, 152), (74, 82, 98)
YELLOW, ORANGE, RED = (255, 214, 84), (255, 166, 77), (255, 104, 92)
GREEN, CYAN, BLUE, ICE = (110, 226, 130), (90, 222, 232), (92, 160, 255), (160, 212, 255)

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
    "night": ("STARGAZE?", "SHH...", "LOOK UP!"),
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


def name(code, dark):
    return dark and {0: "CLEAR", 1: "MOSTLY CLEAR"}.get(code) or NAMES.get(code, "WEATHER")


def warmth(t):
    """The same steps as the sign's."""
    return CYAN if t <= 32 else BLUE if t < 50 else GREEN if t < 80 else ORANGE if t <= 90 else RED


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
    pixelart.scene(img, what, t, wind, seed, temp)
    if t < .7:                                                # it loads a line at a time, like it used to
        img.paste(BLACK, (0, 2 + int(t / .7 * 30), 64, 64))
    _visitor(img, what, t, seed, theme)

    if wind < 1:
        gust = [("CALM", GREEN)]
    else:
        side = signsky.breeze(wind, wx.get("wind_dir")).split()[:-2]
        gust = ([(side[0] + " ", YELLOW)] if side else []) + [
            (str(wind), GREEN if wind < 15 else YELLOW if wind < 25 else RED), (" MPH", GRAY)]
    rows = [[(name(code, dark), WHITE)],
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
        if x < 61:
            cursor(x + 1, 63)
    if wx.get("status") == "STALE":
        for x, y in ((60, 60), (61, 60), (60, 61), (61, 61)):
            img.putpixel((x, y), ORANGE)
    return img
