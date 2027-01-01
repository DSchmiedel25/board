#!/usr/bin/env python3
"""
control.py — web panel for the Pixoo board.

Runs as its own service on port 8081, deliberately separate from the display
loop. nginx only serves static files so something has to accept the POST, but
putting that inside board.py would let a bug in a web handler take the board
down — which has already happened once, from a JSON error. If this process
dies the board carries on with whatever was last saved.

Writes screens.json; board.py reads it at the top of every rotation, so a
change lands within one screen. Reads frame.png and state.json, both written
by board.py, for the live mirror and the source health list.
"""

import base64
import binascii
import html
import ipaddress
import tempfile
import json
import os
import subprocess
import threading
import re
import time
from urllib.parse import parse_qsl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from config import DATA_DIR
except ImportError:
    DATA_DIR = "/var/www/html/data"

# The wall board's grid lives in its own module: it has nothing to do with
# the Pixoo rotation this file otherwise manages, and keeping the editor's
# markup out of here stops one page's bug from taking the other down.
import backon
import backup
import guestphotos
import layout as _layout
import modules
import movies
import needed
import photoedit as _photoedit
import piholepage as _piholepage
import shownow
import signpage as _signpage
import timelapsepage as _timelapsepage
import together
import wallmedia as _wall
import wallpage as _wallpage

PORT = 8081
STATE = os.path.join(DATA_DIR, "screens.json")


PHOTO_DIR = os.path.join(DATA_DIR, "photos")
# Upload scratch. Deliberately beside the data rather than in /tmp, which on
# a Pi is often tmpfs — writing a 150MB video there is writing it to RAM,
# which is the exact thing the streaming path exists to avoid.
UPLOAD_TMP = os.path.join(DATA_DIR, "tmp")
# Raised from 12MB now that clips are accepted. A 90-second phone video at
# 1080p lands around 150MB, so this is a real ceiling rather than a formality;
# anything larger should be trimmed before it comes over the wire.
MAX_UPLOAD = 200 * 1024 * 1024

# Every POST route except /wall/add and /upload — the two that stream to
# disk and validate against MAX_UPLOAD themselves right where they start
# reading. Nothing else here should ever see more than a form field or a
# single 64x64 cropped photo's worth of base64 (a few KB), so a
# Content-Length claiming otherwise is refused before a single byte is
# read, not after reading that many bytes into memory to find out. This is
# the fix for /crop specifically having had no size check at all — a
# request could set Content-Length to anything and self.rfile.read(n)
# would try to honour it.
MAX_SMALL_BODY = 4 * 1024 * 1024
MAX_PHOTOS = 40

SAVING = threading.Lock()
SCREENS = together.SCREENS
KEYS = [k for k, _l, _d in SCREENS]
WHOSE = [k for k, _ in together.WHOSE]

DWELL_MIN, DWELL_MAX = 4, 90
DEFAULTS = {"screens": {k: k not in together.STARTS_OFF for k in KEYS}, "pin": None,
            "brightness": "auto", "dwell": {}, "race_scroll_speed": 5, "command": None,
            "command_id": 0, "weather_look": "both", "back": {}, "always": []}
LOOKS = (("both", "Take turns"), ("modern", "Regular"), ("typed", "Typed out"))


def load():
    try:
        with open(STATE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULTS)
    scr = saved.get("screens")
    out["always"] = needed.saved(saved.get("always"), needed.SCREENS)
    out["back"] = backon.saved(saved.get("back"), KEYS + WHOSE)
    out["photos"] = together.whose(saved, time.time())
    out["screens"] = {k: backon.is_on((scr or {}).get(k, DEFAULTS["screens"][k]), out["back"].get(k), time.time()) for k in KEYS}
    out["pin"] = saved.get("pin") if saved.get("pin") in KEYS else None
    b = saved.get("brightness", "auto")
    out["brightness"] = b if (b == "auto" or isinstance(b, (int, float))) else "auto"
    out["dwell"] = together.times(saved)
    speed = saved.get("race_scroll_speed", 5)
    if isinstance(speed, int) and not isinstance(speed, bool):
        out["race_scroll_speed"] = max(2, min(12, speed))
    if saved.get("weather_look") in dict(LOOKS):
        out["weather_look"] = saved["weather_look"]
    out["order"] = together.in_order(saved.get("order"), KEYS)
    out["command_id"] = saved.get("command_id") or 0
    return out


def as_form(cfg):
    """The settings as the page would send them if nothing had been touched."""
    out = {k: "on" for k in KEYS if cfg["screens"][k]}
    out.update({"w_" + k: "always" if k in cfg["always"] else "needed" for k in needed.SCREENS})
    for k, r in cfg["back"].items():
        out["b_" + k], out["bt_" + k] = r["pick"], r.get("at", "")
    out.update({"d_" + k: str(v) for k, v in cfg["dwell"].items()})
    out.update({"ph_" + k: "on" for k, v in cfg["photos"].items() if v}, has_photos="1")
    return {**out, "race_scroll_speed": str(cfg["race_scroll_speed"]), "weather_look": cfg["weather_look"],
            "order": ",".join(cfg["order"]), "pin": cfg["pin"] or ""}


def save(cfg):
    """Returns an error string, or "" on success.

    A failed write used to be invisible: the page re-rendered from the
    unchanged file, so a switch appeared to flip itself back. Now it says so.
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({**cfg, "timed": True}, f)              # see together.times
        os.replace(tmp, STATE)      # atomic: board.py never reads half a file
        return ""
    except OSError as e:
        return "%s: %s" % (type(e).__name__, e)


# ---------------------------------------------------------------- photos

def stream_to_disk(rfile, n, dest_dir):
    """Read an upload straight to disk in fixed chunks.

    The old path was `body = self.rfile.read(n)` followed by
    `body.split(boundary)`, which put two full copies of the upload in RAM —
    peak around 2.5x the file. A 150MB phone video therefore cost most of
    400MB on a Pi that is also running Jellyfin, and the ceiling on uploads
    was really "how much before something gets OOM-killed".

    Reading in 256KB chunks makes memory constant regardless of file size, so
    the only real limit left is how long the transcode takes.
    """
    os.makedirs(dest_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=dest_dir, prefix="up_", suffix=".part")
    got = 0
    try:
        with os.fdopen(fd, "wb") as f:
            while got < n:
                chunk = rfile.read(min(262144, n - got))
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return path, got


def split_multipart_file(path, boundary):
    """Walk a multipart body on disk, yielding (filename, part_path).

    Same contract as parse_multipart but never holds a whole part in memory:
    each one is copied out to its own temp file as the scan passes it.
    """
    sep = b"--" + boundary.encode()
    out = []
    with open(path, "rb") as f:
        buf, part, name, writing = b"", None, None, False
        while True:
            chunk = f.read(262144)
            if not chunk:
                break
            buf += chunk
            while True:
                i = buf.find(sep)
                if i < 0:
                    # Keep back enough to catch a boundary split across reads.
                    keep = len(sep) + 4
                    if writing and len(buf) > keep:
                        part.write(buf[:-keep])
                        buf = buf[-keep:]
                    break
                if writing:
                    data = buf[:i]
                    if data.endswith(b"\r\n"):
                        data = data[:-2]
                    part.write(data)
                    part.close()
                    out.append((name, part.name))
                    writing = False
                buf = buf[i + len(sep):]
                j = buf.find(b"\r\n\r\n")
                if j < 0:
                    break
                head = buf[:j].decode("utf-8", "replace")
                buf = buf[j + 4:]
                if "filename=" not in head:
                    continue
                name = os.path.basename(head.split('filename="', 1)[-1].split('"', 1)[0])
                if not name:
                    continue
                part = tempfile.NamedTemporaryFile(
                    dir=os.path.dirname(path), prefix="part_", delete=False)
                writing = True
        if writing:
            data = buf
            k = data.find(sep)
            if k >= 0:
                data = data[:k]
            if data.endswith(b"\r\n"):
                data = data[:-2]
            part.write(data)
            part.close()
            out.append((name, part.name))
    return out


def photo_files():
    try:
        return sorted(f for f in os.listdir(PHOTO_DIR)
                       if f.endswith(".png") or f.endswith(".gif"))
    except OSError:
        return []


def save_photo(name, path):
    """Resize on upload, not on display.

    The board reads these inside its rotation loop, so they land as finished
    64x64 PNGs. A whole photo is fitted rather than centre-cropped — cropping
    a group shot to a square usually removes the people — and the gaps are
    filled with a blurred copy so the panel isn't letterboxed in black.

    Takes a path rather than a blob, same reasoning as wallmedia.add(): PIL
    opens directly from disk, so there was never a reason to read the whole
    upload into a bytes object first.
    """
    from PIL import Image, ImageOps, ImageFilter, ImageEnhance

    src = Image.open(path)
    src = ImageOps.exif_transpose(src).convert("RGB")   # honour phone rotation

    back = ImageOps.fit(src, (64, 64), Image.LANCZOS).filter(
        ImageFilter.GaussianBlur(5))
    back = ImageEnhance.Brightness(back).enhance(0.55)
    front = src.copy()
    front.thumbnail((64, 64), Image.LANCZOS)
    back.paste(front, ((64 - front.width) // 2, (64 - front.height) // 2))

    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(name)[0])[:40] or "photo"
    os.makedirs(PHOTO_DIR, exist_ok=True)

    # Whole-second timestamps collide when several files arrive together, and
    # the second upload silently replaced the first. Walk until the name is
    # free instead.
    base = "%d_%s" % (time.time(), stem)
    path = os.path.join(PHOTO_DIR, base + ".png")
    n = 2
    while os.path.exists(path):
        path = os.path.join(PHOTO_DIR, "%s_%d.png" % (base, n))
        n += 1

    back.save(path, format="PNG")
    return path


PIXOO_ANIM_FPS = 8
PIXOO_ANIM_MAX_FRAMES = 60
# The device's documented cap, not a guess (see pixoo_client.push_frames).
# At a fixed watchable rate, that cap is a ceiling on *coverage*, not
# smoothness — a 90-second clip doesn't get sampled thin across its whole
# length (that's a slideshow, not what "plays smoothly" asked for); it gets
# its first ~7.5 seconds at a real frame rate instead. Short GIFs usually
# fit inside this untouched.
PIXOO_ANIM_MAX_SEC = PIXOO_ANIM_MAX_FRAMES / PIXOO_ANIM_FPS


def save_photo_anim(name, path):
    """Build the Pixoo's animated counterpart to save_photo().

    Stills get save_photo()'s fit-and-blur treatment because cropping a
    posed group shot to a square usually removes someone. That treatment
    is per-frame image compositing, though — fine once, not something to
    run 60 times per upload — so animated content gets straightforward
    cover-crop instead: scale to fill the 64x64 square, crop the overflow.
    Standard for a GIF loop, and simple enough to do inside one ffmpeg
    filter chain rather than a Python compositing pass per frame.

    palettegen/paletteuse is the two-pass technique ffmpeg's own docs
    recommend for GIF output — a plain scale+crop with no custom palette
    looks noticeably banded at 64x64, since GIF's default palette handling
    is built for photos, not a handful of colours across a few thousand
    pixels.
    """
    if not _wall.have_ffmpeg():
        raise RuntimeError("ffmpeg not installed")

    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(name)[0])[:40] or "photo"
    os.makedirs(PHOTO_DIR, exist_ok=True)
    base = "%d_%s" % (time.time(), stem)
    out = os.path.join(PHOTO_DIR, base + "_anim.gif")
    n = 2
    while os.path.exists(out):
        out = os.path.join(PHOTO_DIR, "%s_anim_%d.gif" % (base, n))
        n += 1

    vf = ("fps=%d,scale=64:64:force_original_aspect_ratio=increase,"
          "crop=64:64,split[s0][s1];[s0]palettegen=max_colors=64[p];"
          "[s1][p]paletteuse" % PIXOO_ANIM_FPS)
    try:
        subprocess.run([
            # Before -i, so it stops reading there. After it, picking the colors
            # meant decoding a long video to the end, which a Pi can't do in time.
            "ffmpeg", "-y", "-t", str(PIXOO_ANIM_MAX_SEC), "-i", path,
            "-vf", vf,
            "-loop", "0",
            out,
        ], capture_output=True, timeout=180, check=True)
    except Exception:
        if os.path.exists(out):
            os.remove(out)                # half a clip is worse than none
        raise
    return out


def save_cropped(name, blob):
    """Store a 64x64 PNG the browser already composed.

    The editor does the cropping, so this only has to check the size is what
    it claims and pick a free filename — no resizing, no guessing at intent.
    """
    from PIL import Image
    import io

    img = Image.open(io.BytesIO(blob)).convert("RGB")
    if img.size != (64, 64):
        img = img.resize((64, 64), Image.LANCZOS)

    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(name)[0])[:40] or "photo"
    os.makedirs(PHOTO_DIR, exist_ok=True)
    base = "%d_%s" % (time.time(), stem)
    path = os.path.join(PHOTO_DIR, base + ".png")
    k = 2
    while os.path.exists(path):
        path = os.path.join(PHOTO_DIR, "%s_%d.png" % (base, k))
        k += 1
    img.save(path, format="PNG")
    return path


def ago(ts):
    if not ts:
        return "never"
    s = int(time.time() - ts)
    if s < 90:
        return "%ds ago" % s
    if s < 5400:
        return "%dm ago" % round(s / 60)
    return "%dh ago" % round(s / 3600)


def gallery():
    shots = photo_files()
    if not shots:
        return '<div class="empty">No photos yet.</div>'
    return "".join(
        '<div class="shot"><img src="/photo/%s" alt="" loading="lazy" role="button" tabindex="0" data-px="photo" data-file="%s" '
        'aria-label="Show this photo on the Pixoo now">'
        '<form method="post" action="/delete" data-sure="Delete this photo from the Pixoo?">'
        '<input type="hidden" name="f" value="%s">'
        '<button type="submit" aria-label="Delete photo"><span>&times;</span></button></form></div>'
        % (f, f, f) for f in shots)


def _guest_shot(state, name):
    """One photo a guest sent, with what can be done about it."""
    who, sent = guestphotos.about(state, name)
    who, left = html.escape(who or "a guest"), guestphotos.hours_left(name)
    until = ("Kept" if state == guestphotos.SAVED else "%s in %s" % (
        "Not up yet. Deleted" if state == guestphotos.WAITING else "Deleted",
        "%d hr" % round(left) if left >= 1.5 else "about an hour" if left > .75 else "under an hour"))
    acts = "" if state == guestphotos.WAITING else (
        '<button type="button" class="quiet" data-px="photo" data-file="%s" data-state="%s" aria-label="Show the photo from %s now">'
        'Show now</button>' % (name, state, who))
    acts += "".join(
        '<form method="post" action="/sign"%s><input type="hidden" name="do" value="guestphoto">'
        '<input type="hidden" name="act" value="%s"><input type="hidden" name="state" value="%s">'
        '<input type="hidden" name="f" value="%s"><button class="quiet" aria-label="%s the photo from %s">%s</button></form>'
        % (sure, act, state, name, label, who, label) for act, label, sure in (
            ("show", "Show it", ""), ("save", "Keep", ""),
            ("delete", "Delete", ' data-sure="Delete this photo from %s?"' % who))
        if not (act == "show" and state != guestphotos.WAITING or act == "save" and state == guestphotos.SAVED))
    return ('<div class="gshot"><img src="/guestphoto/%s/%s" alt="" loading="lazy"><div>From %s\'s link<small>%s</small>'
            '<small>%s</small></div><div class="acts">%s</div></div>' % (state, name, who, "Sent " + time.strftime(
                "%b %-d, %-I:%M %p", time.localtime(sent)) if sent else "", until, acts))


def guest_shots(*states):
    return "".join(_guest_shot(state, name) for state in states for name in reversed(guestphotos.listing(state)))


def new_shots():
    """For the first tab: the ones waiting to be looked at."""
    rows = guest_shots(guestphotos.WAITING)
    return "<section><h2>Photos and clips to check</h2>%s</section>" % rows if rows else ""


def health_rows():
    try:
        with open(os.path.join(DATA_DIR, "state.json")) as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return '<div class="hrow"><span class="dot bad"></span>' \
               '<span class="hname">No snapshot — board not running</span></div>'
    rows = []
    for name, h in sorted((doc.get("health") or {}).items()):
        ok = h.get("ok")
        detail = ago(h.get("last_ok")) if ok else (h.get("error") or "failed")
        rows.append(
            '<div class="hrow"><span class="dot %s"></span>'
            '<span class="hname">%s</span><span class="hval">%s</span></div>'
            % ("ok" if ok else "bad", name, detail))
    return "".join(rows) or '<div class="hrow"><span class="hname">no data yet</span></div>'


PIXOO_CSS = _photoedit.CSS + r"""
#mirror{display:block;flex:none;width:132px;height:132px;border-radius:10px;
        image-rendering:pixelated;background:var(--sunk)}
.hrow{display:flex;align-items:center;gap:10px;padding:7px 0;
      border-bottom:1px solid var(--rail);font-size:15px}
.hrow:last-child{border-bottom:0}
.dot{width:9px;height:9px;border-radius:50%;flex:none;background:var(--slate)}
.dot.ok{background:var(--green);padding:0;margin:0;border-radius:50%} .dot.bad{background:var(--red)}
.hname{flex:1;color:var(--dust)}
.hval{color:var(--slate);font-size:13px}
/* Photos */
.gal{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:14px}
.shot{position:relative;aspect-ratio:1}
.shot img{width:100%;height:100%;border-radius:9px;image-rendering:pixelated;
          display:block}
.shot button{position:absolute;top:-8px;right:-8px;width:44px;min-height:44px;
  margin:0;padding:0;background:none;color:#fff;font-size:18px;line-height:1}
.shot button span{display:block;width:26px;margin:0 2px 14px auto;line-height:26px;
  border-radius:50%;background:#b3392f}
.gshot{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--rail);flex-wrap:wrap}
.gshot img{width:96px;height:96px;border-radius:9px;image-rendering:pixelated;flex:none}
.gshot div{flex:1;min-width:0;overflow-wrap:anywhere}.gshot small{display:block;color:var(--slate);font-size:15px}
.gshot .acts{flex:0 0 100%;margin:0}
.empty{color:var(--slate);font-size:15px;padding:4px 0;grid-column:1/-1}
"""

# Crops in the browser and posts a finished 64x64 PNG, so the Pi never handles
# a 12-megapixel JPEG and you see the exact pixels before adding them.
PIXOO_JS = r"""
setInterval(mirror, 2000);
document.querySelector(".plainup").hidden = true;       // choosing them is enough
"""+ _photoedit.JS + r"""
photoEditor({
  /* A canvas can only take an image. Clips and GIFs have no 64x64 crop to
     choose anyway, so they post straight to /upload, where ffmpeg handles them. */
  first: async all => {
    const isClip = f => /^video\//.test(f.type) || /\.(gif|mp4|mov|m4v|webm)$/i.test(f.name);
    const clips = all.filter(isClip), rest = all.filter(f => !isClip(f));
    if (clips.length){
      const st = document.getElementById("upstat");
      st.textContent = "Uploading " + clips.length + " clip" +
                       (clips.length === 1 ? "" : "s") + ". This can take a minute.";
      const fd = new FormData();
      clips.forEach(f => fd.append("pic", f));
      try{
        const r = await fetch("/upload", {method: "POST", body: fd});
        if (r.ok){ st.textContent = clips.length === 1 ? "Clip added" : "Clips added"; if (!rest.length) location.reload(); }
        else st.textContent = (new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".err") || {}).textContent
          || "That didn't upload. Try a shorter clip.";
      }catch(e){
        st.textContent = "Can't reach the Pi. Try again.";
      }
    }
    return rest;
  },
  add: async (canvas, file) => {
    const body = new URLSearchParams();
    body.set("img", canvas.toDataURL("image/png"));
    body.set("name", file.name || "photo");
    await fetch("/crop", {method: "POST", body,
      headers: {"Content-Type": "application/x-www-form-urlencoded"}});
    /* The wall wants the full-resolution frame, not the crop. */
    const fd = new FormData();
    fd.append("pic", file);
    try { await fetch("/wall/add", {method: "POST", body: fd}); } catch (e) {}
    return true;
  },
  done: () => location.reload()
});
// Drag photos anywhere onto the page.
{ const files = e => e.dataTransfer && [...e.dataTransfer.types].includes("Files"), over = on => document.body.classList.toggle("dropping", on);
  addEventListener("dragover", e => { if (files(e)){ e.preventDefault(); over(true); } });
  addEventListener("dragleave", e => { if (!e.relatedTarget) over(false); });
  addEventListener("drop", e => { if (!files(e)) return; e.preventDefault(); over(false);
    const pick = document.getElementById("pick"); if (!e.dataTransfer.files.length) return;
    document.getElementById("tab_send").click(); pick.files = e.dataTransfer.files; pick.dispatchEvent(new Event("change")); }); }
"""

PHOTOS = """<form method="post" enctype="multipart/form-data" action="/upload">
<!-- image/* alone hides video in the phone picker. HEIC needs naming on iOS. -->
<input type="file" name="pic" multiple id="pick"
  accept="image/*,video/*,.gif,.heic,.heif,.mov,.mp4,.m4v,.webm">
<label for="pick" class="filebtn">Choose photos</label>
<button type="submit" class="plainup">Upload</button></form>
<p class="hint" id="upstat" role="status"></p>"""


def _hrow(ok, name, value):
    return ('<div class="hrow"><span class="dot %s"></span><span class="hname">%s</span>'
            '<span class="hval">%s</span></div>' % (ok, html.escape(name), html.escape(value)))


def pi_rows():
    """How the Pi is, from the board's last look, and its backup."""
    import signhome
    ok, said = backup.says()
    kept = _hrow({None: "", True: "ok", False: "bad"}[ok], "Backup", said)
    try:
        with open(os.path.join(DATA_DIR, "state.json")) as f:
            s = json.load(f).get("sysnet") or {}
    except (OSError, ValueError, AttributeError):
        s = {}
    if not s.get("temp_c") and not s.get("disks"):
        return kept + '<p class="hint">Nothing else yet. The board checks every few minutes.</p>'
    bad = {kind for kind, _ in signhome.troubles(s)}
    out = ""
    if s.get("temp_c"):
        out += _hrow("bad" if "hot" in bad else "ok", "Temperature", "%d\u00b0C" % round(s["temp_c"]))
    if s.get("throttled"):
        out += _hrow("bad" if "power" in bad else "ok", "Power", "Too low" if "power" in bad else
                     "Dipped since it started" if s["throttled"].get("uv_ever") else "Good")
    for d in s.get("disks") or []:
        name = "Pi's storage" if d["mount"] == "/" else d["mount"]
        full = any(k.startswith("full") for k in bad) and d["pct"] >= (
            signhome.FULL if d["mount"] == "/" else signhome.PACKED)
        out += _hrow("bad" if d.get("missing") or full else "ok", name,
                     "Missing" if d.get("missing") else "%d%% full" % d["pct"])
    if s.get("mem"):
        out += _hrow("ok", "Memory", "%d%% used" % s["mem"]["pct"])
    if ((s.get("net") or {}).get("wan") or {}).get("loss") is not None:
        out += _hrow("bad" if "internet" in bad else "ok", "Internet", "Down" if "internet" in bad else "Up")
    return out + kept


def well(rows):
    """A word for the closed section."""
    return "" if "dot" not in rows else "Needs a look" if "dot bad" in rows else "All good"


def for_pixoo(inside):
    """Its settings sit among the sign's, but save to their own form."""
    return re.sub(r"<(input|select) ", r'<\1 form="pixoo" ', inside)


def stays(k, secs, picked):
    """How long it's up by itself. Automatic until somebody moves it."""
    bar = _signpage.slider("d_" + k, "On its own, stays up for", secs, DWELL_MIN, DWELL_MAX)
    if not picked:
        bar = re.sub("(<output.*?>).*?</output>", r"\1Automatic</output>", bar)
    return bar + '<button type="button" class="quiet auto" data-auto="d_%s" data-usual="%d"%s>Back to automatic</button>' % (
        k, together.USUALLY[k], "" if picked else " hidden")


def pixoo_sides(cfg):
    """{screen: (its switch, when it comes back, its settings)} for the Modules tab."""
    speed = "".join(
        '<label><input type="radio" name="race_scroll_speed" value="%d"%s><span>%s</span></label>' % (
            v, " checked" if v == cfg["race_scroll_speed"] else "", words)
        for v, words in ((2, "Slow"), (5, "Normal"), (8, "Fast"), (12, "Fastest")))
    out = {}
    for k, label, about in SCREENS:
        on, secs = cfg["screens"][k], cfg["dwell"].get(k, together.USUALLY[k])
        extra = {"podium": '<fieldset><legend>Scroll speed</legend><div class="chips">%s</div></fieldset>' % speed,
                 "weather": _signpage.select("weather_look", "Style", LOOKS, cfg["weather_look"])}.get(k, "")
        out[k] = (for_pixoo(modules.switch(
            "Pixoo", k, on, "Show %s on the Pixoo" % label, ' data-brings="%s"' % k if k in together.STARTS_OFF else "")), backon.note(k, cfg["back"].get(k)),
                  for_pixoo('<p class="hint">%s.</p>' % about + backon.line(k, label + " on the Pixoo", k, on, cfg["back"].get(k))
                            + needed.choice(k, needed.SCREENS, cfg["always"])
                            + stays(k, secs, k in cfg["dwell"]) + extra))
    return out


def whose_photos(cfg):
    """(the switches for the owner's photos and the guests', when each comes back)"""
    switches = "".join(modules.switch(label, "ph_" + k, cfg["photos"][k], "Show %s on the Pixoo" % label.lower())
                       + backon.note("ph_" + k, cfg["back"].get(k)) for k, label in together.WHOSE)
    lines = "".join(backon.line(k, label, "ph_" + k, cfg["photos"][k], cfg["back"].get(k)).replace(
        "<span>Turn back on", "<span>Turn %s back on" % ("mine" if k == "mine" else "guests'"), 1) for k, label in together.WHOSE)
    return for_pixoo('<div class="side">%s<input type="hidden" name="has_photos" value="1"></div>' % switches), for_pixoo(lines)


def pixoo_parts():
    """The Pixoo's share of the page: {placeholder: HTML}, and its side of each module."""
    cfg = load()
    return {"SIDES": {**pixoo_sides(cfg), "whose": whose_photos(cfg)}, "PIXOOORDER": ",".join(cfg["order"]),
            "PIN": for_pixoo(_signpage.select("pin", "Hold one screen", [("", "Don't hold")] + [
                (k, label) for k, label, _ in SCREENS], cfg["pin"] or "")),
            "BRIGHT": _signpage.bright(cfg["brightness"]), "MOVIES": _signpage.MOVIES if _jelly()[1] else "",
            "PHOTOS": PHOTOS + _photoedit.HTML + '<div class="gal">%s</div>' % gallery(),
            "NEWSHOTS": new_shots(),
            "GUESTSHOTS": guest_shots(guestphotos.SHOWN, guestphotos.SAVED) or '<p class="hint">None right now.</p>',
            "HEALTH": health_rows(), "PI": pi_rows(), "PIWELL": well(pi_rows()), "DATAWELL": well(health_rows()), "PIXOOCSS": PIXOO_CSS, "PIXOOJS": PIXOO_JS}


def show_now(form):
    """Put something up on the Pixoo right away. Returns what went wrong, or ""."""
    import datetime as dt
    import pixoohome
    screen, name, state, pic, file = form.get("screen", ""), os.path.basename(form.get("file", "")), form.get("state"), "", ""
    if screen not in KEYS and screen not in together.SAYS:
        return "No such screen."
    if not pixoohome.brightness(DATA_DIR, dt.datetime.now(), load()["brightness"]):
        return "The Pixoo's brightness is at 0% right now. Raise it first."
    if screen == "photo":
        on, mine, theirs = load()["photos"], photo_files(), guestphotos.paths()
        up = (mine if on["mine"] else []) + (theirs if on["guests"] else []) or mine + theirs
        file = guestphotos.path(state, name) if state else name or (up[-1] if up else "")      # the one in the picture
        if not file or not os.path.exists(os.path.join(PHOTO_DIR, file)):
            return "That photo is gone." if name else "Add a photo first."
    else:                                 # with nothing to show, the example goes up, as it does on the sign
        look = json.loads(pixoo_looks()).get(screen) or {}
        if look.get("sample") or screen in together.SAYS:
            pic = look.get("src", "")
            if not pic:
                return "That couldn't be drawn. Try again."
    try:
        shownow.ask(DATA_DIR, screen, pic, file)
    except OSError as e:
        return "Could not save: %s" % e
    return ""


CHOICES_FOR = 3600                    # seconds the lists of genres and people are good for
_choices = [None, 0]                  # them, and when they were asked for
LATELY = 30                           # how many picks it remembers, so "3 more" means it


def _jelly():
    import config
    return config.JELLYFIN_URL, config.JELLYFIN_KEY


def movie_choices():
    """The genres and people to pick from: {"genres": [...], "users": [{id, name}], "user": id}."""
    import config
    if not _choices[0] or not 0 <= time.time() - _choices[1] < CHOICES_FOR:
        _choices[:] = (movies.genres(*_jelly()), movies.users(*_jelly())), time.time()
    names, people = _choices[0]
    want = str(config.JELLYFIN_USER or config.LIFX_USER or "").lower()
    last = (_signpage.load().get("roulette") or {}).get("user")
    ids = [i for i, _ in people]
    return {"genres": names, "users": [{"id": i, "name": n} for i, n in people],
            "user": last if last in ids else next((i for i, n in people if n.lower() == want), ids[0] if ids else "")}


def movie_picks(form):
    """Pick a few, and put them on the sign and the Pixoo. What the page needs to show them."""
    may = movie_choices()
    user = form.get("user") if form.get("user") in [u["id"] for u in may["users"]] else may["user"]
    genre = form.get("genre", "") if form.get("genre") in may["genres"] else ""
    most = int(form.get("most", "0")) if form.get("most") in map(str, movies.MINUTES) else 0
    if not user:
        return {"error": "Jellyfin has nobody to pick for."}
    had = [i for i in (_signpage.load().get("roulette") or {}).get("had") or [] if isinstance(i, str)]
    found = movies.unwatched(*_jelly(), user, genre, most, had)
    if not found:
        return {"error": "Nothing unwatched fits that. Try more time or another genre."}
    picks, out = [], []
    for item in found:
        raw, ink = movies.thumb(*_jelly(), item["Id"])
        p = {"id": item["Id"], "title": _signpage.tidy(str(item.get("Name") or "?"), 60) or "?",
             "year": item.get("ProductionYear"), "mins": movies.minutes(item), "ink": ink}
        picks.append(p)
        h, m = divmod(p["mins"], 60)
        out.append({"title": str(item.get("Name") or "?"), "facts": ", ".join(x for x in (
            str(p["year"] or ""), " ".join(t for t in ("%d hr" % h if h else "", "%d min" % m if m else "") if t)) if x),
                    "poster": "data:image/jpeg;base64," + base64.b64encode(raw).decode() if raw else ""})
    said = ""
    with SAVING, _signpage.changing() as d:
        d["roulette"] = {"picks": picks, "user": user, "had": (had + [p["id"] for p in picks])[-LATELY:]}
        said = "The sign is off." if d.get("off") else _signpage._cant_show(d)
        if not said:
            d["show"] = {"card": "roulette", "at": time.time()}
    return {"picks": out, "said": "Not on the sign. " + said if said else "On the sign in about 15 seconds"}


def pixoo_looks():
    """Every screen's picture, as JSON for the page. None is better than no page."""
    try:
        import pixoolook
        return json.dumps(pixoolook.looks("typed" if load()["weather_look"] == "typed" else "modern"))
    except Exception as e:
        print("looks: %r" % e, flush=True)
        return "{}"


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype="text/html; charset=utf-8", code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _page(self, note="", err="", code=200):
        self._send(_signpage.page(err, note, pixoo_parts()).encode(), code=code)

    def _movies(self, what, *args):
        try:
            got = what(*args)
        except Exception as e:            # Jellyfin is off, or starting, or says something new
            print("movies: %r" % e, flush=True)
            got = {"error": "Jellyfin didn't answer. Try again in a minute."}
        self._send(json.dumps(got).encode(), "application/json")

    def _by_name(self):
        """Whether this came to some other website's address. A page can point
        its own name at this machine to get past _elsewhere, but then that name
        is what the browser asks for. An IP address or a name only this house
        or Tailscale gives out is fine."""
        host = re.sub(r":\d+$", "", (self.headers.get("Host") or "").strip().lower()).strip("[]").rstrip(".")
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            return "." in host and not host.endswith((".local", ".localdomain", ".lan", ".home", ".home.arpa", ".internal", ".ts.net"))

    def parse_request(self):
        """Every request passes through here before it's acted on."""
        if not super().parse_request():
            return False
        n = self.headers.get("Content-Length")
        if self._by_name():
            self.close_connection = True
            self.send_error(403, "Use this machine's own address")
            return False
        if n is not None and not (n.isascii() and n.isdigit()):
            self.close_connection = True
            self.send_error(400)
            return False
        return True

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html", "/sign"):
            self._page()
            return
        if path.startswith("/photo/"):
            name = os.path.basename(path[len("/photo/"):])
            ctype = "image/gif" if name.endswith(".gif") else "image/png"
            try:
                with open(os.path.join(PHOTO_DIR, name), "rb") as f:
                    self._send(f.read(), ctype)
            except OSError:
                self.send_error(404)
            return
        if path.startswith("/guestphoto/"):
            state, _, name = path[len("/guestphoto/"):].partition("/")
            try:
                with open(guestphotos.path(state, name) or "", "rb") as f:
                    self._send(f.read(), "image/png")
            except OSError:
                self.send_error(404)
            return
        if path.startswith("/wall/"):
            name = os.path.basename(path[len("/wall/"):])
            p = os.path.join(_wall.WALL_DIR, name)
            ctype = ("video/mp4" if name.endswith(".mp4") else
                     "application/json" if name.endswith(".json") else "image/jpeg")
            try:
                with open(p, "rb") as f:
                    self._send(f.read(), ctype)
            except OSError:
                self.send_error(404)
            return
        if path == "/gallery":
            self._send(_wallpage.page().encode())
            return
        if path == "/pihole":
            self._send(_piholepage.PAGE.encode())
            return
        if path == "/pihole/icon.png":
            self._send(_piholepage.icon(), "image/png")
            return
        if path == "/pihole/stats":
            self._send(_piholepage.stats().encode(), "application/json")
            return
        if path == "/timelapse" or path.startswith("/timelapse/"):
            _timelapsepage.get(self, path)
            return
        if path == "/layout":
            self._send(_layout.page().encode())
            return
        if path == "/sign/cards":
            self._send(_signpage.cards_now().encode(), "application/json")
            return
        if path == "/pixoo/typing":
            try:
                import pixoolook
                self._send(pixoolook.typing(), "image/png")
            except Exception as e:
                print("typing: %r" % e, flush=True)
                self.send_error(404)
            return
        if path == "/pixoo/looks":
            self._send(pixoo_looks().encode(), "application/json")
            return
        if path == "/movies":
            self._movies(movie_choices)
            return
        if path == "/sign/now":
            self._send(_signpage.now_up().encode(), "application/json")
            return
        if path == "/sign/preview":
            form = dict(parse_qsl(self.path.partition("?")[2]))
            self._send(_signpage.preview(form).encode(), "application/json")
            return
        if path == "/frame.png":
            try:
                with open(os.path.join(DATA_DIR, "frame.png"), "rb") as f:
                    self._send(f.read(), "image/png")
            except OSError:
                self.send_error(404)
            return
        self.send_error(404)

    def _elsewhere(self):
        """Whether another website's page sent this. The panel has no password,
        so any page open on a phone at home could otherwise post to it.
        Browsers name the page in Origin; Shortcuts and curl don't send one."""
        origin = self.headers.get("Origin")
        return origin is not None and \
            origin.partition("://")[2].lower() != (self.headers.get("Host") or "").lower()

    def do_POST(self):
        path = self.path.split("?")[0]
        if self._elsewhere():
            self.close_connection = True      # the body was never read
            self._send(b"That came from another website, so it was ignored.",
                       "text/plain; charset=utf-8", 403)
            return
        n = int(self.headers.get("Content-Length") or 0)

        if path not in ("/wall/add", "/upload") and n > MAX_SMALL_BODY:
            self._send(b'{"error":"too large"}', "application/json", 413)
            return

        if path == "/sign":
            # Blanks count: one is how a card is set to "Photos" or to stay off.
            form = dict(parse_qsl(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True))
            with SAVING:
                err = _signpage.handle(form)
            if err:
                self._page(err=err, code=400)
                return
            # Redirect, so reloading the page can't send the message again.
            self.send_response(303)
            self.send_header("Location", "/sign")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/timelapse":
            form = dict(parse_qsl(self.rfile.read(n).decode("utf-8", "replace")))
            self._send(json.dumps({"error": _timelapsepage.act(form)}).encode(), "application/json")
            return

        if path == "/movies":
            self._movies(movie_picks, dict(parse_qsl(self.rfile.read(n).decode("utf-8", "replace"))))
            return

        if path == "/wall/add":
            # Wall-resolution copy. The Pixoo tile for a still photo arrives
            # separately from the crop editor, already finished — a human
            # chose that crop on purpose, and shouldn't have it silently
            # replaced. Animated content has no equivalent editor step, so
            # it gets its Pixoo loop generated automatically here instead.
            ctype = self.headers.get("Content-Type", "")
            if n > MAX_UPLOAD or "boundary=" not in ctype:
                self._send(b'{"error":"too large"}', "application/json", 400)
                return
            boundary = ctype.split("boundary=", 1)[1].strip().strip('"')
            done, tmp, parts = 0, None, []
            try:
                tmp, _got = stream_to_disk(self.rfile, n, UPLOAD_TMP)
                parts = split_multipart_file(tmp, boundary)
                for name, ppath in parts:
                    try:
                        _wall.add(name, ppath)
                        if _wall.kind_of(ppath, name) in ("gif", "video"):
                            try:
                                save_photo_anim(name, ppath)
                            except Exception:
                                pass   # wall upload above already succeeded
                        done += 1
                    except Exception:
                        pass
            finally:
                # Temp files are the one thing that will quietly fill a disk,
                # so they go regardless of how this exits.
                for _n, p in parts:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                if tmp:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            self._send(json.dumps({"added": done}).encode(), "application/json")
            return

        if path == "/wall/adjust":
            try:
                d = json.loads(self.rfile.read(n).decode() or "{}")
                it = _wall.adjust(d.get("file", ""), d.get("frame") or {})
                self._send(json.dumps({"item": it}).encode(), "application/json")
            except Exception as e:
                self._send(json.dumps({"error": type(e).__name__}).encode(),
                           "application/json", 400)
            return

        if path == "/wall/delete":
            raw = self.rfile.read(n).decode()
            fname = os.path.basename(raw.split("f=", 1)[-1].split("&")[0])
            _wall.remove(fname)
            self._page("Removed from the wall gallery")
            return

        if path == "/layout/save":
            # Answers JSON, not a redirect to the panel: the editor is a live
            # canvas and reloading it mid-edit would throw away the selection.
            try:
                doc = json.loads(self.rfile.read(n).decode() or "{}")
                saved = _layout.save(doc)
                self._send(json.dumps(saved).encode(), "application/json")
            except Exception as e:
                self._send(json.dumps({"error": type(e).__name__}).encode(),
                           "application/json", 400)
            return

        if path == "/upload":
            # This used to be the one upload route that never got the fix
            # documented on stream_to_disk() — `body = self.rfile.read(n)`
            # followed by parse_multipart()'s `body.split(sep)`, the exact
            # "peak around 2.5x the file" pattern that made a 150MB phone
            # video cost most of 400MB on a Pi that's also running Jellyfin.
            # This is the form on the control panel's own home page, so it
            # was also the most-used one. Same streaming approach as
            # /wall/add now: chunked to a temp file, split on disk, and
            # every downstream function (kind_of, save_photo, wall.add)
            # takes that file's path rather than its bytes.
            ctype = self.headers.get("Content-Type", "")
            if n > MAX_UPLOAD or "boundary=" not in ctype:
                self._page("Upload too large or malformed")
                return
            boundary = ctype.split("boundary=", 1)[1].strip().strip('"')
            done, failed, wall_only, full, tmp, parts = 0, 0, 0, False, None, []
            try:
                tmp, _got = stream_to_disk(self.rfile, n, UPLOAD_TMP)
                parts = split_multipart_file(tmp, boundary)
                for name, ppath in parts:
                    if len(photo_files()) >= MAX_PHOTOS:
                        full = True
                        break
                    try:
                        # Stills get the fitted/blurred Pixoo tile. Animated
                        # content gets a decimated, palette-optimized GIF
                        # loop instead — the device plays it back on its own
                        # once pushed (see pixoo_client.push_frames and
                        # board.py's screen_photo). Both kinds still get the
                        # full wall-resolution copy either way.
                        kind = _wall.kind_of(ppath, name)
                        if kind == "still":
                            save_photo(name, ppath)
                        elif kind in ("gif", "video"):
                            try:
                                save_photo_anim(name, ppath)
                            except Exception as e:
                                print("clip for the Pixoo: %r" % e, flush=True)
                                _wall.add(name, ppath)      # it may still do for the wall
                                wall_only += 1
                                continue
                        _wall.add(name, ppath)
                        done += 1
                    except Exception as e:
                        print("upload: %r" % e, flush=True)
                        failed += 1      # a bad file shouldn't lose the rest
            finally:
                for _n, p in parts:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                if tmp:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            wrong = [w for w in (
                "%d couldn't be opened." % failed if failed else "",
                "%d only went to the wall board. The Pixoo's copy didn't work." % wall_only if wall_only else "",
                "You have %d already. Delete some first." % MAX_PHOTOS if full else "") if w]
            said = "Added %d." % done if done or not wrong else ""
            self._page("" if wrong else said, " ".join([said, *wrong]).strip() if wrong else "", 400 if wrong else 200)
            return

        if path == "/crop":
            raw = self.rfile.read(n).decode()
            form = dict(parse_qsl(raw, keep_blank_values=True))
            try:
                blob = base64.b64decode(form.get("img", "").split(",")[-1])
                save_cropped(form.get("name", "photo"), blob)
                self._page("Photo added")
            except (binascii.Error, ValueError, OSError) as e:
                self._page("Could not save photo (%s)" % type(e).__name__)
            return

        if path == "/delete":
            raw = self.rfile.read(n).decode()
            name = os.path.basename(raw.split("f=", 1)[-1].split("&")[0])
            try:
                os.remove(os.path.join(PHOTO_DIR, name))
                self._page("Deleted")
            except OSError:
                self._page("Could not delete")
            return

        raw = self.rfile.read(n).decode()
        # parse_qsl rather than splitting by hand: the crop editor posts
        # base64, which is full of + and = and would come out corrupted.
        form = dict(parse_qsl(raw, keep_blank_values=True))

        action = form.get("do", "save")
        if action == "show":
            err = show_now(form)
            return self._page("" if err else "On the Pixoo now", err, 400 if err else 200)
        with SAVING:                      # one at a time, so none is lost
            msg, err = self._change(form, action)
        if err:
            return self._page(err="Could not save. " + err, code=500)
        if "changed" in form:             # the page keeps itself up to date
            return self._send(b"{}", "application/json")
        self._page(msg)

    def _change(self, form, action):
        """Save the Pixoo's settings, or pass on a command. (what to say, what went wrong)"""
        cfg = load()
        # Logged so `journalctl -u control` shows exactly which fields the
        # browser submitted. A checkbox that never arrives and one that
        # arrives unchecked look identical in the saved file.
        print("POST %s fields=%s" % (action, sorted(form)), flush=True)

        if action == "save":
            form = together.merged(as_form(cfg), form)
            cfg["screens"] = {k: (k in form) for k in KEYS}
            if not any(cfg["screens"].values()):
                cfg["screens"]["flag"] = True   # a dark board reads as broken
            cfg["always"] = needed.update(cfg["always"], form, needed.SCREENS)
            if "has_photos" in form:
                cfg["photos"] = {k: "ph_" + k in form for k in WHOSE}
            cfg["back"] = backon.update(cfg["back"], form, KEYS + WHOSE, lambda k: {**cfg["screens"], **cfg["photos"]}[k])
            had, cfg["dwell"] = cfg["dwell"], {}
            for k in KEYS:
                v = form.get("d_" + k, "")
                # A page from before it sent only what changed sends the usual times too.
                if v.isdigit() and ("changed" in form or k in had or int(v) != together.USUALLY[k]):
                    cfg["dwell"][k] = max(DWELL_MIN, min(DWELL_MAX, int(v)))
            speed = form.get("race_scroll_speed", str(cfg["race_scroll_speed"]))
            if speed.isdigit():
                cfg["race_scroll_speed"] = max(2, min(12, int(speed)))
            if form.get("weather_look") in dict(LOOKS):
                cfg["weather_look"] = form["weather_look"]
            if form.get("order"):
                cfg["order"] = together.in_order(form["order"].split(","), KEYS)
            cfg["pin"] = form.get("pin") if form.get("pin") in KEYS else None
            msg = "Saved"
        else:
            cfg["command"] = action
            cfg["command_id"] = int(time.time())
            msg = "Refreshing" if action == "refresh" else "Restarting board"

        return msg, save(cfg)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("control panel on http://0.0.0.0:%d  (state: %s)" % (PORT, STATE))
    # Threaded because uploads are slow. A single-threaded server spent the
    # whole of an ffmpeg transcode refusing every other request, so the panel
    # looked crashed for minutes at a time from a phone.
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
