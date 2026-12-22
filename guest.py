"""
guest.py — the one page of this board that may be reached from outside.

    python3 guest.py              # what guest.service runs, on 127.0.0.1:8082

A guest gets a private link and can do one thing with it: put a short message
on the LED sign. This is its own process on its own port, listening only on
this machine, so that `tailscale funnel` can publish it without publishing
control.py, which has no password.

Links live in guests.json beside this file. They are deliberately not in
DATA_DIR: nginx serves that directory to the whole network.
"""

import fcntl
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl

import signpage

PORT = 8082
HERE = os.path.dirname(os.path.abspath(__file__))
GUESTS = os.path.join(HERE, "guests.json")
MAX_BODY, MAX_TEXT, PER_HOUR, MAX_GUESTS = 4096, 60, 10, 10
STAY = (("5", "5 min"), ("30", "30 min"))
TOKEN = re.compile(r"/([A-Za-z0-9_-]{22,64})(/preview)?")


# ---------------------------------------------------------------- the list

def guests():
    try:
        with open(GUESTS) as f:
            return json.load(f)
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
        tmp = GUESTS + ".tmp"
        with open(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w") as f:
            json.dump(lst, f)
        os.replace(tmp, GUESTS)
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
                    "night": False, "sent": []})
    return ""


def remove(name):
    with changing() as lst:
        lst[:] = [g for g in lst if g["name"] != name]
    return ""


def set_night(name, on):
    with changing() as lst:
        for g in lst:
            if g["name"] == name:
                g["night"] = bool(on)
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

def send(token, form, now=None):
    """Returns what went wrong, or ""."""
    now = now or time.time()
    text = signpage.tidy(form.get("text", ""), MAX_TEXT)
    if not text:
        return "Type a message first. Emoji can't be shown."
    from config import NIGHT_END, NIGHT_START
    hour = time.localtime(now).tm_hour
    with changing() as lst:
        g = next((g for g in lst if hmac.compare_digest(g["token"], token)), None)
        if not g:
            return "This link has been turned off."
        if not g.get("night") and (hour >= NIGHT_START or hour < NIGHT_END):
            return "The sign is asleep for the night. Try again in the morning."
        g["sent"] = [t for t in g.get("sent") or [] if now - t < 3600]
        if len(g["sent"]) >= PER_HOUR:
            return "That's a lot of messages. Try again in a little while."
        g["sent"].append(now)
        name = g["name"]
    return signpage.post(text, form.get("color"), 30 if form.get("stay") == "30" else 5,
                         name, now)


# ---------------------------------------------------------------- the page

def page(token, nonce, err="", sent=False):
    style = signpage.PAGE[signpage.PAGE.index("<style>"):signpage.PAGE.index("</style>") + 8]
    note = ('<p class="err" role="alert">%s</p>' % html.escape(err) if err else
            '<p class="ok" role="status">Sent! It should be up in about 15 seconds.</p>'
            if sent else "")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex,nofollow">'
            '<meta name="apple-mobile-web-app-title" content="Sign">'
            '<title>Send to the sign</title>' + style + '</head><body>'
            '<h1>Send to the sign</h1>' + note + '<section>'
            '<form method="post" action="/%s" data-preview="/%s/preview">'
            '<label class="f" for="text">Message</label>'
            '<input type="text" id="text" name="text" maxlength="%d" autocomplete="off" required>'
            '<fieldset><legend>Color</legend><div class="chips">%s</div></fieldset>'
            '<fieldset><legend>Keep it up for</legend><div class="chips">%s</div></fieldset>'
            '%s<button>Send to sign</button></form></section>'
            '<script nonce="%s">%s</script></body></html>' % (
                token, token, MAX_TEXT, signpage._chips("color", [(c, c.capitalize())
                                                    for c in signpage.COLORS], "white"),
                signpage._chips("stay", STAY, "5"), signpage.PREVIEW, nonce,
                signpage.SCRIPT))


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
                         + ("script-src 'nonce-%s'; connect-src 'self'; " % nonce
                            if nonce else "") +
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _guest(self):
        m = TOKEN.fullmatch(self.path.split("?")[0])
        if m and find(m.group(1)) and (self.command != "POST" or not m.group(2)):
            return m.group(1)
        self.close_connection = True
        self._reply(404, "Not found")
        return None

    def do_GET(self):
        token = self._guest()
        path, _, query = self.path.partition("?")
        if token and path.endswith("/preview"):
            self._reply(200, signpage.preview({**dict(parse_qsl(query[:2000])), "do": "message"},
                                              MAX_TEXT), kind="application/json")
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
        if not n.isdigit() or int(n) > MAX_BODY:
            self.close_connection = True
            return self._reply(413, "Too large")
        form = dict(parse_qsl(self.rfile.read(int(n)).decode("utf-8", "replace")))
        err = send(token, form)
        if err:
            return self._page(400, token, err=err)
        self._reply(303, location="/%s?sent" % token)

    def log_message(self, *a):
        pass                              # the path is the password


if __name__ == "__main__":
    print("guest page on 127.0.0.1:%d" % PORT, flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
