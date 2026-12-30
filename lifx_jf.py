#!/usr/bin/env python3
"""
lifx_jf.py — drive a LIFX bulb from whatever Jellyfin is playing.

Lights the lamp in the poster's main color, the same one the sign uses, and
keeps it dim, at LIFX_BRIGHT percent. Paused, it turns warm white at LIFX_PAUSED,
enough to find the kitchen by. It comes on when something starts (unless
LIFX_AUTO_POWER is off) and goes off after, with its old color put back for next
time. Switched off by hand partway through, it stays off.

  python3 lifx_jf.py --probe     list bulbs and their MACs
  python3 lifx_jf.py --once      apply once and exit
  python3 lifx_jf.py --loop      follow playback (systemd runs this)
"""

import argparse
import colorsys
import json
import os
import signal
import sys
import time

from lifxlan import LifxLAN, Light

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import (JELLYFIN_URL, JELLYFIN_KEY, LIFX_IP,   # noqa: E402
                    LIFX_USER, LIFX_DEVICE, LIFX_AUTO_POWER, LIFX_BRIGHT, LIFX_PAUSED)
import jellyfin                                            # noqa: E402

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".lifx.json")

POLL          = 4          # seconds between session checks
FADE_MS       = 1800       # transition into a new colour
RESTORE_MS    = 1200
MIN_SAT       = 0.85       # this dim, a paler color only looks white
KELVIN        = 3500
WARM          = 2700


# ---------------------------------------------------------------- device

def find_bulb(ip=LIFX_IP, tries=6):
    """Discovery is UDP broadcast and drops devices at random, so the MAC is
    cached on first success and used directly from then on. A service that
    dies because one broadcast went missing is not much of a service."""
    try:
        with open(CACHE) as f:
            mac = json.load(f)["mac"]
        return Light(mac, ip)
    except Exception:
        pass

    lan = LifxLAN()
    for _ in range(tries):
        for d in lan.get_lights():
            if d.get_ip_addr() == ip:
                try:
                    with open(CACHE, "w") as f:
                        json.dump({"mac": d.get_mac_addr(), "ip": ip}, f)
                except Exception:
                    pass
                return d
        time.sleep(2)
    return None


# ---------------------------------------------------------------- colour

def look(inks, percent, kelvin=KELVIN):
    """What to set the lamp to, from jellyfin.inks(). Warm white for a black and
    white poster, or one that hasn't come."""
    r, g, b = (int((inks or {}).get("title", "#ffffff")[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)
    s = max(s, MIN_SAT) if s else 0
    return [round(h * 65535), round(s * 65535), round(max(1, min(100, percent)) / 100 * 65535), kelvin]


# ---------------------------------------------------------------- state

class Follower:
    def __init__(self, bulb):
        self.bulb = bulb
        self.saved = None          # colour + power before we took over
        self.shown = None
        self.was_playing = False
        self.rest = jellyfin.Rest()
        self.turn_on = False       # only as something starts, so a hand on the switch wins

    def release(self):
        if self.saved is None:
            return
        color, power = self.saved
        try:
            if LIFX_AUTO_POWER:
                # fade out, then put the old colour back while it's dark so
                # the next manual switch-on looks the way it did before
                self.bulb.set_power(False, duration=RESTORE_MS)
                time.sleep(RESTORE_MS / 1000 + 0.2)
                self.bulb.set_color(color, duration=0)
            else:
                self.bulb.set_color(color, duration=RESTORE_MS)
                self.bulb.set_power(power)
        except Exception as e:
            print(f"restore failed: {e}", file=sys.stderr)
        self.saved = self.shown = None
        print("released")

    def apply(self, jf):
        if not jf["playing"]:
            self.was_playing = self.turn_on = False
            self.release()
            return
        if not self.was_playing:
            self.was_playing, self.turn_on = True, LIFX_AUTO_POWER

        self.rest.on(jf, time.time())
        # Once it's on it stays on, however long the break.
        resting = self.rest.what and time.time() - self.rest.since >= jellyfin.BREAK
        want = look(None, LIFX_PAUSED, WARM) if resting else look(
            jellyfin.inks(JELLYFIN_URL, JELLYFIN_KEY, jf.get("art_id")), LIFX_BRIGHT)
        if self.saved is None:
            power = self.bulb.get_power()
            if not power and not self.turn_on:
                return
            self.saved = (self.bulb.get_color(), power)
        if self.turn_on and not self.saved[1]:
            # The color first, while it's dark, or it comes on as bright as it was last left.
            self.bulb.set_color(want, duration=0)
            self.bulb.set_power(True, duration=FADE_MS)
        else:
            self.bulb.set_color(want, duration=FADE_MS if want != self.shown else 0)
        self.turn_on = False
        if want != self.shown:
            print("%s: %d%%" % (jf["title"], round(want[2] / 655.35)))
        self.shown = want


# ---------------------------------------------------------------- main

def read_jf():
    return jellyfin.build(jellyfin.sessions(JELLYFIN_URL, JELLYFIN_KEY),
                          jellyfin.counts(JELLYFIN_URL, JELLYFIN_KEY),
                          user=LIFX_USER, device=LIFX_DEVICE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="list bulbs and MACs")
    ap.add_argument("--once", action="store_true", help="apply once and exit")
    ap.add_argument("--loop", action="store_true", help="follow playback")
    args = ap.parse_args()

    if args.probe:
        for d in LifxLAN().get_lights():
            print(f"{d.get_label():24} {d.get_ip_addr():16} {d.get_mac_addr()}")
        return

    bulb = find_bulb()
    if bulb is None:
        sys.exit(f"no LIFX bulb at {LIFX_IP} — check the IP in config.py")

    f = Follower(bulb)

    if args.once:
        f.apply(read_jf())
        return

    if args.loop:
        signal.signal(signal.SIGTERM, signal.default_int_handler)     # a restart puts the lamp back too
        try:
            while True:
                try:
                    f.apply(read_jf())
                except Exception as e:
                    print(f"tick failed: {e}", file=sys.stderr)
                time.sleep(POLL)
        except KeyboardInterrupt:
            f.release()
        return

    ap.print_help()


if __name__ == "__main__":
    main()
