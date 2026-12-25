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
WEEK = "When there's a race within a week."
# What counts, for the Pixoo's screens and the sign's cards.
SCREENS = {"services": "When something's down, or Uptime Kuma doesn't answer.",
           "pi": "When it's hot, low on power or space, or has lost the internet.",
           "flag": "When one of the tracks has a race within a week.", "nascar": WEEK, "podium": WEEK, "pihole": "When its blocking is paused."}
CARDS = {"pihole": SCREENS["pihole"], "nascar": WEEK, "dirt": "When one of the tracks has a race within a week."}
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


def screen(name, dirt, wx, now):
    """Whether a Pixoo screen has something that matters."""
    svc = wx.get("services") or {}
    return bool({"services": lambda: svc.get("down") or svc.get("offline"),
                 "pi": lambda: signhome.troubles(wx.get("sysnet")),
                 "flag": lambda: dirt_soon(dirt, now),
                 "nascar": lambda: nascar_soon(wx.get("nascar"), now),
                 "podium": lambda: nascar_soon(wx.get("nascar"), now),
                 "pihole": lambda: not (wx.get("pihole") or {}).get("enabled", True)}.get(name, lambda: True)())


def card(name, state, now):
    """The same for a card on the sign, from state.json."""
    state = state or {}
    return bool({"pihole": lambda: not (state.get("pihole") or {}).get("enabled", True),
                 "nascar": lambda: nascar_soon(state.get("nascar"), now),
                 "dirt": lambda: dirt_soon(state.get("dirt"), now)}.get(name, lambda: True)())
