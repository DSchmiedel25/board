"""
together.py — lets the Pixoo go with whatever the LED sign is showing.

The sign leads. ticker.py says what it's showing in signcard.json, and the
Pixoo looks here for something to match. If that file is missing, old, or says
the sign is off, the Pixoo carries on by itself. Neither ever waits for the
other.
"""

import json

FILE = "signcard.json"
BEAT = 60                             # seconds between "still here"s from the sign
OLD = 150                             # past this the sign has gone quiet
MODES = (("photos", "Match the sign, photos in between"),
         ("mix", "Match the sign, every screen in between"),
         ("off", "On its own"))

# What can cut in on what: lower wins.
WARNING, OUTAGE, TIMER, MATCH, FILL = range(5)

SCREENS = [
    ("weather",  "Weather",     "Now and the three-day forecast"),
    ("nascar",   "NASCAR",      "Next race for Cup, Xfinity and Trucks"),
    ("podium",   "Race field",  "Live order, grids and finishes"),
    ("flag",     "DirtCheck",   "Albany-Saratoga, Lebanon Valley, Fonda"),
    ("photo",    "Photos",      "Your uploads, one per turn"),
    ("services", "Services",    "What's up and what's down"),
    ("jellyfin", "Now playing", "Only while something is streaming"),
    ("agenda",   "Reminders",   "What's due, until it's done"),
    ("pi",       "Pi health",   "Temperature, storage and memory"),
    ("holiday",  "Holiday",     "Only on or near one"),
    ("power",    "Power risk",  "How likely the weather is to knock it out"),
    ("pihole",   "Pi-hole",     "How much it has blocked in the last day"),
    ("bathroom", "BathroomReport", "Yesterday's visitors and Google clicks"),
]
WHOSE = [("mine", "My photos and clips"), ("guests", "Guest photos and clips")]      # each can be left out of Photos
STARTS_OFF = {"pihole"}               # until somebody switches them on
RANK = {"warning": WARNING, "outage": OUTAGE, "paused": OUTAGE, "roulette": OUTAGE,      # those two, somebody's waiting on
        "sunset": OUTAGE, "snap": OUTAGE}               # and these are only for a moment
# Sign card -> [Pixoo screen, seconds] until the owner picks others. "" means
# no match, so photos. "alert" is what the sign is saying, large, and "message"
# is what somebody sent, with their name.
USUAL = {"warning": ["alert", 60], "outage": ["services", 30],
         "soon": ["alert", 30], "watch": ["alert", 30], "now": ["weather", 20],
         "weather": ["weather", 20], "weather 2": ["weather", 20], "freeze": ["weather", 20],
         "playing": ["jellyfin", 20], "paused": ["jellyfin", 30], "new": ["poster", 30], "roulette": ["poster", 30],
         "chore": ["agenda", 30], "pi": ["pi", 30], "holiday": ["holiday", 30],
         "power": ["power", 30], "pihole": ["pihole", 20], "bathroom": ["bathroom", 20],
         "sky": ["sky", 60], "sunset": ["sunset", 60], "snap": ["snap", 60], "snow": ["snow", 30], "air": ["air", 30], "battery": ["battery", 30], "update": ["update", 20],
         "message": ["message", 30]}
ALERTS = ("warning", "watch", "soon")
POSTERS = ("new", "roulette")         # and "poster" is the movies the sign is naming
SCENES = ("snow", "sky", "sunset", "snap", "air", "battery", "update") # these each have a picture of their own
SAYS = ("alert", "message", "poster") + SCENES  # screens made of the sign's own words
SECONDS = (10, 20, 30, 45, 60, 90, 120)
ALSO = 600                            # and an alert that's only for the Pixoo, this often


def match(saved, card):
    """[screen, seconds] for a card, with anything odd put right."""
    usual = USUAL.get(card, ["", 30])
    got = saved.get(card) if isinstance(saved, dict) else None
    if not (isinstance(got, list) and len(got) == 2 and isinstance(got[0], str)):
        return usual
    known = {k for k, _, _ in SCREENS if k != "photo"} | {""} | (
        {"alert"} if card in ALERTS else {"message"} if card == "message" else {"poster"} if card in POSTERS else
        {card} if card in SCENES else set())
    return [got[0] if got[0] in known else usual[0], got[1] if got[1] in SECONDS else usual[1]]


# How long each Pixoo screen usually stays up, for the settings page. board.py
# has its own times for mornings and race nights.
USUALLY = {"flag": 14, "weather": 14, "nascar": 12, "podium": 10, "photo": 12, "services": 10, "jellyfin": 18,
           "agenda": 12, "pi": 8, "holiday": 12, "power": 12, "pihole": 12, "bathroom": 12}


def times(saved):
    """The screen times somebody picked, from screens.json. The page used to
    save the usual ones too, whatever was changed, so those don't count unless
    the file is from after that was fixed."""
    dwell = saved.get("dwell")
    out = {k: int(v) for k, v in (dwell if isinstance(dwell, dict) else {}).items() if k in USUALLY and str(v).isdigit()}
    return out if saved.get("timed") else {k: v for k, v in out.items() if v not in (USUALLY[k], 12)}


def whose(saved, ts):
    """{"mine": on?, "guests": on?} from screens.json. On unless switched off."""
    import backon
    was, keys = saved.get("photos"), [k for k, _ in WHOSE]
    was, back = was if isinstance(was, dict) else {}, backon.saved(saved.get("back"), keys)
    return {k: backon.is_on(was.get(k, True), back.get(k), ts) for k in keys}


def merged(now, form):
    """A form as if the page had sent everything, when it only sent what
    changed. now is the form as things stand. "changed" names what's different:
    one that's named but not there was unchecked, or cleared."""
    if "changed" not in form:
        return form
    names = [n for n in form["changed"].split(",") if n]
    return {**{k: v for k, v in now.items() if k not in names}, **{k: form[k] for k in names if k in form},
            "do": form.get("do", ""), "changed": form["changed"]}


def solo(conf):
    """Pixoo screens that no card switched on for the sign would bring up."""
    with_it = {conf["match"][card][0] for card, on in conf["cards"].items() if on and card in conf["match"]}
    return [k for k, _, _ in SCREENS if k not in with_it and k not in ("photo", "holiday")]     # that one joins the photos anyway


def in_order(saved, keys):
    """Every key once: the owner's order first, then any they've not placed."""
    out = list(dict.fromkeys(k for k in saved if k in keys)) if isinstance(saved, list) else []
    for i, k in enumerate(keys):              # a new one goes in beside its neighbor
        if k not in out:
            out.insert(out.index(keys[i - 1]) + 1 if i else len(out), k)
    return out


class Partner:
    """The Pixoo's view of the sign."""

    def __init__(self, path):
        self.path, self.doc, self.read_at = path, None, None
        self.had = {}                 # showing -> when it was last matched
        self.saying = []              # the words for each screen of them handed out

    def look(self, ts):
        """What the sign says, or None if there's nothing to go with."""
        if self.read_at is None or not 0 <= ts - self.read_at < 1:
            self.read_at, self.doc = ts, None
            try:
                with open(self.path) as f:
                    doc = json.load(f)
                if (-OLD < ts - doc["at"] < OLD and not doc.get("off")
                        and doc.get("mode") in ("photos", "mix")):
                    self.doc = doc
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
        return self.doc

    def _match(self, ts, can, again=False):
        """(rank, steps, id) for something not matched yet, or None. again is
        for alerts, which go round for as long as the sign has them up."""
        doc, been = self.look(ts) or {}, []
        for card in doc.get("cards") or []:
            rank = RANK.get(card, MATCH)
            name, secs = (doc.get("match") or {}).get(card) or ("", 0)
            words = doc.get("words")
            words = (words.get(card) or []) if isinstance(words, dict) else []
            if name in SAYS:          # a screen for each, sharing the time, or none if there's nothing to say
                steps = [(name, max(10, secs // len(words)), rank) for _ in words]
            else:
                steps = [(name, secs, rank)] if name and can(name) else []
            key = "%s %s" % (card, doc.get("id"))
            if steps and key not in self.had:
                return rank, steps, key, words
            if steps and again and doc.get("hold"):
                been.append((self.had[key], (rank, steps, key, words)))
        for card, secs, words in doc.get("also") or []:
            key, rank = "also %s %s" % (card, words), RANK.get(card, MATCH)
            if words and (key not in self.had or ts - self.had[key] >= ALSO):
                return rank, [("alert", max(10, secs // len(words)), rank) for _ in words], key, words
        return min(been, key=lambda b: b[0])[1] if been else None

    def timer(self, ts):
        return (self.look(ts) or {}).get("timer")

    def cuts(self, ts, rank, can):
        """Whether something has come up that shouldn't wait for what's on."""
        if rank > TIMER and self.timer(ts):
            return True
        got = self._match(ts, can)
        if got and got[2].startswith("roulette "):            # the next pick takes over from the last
            return rank >= OUTAGE
        return bool(got and got[0] < min(rank, TIMER))

    def take(self, ts, can, worst=FILL):
        """The next screens to show, [(name, seconds, rank)], or []."""
        got = self._match(ts, can)
        if self.timer(ts) and worst >= TIMER and not (got and got[0] < TIMER):
            return [("timer", 0, TIMER)]
        if not got and worst == FILL:
            got = self._match(ts, can, True)
        if not got or got[0] > worst:
            return []
        self.had = {k: t for k, t in self.had.items() if ts - t < 3600}
        self.had[got[2]] = ts
        if got[1][0][0] in SAYS:
            self.saying = list(got[3])
        return got[1]
