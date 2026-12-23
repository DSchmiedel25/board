"""
signhome.py — cards about the house: the calendar, reminders, the Pi's health
and the temperature inside.

Reminders live in sign.json as {"id", "name", "at", "days", "done"}. days are
0 for Monday; none means just once, on "date". One stays up from its time
until somebody taps Done.
"""

import datetime as dt
import time

import signlink
from signfont import SMALL

MOST_CHORES, MAX_CHORE = 20, 26
CHORE_FOR = 12                        # hours a repeating one waits to be done
ONCE_FOR = 7 * 24
SENSOR_OLD = 3 * 3600                 # seconds before a room's reading is dropped
HOT, FULL, PACKED = 80, 90, 97        # degrees C, % of the Pi's card, % of another drive
ACROSS = 16                           # small letters in a line
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# ---------------------------------------------------------------- drawing

def plain(text):
    return " ".join("".join(c if c in SMALL else " " for c in text.upper()).split())


def wrap(text, across):
    """Two lines about as long as each other, or None if they won't fit."""
    words = plain(text).split()
    if len(words) < 2:
        return (words[0], "") if words and len(words[0]) <= across else None
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    top, bottom = min(pairs, key=lambda p: max(map(len, p)))
    return (top, bottom) if max(len(top), len(bottom)) <= across else None


def beside(icon, lines, colors):
    """An icon with two small lines to its right, each its own color."""
    rows = [signlink.two_lines(plain(line).ljust(max(map(len, lines))) or " ", "") if i == 0 else
            signlink.two_lines("", plain(line)) for i, line in enumerate(lines)]
    wide = max(len(r[0]) for r in rows)
    drawn = [signlink.ink(r, signlink.rgb_of(c)) for r, c in zip(rows, colors)]
    drawn = [d + signlink.blank(wide - len(d)) for d in drawn]
    both = [[a if a != signlink.DARK else b for a, b in zip(x, y)] for x, y in zip(*drawn)]
    return signlink.centered((icon + signlink.blank(4) if icon else []) + both)


def _box(rows, palette):
    return signlink.ink(rows, {k: signlink.rgb_of(v) for k, v in palette.items()})


def page_icon(day):
    """A tear-off calendar page with the date on it."""
    number = signlink.two_lines("", str(day))          # small digits, low on the page
    rows = ["0" * 13] + ["r" * 13] * 4 + ["w" + "0" * 11 + "w"] * 9 + ["w" * 13] + ["0" * 13]
    wide = len(number[0])
    left = (13 - wide) // 2
    for y in range(7):
        line = list(rows[6 + y])
        for x, dot in enumerate(number[9 + y]):
            if dot == "1":
                line[left + x] = "w"
        rows[6 + y] = "".join(line)
    return _box(rows, {"r": "red", "w": "white"})


BOX = ["0" * 11] * 2 + ["1" * 11] + ["1" + "0" * 9 + "1"] * 9 + ["1" * 11] + ["0" * 11] * 3


# ---------------------------------------------------------------- calendar

def when_words(at, now, all_day=False):
    """"IN 40 MIN", "TODAY 6 PM", "FRI 9 AM"."""
    left = (at - now).total_seconds() / 60
    if not all_day and 0 < left <= 60:
        return "IN %d MIN" % -(-left // 1)
    day = "TODAY" if at.date() == now.date() else at.strftime("%a").upper()
    if all_day:
        return day
    return day + at.strftime(" %-I %p" if not at.minute else " %-I:%M %p")


def agenda_parts(event, now, ink):
    if not event:
        return []
    at, title, all_day = event
    when, name = when_words(at, now, all_day), plain(title)
    parts = [(ink("agenda.title"), name + "    "), (ink("agenda.when"), when + "    ")]
    colors = [c for c, _ in parts]
    for icon, room in ((page_icon(at.day), 13), ([], ACROSS)):
        if name and len(name) <= room:
            return signlink.Picture(parts, beside(icon, (name, when), colors))
    return parts


def soon_enough(event, now, lead):
    """What makes it news: it's within the lead time the owner picked."""
    if not event or event[2] or not lead or (event[0] - now).total_seconds() > lead * 60:
        return None
    return event[1], event[0].isoformat()


# ---------------------------------------------------------------- reminders

def due(sign, now):
    """[(reminder, the moment it came due)] waiting to be done, oldest first."""
    out = []
    for c in (sign or {}).get("chores") or []:
        try:
            clock = dt.time.fromisoformat(c["at"])
            days, once = c.get("days") or [], c.get("date")
            back = [now.date(), now.date() - dt.timedelta(days=1)] if days else [
                dt.date.fromisoformat(once)]
        except (KeyError, TypeError, ValueError):
            continue
        for day in back:
            at = dt.datetime.combine(day, clock, now.tzinfo)
            waited = (now - at).total_seconds() / 3600
            if (days and day.weekday() not in days or not 0 <= waited < (CHORE_FOR if days else ONCE_FOR)
                    or c.get("done") == day.isoformat()):
                continue
            out.append((c, at))
            break
    return sorted(out, key=lambda x: x[1])


def next_date(at, now):
    """The first day a one-off set for this time can be on."""
    day = now.date()
    return day if dt.datetime.combine(day, dt.time.fromisoformat(at), now.tzinfo) > now else \
        day + dt.timedelta(days=1)


def finish(sign, key, now):
    """Mark one done, in place. Whether there was one."""
    for c, at in due(sign, now):
        if c["id"] == key:
            if c.get("days"):
                c["done"] = at.date().isoformat()
            else:
                sign["chores"] = [x for x in sign["chores"] if x["id"] != key]
            return True
    return False


def repeats(c):
    """How often, in words."""
    days = sorted(c.get("days") or [])
    if not days:
        try:
            return "Once, " + dt.date.fromisoformat(c["date"]).strftime("%a %b %-d")
        except (KeyError, TypeError, ValueError):
            return "Once"
    return {7: "Every day"}.get(len(days)) or ("Weekdays" if days == [0, 1, 2, 3, 4] else
                                               ", ".join(DAYS[d] for d in days))


def chore_parts(name, ink):
    color = ink("chore.text")
    parts = [(color, name + "    ")]
    box = signlink.ink(BOX, signlink.rgb_of("white"))
    big = signlink.typeset([(color, name)])
    if len(big) + 15 <= signlink.WIDTH:
        return signlink.Picture(parts, signlink.centered(box + signlink.blank(4) + big))
    lines = wrap(name, 13)
    return signlink.Picture(parts, beside(box, lines, (color, color))) if lines else parts


def chore_cards(sign, now, ink):
    return [("chore %d" % (i + 1), chore_parts(c["name"], ink), (c["id"], at.isoformat()))
            for i, (c, at) in enumerate(due(sign, now)[:3])]


# ---------------------------------------------------------------- the Pi

def troubles(sysnet):
    """[(kind, words)] for what needs somebody, worst first. Not what's merely
    busy: a card that's always up soon goes unread."""
    s = sysnet or {}
    net, out = s.get("net") or {}, []
    if (s.get("throttled") or {}).get("uv_now"):
        out.append(("power", "PI POWER IS LOW"))
    if (s.get("temp_c") or 0) >= HOT:
        out.append(("hot", "PI IS HOT %d\u00b0C" % round(s["temp_c"])))
    for d in s.get("disks") or []:
        main = d.get("mount") == "/"
        name = "PI" if main else plain(str(d.get("mount")).rstrip("/").split("/")[-1])[:6] or "DRIVE"
        if d.get("missing"):
            out.append(("gone " + name, "%s IS MISSING" % name))
        elif (d.get("pct") or 0) >= (FULL if main else PACKED):
            out.append(("full " + name, "%s %d%% FULL" % ("PI DISK" if main else name, d["pct"])))
    if (net.get("wan") or {}).get("loss") == 100:
        out.append(("internet", "INTERNET IS DOWN"))
    if (net.get("tailscale") or {}).get("up") is False:
        out.append(("tailscale", "TAILSCALE IS OFF"))
    return out


def pi_parts(sysnet, ink):
    lines = [words for _, words in troubles(sysnet)]
    if not lines:
        return []
    color = ink("pi.text")
    parts = [(color, words + "    ") for words in lines]
    if len(lines) > 2:
        return parts
    return signlink.Picture(parts, beside([], lines if len(lines) == 2 else wrap(lines[0], ACROSS),
                                          (color, color)))


# ---------------------------------------------------------------- inside

def rooms(readings, ts=None):
    """[(name, degrees F, humidity or None)] from recent readings."""
    out, ts = [], ts or time.time()
    for key, r in sorted((readings or {}).items() if isinstance(readings, dict) else []):
        try:
            if ts - r["ts"] <= SENSOR_OLD and -40 <= r["temp_f"] <= 150:
                out.append((plain(str(r.get("label") or key)), round(r["temp_f"]),
                            None if r.get("humidity") is None else round(r["humidity"])))
        except (KeyError, TypeError):
            continue
    return out


def inside_cards(found, outside, ink, warmth):
    """With one sensor, in against out. With more, a card for each room."""
    label, out = signlink.rgb_of(ink("inside.text")), []

    def side(lines, temp):
        rows = signlink.two_lines(*[w.ljust(max(map(len, lines))) for w in lines])
        return signlink.ink(rows, label) + signlink.blank(3) + signlink.typeset(
            [(ink("inside.temp", warmth(temp)), "%d\u00b0" % temp)])
    for i, (name, temp, damp) in enumerate(found[:4]):
        wet = "" if damp is None else "%d%%" % damp
        parts = [(ink("inside.text"), "%s " % (name if len(found) > 1 else "INSIDE")),
                 (ink("inside.temp", warmth(temp)), "%d\u00b0    " % temp)]
        columns = None
        if len(found) == 1 and outside is not None:
            parts += [(ink("inside.text"), "OUTSIDE "), (ink("inside.temp", warmth(outside)), "%d\u00b0    " % outside)]
            a, b = side(("IN", wet), temp), side(("OUT", ""), outside)
            room = signlink.WIDTH - len(a) - len(b)
            if room >= 4:
                columns = a + signlink.blank(room) + b
        if columns is None:
            title = name if len(found) > 1 else "INSIDE"
            columns = signlink.centered(side((title[:12].strip(), wet and wet + " HUMID"), temp))
        if len(columns) <= signlink.WIDTH:
            parts = signlink.Picture(parts, columns)
        out.append(("inside %d" % (i + 1), parts, None))
    return out
