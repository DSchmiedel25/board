"""
ticker.py — race ticker on the Bluetooth LED sign.

    python3 ticker.py --print     # what it would say right now, no sign needed
    python3 ticker.py --once
    python3 ticker.py --loop      # what ticker.service runs

Race on:   flag, lap and top five, from NASCAR's live feed.
No race:   countdown to the next NASCAR race, plus DirtCheck.
Any time:  services Uptime Kuma says are down go first, in red.

Everything except the live race comes from the state.json board.py already
writes, so the sign can't disagree with the Pixoo or the wall. ESPN has no
flags or lap count, hence the second NASCAR source. That feed is
undocumented: if it fails or changes shape, the sign falls back to the
countdown.

Each send restarts the scroll, so a message only goes out when it changes,
and small changes (a lap, a countdown) wait their turn.
"""

import argparse
import datetime as dt
import json
import os
import sys
import time

import signlink
from config import DATA_DIR, SIGN_ADDR, SIGN_SPEED

LIVE_URL = "https://cf.nascar.com/live/feeds/live-feed.json"
RACE = 3                              # run_type: 1 practice, 2 qualifying
FLAGS = {1: ("green", "GREEN"), 2: ("yellow", "CAUTION"), 3: ("red", "RED FLAG"),
         4: ("white", "CHECKERED"), 6: ("red", "STOPPED"), 8: ("orange", "PACE LAPS")}
SERIES = {1: "CUP", 2: "XFN", 3: "TRK"}

POLL_RACE, POLL_IDLE = 10, 60         # seconds between looks
SEND_RACE, SEND_IDLE = 45, 900        # least time between small changes
RETRY = 60                            # after the sign couldn't be reached
FEED_OLD = 600                        # live feed not updated: race is over
STATE_OLD = 2700                      # state.json not updated: board is stuck


def _when(s):
    try:
        t = dt.datetime.fromisoformat(str(s))
        return t if t.tzinfo else t.astimezone()
    except ValueError:
        return None


def _last_name(vehicle):
    drv = vehicle.get("driver") or {}
    name = drv.get("last_name") or str(drv.get("full_name") or "").split(" (")[0]
    # The feed decorates names: "* Kyle Larson", "Larson #", "Larson(i)"
    name = name.split("(")[0].replace("*", "").replace("#", "").strip().upper()
    if not drv.get("last_name") and name:
        bits = name.split()
        name = " ".join(bits[-2:]) if bits[-1] in ("JR", "JR.", "SR.", "II", "III") else bits[-1]
    return name


def race_parts(live, now):
    """(key, parts) while a race is on, else None. A new key sends at once."""
    live = live or {}
    flag = FLAGS.get(live.get("flag_state"))
    if live.get("run_type") != RACE or not flag:
        return None
    stamp = _when(live.get("time_of_day_os"))
    if stamp and (now - stamp).total_seconds() > FEED_OLD:
        return None

    cars = sorted((v for v in live.get("vehicles") or []
                   if v.get("running_position")),
                  key=lambda v: v["running_position"])[:5]
    if not cars:
        return None

    color, word = flag
    series = SERIES.get(live.get("series_id"), "NASCAR")
    parts = [(color, "%s  " % word)]
    if live["flag_state"] == 4:
        parts.append(("white", "%s WINNER " % series))
        parts.append(("yellow", _last_name(cars[0]) + "  "))
        cars = cars[1:]
    elif live.get("laps_in_race"):
        parts.append(("white", "%s LAP %s/%s  " % (
            series, live.get("lap_number") or 0, live["laps_in_race"])))
    for v in cars:
        parts.append(("orange", "%d " % v["running_position"]))
        parts.append(("white", _last_name(v) + "  "))
    return ("race", live.get("race_id"), live["flag_state"]), parts


def _race_time(row, now):
    """state.json has 'Sun Feb 14' and '2:30 PM' but no year."""
    for year in (now.year, now.year + 1):
        try:
            t = dt.datetime.strptime("%s %d %s" % (row["date"], year, row["time"]),
                                     "%a %b %d %Y %I:%M %p").astimezone()
        except (KeyError, ValueError):
            continue
        if t > now:
            return t
    return None


def _countdown(target, now):
    if target.date() == now.astimezone().date():
        return "TODAY"
    days = (target.date() - now.astimezone().date()).days
    return "TOMORROW" if days == 1 else "%d DAYS" % days


def nascar_parts(nascar, now):
    rows = [(t, r) for r in (nascar or {}).get("rows") or []
            if (t := _race_time(r, now))]
    if not rows:
        return []
    t, r = min(rows, key=lambda x: x[0])
    where = " AT " + r["venue"] if r.get("venue") else ""
    parts = [("yellow", "%s%s  " % (r["label"], where)),
             ("green", _countdown(t, now) + "  "),
             ("white", ("%s %s" % (r["date"], r["time"])).upper() + "  ")]
    if r.get("net"):
        parts.append(("cyan", r["net"] + "  "))
    return parts


def dirt_parts(dirt):
    dirt = dirt or {}
    state, track = dirt.get("state"), dirt.get("track")
    if state in (None, "unknown") or not track or dirt.get("status") == "OFFLINE":
        return []
    track = str(track).upper()
    if track == "SEASON OVER":
        return [("orange", "DIRT SEASON OVER  ")]
    if state == "rained":
        return [("red", "%s RAINED OUT  " % track)]
    color = {"racing": "green", "watch": "yellow"}.get(state, "white")
    tail = " ".join(str(dirt.get(k) or "") for k in ("countdown", "label")).strip()
    return [("orange", track + "  "), (color, tail + "  ")]


def compose(state, live, now):
    """(key, parts). key changes only when the news does."""
    state = state or {}
    stamp = _when(state.get("generated"))
    fresh = bool(stamp and (now - stamp).total_seconds() < STATE_OLD)

    down = sorted(((state.get("services") or {}).get("down") or [])) if fresh else []
    alert = [("red", "DOWN: %s   " % ", ".join(down[:4]))] if down else []

    race = race_parts(live, now)
    if race:
        key, body = race
    elif not fresh:
        key, body = ("stale",), [("orange", "BOARD NOT UPDATING   ")]
    else:
        dirt = state.get("dirt") or {}
        key = ("idle", dirt.get("state"), dirt.get("track"))
        body = (nascar_parts(state.get("nascar"), now) + dirt_parts(dirt)
                or [("white", "NO RACES SCHEDULED   ")])
    return (key, tuple(down)), alert + body


def due(sent, key, parts, clock):
    """sent = (key, parts, time) of the last message that landed, or None."""
    if not sent or sent[0] != key:
        return True
    wait = SEND_RACE if key[0][0] == "race" else SEND_IDLE
    return parts != sent[1] and clock - sent[2] >= wait


def look():
    import requests
    state = live = None
    try:
        with open(os.path.join(DATA_DIR, "state.json")) as f:
            state = json.load(f)
    except (OSError, ValueError) as e:
        print("state.json: %s" % e, file=sys.stderr)
    try:
        r = requests.get(LIVE_URL, timeout=10)
        r.raise_for_status()
        live = r.json()
    except (requests.RequestException, ValueError) as e:
        print("nascar live feed: %s" % e, file=sys.stderr)
    now = dt.datetime.now().astimezone()
    try:
        return compose(state, live, now)
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        print("live feed changed shape? %r" % e, file=sys.stderr)
        return compose(state, None, now)


def loop():
    sent = None
    while True:
        pause = POLL_IDLE
        try:
            key, parts = look()
            if key[0][0] == "race":
                pause = POLL_RACE
            if due(sent, key, parts, time.monotonic()):
                signlink.show(SIGN_ADDR, parts, speed=SIGN_SPEED)
                sent = (key, parts, time.monotonic())
                print("".join(t for _, t in parts), flush=True)
        except OSError as e:
            print("sign: %s" % e, file=sys.stderr)
            pause = RETRY
        except Exception as e:                     # never let bad data end it
            print("ticker: %r" % e, file=sys.stderr)
        time.sleep(pause)


def main():
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    for flag in ("--loop", "--once", "--print"):
        g.add_argument(flag, action="store_true", dest=flag[2:] + "_")
    a = p.parse_args()
    if a.print_:
        for color, text in look()[1]:
            print("%-7s %s" % (color, text))
        return
    if not SIGN_ADDR:
        print("Set SIGN_ADDR in local_config.py first", file=sys.stderr)
        return                       # exits cleanly, so systemd won't retry
    if a.once_:
        signlink.show(SIGN_ADDR, look()[1], speed=SIGN_SPEED)
    else:
        loop()


if __name__ == "__main__":
    main()
