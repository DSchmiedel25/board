#!/usr/bin/env python3
"""
board.py — the Divoom Pixoo-64: gathers what it shows, and decides when.

The screens are drawn in pixoomodern.py. The LED sign leads when it's there to
(see together.py); otherwise the screens take turns, with more for the dirt
tracks on Friday and Saturday evenings.

  python3 board.py --preview out/    # render PNGs, no device needed
  python3 board.py --once            # push one frame (good for cron)
  python3 board.py --loop            # run forever (good for systemd)
"""

import argparse
import base64
import datetime as dt
import io
import math
import json
import os
import sys
import time
import traceback

import requests
from PIL import Image

import backon
import guestphotos
import jellyfin
import needed
import pixoohome
import pixoomodern
import pixooscenes
import shownow
import sundown
import together

from pixoo_client import PixooError
from config import (
    PIXOO_IP, LAT, LON, DIRTCHECK_BASE, DATA_DIR,
    PIHOLE_HOST, PIHOLE_PASSWORD, PIHOLE_TOKEN, PIHOLE2_HOST, PIHOLE2_PASSWORD, BR_STATS_URL,
    SYS_MOUNTS, SYS_WAN_HOST, SYS_TAILSCALE, SYS_NET_EVERY,
    JELLYFIN_URL, JELLYFIN_KEY, JELLYFIN_USER,
    MORNING, RACE_DAYS, RACE_WINDOW,
)

# Radar frames for the wall display. Free, no key, attribution required.
RADAR_URL = "https://api.rainviewer.com/public/weather-maps.json"
RADAR_FRAMES = 10          # about the last 50 minutes at 5-minute steps

WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast"
    f"?latitude={LAT}&longitude={LON}"
    "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,wind_direction_10m"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
    "&forecast_days=4"
)

DEMO_DIRT = {
    "state": "racing",
    "track": "ALBANY-SARATOGA",
    "town": "MALTA NY",
    "countdown": "2:48",
    "label": "HOT LAPS",
    "rows": [
        {"code": "AS",  "when": "NOW", "state": "racing", "prob": 5,
         "name": "Kids giveaway / weekly", "date": "2026-08-21"},
        {"code": "LV",  "when": "NOW", "state": "watch",  "prob": 45,
         "name": "Weekly + LaRochelle Memorial", "date": "2026-08-21"},
        {"code": "FON", "when": "NOW", "state": "rained", "prob": 85,
         "name": "Benjamin Moore Championship", "date": "2026-08-21"},
    ],
}

DEMO_WX = {
    "temp": 68, "feels": 66, "high": 84, "low": 61,
    "code": 1, "wind": 7, "rain": 20,
    "days": [("SAT", 84, 61, 80, 63), ("SUN", 79, 58, 20, 2), ("MON", 71, 55, 5, 0)],
    "services": {"rows": [{"name": "BATHROOMREPORT", "up": False, "uptime": 87.1},
                          {"name": "JELLYFIN", "up": True, "uptime": 99.9},
                          {"name": "PI-HOLE", "up": True, "uptime": 100.0},
                          {"name": "INTERNET", "up": True, "uptime": 99.9}],
                 "total": 4, "up": 3, "down": ["BATHROOMREPORT"], "ok": False},
    "pihole": {"total": 41870, "blocked": 8925, "pct": 21.3, "clients": 24, "enabled": True,
               "history": [(int(180 + 150 * math.sin(i / 23 - 2) + i * 37 % 60), int(40 + 32 * math.sin(i / 23 - 2) + i * 13 % 22))
                           for i in range(144)]},
    "bathroom": {"day": "2026-12-26", "people": 72, "avg": 61.0, "pct": 18,
                 "spark": [30, 78, 54, 58, 59, 56, 72, 72], "taps": 22, "record": False, "best": 78,
                 "sc_day": "2026-12-25", "clicks": 45, "shown": 41137},
    "nascar": {"live": False, "venue": "RICHMOND",
        "podium": {"venue": "IOWA", "top": [("1","GIBBS"),("2","BELL"),("3","BLANEY")]},
        "rows": [
        {"label": "CUP", "when": "SAT 10:00", "net": "USA", "live": False},
        {"label": "XFN", "when": "SAT 7:30", "net": "CW", "live": False},
        {"label": "TRK", "when": "FRI 9:00", "net": "FS1", "live": False}]},
}


DEMO_JF = {
    "playing": True, "title": "The Bear", "sub": "S3E5", "user": "Dave",
    "paused": False, "pct": 42, "art_id": None, "transcoding": False,
    "streams": 1, "watchers": 1,
    "movies": 812, "episodes": 6104, "series": 137,
}


# ---------------------------------------------------------------- screens

WEATHER_STEP = 0.08      # target 12.5 fps; one motion unit per frame
PIXOO_RETRY = 15         # seconds before trying a Pixoo that didn't answer
MARQUEE_STEP = 0.22      # seconds between frames while a title slides
MARQUEE_PX = 2           # pixels per frame
MARQUEE_MAX = 34         # seconds; cap so one long title can't own the board
ORDER_STEP = 1           # animation frames per vertical pixel


def is_dark():
    return sundown.is_dark(dt.datetime.now().astimezone())


def sky_name(code):
    """Open-Meteo weather code -> which sky. A clear one after sundown is night.
    The rest keep their names, and whoever draws them asks is_dark() too."""
    if code in (95, 96, 99):
        return "storms"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if 51 <= code <= 67 or code in (80, 81, 82):
        return "rain"
    if code in (2, 3, 45, 48):
        return "cloudy"
    return "night" if is_dark() else "clear"


PHOTO_DIR = "photos"
_photo_at = [0]


def photo_list(whose=None):
    """Uploaded photos, from whoever is switched on, already sized to 64x64 by the control panel.

    .gif entries are animated — screen_photo() returns a list of frames for
    those instead of a single Image, and push() forwards a list straight to
    push_frames() rather than push_image().
    """
    whose = settings()["photos"] if whose is None else whose
    try:
        d = os.path.join(DATA_DIR, PHOTO_DIR)
        own = [] if "mine" not in whose else sorted(f for f in os.listdir(d)
                     if f.endswith(".png") or f.endswith(".gif"))
    except OSError:
        own = []
    # Guests' are whole paths, since they live elsewhere.
    return own + (guestphotos.paths() if "guests" in whose else [])


_met = [None]                             # guests' photos that have had a turn
_just = [None]                            # one that was let in ahead of its turn


def _next_photo(shots):
    """The next in line, unless a guest just sent one. That goes first."""
    theirs = {os.path.basename(s): s for s in shots if os.path.isabs(s)}
    there = {os.path.basename(p) for p in guestphotos.paths()} | set(theirs)      # switched off or not
    if _met[0] is None:                   # starting up, so none is news
        _met[0] = set(there)
    new = sorted(set(theirs) - _met[0])
    _met[0] = _met[0] & there | set(new[:1])
    if new:
        _photo_at[0] -= 1                 # the line picks up where it was
        _just[0] = theirs[new[0]]
        return _just[0]
    if shots[_photo_at[0] % len(shots)] == _just[0]:       # its place in line came right after
        _photo_at[0] += 1
    _just[0] = None
    return shots[_photo_at[0] % len(shots)]


def screen_photo(dirt, bath, wx, cal, phase=0):
    """One uploaded photo, full bleed — or one animated loop's frames.

    The control panel does the resizing (and, for animated uploads, the
    frame extraction) on upload, so this is a file read rather than image
    work inside the display loop. Advances one photo each time the screen
    comes round.
    """
    shots = photo_list()
    if not shots:
        return pixoomodern.empty("No photos", "Add some", "purple")
    return open_photo(_next_photo(shots))


def open_photo(pick):
    """A photo by its name, or its whole path. (frames, speed) if it moves."""
    img = Image.new("RGB", (64, 64))
    try:
        if pick.endswith(".gif"):
            src = Image.open(os.path.join(DATA_DIR, PHOTO_DIR, pick))
            # Read the encoded per-frame duration rather than assuming the
            # 8fps this session's generator used — anything that ever lands
            # in this folder some other way still plays at its own speed
            # instead of silently wrong.
            speed_ms = max(20, src.info.get("duration", 125))
            frames = []
            try:
                while True:
                    frames.append(src.convert("RGB").copy())
                    src.seek(src.tell() + 1)
            except EOFError:
                pass
            return (frames, speed_ms) if frames else img   # empty/unreadable gif falls through
        with Image.open(os.path.join(DATA_DIR, PHOTO_DIR, pick)) as src:
            if getattr(src, "n_frames", 1) > 1:       # a guest's clip. Frames that didn't change are stored once
                step, frames = 1000 // guestphotos.FPS, []
                for i in range(src.n_frames):
                    src.seek(i)
                    frames += [src.convert("RGB")] * max(1, round(src.info.get("duration", step) / step))
                return frames[:guestphotos.MOST_FRAMES], step
            img.paste(src.convert("RGB"), (0, 0))
    except Exception:
        return pixoomodern.empty("Photo", "won't open", "purple")
    return img


def race_date(rows):
    """The date the board is talking about — the soonest race among the
    tracks, not today, so a Thursday still says FRI AUG 21."""
    dates = sorted(r["date"] for r in rows if r.get("date"))
    if not dates:
        return ""
    y, m, d = (int(x) for x in dates[0].split("-"))
    return dt.date(y, m, d).strftime("%a %b %-d").upper()


_race_at = [0]            # advances once per Race field visit


def race_candidates(nc):
    """Prefer live races; otherwise cycle available grids and results."""
    fields = [f for f in nc.get("race_fields") or [] if f.get("rows")]
    if fields:
        live = [f for f in fields if f.get("state") == "in"]
        return live or fields
    fld = nc.get("field") or {}
    pod = nc.get("podium") or {}
    rows = fld.get("rows") or [list(row) + [""] for row in pod.get("top", [])]
    return [{**(fld if fld.get("rows") else pod), "series": "CUP", "rows": rows}] if rows else []


def race_order(nc):
    """Selected series, with compatibility for older Cup-only data."""
    fields = race_candidates(nc)
    if not fields:
        return [], {}
    field = fields[_race_at[0] % len(fields)]
    return field["rows"], field


def order_span(rows):
    return pixoomodern.field_span(rows)


def tracks_live(dirt):
    """Whether something is on at the dirt tracks."""
    return dirt.get("status") == "OK" and dirt.get("state") not in ("standby", "unknown")


def _drawn(name):
    """A screen from pixoomodern.py, called the way every screen is. On or near
    a holiday it's dressed for it. Without a phase it stands still, but for the
    lights, which twinkle by themselves."""
    def screen(dirt, bath, wx, cal, phase=None):
        festive = None if name in ("holiday", "power") else pixoohome.theme(DATA_DIR, dt.datetime.now())
        pixoomodern.THEME = festive
        try:
            img = pixoomodern.SCREENS[name](sys.modules[__name__], dirt, bath, wx, phase or 0)
        finally:
            pixoomodern.THEME = None
        if not festive or isinstance(img, tuple):
            return img
        if phase is not None:
            return pixoomodern.lights(img, festive, int(time.time() * 1.4) % 2)
        return [pixoomodern.lights(img.copy(), festive, f) for f in (0, 1)], 700
    return screen


def still(img):
    """One picture, from a screen that may be several."""
    return img[0][0] if isinstance(img, tuple) else img


SCREENS = {**{name: _drawn(name) for name in pixoomodern.SCREENS}, "photo": screen_photo}


# ---------------------------------------------------------------- rotation

def is_race_night(now=None):
    now = now or dt.datetime.now()
    return now.weekday() in RACE_DAYS and RACE_WINDOW[0] <= now.hour < RACE_WINDOW[1]


def poll_secs(now=None):
    """How often to re-fetch. A rainout called at 5:55 shouldn't wait five
    minutes to reach the wall, so race nights poll hard."""
    return 60 if is_race_night(now) else 300


SCREENS_FILE = "screens.json"


def settings():
    """Everything the control panel can change, read fresh each rotation.

    Any failure returns defaults rather than raising. A settings file should
    never be able to stop the board — that is the whole reason the panel runs
    as a separate process in the first place.
    """
    d = {"screens": set(SCREENS) - together.STARTS_OFF, "pin": None, "brightness": "auto",
         "dwell": {}, "race_scroll_speed": 5, "command": None, "command_id": 0, "order": None,
         "weather_look": "both", "always": [], "photos": {k for k, _ in together.WHOSE}}
    try:
        with open(os.path.join(DATA_DIR, SCREENS_FILE)) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return d
    if not isinstance(saved, dict):
        return d

    # A screen is on unless it was explicitly switched off, or starts that way. Building the set
    # from only the keys present meant any screen added after the last save
    # was invisible until the panel got saved again — which is how the photo
    # screen never appeared.
    scr = saved.get("screens")
    if isinstance(scr, dict):
        back = backon.saved(saved.get("back"), SCREENS)
        off = {k for k, v in {**dict.fromkeys(together.STARTS_OFF, False), **scr}.items() if not backon.is_on(v, back.get(k), time.time())}
        keep = set(SCREENS) - off
        if keep:
            d["screens"] = keep
    d["photos"] = {k for k, on in together.whose(saved, time.time()).items() if on}
    if saved.get("pin") in SCREENS:
        d["pin"] = saved["pin"]
    b = saved.get("brightness", "auto")
    if b == "auto" or (isinstance(b, (int, float)) and 0 <= b <= 100):
        d["brightness"] = b
    d["dwell"] = {k: v for k, v in together.times(saved).items() if DWELL_MIN <= v <= DWELL_MAX}

    speed = saved.get("race_scroll_speed", 5)
    if isinstance(speed, int) and not isinstance(speed, bool):
        d["race_scroll_speed"] = max(2, min(12, speed))
    d["always"] = needed.saved(saved.get("always"), needed.SCREENS)
    if saved.get("weather_look") in ("modern", "typed"):
        d["weather_look"] = saved["weather_look"]
    if isinstance(saved.get("order"), list):
        d["order"] = [k for k in saved["order"] if k in SCREENS]
    d["command"] = saved.get("command")
    d["command_id"] = saved.get("command_id") or 0
    return d


DWELL_MIN, DWELL_MAX = 4, 90


def rotation(now=None, dwell=None, order=None):
    """(screen, seconds) pairs. Race nights hand most of the time to the
    tracks; mornings lead with the sky; otherwise it spreads evenly.

    `dwell` overrides individual screens from the control panel. Anything not
    overridden keeps the time-of-day default, so setting one slider doesn't
    flatten the rest.
    """
    now = now or dt.datetime.now()
    if is_race_night(now):
        plan = [("flag", 30), ("weather", 10), ("nascar", 8), ("podium", 10), ("photo", 8), ("services", 7), ("jellyfin", 16)]
    elif MORNING[0] <= now.hour < MORNING[1]:
        plan = [("weather", 18), ("flag", 12), ("nascar", 10), ("podium", 8), ("photo", 10), ("services", 8),
                ("jellyfin", 16)]
    else:
        plan = [("flag", 14), ("weather", 14), ("nascar", 12), ("podium", 10), ("photo", 12), ("services", 10),
                ("jellyfin", 18)]

    plan += [("agenda", 12), ("holiday", 12), ("power", 12), ("pi", 8), ("pihole", 12), ("bathroom", 12)]
    if order:
        order = together.in_order(order, [name for name, _ in plan])
        plan.sort(key=lambda p: order.index(p[0]))

    # Clamped here as well as in settings(): rotation() is called directly
    # from --once and the preview, which never go through the settings file.
    over = dwell or {}
    return [(name, max(DWELL_MIN, min(DWELL_MAX, int(over.get(name, secs)))))
            for name, secs in plan]


# ---------------------------------------------------------------- data

# Deliberately no User-Agent override. Measured against ESPN from the Pi:
#
#   python-requests (default)  200      board/1.0        403
#   curl/8.5.0                 200      spoofed Chrome   403
#   Python-urllib/3.11         200      empty, Wget      403
#
# It allows recognised script agents and refuses unknown or spoofed ones, so
# a browser-shaped header reads as a bot and an honest default sails through.
# Open-Meteo and GitHub Pages don't care either way.


HEALTH = {}                 # source name -> {ok, when, error}


def note_health(name, ok, err=""):
    """Per-source record of the last attempt.

    Half the debugging this project has needed was working out which of four
    feeds had quietly stopped answering. The panel shows it instead.
    """
    prev = HEALTH.get(name) or {}
    HEALTH[name] = {
        "ok": ok,
        "last_try": time.time(),
        "last_ok": time.time() if ok else prev.get("last_ok"),
        "error": "" if ok else str(err)[:120],
    }


def _get(url, fallback, name):
    """Uses requests rather than urllib. The python.org macOS build ships
    without a wired-up CA bundle, so urllib fails every HTTPS call with
    CERTIFICATE_VERIFY_FAILED until you run Install Certificates.command.
    requests carries its own bundle and just works."""
    try:
        if url.startswith("file://"):
            with open(url[7:], "r") as f:
                return json.load(f)
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        doc = r.json()
        note_health(name, True)
        return doc
    except Exception as e:
        note_health(name, False, e)
        # No demo fallback in production — the caller decides between last
        # known good and an explicit offline state.
        print(f"{name} fetch failed ({e})", file=sys.stderr)
        return fallback


CACHE = {}                 # name -> (value, unix_seconds)
BR_EVERY = 3 * 3600        # BathroomReport's numbers only change overnight
BR_TRIED = 0               # when it was last asked, so a dead site isn't asked every cycle
STALE_AFTER = 3600         # an hour old stops counting as current


def remember(name, value):
    CACHE[name] = (value, time.time())
    return value


def recall(name):
    """Last good value and its state. Anything older than STALE_AFTER is
    reported as STALE so the screen can say so rather than implying it's now."""
    got = CACHE.get(name)
    if not got:
        return None, "OFFLINE"
    value, when = got
    return value, ("STALE" if time.time() - when > STALE_AFTER else "OK")


def snapshot(dirt, bath, wx, path=None):
    """Write what the board is showing to a JSON file the wall page reads.

    The page deliberately does not call DirtCheck, Open-Meteo or ESPN itself.
    Two clients interpreting the same feeds is how a Pixoo and a wall display
    end up disagreeing about whether there's racing — and it would put the
    Jellyfin key in a page served over the LAN. One fetch, one interpretation,
    two screens.
    """
    path = path or os.path.join(DATA_DIR, "state.json")

    doc = {
        "generated": dt.datetime.now().astimezone().isoformat(),
        "hour": dt.datetime.now().hour,
        "dirt": {k: v for k, v in dirt.items() if k != "art"},
        "weather": {k: v for k, v in wx.items()
                    if k not in ("nascar", "radar", "services", "pihole",
                                 "sysnet", "bathroom")},
        "nascar": wx.get("nascar") or {},
        "radar": wx.get("radar") or {},
        "services": wx.get("services") or {},
        "pihole": wx.get("pihole") or {},
        "bathroom": wx.get("bathroom") or {},
        "sysnet": wx.get("sysnet") or {},
        "health": HEALTH,
        "jellyfin": {k: v for k, v in bath.items() if k != "art"},
    }
    doc["weather"]["sky"] = sky_name(wx.get("code", 0)) if "code" in wx else None
    doc["weather"]["dark"] = is_dark()

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # The wall page gets its own full-resolution poster at native
        # aspect. Reusing the 64px panel art here meant a 1080p screen was
        # showing a five-times upscale of a thumbnail.
        if bath.get("playing") and bath.get("art_id") and JELLYFIN_KEY:
            full = jellyfin.poster_full(JELLYFIN_URL, JELLYFIN_KEY,
                                   bath["art_id"], width=600)
            if full is not None:
                full.save(os.path.join(os.path.dirname(path), "poster.jpg"),
                          quality=90)
                doc["jellyfin"]["poster"] = "data/poster.jpg"
                doc["jellyfin"]["art_w"] = full.width
                doc["jellyfin"]["art_h"] = full.height
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            # default=str so an un-serialisable value degrades to a string
            # instead of raising. The wall page is a convenience; it must
            # never be able to stop the Pixoo.
            json.dump(doc, f, default=str)
        os.replace(tmp, path)              # atomic, so the page never reads half
    except Exception as e:
        print(f"snapshot failed ({e})", file=sys.stderr)
    return doc


def _made(name, build, otherwise=None):
    """What build() makes of a source's answer. An answer that makes no sense
    counts as none at all: it must never be able to stop the board."""
    odd = "Its answer made no sense"
    try:
        got = build()
        if (HEALTH.get(name) or {}).get("error") == odd:
            note_health(name, True)
        return got
    except Exception as e:
        note_health(name, False, odd)
        print("%s: %r" % (name, e), file=sys.stderr)
        return otherwise


def read_dirt(ev_doc, st_doc):
    import dirtcheck
    dirt = dirtcheck.build(ev_doc, st_doc)
    dirt["rows"] = dirtcheck.track_rows(ev_doc, st_doc)
    return dirt


def read_weather(raw_w):
    cur, day = raw_w["current"], raw_w["daily"]
    return {
        "temp": round(cur["temperature_2m"]),
        "feels": round(cur["apparent_temperature"]),
        "high": round(day["temperature_2m_max"][0]),
        "low": round(day["temperature_2m_min"][0]),
        "code": cur["weather_code"],
        "wind": round(cur["wind_speed_10m"]),
        "wind_dir": cur.get("wind_direction_10m"),   # degrees it comes from
        "rain": day["precipitation_probability_max"][0] or 0,
        # Per-day rain chance was already in the API call and thrown
        # away; the forecast strip prints it when it's worth knowing.
        "days": [
            (_day_name(day["time"][i]),
             round(day["temperature_2m_max"][i]),
             round(day["temperature_2m_min"][i]),
             round((day.get("precipitation_probability_max") or [0] * 9)[i] or 0),
             (day.get("weather_code") or [None] * 9)[i])
            for i in range(1, min(4, len(day["temperature_2m_max"])))
        ],
    }


def fetch():
    """Adjust the two mappings below to match your real JSON.
    Nothing else in the file needs to change."""
    ev_doc = _get(f"{DIRTCHECK_BASE}/events.json", None, "dirtcheck events")
    st_doc = _get(f"{DIRTCHECK_BASE}/status.json", None, "dirtcheck status")
    raw_w = _get(WEATHER_URL, None, "weather")
    raw_n = fetch_nascar()
    radar = _made("radar", fetch_radar)
    svc = _made("services", fetch_services)

    # NEVER fall back to demo data here. A demo Albany is green and racing,
    # so a failed fetch would put a confident "RACING" on the wall when the
    # truth is that we cannot reach DirtCheck. Last known good, clearly aged,
    # or an explicit offline state.
    dirt = _made("dirtcheck", lambda: read_dirt(ev_doc, st_doc)) if ev_doc and st_doc else None
    if dirt:
        dirt["status"] = "OK"
        remember("dirt", dirt)
    else:
        cached, state = recall("dirt")
        dirt = dict(cached) if cached else {"state": "unknown", "rows": [],
                                           "label": ""}
        dirt["status"] = state
    bath = fetch_jellyfin()
    wx = _made("weather", lambda: read_weather(raw_w)) if raw_w and "current" in raw_w else None
    if wx:
        wx["status"] = "OK"
        remember("wx", wx)
    else:
        cached, state = recall("wx")
        wx = dict(cached) if cached else {}
        wx["status"] = state

    if raw_n:
        import nascar as _nascar
        if got := _made("nascar", lambda: keep_podium(_nascar.build(raw_n, get=_get))):
            wx["nascar"] = got
    if radar:
        wx["radar"] = radar
    wx["services"] = svc or {"offline": True, "reason": "NO ANSWER"}

    # Pi-hole. Blank PIHOLE_HOST drops it entirely — pihole.py returns None on
    # any failure rather than partial data, so last-known-good is kept instead
    # of putting an invented "0% blocked" on the wall.
    #
    # Bug fix: this used to fall back to the bare name `cached`, left over
    # from the dirt/weather blocks above. Two problems with that, not one —
    # `cached` is only assigned in *their* failure branches, so on the
    # common night where dirt and weather both succeed, `cached` was never
    # bound at all and this raised UnboundLocalError, taking the whole
    # fetch() cycle down with it (not just the pihole card — nascar, radar
    # and everything else queued after it in this function never ran
    # either). And even on the rare occasion `cached` WAS bound, it held
    # dirt's or weather's cache, which has no "pihole" key — so the
    # fallback silently found nothing even when it didn't crash. Pi-hole
    # gets its own remember()/recall() slot instead, the same as every
    # other source in this function.
    if PIHOLE_HOST:
        import pihole as _pihole
        ph, err = None, ""
        try:
            ph = _pihole.both([(PIHOLE_HOST, PIHOLE_PASSWORD), (PIHOLE2_HOST, PIHOLE2_PASSWORD)], PIHOLE_TOKEN)
        except Exception as e:
            ph, err = None, e
        # Same _get() does for every other source — pihole.py talks to its
        # own host over urllib rather than requests, so nothing else on this
        # path was marking the panel. Without this the control page's
        # Sources list simply omits pihole instead of showing it red, which
        # reads as "not configured" when the real story is "not answering".
        if ph:
            note_health("pihole", True)
            remember("pihole", ph)
            wx["pihole"] = ph
        else:
            pihole_cached, _pihole_state = recall("pihole")
            if pihole_cached:
                note_health("pihole", False, err or "no answer, using cached")
                keep = dict(pihole_cached)
                keep["stale"] = True
                wx["pihole"] = keep
            else:
                note_health("pihole", False, err or "no answer")
                wx["pihole"] = {"offline": True}

    # BathroomReport. The site's numbers change once a night, so this asks at
    # most every three hours; in between, and when the site doesn't answer,
    # the last good numbers stand, marked stale once they're over a day old.
    if BR_STATS_URL:
        import brstats as _brstats
        global BR_TRIED
        got, when = CACHE.get("bathroom", (None, 0))
        due = time.time() - when > BR_EVERY and time.time() - BR_TRIED > 900   # a failed try waits a quarter hour
        if not got or due:
            if time.time() - BR_TRIED > 900:
                BR_TRIED = time.time()
                raw_b = _get(BR_STATS_URL, None, "bathroomreport")
                fresh = _made("bathroomreport", lambda: _brstats.build(raw_b))
                if fresh:
                    got = remember("bathroom", fresh)
        if got:
            stale = (dt.date.today() - dt.date.fromisoformat(got["day"])).days > 1
            wx["bathroom"] = {**got, "stale": stale}
        else:
            wx["bathroom"] = {"offline": True}

    # System and network health. Purely local except for two pings, which
    # sysnet rate-limits itself, so unlike the remote feeds there's no cached
    # last-known-good path here: if this raises, the card goes to its own
    # unknown state rather than showing yesterday's temperature.
    try:
        import sysnet as _sysnet
        wx["sysnet"] = _sysnet.build(mounts=SYS_MOUNTS,
                                     wan_host=SYS_WAN_HOST,
                                     want_tailscale=SYS_TAILSCALE,
                                     net_every=SYS_NET_EVERY)
    except Exception:
        wx["sysnet"] = {"level": "unknown", "notes": []}

    snapshot(dirt, bath, wx)

    return dirt, bath, wx, {}


def fetch_jellyfin():
    """Split out from fetch() because it's a call to a box on the same LAN —
    cheap enough to run every rotation step, so the screen appears within
    seconds of someone pressing play rather than at the next remote poll."""
    if not JELLYFIN_KEY:
        return {"playing": False, "status": "UNKNOWN"}
    sess = jellyfin.sessions(JELLYFIN_URL, JELLYFIN_KEY)
    note_health("jellyfin", not jellyfin.trouble, jellyfin.trouble)
    cnts = jellyfin.counts(JELLYFIN_URL, JELLYFIN_KEY)
    jf = _made("jellyfin", lambda: jellyfin.build(sess, cnts, user=JELLYFIN_USER)) or jellyfin.build([], {})
    jf["art"] = (jellyfin.poster(JELLYFIN_URL, JELLYFIN_KEY, jf["art_id"],
                                 whole=True)
                 if jf.get("art_id") else None)
    return jf


PODIUM_FILE = "last_podium.json"


def _keep_cup_podium(nc):
    """Remember the most recent finished race.

    ESPN's events[0] is the *current* race, so a result only lives there
    between the checkers falling and the next race weekend becoming current.
    Once Richmond flips to `pre`, last week's Iowa result is simply gone. So
    the podium is written to disk when it appears and read back when it isn't
    — which is also what makes it survive a restart.
    """
    path = os.path.join(DATA_DIR, PODIUM_FILE)
    pod, fld = (nc or {}).get("podium"), (nc or {}).get("field")

    # only results get saved — a starting grid is stale within hours
    if pod and pod.get("kind") == "result":
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(path, "w") as f:
                json.dump({"podium": pod, "field": fld}, f)
        except OSError:
            pass
        return nc

    if pod:
        return nc                      # a live grid beats a stored result

    try:
        with open(path) as f:
            saved = json.load(f)
        nc["podium"] = saved.get("podium")
        nc["field"] = saved.get("field")
    except (OSError, ValueError):
        pass
    return nc


RACE_FIELDS_FILE = "last_race_fields.json"


def keep_podium(nc):
    """Keep a finished field per series without caching live running orders."""
    nc = _keep_cup_podium(nc)
    path = os.path.join(DATA_DIR, RACE_FIELDS_FILE)
    try:
        with open(path) as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}
    current = {f["series"]: f for f in nc.get("race_fields") or []
               if f.get("series") in ("CUP", "XFN", "TRK") and f.get("rows")}
    # Migrate a previous Cup-only result cache when upgrading.
    cup = nc.get("field") or {}
    if "CUP" not in current and cup.get("rows"):
        current["CUP"] = {**cup, "series": "CUP",
                          "state": cup.get("state") or ("post" if cup.get("kind") == "result" else "pre")}
    for series, field in current.items():
        if field.get("state") == "post":
            saved[series] = field
    if saved:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(saved, f)
            os.replace(tmp, path)
        except OSError:
            pass
    nc["race_fields"] = [current.get(series) or saved[series]
                         for series in ("CUP", "XFN", "TRK")
                         if series in current or (isinstance(saved.get(series), dict)
                                                  and saved[series].get("rows"))]
    return nc


def fetch_services():
    """Uptime Kuma via its public status page. Two public routes exist and
    both are needed: the page config carries the monitor names, the heartbeat
    call carries their current state and 24h uptime."""
    import kuma
    u = kuma.urls()
    config = _get(u["config"], None, "services")
    beat = _get(u["beat"], None, "services beat")
    return kuma.build(config=config, beat=beat)


def fetch_radar():
    """Frame list for the radar loop.

    The board fetches this, not the page: RainViewer's JSON endpoint doesn't
    send CORS headers, so a browser request would be blocked. Tiles are plain
    images and load fine from the page.

    Paths are opaque hashes now — the old timestamp-based URLs return 410 —
    so they must come from this document rather than being constructed.
    """
    doc = _get(RADAR_URL, None, "radar")
    if not doc:
        return None
    past = ((doc.get("radar") or {}).get("past") or [])[-RADAR_FRAMES:]
    if not past:
        return None
    return {
        "host": doc.get("host", "https://tilecache.rainviewer.com"),
        "frames": [{"path": f.get("path"), "time": f.get("time")}
                   for f in past if f.get("path")],
    }


def fetch_nascar():
    """One call per series. A series that fails is simply left out rather
    than failing the whole screen."""
    import nascar
    docs = {}
    for _, slug, _f in nascar.SERIES:
        doc = _get(nascar.url(slug), None, f"nascar {slug}")
        if doc:
            docs[slug] = doc
    return docs or None


def _day_name(iso):
    y, m, d = (int(x) for x in iso.split("-"))
    return dt.date(y, m, d).strftime("%a").upper()


_shining = [None, 0]                    # the level it's at, and when that was last checked


def shine(dev, old="auto", check=False):
    """Set the Pixoo's brightness for the time of day. check=True is for while
    a screen is up: at most once a second, and only if it should change."""
    if check and 0 <= time.monotonic() - _shining[1] < 1:
        return
    level = pixoohome.brightness(DATA_DIR, dt.datetime.now(), old)
    if not check or level != _shining[0]:
        dev.set_brightness(level)
    _shining[:] = level, time.monotonic()


# ---------------------------------------------------------------- main

def connect():
    if not PIXOO_IP:
        sys.exit(
            "PIXOO_IP is not set.\n"
            "\n"
            "It belongs in local_config.py, which git ignores — so a pull can\n"
            "never overwrite it. On this machine:\n"
            "\n"
            "  cd ~/board\n"
            "  cp local_config.example.py local_config.py\n"
            "  nano local_config.py\n"
            "\n"
            "Find the IP in the Divoom app under your device's settings, or:\n"
            "  curl -s -X POST https://app.divoom-gz.com/Device/ReturnSameLANDevice")
    from pixoo_client import Pixoo
    return Pixoo(PIXOO_IP)


MIRROR_EVERY = 2.0          # seconds; animated screens push ~5x that fast
_last_mirror = [0.0]
_mirror_warned = [False]


def mirror(img):
    """Save what was just pushed so the control panel can show the board.

    Rate-limited: an animated screen pushes five frames a second and writing
    every one would be pointless disk churn for a page that polls once a
    second anyway.
    """
    if time.time() - _last_mirror[0] < MIRROR_EVERY:
        return
    _last_mirror[0] = time.time()
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, "frame.png")
        tmp = path + ".tmp"
        # format is explicit: the temp name ends in .tmp and PIL refuses to
        # guess a format from an unknown extension
        img.resize((256, 256), Image.NEAREST).save(tmp, format="PNG")
        os.replace(tmp, path)
    except Exception as e:
        # Never fatal — but say so once, or a missing preview looks like the
        # feature was never wired up at all.
        if not _mirror_warned[0]:
            _mirror_warned[0] = True
            print("mirror failed (%s): %s" % (type(e).__name__, e),
                  file=sys.stderr)


def push(dev, img, bright="auto"):
    shine(dev, bright)
    if isinstance(img, tuple):
        frames, speed_ms = img
        dev.push_frames(frames, speed_ms)
        mirror(frames[0])       # a static preview of a moving thing beats none
    else:
        dev.push_image(img)
        mirror(img)


def alert_picture(words):
    return pixoomodern.alert(sys.modules[__name__], words)


def message_picture(said):
    return pixoomodern.message(sys.modules[__name__], said)


def scene_picture(said):
    """What goes with a moment on the sign: a photo that's just in, or a drawing."""
    if said.get("photo"):
        return open_photo(guestphotos.path(guestphotos.SHOWN, said["photo"]) or "")
    return pixooscenes.draw(said)


def poster_picture(movie):
    return pixoomodern.poster(jellyfin.poster(JELLYFIN_URL, JELLYFIN_KEY, movie.get("id"), whole=True), movie.get("title") or "New movie")


def timer_picture(timer, now):
    return pixoomodern.timer(sys.modules[__name__], timer, now)


def run(dev):
    """Show things forever. The LED sign leads when it's there to (see
    together.py); otherwise this is a plain rotation."""
    dirt, bath, wx, cal = fetch()
    last_fetch, last_state, last_cmd = time.time(), dirt.get("state"), 0
    race_visits, flag_due, alone = 0, False, None
    partner = together.Partner(os.path.join(DATA_DIR, together.FILE))
    queue, plan, matched, snaps, last_own = [], [], False, 0, ""
    gone = False                          # whether the Pixoo has stopped answering
    asked = shown_at = None               # what's been picked by hand, and which was last shown
    rest, resting = jellyfin.Rest(), None           # an intermission, and which one is up

    def refresh():
        nonlocal dirt, wx, cal, last_fetch, last_state, flag_due
        dirt, _, wx, cal = fetch()
        last_fetch = time.time()
        if dirt.get("state") != last_state:       # show it next, whatever is up
            last_state, flag_due = dirt.get("state"), True

    def can(name):
        """Whether a screen is switched on and has something to show."""
        if name in (*together.SAYS, "timer"):
            return True
        if cfg["screens"] is not None and name not in cfg["screens"]:
            return False
        return bool({"jellyfin": lambda: bath.get("playing"),
                     "podium": lambda: race_candidates(wx.get("nascar") or {}),
                     "photo": photo_list,
                     "agenda": lambda: pixoohome.plans(DATA_DIR, dt.datetime.now().astimezone()),
                     "pi": lambda: (wx.get("sysnet") or {}).get("temp_c") or (wx.get("sysnet") or {}).get("disks"),
                     "power": lambda: pixoohome.power_now(DATA_DIR, dt.datetime.now().astimezone()),
                     "holiday": lambda: pixoohome.holiday_now(DATA_DIR, dt.datetime.now()),
                     "pihole": lambda: (wx.get("pihole") or {}).get("total"),
                     "bathroom": lambda: (wx.get("bathroom") or {}).get("people") is not None,
                     }.get(name, lambda: True)())

    def worth(name):
        """Whether it should take a turn by itself. What goes with the sign
        doesn't have to pass: the sign only brings up what matters."""
        return can(name) and (name in cfg.get("always", []) or needed.screen(name, dirt, wx, dt.datetime.now()))

    def picked():
        """Something picked by hand that hasn't been up yet."""
        doc = shownow.latest(DATA_DIR, time.time())
        return doc if doc and doc["at"] != shown_at else None

    def cut(rank):
        shine(dev, cfg["brightness"], check=True)              # a slider moved, or night fell
        if picked():
            return True
        return partner.cuts(time.time(), rank, can)

    def nap(seconds, rank):
        """Sleep, but True as soon as something shouldn't wait."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > .001:
            if cut(rank) or flag_due and rank >= together.MATCH:
                return True
            time.sleep(min(1, left))
            if time.time() - last_fetch >= poll_secs():
                refresh()
        return False

    def choose():
        """(screen, seconds, rank), or None."""
        nonlocal queue, plan, matched, flag_due, snaps, last_own, asked, shown_at
        now = time.time()
        if doc := picked():
            asked, shown_at = doc, doc["at"]
            return "asked", max(shownow.LEAST, cfg["dwell"].get(doc["screen"], 0)), together.OUTAGE
        if queue:
            return queue.pop(0)
        if cfg["pin"]:                    # only a warning beats a pin
            queue = partner.take(now, can, together.WARNING)
            return queue.pop(0) if queue else (
                cfg["pin"], cfg["dwell"].get(cfg["pin"], 30), together.OUTAGE)
        queue = partner.take(now, can)
        if queue:
            matched = True
            return queue.pop(0)
        if flag_due:
            flag_due = False
            return "flag", 20, together.MATCH
        if on_break():                    # for as long as it's paused
            return "jellyfin", 5, together.FILL
        doc, racing = partner.look(now), tracks_live(dirt)
        photo = "photo", dict(rotation(dwell=cfg["dwell"]))["photo"], together.FILL
        if doc and can("photo") and (matched or doc["mode"] == "photos" and not racing):
            matched, snaps = False, snaps + 1
            if snaps % 4 == 0 and can("holiday"):         # its picture joins the photos
                return "holiday", photo[1], together.FILL
            if snaps % 4 == 2:            # so does one the sign won't bring up, or that's set to always show
                turns = rotation(dwell=cfg["dwell"], order=cfg.get("order"))
                own = [t for t in turns if t[0] not in ("photo", "holiday") and worth(t[0])
                       and (t[0] in cfg.get("always", []) or t[0] in (doc.get("solo") or []))]
                if own:
                    after = [n for n, _ in turns][[n for n, _ in turns].index(last_own) + 1:] if last_own else []
                    name, secs = next((t for t in own if t[0] in after), own[0])
                    last_own = name
                    return name, secs, together.FILL
            return photo
        for _ in range(2):                # what's left of this round, then a new one
            while plan:
                name, secs = plan.pop(0)
                if worth(name):
                    return name, secs, together.FILL
            plan = rotation(dwell=cfg["dwell"], order=cfg.get("order"))
        # All quiet. The weather beats leaving something old up.
        return ("weather", dict(rotation(dwell=cfg["dwell"]))["weather"], together.FILL) if can("weather") else None

    def on_break():
        """Whether there's an intermission to show. The sign says, if it's there to."""
        doc = partner.look(time.time())
        return bool(bath.get("paused") and can("jellyfin") and (doc.get("break") if doc else bath.get("rest")))

    def show(name, dwell, rank):
        nonlocal race_visits, alone, resting
        if name == "jellyfin" and on_break():
            what = bath.get("title"), bath.get("sub"), bath.get("left")
            if resting != what:           # else leave it up rather than send it again
                push(dev, SCREENS[name](dirt, {**bath, "rest": 1}, wx, cal), cfg["brightness"])
                resting = what
            return nap(min(dwell, 5), together.FILL)
        resting = None
        if name == "timer":
            return count_down()
        if name == "asked":
            return by_hand(asked, dwell, rank)
        if name in together.SAYS:
            said = partner.saying[0]
            draw = scene_picture if isinstance(said, dict) and ("scene" in said or "photo" in said) else {
                "alert": lambda said: alert_picture([said]), "message": message_picture, "poster": poster_picture}[name]
            push(dev, draw(said), cfg["brightness"])
            del partner.saying[:1]
            return nap(dwell, rank)
        if name == "podium":
            _race_at[0] = race_visits
            race_visits += 1
        if name == "photo":
            _photo_at[0] += 1             # next one each time round
            shots = photo_list()
            if len(shots) == 1 and shots == alone:         # leave it up rather than send it again
                return nap(dwell, rank)
            alone = shots
        if name != "photo":
            alone = None

        if name == "weather":
            pixoomodern.next_look(cfg["weather_look"])
        # A long title has to move to be read, which means pushing frames
        # instead of one still. Only when it doesn't fit.
        if pixoomodern.slides(name, bath, wx) or pixoomodern.moves(sys.modules[__name__], name, wx):
            return animate(name, dwell, rank)
        img = SCREENS[name](dirt, bath, wx, cal)
        push(dev, img, cfg["brightness"])
        nap(dwell, rank)

    def by_hand(doc, dwell, rank):
        """What was picked on the settings page, even if it's switched off."""
        nonlocal alone
        name, alone, img = doc["screen"], None, None
        try:
            if doc.get("pic"):
                img = Image.open(io.BytesIO(base64.b64decode(doc["pic"].partition(",")[2]))).convert("RGB")
            elif doc.get("file"):
                img = open_photo(doc["file"])
        except (OSError, ValueError):
            pass
        if img:
            push(dev, img, cfg["brightness"])
            nap(dwell, rank)
        elif name in SCREENS:
            show(name, dwell, rank)
        # The sign may have been sent the same thing. Once is enough.
        got = partner._match(time.time(), can)
        if got and got[0] >= together.OUTAGE and got[1][0][0] == name:
            partner.take(time.time(), can)

    def count_down():
        nonlocal alone
        alone, lit = None, False
        shine(dev, cfg["brightness"])
        while (timer := partner.timer(time.time())) and not cut(together.TIMER):
            left = timer["ends"] - time.time()
            if (partner.look(time.time()) or {}).get("party"):
                if left <= 0:
                    if not lit:               # it loops by itself from here
                        lit = True
                        push(dev, pixoomodern.fireworks(
                            [(255, 200, 0), (255, 60, 160), (0, 255, 255), (80, 255, 80)],
                            ("Happy", "New Year!")), cfg["brightness"])
                    time.sleep(1)
                    continue
                frame = pixoomodern.party(sys.modules[__name__], timer["name"], left)
            else:
                frame = timer_picture(timer, time.time())
            dev.push_image(frame)
            mirror(frame)
            time.sleep(max(.05, 1 - time.time() % 1))        # on the second
            if time.time() - last_fetch >= poll_secs():
                refresh()

    def animate(name, dwell, rank):
        # For a sliding title the setting is a floor, not a ceiling: cutting it
        # off mid-word to honour a slider is worse than running a bit long.
        length = min(MARQUEE_MAX, max(dwell, pixoomodern.slides(name, bath, wx)))
        shine(dev, cfg["brightness"])
        speed = cfg["race_scroll_speed"]
        if name == "podium":
            # Show every position before moving on, even at the default short
            # dwell. No title-length cap here.
            length = max(length, order_span(race_order(wx.get("nascar") or {})[0]) / speed)
        if name == "weather" and pixoomodern.LOOK["typed"]:
            length = max(length, 13)      # time to type it all and get to the joke
        interval = WEATHER_STEP if name == "weather" else MARQUEE_STEP
        steps = math.ceil(length / interval)
        started = time.monotonic()
        scroll_epoch = 0
        i = -1
        while i + 1 < steps:
            i += 1
            if cut(rank):
                return
            if name in ("weather", "podium"):
                elapsed = time.monotonic() - started
                if elapsed >= length:
                    break
                phase = (int(elapsed / WEATHER_STEP) if name == "weather"
                         else int((elapsed - scroll_epoch) * speed) * MARQUEE_PX * ORDER_STEP)
            else:
                phase = i * MARQUEE_PX
            if name == "podium" and time.time() - last_fetch >= 60:
                previous = race_order(wx.get("nascar") or {})[1].get("series")
                refresh()
                rows, info = race_order(wx.get("nascar") or {})
                if info.get("series") != previous:
                    # A newly live series starts at the leader, and gets
                    # enough time to show its full field.
                    scroll_epoch = elapsed
                    phase = 0
                    length = max(length, elapsed + order_span(rows) / speed)
                    steps = math.ceil(length / interval)
            frame = SCREENS[name](dirt, bath, wx, cal, phase=phase)
            dev.push_image(frame)
            mirror(frame)
            if name == "weather":
                # Sending the image already takes time. Avoid adding a full
                # interval on top of that latency.
                remaining = interval - (time.monotonic() - started) % interval
                time.sleep(min(remaining, max(0, length - (time.monotonic() - started))))
            else:
                time.sleep(interval)

    while True:
        # Nothing in here may end the board. Starting over means asking every
        # source again, so a Pixoo that's unplugged is waited for instead.
        step = None
        try:
            refresh_after = 60 if (wx.get("nascar") or {}).get("live") else poll_secs()
            if time.time() - last_fetch >= refresh_after:
                refresh()
            cfg = settings()

            # A command is a one-shot: acted on once, then remembered by id so it
            # doesn't fire again.
            if cfg["command_id"] and cfg["command_id"] != last_cmd:
                last_cmd = cfg["command_id"]
                if cfg["command"] == "refresh":
                    refresh()
                elif cfg["command"] == "restart":
                    print("restart requested from control panel", file=sys.stderr)
                    return                    # systemd brings it straight back

            # Jellyfin is a LAN call, so ask every step rather than on the remote
            # poll. Playback shows up within a few seconds.
            bath = fetch_jellyfin()
            bath["rest"] = rest.on(bath, time.time())
            step = choose()
            if step:
                show(*step)
            else:
                nap(5, together.FILL)
            if gone:
                print("the Pixoo is back", file=sys.stderr)
                gone = False
                note_health("pixoo", True)
        except (requests.RequestException, PixooError) as e:
            if not gone:                      # once, not every time it's tried
                print("the Pixoo isn't answering: %r" % e, file=sys.stderr)
            gone, alone, resting = True, None, None         # it's lost its picture
            note_health("pixoo", False, "Not answering")
            time.sleep(PIXOO_RETRY)
        except Exception:
            # One screen that can't be drawn costs its turn, not the board.
            print("skipped %s:" % (step[0] if step else "a turn"), file=sys.stderr)
            traceback.print_exc()
            time.sleep(5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", metavar="DIR", help="render PNGs, no device")
    ap.add_argument("--once", action="store_true", help="push one frame and exit")
    ap.add_argument("--loop", action="store_true", help="rotate screens forever")
    ap.add_argument("--screen", choices=list(SCREENS), help="force one screen")
    args = ap.parse_args()

    if args.preview:
        os.makedirs(args.preview, exist_ok=True)
        dirt, bath, wx, cal = DEMO_DIRT, DEMO_JF, DEMO_WX, {}
        dirt["status"] = wx["status"] = "DEMO"
        dark = {**dirt, "state": "standby", "countdown": "1D 17H",
                "label": "TO GREEN",
                "rows": [{"code": "AS",  "when": "FRI", "state": "dark", "prob": 5},
                         {"code": "LV",  "when": "SAT", "state": "dark", "prob": 2},
                         {"code": "FON", "when": "SAT", "state": "dark", "prob": 2}]}
        sat = {**dirt, "state": "racing", "label": "HOT LAPS",
               "rows": [{"code": "AS",  "when": "FRI",    "state": "dark",   "prob": 18},
                        {"code": "LV",  "when": "NOW", "state": "racing", "prob": 2},
                        {"code": "FON", "when": "NOW", "state": "watch",  "prob": 45}]}
        rain = {**dirt, "state": "rained", "countdown": "4:12", "label": "CALLED",
                "rows": [{"code": "AS",  "when": "NOW", "state": "rained", "prob": 85},
                         {"code": "LV",  "when": "SAT",    "state": "dark",   "prob": 2},
                         {"code": "FON", "when": "SAT",    "state": "dark",   "prob": 2}]}
        for name, dd in (("flag-friday", dirt), ("flag-dark", dark),
                         ("flag-saturday", sat), ("flag-rainout", rain)):
            still(SCREENS["flag"](dd, bath, wx, cal)).save(
                os.path.join(args.preview, f"{name}.png"))
            print(name)
        for name in ("weather", "nascar", "podium", "photo", "services", "jellyfin"):
            still(SCREENS[name](dirt, bath, wx, cal)).save(
                os.path.join(args.preview, f"{name}.png"))
            print(name)
        return

    dirt, bath, wx, cal = fetch()

    if args.screen:
        push(connect(), SCREENS[args.screen](dirt, bath, wx, cal))
        return

    if args.once:
        name = next((n for n, _ in rotation()
                     if n != "jellyfin" or bath.get("playing")), "flag")
        push(connect(), SCREENS[name](dirt, bath, wx, cal))
        return

    if args.loop:
        return run(connect())

    ap.print_help()


if __name__ == "__main__":
    main()
