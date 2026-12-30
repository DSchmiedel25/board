"""
pixoolook.py — what each Pixoo screen looks like right now, for the settings page.

board.py's own drawings, fed what it last saved, so the page shows the real
thing without asking the board or the Pixoo. A screen with nothing to show gets
an example.
"""

import base64
import datetime as dt
import io
import json
import os
import threading
import time

EVERY = 20                            # seconds a set of pictures is good for
_lock = threading.Lock()              # the drawings keep a few things to themselves
_had = [(0, ""), None]           # (when, the weather's style), pictures


def _picture(img):
    """A PNG for the page. One that moves gives its middle, where everything's up."""
    if isinstance(img, tuple):
        img = img[0][len(img[0]) // 2]
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def _state(data_dir):
    try:
        with open(os.path.join(data_dir, "state.json")) as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _alert(now):
    """The words of a warning, watch or rain that's on, or None."""
    import ticker
    for name, parts, _ in ticker.all_cards({}, None, ticker._file("alerts.json"), now):
        card = ticker.base(name)
        if card in ticker.together.ALERTS:
            n = ticker.Now([], [], {}, ticker.settings(None), {"card": card, "parts": parts}, [])
            words = ticker.companion(("show", card, 1), n, now.timestamp())["words"].get(card)
            if words:
                return words[:1]
    return None


def said(sign, now):
    """The newest message that's up, with any others from the same person, or []."""
    import signpage
    import ticker
    up = sorted((m for m in signpage.messages(sign) if m["until"] > now), key=lambda m: -m["sent"])
    return ticker.one_run([m for m in up if m.get("from", "") == up[0].get("from", "")])


HELLO = {"text": "HELLO!", "color": "cyan", "from": "Guest"}


def _screens(look):
    """{name: function giving (picture, whether it's an example)}."""
    import board
    import pixoohome
    import pixoomodern
    import signpage
    import ticker
    home, now = board.DATA_DIR, dt.datetime.now().astimezone()
    doc = _state(home)
    dirt = {**(doc.get("dirt") or {})}
    wx = {**(doc.get("weather") or {}), **{k: doc.get(k) or {} for k in ("nascar", "services", "sysnet", "pihole", "bathroom")}}
    draw = lambda name, d=dirt, b={}, w=wx, phase=None: board.SCREENS[name](d, b, w, {}, phase=phase)

    def pick(real, name, sample):
        return (draw(name), False) if real else (sample(), True)

    def weather():
        """Set to be typed out, it's shown once it has finished."""
        real = "temp" in wx and wx.get("status") not in ("OFFLINE", "UNKNOWN")
        held = dict(pixoomodern.LOOK)
        pixoomodern.LOOK.update(typed=look == "typed")
        try:
            return draw("weather", w=wx if real else {**board.DEMO_WX, "status": "OK"}, phase=140 if look == "typed" else 0), not real
        finally:
            pixoomodern.LOOK.update(held)

    def playing():
        import jellyfin
        bath = board.fetch_jellyfin()
        on = bool(bath.get("playing"))
        return draw("jellyfin", b=bath if on else {**board.DEMO_JF, "title": "Movie title", "sub": "2024", "user": "",
                                                    "art": jellyfin.cover(jellyfin.example())}), not on

    def newest():
        import jellyfin
        import movies
        new = movies.posters(ticker.home_now(now)["new"])
        return (board.poster_picture(new[0]) if new else jellyfin.cover(jellyfin.example()).crop((0, 16, 64, 80))), not new

    def scene(card):
        """The picture that goes with a card, from what the sign has for it, or an example."""
        n = ticker.Now([], [], {}, ticker.settings(None), {"parts": []})
        if card == "snap":
            new = board.guestphotos.paths(now.timestamp())
            return (board.open_photo(new[-1]) if new else pixoomodern.empty("Guest photo", "", "purple")), not new
        return board.scene_picture(ticker.scene(card, n, now.timestamp())[0]), True

    def photo():
        shots = board.photo_list() or board.photo_list(("mine", "guests"))      # a picture to go by, even if they're off
        if shots:                                 # the newest
            with board.Image.open(os.path.join(home, board.PHOTO_DIR, shots[-1])) as img:
                return img.convert("RGB"), False
        return pixoomodern.empty("No photos", "Add some", "purple"), False
    nc, sysnet = wx["nascar"], wx["sysnet"]
    race = lambda: {**wx, "nascar": board.DEMO_WX["nascar"]}
    risk = {"level": 1, "start": now + dt.timedelta(hours=9), "end": now + dt.timedelta(hours=20), "why": ["wind"], "gust": 50}
    words, mine = _alert(now), said(signpage.load(), now.timestamp())
    return {
        "weather": weather, "jellyfin": playing, "photo": photo, "poster": newest,
        "flag": lambda: pick(dirt.get("rows"), "flag", lambda: draw("flag", {**board.DEMO_DIRT, "status": "OK", "rows": [
            {**r, "date": now.date().isoformat()} for r in board.DEMO_DIRT["rows"]]})),
        "nascar": lambda: pick(nc.get("rows"), "nascar", lambda: draw("nascar", w=race())),
        "podium": lambda: pick(board.race_candidates(nc), "podium", lambda: draw("podium", w=race())),
        "services": lambda: pick(wx["services"].get("rows") or wx["services"].get("offline"), "services",
                                 lambda: draw("services", w=board.DEMO_WX)),
        "agenda": lambda: pick(pixoohome.plans(home, now), "agenda", lambda: pixoomodern.reminders(now, ["Trash tonight", "Feed the cat"])),
        "pi": lambda: pick(sysnet.get("temp_c") or sysnet.get("disks"), "pi", lambda: draw("pi", w={"sysnet": {
            "temp_c": 52, "disks": [{"mount": "/", "pct": 38}], "mem": {"pct": 41}}})),
        "pihole": lambda: pick(wx["pihole"].get("total"), "pihole", lambda: draw("pihole", w=board.DEMO_WX)),
        "bathroom": lambda: pick(wx["bathroom"].get("people") is not None, "bathroom", lambda: draw("bathroom", w=board.DEMO_WX)),
        "holiday": lambda: pick(pixoohome.holiday_now(home, dt.datetime.now()), "holiday", lambda: pixoomodern.holiday(
            board, ("christmas", ("red", "green"), "tree", "MERRY CHRISTMAS"))),
        "power": lambda: pick(pixoohome.power_now(home, now), "power", lambda: pixoomodern.power(board, risk, now)),
        "alert": lambda: (board.scene_picture(words[0]) if words and isinstance(words[0], dict) and "scene" in words[0] else board.alert_picture(words or ["WINTER STORM WATCH TO %s 8PM" % (
            now + dt.timedelta(days=1)).strftime("%a").upper()]), not words),
        **{card: lambda card=card: scene(card) for card in ticker.together.SCENES},
        "message": lambda: (board.message_picture(ticker.on_pixoo(mine or [HELLO])[0]), not mine),
    }


TYPING, STEP = 11.2, .1                # seconds: how long it types for, and between pictures
_typed = [None, b""]                  # what it was drawn from, the moving picture


def typing():
    """The weather typing itself out, as a PNG that plays once. Kept until the weather changes."""
    import board
    import pixoomodern
    wx = _state(board.DATA_DIR).get("weather") or {}
    if "temp" not in wx or wx.get("status") in ("OFFLINE", "UNKNOWN"):
        wx = {**board.DEMO_WX, "status": "OK"}
    key = [wx.get(k) for k in ("temp", "feels", "code", "wind", "wind_dir", "high", "low", "status")] + [
        board.is_dark(), dt.date.today().isoformat()]
    with _lock:
        if _typed[0] != key:
            held = dict(pixoomodern.LOOK)
            pixoomodern.LOOK.update(typed=True)
            try:
                frames = [board.SCREENS["weather"]({}, {}, wx, {}, phase=i * STEP / board.WEATHER_STEP).convert("RGB")
                          for i in range(int(TYPING / STEP) + 1)]
            finally:
                pixoomodern.LOOK.update(held)
            out = io.BytesIO()
            frames[0].save(out, format="PNG", save_all=True, append_images=frames[1:], duration=int(STEP * 1000), loop=1)
            _typed[:] = key, out.getvalue()
        return _typed[1]


def looks(look="modern"):
    """{screen: {"src": a picture, "sample": whether it's an example}}. One that
    can't be drawn is left out rather than taking the rest with it."""
    import board
    look_ = look, tuple(sorted(board.settings()["photos"]))               # a switch shows its effect at once
    with _lock:
        if _had[1] is not None and _had[0][1] == look_ and 0 <= time.monotonic() - _had[0][0] < EVERY:
            return _had[1]
        out = {}
        for name, make in _screens(look).items():
            try:
                img, sample = make()
                out[name] = {"src": _picture(img), "sample": sample}
            except Exception as e:
                print("look %s: %r" % (name, e), flush=True)
        _had[:] = (time.monotonic(), look_), out
        return out
