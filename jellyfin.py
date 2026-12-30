"""
jellyfin.py — turn the Jellyfin API into the fields the Pixoo screens need.

Two endpoints, both on the local server, so polling them is nearly free:

  /Sessions        who is connected, and what (if anything) is playing
  /Items/Counts    library totals

Artwork comes from /Items/{id}/Images/Primary with fillWidth/fillHeight, so
the server does the crop. Scaling a 2:3 poster into a 64x64 panel ourselves
either letterboxes it into a stripe or squashes the faces.

Counts barely move; sessions move by the second. They're cached separately
for that reason — see COUNTS_TTL.
"""

import colorsys
import io
import math
import time

import requests

TIMEOUT = 6
COUNTS_TTL = 300          # seconds; a library scan is the only thing that moves it

_counts_cache = ({}, 0.0)
_art_cache = (None, None)  # (item_id, PIL image)
trouble = ""               # why the last look at what's playing failed, for the settings page


# ---------------------------------------------------------------- transport

def _get(base, key, path, raw=False, wait=TIMEOUT):
    r = requests.get(base.rstrip("/") + path,
                     # Jellyfin 12 turned the older X-Emby-Token off. This works on 10 too.
                     headers={"Authorization": 'MediaBrowser Token="%s"' % key},
                     timeout=wait)
    r.raise_for_status()
    return r.content if raw else r.json()


def sessions(base, key):
    """Every failure here is a blank screen, not a crash — the board is
    allowed to be wrong for five seconds, never allowed to stop. trouble says why."""
    global trouble
    try:
        d = _get(base, key, "/Sessions")
        trouble = ""
        return d if isinstance(d, list) else []
    except requests.HTTPError as e:
        code = e.response.status_code
        trouble = "Key not accepted" if code in (401, 403) else "Starting up" if code == 503 else "Error %d" % code
    except Exception:
        trouble = "No answer"
    return []


def counts(base, key, now=None):
    global _counts_cache
    now = now or time.time()
    cached, at = _counts_cache
    if cached and now - at < COUNTS_TTL:
        return cached
    try:
        d = _get(base, key, "/Items/Counts") or {}
        _counts_cache = (d, now)
        return d
    except Exception:
        return cached          # last good numbers beat zeros


def lay_out(src, size=64, clear=None):
    """See poster()."""
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    clear = size if clear is None else clear
    back = ImageOps.fit(src, (size, size), Image.LANCZOS)
    back = back.filter(ImageFilter.GaussianBlur(size // 14 or 1))
    back = ImageEnhance.Brightness(back).enhance(0.45)
    back = ImageEnhance.Color(back).enhance(1.35)

    front = src.copy()
    front.thumbnail((size, clear), Image.LANCZOS)
    back.paste(front, ((size - front.width) // 2,
                       (clear - front.height) // 2))
    return back


def cover(src, size=64):
    """All of it, just big enough to fill the screen, so one side runs past the
    edge. The Pixoo glides along that side."""
    from PIL import Image, ImageOps
    k = size / min(src.size)
    # Nothing longer than two and a half screens. That's a banner, not a poster.
    w, h = (min(round(n * k), size * 5 // 2) for n in src.size)
    return ImageOps.fit(src, (max(size, w), max(size, h)), Image.LANCZOS)


def poster(base, key, item_id, size=64, clear=None, whole=False):
    """The whole poster, fitted, on a blurred fill of itself.

    Asking Jellyfin for a square crop of a 2:3 poster throws away the top and
    bottom and leaves you with whatever happened to be in the middle band —
    usually an unrecognisable close-up. So the full poster comes down at
    natural aspect, gets scaled to fit, and the leftover width is filled with
    a blurred, darkened copy rather than dead panel.

    `clear` is the height not covered by the text strip. The poster is fitted
    into that band so its own title block isn't hidden under ours, while the
    blurred fill still runs the full panel.

    whole gives cover() instead.

    Cached on item id: the same poster stays up for a whole dwell, and
    Jellyfin re-encodes the image on every request.
    """
    clear = size if clear is None else clear
    global _art_cache
    if not item_id:
        return None
    cid, cimg = _art_cache
    if cid == (item_id, size, clear, whole):
        return cimg

    try:
        from PIL import Image
        # bigger than needed, then downscaled here — Jellyfin's own tiny
        # resize is soft, and LANCZOS on a larger source is much sharper
        raw = _get(base, key,
                   "/Items/%s/Images/Primary?maxWidth=300&quality=92"
                   % item_id, raw=True)
        src = Image.open(io.BytesIO(raw)).convert("RGB")
        img = cover(src, size) if whole else lay_out(src, size, clear)
    except Exception:
        img = None

    _art_cache = ((item_id, size, clear, whole), img)
    return img


# ---------------------------------------------------------------- the sign's colors

_inks_cache = (None, None, 0.0)            # (item_id, colors, when asked)
INKS_AGAIN = 60                           # seconds before asking again for one that didn't come


def _lit(h, s, v):
    """A poster's color as lights can show it: full brightness, and dark blues
    and purples lifted until they can be read."""
    rgb = [c * 255 for c in colorsys.hsv_to_rgb(h, s, 1)]
    glow = .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2]
    if glow < 95:
        up = (95 - glow) / (255 - glow)
        rgb = [c + (255 - c) * up for c in rgb]
    return "#%02x%02x%02x" % tuple(round(c) for c in rgb)


def colors_of(img):
    """{"title": its main color, "label": a different one, "sub": its lightest}."""
    small = img.convert("RGB").resize((48, 72)).quantize(colors=16, method=2).convert("RGB")
    found = []
    for n, rgb in small.getcolors(48 * 72):
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        found.append((s ** 1.5 * (.35 + n / (48 * 72)) * (.4 + v), h, s, v))
    vivid = sorted((c for c in found if c[2] >= .25 and c[3] >= .2), reverse=True)
    _, h, s, _ = max(found, key=lambda c: c[3] * (1 - c[2] * .6))
    light = _lit(h, min(s, .3), 1)
    if not vivid:                         # black and white
        return {"title": "#ffffff", "label": light, "sub": light}
    main = vivid[0]
    apart = lambda c: min(abs(c[1] - main[1]), 1 - abs(c[1] - main[1]))
    other = next((c for c in vivid if apart(c) >= .1), None)
    boost = lambda c: _lit(c[1], min(1, max(.55, c[2] * 1.15)), 1)
    return {"title": boost(main), "label": boost(other) if other else light, "sub": light}


def inks(base, key, item_id, now=None):
    """colors_of() for something's poster, or None if it has none."""
    global _inks_cache
    now = now or time.time()
    if not item_id:
        return None
    was, got, at = _inks_cache
    if was == item_id and (got or 0 <= now - at < INKS_AGAIN):
        return got
    try:
        from PIL import Image
        got = colors_of(Image.open(io.BytesIO(_get(
            base, key, "/Items/%s/Images/Primary?maxWidth=120&quality=92" % item_id, raw=True))))
    except Exception:
        got = None
    _inks_cache = (item_id, got, now)
    return got


def example():
    """A made-up poster, for the settings page when nothing is playing."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (300, 450))
    d = ImageDraw.Draw(img)
    for y in range(450):
        t = y / 449
        d.line([0, y, 299, y], fill=tuple(round(a + (b - a) * t) for a, b in zip((60, 20, 110), (245, 110, 40))))
    d.ellipse([80, 110, 220, 250], fill=(255, 208, 80))
    d.polygon([(0, 330), (95, 215), (170, 320), (235, 240), (300, 330), (300, 450), (0, 450)], fill=(40, 16, 60))
    return img


_hi_cache = (None, None)


def poster_full(base, key, item_id, width=600):
    """The poster at native aspect and real resolution, for the wall display.

    Deliberately separate from poster(): that one returns a 64px square
    composed for the LED panel, and upscaling it for a 1080p screen produces
    exactly the blocky mess you would expect.
    """
    global _hi_cache
    if not item_id:
        return None
    cid, cimg = _hi_cache
    if cid == (item_id, width):
        return cimg
    try:
        from PIL import Image
        raw = _get(base, key,
                   "/Items/%s/Images/Primary?maxWidth=%d&quality=92"
                   % (item_id, width), raw=True)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        img = None
    _hi_cache = ((item_id, width), img)
    return img


# ---------------------------------------------------------------- mapping

def _pct(sess, item):
    total = item.get("RunTimeTicks") or 0
    pos = (sess.get("PlayState") or {}).get("PositionTicks") or 0
    if not total:
        return None
    return max(0, min(100, round(pos / total * 100)))


def _left(sess, item):
    """Minutes to go, or None if it doesn't say how long it is."""
    total = item.get("RunTimeTicks") or 0
    pos = (sess.get("PlayState") or {}).get("PositionTicks") or 0
    return max(1, math.ceil((total - pos) / 6e8)) if total else None


BREAK, LONGEST = 10, 600              # seconds paused before it's an intermission, and until it's just been left


class Rest:
    """Whether whatever is playing has been paused long enough to call it an
    intermission. Jellyfin doesn't say since when, so this remembers."""

    def __init__(self):
        self.what, self.since = None, 0

    def on(self, jf, ts):
        """When it was paused, or None."""
        jf = jf or {}
        what = (jf.get("title"), jf.get("sub")) if jf.get("playing") and jf.get("paused") and jf.get("video", True) else None
        if what != self.what or ts < self.since:
            self.what, self.since = what, ts
        return self.since if what and BREAK <= ts - self.since < LONGEST else None


def _one(s):
    """Flatten a single session into the shape the screens read."""
    item = s.get("NowPlayingItem") or {}
    if item.get("Type") == "Episode":
        title = item.get("SeriesName") or item.get("Name", "")
        se, ep = item.get("ParentIndexNumber"), item.get("IndexNumber")
        sub = ("S%dE%d" % (se, ep)) if se and ep else (item.get("Name") or "")
        if item.get("Name") and se and ep:
            sub += " \u00b7 " + item["Name"]
    else:
        title = item.get("Name", "")
        sub = str(item.get("ProductionYear") or "")

    play = s.get("PlayState") or {}
    return {
        "title": title,
        "sub": sub,
        "user": s.get("UserName") or "",
        "device": s.get("DeviceName") or s.get("Client") or "",
        "paused": bool(play.get("IsPaused")),
        "pct": _pct(s, item),
        "art_id": item.get("SeriesId") or item.get("Id"),
    }


def build(sess_list, count_doc, user=None, device=None):
    """One dict, whether or not anything is playing. Screens read it directly.

    user/device narrow which stream counts. The Pixoo wants any of them — it's
    a house-wide board. The lamp wants one room, or it repaints itself when
    somebody else starts a film in another building.
    """
    playing = [s for s in (sess_list or []) if s.get("NowPlayingItem")]
    if user:
        playing = [s for s in playing
                   if (s.get("UserName") or "").lower() == user.lower()]
    if device:
        d = device.lower()
        playing = [s for s in playing
                   if d in (s.get("DeviceName") or "").lower()
                   or d in (s.get("Client") or "").lower()]
    doc = count_doc or {}

    out = {
        "streams": len(playing),
        "watchers": len({s.get("UserName") for s in playing}),
        "movies": doc.get("MovieCount", 0),
        "episodes": doc.get("EpisodeCount", 0),
        "series": doc.get("SeriesCount", 0),
        "playing": False,
        "title": "", "sub": "", "user": "",
        "paused": False, "pct": None, "art_id": None,
        "transcoding": False,
    }
    if not playing:
        return out

    # Every stream, not just the one that wins the wall's hero slot. The 64px
    # board can only show one, but a 1080p panel has room for the whole house.
    out["all"] = [_one(s) for s in
                  sorted(playing, key=lambda s: (s.get("UserName") or "").lower())]

    # With several streams up, show the one furthest from finishing. A show
    # with four minutes left is the least useful thing to put on a wall, and one
    # that's paused is less so.
    playing.sort(key=lambda s: (bool((s.get("PlayState") or {}).get("IsPaused")), _pct(s, s["NowPlayingItem"]) or 0))
    s = playing[0]
    item = s["NowPlayingItem"]

    if item.get("Type") == "Episode":
        title = item.get("SeriesName") or item.get("Name", "")
        se, ep = item.get("ParentIndexNumber"), item.get("IndexNumber")
        sub = "S%dE%d" % (se, ep) if se is not None and ep is not None \
            else (item.get("Name") or "")
        art = item.get("SeriesId") or item.get("Id")   # series art is recognisable
    else:
        title = item.get("Name", "")
        yr = item.get("ProductionYear")
        sub = str(yr) if yr else ""
        art = item.get("Id")

    method = str((s.get("PlayState") or {}).get("PlayMethod") or "")

    out.update({
        "playing": True,
        "title": title,
        "sub": sub,
        "user": s.get("UserName", ""),
        "paused": bool((s.get("PlayState") or {}).get("IsPaused")),
        "pct": _pct(s, item),
        "left": _left(s, item),
        "video": item.get("MediaType") != "Audio" and item.get("Type") != "Audio",
        "art_id": art,
        "transcoding": "transcode" in method.lower(),
    })
    return out
