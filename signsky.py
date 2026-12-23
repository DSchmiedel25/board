"""
signsky.py — weather right now for the LED sign, with an icon that can move.

frames(word, night) gives the icon as pictures, 16 columns each. The first one
alone is the still version.
"""

import signlink

Y, O, W, S = (255, 200, 0), (255, 90, 0), (255, 255, 255), (120, 120, 130)
B, C, D = (0, 80, 255), (0, 200, 255), (60, 60, 70)
CLOUD = ("......####......", "....########....", "...###########..", ".##############.",
         "################", "################", ".##############.")


def _grid():
    return [[signlink.DARK] * 16 for _ in range(16)]


def _dot(g, x, y, color):
    if 0 <= x < 16 and 0 <= y < 16:
        g[x][y] = color


def _cloud(g, top=1, dx=0, light=W, shade=S):
    for y, row in enumerate(CLOUD):
        for x, c in enumerate(row):
            if c == "#":
                _dot(g, x + dx, top + y, shade if y > 4 else light)


def _disc(g, cx, cy, r, color):
    for x in range(16):
        for y in range(16):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                g[x][y] = color


def _sun(g, middle, r, straight, slant, f):
    """Round, with rays that take turns. middle falls between two dots, so
    every side comes out the same. straight and slant say where rays start and
    end, counted from there."""
    _disc(g, middle, middle, r, Y)
    for a in (-1, 1):
        for b in (-1, 1):
            if f != 3:
                for n in range(*straight):
                    _dot(g, int(middle + a * (n + .5)), int(middle + b * .5), O)
                    _dot(g, int(middle + b * .5), int(middle + a * (n + .5)), O)
            if f != 1:
                for n in range(*slant):
                    _dot(g, int(middle + a * (n + .5)), int(middle + b * (n + .5)), O)


def frames(word, night=False):
    out = []
    for f in range(4):
        g = _grid()
        if word in ("SUNNY", "PARTLY SUNNY") and night:
            _disc(g, 7, 8, 6, (255, 240, 180))
            _disc(g, 10.5, 6, 5.5, signlink.DARK)
            for n, (x, y) in enumerate(((12, 3), (14, 9), (10, 7))):
                _dot(g, x, y, D if n == f % 3 else W)
        elif word == "SUNNY":
            _sun(g, 7.5, 4.3, (5, 8), (4, 7), f)
        elif word == "PARTLY SUNNY":
            _sun(g, 4.5, 2.6, (4, 5), (3, 5), f)
            _cloud(g, 8, (0, 1, 1, 0)[f])
        elif word == "FOG":
            for n, y in enumerate((2, 5, 8, 11, 14)):
                for x in range(12):
                    _dot(g, x + (n + (0, 1, 2, 1)[f]) % 4, y, W if n % 2 else S)
        else:
            gray = word == "STORMS"
            _cloud(g, 4 if word == "CLOUDY" else 1,
                   (0, 1, 0, -1)[f] if word == "CLOUDY" else 0,
                   S if gray else W, D if gray else S)
            if word in ("RAIN", "STORMS"):
                for x, start in ((2, 0), (6, 3), (10, 1), (14, 4)):
                    for n in range(2):
                        y = 9 + (start + f * 2 + n) % 7
                        _dot(g, x - (y - 9) // 3, y, B if n else C)
            if gray and f < 2:
                for x, y in ((8, 7), (7, 8), (6, 9), (7, 10), (8, 10), (9, 10),
                             (8, 11), (7, 12), (6, 13), (7, 9), (8, 9)):
                    _dot(g, x, y, Y if f == 0 else W)
            if word in ("SNOW", "ICE"):
                for n, (x, start) in enumerate(((1, 0), (4, 4), (7, 2), (10, 6), (13, 1), (15, 5))):
                    y = 9 + (start + f * 2) % 8
                    _dot(g, x - (y % 2), y, C if word == "ICE" and n % 2 else W)
        out.append(g)
    return out


def small(word, night=False, f=None):
    """The 11x9 icon from the forecast, centered in 16 rows, for the clock. f
    picks one of 4 moving frames."""
    import signweather
    if night and word in ("SUNNY", "PARTLY SUNNY"):
        sky = frames(word, True)          # as wide as the widest, so nothing shifts
        lit = [x for x in range(16) if any(d != signlink.DARK for g in sky for d in g[x])]
        return sky[(0, 1, 2, 1)[f or 0]][lit[0]:lit[-1] + 1]
    rows = ["." * 11] * 3 + (
        signweather.ICONS[word].split() if f is None else signweather.moving(word, f)
        ) + ["." * 11] * 4
    return signlink.ink(rows, signweather.PALETTE)


PLAIN = {"SUNNY": (255, 200, 0), "PARTLY SUNNY": (255, 200, 0), "RAIN": (0, 160, 255),
         "STORMS": (255, 200, 0), "ICE": (160, 0, 255)}


def plain(word, night=False, f=None):
    """The small icon in one color, without dark columns at its sides."""
    moon = night and word in ("SUNNY", "PARTLY SUNNY")
    rgb = (255, 240, 180) if moon else PLAIN.get(word, (255, 255, 255))
    return [[rgb if sum(d) > 200 else signlink.DARK for d in c] for c in small(word, night, f)]


def breeze(speed, degrees=None):
    """"SW 12 MPH". Wind goes by where it comes from."""
    if speed < 1:
        return "CALM"
    side = "" if degrees is None else ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[
        round(degrees / 45) % 8] + " "
    return "%s%d MPH" % (side, speed)


def today_picture(parts, word, night, temp, color, high, low, colors):
    """The same icon and temperature, then today's high over its low."""
    big = signlink.typeset([(color, "%d\u00b0" % temp)])
    for lines in (("HIGH %d" % high, "LOW %d" % low), ("HI %d" % high, "LO %d" % low), ("%d" % high, "%d" % low)):
        n = max(map(len, lines))              # numbers under each other
        rows = signlink.two_lines(*(" ".join((a, b.rjust(n - len(a) - 1))) if b else a for a, _, b in (
            t.partition(" ") for t in lines)))
        if len(rows[0]) <= signlink.WIDTH - 16 - len(big) - 4:
            break
    small = [[colors[y > 7] if row[x] == "1" else (0, 0, 0) for y, row in enumerate(rows)] for x in range(len(rows[0]))]
    gap = min(5, (signlink.WIDTH - 16 - len(big) - len(small)) // 2)
    rest = signlink.blank(gap) + big + signlink.blank(gap) + small
    out = [signlink.centered(icon + rest) for icon in frames(word, night)]
    return signlink.Picture(parts, out[0], out)


def now_picture(parts, word, night, temp, color, feels, wind, small_print="white"):
    """Icon, temperature, then how it feels over the wind."""
    big = signlink.typeset([(color, "%d\u00b0" % temp)])
    room = signlink.WIDTH - 16 - len(big)
    fits = (room - 5 + 1) // 6            # small letters are 5 wide, 1 apart
    speed = wind.split(" ", 1)[-1] if wind.count(" ") == 2 else wind
    lines = [next((w for w in ways if len(w) <= fits), ways[-1]) for ways in (
        ("FEELS %d" % feels, "FEEL %d" % feels, "%d" % feels),
        (wind, wind.replace(" MPH", "MPH"), speed, speed.replace(" ", "")))]
    small = signlink.ink(signlink.two_lines(*lines), signlink.rgb_of(small_print))
    spare = room - len(small)
    b = min(4, spare - 2)
    rest = signlink.blank(min(4, spare - b)) + big + signlink.blank(b) + small
    out = [signlink.centered(icon + rest) for icon in frames(word, night)]
    return signlink.Picture(parts, out[0], out)
