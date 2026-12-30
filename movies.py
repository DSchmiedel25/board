"""
movies.py — new movies in the Jellyfin library, and picking one to watch.

New ones are found by remembering every movie there's ever been: Jellyfin's own
"date added" is often the file's date, so an old file copied over yesterday
wouldn't look new. A better copy of a movie that was already there isn't news,
and neither is a drive that went away and came back.
"""

import io
import os
import random
import sys
import threading
import time
from urllib.parse import urlencode

import jellyfin
import safefile
import signlink

FILE = "library.json"
EVERY, FULLY = 300, 3600              # seconds between counts, and between looking at every title
NEWS_FOR = 24 * 3600                  # how long one is new
PATIENCE = 3600                       # seconds to wait for a poster before saying so without it
SLOW = 40                             # seconds. The whole library takes the Pi a while
NAMED, POSTERS = 3, 3                 # more new ones than this are only counted
PICKS, EACH, ROUNDS = 3, 20, 2        # how many to choose from, seconds each, and times around
MINUTES = (0, 90, 120, 150)           # "how long have you got", 0 for no limit
MOVIES = "Recursive=true&IncludeItemTypes=Movie&CollapseBoxSetItems=false&EnableTotalRecordCount=false&EnableImageTypes=Primary"


def minutes(item):
    return round((item.get("RunTimeTicks") or 0) / 6e8)


def length(mins):
    """"1H 52M"."""
    h, m = divmod(mins, 60)
    return " ".join(x for x in ("%dH" % h if h else "", "%dM" % m if m else "") if x)


def _name(item):
    return "%s|%s" % (str(item.get("Name") or "").lower(), item.get("ProductionYear") or "")


# ---------------------------------------------------------------- new ones

class Library:
    """What's been in the library, kept in library.json. Looks from a thread of
    its own, since the clock can't wait for it."""

    def __init__(self, data_dir, base, key):
        self.path, self.base, self.key = os.path.join(data_dir, FILE), base, key
        try:
            saved = safefile.read(self.path)
            saved = saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            saved = {}
        self.ids, self.names = set(saved.get("ids") or []), set(saved.get("names") or [])
        self.new = [n for n in saved.get("new") or [] if isinstance(n, dict) and n.get("id")]
        self.waiting, self.count = {}, None                   # id -> when it was first seen without a poster
        self.tried = self.full = None
        self.job = None

    def look(self, now=None):
        """Start looking, if it's time to."""
        clock = time.monotonic()
        if not self.key or self.tried is not None and clock - self.tried < EVERY or self.job and self.job.is_alive():
            return
        self.tried = clock
        self.job = threading.Thread(target=self._try, args=(now or time.time(),), daemon=True)
        self.job.start()

    def _try(self, now):
        try:
            self.refresh(now)
        except Exception as e:            # it's in the background: say and go on
            print("library: %r" % e, file=sys.stderr)

    def refresh(self, now):
        count = (jellyfin._get(self.base, self.key, "/Items/Counts") or {}).get("MovieCount")
        clock = time.monotonic()
        if count == self.count and not self.waiting and self.full is not None and clock - self.full < FULLY:
            return
        items = jellyfin._get(self.base, self.key, "/Items?EnableUserData=false&" + MOVIES, wait=SLOW).get("Items") or []
        self.count, self.full = count, clock
        if items:
            self.take(items, now)

    def take(self, items, now):
        """Compare the whole library with what's been in it."""
        first, was = not self.ids, (len(self.ids), len(self.names), len(self.new))
        fresh = []
        for item in items:
            if not item.get("Id") or item["Id"] in self.ids:
                continue
            if first or _name(item) in self.names:
                self.ids.add(item["Id"])
                self.names.add(_name(item))
            elif (item.get("ImageTags") or {}).get("Primary") or now - self.waiting.setdefault(item["Id"], now) >= PATIENCE:
                fresh.append(item)
        for item in fresh:
            self.ids.add(item["Id"])
            self.names.add(_name(item))
            self.waiting.pop(item["Id"], None)
        there = {item.get("Id") for item in items}
        self.waiting = {k: v for k, v in self.waiting.items() if k in there}
        self.new = [n for n in self.new if now - n["at"] < NEWS_FOR and n["id"] in there] + [
            {"id": item["Id"], "title": str(item.get("Name") or "?"), "year": item.get("ProductionYear"), "at": now}
            for item in fresh]
        if first or (len(self.ids), len(self.names), len(self.new)) != was:
            safefile.write(self.path, {"ids": sorted(self.ids), "names": sorted(self.names), "new": self.new})

    def news(self, now):
        """The new ones, latest first."""
        return sorted((n for n in self.new if 0 <= now - n["at"] < NEWS_FOR), key=lambda n: -n["at"])


def new_parts(new, ink):
    if not new:
        return []
    label, title = ink("new.label"), ink("new.title")
    if len(new) > NAMED:
        words = "%d NEW MOVIES" % len(new)
        return signlink.Picture([(label, words + "    ")], signlink.centered(signlink.typeset([(label, words)])))
    return [(label, "NEW IN LIBRARY    ")] + [
        (title, "%s%s    " % (str(n["title"]).upper()[:60], " %s" % n["year"] if n.get("year") else "")) for n in new]


def posters(found):
    """What the Pixoo needs to show their posters."""
    return [{"id": n["id"], "title": n["title"]} for n in found[:POSTERS]]


# ---------------------------------------------------------------- something to watch

def users(base, key):
    """[(id, name)], whoever watched last first."""
    got = [u for u in jellyfin._get(base, key, "/Users") or [] if u.get("Id") and not (u.get("Policy") or {}).get("IsDisabled")]
    got.sort(key=lambda u: str(u.get("LastActivityDate") or ""), reverse=True)
    return [(u["Id"], str(u.get("Name") or "?")) for u in got]


def genres(base, key):
    got = jellyfin._get(base, key, "/Genres?IncludeItemTypes=Movie&SortBy=SortName", wait=SLOW)
    return [str(g["Name"]) for g in got.get("Items") or [] if g.get("Name")]


def unwatched(base, key, user, genre="", most=0, skip=()):
    """PICKS movies this user hasn't finished, none longer than most minutes.
    Ones in skip only if there's nothing else."""
    ask = {"userId": user, "Filters": "IsUnplayed", **({"Genres": genre} if genre else {})}
    fits = lambda item: item.get("Id") and (not most or 0 < minutes(item) <= most)
    found = []
    for few in ({"SortBy": "Random", "Limit": 200}, {}):       # a handful first: everything takes a while
        got = jellyfin._get(base, key, "/Items?%s&%s" % (urlencode({**ask, **few}), MOVIES), wait=SLOW).get("Items") or []
        found = [item for item in got if fits(item)]
        if len(got) < 200 or sum(item["Id"] not in skip for item in found) >= PICKS:
            break
    random.shuffle(found)
    found.sort(key=lambda item: item["Id"] in skip)
    return found[:PICKS]


def thumb(base, key, item_id):
    """(a small poster, its main color), or (b"", None)."""
    from PIL import Image
    try:
        raw = jellyfin._get(base, key, "/Items/%s/Images/Primary?maxWidth=240&quality=85" % item_id, raw=True)
        return raw, jellyfin.colors_of(Image.open(io.BytesIO(raw)))["title"]
    except Exception:
        return b"", None


def turn(picks, at, now):
    """Which pick is up, or None once they've all been around."""
    n = int((now - at) // EACH)
    return n if picks and 0 <= n < len(picks) * ROUNDS else None


def pick_parts(picks, n):
    """One of them, for signpages.turn() to lay out: two spaces end a line."""
    p = picks[n % len(picks)]
    facts = " ".join(x for x in (str(p.get("year") or ""), length(p.get("mins") or 0)) if x)
    return [(p.get("ink") or "white", str(p["title"]).upper()[:60] + "    "), ("white", facts + "    ")]


# ---------------------------------------------------------------- a break

def left_words(mins):
    return "%d MIN LEFT" % mins if mins < 100 else length(mins) + " LEFT"


PAUSE = ["0000000"] * 3 + ["1110111"] * 10 + ["0000000"] * 3


def paused_parts(jf, ink):
    """While a movie's paused. jf["rest"] is when that began, from jellyfin.Rest."""
    import signhome
    if not (jf or {}).get("rest"):
        return []
    art = jf.get("inks") or {}
    top, low = ink("paused.label", art.get("title") or "#b478ff"), ink("paused.left")
    lines = ["INTERMISSION", left_words(jf["left"]) if jf.get("left") else "PAUSED"]
    parts = [(c, words + "    ") for c, words in zip((top, low), lines)]
    return signlink.Picture(parts, signhome.beside(signlink.ink(PAUSE, signlink.rgb_of(top)), lines, (top, low)))

