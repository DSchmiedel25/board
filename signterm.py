"""
signterm.py — the weather typed out like a terminal, for the LED sign.

One long line that scrolls in from the right, with a cloud or a sun made of
punctuation. Then the Pixoo shows the answer: see pixooterm.py, which has the
words both use. The sign scrolls it by itself, so it's sent as shapes up to 16
dots wide, each in one color.
"""

import functools
import os

import pixooterm
import pixootype
import signlink

GREEN, WHITE, GRAY, YELLOW = (60, 230, 90), (255, 255, 255), (110, 118, 135), (255, 200, 0)
RED, ORANGE, CYAN, BLUE, ICE = (255, 30, 20), (255, 100, 0), (0, 220, 255), (40, 110, 255), (90, 170, 255)

SUN = ("  \\  |  / ", " --  O  -- ", "  /  |  \\ ")
MOON = ("   .-. ", "  (  ( ", "   `-' ")
FOG = ("_ - _ - _ -", " _ - _ - _ ", "_ - _ - _ -")
DARK = signlink.DARK


class Line(list):
    """Parts that already know their shapes."""

    def __init__(self, parts, columns):
        super().__init__(parts)
        self.shapes = shapes(columns)


with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "ibm-vga-8x16.f16"), "rb") as f:
    VGA = f.read()                            # 256 characters, sixteen rows of eight dots each


def lettering(text, color, font="vga"):
    """The letters of an old DOS PC, dot for dot. They're as tall as the sign.
    Or, if font is "sign", the taller ones it uses for everything else."""
    out = []
    if font == "sign":
        for ch in signlink.clean(text):
            rows = signlink._trim(signlink._rows(ch)) if ch != " " else ["0" * 5] * signlink.HEIGHT
            out += [[color if row[x] == "1" else DARK for row in rows] for x in range(len(rows[0]))] + signlink.blank(1)
        return out
    for ch in text:
        code = ch.encode("cp437", "replace")[0]
        rows = bytes(1) + VGA[code * 16:code * 16 + 15]        # one lower, so they sit in the middle
        out += [[color if row >> (7 - x) & 1 else DARK for row in rows] for x in range(8)]
    return out


def art(rows, color):
    """Characters on a grid, five dots by five."""
    out = signlink.blank(max(map(len, rows)) * 5 + 1)
    for r, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch != " ":
                w, dots = pixootype._face("tiny")[ch]
                for dx, dy in dots:
                    out[i * 5 + (6 - w) // 2 + dx][5 + r * 5 + dy] = color
    return out


def shapes(columns):
    """Columns as shapes for the sign to butt together. It always leaves one
    dark dot between two, and can't leave exactly two, so those become three."""
    whole = []                                # [first, one past the last, color], with no dark inside
    for x, column in enumerate(columns):
        lit = next((dot for dot in column if dot != DARK), None)
        if not lit:
            continue
        if whole and whole[-1][1] == x and whole[-1][2] == lit and x + 1 - whole[-1][0] <= 16:
            whole[-1][1] = x + 1
        else:
            whole.append([x, x + 1, lit])
    runs = []                                 # joined where they fit in one shape, so letters stay whole
    for first, end, lit in whole:
        if runs and runs[-1][2] == lit and end - runs[-1][0] <= 16:
            runs[-1][1] = end
        else:
            runs.append([first, end, lit])
    out, at = [], None
    for first, end, color in runs:
        if at is not None:
            gap = first - at
            out += signlink._spacer(3 if gap == 2 else gap)
        out.append((color, ["".join("1" if c[y] != DARK else "0" for c in columns[first:end])
                            for y in range(signlink.HEIGHT)]))
        at = end
    return out + signlink._spacer(signlink.SECTION)


def sky(what):
    gap, cloud = signlink.blank(5), art(pixooterm.CLOUD, WHITE)
    drops = lambda ch, color, n: sum((lettering(ch, color) + signlink.blank(3) for _ in range(n)), [])
    return {
        "sun": lambda: art(SUN, YELLOW), "night": lambda: art(MOON, YELLOW) + gap + lettering("*", GRAY),
        "part": lambda: art(SUN, YELLOW) + gap + cloud, "cloud": lambda: cloud, "fog": lambda: art(FOG, GRAY),
        "snow": lambda: cloud + gap + drops("*", ICE, 3), "rain": lambda: cloud + gap + drops("'", BLUE, 4),
        "ice": lambda: cloud + gap + drops("'", BLUE, 2) + drops("*", ICE, 2),
        "storm": lambda: cloud + gap + lettering("/", YELLOW) + signlink.blank(3) + lettering("/", YELLOW)}[what]()


def cursor(lit=True):
    return [[GREEN if lit and 2 < y < 14 else DARK for y in range(signlink.HEIGHT)] for _ in range(8)]


def line(wx, dark=False, font="vga"):
    """What scrolls by, or None if there's no weather. The Pixoo has the rest,
    so this stays short. Its .prompt is what's left up afterwards: how warm it
    is, and a cursor blinking."""
    if not wx or None in (wx.get("temp"), wx.get("code")):
        return None
    code, temp = int(wx["code"]), wx["temp"]
    words = functools.partial(lettering, font=font)
    warm = CYAN if temp <= 32 else ORANGE if temp >= 80 else GREEN
    name, gap = pixooterm.name(code, dark), signlink.blank(10)
    ask, degrees = words("> ", GREEN), words(str(temp), warm)
    feels = words("(%s)" % wx.get("feels", temp), GRAY)
    columns = (ask + words("WEATHER", WHITE) + gap + sky(pixooterm.kind(code, dark)) + gap + words(name, WHITE) + gap
               + degrees + feels + words("\u00b0F", WHITE) + signlink.blank(1) + cursor())
    out = Line([("white", "> WEATHER    %s    %s(%s)\u00b0F    " % (name, temp, wx.get("feels", temp)))], columns)
    left = ask + degrees + words("\u00b0F", WHITE) + signlink.blank(1)
    out.prompt = signlink.Picture([("green", "> %s\u00b0F" % temp)], *(lambda f: (f[0], f))(
        [signlink.centered(left + cursor(lit)) for lit in (True, False)]), ms=500, always=True)
    return out
