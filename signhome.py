"""
signhome.py — cards about the house: reminders and the Pi's health.

Reminders live in sign.json as {"id", "name", "at", "days", "done"}. days are
0 for Monday; none means just once, on "date". One stays up from its time
until somebody taps Done.
"""

import datetime as dt

import signlink
from signfont import SMALL

MOST_CHORES, MAX_CHORE = 20, 26
CHORE_FOR = 12                        # hours a repeating one waits to be done
ONCE_FOR = 7 * 24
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


BOX = ["0" * 11] * 2 + ["1" * 11] + ["1" + "0" * 9 + "1"] * 9 + ["1" * 11] + ["0" * 11] * 3


CAMERA = ["0" * 13] * 3 + ["0000111110000", "1111111111111", "1000000000001", "1000011100001", "1000100010001", "1000100010001",
                            "1000100010001", "1000011100001", "1000000000001", "1111111111111"] + ["0" * 13] * 3


def snap_parts(got, ink):
    """A guest's photo has gone up on the Pixoo. got is ticker.snapped()'s."""
    if not got:
        return []
    many, who = len(got["names"]), plain(got.get("who") or "") or "A GUEST"
    top = "%d PHOTOS FROM" % many if many > 1 else "PHOTO FROM"
    colors = ink("snap.label"), ink("snap.name")
    words = [(colors[0], top + "  "), (colors[1], who + "    ")]
    if len(who) > ACROSS:
        return words
    wide = max(len(top), len(who)) * 6 - 1
    icon = signlink.ink(CAMERA, signlink.rgb_of(colors[0])) if wide + 17 <= signlink.WIDTH else None
    return signlink.Picture(words, beside(icon, (top, who), colors))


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
