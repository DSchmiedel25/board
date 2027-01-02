"""
signpage.py — the control panel's page for the LED sign.

Send a message, or set a countdown. Both go in sign.json, which ticker.py
reads every ten seconds. This file never talks to the sign itself: Bluetooth
takes one connection at a time, and that belongs to the ticker.
"""

import datetime as dt
import fcntl
import hashlib
import html
import json
import os
import re
import secrets
import time
from urllib.parse import quote
from contextlib import contextmanager

import safefile
import signholiday
import signhome
import signpower
import together
from config import DATA_DIR, LIFX_IP
from signemoji import EMOJI, PICK
from signfont import GLYPHS

SIGN = os.path.join(DATA_DIR, "sign.json")
LAMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".lifx.json")     # lifx_jf.py knows of one
MAX_TEXT, MAX_NAME, MAX_COUNTDOWNS = 90, 30, 10
MAX_MESSAGES = 100                    # from one person at a time
COLORS = ("white", "red", "orange", "yellow", "green", "cyan", "blue", "purple")
STAY = (("5", "5 min"), ("30", "30 min"), ("120", "2 hours"), ("0", "When I clear it"))
FOREVER = 10 * 365 * 24 * 60


def messages(d):
    """Everyone's messages, oldest first."""
    return d["messages"] if "messages" in d else [d["message"]] if d.get("message") else []


def load():
    try:
        d = safefile.read(SIGN)
    except (OSError, ValueError):
        d = {}
    d["messages"] = messages(d)
    d.pop("message", None)                # from when there was only one
    return {**d, "countdowns": d.get("countdowns") or []}


@contextmanager
def changing():
    """sign.json, saved on the way out. guest.py writes it too, hence the lock."""
    os.makedirs(DATA_DIR, exist_ok=True)
    fd = os.open(SIGN + ".lock", os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        d = load()
        yield d
        safefile.write(SIGN, d)
    finally:
        os.close(fd)


def tidy(text, limit):
    """What the sign can draw: phone punctuation made plain, emoji we
    haven't drawn dropped."""
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2014", "-"), ("\u2013", "-"), ("\u2026", "...")):
        text = text.replace(a, b)
    text = "".join(c if c in GLYPHS or c in EMOJI else " " if c.isspace() else ""
                   for c in text.upper())
    return " ".join(text.split())[:limit].strip()


def color_of(form):
    """One of the names, or a "#rrggbb" from the custom picker. Never black."""
    color, own = form.get("color"), str(form.get("custom", "")).lower()
    if color == "custom" and re.fullmatch(r"#[0-9a-f]{6}", own) and own != "#000000":
        return own
    return color if color in COLORS else "white"


def post(text, color, minutes, sender="", now=None, who="", wait=False):
    """Put a message up, with who as the name on the sign. Returns what went wrong, or ""."""
    now = now or time.time()
    try:
        with changing() as d:
            # Each stays until its own time is up. The same words again just
            # start that one over.
            kept = [m for m in d["messages"] if m["until"] > now - 600 and (
                m.get("from", ""), m["text"], m["color"]) != (sender, text, color)]
            theirs = {m["sent"] for m in kept if m.get("from", "") == sender}
            if sum(m["until"] > now for m in kept if m.get("from", "") == sender) >= MAX_MESSAGES:
                return "That's %d messages already. Try again once some have run out." % MAX_MESSAGES
            while now in theirs:              # when it was sent is how it's told apart
                now += .001
            d["messages"] = kept + [
                {"text": text, "color": color, "sent": now, "until": now + minutes * 60,
                 "from": sender, "who": who, "wait": wait}]
    except OSError as e:
        return "Could not save: %s" % e
    return ""


def _cant_show(d):
    """Why a card wouldn't appear if it was asked for now, or ""."""
    import signtimer
    import ticker
    now = dt.datetime.now().astimezone()
    if not ticker.level_at(ticker.settings(d), now):
        return "Brightness is at 0% right now. Raise it first."
    timer = next(iter(signtimer.live(d, now.timestamp())), None)
    if timer and timer["ends"] <= now.timestamp():
        return "A timer is up. Dismiss it first."
    if timer and signtimer.takeover(timer, now.timestamp()):
        return "A timer is in its last minute. Cancel it, or try again after."
    return ""


def _start_timer(form):
    import signtimer
    import ticker
    from signfont import SMALL
    try:
        minutes = float(form.get("minutes", ""))
    except ValueError:
        minutes = 0
    if not 1 <= minutes <= signtimer.MAX_MINUTES:
        return "A timer can be 1 to %d minutes." % signtimer.MAX_MINUTES
    name = "".join(c for c in tidy(form.get("name", ""), 40) if c in SMALL)
    now = time.time()
    with changing() as d:
        if not ticker.level_at(ticker.settings(d), dt.datetime.now().astimezone()):
            return "Brightness is at 0% right now, so a timer wouldn't show. Raise it first."
        running = signtimer.live(d, now)
        if len(running) >= signtimer.MOST:
            return "That's %d timers already. Cancel one first." % signtimer.MOST
        d["timers"] = running + [{"id": secrets.token_hex(4), "secs": round(minutes * 60),
                                  "name": " ".join(name.split())[:signtimer.MAX_NAME].strip(),
                                  "ends": now + minutes * 60}]
    return ""


def _add_chore(form):
    name = tidy(form.get("name", ""), signhome.MAX_CHORE)
    if not name:
        return "Give the reminder a name."
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", form.get("at", "")[:5]):
        return "Pick a time."
    now, at = dt.datetime.now().astimezone(), form["at"][:5]
    days = [i for i in range(7) if "day%d" % i in form]
    with changing() as d:
        lst = d.get("chores") or []
        if len(lst) >= signhome.MOST_CHORES:
            return "That's %d reminders already. Remove one first." % signhome.MOST_CHORES
        new = {"id": secrets.token_hex(4), "name": name, "at": at, "days": days}
        if not days:
            new["date"] = signhome.next_date(at, now).isoformat()
        elif at <= now.strftime("%H:%M"):     # today's has gone by, so start with the next
            new["done"] = now.date().isoformat()
        d["chores"] = lst + [new]
    return ""


def now_up():
    """What the sign shows this moment, and the timers, as JSON for the page."""
    import signtimer
    import ticker
    d, ts, up = load(), time.time(), ticker._file("signnow.json") or {}
    label, pic = up.get("label"), up.get("pic")
    if d.get("off"):
        label, pic = "Off", None
    elif up.get("lost"):
        label = "Can't reach the sign. Trying again."
    elif not label:
        label = "Waiting for the sign."
    elif label != "Dark" and ts - up["at"] > 900:
        label, pic = "The sign isn't updating. Is ticker running?", None
    return json.dumps({"label": label, "pic": pic, "time": ts, "timers": [
        {k: t[k] for k in ("id", "name", "ends")} for t in signtimer.live(d, ts)]})


def handle(form):
    """Apply one form. Returns what went wrong, or ""."""
    try:
        return _handle(form, form.get("do"))
    except OSError as e:
        return "Could not save: %s" % e


def _as_form(conf):
    """The sign's settings as the page would send them if nothing had been touched."""
    import needed
    on = lambda first, switches: {first + k: "on" for k, v in switches.items() if v}
    out = {**on("c_", conf["cards"]), **on("h_", conf["split"]), **on("y_", conf["holidays"]), **on("f_", conf["festive"]),
           **on("", {"animate": conf["animate"], "guests": conf["guests"], "lamp": conf["lamp"]}), "has_split": "1", "has_lamp": "1", "has_days": "1", "has_festive": "1"}
    for first, values in (("t_", conf["secs"]), ("hd_", conf["hold"]), ("k_", conf["colors"]), ("p_", {k: "pages" if v else "scroll" for k, v in conf["pages"].items()}),
                          ("w_", {k: "always" if k in conf["always"] else "needed" for k in needed.CARDS}),
                          ("b_", {k: r["pick"] for k, r in conf["back"].items()}), ("bt_", {k: r.get("at", "") for k, r in conf["back"].items()}),
                          ("m_", {k: m[0] for k, m in conf["match"].items()}), ("ms_", {k: m[1] for k, m in conf["match"].items()}),
                          ("", {k: conf[k] for k in ("clock", "scrolls", "msg_for", "msg_gap", "pixoo")})):
        out.update({first + k: str(v) for k, v in values.items()})
    return {**out, "order": ",".join(conf["order"])}


def _handle(form, do):
    if do == "power":
        with changing() as d:
            d["off"], d["show"] = form.get("on") != "1", None
        return ""
    if do in ("message", "show", "timer") and load().get("off"):
        return "The sign is off. Turn it on first."
    if do == "message":
        text = tidy(form.get("text", ""), MAX_TEXT)
        if not text:
            return "Type a message first. The sign can only show the emoji offered here."
        stay = form.get("stay") if form.get("stay") in dict(STAY) else "5"
        return post(text, color_of(form), int(stay) or FOREVER)
    if do == "timer":
        return _start_timer(form)
    if do == "untimer":
        with changing() as d:
            d["timers"] = [t for t in d.get("timers") or [] if t["id"] != form.get("id")]
        return ""
    if do in ("guest", "unguest", "renew", "rules"):
        import guest
        name = form.get("name", "")
        if do == "guest":
            return guest.add(name)
        if do == "renew":
            return guest.renew(name)
        if do == "unguest" or "on" not in form:            # theirs comes down too
            _handle({"name": name}, "clear") if name else None
        if do == "unguest":
            return guest.remove(name)
        new = {k: k in form for k in ("on", "night", "now", "sign", "chores")}
        if form.get("most", "").isdigit():
            new["most"] = int(form["most"])
        for key, choices in (("gap", GAPS), ("daily", DAILY)):
            if form.get(key) in {str(v) for v, _ in choices}:
                new[key] = int(form[key])
        if form.get("photos") in dict(PHOTOS):
            new["photos"] = form["photos"]
        if form.get("per") in ("hour", "day"):
            new["per"] = form["per"]
        if form.get("ends") in {str(v) for v, _ in ENDS}:       # or leave it be
            wait = int(form["ends"])
            new["ends"] = int(time.time()) + wait if wait else 0
        return guest.set_rules(name, **new)
    if do == "guestphoto":
        import guestphotos
        act, state, name = (form.get(k, "") for k in ("act", "state", "f"))
        if act == "delete":
            return guestphotos.delete(state, name)
        after = {"show": guestphotos.SHOWN, "save": guestphotos.SAVED}.get(act)
        return guestphotos.move(name, state, after) if after else "That didn't work. Try again."
    if do == "brightness":
        import ticker
        new = {k: int(form[k]) for k in ("day", "night", "pixoo_day", "pixoo_night") if form.get(k, "").isdigit()}
        new.update({k: form[k][:5] for k in ("from", "to") if form.get(k)})
        with changing() as d:
            d["settings"] = {**(d.get("settings") or {}), **new}
            d["settings"] = ticker.settings(d)
        return ""
    if do == "settings":
        import ticker
        form = together.merged(_as_form(ticker.settings(load())), form)
        # A page opened before a card existed says nothing about it.
        new = {"cards": {**ticker.settings(load())["cards"], **{
                   k: "c_" + k in form for k, _, _ in ticker.CARDS if "t_" + k in form}},
               "animate": "animate" in form,
               "colors": {k: form.get("k_" + k, "").lower() for k in ticker.SLOTS}}
        import backon
        import needed
        new["always"] = needed.update(ticker.settings(load())["always"], form, needed.CARDS)
        new["back"] = backon.update(ticker.settings(load())["back"], form, [k for k in new["cards"] if "t_" + k in form],
                                    lambda k: new["cards"][k])
        for key in ("day", "night", "clock", "scrolls"):
            if form.get(key, "").isdigit():
                new[key] = int(form[key])
        for key in ("msg_for", "msg_gap"):
            if form.get(key, "").isdigit():
                new[key], new["guests"] = int(form[key]), "guests" in form
        pages = {k[2:]: v == "pages" for k, v in form.items() if k.startswith("p_")}
        if pages:
            new["pages"] = {**ticker.settings(load())["pages"], **pages}
        if "has_split" in form:
            import signsplit
            new["split"] = {k: "h_" + k in form for k in signsplit.CAN}
        if "has_lamp" in form:
            new["lamp"] = "lamp" in form
        if form.get("pixoo"):
            new["pixoo"] = form["pixoo"]
        if "has_days" in form:
            new["holidays"] = {h[0]: "y_" + h[0] in form for h in signholiday.HOLIDAYS}
        if "has_festive" in form:
            new["festive"] = {k: "f_" + k in form for k in ("sign", "pixoo")}
        if form.get("order"):
            new["order"] = form["order"].split(",")
        new_match = ticker.settings(load())["match"]
        new["match"] = {**ticker.settings(load())["match"], **{
            k: [form["m_" + k], int(form["ms_" + k])] for k in new_match
            if "m_" + k in form and form.get("ms_" + k, "").isdigit()}}
        for key in ("from", "to"):
            if form.get(key):
                new[key] = form[key][:5]
        new["secs"] = {k: int(form["t_" + k]) for k, _, _ in ticker.CARDS
                       if form.get("t_" + k, "").isdigit()}
        new["hold"] = {**ticker.settings(load())["hold"], **{k: int(form["hd_" + k]) for k in ticker.HOLD if form.get("hd_" + k, "").isdigit()}}
        with changing() as d:
            d["settings"] = {**(d.get("settings") or {}), **new}      # pps stays
            d["settings"] = ticker.settings(d)
        return ""
    if do == "pps":
        import signlink
        import ticker
        try:
            took = float(form.get("took", ""))
        except ValueError:
            took = 0
        if not 2 <= took <= 120:
            return "That didn't look like one full scroll. Try again."
        with changing() as d:
            d["settings"] = {**ticker.settings(d), "pps": round(
                signlink.travel(ticker.SCROLL_TEST) / took, 1)}
            d["show"] = None
        return ""
    if do == "show":
        import ticker
        if form.get("card") not in [k for k, _, _ in ticker.CARDS] + ["test", "clock"]:
            return "No such card."
        if form["card"] != "clock":
            why = _cant_show(load())
            if why:
                return why
        with changing() as d:
            d["show"] = {"card": form["card"], "at": time.time()}
            if form["card"] == "clock":       # and stop a timer that's flashing
                d["timers"] = [t for t in d.get("timers") or [] if t["ends"] > time.time()]
        return ""
    if do == "chore":
        return _add_chore(form)
    if do in ("done", "unchore"):
        with changing() as d:
            if do == "done":
                signhome.finish(d, form.get("id", ""), dt.datetime.now().astimezone())
            else:
                d["chores"] = [c for c in d.get("chores") or [] if c["id"] != form.get("name")]
        return ""
    if do == "countdown":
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
        with changing() as d:
            kept = [c for c in d["countdowns"]
                    if c["date"] >= today.isoformat() and c["name"] != name]
            d["countdowns"] = (kept + [{"name": name, "date": date.isoformat()}])[-MAX_COUNTDOWNS:]
        return ""
    if do in ("clear", "remove"):
        with changing() as d:
            if do == "clear":
                # One of them, or all of somebody's, or everything.
                d["messages"] = [m for m in d["messages"] if "all" not in form and (
                    m.get("from", "") != form.get("name", "") or form.get("sent", repr(m["sent"])) != repr(m["sent"]))]
            else:
                d["countdowns"] = [c for c in d["countdowns"] if c["name"] != form.get("name")]
        return ""
    return "Nothing to do."


# Under a preview, when the card has nothing real to show.
FIXED = {"paused": "Stays up until you press play, or for 10 minutes.", "sunset": "Lasts a minute."}
QUIET = {
    "now": "Example. Waiting for weather from the board.",
    "weather": "Example. The forecast hasn't loaded yet.",
    "weather 2": "Example. The forecast hasn't loaded yet.",
    "soon": "Example. Nothing starting within the hour.",
    "snow": "Example. No snow or ice in the next 18 hours.",
    "freeze": "Example. Shows from 2 PM when a mild day turns freezing.",
    "warning": "Example. No weather warnings right now.",
    "watch": "Example. No watches or advisories right now.",
    "playing": "Example. Nothing is playing.",
    "paused": "Example. Nothing is paused.",
    "new": "Example. No movies added in the last day.",
    "stocks": "Example. No stock data yet.",
    "countdown": "Example. No countdowns yet.",
    "outage": "Example. Everything is up.",
    "pihole": "Example. No Pi-hole data.",
    "bathroom": "Example. No BathroomReport numbers yet.",
    "power": "Example. The risk is low right now.",
    "battery": "Example. The battery is fine, or GridWatch isn't set up.",
    "air": "Example. The air is fine, or hasn't been checked yet.",
    "sky": "Example. Shows on a clear night with something to see.",
    "sunset": "Example. Shows for a minute at sunset, unless something's playing.",
    "snap": "Example. Shows as a guest's photo goes up on the Pixoo.",
    "update": "Example. Nothing big and new right now.",
    "chore": "Example. Nothing due right now.",
    "pi": "Example. The Pi is fine.",
    "holiday": "Example. Shows on the day.",
}


def cards_now():
    """Every card as the sign would show it this minute, as JSON for the page."""
    import signlink
    import ticker
    now = dt.datetime.now().astimezone()
    sign, data = load(), ticker._file("signdata.json") or {}
    state = ticker.with_jellyfin(ticker._file("state.json") or {})
    if (state.get("jellyfin") or {}).get("paused"):
        state["jellyfin"]["rest"] = 1
    conf = ticker.settings(sign)
    animate, ink = conf["animate"], ticker.Ink(conf["colors"])
    real = {}
    for key, parts, _ in ticker.all_cards(state, data.get("forecast"),
                                          ticker._file("alerts.json"), now, sign=sign,
                                          stocks=data.get("stocks"), home=ticker.home_now(now)):
        real.setdefault(ticker.base(key), parts)
    spare = ticker.samples(now, ink)
    out = {"clock": signlink.preview(
        ticker.dim_clock(now) if 0 < ticker.level_at(conf, now) <= ticker.DIM
        else ticker.face(state, now, ink, signholiday.today(now, conf["sign_days"])), True), "pps": conf["pps"]}
    both = [c for c in ticker.cards(state, data.get("forecast"), ticker._file("alerts.json"), now,
                                    sign=sign, stocks=data.get("stocks"),
                                    conf=conf, home=ticker.home_now(now)) if "+" in c[0]]
    import signsplit
    example = signsplit.pair([("weather", spare["weather"], None), ("watch 1", spare["watch"], None)],
                             {"watch 1": signsplit.watch("WINTER STORM WATCH", ink("watch.text"))},
                             spare["weather"].days)
    out["split"] = {**signlink.preview((both or example)[0][1], False, animate), "sample": not both}
    import pixoolook
    up = pixoolook.said(sign, now.timestamp())
    out["message"] = {**signlink.preview(ticker.run_parts(up or [pixoolook.HELLO]), True), "sample": not up}
    for key, _, _ in ticker.CARDS:
        parts = real.get(key) or ticker.styled(key, spare[key], conf)
        out[key] = {**signlink.preview(parts, False, animate), "sample": key not in real,
                    "least": ticker.least(parts, conf)}
    return json.dumps(out)


def preview(form, limit=MAX_TEXT, who=""):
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
        color = color_of(form)
        import ticker
        parts, still = ticker.message_parts(
            {"text": text, "color": color, "who": who}) if text else [], True
    return json.dumps(signlink.preview(parts, still) if parts else {"shapes": []})


# Draws the preview. Shared with guest.py, whose page allows only this script.
SCRIPT = r"""
let pps = +(document.body.dataset.pps || 20);
const S = 8, calm = matchMedia("(prefers-reduced-motion: reduce)").matches, signs = [];
function dot(g, x, y){ g.beginPath(); g.arc(x*S + S/2, y*S + S/2, S*.4, 0, 7); g.fill(); }
const off = document.createElement("canvas"); off.width = 768; off.height = 128;
{ const g = off.getContext("2d"); g.fillStyle = "#000"; g.fillRect(0, 0, 768, 128);
  g.fillStyle = "#1d1d1d"; for (let y = 0; y < 16; y++) for (let x = 0; x < 96; x++) dot(g, x, y); }
class Sign {
  constructor(cv){ this.g = cv.getContext("2d"); this.pic = null; this.seen = true; this.last = "";
    signs.push(this);
    if (window.IntersectionObserver)
      new IntersectionObserver(e => { this.seen = e[0].isIntersecting; }).observe(cv); }
  set(pic){ const same = JSON.stringify(pic); if (same === this.last) return;
    this.last = same; this.pic = pic; this.began = 0; this.at = null; this.paint(0, pic ? pic.shapes : []); }
  paint(offset, shapes){ this.g.drawImage(off, 0, 0);
    for (const s of shapes){ this.g.fillStyle = s.color;
      s.rows.forEach((row, y) => { for (let i = 0; i < row.length; i++){
        const x = s.x + i + offset;
        if (row[i] === "1" && x >= 0 && x < 96) dot(this.g, x, y); } }); } }
  tick(t){ const p = this.pic; if (!p || !this.seen || (p.still && !p.frames.length)) return;
    if (!this.began) this.began = t;
    const gone = t - this.began,
      at = p.still ? Math.floor(gone / p.ms) % p.frames.length
                   : 96 - Math.floor(gone * pps / 1000) % (p.width + 96);
    if (at === this.at) return; this.at = at;
    if (p.still) this.paint(0, p.frames[at]); else this.paint(at, p.shapes); }
}
if (!calm) requestAnimationFrame(function all(t){ signs.forEach(s => s.tick(t)); requestAnimationFrame(all); });

document.querySelectorAll("form[data-preview]").forEach(form => {
  const box = form.querySelector(".pv"), sign = new Sign(box.querySelector("canvas")),
        say = box.querySelector("p");
  let timer = 0, asked = 0;
  async function ask(){
    const n = ++asked;
    try {
      const r = await fetch(form.dataset.preview + "?" + new URLSearchParams(new FormData(form)));
      const p = await r.json();
      if (n !== asked) return;               // a newer keystroke won
      box.hidden = !p.shapes.length;
      if (box.hidden) return;
      sign.set(p);
      say.textContent = p.still ? "Fits, so it will stand still."
        : "Too long to stand still, so it will scroll.";
    } catch (e) { box.hidden = true; }
  }
  form.querySelectorAll(".emo button").forEach(b => b.addEventListener("click", () => {
    const t = form.querySelector("input[name=text]"), a = t.selectionStart, z = t.selectionEnd;
    if (t.value.length - (z - a) + b.textContent.length > t.maxLength) return;
    t.setRangeText(b.textContent, a, z, "end");
    form.dispatchEvent(new Event("input"));
  }));
  const own = form.querySelector("input[name=custom]");
  if (own) ["input", "click"].forEach(e => own.addEventListener(e, () => {
    form.querySelector("input[value=custom]").checked = true; }));
  form.querySelectorAll("input[type=range]").forEach(r => r.addEventListener("input", () => {
    const o = document.getElementById("v_" + r.name); o.textContent = r.value + o.dataset.unit; }));
  form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(ask, 150); });
  ask();
});
"""
# The settings form, on the owner's page only.
OWNER_SCRIPT = r"""
{ const form = document.getElementById("settings"), say = document.getElementById("saved"), shown = {};
  let hide = 0;
  function tell(text){ say.textContent = text; clearTimeout(hide); hide = setTimeout(() => say.textContent = "", text === "Saved" ? 1500 : 4000); }
  async function send(data, done, to = "/sign"){
    if (to === "/sign" && data.do === "show" && !document.getElementById("power").checked){ tell("The sign is off. Turn it on first."); return false; }
    try { const r = await fetch(to, {method: "POST", body: new URLSearchParams(data)});
          if (r.ok){ if (done) tell(done); return true; }
          const why = new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".err");
          tell(why ? why.textContent : "That didn't save. Try again."); return false; }
    catch (e) { tell("Can't reach the Pi."); } }
  // Sends only what's different from what the Pi last heard, one save at a time,
  // so an old page left open somewhere can't undo what was changed on another.
  function saver(f, to){
    const read = () => new Map(new FormData(f));
    let kept = read(), busy = null, again = false, tries = 0;
    async function run(done){ let ok = true;
      do { again = false; const now = read(),
          names = [...new Set([...kept.keys(), ...now.keys()])].filter(k => kept.get(k) !== now.get(k));
        if (!names.length) break;
        const data = {do: now.get("do"), changed: names.join(",")};
        names.forEach(k => { if (now.has(k)) data[k] = now.get(k); });
        ok = await send(data, done, to); if (ok){ kept = now; tries = 0; }
      } while (again && ok);
      if (ok === undefined && tries++ < 6){ tell("Can't reach the Pi. Trying again."); setTimeout(() => save(done), 5000); }
      return ok; }
    function save(done = "Saved"){ if (busy){ again = true; return busy; }
      return busy = run(done).finally(() => { busy = null; }); }
    save.knows = (k, v) => kept.set(k, v);
    return save; }
  const isUp = name => !document.hidden && !document.getElementById("p_" + name).hidden;
  document.querySelectorAll("canvas[data-card]").forEach(c => shown[c.dataset.card] = new Sign(c));
  const clockish = v => { const m = Math.floor(v / 60), s = v % 60;
    return [m && m + " min", s && s + " sec"].filter(Boolean).join(" "); };
  function floors(){ for (const k in least){ const n = document.getElementById("l_" + k), c = form.elements["t_" + k];
      if (!n || !c || c.type === "hidden") continue; n.hidden = least[k] <= +c.value;
      n.textContent = "It needs about " + clockish(least[k]) + " to show it all, so it gets that long."; } }
  const least = {};
  function label(c){ const w = document.getElementById("w_" + c.name.replaceAll(" ", "_")); if (w) w.textContent = clockish(+c.value); }
  let cardsAt = 0;
  async function look(now){ if (!(isUp("modules") || isUp("settings")) || !now && Date.now() - cardsAt < 25000) return;
    cardsAt = Date.now(); try { const all = await (await fetch("/sign/cards")).json(); pps = all.pps;
      for (const k in shown){ const p = all[k]; if (!p) continue; const note = document.getElementById("n_" + k);
        if (note) note.hidden = !p.sample; least[k] = p.least || 0; delete p.sample; delete p.least; shown[k].set(p); } floors(); } catch (e) {} }
  form.querySelector(".save").hidden = true;
  form.addEventListener("input", e => { const o = document.getElementById("v_" + e.target.name.replaceAll(" ", "_"));
    if (!o) return; const v = +e.target.value;
    o.textContent = o.dataset.unit ? v + o.dataset.unit : clockish(v); floors(); label(e.target); });
  const pix = document.getElementById("pixoo"), ours = e => !e.target.form || e.target.form === form;
  const saveSign = saver(form, "/sign"), savePixoo = saver(pix, "/");
  form.addEventListener("change", async e => { if (ours(e) && await saveSign()) look(true); });
  let soon = 0;
  form.querySelectorAll("input[data-slot]").forEach(c => {
    const real = document.getElementById("k_" + c.dataset.slot), back = c.closest(".ink").querySelector("button");
    const dot = () => { form.querySelector('[data-dot="' + c.dataset.slot + '"]').style.background = real.value || ("hollow" in c.dataset ? "none" : c.value); };
    c.addEventListener("change", e => e.stopPropagation());      // saved below, as you drag
    c.addEventListener("input", () => { real.value = c.value; dot(); back.hidden = false; clearTimeout(soon);
      soon = setTimeout(async () => { if (await saveSign()) look(true); }, 350); });
    back.addEventListener("click", async () => { real.value = ""; c.value = c.dataset.usual; dot(); back.hidden = true;
      if (await saveSign("Back to the usual color")) look(true); });
  });
  form.addEventListener("submit", e => e.preventDefault());
  const dim = document.getElementById("bright");
  dim.querySelector(".save").hidden = true;
  dim.addEventListener("submit", e => e.preventDefault());
  let typed = 0;
  const saveDim = saver(dim, "/sign");
  const keep = () => { clearTimeout(typed); const data = new FormData(dim); if (data.get("from") && data.get("to")) saveDim(); };
  dim.addEventListener("input", e => { const c = e.target, o = document.getElementById("v_" + c.name);
    if (o) o.value = c.value;
    if (c.dataset.slide){ clearTimeout(typed);               // typed: the slider follows, and it saves once you stop
      if (c.value !== ""){ document.getElementById(c.dataset.slide).value = c.value; typed = setTimeout(keep, 900); } } });
  dim.addEventListener("change", e => { const c = e.target;
    if (c.dataset.slide) c.value = document.getElementById(c.dataset.slide).value;      // blank or over 100 goes back in range
    keep(); });
  dim.querySelectorAll("[data-slide]").forEach(c => { c.addEventListener("focus", () => c.select());
    c.addEventListener("keydown", e => { if (e.key === "Enter") c.blur(); }); });
  // The Pixoo's own settings sit among these but save by themselves.
  const hint = document.getElementById("porder"), mode = form.elements.pixoo;
  async function board(data, done){
    try { const r = await fetch("/", {method: "POST", body: new URLSearchParams(data)});
          tell(r.ok ? done : "That didn't save. Try again."); } catch (e) { tell("Can't reach the Pi."); } }
  document.addEventListener("change", async e => { if (e.target !== pix && e.target.form !== pix) return;
    if (!await savePixoo()) return; looks(true); if (e.target.name === "weather_look") play(); });
  document.querySelectorAll("[data-auto]").forEach(b => { const c = pix.elements[b.dataset.auto];
    c.addEventListener("input", () => { b.hidden = false; });
    b.addEventListener("click", async () => {
      if (!await send({do: "save", changed: c.name}, "Back to automatic", "/")) return;
      c.value = b.dataset.usual; savePixoo.knows(c.name, c.value); b.hidden = true;
      document.getElementById("v_" + c.name).textContent = "Automatic"; }); });
  // The typed-out weather, typing. Once when it comes into view, then whenever it's asked for.
  const sky = document.querySelector('img[data-look="weather"]'), replay = document.getElementById("replay");
  let still = "", moving = null, over = 0, playing = false;
  async function play(){ const style = pix.elements.weather_look.value; replay.hidden = style === "modern"; clearTimeout(over); playing = false;
    if (style === "modern"){ if (still) sky.src = still; return; }
    try { const r = await fetch("/pixoo/typing"); if (!r.ok) return; const b = await r.blob();
      if (moving) URL.revokeObjectURL(moving);
      moving = URL.createObjectURL(b); playing = true; sky.src = moving;           // a new address starts it over
      over = setTimeout(() => { playing = false; if (still) sky.src = still; }, 13500); } catch (e) {} }
  if (sky){ replay.addEventListener("click", play); replay.hidden = pix.elements.weather_look.value === "modern";
    if (!calm && window.IntersectionObserver) new IntersectionObserver(e => { if (e[0].isIntersecting && !playing) play(); }, {threshold: .6}).observe(sky); }
  // What each screen looks like, while they're there to be seen.
  let lookedAt = 0;
  async function looks(now){ if (!isUp("modules") || !now && Date.now() - lookedAt < 25000) return;
    lookedAt = Date.now();
    try { const all = await (await fetch("/pixoo/looks")).json();
      document.querySelectorAll("img[data-look]").forEach(i => { const p = all[i.dataset.look]; if (!p) return;
        if (i === sky) still = p.src; if (i.src !== p.src && !(i === sky && playing)) i.src = p.src;
        const told = [...i.closest(".two").querySelectorAll("small[id^=n_]")].some(n => !n.hidden);      // once a row is enough
        i.closest(".side").querySelector(".ex").hidden = !p.sample || told; }); } catch (e) {} }
  // One that shows the sign's own words is on when its settings say to go along.
  // One that starts off goes with its card on the sign once it's switched on.
  document.querySelectorAll("[data-brings]").forEach(c => c.addEventListener("change", () => {
    const p = form.elements["m_" + c.dataset.brings];
    if (c.checked && p && !p.value){ p.value = c.dataset.brings; p.dispatchEvent(new Event("change", {bubbles: true})); } }));
  document.querySelectorAll("[data-says]").forEach(c => {
    const picks = c.dataset.says.split(",").map(k => form.elements["m_" + k]);
    c.addEventListener("change", () => picks.forEach(p => { p.value = c.checked ? c.dataset.to : ""; }));
    picks.forEach(p => p.addEventListener("change", () => { c.checked = picks.some(q => q.value); })); });
  document.querySelectorAll("[data-board]").forEach(b => b.addEventListener("click", () =>
    board({do: b.dataset.board}, b.dataset.board === "refresh" ? "Getting fresh data" : "Restarting the Pixoo")));
  function modes(){ const v = mode.value; form.classList.toggle("nopair", v === "off");
    hint.textContent = (v === "photos" ? "The Pixoo follows the sign, with photos in between. One that's only on for the Pixoo joins the photos."
      : v === "mix" ? "The Pixoo follows the sign, with everything that's on in between." : "The sign and the Pixoo each go top to bottom."); }
  mode.addEventListener("change", modes); modes();
  // Off for a while: say when each one comes back.
  document.querySelectorAll(".backon").forEach(b => {
    const pick = b.querySelector("select"), at = b.querySelector("input"), hint = b.querySelector(".hint"),
          on = pick.form.elements[b.dataset.on], out = document.querySelector('[data-bk="' + b.dataset.on + '"]');
    const say = () => { const d = new Date(), v = pick.value; at.hidden = v !== "at";
      if (v === "1h" || v === "4h") d.setTime(+d + parseInt(v) * 36e5);
      else if (v === "am"){ d.setDate(d.getDate() + 1); d.setHours(7, 0, 0, 0); }
      else if (v === "7d") d.setDate(d.getDate() + 7);
      const t = v === "at" ? new Date(at.value) : d, gone = v === "at" && t <= new Date();
      hint.textContent = !v || isNaN(t) ? "" : gone ? "That time has already passed." : "Back on " +
        (t.toDateString() === new Date().toDateString() ? "" : t.toLocaleDateString("en-US", {weekday: "short", month: "short", day: "numeric"}) + ", ") +
        t.toLocaleTimeString("en-US", {hour: "numeric", minute: "2-digit"}).replace(":00", "");
      if (out) out.textContent = gone ? "" : hint.textContent; };
    say();
    on.addEventListener("change", () => { b.hidden = on.checked; pick.value = ""; at.value = ""; say(); });      // these run before it's saved
    pick.addEventListener("change", say); at.addEventListener("change", say); });
  // Dragging things into order, or the arrow keys.
  document.querySelectorAll(".order").forEach(ul => {
    const mine = form.elements.order, theirs = pix.elements.order, sort = document.getElementById("sort");
    const save = () => { const rows = [...ul.children], list = k => rows.map(li => li.dataset[k]).filter(Boolean).join(",");
      for (const [f, box, v] of [[form, mine, list("cards")], [pix, theirs, list("screen")]])
        if (v !== box.value){ box.value = v; f.dispatchEvent(new Event("change", {bubbles: true})); } };
    sort.addEventListener("click", () => { const on = ul.classList.toggle("sorting");
      sort.setAttribute("aria-pressed", on); sort.textContent = on ? "Done" : "Change order"; });
    ul.querySelectorAll(".nm").forEach(b => b.addEventListener("click", () => {
      const more = document.getElementById(b.getAttribute("aria-controls"));
      more.hidden = !more.hidden; b.setAttribute("aria-expanded", !more.hidden); }));
    ul.querySelectorAll(".grip").forEach(g => {
      const li = g.closest("li"); let on = false, y = 0, roll = 0;
      function place(){
        for (let p; (p = li.previousElementSibling) && !("fixed" in p.dataset) && y < p.getBoundingClientRect().top + p.offsetHeight / 2;) p.before(li);
        for (let n; (n = li.nextElementSibling) && y > n.getBoundingClientRect().top + n.offsetHeight / 2;) n.after(li); }
      function edge(){ if (!on) return; const d = y < 70 ? -9 : y > innerHeight - 130 ? 9 : 0;
        if (d){ scrollBy(0, d); place(); } roll = requestAnimationFrame(edge); }
      g.addEventListener("pointerdown", e => { e.preventDefault(); on = true; y = e.clientY;
        li.classList.add("held"); edge(); });
      // On the window: moving the row in the page would drop a captured finger.
      addEventListener("pointermove", e => { if (on){ y = e.clientY; place(); } });
      for (const t of ["pointerup", "pointercancel"]) addEventListener(t, () => { if (!on) return;
        on = false; cancelAnimationFrame(roll); li.classList.remove("held"); save(); });
      g.addEventListener("keydown", e => {
        const to = e.key === "ArrowUp" ? li.previousElementSibling : e.key === "ArrowDown" ? li.nextElementSibling : null;
        if (!to || "fixed" in to.dataset) return; e.preventDefault(); e.key === "ArrowUp" ? to.before(li) : to.after(li); g.focus(); save(); });
    }); });
  // Tabs. Stays on the one last used.
  const tabs = [...document.querySelectorAll("[role=tab]")];
  const roomy = matchMedia("(min-width:1000px)");      // as in the styles
  let at = "now";
  function tab(name, keep){ name = {sign: "modules", pixoo: "modules", match: "modules", message: "send", photos: "send", more: "settings"}[name] || name;      // what they used to be
    if (!tabs.some(t => t.dataset.tab === name)) name = "now";
    at = name; if (roomy.matches && name === "now") name = "modules";      // Now is always there, down the side
    tabs.forEach(t => { const me = t.dataset.tab === name; t.setAttribute("aria-selected", me); t.tabIndex = me ? 0 : -1; });
    document.querySelectorAll(".tp").forEach(p => p.hidden = p.id !== "p_" + name && p.dataset.with !== name && !(roomy.matches && p.id === "p_now"));
    if (keep){ scrollTo(0, 0); try { localStorage.setItem("tab", name); } catch (e) {} } look(); looks(); nowUp(); mirror(); }
  tabs.forEach((t, i) => { t.addEventListener("click", () => tab(t.dataset.tab, true));
    t.addEventListener("keydown", e => { const d = {ArrowRight: 1, ArrowLeft: -1}[e.key]; if (!d) return;
      const seen = tabs.filter(t => t.offsetWidth), to = seen[(seen.indexOf(t) + d + seen.length) % seen.length]; to.focus(); tab(to.dataset.tab, true); }); });
  roomy.addEventListener("change", () => tab(at));
  let was = ""; try { was = localStorage.getItem("tab"); } catch (e) {}
  document.querySelectorAll("[data-go]").forEach(b => b.addEventListener("click", () => { tab(b.dataset.go, true);
    const box = document.getElementById(b.dataset.open); if (box){ box.open = true; box.scrollIntoView({block: "start"}); scrollBy(0, -12); } }));
  // Right now, on either one or both.
  const onPixoo = (d, done) => send({do: "show", screen: d.px, file: d.file || "", state: d.state || ""}, done || "On the Pixoo now", "/");
  document.querySelectorAll("[data-px]").forEach(b => { if (b.tagName === "OPTION") return;
    b.addEventListener("click", () => onPixoo(b.dataset));
    b.addEventListener("keydown", e => { if (b.tagName === "IMG" && (e.key === "Enter" || e.key === " ")){ e.preventDefault(); onPixoo(b.dataset); } }); });
  const menu = document.getElementById("menu"), where = [...document.querySelectorAll(".where button")];
  const can = () => { const d = menu.selectedOptions[0].dataset;
    where.forEach(b => { b.disabled = b.dataset.on !== "pixoo" && !d.card || b.dataset.on !== "sign" && !d.px; }); };
  menu.addEventListener("change", can); can();
  where.forEach(b => b.addEventListener("click", async () => { const d = menu.selectedOptions[0].dataset, on = b.dataset.on;
    if (on === "pixoo") return onPixoo(d);
    const sign = await send({do: "show", card: d.card}, "On the sign in about 15 seconds"), why = say.textContent;
    if (on === "both") onPixoo(d, sign ? "On the Pixoo now, and the sign in about 15 seconds" : "On the Pixoo only. " + why); }));
  document.querySelectorAll("[data-show]").forEach(b => b.addEventListener("click", () =>
    send({do: "show", card: b.dataset.show}, "On the sign in about 15 seconds")));
  // Something to watch.
  const film = document.getElementById("movies");
  if (film){ const go = film.querySelector("button"), out = document.getElementById("picks"), {genre, user} = film.elements;
    const add = (to, value, text) => to.append(new Option(text, value));
    let have = false;
    const fill = async () => { if (have) return; have = true;
      try { const m = await (await fetch("/movies")).json(); if (m.error) throw m;
        m.genres.forEach(g => add(genre, g, g)); m.users.forEach(u => add(user, u.id, u.name));
        user.value = m.user; user.closest("label").hidden = m.users.length < 2; } catch (e) { have = false; } };
    fill(); film.addEventListener("focusin", fill);
    film.addEventListener("submit", async e => { e.preventDefault(); if (go.disabled) return;
      const data = new URLSearchParams(new FormData(film)); go.disabled = true; go.textContent = "Picking";
      try { const m = await (await fetch("/movies", {method: "POST", body: data})).json();
        if (m.error) tell(m.error); else { tell(m.said); out.replaceChildren(...m.picks.map(p => {
          const box = document.createElement("div"), title = document.createElement("b"), facts = document.createElement("small");
          if (p.poster){ const img = new Image(); img.src = p.poster; img.alt = ""; box.append(img); }
          title.textContent = p.title; facts.textContent = p.facts; box.append(title, facts); return box; })); have = true; } }
      catch (e) { tell("Can't reach the Pi."); }
      go.disabled = false; go.textContent = out.children.length ? "Pick 3 more" : "Pick 3"; }); }
  const live = new Sign(document.getElementById("live")), what = document.getElementById("what"),
        list = document.getElementById("timers"), rows = {};
  let ahead = 0;                                     // this phone's clock against the Pi's
  async function nowUp(){ if (!isUp("now")) return;
    try { const n = await (await fetch("/sign/now")).json(); what.textContent = n.label;
      ahead = Date.now() / 1000 - n.time; live.set(n.pic || {still: true, shapes: [], frames: []});
      const ids = n.timers.map(t => t.id);
      for (const id in rows) if (!ids.includes(id)){ rows[id].row.remove(); delete rows[id]; }
      for (const t of n.timers) if (!rows[t.id]){
        const row = document.createElement("div"), text = document.createElement("div"),
              left = document.createElement("small"), stop = document.createElement("button");
        row.className = "item"; text.textContent = t.name || "Timer"; text.append(left);
        stop.type = "button"; stop.className = "quiet"; stop.textContent = "Cancel";
        stop.setAttribute("aria-label", "Cancel " + (t.name || "timer"));
        stop.addEventListener("click", async () => { if (await send({do: "untimer", id: t.id}, "Timer canceled")) nowUp(); });
        row.append(text, stop); list.append(row); rows[t.id] = {row, left, stop, ends: t.ends}; }
      count(); } catch (e) { what.textContent = "Can't reach the Pi."; } }
  function count(){ for (const id in rows){ const r = rows[id], s = Math.ceil(r.ends + ahead - Date.now() / 1000);
      r.stop.textContent = s > 0 ? "Cancel" : "Dismiss";
      const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, two = v => String(v).padStart(2, "0");
      r.left.textContent = s > 0 ? (h ? h + ":" + two(m) : m) + ":" + two(s % 60) + " left" : "Time's up"; } }
  setInterval(nowUp, 5000); setInterval(count, 1000);
  document.addEventListener("visibilitychange", () => { nowUp(); mirror(); look(); looks(); });
  const tname = document.getElementById("tname"), tmin = document.getElementById("tmin");
  async function start(minutes){ if (!await send({do: "timer", minutes, name: tname.value}, "Timer started")) return;
    tname.value = ""; tmin.value = ""; nowUp(); }
  document.querySelectorAll("[data-min]").forEach(b => b.addEventListener("click", () => start(b.dataset.min)));
  document.getElementById("tgo").addEventListener("click", () => start(tmin.value));
  // This page isn't https, so the browser's own share and clipboard are often off.
  document.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", async () => {
    const box = b.closest(".guest").querySelector("input[readonly]"); let ok = false;
    try { await navigator.clipboard.writeText(box.value); ok = true; }
    catch (e) { box.focus(); box.setSelectionRange(0, box.value.length);
      try { ok = document.execCommand("copy"); } catch (e) {} if (ok) box.blur(); }
    if (!ok){ tell("Press and hold the link to copy it."); return; }
    tell("Link copied"); b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy link", 2000); }));
  document.querySelectorAll("form.rules").forEach(f => {
    f.addEventListener("submit", e => e.preventDefault());
    f.addEventListener("input", e => { if (e.target.type === "range")
      e.target.closest(".sl").querySelector("output").textContent = e.target.value + " min"; });
    f.addEventListener("change", async e => { const b = e.target;
      if (await send(new FormData(f), "Saved")){
        if (b.name === "ends") location.reload();        // it now has a real date
        else if (b.name === "on") f.closest(".guest").querySelector(".state").textContent = b.checked ? "" : "Paused"; }
      else if (b.type === "checkbox") b.checked = !b.checked; }); });
  document.querySelectorAll("form[data-sure]").forEach(f =>
    f.addEventListener("submit", e => { if (!confirm(f.dataset.sure)) e.preventDefault(); }));
  // Sections stay as they were left.
  let open = {}; try { open = JSON.parse(localStorage.getItem("sign-open")) || {}; } catch (e) {}
  document.querySelectorAll("details[id]").forEach(d => { if (d.id in open) d.open = open[d.id];
    d.addEventListener("toggle", () => { open[d.id] = d.open;
      try { localStorage.setItem("sign-open", JSON.stringify(open)); } catch (e) {} }); });
  const power = document.getElementById("power"), onoff = document.getElementById("onoff");
  power.addEventListener("change", async () => { const on = power.checked;
    if (await send({do: "power", on: on ? "1" : "0"}, "Sign turning " + (on ? "on" : "off") + ". Give it about 15 seconds.")){
      onoff.textContent = on ? "On" : "Off"; nowUp(); }
    else power.checked = !on; });
  const go = document.getElementById("timer"), how = document.getElementById("how");
  let step = 0, began = 0;
  go.addEventListener("click", async () => {
    if (step === 0){ if (!await send({do: "show", card: "test"}, "On the sign in about 15 seconds")) return;
      step = 1; go.textContent = "It's coming in"; how.textContent = "Watch for SCROLL TEST. Tap the moment its first letter appears on the right."; }
    else if (step === 1){ began = performance.now(); step = 2; go.textContent = "It's gone";
      how.textContent = "Now tap the moment its last number leaves on the left."; }
    else { const took = (performance.now() - began) / 1000; step = 0; go.textContent = "Time it";
      if (await send({do: "pps", took: took.toFixed(2)}, "Got it: " + took.toFixed(1) + " seconds")){
        how.textContent = "Done. The previews now move at your sign's speed."; look(true); }
      else how.textContent = "That didn't look like one full scroll. Try again."; }
  });
  tab(was); setInterval(() => { look(); looks(); }, 30000); }
function mirror(){ if (!document.hidden && !document.getElementById("p_now").hidden)
  document.getElementById("mirror").src = "/frame.png?t=" + Date.now(); }
"""
CUSTOM = ('<label class="own"><input type="radio" name="color" value="custom"><span>'
          '<input type="color" name="custom" value="#ff69b4" aria-label="Custom color">Custom</span></label>')
PICKER = '<div class="emo" role="group" aria-label="Add an emoji">%s</div>' % "".join(
    '<button type="button">%s</button>' % (c + ("\ufe0f" if c in "\u2764\u2b50\u2615" else ""))
    for c in PICK)
PREVIEW = ('<div class="pv" hidden><canvas width="768" height="128" role="img" '
           'aria-label="Preview of the sign"></canvas><p class="hint" role="status"></p></div>')

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-title" content="Displays">
<title>Displays</title>
<style>
:root{--bg:#100f0d;--panel:#1b1917;--sunk:#232120;--rail:#37342f;
      --dust:#f0ebe0;--slate:#a39b8e;--sodium:#e8b93f;--red:#e8756c;--green:#5fbf5a}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--dust);font:17px/1.45 system-ui,-apple-system,sans-serif;
     max-width:560px;margin:0 auto;padding:14px 16px calc(96px + env(safe-area-inset-bottom))}
a{color:var(--sodium)}
h1{font-size:22px;margin:4px 0 14px}
h2{font-size:18px;margin-bottom:12px}
section{background:var(--panel);border-radius:14px;padding:16px;margin-bottom:16px}
label.f,legend{display:block;font-size:15px;color:var(--slate);margin:14px 0 6px}
legend{margin-top:0}
fieldset{border:0;margin-top:16px}
input[type=text],input[type=date],input[type=time],input[type=number]{width:100%;min-height:48px;padding:11px 12px;font:inherit;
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
button.quiet{width:auto;white-space:nowrap;min-height:44px;margin:0;padding:0 14px;font-weight:600;
  color:var(--dust);background:var(--sunk)}
.item{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--rail)}
.item div{flex:1;min-width:0;overflow-wrap:anywhere}
.item small{display:block;color:var(--slate);font-size:15px}
summary{display:flex;align-items:center;justify-content:space-between;min-height:44px;cursor:pointer;font-weight:600;list-style:none}
summary::-webkit-details-marker{display:none}
summary::after{content:"";flex:none;width:9px;height:9px;margin:0 8px 4px;border:solid var(--slate);border-width:0 2px 2px 0;transform:rotate(45deg)}
details[open]>summary::after{transform:rotate(225deg);margin-bottom:-4px}
summary:focus-visible{outline:3px solid var(--dust);outline-offset:2px;border-radius:8px}
summary h2{margin:0}section>details[open]>summary{margin-bottom:10px}
#live{display:block;width:100%;margin:12px 0 8px;border-radius:8px;border:1px solid var(--rail)}
.quick{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:12px}.quick.five{grid-template-columns:repeat(5,1fr)}
.quick button{width:auto;padding:0 4px;font-size:15px}
.own-time{display:flex;gap:8px;margin-top:12px}.own-time button{margin:0;width:auto;padding:0 22px}
canvas[data-card]{display:block;width:100%;margin-top:10px;border-radius:8px;border:1px solid var(--rail)}
.tog{display:flex;align-items:center;justify-content:space-between;gap:14px;min-height:44px;font-weight:600}
.tog:has(small){padding:7px 0}.tog small{display:block;font-weight:400;font-size:15px;color:var(--slate)}
.tog input{appearance:none;-webkit-appearance:none;flex:none;width:54px;height:32px;border-radius:16px;background:var(--rail);position:relative;cursor:pointer}
.tog input::after{content:"";position:absolute;left:4px;top:4px;width:24px;height:24px;border-radius:50%;background:var(--dust)}
.tog input:checked{background:#3f9a3b}.tog input:checked::after{left:26px}
.under{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:10px}
.under .hint{margin:0}.under button{margin-left:auto}
.inks{margin-top:4px}.inks summary{min-height:44px;font-size:15px;font-weight:600;color:var(--slate);justify-content:flex-start;gap:7px}.inks summary::after{margin-left:auto}
.inks summary i{flex:none;width:18px;height:18px;border-radius:50%;box-shadow:inset 0 0 0 1px rgba(255,255,255,.25)}
.ink{display:flex;align-items:center;gap:8px;min-height:48px}.ink label{min-width:0}.ink:has(button:not([hidden])) small{display:none}.ink .quiet{flex:none;width:auto;margin:0;padding:0 10px;font-size:15px}
.ink label{flex:1;display:flex;align-items:center;gap:12px;min-height:44px;cursor:pointer}
.ink small{display:block;color:var(--slate);font-size:14px}
input[type=color]{appearance:none;-webkit-appearance:none;flex:none;width:44px;height:36px;padding:0;border:2px solid var(--rail);border-radius:9px;background:none;cursor:pointer}
input[type=color]::-webkit-color-swatch-wrapper{padding:0}input[type=color]::-webkit-color-swatch{border:0;border-radius:6px}.ink:has(button[hidden]) [data-hollow]{border-style:dashed;border-color:var(--slate)}.ink:has(button[hidden]) [data-hollow]::-webkit-color-swatch{opacity:0}
.chips .own span input{position:static;opacity:1;width:32px;height:28px}
.hours{display:flex;gap:12px;margin:8px 0 12px}.hours label{flex:1;min-width:0;color:var(--slate);font-size:15px}.hours input{margin-top:6px;-webkit-appearance:none;appearance:none}
.sl{margin-bottom:14px}.sl div{display:flex;justify-content:space-between;gap:12px}
.sl input{width:100%;height:44px;accent-color:var(--sodium)}
.bright .sl{display:flex;align-items:center;gap:12px;margin:0}.bright .sl div{display:contents}.bright label[for]{flex:none;width:3em;color:var(--slate)}.bright .sl input{flex:1;min-width:0;order:1}.bright .num{order:2;flex:none;display:flex;align-items:center;gap:5px;color:var(--slate)}.bright .num input{flex:none;order:0;width:3.4em;height:44px;min-height:0;margin:0;padding:0 6px;text-align:center;font-size:17px;-moz-appearance:textfield;appearance:textfield}.bright .num input::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}.bright .sl+.sl{margin-top:8px}.bright details{margin-top:6px}
#saved{position:fixed;left:50%;bottom:calc(76px + env(safe-area-inset-bottom));transform:translateX(-50%);z-index:7;width:max-content;max-width:88vw;
  text-align:center;font-weight:600;font-size:15px;color:#12100c;background:#7ddc78;border-radius:22px;pointer-events:none}
#saved:not(:empty){padding:9px 18px}
.emo{display:grid;grid-template-columns:repeat(8,1fr);gap:4px;margin-top:10px}
.emo button{width:auto;min-height:44px;margin:0;padding:0;font-size:22px;background:var(--sunk)}
.pv{margin-top:18px}
.pv canvas{display:block;width:100%;border-radius:8px;border:1px solid var(--rail)}
.pv .hint{margin:8px 0 0}
.hint{color:var(--slate);font-size:15px;margin-bottom:8px}
.guest{padding:12px 0;border-bottom:1px solid var(--rail)}
.guest .acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.pick{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:12px 0}
.pick select{min-height:44px;max-width:55%;padding:0 10px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);color:inherit;font:inherit}
.rules .tog{padding:8px 0}.rules .sl{margin-top:12px}
.guest .share{margin:8px 0 4px}.guest .share>*{flex:1;margin:0;min-height:48px;box-sizing:border-box}a.btn{display:flex;align-items:center;justify-content:center;min-height:48px;border-radius:12px;font-weight:600;text-decoration:none;color:inherit;background:var(--rail)}
.state{color:var(--slate);font-size:15px;margin-left:10px}.guest summary{font-weight:400;font-size:15px;color:var(--slate)}
.guest input[readonly]{margin-top:8px;font-size:15px}
fieldset+.hint{margin-top:12px}
.week{display:grid;grid-template-columns:repeat(7,1fr);gap:5px}.week span{justify-content:center;padding:0;font-size:15px}
.tabs{position:fixed;left:0;right:0;bottom:0;z-index:6;display:flex;justify-content:center;gap:4px;padding:6px 10px calc(6px + env(safe-area-inset-bottom));background:var(--bg);border-top:1px solid var(--rail)}
.tabs button{flex:1;max-width:140px;min-width:0;min-height:50px;margin:0;padding:0 4px;font-size:16px;font-weight:600;color:var(--slate);background:none;border-radius:11px}
.tabs button[aria-selected=true]{color:#12100c;background:var(--sodium)}
.pxnow{display:flex;gap:16px;align-items:flex-start;margin-top:16px;padding-top:16px;border-top:1px solid var(--rail)}.pxnow div{flex:1;min-width:0}.pxnow h2{margin:0 0 6px}
.pxnow .pick{display:block;margin:0;font-size:15px;color:var(--slate)}.pxnow .pick select{width:100%;max-width:none;margin-top:6px;color:var(--dust);font-size:17px}
.grp{font-size:15px;color:var(--slate);margin:22px 4px 8px}
.list{padding:4px 16px}.list>details+details{border-top:1px solid var(--rail)}.list>details>summary{min-height:56px}.list summary small{margin-left:auto;margin-right:14px;font-weight:400;font-size:15px;color:var(--slate)}.list>details[open]{padding-bottom:14px}
.dots label span{width:44px;padding:0;justify-content:center;font-size:0}.dots label i{width:24px;height:24px}.dots .own span{width:auto;padding:0 10px;font-size:17px}
.pic{display:block;width:100%;min-height:0;margin:2px 0 0;padding:0;background:none;color:var(--sodium);font-weight:600;border-radius:9px}.pic span{display:block;padding:5px 0 7px;font-size:14px;line-height:1.3}
.rest summary{min-height:44px;font-size:15px;color:var(--slate)}.rest .side{margin-top:4px}
.sub{border-top:1px solid var(--rail)}.sub[open]{padding-bottom:12px}h4+.sub{border:0}
#replay{width:100%;min-height:36px;padding:0;font-size:14px}.auto{margin:4px 0 0!important}
.pair2>span{display:block}.nopair .pair2{display:none}
[hidden]{display:none!important}
.order{list-style:none}.order li{border-bottom:1px solid var(--rail);background:var(--panel)}
.order li.held{position:relative;z-index:2;background:var(--sunk);border-radius:10px}
.top{display:flex;align-items:center;gap:4px;min-height:60px}
.grip{flex:none;width:44px;min-height:52px;margin:0 0 0 -12px;background:none;touch-action:none;cursor:grab;-webkit-user-select:none;user-select:none}
.grip i{display:block;width:14px;height:22px;margin:auto;background:radial-gradient(circle,var(--slate) 2px,transparent 2.5px) 0 0/7px 7.33px}
.nm{flex:1;min-width:0;width:auto;margin:0;min-height:52px;background:none;color:inherit;text-align:left;font-weight:600}
.nm small{display:block;font-weight:400;font-size:15px;color:var(--slate)}
.top .tog{flex:none}
.backon{margin-top:12px}.backon .pick{margin:0}.backon .pick select{max-width:none}.backon .hint{margin:8px 0 0}.backon .hint:empty{display:none}.backon input{width:100%;margin:10px 0 0;min-height:46px;padding:0 12px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);color:inherit;font:inherit;color-scheme:dark}
.more{padding:4px 0 6px;border-top:1px solid var(--rail);margin-top:12px}
.lead{display:flex;align-items:center;gap:14px;margin-bottom:14px}.lead .hint{flex:1;margin:0}
.order .mod{background:var(--panel);border:0;border-radius:14px;padding:4px 12px 12px;margin-bottom:12px}
.mod .grip{display:none}.mod .nm{display:flex;align-items:center;justify-content:space-between;font-size:18px;min-height:48px}
.mod .nm::after{content:"";flex:none;width:9px;height:9px;margin:0 6px 4px;border:solid var(--slate);border-width:0 2px 2px 0;transform:rotate(45deg)}
.mod .nm[aria-expanded=true]::after{transform:rotate(225deg);margin-bottom:-4px}.mod .top{min-height:48px}
.two{display:grid;grid-template-columns:minmax(0,1fr) 98px;gap:16px;align-items:start}
.side .tog{gap:8px;font-size:15px;line-height:1.25}.side .tog input{width:46px;height:28px}.side .tog input::after{width:20px;height:20px}.side .tog input:checked::after{left:22px}
.side canvas[data-card]{margin-top:2px;border-radius:6px}.side+.side{margin-top:8px}
.side img{display:block;width:98px;height:98px;margin-top:2px;border-radius:9px;image-rendering:pixelated;background:var(--sunk)}
.side small{display:block;margin-top:5px;font-size:14px;line-height:1.35;color:var(--slate)}.side .bk{color:var(--sodium)}.side .bk:empty{display:none}
.side:has(.tog input:not(:checked)) canvas,.side:has(.tog input:not(:checked)) img{opacity:.3}
.cap{display:flex;align-items:center;min-height:44px;font-size:15px;font-weight:600;color:var(--slate)}
.where{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:12px}.where button{margin:0}.where button:disabled{opacity:.35}
#menu{width:100%;min-height:48px;padding:0 12px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);color:inherit;font:inherit}.shot img{cursor:pointer}
.more h4{font-size:16px;margin-top:10px}.more .gap{margin:20px 0 6px;padding-top:14px;border-top:1px solid var(--rail)}.more .acts{flex-wrap:wrap}.more .acts button{flex:1 1 auto}
.sorting [data-fixed],.sorting .two,.sorting .more{display:none}.sorting .grip{display:block}.sorting .nm{pointer-events:none}.sorting .nm::after{display:none}
.order.sorting .mod{padding:2px 12px;margin-bottom:6px}
.more .sl{margin:12px 0 0}.pair2{margin:14px 0}.pair2 div{display:flex;gap:8px;margin-top:8px}
.pair2 select{min-height:46px;min-width:0;padding:0 10px;border-radius:10px;border:1px solid var(--rail);background:var(--sunk);color:inherit;font:inherit}
.pair2 select:first-child{flex:1}.pair2 select:last-child{flex:none;width:7.2em}
.whole .pick{margin:0}.whole .hint{margin:10px 0 0}.whole .pick span{display:none}.whole .pick select{width:100%;max-width:none}a.btn{text-align:center}
.acts{display:flex;gap:8px;margin-top:12px}.acts>button,.acts>a.btn{flex:1}
.ok{color:#7ddc78;background:var(--panel);border-radius:14px;padding:14px 16px;margin-bottom:16px}
.err{color:var(--red);background:var(--panel);border-radius:14px;padding:14px 16px;margin-bottom:16px}
{{PIXOOCSS}}
.big{display:none}
/* With room for it, Now stays down the side and the other tabs open beside it. */
@media (min-width:1000px){
body{max-width:none;padding:0 0 48px;font-size:16px}
h1{position:fixed;left:24px;top:0;z-index:7;margin:0;line-height:64px}
.tabs{top:0;bottom:auto;height:64px;justify-content:flex-start;align-items:center;gap:8px;padding:0 24px 0 448px;border-top:0;border-bottom:1px solid var(--rail)}
.tabs button{flex:none;width:auto;min-width:120px;min-height:44px}#tab_now{display:none}
main{margin-left:424px;padding:88px 24px 0;max-width:1560px}
#p_now{position:fixed;left:0;top:64px;bottom:0;width:424px;overflow-y:auto;padding:24px 12px 24px 24px;scrollbar-width:thin;scrollbar-color:var(--rail) transparent}
#p_now section{padding:14px 16px;margin-bottom:12px}
body>.err,body>.ok{margin:88px 24px -72px 448px}
#saved{bottom:24px}.big{display:inline}
section,details{scroll-margin-top:76px}
.whole{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);column-gap:24px;align-items:center}.whole h2{grid-column:1/-1}.whole .hint{margin:0}
#mods{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:16px}.order .mod{margin:0;padding:6px 16px 16px}
#mods:has([aria-expanded=true],details[open]){align-items:start}
#mods.sorting{display:block;max-width:560px}.order.sorting .mod{padding:2px 12px;margin-bottom:6px}
.two{grid-template-columns:minmax(0,1fr) 120px}.side img{width:120px;height:120px}
#p_send{display:grid;grid-template-columns:repeat(auto-fit,minmax(400px,1fr));gap:0 16px;align-items:start}
#p_settings,[data-with=settings]{max-width:720px}
#p_send form>button:not(.quiet),.list form>button:not(.quiet){width:auto;min-width:200px}
.gal{grid-template-columns:repeat(auto-fill,minmax(88px,1fr))}
}
@media (hover:hover){
button:not(:disabled):hover,a.btn:hover,.filebtn:hover,.chips label:hover span,select:hover{filter:brightness(1.15)}
.pic:hover canvas,.pic:hover img,.shot img:hover{outline:2px solid var(--sodium);outline-offset:1px}
.tabs button[aria-selected=false]:hover,summary:hover{color:var(--dust)}
}
.picks{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.picks:not(:empty){margin-top:18px}.picks img{display:block;width:100%;aspect-ratio:2/3;object-fit:cover;border-radius:8px;margin-bottom:8px}.picks b{display:block;font-size:15px;line-height:1.25;overflow-wrap:anywhere}.picks small{color:var(--slate);font-size:14px}
.dropping::after{content:"Drop to add it";position:fixed;inset:12px;z-index:9;display:grid;place-items:center;font-size:28px;font-weight:700;border:3px dashed var(--sodium);border-radius:20px;background:rgba(16,15,13,.88);pointer-events:none}
</style></head><body data-pps="{{PPS}}">
<h1>Displays</h1>
{{ERR}}
<main>
<div class="tp" id="p_now" role="tabpanel" aria-labelledby="tab_now">
<section class="bright"><form id="bright" method="post" action="/sign" autocomplete="off"><input type="hidden" name="do" value="brightness">
{{BRIGHT}}<button class="save">Save</button></form></section>
{{NEWSHOTS}}{{POWER_RISK}}{{DUE}}<section><label class="tog"><span>Sign<small id="onoff" role="status">{{ONOFF}}</small></span><input type="checkbox" id="power"{{POWER}}></label>
<canvas id="live" width="768" height="128" role="img" aria-label="What the sign shows now"></canvas>
<p class="hint">Showing: <span id="what" role="status"></span></p>
<div class="pxnow"><img id="mirror" src="/frame.png" alt="What the Pixoo shows now"><div><h2>Pixoo</h2>{{PIN}}</div></div></section>
<section><h2>Show something now</h2><select id="menu" aria-label="What to show">{{SHOWNOW}}</select>
<div class="where"><button type="button" data-on="both">Both</button><button type="button" class="quiet" data-on="sign">Sign</button><button type="button" class="quiet" data-on="pixoo">Pixoo</button></div></section>
{{MOVIES}}<section><h2>Timer</h2><div id="timers"></div>
<div class="quick five">{{PRESETS}}</div>
<details id="d_timer"><summary>Name it, or pick another time</summary>
<label class="f" for="tname">Name (optional)</label>
<input type="text" id="tname" maxlength="9" autocomplete="off" placeholder="PIZZA">
<div class="own-time"><input type="number" id="tmin" min="1" max="600" inputmode="numeric" placeholder="Other minutes" aria-label="Other minutes"><button type="button" id="tgo">Start</button></div>
</details></section></div>
<div class="tp" id="p_send" role="tabpanel" aria-labelledby="tab_send" hidden>
<div><section id="s_message"><h2>Message</h2>{{NOW}}
<form method="post" action="/sign" data-preview="/sign/preview">
<input type="hidden" name="do" value="message">
<label class="f" for="text">Text</label>
<input type="text" id="text" name="text" maxlength="{{MAX}}" autocomplete="off" required>{{PICKER}}
<fieldset><legend>Color</legend><div class="chips dots">{{COLORS}}{{CUSTOM}}</div></fieldset>
<fieldset><legend>Erase it after</legend><div class="chips">{{STAY}}</div></fieldset>
{{PREVIEW}}<button>Send to sign</button></form></section>
<section id="s_photos"><h2>Photos</h2>
<p class="hint">For the Pixoo and the wall board. Tap one to show it now.<span class="big"> You can drag photos and videos onto this page to add them.</span></p>{{PHOTOS}}</section></div>
<div><section><h2>Photos and clips from guests</h2>
<p class="hint">Deleted after 24 hours unless you keep them.</p>{{GUESTSHOTS}}</section>
<section><details id="d_guests"><summary><h2>Guest links</h2></summary>
<p class="hint">Lets someone send messages, photos and short videos from anywhere, and nothing else. Anyone who has the link can use it.</p>{{GUESTS}}
<form method="post" action="/sign">
<input type="hidden" name="do" value="guest">
<label class="f" for="guest">Their name</label>
<input type="text" id="guest" name="name" maxlength="30" autocomplete="off" required>
<button>Make a link</button></form></details></section></div></div>
<div class="tp" data-with="settings" hidden>
<h3 class="grp">What they show</h3>
<section class="list"><details id="d_chores"><summary><h2>Reminders</h2></summary>{{CHORES}}
<form method="post" action="/sign">
<input type="hidden" name="do" value="chore">
<label class="f" for="chname">What</label>
<input type="text" id="chname" name="name" maxlength="26" autocomplete="off" placeholder="Trash tonight" required>
<label class="f" for="chat">When</label>
<input type="time" id="chat" name="at" value="18:00" required>
<fieldset><legend>Repeat on (none means just once)</legend><div class="chips week">{{WEEK}}</div></fieldset>
<p class="hint">It stays up from then until someone taps Done on the Now tab. A repeating one gives up after 12 hours.</p>
<button>Add reminder</button></form></details><details id="d_count"><summary><h2>Countdowns</h2></summary>{{LIST}}
<form method="post" action="/sign" data-preview="/sign/preview">
<input type="hidden" name="do" value="countdown">
<label class="f" for="name">Name</label>
<input type="text" id="name" name="name" maxlength="{{MAXNAME}}" autocomplete="off" placeholder="Christmas" required>
<label class="f" for="date">Date</label>
<input type="date" id="date" name="date" min="{{TODAY}}" required>
{{PREVIEW}}<button>Add countdown</button></form></details></section></div>
<form id="settings" method="post" action="/sign" autocomplete="off">
<input type="hidden" name="do" value="settings"><input type="hidden" name="order" value="{{ORDER}}">
<div class="tp" id="p_modules" role="tabpanel" aria-labelledby="tab_modules" hidden>
<section class="whole"><h2>What the Pixoo does</h2>{{PIXOO}}<p class="hint" id="porder"></p></section>
<div class="lead"><p class="hint">Tap a name for its settings, or a picture to show it now.</p><button type="button" class="quiet" id="sort" aria-pressed="false">Change order</button></div>
<ul class="order" id="mods">{{CARDS}}</ul></div>
<div class="tp" id="p_settings" role="tabpanel" aria-labelledby="tab_settings" hidden>
<section class="list"><details id="d_days"><summary><h2>Holidays</h2></summary><input type="hidden" name="has_days" value="1"><input type="hidden" name="has_festive" value="1">{{FESTIVE}}
<p class="hint" style="margin-top:14px">Which ones. Christmas and Halloween start a week early.</p>{{HOLIDAYS}}</details><details id="d_c_split"><summary><h2>Split screen</h2></summary>
<p class="hint">Less important cards can share the sign, two at a time.</p>
<canvas width="768" height="128" data-card="split" role="img" aria-label="Split screen preview"></canvas>
<span class="hint" id="n_split" hidden>Example. Nothing is sharing right now.</span>
<input type="hidden" name="has_split" value="1">{{SPLIT}}
<p class="hint">Stocks show just the biggest mover. Two together stay up for the first one's time.</p></details>{{LAMP}}<details id="d_scroll"><summary><h2>Sign scrolling</h2></summary>
{{SCROLLS}}
<p class="hint" id="how">Time your sign once so the scrolls come out right.</p>
<button type="button" id="timer">Time it</button></details></section></div>
<button class="save">Save settings</button></form>
<form id="pixoo" method="post" action="/" autocomplete="off"><input type="hidden" name="do" value="save">
<input type="hidden" name="order" value="{{PIXOOORDER}}"></form>
<div class="tp" data-with="settings" hidden>
<h3 class="grp">How they're doing</h3>
<section class="list"><details id="d_pi"><summary><h2>Pi health</h2><small>{{PIWELL}}</small></summary>{{PI}}</details>
<details id="d_data"><summary><h2>Where the data comes from</h2><small>{{DATAWELL}}</small></summary>{{HEALTH}}</details></section>
<div class="acts"><button type="button" class="quiet" data-board="refresh">Refresh data</button>
<button type="button" class="quiet" data-board="restart">Restart Pixoo</button></div>
<div class="acts"><a class="btn" href="/pihole">Pi-hole stats</a> <a class="btn" href="/timelapse">Time lapse</a></div>
<h3 class="grp">Wall board</h3>
<div class="acts"><a class="btn" href="/layout">Layout</a><a class="btn" href="/gallery">Gallery and framing</a></div></div>
</main>
<nav class="tabs" role="tablist" aria-label="Sections"><button type="button" role="tab" id="tab_now" aria-controls="p_now" aria-selected="true" data-tab="now">Now</button><button type="button" role="tab" id="tab_modules" aria-controls="p_modules" aria-selected="false" data-tab="modules">Modules</button><button type="button" role="tab" id="tab_send" aria-controls="p_send" aria-selected="false" data-tab="send">Send</button><button type="button" role="tab" id="tab_settings" aria-controls="p_settings" aria-selected="false" data-tab="settings">Settings</button></nav>
<p id="saved" role="status"></p>
<script>{{SCRIPT}}{{OWNER}}{{PIXOOJS}}</script></body></html>"""

MOVIES = """<section id="s_movies"><h2>Pick a movie</h2>
<p class="hint">Three you haven't watched, here and on the displays.</p>
<form id="movies"><fieldset><legend>How long have you got?</legend><div class="chips">%s</div></fieldset>
<label class="pick"><span>Genre</span><select name="genre"><option value="">Any</option></select></label>
<label class="pick" hidden><span>Unwatched by</span><select name="user"></select></label>
<button>Pick 3</button></form><div class="picks" id="picks" role="status"></div></section>
""" % "".join('<label><input type="radio" name="most" value="%d"%s><span>%s</span></label>' % (v, " checked" if not v else "", words)
              for v, words in ((0, "Any"), (90, "1\u00bd hr"), (120, "2 hr"), (150, "2\u00bd hr")))

SWATCH = {"white": "#fff", "red": "#f00", "orange": "#ff7a1a", "yellow": "#ffd21f",
          "green": "#0f0", "cyan": "#0ff", "blue": "#4a6bff", "purple": "#a64dff"}


def _chips(name, options, chosen):
    return "".join(
        '<label><input type="radio" name="%s" value="%s"%s><span>%s%s</span></label>' % (
            name, value, " checked" if value == chosen else "",
            '<i style="background:%s"></i>' % SWATCH[value] if value in SWATCH else "",
            label) for value, label in options)


def _item(title, small, do, button, name="", more=""):
    e = html.escape
    return ('<div class="item"><div>%s<small>%s</small></div><form method="post" action="/sign">'
            '<input type="hidden" name="do" value="%s"><input type="hidden" name="name" value="%s">%s'
            '<button class="quiet" aria-label="%s %s">%s</button></form></div>' % (
                e(title), e(small), do, e(name), more, button, e(title), button))


def _power():
    """A heads-up on the first tab when the power might go."""
    import ticker
    now = dt.datetime.now().astimezone()
    found = signpower.read(ticker._file("power.json"), now)
    if not found:
        return ""
    day = lambda t: ("today" if t.date() == now.date() else t.strftime("%A")) + t.strftime(" %-I %p")
    high = found["level"] == signpower.HIGH
    return ('<section><h2>Power outage risk: %s</h2><p>%s</p><p class="hint">%s This is an estimate from the '
            'forecast.</p><p class="hint">Charge your phone and battery packs%s.</p></section>' % (
                "high" if high else "elevated",
                "Now until %s" % day(found["end"]) if found["start"] <= now else
                "From %s to %s" % (day(found["start"]), day(found["end"])), html.escape(signpower.reasons(found)),
                ", find a flashlight, and save your work" if high else " before then" if found["start"] > now else ""))


def _due(d):
    """What's waiting to be done, for the first tab."""
    rows = "".join('<div class="item"><div>%s<small>Since %s</small></div><form method="post" action="/sign">'
                   '<input type="hidden" name="do" value="done"><input type="hidden" name="id" value="%s">'
                   '<button class="quiet" aria-label="%s, done">Done</button></form></div>' % (
                       html.escape(c["name"]), at.strftime("%-I:%M %p"), html.escape(c["id"]),
                       html.escape(c["name"]))
                   for c, at in signhome.due(d, dt.datetime.now().astimezone()))
    return "<section><h2>To do</h2>%s</section>" % rows if rows else ""


def _chores(d):
    return "".join(_item(c["name"], "%s at %s" % (signhome.repeats(c), dt.time.fromisoformat(
        c["at"]).strftime("%-I:%M %p")), "unchore", "Remove", c["id"])
        for c in sorted(d.get("chores") or [], key=lambda c: c["at"]))


def _time(secs):
    m, s = divmod(secs, 60)
    return " ".join(x for x in ("%d min" % m if m else "", "%d sec" % s if s else "") if x)


def slider(name, label, value, low, high, unit="", step=1):
    """unit "" means seconds, shown as minutes and seconds."""
    key = name.replace(" ", "_")
    return ('<div class="sl"><div><label for="s_%s">%s</label><output id="v_%s" data-unit="%s">%s'
            '</output></div><input type="range" id="s_%s" name="%s" min="%d" max="%d" step="%d" value="%d"></div>'
            % (key, label, key, unit, "%d%s" % (value, unit) if unit else _time(value),
               key, name, low, high, step, value))


def bright(old="auto"):
    """Both displays' sliders. old is the Pixoo's level from before it had them."""
    import pixoohome
    import ticker
    conf = ticker.settings(load())
    day, night, start, end = pixoohome.levels(conf, old)

    def both(display, key, label, value):
        """A slider, with its number in a box to type in instead."""
        return re.sub("<output.*?</output>", (
            '<span class="num"><input type="number" id="v_%s" data-slide="s_%s" min="0" max="100" step="1" value="%d" '
            'inputmode="numeric" aria-label="%s %s brightness, percent">%%</span>' % (
                key, key, value, display, "night" if "night" in key else "day")), slider(key, label, value, 0, 100, "%"))
    at = dt.datetime.now().strftime("%H:%M")
    dark = start <= at < end if start <= end else at >= start or at < end
    kinds = {False: ("Day", (("Sign", "day", conf["day"]), ("Pixoo", "pixoo_day", day))),
             True: ("Night", (("Sign", "night", conf["night"]), ("Pixoo", "pixoo_night", night)))}

    def rows(kind):
        return "".join(both(display, key, display, value) for display, key, value in kinds[kind][1])
    return ('<h2>%s brightness</h2>%s<details id="d_night"><summary>%s brightness and night hours</summary>%s<div class="hours">%s</div>'
            '<p class="hint">Night hours are for both displays. The sign then keeps to the clock, what\'s playing, messages, timers and '
            'alerts. At 5%% and under it turns small and red, the dimmest it can go. 0%% is completely dark.</p></details>') % (
        kinds[dark][0], rows(dark), kinds[not dark][0], rows(not dark), "".join(
            '<label>Night %s<input type="time" name="%s" value="%s" required></label>' % x
            for x in (("starts", "from", start), ("ends", "to", end))))


def _settings(d, sides, pixoo_order):
    """sides is what control.py knows of the Pixoo's half of each module."""
    import backon
    import modules
    import needed
    import signlink
    import ticker
    conf = ticker.settings(d)

    def inks(card):
        """The colors one of the sign's cards uses, under its picture."""
        out = dots = ""
        for slot, (label, usual) in ticker.SLOTS.items():
            if slot.split(".")[0] != card:
                continue
            picked = conf["colors"].get(slot, "")
            plain = "#%02x%02x%02x" % tuple(signlink.rgb_of(
                usual or ("red" if card == "warning" else "cyan")))
            dots += '<i data-dot="%s" style="background:%s"></i>' % (slot, picked or (plain if usual else "none"))      # hollow: automatic
            out += ('<div class="ink"><label><input type="color" data-slot="%s" data-usual="%s"%s value="%s">'
                    '<span>%s%s</span></label><button type="button" class="quiet"%s>Reset</button>'
                    '<input type="hidden" id="k_%s" name="k_%s" value="%s"></div>' % (
                        slot, plain, "" if usual else " data-hollow", picked or plain, label,
                        "" if usual else "<small>%s</small>" % ("From the poster" if card == "playing" else "Automatic"),
                        "" if picked else " hidden", slot, slot, picked))
        return '<details class="inks"><summary><span>Colors</span>%s</summary>%s</details>' % (dots, out) if out else ""
    words = {k: label for k, label, _ in ticker.CARDS}
    shown = {k: label for k, label, _ in together.SCREENS}
    extra = {"now": '<label class="tog"><span>Animate the weather icons<small>The sign stays dark for about 3 seconds while they load.</small></span>'
             '<input type="checkbox" name="animate"%s></label>' % (" checked" if conf["animate"] else "")}

    screens = [("", "Photos")] + [(k, label) for k, label, _ in together.SCREENS if k != "photo"]

    def goes_with(key):
        """What the Pixoo shows while the sign has this up, and for how long."""
        own = [("alert", "The alert")] if key in together.ALERTS else [("message", "The message")] if key == "message" else [
            ("poster", "The poster")] if key in together.POSTERS else [
            (key, "The photo" if key == "snap" else "A picture to match")] if key in together.SCENES else []
        name = {**words, "message": "messages"}[key]
        return ('<div class="pair2"><span>Meanwhile, the Pixoo shows</span><div><select name="m_%s" aria-label="What the Pixoo shows with %s">%s</select>'
                '<select name="ms_%s" aria-label="How long, for %s">%s</select></div></div>') % (
            key, name, _options(own + screens, conf["match"][key][0]), key, name,
            _options([(n, _time(n)) for n in together.SECONDS], conf["match"][key][1]))

    def settings_of(key, titled):
        """Everything about one of the sign's cards."""
        inside = (backon.line(key, words[key] + " on the sign", "c_" + key, conf["cards"][key], conf["back"].get(key))
            + needed.choice(key, needed.CARDS, conf["always"])
            + ('<p class="hint">%s</p><input type="hidden" name="t_%s" value="%d">' % (FIXED[key], key, conf["secs"][key])
               if key in FIXED else slider("hd_" + key, "Each time, stays up for", conf["hold"][key], 60, 900, step=60)
               + '<p class="hint">While it lasts, it comes back after about %d minutes. With others, they scroll by together.</p>'
               '<input type="hidden" name="t_%s" value="%d">' % (ticker.AGAIN[key], key, conf["secs"][key])
               if key in ticker.AGAIN else slider("t_" + key, "Stays up for", conf["secs"][key], 10, 300, step=10))
            + '<p class="hint" id="l_%s" hidden></p>' % key
            + (select("p_" + key, "Long text", (("scroll", "Scrolls"), ("pages", "Pages")),
                      "pages" if conf["pages"][key] else "scroll") if key in conf["pages"] else "")
            + goes_with(key) + extra.get(key, ""))
        return ('<details class="sub"><summary>%s</summary>%s</details>' if titled else '<h4>%s</h4>%s') % (
            words[key] if titled else "On the sign", inside)

    def follows(cards, screen, about):
        """The Pixoo's side of one that shows the sign's own words: whether it goes along."""
        return modules.pixoo_side(screen, modules.switch(
            "Pixoo", "", any(conf["match"][c][0] for c in cards), "Show %s on the Pixoo" % about,
            ' data-says="%s" data-to="%s"' % (",".join(cards), screen)), about)
    rows = ""
    for key, name, cards, screen in modules.in_order(conf["order"], pixoo_order):
        cards = sorted(cards, key=conf["order"].index)      # none for what's only on the Pixoo
        many = len(cards) > 1
        left = ('<p class="cap">Sign</p>' if many else "") + modules.few([modules.sign_side(
            c, words[c] if many else "Sign", words[c], conf["cards"][c], QUIET[c],
            backon.note("c_" + c, conf["back"].get(c)) + inks(c)) for c in cards]) or modules.absent()
        more = ("<h4>On the sign</h4>" if many else "") + "".join(settings_of(c, many) for c in cards)
        if screen in together.SAYS:
            right = follows(cards, screen, name)
        elif screen in sides:
            toggle, back, inside = sides[screen]
            right = modules.pixoo_side(screen, toggle, name, back)
            if screen == "photo":
                left, whose = sides["whose"]
                inside = whose + inside
            more += "<h4%s>On the Pixoo</h4>" % (' class="gap"' if cards else "") + inside
        else:
            other = shown.get(conf["match"][cards[0]][0]) if cards else ""
            right = modules.nothing("Shows %s with it" % other if other else "Shows photos.")
        rows += modules.row(key, name, cards, screen, left, right, more + modules.links(key))
    rows = modules.fixed("clock", "Clock", modules.sign_side("clock", "Sign", "Clock", None, "", inks("clock")),
                         modules.nothing("Shows photos."),
                         slider("clock", "Time between cards", conf["clock"], 10, 900, step=10)) + modules.fixed(
        "message", "Messages", modules.sign_side("message", "Sign", "Messages", None, "Example. No messages right now."),
        follows(["message"], "message", "messages"),
        '<p class="hint">A new one shows right away, then keeps coming back until it\'s erased. If several people send one, they take turns.</p>'
        + goes_with("message") + slider("msg_for", "Shows for", conf["msg_for"], 10, 300, step=10)
        + slider("msg_gap", "Time between showings", conf["msg_gap"], 10, 1800, step=10)
        + '<label class="tog"><span>Messages from guests<small>The switch for everyone. Each person has their own under Guest links.</small></span>'
        '<input type="checkbox" name="guests"%s></label>' % (" checked" if conf["guests"] else "")) + rows
    screen_of = {c: m[3] for m in modules.MODULES for c in m[2]}
    now_list = [("Clock", "clock", "")] + [(words[k], k, screen_of[k]) for k in conf["order"]] + [(m[1], "", m[3]) for m in modules.MODULES if not m[2]]
    return (("SHOWNOW", "".join('<option data-card="%s" data-px="%s">%s</option>' % (card, screen, html.escape(label))
                                for label, card, screen in now_list)), ("CARDS", rows), ("ORDER", ",".join(conf["order"])), ("PIXOO", select("pixoo", "", together.MODES, conf["pixoo"])),
            ("FESTIVE", "".join(
                '<label class="tog"><span>%s<small>%s</small></span><input type="checkbox" name="f_%s"%s></label>' % (
                    label, more, k, " checked" if conf["festive"][k] else "") for k, label, more in (
                    ("sign", "On the sign", "Colors on the clock, a greeting and the New Year's countdown."),
                    ("pixoo", "On the Pixoo", "String lights, holiday colors and pictures.")))),
            ("HOLIDAYS", "".join('<label class="tog"><span>%s</span><input type="checkbox" name="y_%s"%s></label>' % (
                h[1], h[0], " checked" if conf["holidays"][h[0]] else "") for h in signholiday.HOLIDAYS)),
            ("PPS", "%g" % conf["pps"]),
            ("LAMP", '<details id="d_lamp"><summary><h2>Lamp</h2></summary><input type="hidden" name="has_lamp" value="1"><label class="tog"><span>Joins in with the displays'
             '<small>If it\'s on, it changes color for a moment when a storm is coming, at sunset, and when a guest sends a photo.</small></span>'
             '<input type="checkbox" name="lamp"%s></label></details>' % (" checked" if conf["lamp"] else "") if LIFX_IP or os.path.exists(LAMP) else ""),
            ("SCROLLS", slider("scrolls", "Times through, at least", conf["scrolls"], 1, 4, " ")), ("SPLIT", "".join('<label class="tog"><span>%s</span><input type="checkbox" name="h_%s"%s></label>' % (
                dict((k, words) for k, words, _ in ticker.CARDS)[k], k, " checked" if on else "")
                for k, on in conf["split"].items())))


GAPS = ((0, "No wait"), (60, "1 min"), (300, "5 min"), (900, "15 min"), (1800, "30 min"),
        (3600, "1 hour"), (21600, "6 hours"))
DAILY = ((0, "No limit"), (1, "1"), (3, "3"), (5, "5"), (10, "10"), (25, "25"), (50, "50"))
ENDS = ((0, "Never"), (3600, "In 1 hour"), (86400, "In 1 day"), (604800, "In 1 week"),
        (2592000, "In 30 days"))


def _options(choices, current):
    return "".join('<option value="%s"%s>%s</option>' % (
        v, " selected" if v == current else "", words) for v, words in choices)


def select(name, label, choices, current):
    return '<label class="pick"><span>%s</span><select name="%s"%s>%s</select></label>' % (
        label, name, "" if label else ' aria-label="What the Pixoo shows"', _options(choices, current))


GUEST_RULES = (("on", "Can send", "Turning this off takes their messages down. The link still opens."),
               ("night", "Can send at night", ""),
               ("now", "New ones show right away", "Off, they wait for a turn."),
               ("chores", "Can check off reminders", "They see the ones that are due."),
               ("sign", "Show their name", "At the start of new messages."))


PHOTOS = (("show", "Show right away"), ("ask", "Check first"), ("off", "Off"))


def _guests():
    import guest
    lst, e = guest.guests(), html.escape
    if not lst:
        return ""
    base, out = guest.address(), ""
    if not base:
        out = '<p class="hint">Links work once Tailscale is set up on the Pi. See the README.</p>'
    for n, g in enumerate(lst):
        can = guest.rules(g, len(lst) > 1)
        link = ('<input type="text" readonly aria-label="Link for %s" value="%s/%s">' % (
            e(g["name"]), e(base), e(g["token"]))) if base else ""
        if base:
            words = "Send a message to my LED sign: %s/%s" % (base, g["token"])
            link += ('<div class="acts share"><button type="button" data-copy aria-label="Copy the link for %s">'
                     'Copy link</button><a class="btn quiet" href="sms:?&amp;body=%s" '
                     'aria-label="Text the link for %s">Text it</a></div>' % (
                         e(g["name"]), e(quote(words, safe="")), e(g["name"])))
        togs = "".join(
            '<label class="tog"><span>%s%s</span><input type="checkbox" name="%s"%s></label>' % (
                label, "<small>%s</small>" % more if more else "", key,
                " checked" if can[key] else "") for key, label, more in GUEST_RULES)
        most = slider("most", "Messages last at most", can["most"], 5, guest.LONGEST, " min", step=5)
        most = most.replace("s_most", "s_most_%d" % n).replace("v_most", "v_most_%d" % n)
        ends, now, choices = can["ends"], time.time(), ENDS
        over = bool(ends) and now >= ends
        if ends:
            when = dt.datetime.fromtimestamp(ends).strftime("%b %-d, %-I:%M %p")
            choices = (("keep", ("Ended " if over else "") + when),) + ENDS
        limits = (select("photos", "Photos and videos for the Pixoo", PHOTOS, can["photos"])
                  + select("gap", "Wait between sends", GAPS, can["gap"])
                  + select("daily", "Most sends", DAILY, can["daily"])
                  + select("per", "Counted per", (("hour", "Hour"), ("day", "Day")), can["per"])
                  + select("ends", "Link stops working", choices, "keep" if ends else 0)
                  + '<p class="hint">Sent %s: %d</p>' % (
                      "this hour" if can["per"] == "hour" else "today", guest.used(g, now)))
        acts = "".join(
            '<form method="post" action="/sign" data-sure="%s"><input type="hidden" name="do" value="%s">'
            '<input type="hidden" name="name" value="%s"><button class="quiet">%s</button></form>'
            % (e(sure % g["name"]), do, e(g["name"]), label) for do, label, sure in (
                ("renew", "New link", "Make a new link for %s? The old one will stop working."),
                ("unguest", "Remove", "Remove %s? Their link will stop working.")))
        out += ('<div class="guest"><strong>%s</strong><small class="state">%s</small>%s'
                '<details id="d_g_%s"><summary>Settings</summary>'
                '<form class="rules"><input type="hidden" name="do" value="rules">'
                '<input type="hidden" name="name" value="%s">%s%s</form>'
                '<div class="acts">%s</div></details></div>' % (
                    e(g["name"]), "Ended" if over else "" if can["on"] else "Paused", link,
                    hashlib.sha256(g["name"].encode()).hexdigest()[:8], e(g["name"]), togs, most + limits, acts))
    return out


def page(err="", note="", pixoo=None):
    """pixoo is the Pixoo's share, from control.py: {placeholder: HTML}."""
    d, now, today = load(), time.time(), dt.date.today()
    up = ""
    for msg in d["messages"]:
        if msg["until"] <= now:
            continue
        left = (msg["until"] - now) / 60
        who = "From %s. " % msg["from"] if msg.get("from") else ""
        up += _item(msg["text"], who + "Until you clear it" if left > 60 * 24 * 365
                    else who + "Erased at " + dt.datetime.fromtimestamp(
                        msg["until"]).strftime("%-I:%M %p"), "clear", "Clear", msg.get("from", ""),
                    '<input type="hidden" name="sent" value="%r">' % msg["sent"])
    many = sum(m["until"] > now for m in d["messages"])
    if many > 1:
        up += ('<form method="post" action="/sign" data-sure="Clear all %d messages?"><input type="hidden" name="do" value="clear">'
               '<input type="hidden" name="all" value="1"><button class="quiet" style="margin:12px 0">Clear all</button></form>' % many)
    rows = ""
    for c in sorted(d["countdowns"], key=lambda c: c["date"]):
        date = dt.date.fromisoformat(c["date"])
        days = (date - today).days
        if days >= 0:
            rows += _item(c["name"], "%s, %s" % (date.strftime("%b %-d, %Y"), {
                0: "today", 1: "tomorrow"}.get(days, "%d days" % days)),
                "remove", "Remove", c["name"])
    out = PAGE
    pixoo = {**dict.fromkeys(("PI", "PIWELL", "DATAWELL", "NEWSHOTS", "GUESTSHOTS", "PIXOOORDER", "PIN", "PHOTOS", "HEALTH", "MOVIES",
                              "PIXOOCSS", "PIXOOJS"), ""), **(pixoo or {"BRIGHT": bright()})}
    sides = pixoo.pop("SIDES", {})
    for key, value in (
            *pixoo.items(),
            ("ERR", '<p class="err" role="alert">%s</p>' % html.escape(err) if err else
             '<p class="ok" role="status">%s</p>' % html.escape(note) if note else ""),
            ("POWER", "" if d.get("off") else " checked"), ("ONOFF", "Off" if d.get("off") else "On"),
            ("PRESETS", "".join('<button type="button" class="quiet" data-min="%d" aria-label="%d minutes">%d</button>' % (
                m, m, m) for m in (5, 10, 15, 30, 60))),
            ("NOW", up), ("DUE", _due(d)), ("POWER_RISK", _power()), ("CHORES", _chores(d)),
            ("WEEK", "".join('<label><input type="checkbox" name="day%d"><span>%s</span></label>' % x
                             for x in enumerate(signhome.DAYS))), ("LIST", rows), ("GUESTS", _guests()),
            ("PREVIEW", PREVIEW), ("PICKER", PICKER), ("CUSTOM", CUSTOM), ("SCRIPT", SCRIPT), ("OWNER", OWNER_SCRIPT), *_settings(d, sides, pixoo["PIXOOORDER"].split(",")), ("MAXNAME", str(MAX_NAME)), ("MAX", str(MAX_TEXT)),
            ("COLORS", _chips("color", [(c, c.capitalize()) for c in COLORS], "white")),
            ("STAY", _chips("stay", STAY, "30")), ("TODAY", today.isoformat())):
        out = out.replace("{{%s}}" % key, value)
    return out
