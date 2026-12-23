"""
pixoohome.py — what the Pixoo's house screens show: today's plans, the risk of
an outage and holidays. pixoomodern.py draws them.
"""

import os

import agenda
import config
import safefile
import signhome
import signholiday
import signpower


def _sign(data_dir):
    try:
        doc = safefile.read(os.path.join(data_dir, "sign.json"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def plans(data_dir, now):
    """[(kind, when, what)]: reminders due, then what's left of today, then
    tomorrow if there's room."""
    out = [("chore", "", c["name"]) for c, _ in signhome.due(_sign(data_dir), now)]
    for at, title, all_day in agenda.events(now):
        ahead = (at.date() - now.date()).days
        if ahead > 1:
            break
        out.append(("today" if not ahead else "tomorrow",
                    "" if all_day else at.strftime("%-I:%M"), title))
    return out


def power_now(data_dir, now):
    try:
        return signpower.read(safefile.read(os.path.join(data_dir, "power.json")), now)
    except (OSError, ValueError):
        return None


def holiday_now(data_dir, now):
    saved = _sign(data_dir).get("settings") or {}
    return signholiday.today(now, signholiday.shown(saved, "pixoo"))


def levels(settings, old="auto"):
    """(day, night, night starts, night ends) for the Pixoo, from the settings
    page. It keeps the sign's night hours. old is what the page saved before
    there was a slider for each: one level for all day, or "auto"."""
    settings = settings if isinstance(settings, dict) else {}

    def level(key, usual):
        for v in (settings.get(key), old):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return max(0, min(100, int(v)))
        return usual

    def hour(key, usual):
        v = settings.get(key)
        return v if isinstance(v, str) and len(v) == 5 else "%02d:00" % (usual % 24)
    return (level("pixoo_day", config.DAY_BRIGHTNESS), level("pixoo_night", config.NIGHT_BRIGHTNESS),
            hour("from", config.NIGHT_START), hour("to", config.NIGHT_END))


def brightness(data_dir, now, old="auto"):
    day, night, start, end = levels(_sign(data_dir).get("settings"), old)
    at = now.strftime("%H:%M")
    # Past midnight unless it starts earlier than it ends. The same time twice means no night.
    dark = start <= at < end if start <= end else at >= start or at < end
    return night if dark else day


_kept = {}


def theme(data_dir, now):
    """holiday_now, but only looked up now and then: some screens draw twelve
    times a second."""
    key = data_dir, now.strftime("%Y%m%d%H%M"), now.second // 20
    if key not in _kept:
        _kept.clear()
        _kept[key] = holiday_now(data_dir, now)
    return _kept[key]
