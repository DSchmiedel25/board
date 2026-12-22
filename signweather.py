"""
signweather.py — three days of weather at once on the 96x16 LED sign.

Each day is its name over an icon, then the high over the low.
"""

import signlink

LETTERS = {                             # 3x5
    "A": ".1.1.11111.11.1", "D": "11.1.11.11.111.", "E": "1111..11.1..111",
    "F": "1111..11.1..1..", "H": "1.11.11111.11.1", "I": "111.1..1..1.111",
    "M": "1.11111111.11.1", "N": "11.1.11.11.11.1", "O": "1111.11.11.1111",
    "R": "11.1.111.1.11.1", "S": "1111..111..1111", "T": "111.1..1..1..1.",
    "U": "1.11.11.11.1111", "W": "1.11.11111111.1",
}

DIGITS = {                              # 7 tall
    "0": ".111./1...1/1...1/1...1/1...1/1...1/.111.",
    "1": ".1./11./.1./.1./.1./.1./111",
    "2": ".111./1...1/....1/...1./..1../.1.../11111",
    "3": ".111./1...1/....1/..11./....1/1...1/.111.",
    "4": "...1./..11./.1.1./1..1./11111/...1./...1.",
    "5": "11111/1..../1111./....1/....1/1...1/.111.",
    "6": ".111./1..../1..../1111./1...1/1...1/.111.",
    "7": "11111/....1/...1./...1./..1../..1../..1..",
    "8": ".111./1...1/1...1/.111./1...1/1...1/.111.",
    "9": ".111./1...1/1...1/.1111/....1/....1/.111.",
    "-": ".../.../.../111/.../.../...",
}

PALETTE = {"Y": (255, 200, 0), "O": (255, 90, 0), "W": (255, 255, 255),
           "S": (120, 120, 130), "B": (0, 80, 255), "C": (0, 200, 255)}
NAME, HIGH, LOW = (255, 255, 255), (255, 110, 0), (0, 140, 255)

ICONS = {                               # 11x9, one letter of PALETTE per dot
    "SUNNY": """
.....O.....
.O...O...O.
...YYYYY...
..YYYYYYY..
OOYYYYYYYOO
..YYYYYYY..
...YYYYY...
.O...O...O.
.....O.....""",
    "PARTLY SUNNY": """
...O.......
.O.O.O.....
..YYY......
OYYYYWWW...
..YYWWWWW..
.OYWWWWWWW.
.WWWWWWWWWW
WWWWWWWWWWW
.WWWWWWWWW.""",
    "CLOUDY": """
...........
....WWW....
...WWWWW...
..WWWWWWW..
.WWWWWWWWW.
WWWWWWWWWWW
SSSSSSSSSSS
.SSSSSSSSS.
...........""",
    "FOG": """
...........
.WWWWWWWWW.
...........
SSSSSSSSS..
...........
..WWWWWWWWW
...........
.SSSSSSSSS.
...........""",
    "RAIN": """
....WWW....
..WWWWWWW..
.WWWWWWWWW.
SSSSSSSSSSS
.SSSSSSSSS.
...........
..B..B..B..
.B..B..B...
B..B..B....""",
    "SNOW": """
.....C.....
.C...W...C.
..W..W..W..
...W.W.W...
CWWWWWWWWWC
...W.W.W...
..W..W..W..
.C...W...C.
.....C.....""",
    "ICE": """
....WWW....
..WWWWWWW..
.WWWWWWWWW.
SSSSSSSSSSS
.SSSSSSSSS.
...........
.C.B...B.C.
..C.....C..
.B.C...C.B.""",
    "STORMS": """
....SSS....
..SSSSSSS..
.SSSSYSSSS.
SSSSYYSSSSS
.SSYYYYYSS.
.....YY....
.B..YY...B.
B...Y...B..
...Y.......""",
}

GAP = 3                                 # between the icon and temperatures


def _name(name):
    letters = [LETTERS[c] for c in name]
    return [".".join(g[y * 3:y * 3 + 3] for g in letters) for y in range(5)]


def _number(n):
    glyphs = [DIGITS[c].split("/") for c in str(n)]
    return [".".join(g[y] for g in glyphs) for y in range(7)]


def moving(word, f):
    """The icon's rows in frame f of 4."""
    g = [list(r) for r in ICONS[word].split()]
    if word in ("SUNNY", "PARTLY SUNNY", "SNOW"):     # rays or tips take turns
        cx, cy = (3, 3) if word == "PARTLY SUNNY" else (5, 4)
        for y, row in enumerate(g):
            for x, c in enumerate(row):
                if c in "OC" and (x == cx or y == cy) == bool(f % 2):
                    row[x] = "."
    elif word in ("CLOUDY", "FOG"):                   # drifting
        for y, row in enumerate(g):
            by = (0, 1, 0, -1)[f] * (-1 if word == "FOG" and y % 4 == 1 else 1)
            g[y] = [row[x - by] if 0 <= x - by < 11 else "." for x in range(11)]
    else:                                             # falling
        for y in range(6, 9):
            g[y] = [c if c == "Y" else "." for c in g[y]]
            for n, (x, start) in enumerate(((1, 0), (4, 2), (7, 1), (10, 3))):
                if g[y][x] == "." and (y - 6 - f - start) % 4 < (1 if word == "ICE" else 2):
                    g[y][x] = "C" if word == "ICE" and n % 2 else "B"
        if f == 3:                                    # between flashes
            g = [["." if c == "Y" and y > 4 else "S" if c == "Y" else c for c in row]
                 for y, row in enumerate(g)]
    return ["".join(row) for row in g]


def _day(name, icon, hi, lo, colors, f=None):
    high, low = _number(hi), _number(lo)
    wide = max(len(high[0]), len(low[0]))
    left = (signlink.ink(_name(name) + ["." * 11] * 2 + (ICONS[icon].split() if f is None else moving(icon, f)),
                         {**PALETTE, "1": colors[0]}))
    temps = ([r.rjust(wide, ".") for r in high] + ["." * wide] * 2
             + [r.rjust(wide, ".").replace("1", "2") for r in low])
    return left + signlink.blank(GAP) + signlink.ink(temps, {"1": colors[1], "2": colors[2]})


def draw(days, colors=(NAME, HIGH, LOW), f=None):
    """days = [(name, icon, hi, lo), ...], up to three -> a full picture. f picks
    one of 4 frames with the icons moving."""
    blocks = [_day(*d, colors, f) for d in days]
    room = signlink.WIDTH - sum(map(len, blocks))
    out = []
    for i, block in enumerate(blocks):
        out += block
        left = len(blocks) - 1 - i
        if left:
            gap = room // left
            out += signlink.blank(gap)
            room -= gap
    return out + signlink.blank(signlink.WIDTH - len(out))
