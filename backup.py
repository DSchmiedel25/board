"""
backup.py — a nightly copy of what can't be downloaded again.

    python3 backup.py               # do it now, and say how it went
    python3 backup.py --list        # what there is to go back to
    python3 backup.py --restore     # put the newest back, on a fresh card
    python3 backup.py --restore 2026-12-28

It goes in a folder on the Mac mini's drive, which the Pi already has connected
for Jellyfin. Settings are one small file a night: two weeks of those, and the
first of each month for a year. Pictures are one copy, and one that's been
deleted here goes from there a month later. Guests' photos only go if they were
kept, since the rest are promised to be gone in a day.

The settings file holds keys and guest links, so that folder is private.
"""

import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time

import safefile
from config import BACKUP_TO, DATA_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
USER_HOME, UNITS = os.path.expanduser("~"), "/etc/systemd/system"
STATUS = os.path.join(DATA_DIR, "backup.json")
FOLDER = "Board backup"
NIGHTS, MONTHS, GONE_FOR = 14, 12, 30          # GONE_FOR is days
LATE = 3 * 86400                               # this long without one is worth saying
BOARD = ("local_config.py", "guests.json")
DATA = ("sign.json", "screens.json", "layout.json", "feeds.json", "last_podium.json", "last_race_fields.json")


class Trouble(Exception):
    """Why there was no backup, in words for the settings page."""


# ---------------------------------------------------------------- where

def folder():
    """The backup folder, on the first drive that's connected and will take it."""
    why = "No drive is connected to back up to"
    for drive in BACKUP_TO:
        try:
            os.listdir(drive)                  # wakes one that connects when it's asked for
            if not os.path.ismount(drive):     # or it would fill the Pi's own card
                continue
            at = os.path.join(drive, FOLDER)
            os.makedirs(at, exist_ok=True)
            with open(os.path.join(at, ".ignore"), "w"):       # so Jellyfin doesn't look in it
                pass
            return at
        except OSError as e:
            print("%s: %s" % (drive, e), file=sys.stderr)
            if os.path.ismount(drive):
                why = "The drive won't let the Pi save to it"
    raise Trouble(why)


# ---------------------------------------------------------------- settings

def settings():
    """{name in the backup: its contents}"""
    found = {}

    def take(name, path):
        try:
            with open(path, "rb") as f:
                found[name] = f.read()
        except OSError:
            pass
    for name in BOARD:
        take("board/" + name, os.path.join(HERE, name))
    for name in DATA:
        take("data/" + name, os.path.join(DATA_DIR, name))
    for name in sorted(os.listdir(USER_HOME)):                  # the case's own little screen and lights
        path = os.path.join(USER_HOME, name)
        if name.endswith(".py") and os.path.isfile(path) and os.path.getsize(path) < 200000:
            take("home/" + name, path)
    for name in ("pixoo", "control", "ticker", "guest", "lifx-jellyfin", "sysmon", "kuma"):
        take("system/%s.service" % name, "%s/%s.service" % (UNITS, name))
    try:
        jobs = subprocess.run(["crontab", "-l"], capture_output=True, timeout=10).stdout
        if jobs:
            found["system/crontab.txt"] = jobs
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def _save(path, blob):
    with open(path + ".part", "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".part", path)


def read(path):
    """{name: contents} out of one night's file."""
    with tarfile.open(path, "r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}


def nights(at):
    """The settings files there, oldest first: [(day, path)]."""
    out = []
    for name in sorted(os.listdir(at)):
        try:
            day = dt.date.fromisoformat(name[len("settings-"):-len(".tar.gz")])
        except ValueError:
            continue
        if name == "settings-%s.tar.gz" % day:
            out.append((day, os.path.join(at, name)))
    return out


def save_settings(at, today):
    found = settings()
    if "board/local_config.py" not in found and "data/sign.json" not in found:
        raise Trouble("There were no settings to back up")
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, blob in found.items():
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(blob), int(time.time()), 0o600
            tar.addfile(info, io.BytesIO(blob))
    path = os.path.join(at, "settings-%s.tar.gz" % today)
    _save(path, raw.getvalue())
    if read(path) != found:                    # it's only a backup if it reads back
        raise Trouble("The copy didn't match. It will try again tomorrow")
    have = nights(at)
    monthly = {}
    for day, _ in have:
        monthly.setdefault((day.year, day.month), day)
    keep = {day for day, _ in have[-NIGHTS:]} | set(list(monthly.values())[-MONTHS:])
    for day, old in have:
        if day not in keep:
            os.remove(old)
    return len(found)


# ---------------------------------------------------------------- pictures

def pictures():
    """{name in the backup: where it is here}"""
    out = {}
    for name, home in (("photos", os.path.join(DATA_DIR, "photos")), ("wall", os.path.join(DATA_DIR, "wall")),
                       ("guests", os.path.join(HERE, "guest_photos", "saved"))):
        for top, _, files in os.walk(home):
            for f in files:
                path = os.path.join(top, f)
                if not f.endswith((".tmp", ".part", ".before")):
                    out[name + "/" + os.path.relpath(path, home).replace(os.sep, "/")] = path
    return out


def save_pictures(at, today):
    """Copy what's new. Returns how many there are."""
    home, listing = os.path.join(at, "pictures"), os.path.join(at, "pictures.json")
    try:
        with open(listing) as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}
    here = pictures()
    for name, path in here.items():
        there = os.path.join(home, *name.split("/"))
        try:
            now = [os.path.getsize(path), int(os.path.getmtime(path))]
            if (seen.get(name) or {}).get("is") != now or os.path.getsize(there) != now[0]:
                raise FileNotFoundError
        except FileNotFoundError:
            if not os.path.exists(path):
                continue                       # deleted while this was running
            os.makedirs(os.path.dirname(there), exist_ok=True)
            shutil.copyfile(path, there + ".part")
            os.replace(there + ".part", there)
        seen[name] = {"is": now, "day": str(today)}
    for name, was in list(seen.items()):
        if (today - dt.date.fromisoformat(was["day"])).days > GONE_FOR:
            try:
                os.remove(os.path.join(home, *name.split("/")))
            except FileNotFoundError:
                pass
            del seen[name]
    _save(listing, json.dumps(seen).encode())
    return len(here)


# ---------------------------------------------------------------- how it went

def status():
    try:
        got = safefile.read(STATUS)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def says(now=None):
    """(fine or not, or None if it's never run, what to say) for the settings page."""
    got, now = status(), now or time.time()
    if not got:
        return None, "Not set up"
    good = got.get("good")
    if got.get("why"):
        return False, got["why"]
    if not good or now - good > LATE:
        return False, "Hasn't run since %s" % dt.datetime.fromtimestamp(good).strftime("%b %-d") if good else "Hasn't run"
    return True, dt.datetime.fromtimestamp(good).strftime("%a %-I:%M %p")


def run(now=None):
    """Do it. Returns (whether it worked, what to say)."""
    now = now or time.time()
    today, why, said = dt.date.fromtimestamp(now), "", ""
    try:
        at = folder()
        files, shots = save_settings(at, today), save_pictures(at, today)
        said = "Backed up %d settings files and %d pictures to %s" % (files, shots, at)
    except Trouble as e:
        why = str(e)
    except OSError as e:
        print("backup: %r" % e, file=sys.stderr)
        why = "The drive is full" if e.errno == 28 else "The drive stopped answering"
    safefile.write(STATUS, {"at": now, "why": why, "good": status().get("good") if why else now})
    return not why, why or said


# ---------------------------------------------------------------- going back

def restore(day=None):
    """Put one night's settings, and the pictures, back where they go. Anything
    already there is kept beside it, ending in .before."""
    at = folder()
    have = dict(nights(at))
    if not have or day and dt.date.fromisoformat(day) not in have:
        raise Trouble("There's no backup from %s" % day if day else "There's no backup there yet")
    day = dt.date.fromisoformat(day) if day else max(have)
    homes, done = {"board": HERE, "data": DATA_DIR, "home": USER_HOME}, 0
    for name, blob in read(have[day]).items():
        kind, _, base = name.partition("/")
        if kind not in homes or os.path.basename(base) != base:
            continue
        path = os.path.join(homes[kind], base)
        os.makedirs(homes[kind], exist_ok=True)
        if os.path.exists(path):
            os.replace(path, path + ".before")
        with open(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o644 if kind == "data" else 0o600), "wb") as f:
            f.write(blob)
        done += 1
    shots = 0
    for name, home in (("photos", os.path.join(DATA_DIR, "photos")), ("wall", os.path.join(DATA_DIR, "wall")),
                       ("guests", os.path.join(HERE, "guest_photos", "saved"))):
        there = os.path.join(at, "pictures", name)
        for top, _, files in os.walk(there):
            for f in files:
                path = os.path.join(home, os.path.relpath(os.path.join(top, f), there))
                if not f.endswith(".part") and (f == "index.json" or not os.path.exists(path)):
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    if os.path.exists(path):
                        os.replace(path, path + ".before")
                    shutil.copyfile(os.path.join(top, f), path)
                    shots += 1
    return "Put back %d settings files from %s, and %d pictures" % (done, day.strftime("%b %-d"), shots)


def main(args):
    try:
        if args[:1] == ["--list"]:
            print("\n".join(str(day) for day, _ in nights(folder())) or "Nothing yet")
        elif args[:1] == ["--restore"]:
            print(restore(*args[1:2]))
            print("Now run: sudo systemctl restart pixoo control ticker guest")
        else:
            worked, said = run()
            print(said)
            return 0 if worked else 1
    except (Trouble, ValueError) as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
