"""
signsplit.py — two less important cards sharing the LED sign, side by side.

The forecast takes the left and gives up a day or two to make room. Everything
else has a short two-line version, small enough that any two fit.
"""

import signlink

HALF = (signlink.WIDTH - 5) // 2
LINE = (45, 45, 45)
# Cards that can share, and whether they do unless told otherwise.
CAN = {"weather": True, "watch": True, "freeze": False, "stocks": False,
       "countdown": False, "nascar": False, "pihole": False}
# What a watch is about, short enough to sit over the word WATCH.
SHORT = (("THUNDERSTORM", "STORM"), ("WINTER", "SNOW"), ("SNOW", "SNOW"), ("BLIZZARD", "SNOW"),
         ("ICE", "ICE"), ("FLOOD", "FLOOD"), ("WIND", "WIND"), ("COLD", "COLD"), ("CHILL", "COLD"),
         ("FREEZE", "FREEZE"), ("HEAT", "HEAT"), ("FIRE", "FIRE"), ("TROPICAL", "STORM"),
         ("HURRICANE", "STORM"))


def small(top, bottom, color):
    """Two lines no wider than half the sign, or None."""
    top, bottom = top.upper(), bottom.upper()
    rows = signlink.two_lines(top.center(len(bottom)), bottom.center(len(top)))
    return signlink.ink(rows, signlink.rgb_of(color)) if rows and len(rows[0]) <= HALF else None


def watch(name, color):
    word = next((short for key, short in SHORT if key in name), "WEATHER")
    return small(word, "WATCH", color)


def _forecast(draw, room, f=None):
    """As many days as fit in room."""
    for n in (2, 1):
        blocks = draw(n, f)
        out = [c for b in blocks[:-1] for c in b + signlink.blank(4)] + blocks[-1]
        if len(out) <= room:
            return out
    return None


def _join(left, right):
    """One against each edge's middle, with a faint line between."""
    room = signlink.WIDTH - len(left) - len(right) - 1
    a = room // 4
    b = (room - 2 * a) // 2
    c = room - 2 * a - b
    return (signlink.blank(a) + left + signlink.blank(b) + [[LINE] * signlink.HEIGHT]
            + signlink.blank(c) + right + signlink.blank(a))


def pair(deck, halves, draw=None):
    """The deck, with cards that can share a screen sharing one. halves is
    {card name: columns}. draw(days, frame) gives the forecast's days."""
    found = {name: parts for name, parts, _ in deck}
    waiting = [n for n in found if halves.get(n)]
    pairs = []
    if draw and "weather" in found and waiting:
        pairs.append(("weather", waiting.pop(0)))
    while len(waiting) > 1:
        pairs.append((waiting.pop(0), waiting.pop(0)))
    made, used = {}, set()
    for a, b in pairs:
        frames = None
        if a == "weather":
            room = signlink.WIDTH - len(halves[b]) - 5
            if not _forecast(draw, room):
                continue
            columns = _join(_forecast(draw, room), halves[b])
            frames = [_join(_forecast(draw, room, f), halves[b]) for f in range(4)]
        else:
            columns = _join(halves[a], halves[b])
        made[a] = ("%s+%s" % (a, b), signlink.Picture(
            list(found[a]) + list(found[b]), columns, frames), None)
        used.add(b)
    return [made.get(c[0], c) for c in deck if c[0] not in used]
