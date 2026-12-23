"""
agenda.py — what's next on the owner's calendars, for the LED sign and the Pixoo.

A calendar's private link opens everything on it, so the links and what they
hold stay beside the code, never in the data folder the web server shares.
Links come from the control page, plus ICS_URL if local_config.py has one.
"""

import datetime as dt
import fcntl
import os
import re
import sys
from contextlib import contextmanager
from urllib.parse import urlsplit

import safefile
from config import CALENDAR_SKIP, ICS_URL

HERE = os.path.dirname(os.path.abspath(__file__))
LINKS = os.path.join(HERE, "calendars.json")
EVENTS = os.path.join(HERE, "agenda.json")
MOST, MAX_NAME, MAX_BYTES, DAYS, KEEP = 8, 20, 10_000_000, 7, 200
OLD = 36 * 3600                       # a calendar this out of date isn't shown


def saved():
    """[(name, link)] from the control page."""
    try:
        return [(str(n), str(u)) for n, u in safefile.read(LINKS)]
    except (OSError, ValueError, TypeError):
        return []


def links():
    return saved() + ([("Calendar", ICS_URL)] if ICS_URL else [])


@contextmanager
def _changing():
    fd = os.open(LINKS + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        lst = saved()
        yield lst
        safefile.write(LINKS, lst, 0o600)
    finally:
        os.close(fd)


def _get(link):
    """The calendar behind a link. Raises ValueError with why not."""
    import requests
    try:
        import icalendar
        import recurring_ical_events                     # noqa: F401
    except ImportError:
        raise ValueError("The Pi is missing its calendar reader. Run setup.sh again.") from None
    try:
        with requests.get(link, timeout=20, stream=True) as r:
            if r.status_code != 200:
                raise ValueError("That link answered with error %d." % r.status_code)
            blob = b""
            for part in r.iter_content(65536):
                blob += part
                if len(blob) > MAX_BYTES:
                    raise ValueError("That calendar is too big.")
    except requests.RequestException:
        raise ValueError("Couldn't reach that link. Check it and try again.") from None
    if b"BEGIN:VCALENDAR" not in blob[:2000]:
        raise ValueError("That isn't a calendar link. It should end in .ics.")
    try:
        return icalendar.Calendar.from_ical(blob)
    except ValueError:
        raise ValueError("The Pi can't read that calendar.") from None


def add(link, name=""):
    """Returns what went wrong, or ""."""
    link = re.sub(r"^webcals?://", "https://", link.strip(), flags=re.I)
    if urlsplit(link).scheme not in ("http", "https") or not urlsplit(link).hostname:
        return "Paste a calendar link that starts with https or webcal."
    try:
        cal = _get(link)
    except ValueError as e:
        return str(e)
    name = " ".join((name or str(cal.get("X-WR-CALNAME", "")) or "Calendar").split())[:MAX_NAME]
    with _changing() as lst:
        if link in [u for _, u in lst]:
            return "You already have that one."
        if name in [n for n, _ in lst]:
            return "%s is taken. Give this one a different name." % name
        if len(lst) >= MOST:
            return "That's %d calendars already. Remove one first." % MOST
        lst.append((name, link))
    refresh()
    return ""


def remove(name):
    with _changing() as lst:
        lst[:] = [c for c in lst if c[0] != name]
    doc = _doc()
    doc["events"] = [e for e in doc.get("events") or [] if e.get("cal") != name]
    safefile.write(EVENTS, doc, 0o600)
    return ""


def _expand(cal, name, now):
    import recurring_ical_events
    begin = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for e in recurring_ical_events.of(cal).between(begin, begin + dt.timedelta(days=DAYS + 1)):
        title = " ".join(str(e.get("SUMMARY", "")).split())
        if (not title or str(e.get("STATUS", "")).upper() == "CANCELLED"
                or any(w in title.lower() for w in CALENDAR_SKIP)):
            continue
        start = e["DTSTART"].dt
        end = e["DTEND"].dt if e.get("DTEND") else start
        day = not isinstance(start, dt.datetime)
        if day:                               # the last day, not the one after it
            end = max(start, end - dt.timedelta(days=1)) if not isinstance(end, dt.datetime) else start
        else:
            start = start.astimezone(now.tzinfo) if start.tzinfo else start.replace(tzinfo=now.tzinfo)
        out.append({"title": title[:80], "start": start.isoformat(), "end": end.isoformat(),
                    "day": day, "cal": name})
    return out


def refresh(now=None):
    """Read every calendar. One that fails keeps what it had."""
    now, old = now or dt.datetime.now().astimezone(), _doc()
    events, failed = [], []
    for name, link in links():
        try:
            events += _expand(_get(link), name, now)
        except Exception as e:                # someone else's file: anything goes
            print("calendar %s: %s" % (name, type(e).__name__), file=sys.stderr)
            failed.append(name)
            events += [x for x in old.get("events") or [] if x.get("cal") == name
                       ] if now.timestamp() - (old.get("at") or 0) < OLD else []
    events.sort(key=lambda e: (e["start"], e["title"]))
    safefile.write(EVENTS, {"at": now.timestamp(), "failed": failed, "events": events[:KEEP]}, 0o600)


def _doc():
    try:
        doc = safefile.read(EVENTS)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def failing():
    return set(_doc().get("failed") or [])


def events(now):
    """[(when, title, all day)] still to come, soonest first. An all-day one
    counts from the morning of today, for as long as it lasts."""
    doc, out, today = _doc(), [], now.date()
    if now.timestamp() - (doc.get("at") or 0) > OLD:
        return []
    for e in doc.get("events") or []:
        try:
            if e["day"]:
                first, last = dt.date.fromisoformat(e["start"]), dt.date.fromisoformat(e["end"])
                if last < today:
                    continue
                at = dt.datetime.combine(max(first, today), dt.time(), now.tzinfo)
            else:
                at = dt.datetime.fromisoformat(e["start"]).astimezone(now.tzinfo)
                if at <= now:
                    continue
            out.append((at, str(e["title"]), bool(e["day"])))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda x: (x[0].date(), not x[2], x[0]))


def next_up(lst, now):
    """The one worth a card: what's left of today, or tomorrow's first thing
    within a day. Something with a time beats something that's all day."""
    today = [e for e in lst if e[0].date() == now.date()]
    timed = [e for e in lst if not e[2] and e[0] - now < dt.timedelta(days=1)]
    return next(iter([e for e in today if not e[2]] or today or timed), None)


if __name__ == "__main__":
    refresh()
    for at, title, day in events(dt.datetime.now().astimezone()):
        print(at.strftime("%a %b %-d"), "all day" if day else at.strftime("%-I:%M %p"), title)
