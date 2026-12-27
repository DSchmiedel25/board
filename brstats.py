"""
brstats.py — how BathroomReport did yesterday, for the Pixoo and the sign.

The site publishes its own analytics every night (analytics-data.json, the file
its analytics page reads), so this is one public download, no keys. It turns
that into the few numbers worth a glance on the wall:

    people   visitors on the last whole day, and how that compares with the
             seven days before it
    spark    those eight days, for the little trend line
    clicks   Google clicks and times shown, on Search Console's latest day
             (it runs two or three days behind, so it carries its own date)
    taps     taps in the app that day (Bathroom Now, Directions, ratings...)
    record   the best day in the data so far

build() returns None if the file can't be read or has no days in it, so the
caller keeps the last good numbers rather than putting zeros on the wall.
"""

import datetime as dt


def _people(row):
    """GA4 has called this both ways over the file's life."""
    return int(row.get("activeUsers", row.get("users", 0)) or 0)


def build(doc, today=None):
    if not isinstance(doc, dict):
        return None
    ga = doc.get("ga4") or {}
    daily = ga.get("daily") or {}
    today = (today or dt.date.today()).isoformat()
    days = sorted(k for k in daily if k < today)          # today is never a whole day yet
    if not days:
        return None
    last = days[-1]
    people = _people(daily[last])
    week = [_people(daily[k]) for k in days[-8:-1]]
    avg = sum(week) / len(week) if week else 0
    before = [_people(daily[k]) for k in days[:-1]]
    out = {
        "day": last,
        "people": people,
        "avg": round(avg, 1),
        "pct": round((people - avg) / avg * 100) if avg else None,
        "spark": [_people(daily[k]) for k in days[-8:]],
        "taps": int((ga.get("tapsByDate") or {}).get(last) or 0),
        "record": bool(before) and people > max(before) and people >= 10,
        "best": max([people] + before),
        "generated": doc.get("generated") or "",
    }
    sc = (doc.get("searchConsole") or {}).get("daily") or {}
    sc_days = sorted(sc)
    if sc_days:
        row = sc[sc_days[-1]]
        out.update(sc_day=sc_days[-1], clicks=int(row.get("clicks") or 0),
                   shown=int(row.get("impressions") or 0))
    return out


DEMO = {"day": "2026-12-26", "people": 72, "avg": 61.0, "pct": 18,
        "spark": [30, 78, 54, 58, 59, 56, 72, 72], "taps": 22, "record": False, "best": 78,
        "sc_day": "2026-12-25", "clicks": 45, "shown": 41137}
