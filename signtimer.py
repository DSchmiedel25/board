"""
signtimer.py — kitchen timers for the LED sign.

Timers live in sign.json as {"id", "name", "secs", "ends"}. A running one sits
beside the clock while cards carry on. Its last minute takes the sign over,
then it flashes until dismissed or DONE_FOR runs out.
"""

import math

import signlink

MOST, MAX_NAME, MAX_MINUTES = 3, 9, 600
DONE_FOR = 120                        # seconds it flashes when it's up
LAST = 60                             # seconds left when it takes over
FLASH = 5
COLOR = "yellow"                      # as on the Pixoo, near enough


def live(sign, ts):
    """Running or just finished, soonest first."""
    return sorted((t for t in (sign or {}).get("timers") or [] if ts < t["ends"] + DONE_FOR),
                  key=lambda t: t["ends"])


def words(left):
    """Time left, never claiming less than there is."""
    if left <= LAST:
        return "0:%02d" % (math.ceil(left / 10) * 10) if left <= 50 else "1:00"
    minutes = math.ceil(left / 60)
    return "%d MIN" % minutes if minutes < 100 else "%dH %02dM" % divmod(minutes, 60)


def beside(timer, now, color="white"):
    """The clock with a running timer on its right."""
    clock = "%d:%02d" % (now.hour % 12 or 12, now.minute)
    left = words(timer["ends"] - now.timestamp())
    parts = [(color, clock + "    "), (COLOR, left)]
    big = signlink.typeset([(color, clock)])
    small = signlink.ink(signlink.two_lines(timer["name"] or "TIMER", left),
                         signlink.rgb_of(COLOR))
    room = signlink.WIDTH - len(big) - len(small)
    return signlink.Picture(parts, big + signlink.blank(room) + small)


def takeover(timer, ts):
    """(key, parts) for the last minute and the end, else None."""
    left, name = timer["ends"] - ts, timer["name"] or "TIMER"
    if left > LAST:
        return None
    if left > 0:
        count = words(left)
        big = signlink.typeset([(COLOR, count)])
        small = signlink.ink(signlink.two_lines(name, "LEFT"), signlink.rgb_of("white"))
        return ("timer", timer["id"], count), signlink.Picture(
            [("white", name + " "), (COLOR, count)],
            signlink.centered(small + signlink.blank(6) + big))
    # The words, then the same dots reversed, taking turns.
    lit = int(ts // FLASH) % 2
    columns = signlink.centered(signlink.typeset([("red", "TIME'S UP")]))
    if lit:
        red = signlink.rgb_of("red")
        columns = [[signlink.DARK if d != signlink.DARK else red for d in c] for c in columns]
    return ("timer", timer["id"], "done", lit), signlink.Picture(
        [("red", "TIME'S UP " + name)], columns)


def wake(sign, ts, tick):
    """Seconds until the sign next needs a look."""
    rest = tick - ts % tick
    for t in live(sign, ts):
        left = t["ends"] - ts
        if left <= 0:
            rest = min(rest, FLASH - ts % FLASH)
        elif left <= LAST + tick:
            rest = min(rest, left % 10 or 10)
    return rest + .05
