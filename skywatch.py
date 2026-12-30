"""
skywatch.py — what's worth going outside to look at tonight.

The space station going over, the big meteor showers, the northern lights and
eclipses of the moon, and only when the sky should be clear. Where things are is
worked out here from the date and place. The station's orbit comes from CelesTrak
once a day, the aurora outlook from NOAA, and clouds from the forecast the sign
already has.
"""

import csv
import datetime as dt
import io
import math
import os
import sys
import threading
import time

import safefile
import signhome
import signlink
from config import LAT, LON

ORBIT_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=CSV"
KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"
FILE = "sky.json"
ORBIT_EVERY, KP_EVERY, AGAIN = 24 * 3600, 3 * 3600, 1800
ORBIT_OLD = 5 * 86400                 # an orbit older than this is a guess
CLEAR = 45                            # % cloud, at most
HEADS_UP = 12 * 60                    # seconds before the station comes over
HIGH = 35                             # degrees up it has to get, to clear the trees
EVENING = 16                          # 4 PM: "tonight" means something
EARTH, FLAT = 6378.137, 1 / 298.257223563
rad, deg = math.radians, math.degrees

# name, the sun's place along its path at the peak (degrees, J2000), and when to look
SHOWERS = [("QUADRANTIDS", 283.15, "BEFORE DAWN"), ("LYRIDS", 32.32, "AFTER MIDNIGHT"), ("ETA AQUARIIDS", 45.5, "BEFORE DAWN"),
           ("PERSEIDS", 140.0, "AFTER MIDNIGHT"), ("ORIONIDS", 208.0, "AFTER MIDNIGHT"), ("LEONIDS", 235.27, "AFTER MIDNIGHT"),
           ("GEMINIDS", 262.2, "ALL NIGHT"), ("URSIDS", 270.7, "BEFORE DAWN")]
MOONLIT = .9                          # more of the moon than this drowns them out
ECLIPSES = [       # of the moon: when the shadow touches it and leaves, and whether it's total
    (1831261433, 1831264929, False),       # 2028-01-12 04:13 UTC
    (1846516100, 1846524657, False),       # 2028-07-06 18:19 UTC
    (1861888030, 1861900599, True),       # 2028-12-31 16:51 UTC
    (1877131922, 1877145131, True),       # 2029-06-26 03:22 UTC
    (1892494495, 1892507334, True),       # 2029-12-20 22:41 UTC
    (1907774440, 1907783150, False),       # 2030-06-15 18:33 UTC
    (1966512453, 1966525167, True),       # 2032-04-25 15:13 UTC
    (1981733045, 1981744840, True),       # 2032-10-18 19:02 UTC
    (1997112280, 1997125222, True),       # 2033-04-14 19:12 UTC
    (2012375612, 2012387793, True),       # 2033-10-08 10:55 UTC
    (2043023450, 2043025309, False),       # 2034-09-28 02:46 UTC
    (2071096302, 2071101010, False),       # 2035-08-19 01:10 UTC
    (2086374627, 2086386781, True),       # 2036-02-11 22:11 UTC
    (2101683307, 2101697228, True),       # 2036-08-07 02:51 UTC
    (2117017273, 2117029158, True),       # 2037-01-31 14:00 UTC
    (2132274711, 2132286304, False),       # 2037-07-27 04:08 UTC
    (2190993781, 2191004581, False),       # 2039-06-06 18:53 UTC
    (2206278699, 2206291107, False),       # 2039-11-30 16:55 UTC
    (2221639157, 2221651838, True),       # 2040-05-26 11:44 UTC
    (2236871560, 2236884827, True),       # 2040-11-18 19:03 UTC
]


# ---------------------------------------------------------------- where things are

def _days(ts):
    return ts / 86400 - 10957.5       # since noon, Jan 1 2000


def sun_along(ts):
    """The sun's place along its path, in degrees, for that date."""
    d = _days(ts)
    g = rad(357.529 + .98560028 * d)
    return (280.459 + .98564736 * d + 1.915 * math.sin(g) + .020 * math.sin(2 * g)) % 360


def _sun(ts):
    """Which way the sun is from the middle of the Earth."""
    along, tilt = rad(sun_along(ts)), rad(23.439 - .00000036 * _days(ts))
    return math.cos(along), math.cos(tilt) * math.sin(along), math.sin(tilt) * math.sin(along)


def _spin(ts):
    """How far round the Earth has turned."""
    return rad((280.46061837 + 360.98564736629 * _days(ts)) % 360)


def _here(ts, lat, lon):
    """(where we are, which way is up, east and north)."""
    a, p = _spin(ts) + rad(lon), rad(lat)
    e2 = FLAT * (2 - FLAT)
    n = EARTH / math.sqrt(1 - e2 * math.sin(p) ** 2)
    return ((n * math.cos(p) * math.cos(a), n * math.cos(p) * math.sin(a), n * (1 - e2) * math.sin(p)),
            (math.cos(p) * math.cos(a), math.cos(p) * math.sin(a), math.sin(p)),
            (-math.sin(a), math.cos(a), 0),
            (-math.sin(p) * math.cos(a), -math.sin(p) * math.sin(a), math.cos(p)))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def sun_height(ts, lat=LAT, lon=LON):
    return deg(math.asin(_dot(_sun(ts), _here(ts, lat, lon)[1])))


def moon_lit(ts):
    """How much of the moon's face is lit, 0 to 1. Close enough to know if it's bright."""
    d = _days(ts)
    m = rad(134.963 + 13.064993 * d)
    far = 218.316 + 13.176396 * d + 6.289 * math.sin(m) - sun_along(ts)
    return (1 - math.cos(rad(far))) / 2


# ---------------------------------------------------------------- the space station

def orbit(text):
    """The numbers needed from CelesTrak's CSV, or None."""
    row = next(csv.DictReader(io.StringIO(text)), None) or {}
    try:
        at = dt.datetime.fromisoformat(row["EPOCH"].rstrip("Z")).replace(tzinfo=dt.timezone.utc).timestamp()
        return {"at": at, **{k: float(row[name]) for k, name in (
            ("turns", "MEAN_MOTION"), ("oval", "ECCENTRICITY"), ("lean", "INCLINATION"), ("node", "RA_OF_ASC_NODE"),
            ("low", "ARG_OF_PERICENTER"), ("along", "MEAN_ANOMALY"), ("faster", "MEAN_MOTION_DOT"))}}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def station(o, ts):
    """Where it is, in km from the middle of the Earth: a slowly turning oval,
    good to a few seconds for a few days."""
    J2, MU = 1.08262998e-3, 398600.8
    t, i, e = ts - o["at"], rad(o["lean"]), o["oval"]
    n0 = o["turns"] * 2 * math.pi / 86400
    wide = 1.5 * J2 * EARTH ** 2 * (3 * math.cos(i) ** 2 - 1) / 2 / (1 - e * e) ** 1.5
    a = (MU / n0 ** 2) ** (1 / 3)
    n = n0 / (1 + wide / a ** 2)      # the published speed has the bulge's push in it
    a = (MU / n ** 2) ** (1 / 3)
    push = 1.5 * J2 * (EARTH / (a * (1 - e * e))) ** 2 * n
    node = rad(o["node"]) - push * math.cos(i) * t
    low = rad(o["low"]) + push * (2 - 2.5 * math.sin(i) ** 2) * t
    m = rad(o["along"]) + n0 * t + o["faster"] * 2 * math.pi * (t / 86400) ** 2
    E = m
    for _ in range(6):
        E = m + e * math.sin(E)
    v = 2 * math.atan2(math.sqrt(1 + e) * math.sin(E / 2), math.sqrt(1 - e) * math.cos(E / 2))
    r, u = a * (1 - e * math.cos(E)), low + v
    # The bulge also makes it bob, twice a turn.
    r += J2 * EARTH ** 2 / (4 * a) * math.sin(i) ** 2 * math.cos(2 * u)
    x, y = r * math.cos(u), r * math.sin(u)
    return (x * math.cos(node) - y * math.cos(i) * math.sin(node),
            x * math.sin(node) + y * math.cos(i) * math.cos(node), y * math.sin(i))


def _seen(o, ts, lat, lon):
    """(degrees up, compass degrees, whether the sun is on it)."""
    at, (us, up, east, north) = station(o, ts), _here(ts, lat, lon)
    away = [a - b for a, b in zip(at, us)]
    far, sun = math.sqrt(_dot(away, away)), _sun(ts)
    side = _dot(at, sun)
    lit = side > 0 or math.sqrt(max(0, _dot(at, at) - side ** 2)) > EARTH
    return deg(math.asin(_dot(away, up) / far)), deg(math.atan2(_dot(away, east), _dot(away, north))) % 360, lit


COMPASS = ("NORTH", "NORTHEAST", "EAST", "SOUTHEAST", "SOUTH", "SOUTHWEST", "WEST", "NORTHWEST")


def compass(d):
    return COMPASS[round(d / 45) % 8]


def next_pass(o, ts, within, lat=LAT, lon=LON):
    """The next one bright enough and high enough to be worth it, or None:
    {"start", "end", "high", "from", "to"}. One that's under way counts."""
    step, run = 10, []
    for i in range(-36, int(within / step) + 60):
        t = ts + i * step
        up, way, lit = _seen(o, t, lat, lon)
        if up >= 10 and lit and sun_height(t, lat, lon) < -5:
            run.append((t, up, way))
            continue
        if run:
            if max(r[1] for r in run) >= HIGH and run[-1][0] >= ts and run[0][0] <= ts + within:
                return {"start": run[0][0], "end": run[-1][0], "high": round(max(r[1] for r in run)),
                        "from": compass(run[0][2]), "to": compass(run[-1][2])}
            run = []
    return None


# ---------------------------------------------------------------- the rest of the sky

def tonight(now):
    """The moment 2 AM comes, for the night that's starting or going on."""
    day = now.date() + dt.timedelta(days=now.hour >= 12)
    return dt.datetime.combine(day, dt.time(2)).astimezone(now.tzinfo)


def shower(now):
    """(name, when to look) if one peaks tonight."""
    two = tonight(now).timestamp()
    if moon_lit(two) > MOONLIT:
        return None
    for name, peak, when in SHOWERS:
        off = (sun_along(two) - .0139 * (_days(two) / 365.25) - peak + 180) % 360 - 180     # since J2000 the scale has slid a little
        if abs(off) <= .493:          # half a day's worth
            return name, when
    return None


def outlook(doc):
    """[(when, Kp)] from NOAA's three-day forecast, which used to be rows and is now records."""
    out = []
    if doc and isinstance(doc[0], list):
        doc = [dict(zip(doc[0], row)) for row in doc[1:]]
    for r in doc or []:
        try:
            at = dt.datetime.fromisoformat(str(r["time_tag"]).rstrip("Z").replace(" ", "T"))
            out.append((at.replace(tzinfo=dt.timezone.utc).timestamp(), float(r["kp"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def needed_kp(lat=LAT, lon=LON):
    """How strong it has to be to show low in the north from here."""
    pole, away = rad(80.7), rad(lon + 72.7)
    north = deg(math.asin(math.sin(rad(lat)) * math.sin(pole) + math.cos(rad(lat)) * math.cos(pole) * math.cos(away)))
    return (66.5 - 2 - north) / 2.05


def aurora(kp, now, lat=LAT, lon=LON):
    """The strongest it should get tonight in the dark, if that's strong enough."""
    two = tonight(now).timestamp()
    most = max((k for t, k in kp or [] if two - 8 * 3600 <= t <= two + 3 * 3600
                and t + 3 * 3600 > now.timestamp()), default=0)
    return most if most >= needed_kp(lat, lon) else None


def eclipse(now, lat=LAT, lon=LON):
    """(when to look, whether it's total) for one tonight with the moon up. The
    moon is across from the sun then, so it's up when the sun is down."""
    two = tonight(now).timestamp()
    for start, end, total in ECLIPSES:
        if end < now.timestamp() or abs((start + end) / 2 - two) > 9 * 3600:
            continue
        up = [t for t in range(int(start), int(end), 300) if sun_height(t, lat, lon) < -3]
        if len(up) >= 6:
            return up[0], total
    return None


def clear(forecast, start, end):
    """Whether the forecast has mostly open sky between two times. None if it doesn't say."""
    d = (forecast or {}).get("hourly") or {}
    got = []
    for t, c in zip(d.get("time") or [], d.get("cloud_cover") or []):
        at = dt.datetime.fromisoformat(t).astimezone().timestamp()
        if c is not None and start - 3600 < at < end + 3600:
            got.append(c)
    return sum(got) / len(got) <= CLEAR if got else None


def look_up(sky, forecast, now):
    """The one thing most worth looking up for, or None. {"kind", "at", ...}"""
    sky, ts = sky or {}, now.timestamp()
    o = sky.get("orbit")
    if o and abs(ts - o["at"]) < ORBIT_OLD:
        p = next_pass(o, ts, HEADS_UP)
        if p and clear(forecast, p["start"], p["end"]):
            return {"kind": "iss", "at": p["start"], **p}
    if now.hour < EVENING and now.hour >= 6:
        return None
    two = tonight(now).timestamp()
    e = eclipse(now)
    if e and clear(forecast, e[0], e[0] + 5400):
        return {"kind": "eclipse", "at": e[0], "total": e[1]}
    k = aurora(sky.get("kp"), now)
    if k and clear(forecast, max(ts, two - 5 * 3600), two + 7200):
        return {"kind": "aurora", "at": two, "kp": k}
    m = shower(now)
    if m and clear(forecast, max(ts, two - 3 * 3600), two + 3 * 3600):
        return {"kind": "meteors", "at": two, "name": m[0], "when": m[1]}
    return None


# ---------------------------------------------------------------- on the sign

ICONS = {"iss": ["0000000"] * 4 + ["1010101", "1010101", "1111111", "1111111", "1010101", "1010101"] + ["0000000"] * 6,
         "meteors": ["0000000"] * 3 + ["0000001", "0000010", "0000100", "0011000", "0111000", "1111100", "0111000", "0101000"] + ["0000000"] * 5,
         "aurora": ["0000000"] * 3 + ["0100100", "1101101", "1001001", "1011011", "0010010", "0110110", "0100100", "1101101"] + ["0000000"] * 5,
         "eclipse": ["0000000"] * 4 + ["0011100", "0111110", "1111111", "1111111", "1111111", "0111110", "0011100"] + ["0000000"] * 5}


def lines(got):
    """(top, bottom) in words."""
    clock = dt.datetime.fromtimestamp(got["at"]).strftime("%-I:%M %p")
    return {"iss": lambda: ("ISS AT " + clock, "LOOK " + got["from"]),
            "meteors": lambda: ("METEOR SHOWER", got["when"]),
            "aurora": lambda: ("AURORA LIKELY" if got["kp"] >= needed_kp() + 1.5 else "AURORA MAYBE", "LOOK NORTH"),
            "eclipse": lambda: ("LUNAR ECLIPSE", "AT " + clock)}[got["kind"]]()


def parts(got, ink):
    if not got:
        return []
    top, low = lines(got)
    usual = {"iss": "#50e6ff", "meteors": "yellow", "aurora": "green", "eclipse": "#ff6e00"}[got["kind"]]
    colors = ink("sky.label", usual), ink("sky.text")
    icon = signlink.ink(ICONS[got["kind"]], signlink.rgb_of(colors[0]))
    words = [(colors[0], top + "    "), (colors[1], low + "    ")]
    if (max(len(top), len(low)) * 6 - 1) + 11 > signlink.WIDTH:
        icon = None
    return signlink.Picture(words, signhome.beside(icon, (top, low), colors))


EXAMPLE = {"kind": "iss", "from": "NORTHWEST", "to": "SOUTHEAST", "high": 62}


# ---------------------------------------------------------------- keeping up

class Watch:
    """sky.json: the station's orbit and the aurora outlook, looked up from a
    thread of its own. A problem with one doesn't cost the other."""

    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, FILE)
        try:
            saved = safefile.read(self.path)
            self.data = saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            self.data = {}
        self.tried, self.job, self.had = {}, None, (None, None)

    def due(self, now):
        old = lambda key, every: not 0 <= now - (self.data.get(key + "_at") or 0) < every
        again = lambda key: key not in self.tried or time.monotonic() - self.tried[key] >= AGAIN
        return [k for k, every in (("orbit", ORBIT_EVERY), ("kp", KP_EVERY)) if old(k, every) and again(k)]

    def look(self, now):
        want = self.due(now)
        if want and not (self.job and self.job.is_alive()):
            for k in want:
                self.tried[k] = time.monotonic()
            self.job = threading.Thread(target=self.refresh, args=(want, now), daemon=True)
            self.job.start()

    def refresh(self, want, now):
        import requests
        new = {}
        for key, url, read in (("orbit", ORBIT_URL, lambda r: orbit(r.text)), ("kp", KP_URL, lambda r: outlook(r.json()))):
            if key not in want:
                continue
            try:
                r = requests.get(url, timeout=15)
                r.raise_for_status()
                got = read(r)
                if got:
                    new.update({key: got, key + "_at": now})
                else:
                    print("sky: nothing usable from %s" % url, file=sys.stderr)
            except Exception as e:        # it's in the background: say and go on
                print("sky: %r" % e, file=sys.stderr)
        if new:
            self.data = {**self.data, **new}
            try:
                safefile.write(self.path, self.data)
            except OSError as e:
                print("sky: %s" % e, file=sys.stderr)

    def up(self, forecast, now):
        """look_up(), worked out once a minute."""
        key = int(now.timestamp() // 60)
        if self.had[0] != key:
            self.had = key, look_up(self.data, forecast, now)
        got = self.had[1]
        return got if not got or now.timestamp() <= got.get("end", got["at"] + 9 * 3600) else None
