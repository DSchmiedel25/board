#!/usr/bin/env python3
"""
timelapse.py — photos from a camera at home, a video of each day, and one of the whole thing.

Runs as its own service, so nothing on the displays waits for it. go2rtc, a
separate program timelapse.sh sets up, talks to the camera and hands over one
picture at a time. Photos and videos go in ROOT. Jellyfin can show the videos
folder as a library. The panel's page is timelapsepage.py.
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import safefile
from sundown import is_dark

ROOT = Path(os.environ.get("TIMELAPSE_DIR", "/srv/timelapse"))
FRAME = "http://127.0.0.1:11984/api/frame.jpeg?src=camera"     # go2rtc, which only this Pi can reach
DAY = re.compile(r"\d{4}-\d\d-\d\d")
USUAL = {"on": True, "daylight": True, "every_min": 1, "photo_days": 30}
LIMITS = {"every_min": (1, 60), "photo_days": (1, 3650)}
LONG = {"all": "Whole time lapse", "noon": "One photo a day"}      # the long videos, by what Jellyfin calls them
TWILIGHT = dt.timedelta(minutes=45)   # of dawn and dusk to include
FPS = 24
SHORT = 3 * FPS                       # a day with fewer photos than this doesn't get a video by itself
ROOM = 0.10                           # the drive runs the whole Pi, so stop well before it's full
PATIENCE, REST = 3, 300               # after this many misses in a row, wait, in case it's the password and the camera locks us out


class Trouble(Exception):
    """What went wrong, in plain words."""


def settings():
    try:
        got = safefile.read(str(ROOT / "settings.json"))
    except (OSError, ValueError):
        got = {}
    return {**USUAL, **{k: v for k, v in got.items() if k in USUAL}}


def change(form):
    """Save what the page sent. Returns what's wrong with it, or ''."""
    new = {"on": "on" in form, "daylight": "daylight" in form}
    for k, (low, high) in LIMITS.items():
        v = str(form.get(k, ""))
        if not (v.isascii() and v.isdigit() and low <= int(v) <= high):
            return "Use a whole number from %d to %d." % (low, high)
        new[k] = int(v)
    safefile.write(str(ROOT / "settings.json"), new)
    return ""


def light(now):
    return any(not is_dark(now + x) for x in (-TWILIGHT, dt.timedelta(0), TWILIGHT))


def finished(day, now, conf):
    """Whether a day has all the photos it's going to get."""
    if day != now.strftime("%Y-%m-%d"):
        return day < now.strftime("%Y-%m-%d")
    return conf["daylight"] and now.hour >= 12 and not light(now)


def grab(url=FRAME):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            jpg = r.read(20_000_000)
    except urllib.error.HTTPError:
        raise Trouble("The camera isn't answering.") from None
    except OSError as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            raise Trouble("The camera isn't answering.") from None
        raise Trouble("The camera reader isn't running.") from None
    if not jpg:               # go2rtc sends an empty success for a camera that's gone and for a refused password
        raise Trouble("The camera isn't answering, or its password is wrong.")
    if jpg[:2] != b"\xff\xd8" or jpg[-2:] != b"\xff\xd9":
        raise Trouble("The camera sent a broken photo.")
    return jpg


def photos(day):
    return sorted((ROOT / "photos" / day).glob("*.jpg"))


def film(day):
    return ROOT / "videos" / (LONG.get(day, day) + ".mp4")


def picked(which):
    """The photos a long video is made of: every one, or the one nearest noon each day."""
    out = []
    for folder in sorted((ROOT / "photos").glob("*")):
        if DAY.fullmatch(folder.name):
            got = photos(folder.name)
            if which == "noon":
                off = lambda p: abs(int(p.stem[-6:-4]) * 60 + int(p.stem[-4:-2]) - 720)
                got = [p for p in sorted(got, key=off)[:1] if off(p) <= 180]
            out += got
    return out


def long():
    """How the long videos stand."""
    out = {}
    for which in LONG:
        got, f = picked(which), film(which)
        s = f.stat() if f.exists() else None
        out[which] = {"photos": len(got), "since": got[0].parent.name if got else None, "video": bool(s),
                      "mb": round(s.st_size / 1e6, 1) if s else None, "made": s.st_mtime if s else None}
    return out


def days():
    """Every day with photos or a video, newest first."""
    out = {}
    blank = lambda day: {"day": day, "photos": 0, "video": False, "mb": None, "made": None}
    for x in (ROOT / "photos").glob("*"):
        if DAY.fullmatch(x.name):
            n = len(photos(x.name))
            if n:
                out.setdefault(x.name, blank(x.name))["photos"] = n
    for x in (ROOT / "videos").glob("*.mp4"):
        if DAY.fullmatch(x.stem):
            s = x.stat()
            out.setdefault(x.stem, blank(x.stem)).update(video=True, mb=round(s.st_size / 1e6, 1), made=s.st_mtime)
    return sorted(out.values(), key=lambda d: d["day"], reverse=True)


def make_video(day):
    """A day's video, or a long one. Every photo so far can take the Pi an hour or more once there's a year of them."""
    frames = ROOT / "photos" / day
    tmp = ROOT / (day + ".part")      # outside the videos folder, so Jellyfin never sees half of one
    # A fixed size, so a day still works when the camera was swapped halfway through
    size = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:-1:-1,format=yuv420p"
    try:
        if day in LONG:                   # ffmpeg reads one folder, so line them up in one
            frames = ROOT / "lined-up"
            shutil.rmtree(frames, ignore_errors=True)
            frames.mkdir()
            for i, p in enumerate(picked(day)):
                (frames / ("%07d.jpg" % i)).symlink_to(p)
        r = subprocess.run(["nice", "-n", "15", "ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", str(FPS),
                            "-pattern_type", "glob", "-i", str(frames / "*.jpg"), "-vf", size,
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", "2",
                            "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                           capture_output=True, text=True, timeout=12 * 3600)
        if r.returncode or not tmp.exists() or not tmp.stat().st_size:
            print("video for %s failed: %s" % (day, r.stderr[-300:]), flush=True)
            raise Trouble("Couldn't make the video.")
        tmp.replace(film(day))
    except (OSError, subprocess.TimeoutExpired):
        raise Trouble("Couldn't make the video.") from None
    finally:
        tmp.unlink(missing_ok=True)
        if day in LONG:
            shutil.rmtree(ROOT / "lined-up", ignore_errors=True)


def delete(day):
    """A day's video and the photos it came from, so it isn't made again."""
    film(day).unlink(missing_ok=True)
    shutil.rmtree(ROOT / "photos" / day, ignore_errors=True)


def write(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def status():
    """How it's going, or {} if it was never set up."""
    try:
        return json.loads((ROOT / "status.json").read_text())
    except (OSError, ValueError):
        return {}


def room():
    d = shutil.disk_usage(ROOT)
    return d.free / d.total > ROOM


class Lapse:
    def __init__(self, take=grab):
        self.take = take
        for x in ("photos", "videos"):
            (ROOT / x).mkdir(parents=True, exist_ok=True)
        for x in (*ROOT.glob("*.part"), *ROOT.glob("*.jpg.tmp"), *ROOT.glob("photos/*/*.tmp")):
            x.unlink(missing_ok=True)           # from a pulled plug
        self.s = {"ok_at": status().get("ok_at"), "error": None, "making": None, "video_error": None, "tried": 0}
        self.slot, self.wait_until, self.chores_at, self.misses = None, 0.0, 0.0, 0
        self.failed = {}                        # day -> photos it had when its video couldn't be made
        self.maker, self.why = None, None
        self.say()

    def say(self, **new):
        self.s.update(new)
        write(ROOT / "status.json", json.dumps(self.s).encode())

    def photo(self, now, keep):
        tried = self.s["tried"] + 1
        try:
            if not room():
                raise Trouble("The drive is getting full, so photos have stopped.")
            jpg = self.take()
            if keep:
                folder = ROOT / "photos" / now.strftime("%Y-%m-%d")
                folder.mkdir(exist_ok=True)
                # Seconds since 1970 sort correctly through the repeated hour in November
                write(folder / ("%d-%s.jpg" % (now.timestamp(), now.strftime("%H%M%S"))), jpg)
            write(ROOT / "latest.jpg", jpg)
            self.misses = 0
            self.say(ok_at=now.timestamp(), error=None, tried=tried)
        except (Trouble, OSError) as e:
            self.misses += 1
            if self.misses >= PATIENCE:
                self.wait_until = time.monotonic() + REST
            self.say(error=str(e) if isinstance(e, Trouble) else "Couldn't save the photo.", tried=tried)

    def start_video(self, day):
        n = len(picked(day) if day in LONG else photos(day))
        if not n or self.s["making"]:
            return
        self.why = None

        def work():
            try:
                make_video(day)
                self.failed.pop(day, None)
            except Trouble as e:
                self.why, self.failed[day] = str(e), n
        self.say(making=day, video_error=None)
        self.maker = threading.Thread(target=work, daemon=True)
        self.maker.start()

    def chores(self, now, conf):
        """Make the videos that are due, then clear out old photos. Videos are never deleted."""
        oldest = (now - dt.timedelta(days=conf["photo_days"])).strftime("%Y-%m-%d")
        for d in reversed(days()):
            day = d["day"]
            if not d["photos"]:
                continue
            if finished(day, now, conf) and (d["photos"] >= SHORT or d["video"]) and (not d["video"] or photos(day)[-1].stat().st_mtime > d["made"]) \
                    and self.failed.get(day) != d["photos"]:
                self.start_video(day)
            elif day < oldest and self.s["making"] != day:
                shutil.rmtree(ROOT / "photos" / day, ignore_errors=True)

    def step(self, now=None):
        now = now or dt.datetime.now().astimezone()
        if self.s["making"] and not self.maker.is_alive():
            self.say(making=None, video_error=self.why)
        conf, ask, want = settings(), ROOT / "ask-photo", ROOT / "ask-video"
        if ask.exists():
            ask.unlink(missing_ok=True)
            self.photo(now, keep=False)
        if want.exists() and not self.s["making"]:
            day = want.read_text().strip()
            want.unlink(missing_ok=True)
            if day in LONG or DAY.fullmatch(day):
                self.start_video(day)
        slot = int(now.timestamp() // (conf["every_min"] * 60))
        if slot != self.slot:
            self.slot = slot
            if conf["on"] and time.monotonic() >= self.wait_until and (light(now) or not conf["daylight"]):
                self.photo(now, keep=True)
        if time.monotonic() >= self.chores_at:
            self.chores_at = time.monotonic() + 300
            self.chores(now, conf)


if __name__ == "__main__":
    lapse = Lapse()
    print("time lapse, saving in %s" % ROOT, flush=True)
    while True:
        try:
            lapse.step()
        except Exception as e:
            print("step: %r" % e, flush=True)
            time.sleep(10)
        time.sleep(2)
