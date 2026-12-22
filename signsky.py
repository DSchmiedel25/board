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


def _rays(g, cx, cy, near, far, turn):
    slant = ((1, 1), (1, -1), (-1, 1), (-1, -1))
    for dx, dy in (((1, 0), (-1, 0), (0, 1), (0, -1)) if turn else slant):
        a, b = (near, far) if turn else (near - 1, far - 2)
        for n in range(a, b + 1):
            _dot(g, round(cx + dx * n), round(cy + dy * n), O)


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
            _disc(g, 7.5, 7.5, 4.3, Y)
            _rays(g, 7.5, 7.5, 6, 7, f % 2 == 0)
            _rays(g, 7.5, 7.5, 6, 6, f % 2 == 1)
        elif word == "PARTLY SUNNY":
            _disc(g, 4.5, 4.5, 3.3, Y)
            _rays(g, 4.5, 4.5, 4, 4 + (f % 2), True)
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


def small(word, night=False):
    """The 11x9 icon from the forecast, centered in 16 rows, for the clock."""
    import signweather
    if night and word in ("SUNNY", "PARTLY SUNNY"):
        return [c for c in frames(word, True)[0] if any(d != signlink.DARK for d in c)]
    rows = ["." * 11] * 3 + signweather.ICONS[word].split() + ["." * 11] * 4
    return signlink.ink(rows, signweather.PALETTE)


def now_picture(parts, word, night, temp, color, feels, wind, small_print="white"):
    """Icon, temperature, then two small lines."""
    lines = signlink.two_lines("FEELS %d" % feels, "WIND %d" % wind)
    rest = (signlink.typeset([(color, "%d\u00b0" % temp)]) + signlink.blank(4)
            + signlink.ink(lines, signlink.rgb_of(small_print)))
    out = []
    for icon in frames(word, night):
        columns = icon + signlink.blank(4) + rest
        if len(columns) > signlink.WIDTH:
            columns = icon + signlink.blank(2) + rest[:signlink.WIDTH - 18]
        out.append(signlink.centered(columns))
    return signlink.Picture(parts, out[0], out)
