"""
signpage.py — the control panel's page for the LED sign.

Send a message, or set a countdown. Both go in sign.json, which ticker.py
reads every ten seconds. This file never talks to the sign itself: Bluetooth
takes one connection at a time, and that belongs to the ticker.
"""

import datetime as dt
import html
import json
import os
import time

from config import DATA_DIR
from signemoji import EMOJI, PICK
from signfont import GLYPHS

SIGN = os.path.join(DATA_DIR, "sign.json")
MAX_TEXT, MAX_NAME, MAX_COUNTDOWNS = 90, 30, 10
COLORS = ("white", "red", "orange", "yellow", "green", "cyan", "blue", "purple")
STAY = (("5", "5 min"), ("30", "30 min"), ("120", "2 hours"), ("0", "Until I clear it"))
FOREVER = 10 * 365 * 24 * 60


def load():
    try:
        with open(SIGN) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {"message": d.get("message"), "countdowns": d.get("countdowns") or []}


def save(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SIGN + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, SIGN)


def tidy(text, limit):
    """What the sign can draw: phone punctuation made plain, emoji we
    haven't drawn dropped."""
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2014", "-"), ("\u2013", "-"), ("\u2026", "...")):
        text = text.replace(a, b)
    text = "".join(c if c in GLYPHS or c in EMOJI else " " if c.isspace() else ""
                   for c in text.upper())
    return " ".join(text.split())[:limit].strip()


def post(text, color, minutes, sender="", now=None):
    """Put a message up. Returns what went wrong, or ""."""
    now = now or time.time()
    d = load()
    d["message"] = {"text": text, "color": color if color in COLORS else "white",
                    "sent": now, "until": now + minutes * 60, "from": sender}
    try:
        save(d)
    except OSError as e:
        return "Could not save: %s" % e
    return ""


def handle(form):
    """Apply one form. Returns what went wrong, or ""."""
    d, do = load(), form.get("do")
    if do == "message":
        text = tidy(form.get("text", ""), MAX_TEXT)
        if not text:
            return "Type a message first. The sign can only show the emoji offered here."
        stay = form.get("stay") if form.get("stay") in dict(STAY) else "5"
        return post(text, form.get("color"), int(stay) or FOREVER)
    elif do == "clear":
        d["message"] = None
    elif do == "countdown":
        name = tidy(form.get("name", ""), MAX_NAME)
        try:
            date = dt.date.fromisoformat(form.get("date", ""))
        except ValueError:
            return "Pick a date."
        if not name:
            return "Give the countdown a name."
        today = dt.date.today()
        if date < today:
            return "That date has already passed."
        kept = [c for c in d["countdowns"]
                if c["date"] >= today.isoformat() and c["name"] != name]
        if len(kept) >= MAX_COUNTDOWNS:
            return "That's %d countdowns already. Remove one first." % MAX_COUNTDOWNS
        d["countdowns"] = kept + [{"name": name, "date": date.isoformat()}]
    elif do == "remove":
        d["countdowns"] = [c for c in d["countdowns"] if c["name"] != form.get("name")]
    elif do in ("guest", "unguest", "night"):
        import guest
        try:
            return (guest.add(form.get("name", "")) if do == "guest" else
                    guest.remove(form.get("name")) if do == "unguest" else
                    guest.set_night(form.get("name"), form.get("on") == "1"))
        except OSError as e:
            return "Could not save: %s" % e
    else:
        return "Nothing to do."
    try:
        save(d)
    except OSError as e:
        return "Could not save: %s" % e
    return ""


def preview(form, limit=MAX_TEXT):
    """What a form would put on the sign, as JSON for the page to draw."""
    import signlink
    if form.get("do") == "countdown":
        import ticker
        try:
            parts = ticker.countdown_parts(tidy(form.get("name", ""), MAX_NAME),
                                           form.get("date", ""), dt.datetime.now())
        except ValueError:
            parts = []
        still = False
    else:
        text = tidy(form.get("text", ""), limit)
        color = form.get("color") if form.get("color") in COLORS else "white"
        parts, still = [(color, text + "    ")] if text else [], True
    return json.dumps(signlink.preview(parts, still) if parts else {"shapes": []})


# Draws the preview. Shared with guest.py, whose page allows only this script.
SCRIPT = r"""
document.querySelectorAll("form[data-preview]").forEach(form => {
  const box = form.querySelector(".pv"), cv = box.querySelector("canvas"),
        say = box.querySelector("p"), g = cv.getContext("2d"), S = 8;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let pic = null, began = 0, timer = 0, asked = 0;
  function draw(offset){
    g.fillStyle = "#000"; g.fillRect(0, 0, cv.width, cv.height);
    g.fillStyle = "#1d1d1d";
    for (let y = 0; y < 16; y++) for (let x = 0; x < 96; x++) dot(x, y);
    if (!pic) return;
    for (const s of pic.shapes){
      g.fillStyle = s.color;
      s.rows.forEach((row, y) => { for (let i = 0; i < row.length; i++){
        const x = s.x + i + offset;
        if (row[i] === "1" && x >= 0 && x < 96) dot(x, y);
      }});
    }
  }
  function dot(x, y){ g.beginPath(); g.arc(x*S + S/2, y*S + S/2, S*.4, 0, 7); g.fill(); }
  function frame(t){
    if (pic && !pic.still && !calm){
      if (!began) began = t;
      draw(96 - Math.floor((t - began) / 30) % (pic.width + 96));
    }
    requestAnimationFrame(frame);
  }
  async function ask(){
    const n = ++asked;
    try {
      const r = await fetch(form.dataset.preview + "?" + new URLSearchParams(new FormData(form)));
      const p = await r.json();
      if (n !== asked) return;               // a newer keystroke won
      pic = p.shapes.length ? p : null; began = 0;
      box.hidden = !pic;
      if (pic){
        draw(0);
        say.textContent = pic.still ? "Fits, so it will stand still."
          : "Too long to stand still, so it will scroll. The real speed may differ.";
      }
    } catch (e) { box.hidden = true; }
  }
  form.querySelectorAll(".emo button").forEach(b => b.addEventListener("click", () => {
    const t = form.querySelector("input[name=text]"), a = t.selectionStart, z = t.selectionEnd;
    if (t.value.length - (z - a) + b.textContent.length > t.maxLength) return;
    t.setRangeText(b.textContent, a, z, "end");
    form.dispatchEvent(new Event("input"));
  }));
  form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(ask, 150); });
  if (!calm) requestAnimationFrame(frame);
  ask();
});
"""
PICKER = '<div class="emo" role="group" aria-label="Add an emoji">%s</div>' % "".join(
    '<button type="button">%s</button>' % (c + ("\ufe0f" if c in "\u2764\u2b50\u2615" else ""))
    for c in PICK)
PREVIEW = ('<div class="pv" hidden><canvas width="768" height="128" role="img" '
           'aria-label="Preview of the sign"></canvas><p class="hint" role="status"></p></div>')

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-title" content="Sign">
<title>LED sign</title>
<style>
:root{--bg:#100f0d;--panel:#1b1917;--sunk:#232120;--rail:#37342f;
      --dust:#f0ebe0;--slate:#a39b8e;--sodium:#e8b93f;--red:#e8756c}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--dust);font:17px/1.45 system-ui,-apple-system,sans-serif;
     max-width:560px;margin:0 auto;padding:18px 16px 60px}
a{color:var(--sodium)}
h1{font-size:26px;margin:10px 0 18px}
h2{font-size:18px;margin-bottom:12px}
section{background:var(--panel);border-radius:14px;padding:16px;margin-bottom:16px}
label.f,legend{display:block;font-size:15px;color:var(--slate);margin:14px 0 6px}
legend{margin-top:0}
fieldset{border:0;margin-top:16px}
input[type=text],input[type=date]{width:100%;min-height:48px;padding:11px 12px;font:inherit;
  color:var(--dust);background:var(--sunk);border:1px solid var(--rail);border-radius:10px;
  color-scheme:dark}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chips label{position:relative}
.chips input{position:absolute;inset:0;opacity:0;width:100%;height:100%;cursor:pointer}
.chips span{display:flex;align-items:center;gap:8px;min-height:44px;padding:0 14px;
  background:var(--sunk);border:2px solid transparent;border-radius:10px}
.chips i{width:14px;height:14px;border-radius:50%}
.chips input:checked+span{border-color:var(--sodium)}
input:focus-visible,button:focus-visible,.chips input:focus-visible+span{
  outline:3px solid var(--dust);outline-offset:2px}
button{width:100%;min-height:50px;margin-top:18px;font:inherit;font-weight:700;
  color:#12100c;background:var(--sodium);border:0;border-radius:11px;cursor:pointer}
button.quiet{width:auto;min-height:44px;margin:0;padding:0 14px;font-weight:600;
  color:var(--dust);background:var(--sunk)}
.item{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--rail)}
.item div{flex:1;min-width:0;overflow-wrap:anywhere}
.item small{display:block;color:var(--slate);font-size:15px}
.emo{display:grid;grid-template-columns:repeat(8,1fr);gap:4px;margin-top:10px}
.emo button{width:auto;min-height:44px;margin:0;padding:0;font-size:22px;background:var(--sunk)}
.pv{margin-top:18px}
.pv canvas{display:block;width:100%;border-radius:8px;border:1px solid var(--rail)}
.pv .hint{margin:8px 0 0}
.hint{color:var(--slate);font-size:15px;margin-bottom:8px}
.guest{padding:12px 0;border-bottom:1px solid var(--rail)}
.guest .acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.guest input[readonly]{margin-top:8px;font-size:15px}
.ok{color:#7ddc78;background:var(--panel);border-radius:14px;padding:14px 16px;margin-bottom:16px}
.err{color:var(--red);background:var(--panel);border-radius:14px;padding:14px 16px;margin-bottom:16px}
</style></head><body>
<a href="/">&larr; Board</a>
<h1>LED sign</h1>
{{ERR}}
<section><h2>Message</h2>{{NOW}}
<form method="post" action="/sign" data-preview="/sign/preview">
<input type="hidden" name="do" value="message">
<label class="f" for="text">Text</label>
<input type="text" id="text" name="text" maxlength="{{MAX}}" autocomplete="off" required>{{PICKER}}
<fieldset><legend>Color</legend><div class="chips">{{COLORS}}</div></fieldset>
<fieldset><legend>Keep it up for</legend><div class="chips">{{STAY}}</div></fieldset>
{{PREVIEW}}<button>Send to sign</button></form></section>
<section><h2>Countdowns</h2>{{LIST}}
<form method="post" action="/sign" data-preview="/sign/preview">
<input type="hidden" name="do" value="countdown">
<label class="f" for="name">Name</label>
<input type="text" id="name" name="name" maxlength="{{MAXNAME}}" autocomplete="off" placeholder="Christmas" required>
<label class="f" for="date">Date</label>
<input type="date" id="date" name="date" min="{{TODAY}}" required>
{{PREVIEW}}<button>Add countdown</button></form></section>
<section><h2>Guest links</h2>
<p class="hint">Lets someone send messages from anywhere, and nothing else. Anyone who has the link can use it.</p>{{GUESTS}}
<form method="post" action="/sign">
<input type="hidden" name="do" value="guest">
<label class="f" for="guest">Their name</label>
<input type="text" id="guest" name="name" maxlength="30" autocomplete="off" required>
<button>Make a link</button></form></section>
<script>{{SCRIPT}}</script></body></html>"""

SWATCH = {"white": "#fff", "red": "#f00", "orange": "#ff7a1a", "yellow": "#ffd21f",
          "green": "#0f0", "cyan": "#0ff", "blue": "#4a6bff", "purple": "#a64dff"}


def _chips(name, options, chosen):
    return "".join(
        '<label><input type="radio" name="%s" value="%s"%s><span>%s%s</span></label>' % (
            name, value, " checked" if value == chosen else "",
            '<i style="background:%s"></i>' % SWATCH[value] if value in SWATCH else "",
            label) for value, label in options)


def _item(title, small, do, button, name=""):
    e = html.escape
    return ('<div class="item"><div>%s<small>%s</small></div><form method="post" action="/sign">'
            '<input type="hidden" name="do" value="%s"><input type="hidden" name="name" value="%s">'
            '<button class="quiet" aria-label="%s %s">%s</button></form></div>' % (
                e(title), e(small), do, e(name), button, e(title), button))


def _guests():
    import guest
    lst, e = guest.guests(), html.escape
    if not lst:
        return ""
    base, out = guest.address(), ""
    if not base:
        out = '<p class="hint">Links work once Tailscale is set up on the Pi. See the README.</p>'
    for g in lst:
        night = bool(g.get("night"))
        link = ('<input type="text" readonly aria-label="Link for %s" value="%s/%s">' % (
            e(g["name"]), e(base), e(g["token"]))) if base else ""
        acts = "".join(
            '<form method="post" action="/sign"><input type="hidden" name="do" value="%s">'
            '<input type="hidden" name="name" value="%s">%s<button class="quiet">%s</button></form>'
            % (do, e(g["name"]), extra, label) for do, extra, label in (
                ("night", '<input type="hidden" name="on" value="%d">' % (not night),
                 "Stop night messages" if night else "Allow at night"),
                ("unguest", "", "Turn off link")))
        out += '<div class="guest"><strong>%s</strong>%s<div class="acts">%s</div></div>' % (
            e(g["name"]), link, acts)
    return out


def page(err=""):
    d, now, today = load(), time.time(), dt.date.today()
    msg, up = d["message"], ""
    if msg and msg["until"] > now:
        left = (msg["until"] - now) / 60
        who = "From %s. " % msg["from"] if msg.get("from") else ""
        up = _item(msg["text"], who + "On the sign until you clear it" if left > 60 * 24 * 365
                   else who + "On the sign until " + dt.datetime.fromtimestamp(
                       msg["until"]).strftime("%-I:%M %p"), "clear", "Clear")
    rows = ""
    for c in sorted(d["countdowns"], key=lambda c: c["date"]):
        date = dt.date.fromisoformat(c["date"])
        days = (date - today).days
        if days >= 0:
            rows += _item(c["name"], "%s, %s" % (date.strftime("%b %-d, %Y"), {
                0: "today", 1: "tomorrow"}.get(days, "%d days" % days)),
                "remove", "Remove", c["name"])
    out = PAGE
    for key, value in (
            ("ERR", '<p class="err" role="alert">%s</p>' % html.escape(err) if err else ""),
            ("NOW", up), ("LIST", rows), ("GUESTS", _guests()),
            ("PREVIEW", PREVIEW), ("PICKER", PICKER), ("SCRIPT", SCRIPT), ("MAXNAME", str(MAX_NAME)), ("MAX", str(MAX_TEXT)),
            ("COLORS", _chips("color", [(c, c.capitalize()) for c in COLORS], "white")),
            ("STAY", _chips("stay", STAY, "30")), ("TODAY", today.isoformat())):
        out = out.replace("{{%s}}" % key, value)
    return out
