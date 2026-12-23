"""
signholiday.py — holiday colors for the clock, a greeting on the day, and the
countdown to midnight on New Year's Eve. The Pixoo draws the same pictures big.
"""

import datetime as dt

import signlink

DAY = dt.timedelta(days=1)
RWB = ("#ff2020", "white", "#3060ff")
LAST = 60                             # seconds of countdown before midnight
PARTY = 300                           # seconds of celebrating after it
SWAP = 5                              # seconds between color changes


def _nth(year, month, weekday, n):
    """The nth weekday of a month; n = -1 is the last."""
    if n < 0:
        end = dt.date(year + month // 12, month % 12 + 1, 1) - DAY
        return end - DAY * ((end.weekday() - weekday) % 7)
    first = dt.date(year, month, 1)
    return first + DAY * ((weekday - first.weekday()) % 7 + 7 * (n - 1))


def easter(year):
    """Butcher's rule for the Gregorian calendar."""
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return dt.date(year, f // 31, f % 31 + 1)


# First evening's date. It moves with the Hebrew calendar, so it's looked up.
HANUKKAH = {2026: (12, 4), 2027: (12, 24), 2028: (12, 12), 2029: (12, 1), 2030: (12, 20)}


def _hanukkah(year):
    return dt.date(year, *HANUKKAH[year]) if year in HANUKKAH else None


# key, name, colors, picture, days of color before it, on unless told
# otherwise, and [(its date in a year, the greeting)].
HOLIDAYS = [
    ("newyear", "New Year's", ("yellow", "white", "cyan"), "fireworks", 0, True,
     [(lambda y: dt.date(y, 12, 31), "NEW YEAR'S EVE"), (lambda y: dt.date(y, 1, 1), "HAPPY NEW YEAR")]),
    ("valentine", "Valentine's Day", ("red", "#ff60b0"), "heart", 0, True,
     [(lambda y: dt.date(y, 2, 14), "HAPPY VALENTINE'S")]),
    ("patrick", "St. Patrick's Day", ("green", "white"), "clover", 0, True,
     [(lambda y: dt.date(y, 3, 17), "HAPPY ST PATRICK'S")]),
    ("easter", "Easter", ("#ff80c0", "yellow", "cyan"), "egg", 0, True, [(easter, "HAPPY EASTER")]),
    ("memorial", "Memorial Day", RWB, "star", 0, True,
     [(lambda y: _nth(y, 5, 0, -1), "MEMORIAL DAY")]),
    ("juneteenth", "Juneteenth", RWB, "star", 0, True, [(lambda y: dt.date(y, 6, 19), "JUNETEENTH")]),
    ("july4", "4th of July", RWB, "fireworks", 0, True, [(lambda y: dt.date(y, 7, 4), "HAPPY 4TH OF JULY")]),
    ("labor", "Labor Day", RWB, "star", 0, True, [(lambda y: _nth(y, 9, 0, 1), "LABOR DAY")]),
    ("halloween", "Halloween", ("orange", "purple"), "pumpkin", 7, True,
     [(lambda y: dt.date(y, 10, 31), "HAPPY HALLOWEEN")]),
    ("veterans", "Veterans Day", RWB, "star", 0, True, [(lambda y: dt.date(y, 11, 11), "THANK YOU VETERANS")]),
    ("thanksgiving", "Thanksgiving", ("orange", "yellow", "#ff3000"), "leaf", 0, True,
     [(lambda y: _nth(y, 11, 3, 4), "HAPPY THANKSGIVING")]),
    ("christmas", "Christmas", ("red", "green"), "tree", 7, True,
     [(lambda y: dt.date(y, 12, 24), "CHRISTMAS EVE"), (lambda y: dt.date(y, 12, 25), "MERRY CHRISTMAS")]),
    ("hanukkah", "Hanukkah", ("#3060ff", "white"), "candle", 0, False,
     [(lambda y, i=i: (d := _hanukkah(y)) and d + DAY * i, "HAPPY HANUKKAH") for i in range(9)]),
]

# Little pictures, sixteen dots tall.
PALETTE = {"r": "red", "g": "#10c020", "w": "white", "y": "yellow", "o": "orange", "b": "#a05018",
           "p": "#ff60b0", "c": "cyan", "u": "#3060ff", "d": "#c03000"}
ART = {
    "tree": """
......y......
.....yyy.....
......g......
.....ggg.....
.....grg.....
....ggggg....
...ggyggg....
....ggggg....
...gggggrg...
..ggcgggggg..
...ggggggg...
..ggggggygg..
.ggrggggcggg.
ggggggyggggg.
.....bbb.....
.....bbb.....""",
    "heart": """
.............
.............
..rrr...rrr..
.rrrrr.rrrrr.
rrwwrrrrrrrrr
rrwrrrrrrrrrr
rrrrrrrrrrrrr
rrrrrrrrrrrrr
.rrrrrrrrrrr.
..rrrrrrrrr..
...rrrrrrr...
....rrrrr....
.....rrr.....
......r......
.............
.............""",
    "clover": """
.............
....gg.gg....
...ggggggg...
...ggggggg...
....ggggg....
.gg..ggg..gg.
gggg.ggg.gggg
ggggggggggggg
ggggggggggggg
gggg.ggg.gggg
.gg..ggg..gg.
......gg.....
......g......
.....gg......
....gg.......
.............""",
    "egg": """
.............
.....ppp.....
....ppppp....
...ppppppp...
...yyyyyyy...
..ypyypyypy..
..yyyyyyyyy..
.ppppppppppp.
.pcppcppcppc.
.ppppppppppp.
.ccccccccccc.
.cyccyccyccy.
..ccccccccc..
..ppppppppp..
...ppppppp...
.............""",
    "star": """
.............
......w......
......w......
.....www.....
.....www.....
rrrrwwwwwuuuu
.rrrwwwwwuuu.
..rrwwwwwuu..
...rwwwwwu...
...rrwwwuu...
..rrrwwwuuu..
..rrr.w.uuu..
.rrr.....uuu.
.r.........u.
.............
.............""",
    "pumpkin": """
......gg.....
......g......
...ooogooo...
..ooooooooo..
.ooooooooooo.
oooyooooyoooo
ooyyyooyyyooo
ooooooooooooo
oooooyyoooooo
ooyoooooooyoo
ooyyoyyoyyyoo
.ooyyyyyyyoo.
.oooyyoyyooo.
..ooooooooo..
...ooo.ooo...
.............""",
    "leaf": """
.............
......d......
.....ddd.....
..d..ooo..d..
..dd.ooo.dd..
..ddooooodd..
.ooooooooooo.
ddoooooooooodd
.dooyooooyood.
..oooyooyooo..
...oooyyooo..
..doooyyood..
.....oyy.....
......b......
......b......
.....bb......""",
    "candle": """
......y......
.....yy......
.....oo......
.....ww......
.....uu......
.....ww......
.....uu......
.....ww......
.....uu......
.....ww......
.....uu......
...yyyyyy....
....yyyy.....
.....yy......
...yyyyyy....
.............""",
    "fireworks": """
..y.....c....
.y.y...c.c...
y.w.y.c.w.c..
.y.y...c.c...
..y.....c....
.....r.......
...r...r.....
....r.r......
..rr.w.rr....
....r.r......
...r...r.....
.....r.......
.....w.......
......w......
.....w.......
.....w.......""",
}


def art(name):
    """[[(r, g, b) or None across] down], thirteen by sixteen."""
    return [[signlink.rgb_of(PALETTE[c]) if c in PALETTE else None for c in line.ljust(13, ".")[:13]]
            for line in ART[name].strip("\n").split("\n")]


def choices(saved):
    """{key: on} from the settings page."""
    saved = saved if isinstance(saved, dict) else {}
    return {h[0]: bool(saved.get(h[0], h[5])) for h in HOLIDAYS}


def shown(settings, where):
    """choices for one display, "sign" or "pixoo": none of them if holidays are
    switched off there."""
    settings = settings if isinstance(settings, dict) else {}
    on = settings.get("festive") if isinstance(settings.get("festive"), dict) else {}
    return {k: v and bool(on.get(where, True)) for k, v in choices(settings.get("holidays")).items()}


def today(now, on):
    """(key, colors, picture, greeting or "") for the holiday it is, or is
    nearly, else None. One on the very day beats one coming up."""
    day, near = now.date() if isinstance(now, dt.datetime) else now, None
    for key, _name, colors, picture, before, _usual, days in HOLIDAYS:
        if not on.get(key):
            continue
        for when, words in days:
            date = when(day.year)
            if not date:
                continue
            if date == day:
                return key, colors, picture, words
            if 0 < (date - day).days <= before:
                near = near or (key, colors, picture, "")
    return near


def paint(text, colors):
    """The text with each letter the next color along."""
    out, i = [], 0
    for ch in text:
        if ch == " " and out:
            out[-1] = (out[-1][0], out[-1][1] + ch)
            continue
        out.append((colors[i % len(colors)], ch))
        i += 1
    return out


def _small(words, colors):
    """Two lines, each its own color."""
    import signhome
    lines = signhome.wrap(words, 13) or (words[:13], words[13:26])
    return lines, (colors[0], colors[1])


def parts(found):
    """The greeting card, or []."""
    if not found or not found[3]:
        return []
    import signhome
    _key, colors, picture, words = found
    icon = [[dot or signlink.DARK for dot in column] for column in zip(*art(picture))]
    lines, inks = _small(words, colors)
    return signlink.Picture([(inks[0], words + "    ")], signhome.beside(icon, lines, inks))


def midnight(now):
    """The New Year this moment belongs to, if it's the last minute before or
    the first few after, else None."""
    for year in (now.year, now.year + 1):
        at = dt.datetime(year, 1, 1, tzinfo=now.tzinfo)
        if -LAST <= (now - at).total_seconds() < PARTY:
            return at
    return None


def takeover(now):
    """(key, parts) for the countdown and the party, else None."""
    at = midnight(now)
    if not at:
        return None
    left = (at - now).total_seconds()
    if left > 0:
        count = "0:%02d" % (10 * -(-left // 10)) if left <= 50 else "1:00"
        small = signlink.ink(signlink.two_lines(str(at.year), "IN"), signlink.rgb_of("white"))
        return ("party", at.year, count), signlink.Picture(
            [("yellow", "%d IN %s" % (at.year, count))], signlink.centered(
                small + signlink.blank(6) + signlink.typeset([("yellow", count)])))
    turn = int(-left // SWAP)
    colors = ("yellow", "#ff40a0", "cyan", "green", "white")
    lines = ("HAPPY NEW YEAR", str(at.year)) if turn % 2 else ("", "")
    if lines[0]:
        import signhome
        columns = signhome.beside([], (lines[0], lines[1].center(14)), (colors[turn % 5],) * 2)       # one color, so it goes as letters
    else:
        year = paint(str(at.year) + "!", [colors[(turn // 2 + i) % 5] for i in range(5)])
        columns = signlink.centered(signlink.typeset(year))
    return ("party", at.year, turn), signlink.Picture([("yellow", "HAPPY NEW YEAR %d" % at.year)], columns)


def wake(now, tick):
    """Seconds until the party next needs a look, or None if it's not on."""
    soon = midnight(now + dt.timedelta(seconds=tick))
    if not soon:
        return None
    left = (soon - now).total_seconds()
    if left > LAST:
        return left - LAST + .05
    return (left % 10 or 10) + .05 if left > 0 else SWAP - (-left) % SWAP + .05
