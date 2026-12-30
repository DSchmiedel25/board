"""
updates.py — when something here has a big new version, from GitHub.

Big is a change in the first or second number: 12.0 to 12.1, not 12.0.3 to
12.0.4. Nothing is installed or changed. It only says so, for three days.
"""

import os
import re
import sys
import threading
import time

import safefile
import signhome
import signlink

FILE = "updates.json"
URL = "https://api.github.com/repos/%s/releases/latest"
WATCHED = {"Jellyfin": "jellyfin/jellyfin", "Home Assistant": "home-assistant/core",
           "Pi-hole": "pi-hole/pi-hole", "Uptime Kuma": "louislam/uptime-kuma"}
EVERY, AGAIN, NEWS_FOR = 24 * 3600, 3 * 3600, 3 * 24 * 3600
ARROW = ["0" * 11] * 3 + ["00001110000"] * 4 + ["01111111110", "00111111100", "00011111000", "00001110000", "00000100000"] + ["0" * 11] + [
    "11111111111"] + ["0" * 11] * 2


def version(text):
    """"v12.1.3" -> (12, 1), or None."""
    m = re.search(r"(\d+)\.(\d+)", str(text or ""))
    return tuple(map(int, m.groups())) if m else None


def parts(new, ink):
    if not new:
        return []
    top, low = ("UPDATE " + new[0]["v"], new[0]["name"]) if len(new) == 1 else ("%d UPDATES" % len(new), " ".join(n["name"] for n in new))
    colors = ink("update.label"), ink("update.name")
    words = [(colors[0], top + "    "), (colors[1], low.upper() + "    ")]
    wide = max(len(top), len(low)) * 6 - 1
    if wide > signlink.WIDTH:
        return words
    icon = signlink.ink(ARROW, signlink.rgb_of(colors[0])) if wide + 15 <= signlink.WIDTH else None
    return signlink.Picture(words, signhome.beside(icon, (top, low.upper()), colors))


class Releases:
    """updates.json: {name: {"v": the newest seen, "at": when it was new, or 0}}."""

    def __init__(self, data_dir, installed=None):
        self.path, self.installed = os.path.join(data_dir, FILE), installed or {}
        try:
            saved = safefile.read(self.path)
            self.data = saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            self.data = {}
        self.tried, self.job = None, None

    def look(self, now):
        """Look, once a day, from a thread of its own."""
        clock, had = time.monotonic(), self.data.get("at") or 0
        if 0 <= now - had < EVERY or self.tried is not None and clock - self.tried < AGAIN or self.job and self.job.is_alive():
            return
        self.tried = clock
        self.job = threading.Thread(target=self.refresh, args=(now,), daemon=True)
        self.job.start()

    def refresh(self, now):
        import requests
        seen, answered = dict(self.data.get("seen") or {}), 0
        for name, repo in WATCHED.items():
            try:
                r = requests.get(URL % repo, timeout=15, headers={"Accept": "application/vnd.github+json"})
                r.raise_for_status()
                got = version(r.json().get("tag_name"))
                have = version(self.installed[name]()) if name in self.installed else None
            except Exception as e:        # it's in the background: say and go on
                print("updates: %s: %r" % (name, e), file=sys.stderr)
                continue
            if not got:
                continue
            answered += 1
            was = seen.get(name) or {}
            before = version(was.get("v")) or have or got     # the first look only learns what's out
            v = "%d.%d" % got
            if got > before:
                seen[name] = {"v": v, "at": now}
            elif not was:
                seen[name] = {"v": v, "at": 0}
            if have and have >= got:                          # it's been done
                seen[name] = {"v": v, "at": 0}
        if answered:
            self.data = {"at": now, "seen": seen}
            try:
                safefile.write(self.path, self.data)
            except OSError as e:
                print("updates: %s" % e, file=sys.stderr)

    def news(self, now):
        return [{"name": name, "v": s["v"]} for name, s in (self.data.get("seen") or {}).items()
                if name in WATCHED and s.get("at") and 0 <= now - s["at"] < NEWS_FOR]
