"""
guestphotos.py — pictures and short clips guests send for the Pixoo.

They're kept apart from the owner's own, in guest_photos/ beside this file:
DATA_DIR is served to the whole network by nginx, and these aren't for that.
Each is deleted a day after it arrives unless the owner saves it.

    waiting/   to be looked at first, for guests set up that way
    shown/     on the Pixoo, for a day
    saved/     on the Pixoo for good

The browser does the cropping, so only a finished 64x64 PNG is ever accepted.
It's drawn again here before it's stored, so nothing else in the file survives.
A clip arrives as bare dots, 64x64 for each frame, with no file to open at all.
It's stored as a PNG that moves.
"""

import io
import os
import re
import secrets
import time

HOME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guest_photos")
WAITING, SHOWN, SAVED = STATES = ("waiting", "shown", "saved")
KEPT = 24 * 3600                      # seconds
MAX_BYTES = 40000                     # 64x64 can't need more
FRAME, FPS, MOST_FRAMES = 64 * 64 * 3, 8, 60          # the Pixoo holds 60, so 7.5 seconds
MAX_CLIP = FRAME * MOST_FRAMES
MOST = 50                             # from one guest in a day
NAME = re.compile(r"(\d{13})-[0-9a-f]{16}\.png")


def path(state, name):
    """Where a photo is, or None if that isn't the name of one."""
    ok = state in STATES and NAME.fullmatch(name or "")
    return os.path.join(HOME, state, name) if ok else None


def listing(state, now=None):
    """Names, oldest first. Any that have had their day are deleted here."""
    now, out = now or time.time(), []
    try:
        names = sorted(os.listdir(os.path.join(HOME, state)))
    except OSError:
        return out
    for name in names:
        m = NAME.fullmatch(name)
        if not m:
            continue
        if state != SAVED and now - int(m.group(1)) / 1000 >= KEPT:
            delete(state, name)
        else:
            out.append(name)
    return out


def paths(now=None):
    """Every one the Pixoo may show."""
    return [path(state, name) for state in (SAVED, SHOWN) for name in listing(state, now)]


def about(state, name):
    """(whose link sent it, when)."""
    from PIL import Image
    try:
        with Image.open(path(state, name), formats=["PNG"]) as img:
            return str(img.info.get("From") or "")[:30], float(img.info.get("Sent") or 0)
    except (OSError, ValueError, SyntaxError, TypeError, AttributeError):
        return "", 0


def hours_left(name, now=None):
    return max(0, KEPT - ((now or time.time()) - int(name[:13]) / 1000)) / 3600


def read(blob):
    """The picture, or None if it isn't exactly what the page makes."""
    from PIL import Image
    if not 0 < len(blob) <= MAX_BYTES:
        return None
    try:
        with Image.open(io.BytesIO(blob), formats=["PNG"]) as img:
            if img.size != (64, 64):          # checked before any of it is unpacked
                return None
            return Image.frombytes("RGB", (64, 64), img.convert("RGB").tobytes())
    except Exception:                         # a broken file can fail in many ways
        return None


def read_clip(blob):
    """Its frames, or None if it isn't a whole number of them."""
    from PIL import Image
    n, over = divmod(len(blob), FRAME)
    if over or not 2 <= n <= MOST_FRAMES:
        return None
    return [Image.frombytes("RGB", (64, 64), blob[i * FRAME:(i + 1) * FRAME]) for i in range(n)]


def full(who, now=None):
    return sum(about(state, name)[0] == who for state in (WAITING, SHOWN) for name in listing(state, now)) >= MOST


def keep(img, who, state, now=None):
    """img is a picture, or a clip's frames."""
    from PIL.PngImagePlugin import PngInfo
    note = PngInfo()
    now = now or time.time()
    note.add_itxt("From", who)
    note.add_itxt("Sent", "%d" % now)
    name = "%013d-%s.png" % (now * 1000, secrets.token_hex(8))
    os.makedirs(os.path.join(HOME, state), mode=0o700, exist_ok=True)
    at = path(state, name)
    if isinstance(img, list):
        img[0].save(at + ".tmp", format="PNG", pnginfo=note, save_all=True, append_images=img[1:],
                    duration=1000 // FPS, loop=0)
    else:
        img.save(at + ".tmp", format="PNG", pnginfo=note)
    os.replace(at + ".tmp", at)               # never half a picture
    return name


def move(name, before, after, now=None):
    """Put one up, or keep it. Its day starts when it goes up."""
    old = path(before, name)
    if not old or not os.path.exists(old):
        return "That photo is already gone."
    new = "%013d%s" % ((now or time.time()) * 1000, name[13:]) if after == SHOWN else name
    os.makedirs(os.path.join(HOME, after), mode=0o700, exist_ok=True)
    os.replace(old, path(after, new))
    return ""


def delete(state, name):
    at = path(state, name)
    try:
        if at:
            os.remove(at)
    except OSError:
        pass                                  # gone is gone
    return ""
