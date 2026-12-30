"""
needed.py — keeping quiet until there's something to say.

Some screens and cards always have something they could show: every service up,
the Pi healthy, a race two months off. By default they wait until it matters.
Any of them can be set to always take its turn, on the settings page.
"""

import datetime as dt
import html

import signhome

SOON = 7                                      # days
NEAR = 3                                      # days, for a countdown
COLD, HOT = 10, 95                            # what it feels like, in degrees
BITTER = 0                                    # a night this low is worth knowing ahead of time
WINDY = 25                                    # mph
LIKELY = 50                                   # percent
FOG = (45, 48)
ICE = (56, 57, 66, 67)
SNOW = (71, 73, 75, 77, 85, 86)
OUTSIDE = "When it's wet, snowing, icy, foggy or windy, or feels %d\u00b0 or colder or %d\u00b0 or hotter." % (COLD, HOT)
AHEAD = "When snow, ice, storms or extreme temperatures are likely on one of its days."
FRESH = "Once, when there's a new one."
WEEK = "When there's a race within a week."
# What counts, for the Pixoo's screens and the sign's cards.
SCREENS = {"services": "When something's down, or Uptime Kuma doesn't answer.",
           "pi": "When it's hot, low on power or space, or has lost the internet.",
           "weather": OUTSIDE, "flag": "When one of the tracks has a race within a week.", "nascar": WEEK, "podium": WEEK, "pihole": "When its blocking is paused."}
CARDS = {"now": OUTSIDE, "weather": AHEAD, "weather 2": AHEAD, "countdown": "In its last %d days." % NEAR,
         "new": FRESH, "update": FRESH, "pihole": SCREENS["pihole"]}
ONCE = ("new", "update")                      # they've said it all the first time
PICKS = (("needed", "When needed"), ("always", "Always"))


def saved(always, keys):
    """The ones set to always show."""
    return [k for k in keys if isinstance(always, list) and k in always]


def update(always, form, keys):
    """The same after a page is sent in. One that doesn't mention a key leaves it be."""
    return [k for k in keys if (form["w_" + k] == "always" if "w_" + k in form else k in always)]


def choice(key, about, always):
    """The setting, for the settings page. Nothing for one that's always worth showing."""
    if key not in about:
        return ""
    return ('<label class="pick"><span>Show it</span><select name="w_%s">%s</select></label><p class="hint">Needed: %s</p>' % (
        key, "".join('<option value="%s"%s>%s</option>' % (v, " selected" if (v == "always") == (key in always) else "", words)
                     for v, words in PICKS), html.escape(about[key][0].lower() + about[key][1:])))


def nascar_soon(nascar, now):
    """Racing, or about to be within the week."""
    for r in (nascar or {}).get("rows") or []:
        if r.get("live"):
            return True
        for year in (now.year, now.year + 1):                 # it comes without one
            try:
                day = dt.datetime.strptime("%s %d" % (r["date"], year), "%a %b %d %Y").date()
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= (day - now.date()).days <= SOON:
                return True
    return bool((nascar or {}).get("live"))


def dirt_soon(dirt, now):
    dirt = dirt or {}
    if dirt.get("status", "OK") == "OK" and dirt.get("state") in ("racing", "watch", "rained", "rain"):
        return True
    for r in dirt.get("rows") or []:
        try:
            if 0 <= (dt.date.fromisoformat(r["date"]) - now.date()).days <= SOON:
                return True
        except (KeyError, TypeError, ValueError):
            continue
    return False


def outside(wx):
    """Whether the weather right now is any trouble."""
    wx = wx or {}
    code, feels = wx.get("code") or 0, wx.get("feels", wx.get("temp"))
    return bool(code >= 51 or code in FOG or (wx.get("wind") or 0) >= WINDY
                or feels is not None and not COLD < feels < HOT)


def forecast(doc, now, first):
    """The same for three days of the forecast, first days from today on."""
    day = (doc or {}).get("daily") or {}
    days = {(now.date() + dt.timedelta(days=first + i)).isoformat() for i in range(3)}
    for date, code, hi, lo, pct in zip(*(day.get(k) or [] for k in (
            "time", "weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_probability_max"))):
        if date not in days or None in (code, hi, lo):
            continue
        rough = code in SNOW or code in ICE or code >= 95
        if rough and (pct is None or pct >= LIKELY) or hi >= HOT or lo <= BITTER:
            return True
    return False


def countdown(name, sign, now):
    """Whether "countdown 1" or "countdown 2" is nearly here."""
    dates = sorted(c["date"] for c in (sign or {}).get("countdowns") or [] if c["date"] >= now.date().isoformat())
    place = int(name.split()[-1]) - 1
    return place < len(dates) and (dt.date.fromisoformat(dates[place]) - now.date()).days <= NEAR


def screen(name, dirt, wx, now):
    """Whether a Pixoo screen has something that matters."""
    svc = wx.get("services") or {}
    return bool({"services": lambda: svc.get("down") or svc.get("offline"),
                 "weather": lambda: outside(wx),
                 "pi": lambda: signhome.troubles(wx.get("sysnet")),
                 "flag": lambda: dirt_soon(dirt, now),
                 "nascar": lambda: nascar_soon(wx.get("nascar"), now),
                 "podium": lambda: nascar_soon(wx.get("nascar"), now),
                 "pihole": lambda: not (wx.get("pihole") or {}).get("enabled", True)}.get(name, lambda: True)())


def card(name, state, now, week=None, sign=None):
    """The same for a card on the sign, from state.json and the forecast."""
    state = state or {}
    if name.startswith("countdown "):
        return countdown(name, sign, now)
    return bool({"pihole": lambda: not (state.get("pihole") or {}).get("enabled", True),
                 "now": lambda: outside(state.get("weather")),
                 "weather": lambda: forecast(week, now, 1),
                 "weather 2": lambda: forecast(week, now, 4)}.get(name, lambda: True)())
