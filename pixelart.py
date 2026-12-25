"""
pixelart.py — solid little weather pictures, like an old DOS game's.

For the typed-out weather. pixooterm.py uses the big shaded ones, 64 dots wide
and in motion. signterm.py uses the 16-dot ones, a single color each, because
that's all the sign can scroll.
"""

import math
import random

WHITE, PALE, SHADE, DEEP = (250, 252, 255), (206, 218, 238), (150, 168, 200), (104, 120, 152)
STORM = ((158, 168, 190), (122, 132, 156), (90, 98, 122), (62, 68, 90))
SUN, GLOW, WARM, RUST = (255, 208, 48), (255, 240, 140), (255, 160, 32), (120, 62, 0)
MOON = ((255, 246, 200), (240, 220, 150), (190, 164, 100))
RAIN, SPLASH, ICE, BOLT, INK = (70, 150, 255), (150, 200, 255), (170, 226, 255), (255, 236, 70), (16, 18, 28)

LOW = 31                                      # the last row before the words


def put(img, x, y, color, top=2):
    if 0 <= x < 64 and top <= y <= LOW:
        img.putpixel((int(x), int(y)), color)


def blob(circles, base):
    """The dots of a cloud: circles on a flat bottom."""
    left, right = min(x - r for x, _, r in circles), max(x + r for x, _, r in circles)
    dots = {(x, y) for cx, cy, r in circles for x in range(int(cx - r), int(cx + r) + 2) for y in range(int(cy - r), base + 1)
            if (x - cx) ** 2 + (y - cy) ** 2 < r * r}
    floor = max(cy for _, cy, _ in circles)
    dots |= {(x, y) for x in range(int(left) + 1, int(right)) for y in range(int(floor), base + 1)}
    corners = {(x, base) for x in (min(a for a, _ in dots), max(a for a, _ in dots))}
    return dots - corners


BIG = ((21, 16, 6), (31, 11, 9), (42, 15, 7))


def cloud(img, circles, base, dx=0, dy=0, tones=(WHITE, PALE, SHADE, DEEP)):
    """Lit from the top left, with the shading checkered where tones meet."""
    dots = blob(circles, base)
    for x, y in dots:
        if (x + 1, y + 1) not in dots or y == base:
            tone = 2
        else:
            down = (y - (base - 6)) / 2 + (x - 31) / 26
            tone = 0 if down < 0 else (x + y) % 2 if down < 1 else 1
        if (x, y + 1) not in dots and y == base:
            tone = 3 if x % 2 else 2
        put(img, x + dx, y + dy, tones[tone])


def sun(img, cx, cy, r, t, hot=False, face=True):
    """With rays that take turns, a face, and sunglasses when it's hot."""
    long = int(t * 1.6) % 2
    for k in range(8):
        a, b = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))[k]
        far = 4 if k % 2 == long else 2
        for i in range(far):
            color = SUN if i < far - 1 else WARM
            if a and b:                                       # a diagonal, two dots thick
                x, y = cx + a * (round(r * .72) + 2 + i), cy + b * (round(r * .72) + 2 + i)
                put(img, x, y, color)
                put(img, x - a, y, color)
            else:
                x, y = cx + a * (r + 3 + i), cy + b * (r + 3 + i)
                for w in (0, 1):
                    put(img, x + (w - 1 if b else 0), y + (w - 1 if a else 0), color)
    for x in range(cx - r - 1, cx + r + 1):
        for y in range(cy - r - 1, cy + r + 1):
            u, v = x + .5 - cx, y + .5 - cy
            if u * u + v * v <= (r + .1) ** 2:
                lean = u + v
                put(img, x, y, GLOW if lean < -r * .75 else WARM if lean > r * .85 or lean > r * .6 and (x + y) % 2 else SUN)
    if not face:
        return
    if hot:
        for x in range(cx - 6, cx + 6):
            put(img, x, cy - 3, INK)
        for ex in (cx - 5, cx + 1):
            for x in range(ex, ex + 4):
                for y in range(cy - 2, cy + 1):
                    if not (y == cy and x in (ex, ex + 3)):
                        put(img, x, y, INK)
            put(img, ex + 1, cy - 2, PALE)
    else:
        blink = t % 3.4 < .18
        for ex in (cx - 4, cx + 2):
            for x in (ex, ex + 1):
                for y in ((cy - 1,) if blink else (cy - 3, cy - 2, cy - 1)):
                    put(img, x, y, RUST)
    for x, y in ((-4, 2), (-3, 3), (-2, 4), (-1, 4), (0, 4), (1, 4), (2, 3), (3, 2)):
        put(img, cx + x, cy + y, RUST)


def moon(img, cx=32, cy=16, r=11):
    for x in range(cx - r - 1, cx + r + 2):
        for y in range(cy - r - 1, cy + r + 2):
            u, v = x - cx, y - cy
            if u * u + v * v < r * r and (u - 6) ** 2 + (v + 3) ** 2 > (r - 1.5) ** 2:
                edge = u * u + v * v > (r - 1.6) ** 2 and v > 0
                put(img, x, y, MOON[2] if edge else MOON[1] if v > 2 and (x + y) % 2 else MOON[0])
    for x, y in ((-7, 1), (-6, 1), (-7, 2), (-4, 6), (-3, 6)):               # craters
        put(img, cx + x, cy + y, MOON[2])


def stars(img, t, seed):
    rnd = random.Random(seed)
    for i in range(12):
        x, y = rnd.choice((rnd.randrange(3, 18), rnd.randrange(46, 61))), rnd.randrange(4, 29)
        shine = math.sin(t * 2.2 + i * 1.7)
        if shine > .5 and i % 3 == 0:
            for a, b in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                put(img, x + a, y + b, SHADE)
        if shine > -.6:
            put(img, x, y, WHITE if shine > .2 else DEEP)


def bolt(img, x, y):
    for dy, (a, b) in enumerate(((3, 7), (3, 6), (2, 6), (2, 5), (1, 7), (1, 6), (3, 5), (2, 5), (2, 4), (1, 3), (1, 2))):
        for dx in range(a, b):
            put(img, x + dx, y + dy, WHITE if dx == a and dy < 6 else BOLT)


def scene(img, what, t, wind, seed, temp):
    """The picture, t seconds in."""
    rnd = random.Random(seed)
    blow, sway = max(1, min(4, wind / 7)), round(math.sin(t * .9) * min(3, wind / 6))
    if what == "sun":
        sun(img, 32, 16, 8, t, temp >= 80)
    elif what == "night":
        stars(img, t, seed)
        moon(img)
    elif what == "part":
        sun(img, 22, 13, 6, t, face=False)
        cloud(img, ((28, 22, 4), (36, 18, 7), (45, 21, 5)), 27, sway)
    elif what == "fog":
        for i, (y, w, tone) in enumerate(((4, 30, DEEP), (9, 42, SHADE), (14, 36, PALE), (19, 46, SHADE), (24, 34, PALE), (29, 40, DEEP))):
            x = round(32 - w / 2 + math.sin(t * .7 + i * 1.9) * 7)
            for k in range(w):
                put(img, x + k, y, tone)
                put(img, x + k + (1 if i % 2 else -1), y + 1, tone)
    elif what == "cloud":
        cloud(img, ((41, 12, 5), (49, 10, 6)), 17, -sway, 0, STORM)          # one behind
        cloud(img, ((19, 19, 6), (29, 15, 8), (39, 19, 6)), 26, sway)
    else:
        flash = what == "storm" and t % 2.6 < .5 and t % .2 < .12
        if what == "snow":
            for x in range(64):                               # it settles
                deep = min(3, t * .28 * (.6 + .4 * math.sin(x * .37 + seed) + .25 * math.sin(x * 1.3)))
                for y in range(int(deep + .5)):
                    put(img, x, LOW - y, WHITE if y == int(deep + .5) - 1 else PALE)
            for i in range(12):
                y = 20 + (rnd.uniform(0, 12) + t * rnd.uniform(3, 5.5)) % 11
                x = 5 + (rnd.uniform(0, 54) + math.sin(t * 1.5 + i) * 1.6 + t * blow * .5) % 54
                put(img, x, y, WHITE)
                if i % 2:
                    for a, b in ((0, -1), (-1, 0), (1, 0), (0, 1)):
                        put(img, int(x) + a, int(y) + b, ICE)
        else:
            for i in range(13):
                y = 20 + (rnd.uniform(0, 11) + t * rnd.uniform(16, 22)) % 12
                x = 8 + (rnd.uniform(0, 48) - (y - 20) * blow * .3) % 48
                frozen = what == "ice" and i % 2
                for k in range(3 if not frozen else 2):
                    if y + k < LOW:
                        put(img, int(x) - (k == 2 and blow > 2), int(y) + k, ICE if frozen else RAIN)
                        if frozen:
                            put(img, int(x) + 1, int(y) + k, WHITE)
                if y > 29:                                    # a splash
                    put(img, int(x) - 1, LOW - 1, SPLASH)
                    put(img, int(x) + 1, LOW - 1, SPLASH)
        if flash:
            bolt(img, 18 + int(t / 2.6) * 11 % 22, 20)
        cloud(img, BIG, 21, sway, 0, STORM if what == "storm" and not flash else (WHITE, PALE, SHADE, DEEP))


# --- the sign's, sixteen dots tall

SMALL = {
    "sun": (".......##.......", ".##....##....##.", "..##........##..", "......####......", "....########....", "...##########...",
            "...##########...", "##.##########.##", "##.##########.##", "...##########...", "...##########...", "....########....",
            "......####......", "..##........##..", ".##....##....##.", ".......##......."),
    "cloud": (".....####.......", "...########.....", "..##########....", "..##########.##.", ".###############", "################",
              "################", "################", "################", ".##############."),
    "rain": (".....####.......", "...########.....", "..##########.##.", ".###############", "################", "################",
             ".##############.", "................", "..#...#...#...#.", "..#...#...#...#.", ".#...#...#...#..", "................",
             "....#...#...#...", "....#...#...#...", "...#...#...#....", "................"),
    "snow": (".....####.......", "...########.....", "..##########.##.", ".###############", "################", "################",
             ".##############.", "................", "..#.......#.....", ".###.....###....", "..#...#...#...#.", ".....###.....###",
             "..#...#...#...#.", ".###.....###....", "..#.......#.....", "................"),
    "bolt": ("....#####", "...#####.", "...####..", "..#####..", "..####...", ".########", ".#######.", "....###..", "...###...", "...##....",
             "..###....", "..##.....", ".##......", ".#......."),
    "moon": ("....####...", "..####.....", ".####......", ".###.......", "####.......", "####.......", "####.......", "####.......",
             "#####......", ".#####...##", ".##########", "..########.", "....####..."),
    "star": ("..#..", "..#..", "#####", "..#..", "..#.."),
    "fog": ("..##############", "..##############", "................", "################", "################", "................",
            "############....", "############....", "................", "..##############", "..##############"),
}
