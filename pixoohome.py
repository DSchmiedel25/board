"""
pixoohome.py — what the Pixoo's house screens show: today's plans, the risk of
an outage and holidays. pixoomodern.py draws them.
"""

import os

import agenda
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


_kept = {}


def theme(data_dir, now):
    """holiday_now, but only looked up now and then: some screens draw twelve
    times a second."""
    key = data_dir, now.strftime("%Y%m%d%H%M"), now.second // 20
    if key not in _kept:
        _kept.clear()
        _kept[key] = holiday_now(data_dir, now)
    return _kept[key]
