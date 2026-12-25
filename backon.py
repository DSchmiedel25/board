"""
backon.py — switching something off for a while.

Every sign card and Pixoo screen has a switch. One that's off can come back by
itself: {key: {"pick": "4h", "at": "", "until": 1798300000}} is kept beside the
switches, in sign.json for the sign and screens.json for the Pixoo. Nothing has
to run when the time comes. Whoever reads the switches asks is_on().
"""

import datetime as dt
import html

PICKS = (("", "When I turn it on"), ("1h", "In 1 hour"), ("4h", "In 4 hours"), ("am", "Tomorrow at 7 AM"),
         ("7d", "In a week"), ("at", "Pick a day and time"))


def when(pick, at, now):
    """Seconds since 1970, or None if there's no telling."""
    if pick in ("1h", "4h"):
        return int(now.timestamp()) + int(pick[0]) * 3600
    try:
        if pick == "am":
            back = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(7))
        elif pick == "7d":
            back = now.replace(tzinfo=None) + dt.timedelta(days=7)       # the same time of day, whatever the clocks do
        elif pick == "at":
            back = dt.datetime.fromisoformat(at).replace(tzinfo=None)
        else:
            return None
        return int(back.astimezone().timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def saved(records, keys):
    """The ones that make sense."""
    return {k: r for k, r in (records if isinstance(records, dict) else {}).items()
            if k in keys and isinstance(r, dict) and isinstance(r.get("until"), (int, float))}


def is_on(on, record, now):
    """now is in seconds."""
    return bool(on or record and now >= record["until"])


def update(records, form, keys, on, now=None):
    """The records after a page is sent in. on(key) is where its switch is.
    The page sends everything each time, so an unchanged pick keeps the time it
    already had, even if that's gone by."""
    now = now or dt.datetime.now().astimezone()
    out = dict(records)
    for key in keys:
        pick, at = form.get("b_" + key), form.get("bt_" + key, "") if form.get("b_" + key) == "at" else ""
        if on(key) or pick == "":
            out.pop(key, None)
        elif pick is not None and (out.get(key, {}).get("pick"), out.get(key, {}).get("at", "")) != (pick, at):
            until = when(pick, at, now)
            out.pop(key, None)
            if until and until > now.timestamp():
                out[key] = {"pick": pick, "at": at, "until": until}
    return out


def words(until, now):
    """"3:15 PM", "Sat 7 AM" or "Feb 14, 7 AM"."""
    t = dt.datetime.fromtimestamp(until).astimezone()
    clock = t.strftime("%-I:%M %p").replace(":00", "")
    days = (t.date() - now.date()).days
    return clock if days == 0 else t.strftime("%a ") + clock if 0 < days < 7 else t.strftime("%b %-d, ") + clock


def note(name, record, now=None):
    """Under a switch, when it's coming back by itself."""
    now = now or dt.datetime.now().astimezone()
    live = record and record["until"] > now.timestamp()
    return '<small class="bk" data-bk="%s">%s</small>' % (html.escape(name), "Back on " + words(record["until"], now) if live else "")


def line(key, label, name, on, record, now=None):
    """Its setting. name is the switch it goes with."""
    now, e = now or dt.datetime.now().astimezone(), html.escape
    live = record if record and record["until"] > now.timestamp() else None
    pick = live["pick"] if live else ""
    return ('<div class="backon" data-on="%s"%s><label class="pick"><span>Turn back on</span><select name="b_%s" aria-label="When to turn %s back on">'
            '%s</select></label><input type="datetime-local" name="bt_%s" value="%s" aria-label="Day and time to turn %s back on"%s>'
            '<p class="hint"></p></div>') % (
        e(name), " hidden" if on else "", e(key), e(label), "".join('<option value="%s"%s>%s</option>' % (
            v, " selected" if v == pick else "", words_) for v, words_ in PICKS),
        e(key), e(live["at"]) if live else "", e(label), "" if pick == "at" else " hidden")
