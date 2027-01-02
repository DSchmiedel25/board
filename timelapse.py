#!/usr/bin/env python3
"""
timelapse.py — photos from a camera at home, and videos of them: a day, a week, a month, a year or all of it.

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
PICK = {"day": 1, "week": 10, "month": 30, "year": 30, "noon": 30}     # what can be picked, and the minutes between photos each needs
USUAL = {"on": True, "daylight": True, "hide_name": True, "make": list(PICK)}
KEEP = 400                            # days of photos, so a whole year is there when it ends. Not tied to what's picked: unticking one can't delete anything
EVERY = {"w": 10, "m": 30, "y": 30, "all": 30}        # minutes between the photos a longer video uses, so a month isn't half an hour long
TWILIGHT = dt.timedelta(minutes=45)   # of dawn and dusk to include
HOURS = (8, 16)                       # month and year videos only use these, which are light here all year, so every day matches
NAME_AT = "delogo=x=12:y=48:w=224:h=42"   # where the camera writes its name, under the time, in a 1920x1080 picture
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
    conf = {**USUAL, **{k: v for k, v in got.items() if k in USUAL}}
    conf["make"] = [k for k in PICK if k in conf["make"]] or list(PICK)
    return conf


def change(form):
    """Save what the page sent. Returns what's wrong with it, or ''."""
    make = [k for k in PICK if "make_" + k in form]
    if not make:
        return "Pick at least one time lapse."
    safefile.write(str(ROOT / "settings.json"), {"on": "on" in form, "daylight": "daylight" in form,
                                                    "hide_name": "hide_name" in form, "make": make})
    return ""


def every(conf):
    """Minutes between photos: as often as the busiest video picked needs."""
    return min(PICK[k] for k in conf["make"])


def due(now, conf):
    """Whether this is a time of day to take photos."""
    if conf["make"] == ["noon"]:
        return 11 <= now.hour < 13        # a few tries, in case one is missed
    return light(now) or not conf["daylight"]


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


# Every video has a key: 2027-01-05, w2027-01-03 (the week from that Sunday), m2027-01, y2027,
# all (every half hour since the start) or noon (one photo a day since the start).
FILES = ((r"(\d{4}-\d\d-\d\d)", "%s", ""), (r"Week of (\d{4}-\d\d-\d\d)", "Week of %s", "w"),
         (r"Month (\d{4}-\d\d)", "Month %s", "m"), (r"Year (\d{4})", "Year %s", "y"),
         (r"(Whole time lapse)", "Whole time lapse", "all"), (r"(One photo a day)", "One photo a day", "noon"))
KEY = re.compile(r"w?\d{4}-\d\d-\d\d|m\d{4}-\d\d|y\d{4}|all|noon")
KINDS = ("day", "week", "month", "year", "all")


def kind(key):
    return {"w": "week", "m": "month", "y": "year", "a": "all", "n": "all"}.get(key[0], "day")


def film(key):
    """Where a video goes, under a name that reads well in Jellyfin."""
    lead = key if key in ("all", "noon") else key[0] if key[0] in "wmy" else ""
    name = next(f for _, f, k in FILES if k == lead)
    return ROOT / "videos" / ((name % key[len(lead):] if "%s" in name else name) + ".mp4")


def key_of(stem):
    for want, _, lead in FILES:
        m = re.fullmatch(want, stem)
        if m:
            return lead if lead in ("all", "noon") else lead + m[1]


def keys_for(day):
    """Every video a day's photos belong in."""
    d = dt.date.fromisoformat(day)
    return [day, "w%s" % (d - dt.timedelta(days=(d.weekday() + 1) % 7)), "m" + day[:7], "y" + day[:4], "all", "noon"]


def over(key, now, conf):
    """Whether a video has all the photos it's going to get."""
    today = now.strftime("%Y-%m-%d")
    if kind(key) == "day":
        return finished(key, now, conf)
    return kind(key) != "all" and key not in keys_for(today) and keys_for(today)[KINDS.index(kind(key))] > key


def wanted(key, conf):
    """Whether a video is one that's picked. The one since the start goes with the year."""
    return {"all": "year", "noon": "noon"}.get(key, kind(key)) in conf["make"]


def choose(key, got):
    """Which of one day's photos a video uses."""
    if key == "noon":
        off = lambda p: abs(int(p[-10:-8]) * 60 + int(p[-8:-6]) - 720)
        return [p for p in sorted(got, key=off)[:1] if off(p) <= 180]
    gap = EVERY.get(key if key == "all" else key[0])
    if not gap:
        return got
    if kind(key) != "week":
        got = [p for p in got if HOURS[0] <= int(p[-10:-8]) < HOURS[1]]
    slots = {}
    for p in got:
        slots.setdefault(int(p.split("-")[0]) // (gap * 60), p)
    return list(slots.values())


def days():
    return sorted(x.name for x in (ROOT / "photos").glob("*") if DAY.fullmatch(x.name))


def picked(key):
    """The photos a video is made of, in order."""
    out = []
    for day in days():
        if key in keys_for(day):
            out += [ROOT / "photos" / day / p for p in choose(key, [x.name for x in photos(day)])]
    return out


_counted = {}


def count(day):
    """How many photos each video gets from a day, when its folder last changed, and one to show for it. Remembered until
    the folder changes, since a year at one a minute is 300,000 files."""
    at = (ROOT / "photos" / day).stat().st_mtime_ns
    was = _counted.get((ROOT, day))
    if not was or was[0] != at:
        got = [x.name for x in photos(day)]
        was = _counted[ROOT, day] = (at, {k: len(choose(k, got)) for k in keys_for(day)}, at / 1e9,
                                         (choose("noon", got) or got[-1:] or [None])[0])
    return was[1:]


def videos(now, conf):
    """Every video there is, or could be from what's picked, newest first within its kind."""
    out = {}
    blank = lambda k: {"key": k, "kind": kind(k), "photos": 0, "since": None, "last": 0, "over": over(k, now, conf),
                       "video": False, "mb": None, "made": None}
    for day in days():
        try:
            each, last, _ = count(day)
        except OSError:
            continue
        for k, n in each.items():
            if n and wanted(k, conf):
                v = out.setdefault(k, blank(k))
                v.update(photos=v["photos"] + n, since=v["since"] or day, last=max(v["last"], last))
    for x in (ROOT / "videos").glob("*.mp4"):
        k = key_of(x.stem)
        if k:
            st = x.stat()
            out.setdefault(k, blank(k)).update(video=True, mb=round(st.st_size / 1e6, 1), made=st.st_mtime)
    return sorted(sorted(out.values(), key=lambda v: v["key"], reverse=True), key=lambda v: (KINDS.index(v["kind"]), v["key"] == "noon"))


def make_video(key):
    """The longest ones can take the Pi an hour or more."""
    frames = ROOT / "lined-up"            # ffmpeg reads one folder, so line them up in one
    tmp = ROOT / "making.part"      # outside the videos folder, so Jellyfin never sees half of one
    # A fixed size, so a day still works when the camera was swapped halfway through
    size = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:-1:-1,format=yuv420p"
    if settings()["hide_name"]:           # filled in from what's around it. The photos keep it
        size += "," + NAME_AT
    try:
        shutil.rmtree(frames, ignore_errors=True)
        frames.mkdir()
        for i, p in enumerate(p for p in picked(key) if whole(p)):
            (frames / ("%07d.jpg" % i)).symlink_to(p)
        r = subprocess.run(["nice", "-n", "15", "ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", str(FPS),
                            "-pattern_type", "glob", "-i", str(frames / "*.jpg"), "-vf", size,
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", "2",
                            "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                           capture_output=True, text=True, timeout=12 * 3600)
        if r.returncode or not tmp.exists() or not tmp.stat().st_size:
            print("video for %s failed: %s" % (key, r.stderr[-300:]), flush=True)
            raise Trouble("Couldn't make the video.")
        tmp.replace(film(key))
    except (OSError, subprocess.TimeoutExpired):
        raise Trouble("Couldn't make the video.") from None
    finally:
        tmp.unlink(missing_ok=True)
        shutil.rmtree(frames, ignore_errors=True)


def delete_day(day):
    """A day's video and its photos."""
    film(day).unlink(missing_ok=True)
    shutil.rmtree(ROOT / "photos" / day, ignore_errors=True)


def whole(path):
    """Whether a photo was saved to the end. A power cut can leave half of one, and ffmpeg ends the video there."""
    try:
        with open(path, "rb") as f:
            start = f.read(2)
            f.seek(-2, os.SEEK_END)
            return start == b"\xff\xd8" and f.read(2) == b"\xff\xd9"
    except OSError:
        return False


def clock_ok(at=Path("/run/systemd/timesync")):
    """The Pi has no clock of its own, so after a power cut it's wrong until it's been online."""
    return not at.is_dir() or (at / "synchronized").exists()


def write(path, data, sure=False):
    """sure: wait until it's really on the drive."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        if sure:
            f.flush()
            os.fsync(f.fileno())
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
        for day in days()[-2:]:
            for x in photos(day):
                if not whole(x):
                    x.unlink(missing_ok=True)
        self.s = {"ok_at": status().get("ok_at"), "error": None, "making": None, "video_error": None, "tried": 0}
        self.slot, self.wait_until, self.chores_at, self.misses = None, 0.0, 0.0, 0
        self.failed = {}                        # day -> photos it had when its video couldn't be made
        self.maker, self.why = None, None
        try:
            self.done = json.loads((ROOT / "done.json").read_text())
        except (OSError, ValueError):
            self.done = {}                      # video -> when it was last made, even if it's been deleted since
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
                write(folder / ("%d-%s.jpg" % (now.timestamp(), now.strftime("%H%M%S"))), jpg, sure=True)
            write(ROOT / "latest.jpg", jpg)
            self.misses = 0
            self.say(ok_at=now.timestamp(), error=None, tried=tried)
        except (Trouble, OSError) as e:
            self.misses += 1
            if self.misses >= PATIENCE:
                self.wait_until = time.monotonic() + REST
            self.say(error=str(e) if isinstance(e, Trouble) else "Couldn't save the photo.", tried=tried)

    def start_video(self, day):
        n = len(picked(day))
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
        """Make a video that's due, or if none are, clear out old photos. Videos are never deleted.
        One that was deleted, here or in Jellyfin, is only made again by itself if it has new photos."""
        got = videos(now, conf)
        done = {**self.done, **{v["key"]: v["made"] for v in got if v["video"]}}
        if done != self.done:
            self.done = done
            write(ROOT / "done.json", json.dumps(done).encode())
        for v in reversed(got):
            if v["over"] and v["photos"] and wanted(v["key"], conf) and (v["photos"] >= SHORT or v["video"]) and \
                    v["last"] > done.get(v["key"], 0) and self.failed.get(v["key"]) != v["photos"]:
                self.start_video(v["key"])
                return
        oldest = (now - dt.timedelta(days=KEEP)).strftime("%Y-%m-%d")
        for day in days():
            if day < oldest and not self.s["making"]:
                shutil.rmtree(ROOT / "photos" / day, ignore_errors=True)

    def step(self, now=None):
        now = now or dt.datetime.now().astimezone()
        if self.s["making"] and not self.maker.is_alive():
            self.say(making=None, video_error=self.why)
            self.chores_at = 0.0          # there may be another
        conf, ask, want = settings(), ROOT / "ask-photo", ROOT / "ask-video"
        if ask.exists():
            ask.unlink(missing_ok=True)
            self.photo(now, keep=False)
        if want.exists() and not self.s["making"]:
            day = want.read_text().strip()
            want.unlink(missing_ok=True)
            if KEY.fullmatch(day):
                self.start_video(day)
        slot = int(now.timestamp() // (every(conf) * 60))
        if slot != self.slot:
            self.slot = slot
            if conf["on"] and time.monotonic() >= self.wait_until and due(now, conf):
                if clock_ok():
                    self.photo(now, keep=True)
                else:
                    self.say(error="Waiting for the internet, to get the right time.")
        if time.monotonic() >= self.chores_at and clock_ok():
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
