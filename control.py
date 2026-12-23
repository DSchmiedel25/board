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
import tempfile
import json
import os
import subprocess
import re
import time
from urllib.parse import parse_qsl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from config import DATA_DIR, HOMEKIT_TOKEN
except ImportError:
    DATA_DIR = "/var/www/html/data"
    HOMEKIT_TOKEN = ""

# The wall board's grid lives in its own module: it has nothing to do with
# the Pixoo rotation this file otherwise manages, and keeping the editor's
# markup out of here stops one page's bug from taking the other down.
import layout as _layout
import signpage as _signpage
import together
import wallmedia as _wall
import wallpage as _wallpage

PORT = 8081
STATE = os.path.join(DATA_DIR, "screens.json")

HOMEKIT_FILE = os.path.join(DATA_DIR, "homekit.json")
# A reading older than this reads as stale rather than wrong — a HomePod
# whose Shortcut stopped firing should say so, not freeze on the last number
# it happened to send. Twice the intended post interval gives one missed run
# some slack before the card admits anything.
HOMEKIT_STALE_S = 60 * 60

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

SCREENS = together.SCREENS
KEYS = [k for k, _l, _d in SCREENS]

DWELL_MIN, DWELL_MAX = 4, 90
# Matches board.py's time-of-day plan for a normal afternoon; the slider only
# writes a value once you move it, so untouched screens keep following the
# race-night / morning schedules.
DWELL_HINT = {"flag": 14, "weather": 14, "nascar": 12, "podium": 10,
              "radar": 10, "starlink": 12, "photo": 12, "services": 10, "jellyfin": 18, "agenda": 12, "pi": 8, "holiday": 12, "power": 12}

DEFAULTS = {"screens": {k: True for k in KEYS}, "pin": None,
            "brightness": "auto", "dwell": {}, "race_scroll_speed": 5, "command": None,
            "command_id": 0}


def load():
    try:
        with open(STATE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    out = dict(DEFAULTS)
    scr = saved.get("screens")
    out["screens"] = {k: bool((scr or {}).get(k, True)) for k in KEYS}
    out["pin"] = saved.get("pin") if saved.get("pin") in KEYS else None
    b = saved.get("brightness", "auto")
    out["brightness"] = b if (b == "auto" or isinstance(b, (int, float))) else "auto"
    dw = saved.get("dwell")
    out["dwell"] = {k: int(v) for k, v in (dw or {}).items()
                    if k in KEYS and str(v).isdigit()}
    speed = saved.get("race_scroll_speed", 5)
    if isinstance(speed, int) and not isinstance(speed, bool):
        out["race_scroll_speed"] = max(2, min(12, speed))
    out["order"] = together.in_order(saved.get("order"), KEYS)
    out["command_id"] = saved.get("command_id") or 0
    return out


def save(cfg):
    """Returns an error string, or "" on success.

    A failed write used to be invisible: the page re-rendered from the
    unchanged file, so a switch appeared to flip itself back. Now it says so.
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cfg, f)
        os.replace(tmp, STATE)      # atomic: board.py never reads half a file
        return ""
    except OSError as e:
        return "%s: %s" % (type(e).__name__, e)


# ---------------------------------------------------------------- homekit

def homekit_readings():
    """Everything a Shortcut has ever posted, keyed by sensor id.

    Read fresh on every request rather than cached in memory — this process
    can go a long time between deploys, and a stale in-memory copy would mean
    a restart is the only way a corrected reading ever shows up.
    """
    try:
        with open(HOMEKIT_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def number(value):
    """Shortcuts sends "70.5°F" or "41%" as readily as a number."""
    found = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    if not found:
        raise ValueError("no number")
    return float(found.group().replace(",", "."))


def degrees(value):
    """Fahrenheit, whatever the phone is set to."""
    n = number(value)
    return round(n * 9 / 5 + 32, 1) if re.search(r"\dC|° ?C", str(value).replace(" ", "")) else n


def save_homekit_reading(sensor_id, label, temp_f, humidity):
    """Merges one sensor's reading into the file rather than overwriting it.

    Each HomePod's Shortcut posts on its own schedule, so a naive overwrite
    would mean the last one to post is the only one that ever shows —
    exactly what happened to the pihole card before it learned to keep
    last-known-good per key instead of per file.
    """
    data = homekit_readings()
    data[sensor_id] = {"label": label, "temp_f": temp_f,
                        "humidity": humidity, "ts": time.time()}
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = HOMEKIT_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, HOMEKIT_FILE)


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
    subprocess.run([
        "ffmpeg", "-y", "-i", path,
        "-t", str(PIXOO_ANIM_MAX_SEC),
        "-vf", vf,
        "-loop", "0",
        out,
    ], capture_output=True, timeout=60, check=True)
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
        '<div class="shot"><img src="/photo/%s" alt="" loading="lazy">'
        '<form method="post" action="/delete" data-sure="Delete this photo from the Pixoo?">'
        '<input type="hidden" name="f" value="%s">'
        '<button type="submit" aria-label="Delete photo"><span>&times;</span></button></form></div>'
        % (f, f) for f in shots)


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


PIXOO_CSS = r"""
#mirror{display:block;width:192px;height:192px;margin:12px auto;border-radius:10px;
        image-rendering:pixelated;background:var(--sunk)}
.hrow{display:flex;align-items:center;gap:10px;padding:7px 0;
      border-bottom:1px solid var(--rail);font-size:15px}
.hrow:last-child{border-bottom:0}
.dot{width:9px;height:9px;border-radius:50%;flex:none;background:var(--slate)}
.dot.ok{background:var(--green);padding:0;margin:0;border-radius:50%} .dot.bad{background:var(--red)}
.hname{flex:1;color:var(--dust)}
.hval{color:var(--slate);font-size:13px}
/* Photo editor */
.edhead{display:flex;gap:10px;align-items:baseline;margin:14px 0 8px;
        font-family:inherit;font-size:12px;
        color:var(--slate);}
#edname{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.edstage{position:relative;width:300px;max-width:100%;margin:0 auto;
         aspect-ratio:1;background:#000;border-radius:12px;overflow:hidden;
         touch-action:none}      /* drag must not scroll the page */
#edcanvas{width:100%;height:100%;display:block;cursor:grab}
.edframe{position:absolute;inset:0;pointer-events:none;border-radius:12px;
  box-shadow:inset 0 0 0 2px rgba(255,255,255,.5)}
.edframe::before,.edframe::after{content:"";position:absolute;inset:0;
  border:1px dashed rgba(255,255,255,.22)}
.edframe::before{border-width:0 1px;left:33.33%;right:33.33%}
.edframe::after{border-width:1px 0;top:33.33%;bottom:33.33%}
.edmodes{display:flex;gap:8px;margin:12px 0 8px}
.mode{flex:1;margin:0;padding:11px;background:var(--sunk);color:var(--slate);
      font-size:15px}
.mode.on{background:var(--sodium);color:#12100c}
#edzoom{width:100%;accent-color:var(--sodium)}
.edprev{display:flex;align-items:center;gap:12px;margin:12px 0}
#edout{width:64px;height:64px;image-rendering:pixelated;border-radius:8px;
       background:var(--sunk)}

/* Photos */
#pick{position:absolute;opacity:0;width:0;height:0}
.filebtn{display:block;text-align:center;padding:15px;border-radius:13px;
  background:var(--sunk);color:var(--dust);font-size:19px;font-weight:700;
  cursor:pointer}
.gal{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:14px}
.shot{position:relative;aspect-ratio:1}
.shot img{width:100%;height:100%;border-radius:9px;image-rendering:pixelated;
          display:block}
.shot button{position:absolute;top:-8px;right:-8px;width:44px;min-height:44px;
  margin:0;padding:0;background:none;color:#fff;font-size:18px;line-height:1}
.shot button span{display:block;width:26px;margin:0 2px 14px auto;line-height:26px;
  border-radius:50%;background:#b3392f}
.pair{display:flex;gap:10px}.pair button{margin-top:0}
.ghost{background:var(--sunk);color:var(--dust)}
.sub{color:var(--slate);font-size:15px}
.empty{color:var(--slate);font-size:14px;padding:10px 0}
"""

# Crops in the browser and posts a finished 64x64 PNG, so the Pi never handles
# a 12-megapixel JPEG and you see the exact pixels before adding them.
PIXOO_JS = r"""
setInterval(() => { if (!document.hidden)
  document.getElementById("mirror").src = "/frame.png?t=" + Date.now(); }, 2000);
(function editor(){
  const pick = document.getElementById("pick");
  const box = document.getElementById("editor");
  if (!pick || !box) return;

  const stage = document.getElementById("edcanvas");
  const cx = stage.getContext("2d");
  const out = document.getElementById("edout");
  const ox = out.getContext("2d");
  const zoom = document.getElementById("edzoom");

  let queue = [], img = null, mode = "fill", current = null;
  let scale = 1, base = 1, tx = 0, ty = 0;

  function reset(){
    const S = stage.width;
    base = (mode === "fill")
      ? Math.max(S / img.width, S / img.height)     // cover the square
      : Math.min(S / img.width, S / img.height);    // whole photo inside it
    scale = base;
    zoom.value = 100;
    tx = (S - img.width * scale) / 2;
    ty = (S - img.height * scale) / 2;
    draw();
  }

  function clamp(){
    if (mode !== "fill") return;                   // fit mode may sit centred
    const S = stage.width, w = img.width * scale, h = img.height * scale;
    tx = Math.min(0, Math.max(tx, S - w));
    ty = Math.min(0, Math.max(ty, S - h));
  }

  function paint(ctx, size){
    const k = size / stage.width;
    ctx.clearRect(0, 0, size, size);
    if (mode === "fit"){
      // blurred copy behind, so the gaps carry the photo's colour rather
      // than black bars — same treatment the posters get
      const cover = Math.max(size / img.width, size / img.height);
      ctx.save();
      ctx.filter = "blur(" + Math.max(2, size / 14) + "px) brightness(.55)";
      ctx.drawImage(img, (size - img.width * cover) / 2,
                    (size - img.height * cover) / 2,
                    img.width * cover, img.height * cover);
      ctx.restore();
    }
    ctx.drawImage(img, tx * k, ty * k, img.width * scale * k,
                  img.height * scale * k);
  }

  function draw(){ clamp(); paint(cx, stage.width); paint(ox, 64); }

  function load(file){
    document.getElementById("edname").textContent = file.name;
    document.getElementById("edcount").textContent =
      queue.length ? (queue.length + 1) + " left" : "";
    const fr = new FileReader();
    fr.onload = () => {
      img = new Image();
      img.onload = () => { box.hidden = false; reset(); };
      img.src = fr.result;
    };
    fr.readAsDataURL(file);
  }

  function next(){
    if (!queue.length){ box.hidden = true; img = null; current = null; return; }
    current = queue.shift();
    load(current);
  }

  pick.addEventListener("change", async () => {
    const all = Array.from(pick.files || []);
    /* The crop editor draws into a canvas, which can only take an image.
       Clips and GIFs have no 64x64 crop to choose anyway — the Pixoo isn't
       their destination — so they bypass the editor and post straight to
       /upload, where ffmpeg handles them. */
    const isClip = f => /^video\//.test(f.type) || /\.(gif|mp4|mov|m4v|webm)$/i.test(f.name);
    const clips = all.filter(isClip);
    queue = all.filter(f => !isClip(f));

    if (clips.length){
      const st = document.getElementById("upstat");
      st.textContent = "Uploading " + clips.length + " clip" +
                       (clips.length === 1 ? "" : "s") + " — transcoding, this can take a minute…";
      const fd = new FormData();
      clips.forEach(f => fd.append("pic", f));
      try{
        await fetch("/upload", {method: "POST", body: fd});
        st.textContent = "Clips added";
      }catch(e){
        st.textContent = "Clip upload failed";
      }
      if (!queue.length){ location.reload(); return; }
    }
    if (!queue.length) return;
    document.querySelector(".plainup").hidden = true;
    next();
  });

  zoom.addEventListener("input", () => {
    const S = stage.width, cxp = S / 2, cyp = S / 2;
    const old = scale;
    scale = base * (zoom.value / 100);
    // zoom about the middle of the frame, not the top-left corner
    tx = cxp - (cxp - tx) * (scale / old);
    ty = cyp - (cyp - ty) * (scale / old);
    draw();
  });

  document.querySelectorAll(".mode").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode").forEach(b => b.classList.remove("on"));
      btn.classList.add("on");
      mode = btn.dataset.mode;
      if (img) reset();
    });
  });

  let dragging = false, lx = 0, ly = 0;
  stage.addEventListener("pointerdown", e => {
    dragging = true; lx = e.clientX; ly = e.clientY;
    stage.setPointerCapture(e.pointerId);
  });
  stage.addEventListener("pointermove", e => {
    if (!dragging || !img) return;
    const k = stage.width / stage.getBoundingClientRect().width;
    tx += (e.clientX - lx) * k; ty += (e.clientY - ly) * k;
    lx = e.clientX; ly = e.clientY;
    draw();
  });
  stage.addEventListener("pointerup", () => { dragging = false; });

  document.getElementById("edskip").addEventListener("click", next);

  document.getElementById("edadd").addEventListener("click", async () => {
    const body = new URLSearchParams();
    body.set("img", out.toDataURL("image/png"));
    body.set("name", document.getElementById("edname").textContent || "photo");
    await fetch("/crop", {method: "POST", body,
      headers: {"Content-Type": "application/x-www-form-urlencoded"}});
    /* The crop path only ever produced the 64x64 Pixoo tile, so photos added
       this way never reached the wall gallery. Post the untouched original
       too — the wall wants the full-resolution frame, not the crop. */
    if (current){
      const fd = new FormData();
      fd.append("pic", current);
      try { await fetch("/wall/add", {method: "POST", body: fd}); } catch (e) {}
    }
    if (queue.length) next(); else location.reload();
  });
})();
"""

EDITOR = r"""
  <div id="editor" hidden>
    <div class="edhead"><span id="edcount"></span><span id="edname"></span></div>
    <div class="edstage">
      <canvas id="edcanvas" width="300" height="300"></canvas>
      <div class="edframe"></div>
    </div>
    <div class="edmodes">
      <button type="button" class="mode on" data-mode="fill">Crop to fill</button>
      <button type="button" class="mode" data-mode="fit">Whole photo</button>
    </div>
    <input type="range" id="edzoom" min="100" max="400" value="100">
    <div class="edprev">
      <canvas id="edout" width="64" height="64"></canvas>
      <span class="sub">Board preview</span>
    </div>
    <div class="pair">
      <button type="button" class="ghost" id="edskip">Skip</button>
      <button type="button" id="edadd">Add to board</button>
    </div>
  </div>"""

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
    """How the Pi is, from the board's last look."""
    import signhome
    try:
        with open(os.path.join(DATA_DIR, "state.json")) as f:
            s = json.load(f).get("sysnet") or {}
    except (OSError, ValueError, AttributeError):
        s = {}
    if not s.get("temp_c") and not s.get("disks"):
        return '<p class="hint">Nothing yet. The board checks every few minutes.</p>'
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
    return out


def room_rows():
    import signhome
    out = ""
    for key, r in sorted(homekit_readings().items()):
        try:
            new = time.time() - r["ts"] <= signhome.SENSOR_OLD
            out += _hrow("ok" if new else "bad", r.get("label") or key, "%d\u00b0%s, %s" % (
                round(r["temp_f"]), "" if r.get("humidity") is None else " %d%%" % r["humidity"], ago(r["ts"])))
        except (KeyError, TypeError):
            continue
    return out or '<p class="hint">No readings yet. %s</p>' % (
        "The README has the steps for a HomePod." if HOMEKIT_TOKEN else
        "First set HOMEKIT_TOKEN in local_config.py. The README has the steps.")


def pixoo_parts():
    """The Pixoo's share of the page: {placeholder: HTML}."""
    cfg = load()
    speed = "".join(
        '<label><input type="radio" name="race_scroll_speed" value="%d"%s><span>%s</span></label>' % (
            v, " checked" if v == cfg["race_scroll_speed"] else "", words)
        for v, words in ((2, "Slow"), (5, "Normal"), (8, "Fast"), (12, "Fastest")))
    about = {k: (label, more) for k, label, more in SCREENS}
    rows = "".join(_signpage.row(
        k, about[k][0], k, cfg["screens"][k], cfg["dwell"].get(k, DWELL_HINT.get(k, 12)), "d_" + k,
        '<p class="hint">%s</p>' % about[k][1]
        + _signpage.slider("d_" + k, "Stays up for", cfg["dwell"].get(k, DWELL_HINT.get(k, 12)),
                           DWELL_MIN, DWELL_MAX)
        + ('<fieldset><legend>Scroll speed</legend><div class="chips">%s</div></fieldset>' % speed
           if k == "podium" else "")) for k in cfg["order"])
    bright = [("auto", "Automatic")] + [(v, "%d%%" % v) for v in (10, 20, 30, 45, 60, 80, 100)]
    if cfg["brightness"] not in [v for v, _ in bright]:
        bright.append((cfg["brightness"], "%s%%" % cfg["brightness"]))
    return {"PIXOOROWS": rows, "PIXOOORDER": ",".join(cfg["order"]),
            "PIN": _signpage.select("pin", "Hold one screen", [("", "Off")] + [
                (k, label) for k, label, _ in SCREENS], cfg["pin"] or ""),
            "BRIGHT": _signpage.select("brightness", "Brightness", bright, cfg["brightness"]),
            "PHOTOS": PHOTOS + EDITOR + '<div class="gal">%s</div>' % gallery(),
            "HEALTH": health_rows(), "PI": pi_rows(), "ROOMS": room_rows(), "PIXOOCSS": PIXOO_CSS, "PIXOOJS": PIXOO_JS}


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
        if path == "/layout":
            self._send(_layout.page().encode())
            return
        if path == "/sign/cards":
            self._send(_signpage.cards_now().encode(), "application/json")
            return
        if path == "/sign/now":
            self._send(_signpage.now_up().encode(), "application/json")
            return
        if path == "/sign/preview":
            form = dict(parse_qsl(self.path.partition("?")[2]))
            self._send(_signpage.preview(form).encode(), "application/json")
            return
        if path == "/homekit/reading":
            # Same URL as the POST, GET instead — lets you confirm a
            # Shortcut actually landed without digging into the Pi's
            # filesystem over SSH.
            self._send(json.dumps(homekit_readings()).encode(), "application/json")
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
            form = dict(parse_qsl(self.rfile.read(n).decode("utf-8", "replace")))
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

        if path == "/homekit/reading":
            # Fed by an iOS Shortcut, not a browser, so this answers plain
            # JSON with real status codes rather than the HTML control panel
            # every other route in here returns.
            try:
                d = json.loads(self.rfile.read(n).decode() or "{}")
            except ValueError:
                self._send(b'{"error":"bad json"}', "application/json", 400)
                return
            if not HOMEKIT_TOKEN or d.get("token") != HOMEKIT_TOKEN:
                self._send(b'{"error":"forbidden"}', "application/json", 403)
                return
            sensor_id = re.sub(r"[^a-z0-9_-]", "", str(d.get("id", "")).lower())
            if not sensor_id:
                self._send(b'{"error":"missing id"}', "application/json", 400)
                return
            try:
                temp_f = degrees(d["temp_f"])
            except (KeyError, TypeError, ValueError):
                self._send(b'{"error":"missing temp_f"}', "application/json", 400)
                return
            humidity = d.get("humidity")
            try:
                humidity = number(humidity) if humidity is not None else None
            except (TypeError, ValueError):
                humidity = None
            label = str(d.get("label") or sensor_id).strip()[:40]
            save_homekit_reading(sensor_id, label, temp_f, humidity)
            self._send(b'{"ok":true}', "application/json")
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
            done, failed, tmp, parts = 0, 0, None, []
            try:
                tmp, _got = stream_to_disk(self.rfile, n, UPLOAD_TMP)
                parts = split_multipart_file(tmp, boundary)
                for name, ppath in parts:
                    if len(photo_files()) >= MAX_PHOTOS:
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
                            except Exception:
                                pass  # wall copy below still succeeds either way
                        _wall.add(name, ppath)
                        done += 1
                    except Exception:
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
            self._page("Added %d photo%s%s" % (done, "" if done == 1 else "s",
                       ", %d failed" % failed if failed else ""))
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

        cfg = load()
        action = form.get("do", "save")

        # Logged so `journalctl -u control` shows exactly which fields the
        # browser submitted. A checkbox that never arrives and one that
        # arrives unchecked look identical in the saved file.
        print("POST %s fields=%s" % (action, sorted(form)), flush=True)

        if action == "save":
            cfg["screens"] = {k: (k in form) for k in KEYS}
            if not any(cfg["screens"].values()):
                cfg["screens"]["flag"] = True   # a dark board reads as broken
            cfg["dwell"] = {}
            for k in KEYS:
                v = form.get("d_" + k, "")
                if v.isdigit():
                    cfg["dwell"][k] = max(DWELL_MIN, min(DWELL_MAX, int(v)))
            speed = form.get("race_scroll_speed", str(cfg["race_scroll_speed"]))
            if speed.isdigit():
                cfg["race_scroll_speed"] = max(2, min(12, int(speed)))
            if form.get("order"):
                cfg["order"] = together.in_order(form["order"].split(","), KEYS)
            cfg["pin"] = form.get("pin") if form.get("pin") in KEYS else None
            b = form.get("brightness", "auto")
            cfg["brightness"] = max(0, min(100, int(b))) if b.isdigit() else "auto"
            msg = "Saved"
        else:
            cfg["command"] = action
            cfg["command_id"] = int(time.time())
            msg = "Refreshing" if action == "refresh" else "Restarting board"

        err = save(cfg)
        if err:
            return self._page(err="Could not save. " + err, code=500)
        self._page(msg)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("control panel on http://0.0.0.0:%d  (state: %s)" % (PORT, STATE))
    # Threaded because uploads are slow. A single-threaded server spent the
    # whole of an ffmpeg transcode refusing every other request, so the panel
    # looked crashed for minutes at a time from a phone.
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
