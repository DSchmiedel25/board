"""
signweather.py — three days of weather at once on the 96x16 LED sign.

Each day is two shapes side by side: the day's name over an icon, in the
colour of the weather, then the high over the low. A shape can only be one
colour, which is why the icon isn't beside the temperatures.
"""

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

ICONS = {                               # 11x9
    "SUNNY": ".....1...../.1...1...1./...11111.../..1111111../111111111"
             "11/..1111111../...11111.../.1...1...1./.....1.....",
    "PARTLY SUNNY": "...1......./.1.1.1...../..111....../11111.11.../..111111"
                    "11../.1111111111/11111111111/11111111111/.111111111.",
    "CLOUDY": ".........../....111..../...11111.../..1111111../.111111111."
              "/11111111111/11111111111/.111111111./...........",
    "FOG": ".........../.111111111./.........../11111111.../.........../"
           "...11111111/.........../.111111111./...........",
    "RAIN": "....111..../..1111111../.111111111./11111111111/.111111111."
            "/.........../..1..1..1../.1..1..1.../1..1..1....",
    "SNOW": ".....1...../.1...1...1./..1..1..1../...1.1.1.../111.111.111"
            "/...1.1.1.../..1..1..1../.1...1...1./.....1.....",
    "ICE": "....111..../..1111111../.111111111./11111111111/.111111111."
           "/.........../.1.1...1.1./..1.....1../.1.1...1.1.",
    "STORMS": "....111..../..1111111../.111111111./11111111111/..........."
              "/...1....1../..11...11../...1....1../..1....1...",
}

GAP = 3                                 # between the icon and temperatures


def _bits(row):
    return row.replace(".", "0")


def _trim(rows):
    lit = [i for r in rows for i, d in enumerate(r) if d == "1"]
    return [r[min(lit):max(lit) + 1] for r in rows]


def _name(name, icon):
    letters = [LETTERS[c] for c in name]
    top = ["0".join(_bits(g[y * 3:y * 3 + 3]) for g in letters) for y in range(5)]
    return _trim(top + ["0" * 11] * 2 + [_bits(r) for r in ICONS[icon].split("/")])


def _number(n):
    glyphs = [DIGITS[c].split("/") for c in str(n)]
    return ["0".join(_bits(g[y]) for g in glyphs) for y in range(7)]


def _temps(hi, lo):
    a, b = _number(hi), _number(lo)
    w = max(len(a[0]), len(b[0]))
    return _trim([r.rjust(w, "0") for r in a] + ["0" * w] * 2
                 + [r.rjust(w, "0") for r in b])


def draw(days, spacer, total):
    """days = [(name, icon, icon rgb, hi, lo, temp rgb), ...], up to three.
    spacer(gap) makes the dark shapes between. Spread over `total` dots."""
    blocks = [((rgb, _name(name, icon)), (trgb, _temps(hi, lo)))
              for name, icon, rgb, hi, lo, trgb in days]
    used = sum(len(a[1][0]) + GAP + len(b[1][0]) for a, b in blocks)
    out, left, room = [], len(blocks) - 1, total - used
    for a, b in blocks:
        out += [a] + spacer(GAP) + [b]
        if left:
            gap = max(GAP, room // left)
            out += spacer(gap)
            room, left = room - gap, left - 1
    return out
