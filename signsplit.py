"""
signsplit.py — two less important cards sharing the LED sign, side by side.

Two weather notices go together. Otherwise the forecast takes the left and
gives up a day to make room. Everything
else has a short two-line version, small enough that any two fit.
"""

import signlink

ROOM = signlink.WIDTH - 5             # for the two of them, with a line between
WIDEST = 47                           # eight small letters
LINE = (45, 45, 45)
# Cards that can share, and whether they do unless told otherwise.
CAN = {"weather": True, "watch": True, "freeze": False, "stocks": False,
       "countdown": False, "pihole": False}
# What an alert is about, short enough to sit over the word WATCH.
SHORT = (("THUNDERSTORM", "STORM"), ("WINTER WEATHER", "WINTER"), ("WINTER", "SNOW"),
         ("SNOW", "SNOW"), ("BLIZZARD", "SNOW"), ("ICE", "ICE"), ("FREEZING", "ICE"),
         ("FLOOD", "FLOOD"), ("WIND", "WIND"), ("COLD", "COLD"), ("CHILL", "COLD"),
         ("FREEZE", "FREEZE"), ("FROST", "FROST"), ("HEAT", "HEAT"), ("FIRE", "FIRE"),
         ("FOG", "FOG"), ("AIR", "AIR"), ("TROPICAL", "STORM"), ("HURRICANE", "STORM"))


def small(top, bottom, color):
    """Two short lines, or None if they're too long to share."""
    top, bottom = top.upper(), bottom.upper()
    rows = signlink.two_lines(top.center(len(bottom)), bottom.center(len(top)))
    return signlink.ink(rows, signlink.rgb_of(color)) if rows and len(rows[0]) <= WIDEST else None


def watch(name, color):
    word = next((short for key, short in SHORT if key in name), "WEATHER")
    return small(word, name.split()[-1], color)


def _forecast(draw, room, f=None):
    """Two days. Fewer than that isn't worth giving up the third."""
    a, b = (draw(2, f) + [None])[:2]
    out = a + signlink.blank(4) + b if b else []
    return out if 0 < len(out) <= room else None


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
    found, news = {name: parts for name, parts, _ in deck}, {name: n for name, _, n in deck}
    waiting = [n for n in found if halves.get(n)]
    pairs = []

    def match(names):
        """Pair off whoever fits together, first come first."""
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if a in waiting and b in waiting and len(halves[a]) + len(halves[b]) <= ROOM:
                    pairs.append((a, b))
                    waiting.remove(a)
                    waiting.remove(b)
    match([n for n in waiting if n.startswith("watch")])      # weather keeps together
    if draw and "weather" in found:
        beside = next((n for n in waiting if _forecast(draw, ROOM - len(halves[n]))), None)
        if beside:
            pairs.append(("weather", beside))
            waiting.remove(beside)
    match(list(waiting))
    made, used = {}, set()
    for a, b in pairs:
        frames = None
        if a == "weather":
            room = ROOM - len(halves[b])
            columns = _join(_forecast(draw, room), halves[b])
            frames = [_join(_forecast(draw, room, f), halves[b]) for f in range(4)]
        else:
            columns = _join(halves[a], halves[b])
        made[a] = ("%s+%s" % (a, b), signlink.Picture(
            list(found[a]) + list(found[b]), columns, frames), (news[a], news[b]) if news[a] or news[b] else None)
        used.add(b)
    return [made.get(c[0], c) for c in deck if c[0] not in used]
