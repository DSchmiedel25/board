"""
starlink.py — where every Starlink satellite is in the sky over the house.

The Pixoo's `starlink` screen is a polar sky plot: horizon on the rim, zenith
in the middle, north at the top. It loops a few minutes of motion so the
satellites visibly stream across rather than sitting as a static speckle.

Data is CelesTrak's public GP feed (the same orbital elements every tracker
site, satellitemap.space included, starts from). The positions themselves
are computed here with SGP4 — nothing is asked of any tracker at display time.

  pip3 install sgp4 numpy

Why OMM/CSV rather than TLE: the catalogue passed 5-digit NORAD numbers, and
the classic TLE format can't carry the newer ones cleanly. CSV can.

CelesTrak asks that the same data not be pulled more than once every two
hours and blocks addresses that do. Elements are refreshed every 12 hours at
most, failures back off for an hour, and the last good file is always kept —
a dead fetch means slightly older orbits, never a blank screen.

Run standalone to check it:

  python3 starlink.py            # refresh if due, print what's overhead now
"""

import math
import os
import sys
import time

import numpy as np

GP_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=csv"
ISS_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=csv"

GP_FILE = "starlink_gp.csv"
ISS_FILE = "iss_gp.csv"

REFRESH_EVERY = 12 * 3600       # CelesTrak's floor is 2h; no need to go near it
RETRY_AFTER = 3600              # after a failed pull
OLD_AFTER = 5 * 86400           # elements this old drift visibly — say so

DISH_MIN_EL = 25.0              # the dish won't use anything lower than this
PLOT_MIN_EL = 5.0               # below this it's all rim clutter

_last_try = {}                  # filename -> unix seconds of last attempt
_loaded = {"key": None}         # parsed catalogue, reused until files change


# ---------------------------------------------------------------- fetching

def _pull(url, path, get):
    """One download, written atomically so a half-finished file can never be
    parsed. Returns True if the file on disk is now fresh."""
    try:
        r = get(url, timeout=30)
        r.raise_for_status()
        body = r.text
        # CelesTrak answers 200 with a plain sentence when it refuses or has
        # nothing — a header row is the only reliable sign of real data.
        if not body.startswith("OBJECT_NAME"):
            raise ValueError(body.strip()[:80] or "empty response")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(body)
        os.replace(tmp, path)
        return True
    except Exception as e:
        print(f"starlink fetch failed ({e})", file=sys.stderr)
        return False


def refresh(data_dir, get=None, note=None):
    """Download the elements if they're due. Cheap when they aren't — one
    stat per file — so it's safe to call on every board poll.

    Returns "OK", "OLD" (have data, but it's aged) or "OFFLINE" (none yet).
    """
    if get is None:
        import requests
        get = requests.get
    os.makedirs(data_dir, exist_ok=True)
    now = time.time()

    for url, name in ((GP_URL, GP_FILE), (ISS_URL, ISS_FILE)):
        path = os.path.join(data_dir, name)
        age = now - os.path.getmtime(path) if os.path.exists(path) else None
        if age is not None and age < REFRESH_EVERY:
            continue
        if now - _last_try.get(name, 0) < RETRY_AFTER:
            continue
        _last_try[name] = now
        ok = _pull(url, path, get)
        if note and name == GP_FILE:
            note("starlink", ok, "" if ok else "celestrak refused or unreachable")

    return status(data_dir)


def status(data_dir):
    path = os.path.join(data_dir, GP_FILE)
    if not os.path.exists(path):
        return "OFFLINE"
    return "OLD" if time.time() - os.path.getmtime(path) > OLD_AFTER else "OK"


# ---------------------------------------------------------------- parsing

def _satrec(row):
    """Equivalent of sgp4.omm.initialize(), minus the catalogue number.

    That helper passes NORAD_CAT_ID straight to sgp4init, which has no room
    for the 6-digit numbers Starlink is now being issued. Propagation never
    looks at the number, so it's simply left at zero.
    """
    from datetime import datetime
    from sgp4.api import Satrec, WGS72

    ep = datetime.strptime(row["EPOCH"][:26], "%Y-%m-%dT%H:%M:%S.%f")
    epoch = (ep - datetime(1949, 12, 31)).total_seconds() / 86400.0
    rad = math.pi / 180.0
    s = Satrec()
    s.sgp4init(
        WGS72, "i", 0, epoch,
        float(row["BSTAR"]),
        float(row["MEAN_MOTION_DOT"]) / (1036800.0 / math.pi),
        float(row["MEAN_MOTION_DDOT"]) / (2985984000.0 / 2.0 / math.pi),
        float(row["ECCENTRICITY"]),
        float(row["ARG_OF_PERICENTER"]) * rad,
        float(row["INCLINATION"]) * rad,
        float(row["MEAN_ANOMALY"]) * rad,
        float(row["MEAN_MOTION"]) / 720.0 * math.pi,
        float(row["RA_OF_ASC_NODE"]) * rad,
    )
    return s


def _rows(path):
    import csv
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load(data_dir):
    """(SatrecArray, is_iss mask), parsed once and reused until either file
    changes on disk. Parsing ~10k rows takes a few seconds on a Pi 4, which
    is fine twice a day and not fine every time the screen comes round."""
    from sgp4.api import SatrecArray

    paths = [os.path.join(data_dir, n) for n in (GP_FILE, ISS_FILE)]
    key = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in paths)
    if _loaded["key"] == key:
        return _loaded["sats"], _loaded["iss"]

    sats, iss = [], []
    for path, flag in ((paths[0], False), (paths[1], True)):
        for row in _rows(path):
            try:
                sats.append(_satrec(row))
                iss.append(flag)
            except (KeyError, ValueError):
                continue        # one malformed row shouldn't cost the rest

    arr = SatrecArray(sats) if sats else None
    _loaded.update(key=key, sats=arr, iss=np.array(iss, dtype=bool))
    return arr, _loaded["iss"]


# ---------------------------------------------------------------- geometry

R_EARTH = 6378.137              # km, WGS84 equatorial


def _gmst(jd):
    """Greenwich mean sidereal time, radians. Same IAU-82 expression SGP4
    itself uses, so the TEME->Earth-fixed rotation matches the propagator."""
    t = (jd - 2451545.0) / 36525.0
    g = (-6.2e-6 * t ** 3 + 0.093104 * t ** 2
         + (876600.0 * 3600 + 8640184.812866) * t + 67310.54841)
    return (g * math.pi / 43200.0) % (2 * math.pi)


def _sun(jd):
    """Unit vector to the Sun in the inertial frame. The Almanac's
    low-precision formula — good to about a hundredth of a degree, which is
    far finer than a lit/shadowed call needs."""
    n = jd - 2451545.0
    L = math.radians((280.460 + 0.9856474 * n) % 360)
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = L + math.radians(1.915) * math.sin(g) + math.radians(0.020) * math.sin(2 * g)
    eps = math.radians(23.439 - 0.0000004 * n)
    return np.array([math.cos(lam),
                     math.cos(eps) * math.sin(lam),
                     math.sin(eps) * math.sin(lam)])


def _observer(lat, lon, alt_km=0.1):
    """Earth-fixed position of the house and its local east/north/up axes."""
    f = 1 / 298.257223563
    e2 = f * (2 - f)
    p, l = math.radians(lat), math.radians(lon)
    N = R_EARTH / math.sqrt(1 - e2 * math.sin(p) ** 2)
    pos = np.array([(N + alt_km) * math.cos(p) * math.cos(l),
                    (N + alt_km) * math.cos(p) * math.sin(l),
                    (N * (1 - e2) + alt_km) * math.sin(p)])
    east = np.array([-math.sin(l), math.cos(l), 0.0])
    north = np.array([-math.sin(p) * math.cos(l), -math.sin(p) * math.sin(l), math.cos(p)])
    up = np.array([math.cos(p) * math.cos(l), math.cos(p) * math.sin(l), math.sin(p)])
    return pos, east, north, up


def sky(data_dir, lat, lon, start=None, frames=20, step=12):
    """Positions over the house for `frames` instants, `step` seconds apart.

    Returns None with no data, otherwise:
      {"frames": [ {"az", "el", "lit", "iss"} numpy arrays, one dict per
                   instant, already trimmed to things above PLOT_MIN_EL ],
       "up":     count above the horizon at the first instant,
       "dish":   count at or above DISH_MIN_EL — what the dish could use,
       "visible":lit satellites in a dark sky, or 0 in daylight,
       "dark":   whether the sky at the house is dark enough to see them,
       "iss_up": whether the ISS is above the horizon,
       "status": "OK" | "OLD"}
    """
    sats, iss_mask = load(data_dir)
    if sats is None:
        return None

    start = time.time() if start is None else start
    ts = start + np.arange(frames) * step
    jd = ts / 86400.0 + 2440587.5
    jd_i = np.floor(jd)
    err, r, _v = sats.sgp4(jd_i, jd - jd_i)        # r: (nsat, ntime, 3) km, TEME

    obs, east, north, up = _observer(lat, lon)
    out = []
    first = {}
    for k in range(frames):
        g = _gmst(jd[k])
        c, s = math.cos(g), math.sin(g)
        ri = r[:, k, :]
        ok = err[:, k] == 0

        # TEME -> Earth-fixed, ignoring polar motion (metres, not pixels)
        ecef = np.empty_like(ri)
        ecef[:, 0] = c * ri[:, 0] + s * ri[:, 1]
        ecef[:, 1] = -s * ri[:, 0] + c * ri[:, 1]
        ecef[:, 2] = ri[:, 2]

        d = ecef - obs
        e_, n_, u_ = d @ east, d @ north, d @ up
        rng = np.sqrt(e_ * e_ + n_ * n_ + u_ * u_)
        el = np.degrees(np.arcsin(np.clip(u_ / np.maximum(rng, 1e-9), -1, 1)))
        az = np.degrees(np.arctan2(e_, n_)) % 360

        # Cylindrical Earth shadow: lit if on the Sun's side of the planet,
        # or far enough off the Earth-Sun axis to clear it.
        sun = _sun(jd[k])
        along = ri @ sun
        off = np.linalg.norm(ri - np.outer(along, sun), axis=1)
        lit = (along > 0) | (off > R_EARTH)

        if k == 0:
            sun_ecef = np.array([c * sun[0] + s * sun[1], -s * sun[0] + c * sun[1], sun[2]])
            sun_el = math.degrees(math.asin(float(np.clip(sun_ecef @ up, -1, 1))))
            above = ok & (el > 0)
            starlink = above & ~iss_mask
            dark = sun_el < -6          # civil twilight's end: dim stars show
            first = {
                "up": int(starlink.sum()),
                "dish": int((starlink & (el >= DISH_MIN_EL)).sum()),
                "visible": int((starlink & lit & (el >= 10)).sum()) if dark else 0,
                "dark": dark,
                "iss_up": bool((above & iss_mask).any()),
            }

        keep = ok & (el >= PLOT_MIN_EL)
        out.append({"az": az[keep], "el": el[keep],
                    "lit": lit[keep], "iss": iss_mask[keep]})

    return {"frames": out, "status": status(data_dir), **first}


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from config import DATA_DIR, LAT, LON
    print("elements:", refresh(DATA_DIR))
    t = time.time()
    got = sky(DATA_DIR, LAT, LON, frames=1)
    if not got:
        sys.exit("no elements on disk yet")
    print(f"computed in {time.time() - t:.1f}s")
    print(f"above horizon: {got['up']}   dish range (>={DISH_MIN_EL:.0f}°): {got['dish']}")
    print(f"sky dark: {got['dark']}   visible now: {got['visible']}   ISS up: {got['iss_up']}")
