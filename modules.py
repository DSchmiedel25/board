"""
modules.py — one row for each thing the displays can show.

A module is a subject, like the weather or the NASCAR schedule: the sign's cards
about it on one side and the Pixoo's screen on the other, each with a switch and
a picture. The settings themselves stay where they were, in sign.json and
screens.json. This only lays them out.
"""

import html

import together

# (key, name, the sign's cards, the Pixoo's screen). "alert" and "message" are
# screens made of the sign's own words, so their switch is what the Pixoo does
# when those cards come up. "" means there's nothing for the Pixoo to show.
MODULES = [
    ("weather", "Weather", ("now", "weather", "weather 2", "freeze", "inside"), "weather"),
    ("alerts", "Weather alerts", together.ALERTS, "alert"),
    ("power", "Power outage risk", ("power",), "power"),
    ("playing", "Now playing on Jellyfin", ("playing",), "jellyfin"),
    ("today", "Calendar and reminders", ("agenda", "chore"), "agenda"),
    ("countdown", "Countdowns", ("countdown",), ""),
    ("services", "Services at home", ("outage",), "services"),
    ("pi", "Pi health", ("pi",), "pi"),
    ("race", "Live NASCAR race", ("race",), "podium"),
    ("nascar", "Next NASCAR race", ("nascar",), "nascar"),
    ("dirt", "Dirt tracks", ("dirt",), "flag"),
    ("holiday", "Holidays", ("holiday",), "holiday"),
    ("photo", "Photos", (), "photo"),
    ("stocks", "Biggest stock movers", ("stocks",), ""),
    ("news", "News headlines", ("news",), ""),
    ("pihole", "Pi-hole", ("pihole",), "pihole"),
]


def in_order(cards, screens):
    """The modules, by where their first card is. One with no cards follows
    whatever it follows on the Pixoo."""
    out = sorted((m for m in MODULES if m[2]), key=lambda m: min(cards.index(c) for c in m[2]))
    for m in MODULES:
        if not m[2]:
            before = screens[:screens.index(m[3])] if m[3] in screens else []
            at = [i for i, o in enumerate(out) if before and o[3] == before[-1]]
            out.insert(at[0] + 1 if at else 0 if m[3] in screens else len(out), m)
    return out


def switch(label, name, on, about, extra=""):
    return '<label class="tog"><span>%s</span><input type="checkbox"%s%s%s aria-label="%s"></label>' % (
        label, ' name="%s"' % name if name else "", " checked" if on else "", extra, html.escape(about))


def picture(tag, about, on, attr=""):
    """What it looks like. Tapping it puts it up, if attr says how."""
    if not attr:
        return '<div class="pic">%s</div>' % tag
    return '<button type="button" class="pic" %s aria-label="Show %s on the %s now">%s<span>Show now</span></button>' % (attr, html.escape(about), on, tag)


def sign_side(key, label, about, on, note, back=""):
    """A card's switch and picture. note is what to say when the picture is an example."""
    return '<div class="side">%s%s<small id="n_%s" hidden>%s</small>%s</div>' % (
        switch(label, "c_" + key, on, "Show %s on the sign" % about) if on is not None else '<p class="cap">%s</p>' % label,
        picture('<canvas width="768" height="128" data-card="%s"></canvas>' % key, about, "sign",
                "" if key == "message" else 'data-show="%s"' % key), key, html.escape(note), back)


def pixoo_side(screen, toggle, about, back=""):
    return '<div class="side px">%s%s%s<small class="ex" hidden>Example</small>%s</div>' % (
        toggle, picture('<img data-look="%s" alt="" width="64" height="64">' % screen, about, "Pixoo",
                        "" if screen == "message" else 'data-px="%s"' % screen),
        '<button type="button" class="quiet" id="replay" hidden>Replay</button>' if screen == "weather" else "", back)


def few(sides):
    """The first card, with any others folded up under it once there are more than two."""
    if len(sides) < 3:
        return "".join(sides)
    return '%s<details class="rest"><summary>%d more</summary>%s</details>' % (sides[0], len(sides) - 1, "".join(sides[1:]))


def nothing(words):
    return '<div class="side px"><p class="cap">Pixoo</p><small class="none">%s</small></div>' % html.escape(words)


def row(key, name, cards, screen, sign, pixoo, more):
    """sign and pixoo are each side's HTML, more is what opens under the name."""
    e = html.escape
    return ('<li class="mod" data-key="%s" data-cards="%s" data-screen="%s"><div class="top"><button type="button" class="grip" '
            'aria-label="Move %s. Use the arrow keys, or drag."><i></i></button><button type="button" class="nm" '
            'aria-expanded="false" aria-controls="x_%s"><span>%s</span></button></div>'
            '<div class="two"><div>%s</div>%s</div><div class="more" id="x_%s" hidden>%s</div></li>' % (
                key, ",".join(cards), screen if screen not in together.SAYS else "", e(name), key, e(name),
                sign or '<div class="side"><p class="cap">Sign</p><small>The sign can\'t show these.</small></div>', pixoo, key, more))


def fixed(key, name, sign, pixoo, more):
    """One that's always there, so it has no place in the order."""
    return row(key, name, (), "", sign, pixoo, more + links(key)).replace("<li ", '<li data-fixed ', 1).replace(
        '<button type="button" class="grip" aria-label="Move %s. Use the arrow keys, or drag."><i></i></button>' % html.escape(name), "", 1)


# What's set up elsewhere on the page: (button, tab, section).
LINKS = {"today": (("Calendars", "settings", "d_cal"), ("Reminders", "settings", "d_chores")),
         "countdown": (("Add or remove countdowns", "settings", "d_count"),), "news": (("Add or remove feeds", "settings", "d_feeds"),),
         "holiday": (("Pick which holidays", "settings", "d_days"),), "photo": (("Add or remove photos", "send", "s_photos"),),
         "message": (("Send a message", "send", "s_message"),)}


def links(key):
    return '<div class="acts">%s</div>' % "".join(
        '<button type="button" class="quiet" data-go="%s" data-open="%s">%s</button>' % (tab, box, words)
        for words, tab, box in LINKS[key]) if key in LINKS else ""
