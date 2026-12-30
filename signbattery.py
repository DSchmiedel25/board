"""
signbattery.py — the backup battery and Starlink, from GridWatch on its own Pi.
Only worth saying when the battery is getting low and nothing is charging it,
or when Starlink has dropped.

GridWatch only reads the battery, and this only reads GridWatch.
"""

import sys
import threading
import time

import signhome
import signlink
from config import GRIDWATCH_TOKEN, GRIDWATCH_URL

EVERY, OLD = 60, 300                  # seconds
LOW, VERY = 20, 10                    # percent
CHARGING = 3                          # watts coming in, over what's going out
EXAMPLE = {"low": 18, "hours": 3.4, "starlink": False}
CELL = """
...####...
.########.
.#......#.
.#......#.
.#......#.
.#......#.
.#......#.
.#......#.
.#......#.
.#......#.
.#.####.#.
.#.####.#.
.#......#.
.########.""".strip("\n").split("\n")


def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def trouble(doc):
    """{"low": percent or None, "hours", "starlink": True if it's down}, or None if all's well.
    Something it doesn't know is never trouble, and neither is a simulation."""
    if not isinstance(doc, dict) or doc.get("simulated"):
        return None
    soc, net, hours = number(doc.get("soc")), number(doc.get("net_w")), number(doc.get("hours"))
    low = round(soc) if soc is not None and soc <= LOW and not (net is not None and net >= CHARGING) else None
    down = doc.get("starlink") is False
    if low is None and not down:
        return None
    return {"low": low, "hours": hours if low is not None and doc.get("hours_to") == "empty" else None, "starlink": down}


def news(found):
    """What makes it news again: getting very low, or Starlink joining in."""
    return found and (found["low"] is not None and (1 if found["low"] <= VERY else 0), found["starlink"])


def left(hours):
    if hours is None:
        return ""
    return "%d HRS LEFT" % round(hours) if hours >= 1.5 else "1 HR LEFT" if hours >= .75 else "%d MIN LEFT" % max(5, round(hours * 12) * 5)


def lines(found):
    """The two lines, for the sign."""
    if found["low"] is None:
        return "STARLINK", "IS DOWN"
    return "BATTERY %d%%" % found["low"], "NO STARLINK" if found["starlink"] else left(found["hours"]) or "CHARGE IT"


def parts(found, ink):
    if not found:
        return []
    top, low = lines(found)
    color = ink("battery.text", "red" if found["low"] is not None and found["low"] <= VERY else "orange")
    icon = [] if found["low"] is None else signlink.ink(
        ["0" * 10] + [r.replace(".", "0").replace("#", "1") for r in CELL] + ["0" * 10], signlink.rgb_of(color))
    return signlink.Picture([(color, top + "    "), ("white", low + "    ")], signhome.beside(icon, (top, low), (color, "white")))


def scenes(found):
    """What the Pixoo needs to draw it, a picture for each trouble."""
    out = []
    if found["low"] is not None:
        out.append({"scene": "battery", "pct": found["low"], "low": left(found["hours"]).lower().replace("hrs", "hours").replace("hr ", "hour ") or "Charge it"})
    if found["starlink"]:
        out.append({"scene": "starlink"})
    return out


class Battery:
    """Asks in the background: GridWatch goes camping, and the clock can't wait for it."""

    def __init__(self, url=GRIDWATCH_URL, token=GRIDWATCH_TOKEN):
        self.url, self.token = str(url or "").rstrip("/"), token
        self.doc, self.at, self.tried, self.job, self.downs = None, 0, None, None, 0

    def refresh(self, ts):
        import requests
        try:
            r = requests.get(self.url + "/api/led", timeout=6, headers={"Authorization": "Bearer %s" % self.token})
            r.raise_for_status()
            doc = r.json()
            if not isinstance(doc, dict):
                raise ValueError("not what it usually says")
        except (requests.RequestException, ValueError) as e:
            print("gridwatch: %s" % type(e).__name__, file=sys.stderr)
            return
        self.downs = self.downs + 1 if doc.get("starlink") is False else 0
        if self.downs == 1:                       # one bad look could be a blip
            doc = {**doc, "starlink": None}
        self.doc, self.at = doc, ts

    def now(self, ts):
        """What's wrong, or None. It doesn't wait for an answer."""
        if not self.url:
            return None
        clock = time.monotonic()
        if (self.tried is None or clock - self.tried >= EVERY) and not (self.job and self.job.is_alive()):
            self.tried = clock
            self.job = threading.Thread(target=self.refresh, args=(ts,), daemon=True)
            self.job.start()
        return trouble(self.doc) if 0 <= ts - self.at < OLD else None
