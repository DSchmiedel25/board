"""
backup.py — a nightly copy of what can't be downloaded again.

    python3 backup.py               # do it now, and say how it went
    python3 backup.py --list        # what there is to go back to
    python3 backup.py --restore     # put the newest back, on a fresh card
    python3 backup.py --restore 2026-12-28

It's put together in a folder here, then sent to BACKUP_TO, set in
local_config.py: another computer to reach over SSH ("name@computer.local"), or
a drive plugged in here ("/mnt/stick"). Settings are one small file a night: two
weeks of those, and the first of each month for a year. Pictures are one copy,
and one that's been deleted here goes from there a month later. Guests' photos
only go if they were kept, since the rest are promised to be gone in a day.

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
FOLDER = "board-backup"
STAGE = os.path.join(USER_HOME, "." + FOLDER)      # where it's put together
NIGHTS, MONTHS, GONE_FOR = 14, 12, 30          # GONE_FOR is days
LATE = 3 * 86400                               # this long without one is worth saying
BOARD = ("local_config.py", "guests.json")
DATA = ("sign.json", "screens.json", "layout.json", "feeds.json", "last_podium.json", "last_race_fields.json")


class Trouble(Exception):
    """Why there was no backup, in words for the settings page."""


# ---------------------------------------------------------------- where

SSH = "ssh -i %s/.ssh/board_backup -o BatchMode=yes -o ConnectTimeout=20" % USER_HOME


def _call(*words):
    """Run it, or raise Trouble saying why in plain words."""
    try:
        got = subprocess.run(words, capture_output=True, text=True, timeout=1500)
    except subprocess.TimeoutExpired:
        raise Trouble("The other end was too slow") from None
    except OSError:
        raise Trouble("%s isn't installed on the Pi" % words[0]) from None
    if got.returncode:
        print(got.stderr.strip()[-600:], file=sys.stderr)
        raise Trouble("It didn't accept the Pi's key" if "ermission denied (" in got.stderr else
                      "The Pi doesn't know that computer yet" if "ost key verification" in got.stderr else
                      "The drive is full" if "No space left" in got.stderr else
                      "Can't reach the computer it goes to" if got.returncode == 255 or "onnection" in got.stderr
                      or "resolve hostname" in got.stderr else "The copy didn't go through")


def _there():
    """Where it's sent, as rsync wants it, once it's there to be sent to."""
    if BACKUP_TO.startswith("/"):
        if not os.path.ismount(BACKUP_TO):     # or it would only fill the Pi's own card
            raise Trouble("The backup drive isn't connected")
        at = os.path.join(BACKUP_TO, FOLDER)
        os.makedirs(at, exist_ok=True)
        return at + "/"
    _call(*SSH.split(), BACKUP_TO, "mkdir -p -m 700 " + FOLDER)
    return "%s:%s/" % (BACKUP_TO, FOLDER)


def folder():
    """(the folder here, where it goes). A new card has nothing here, so it
    first gets what's there. Sending makes the two the same, and an empty one
    must never be what's sent."""
    if not BACKUP_TO:
        raise Trouble("Not set up")
    there = _there()
    os.makedirs(STAGE, mode=0o700, exist_ok=True)
    known = os.path.join(STAGE, "goes-to")
    try:
        with open(known) as f:
            same = f.read() == there
    except OSError:
        same = False
    if not same:
        _call("rsync", "-rt", "-e", SSH, "--exclude=goes-to", there, STAGE + "/")
        with open(known, "w") as f:
            f.write(there)
    return STAGE, there


def send(there):
    _call("rsync", "-rt", "--delete", "-e", SSH, "--exclude=goes-to", "--exclude=*.part", STAGE + "/", there)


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


def _keep(path, there):
    """The same file under a second name takes no room. Lists get rewritten, so
    those are copied."""
    for old in (there + ".part", there):
        if os.path.exists(old):
            os.remove(old)
    try:
        if path.endswith(".json"):
            raise OSError
        os.link(path, there)
    except OSError:
        shutil.copy2(path, there + ".part")
        os.replace(there + ".part", there)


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
            _keep(path, there)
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
    if not got or not BACKUP_TO:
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
        at, there = folder()
        files, shots = save_settings(at, today), save_pictures(at, today)
        send(there)
        said = "Backed up %d settings files and %d pictures to %s" % (files, shots, there)
    except Trouble as e:
        why = str(e)
    except OSError as e:
        print("backup: %r" % e, file=sys.stderr)
        why = "The Pi's card is full" if e.errno == 28 else "The Pi couldn't put it together"
    safefile.write(STATUS, {"at": now, "why": why, "good": status().get("good") if why else now})
    return not why, why or said


# ---------------------------------------------------------------- going back

def restore(day=None):
    """Put one night's settings, and the pictures, back where they go. Anything
    already there is kept beside it, ending in .before."""
    at, there = folder()
    _call("rsync", "-rt", "-e", SSH, "--exclude=goes-to", there, at + "/")        # what's there is what counts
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
            print("\n".join(str(day) for day, _ in nights(folder()[0])) or "Nothing yet")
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
