"""
guest.py — the one page of this board that may be reached from outside.

    python3 guest.py              # what guest.service runs, on 127.0.0.1:8082

A guest gets a private link and can do two things with it: put a short message
on the LED sign, and a photo on the Pixoo (see guestphotos.py). This is its own process on its own port, listening only on
this machine, so that `tailscale funnel` can publish it without publishing
control.py, which has no password.

Links live in guests.json beside this file. They are deliberately not in
DATA_DIR: nginx serves that directory to the whole network.
"""

import datetime as dt
import fcntl
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl

import guestphotos
import photoedit
import safefile
import signpage

PORT = 8082
HERE = os.path.dirname(os.path.abspath(__file__))
GUESTS = os.path.join(HERE, "guests.json")
MAX_BODY, MAX_TEXT, MAX_GUESTS = 4096, 60, 10
MOST_AT_ONCE = 24                     # visitors
LONGEST = 120                         # minutes a message can last
TOKEN = re.compile(r"/([A-Za-z0-9_-]{22,64})(/preview|/photo|/clip)?")


# ---------------------------------------------------------------- the list

def guests():
    try:
        return safefile.read(GUESTS)
    except (OSError, ValueError):
        return []


@contextmanager
def changing():
    """The list, saved on the way out. The panel and this page both write it."""
    fd = os.open(os.path.join(os.path.dirname(GUESTS), "guests.lock"),
                 os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        lst = guests()
        yield lst
        safefile.write(GUESTS, lst, 0o600)
    finally:
        os.close(fd)


def add(name):
    name = " ".join(str(name).split())[:30]
    if not name:
        return "Give the guest a name."
    with changing() as lst:
        if any(g["name"].lower() == name.lower() for g in lst):
            return "There's already a link for %s." % name
        if len(lst) >= MAX_GUESTS:
            return "That's %d guests already." % MAX_GUESTS
        lst.append({"name": name, "token": secrets.token_urlsafe(24),
                    "night": False})
    return ""


def remove(name):
    with changing() as lst:
        lst[:] = [g for g in lst if g["name"] != name]
    return ""


def rules(g, several=None):
    """What this guest may do, with anything never set at its usual."""
    if several is None:
        several = len(guests()) > 1
    most = g.get("most", LONGEST)

    def number(key, high):
        v = g.get(key, 0)
        return max(0, min(high, int(v))) if isinstance(v, (int, float)) else 0
    return {"on": bool(g.get("on", True)), "night": bool(g.get("night", False)),
            "now": bool(g.get("now", True)),              # shows at once, or waits a turn
            "gap": number("gap", 86400),                  # seconds between messages
            "daily": number("daily", 1000),               # how many messages
            "per": "hour" if g.get("per") == "hour" else "day",
            "ends": number("ends", 1 << 40),              # when the link stops; 0s are never
            "chores": bool(g.get("chores", False)),       # may check off reminders
            "photos": g.get("photos") if g.get("photos") in ("ask", "off") else "show",
            "sign": bool(g.get("sign", several)),         # their name on the sign
            "most": max(5, min(LONGEST, int(most))) if isinstance(most, (int, float)) else LONGEST}


def set_rules(name, **new):
    with changing() as lst:
        for g in lst:
            if g["name"] == name:
                g.update({k: v for k, v in new.items() if k in rules(g, False)})
    return ""


def renew(name):
    """A new link. The old one stops working."""
    with changing() as lst:
        for g in lst:
            if g["name"] == name:
                g["token"] = secrets.token_urlsafe(24)
    return ""


def find(token):
    found = None
    for g in guests():                    # look at all, so timing says nothing
        if hmac.compare_digest(g["token"], token):
            found = g
    return found


def address():
    """This machine's public name, once Tailscale is set up. Else ""."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], timeout=3,
                             capture_output=True, text=True).stdout
        name = (json.loads(out).get("Self") or {}).get("DNSName") or ""
        return "https://" + name.rstrip(".") if name else ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


# ---------------------------------------------------------------- sending

ENDED = "This link has ended."
PAUSED = "Your link is paused right now. Try again later."


def name_on_sign(g):
    """Their name, usually once there's more than one guest to tell apart."""
    return signpage.tidy(g["name"], 12) if rules(g)["sign"] else ""


def _period(g, now):
    """The hour or the day this link's limit is counting in."""
    return dt.datetime.fromtimestamp(now).strftime(
        "%Y-%m-%d %H" if rules(g, False)["per"] == "hour" else "%Y-%m-%d")


def used(g, now):
    """How many went through this hour, or today."""
    return g.get("count", 0) if g.get("day") == _period(g, now) else 0


def _span(secs):
    hours, rest = divmod(int(secs), 3600)
    return " ".join(x for x in ("%d hr" % hours if hours else "", signpage._time(rest)) if x)


def _count(token, now):
    """Take one from this link's allowance. Returns why not, or ""."""
    with changing() as lst:               # checked and counted in one go
        g = next((g for g in lst if g["token"] == token), None)
        if not g:
            return "This link has been turned off."
        can, sent = rules(g, False), used(g, now)
        if can["daily"] and sent >= can["daily"]:
            if can["per"] == "hour":
                return "That's all for this hour. Try again in %s." % _span(
                    60 * (60 - dt.datetime.fromtimestamp(now).minute))
            return "That's all for today. Try again tomorrow."
        left = g.get("last", 0) + can["gap"] - now
        if can["gap"] and 0 < left <= can["gap"]:
            return "You can send another in %s." % _span(
                left if left < 60 else 60 * -(-left // 60))
        g.update(day=_period(g, now), count=sent + 1, last=now)
    return ""


def allowance(g, now):
    """What the page says about this link's limits, or ""."""
    can, says = rules(g, False), []
    if can["gap"]:
        says.append("One every %s." % _span(can["gap"]))
    if can["daily"]:
        says.append("%d left %s." % (max(0, can["daily"] - used(g, now)),
                                     "this hour" if can["per"] == "hour" else "today"))
    if says and can["photos"] != "off":
        says.append("Messages, photos and videos all count.")
    return " ".join(says)


_photos = threading.Lock()


def send_photo(token, blob, now=None, clip=False):
    """(what went wrong or "", what to tell them)."""
    now = now or time.time()
    g = find(token)
    if not g:
        return "This link has been turned off.", ""
    can = rules(g)
    if not can["on"]:
        return PAUSED, ""
    if can["ends"] and now >= can["ends"]:
        return ENDED, ""
    if can["photos"] == "off":
        return "This link can't send photos or videos.", ""
    import ticker
    if not ticker.settings(signpage.load())["guests"]:
        return "Photos and videos are turned off right now. Try again later.", ""
    img = guestphotos.read_clip(blob) if clip else guestphotos.read(blob)
    if not img:
        return "That %s didn't come through. Try another." % ("clip" if clip else "photo"), ""
    with _photos:                         # counted and kept one at a time
        if guestphotos.full(g["name"], now):
            return "That's all there's room for today. Try again tomorrow.", ""
        why = _count(token, now)
        if why:
            return why, ""
        first = can["photos"] == "ask"
        try:
            guestphotos.keep(img, g["name"], guestphotos.WAITING if first else guestphotos.SHOWN, now)
        except OSError:
            return "That couldn't be saved. Try again later.", ""
    return "", "Sent! It gets a quick look before it goes up." if first else "Sent! It will be up soon."


def send(token, form, now=None):
    """Returns what went wrong, or ""."""
    now = now or time.time()
    text = signpage.tidy(form.get("text", ""), MAX_TEXT)
    if not text:
        return "Type a message first. The sign can only show the emoji offered here."
    import ticker
    conf = ticker.settings(signpage.load())
    night = ticker.is_night(dt.datetime.fromtimestamp(now), conf)
    g = find(token)
    if not g:
        return "This link has been turned off."
    can = rules(g)
    if not can["on"]:
        return PAUSED
    if can["ends"] and now >= can["ends"]:
        return ENDED
    if not can["night"] and night:
        return "The sign is asleep for the night. Try again in the morning."
    if signpage.load().get("off"):
        return "The sign is turned off right now. Try again later."
    stay = form.get("stay", "")
    minutes = int(stay) if stay.isascii() and stay.isdigit() else 30
    minutes = max(5, min(can["most"], minutes))
    if not conf["guests"]:
        return "Messages are turned off right now. Try again later."
    why = _count(token, now)
    if why:
        return why
    return signpage.post(text, signpage.color_of(form), minutes,
                         g["name"], now, name_on_sign(g), wait=not can["now"])


def finish(token, form, now=None):
    """Check off a reminder, if this guest may. Returns why not, or ""."""
    g, now = find(token), now or time.time()
    can = g and rules(g)
    if not g or not can["on"] or can["ends"] and now >= can["ends"] or not can["chores"]:
        return "You can't check that off from this link."
    import signhome
    with signpage.changing() as d:
        signhome.finish(d, form.get("id", ""), dt.datetime.fromtimestamp(now).astimezone())
    return ""                             # already done by somebody is done


def to_do(token, g, now):
    """The reminders that are due, with a button for each."""
    can = rules(g)
    if not can["chores"] or not can["on"] or can["ends"] and now >= can["ends"]:
        return ""
    import signhome
    rows = "".join(
        '<div class="item"><div>%s</div><form method="post" action="/%s"><input type="hidden" name="do" value="done">'
        '<input type="hidden" name="id" value="%s"><button class="quiet" aria-label="%s, done">Done</button></form></div>'
        % (html.escape(c["name"]), token, html.escape(c["id"]), html.escape(c["name"]))
        for c, _ in signhome.due(signpage.load(), dt.datetime.fromtimestamp(now).astimezone()))
    return "<section><h2>To do</h2>%s</section>" % rows if rows else ""


# ---------------------------------------------------------------- the page

def pace():
    import ticker
    return "%g" % ticker.settings(signpage.load())["pps"]




PHOTO_JS = r"""
photoEditor({clips: true, add: async (canvas, file, clip) => {
  const say = document.getElementById("upstat"), to = document.getElementById("photo").dataset;
  const blob = clip || await new Promise(ok => canvas.toBlob(ok, "image/png"));
  const r = await fetch(clip ? to.clip : to.to, {method: "POST", body: blob});
  const got = await r.json();
  say.textContent = got.say;
  say.className = got.ok ? "ok" : "err";
  return got.ok;
}});
"""


def photo_box(token, can):
    """Where to pick and crop a photo, if this guest may send them now."""
    if can["photos"] == "off" or not can["on"] or can["ends"] and time.time() >= can["ends"]:
        return ""
    editor = photoedit.HTML
    for old, new in (("Board preview", "How it will look"), (">Skip<", ">Cancel<"), (">Add to board<", ">Send it<"), (">Whole photo<", ">Show all of it<")):
        editor = editor.replace(old, new)
    return ('<section id="photo" data-to="/%s/photo" data-clip="/%s/clip"><h2>Send a photo or video</h2>'
            '<p class="hint">It goes on a small square screen, 64 dots across, so close-ups work best. Videos play up to '
            '7.5 seconds, with no sound. It\'s deleted after 24 hours unless it gets saved.</p>'
            '<input type="file" id="pick" accept="image/*,video/*">'
            '<label for="pick" class="filebtn">Choose a photo or video</label>%s<p id="upstat" role="status"></p></section>'
            % (token, token, editor))


def page(token, nonce, err="", sent=False):
    g = find(token) or {"name": ""}
    can, limits = rules(g), allowance(g, time.time())
    if not err:
        err = (PAUSED if not can["on"] else
               ENDED if can["ends"] and time.time() >= can["ends"] else "")
    style = signpage.PAGE[signpage.PAGE.index("<style>"):signpage.PAGE.index("</style>") + 8].replace("{{PIXOOCSS}}", photoedit.CSS)
    photo = photo_box(token, can) if g.get("token") else ""
    note = ('<p class="err" role="alert">%s</p>' % html.escape(err) if err else
            '<p class="ok" role="status">Sent! It will be up shortly.</p>'
            if sent else "")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex,nofollow">'
            '<meta name="apple-mobile-web-app-title" content="Sign">'
            '<title>Send to the sign</title>' + style + '</head><body data-pps="' + pace() + '">'
            '<h1>Send to the sign</h1>' + note + (to_do(token, g, time.time()) if g.get("token") else "") + '<section>'
            '<form method="post" action="/%s" data-preview="/%s/preview">'
            '<label class="f" for="text">Message</label>'
            '<input type="text" id="text" name="text" maxlength="%d" autocomplete="off" required>%s'
            '<fieldset><legend>Color</legend><div class="chips">%s%s</div></fieldset>'
            '<div style="margin-top:18px">%s</div>'
            '%s%s<button>Send to sign</button></form></section>%s'
            '<script nonce="%s">%s</script></body></html>' % (
                token, token, MAX_TEXT, signpage.PICKER, signpage._chips("color", [(c, c.capitalize())
                                                    for c in signpage.COLORS], "white"), signpage.CUSTOM,
                signpage.slider("stay", "Erase it after", min(30, can["most"]), 5, can["most"], " min", step=5)
                if can["most"] > 5 else '<p class="hint">It stays up for 5 min.</p>', signpage.PREVIEW,
                '<p class="hint">%s</p>' % limits if limits else "", photo, nonce,
                signpage.SCRIPT + (photoedit.JS + PHOTO_JS if photo else "")))


class Handler(BaseHTTPRequestHandler):
    timeout = 10                          # a stalled visitor can't hold a thread
    server_version, sys_version = "sign", ""

    def _reply(self, code, body="", location=None, nonce="", kind="text/html"):
        raw = body.encode()
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         + ("script-src 'nonce-%s'; connect-src 'self'; img-src blob:; media-src blob:; " % nonce
                            if nonce else "") +
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _guest(self):
        m = TOKEN.fullmatch(self.path.split("?")[0])
        if m and find(m.group(1)) and m.group(2) not in (
                ("/photo", "/clip") if self.command != "POST" else ("/preview",)):
            return m.group(1)
        self.close_connection = True
        self._reply(404, "Not found")
        return None

    def do_GET(self):
        token = self._guest()
        path, _, query = self.path.partition("?")
        if token and path.endswith("/preview"):
            self._reply(200, signpage.preview({**dict(parse_qsl(query[:2000])), "do": "message"},
                                              MAX_TEXT, name_on_sign(find(token))), kind="application/json")
        elif token:
            self._page(200, token, sent=query == "sent")

    def _page(self, code, token, **kw):
        nonce = secrets.token_urlsafe(16)
        self._reply(code, page(token, nonce, **kw), nonce=nonce)

    do_HEAD = do_GET

    def do_POST(self):
        token = self._guest()
        if not token:
            return
        n = self.headers.get("Content-Length") or ""
        kind = self.path.partition("?")[0].rpartition("/")[2]
        if not n.isdigit() or int(n) > {"photo": guestphotos.MAX_BYTES, "clip": guestphotos.MAX_CLIP}.get(kind, MAX_BODY):
            self.close_connection = True
            return self._reply(413, "Too large")
        if kind in ("photo", "clip"):
            err, say = send_photo(token, self.rfile.read(int(n)), clip=kind == "clip")
            return self._reply(400 if err else 200, json.dumps({"ok": not err, "say": err or say}), kind="application/json")
        form = dict(parse_qsl(self.rfile.read(int(n)).decode("utf-8", "replace")))
        done = form.get("do") == "done"
        err = finish(token, form) if done else send(token, form)
        if err:
            return self._page(400, token, err=err)
        self._reply(303, location="/%s%s" % (token, "" if done else "?sent"))

    def log_message(self, *a):
        pass                              # the path is the password


class Server(ThreadingHTTPServer):
    """Anyone on the internet can knock, so only so many at a time. The rest
    are turned away rather than slowing the Pi down for everything else."""
    daemon_threads = True
    room = threading.BoundedSemaphore(MOST_AT_ONCE)

    def process_request(self, request, client_address):
        if not self.room.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.room.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.room.release()


if __name__ == "__main__":
    print("guest page on 127.0.0.1:%d" % PORT, flush=True)
    Server(("127.0.0.1", PORT), Handler).serve_forever()
