"""
feeds.py — which news feeds the board reads, as picked on the LED sign's page.

Until something is added or removed there, it's NEWS_FEEDS from config.py.
After that it's feeds.json. The wall and the sign share the list.
"""

import fcntl
import html
import json
import os
import re
import threading
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit

import safefile
from config import DATA_DIR, NEWS_FEEDS

MOST, MAX_NAME, MAX_BYTES = 15, 12, 4_000_000


def _path(name):
    return os.path.join(DATA_DIR, name)


def load():
    """[(name, link)]"""
    try:
        return [(str(n), str(u)) for n, u in safefile.read(_path("feeds.json"))]
    except (OSError, ValueError, TypeError):
        return list(NEWS_FEEDS)


def write(name, doc):
    with open(_path(name + ".tmp"), "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    os.replace(_path(name + ".tmp"), _path(name))


@contextmanager
def lock():
    """Held only while writing: the page and cron both change these files."""
    fd = os.open(_path("feeds.lock"), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def failing():
    """Names that didn't load last time."""
    try:
        with open(_path("news.json")) as f:
            return set(json.load(f).get("failed") or [])
    except (OSError, ValueError, AttributeError):
        return set()


# ---------------------------------------------------------------- adding

def _get(link):
    """(final link, bytes). Raises ValueError with something to tell the owner."""
    import fetch
    import requests
    try:
        with requests.get(link, timeout=12, headers=fetch.UA, stream=True) as r:
            if r.status_code != 200:
                raise ValueError("That site answered with error %d." % r.status_code)
            blob = b""
            for part in r.iter_content(65536):
                blob += part
                if len(blob) > MAX_BYTES:
                    raise ValueError("That page is too big to be a news feed.")
            return r.url, blob
    except requests.RequestException:
        raise ValueError("Couldn't reach that link. Check it and try again.") from None


def _listed_in(page, base):
    """The feed a web page points to, if it has one."""
    for tag in re.findall(r"<link\b[^>]*>", page.decode("utf-8", "replace"), re.I):
        if re.search(r"application/(rss|atom)\+xml", tag, re.I):
            m = re.search(r"href\s*=\s*[\"']([^\"']+)", tag, re.I)
            if m:
                return urljoin(base, html.unescape(m.group(1)))
    return None


def _named(blob, link):
    """A short name from the feed's own title, or from its address."""
    import fetch
    import signpage
    title = ""
    for el in fetch.ET.fromstring(blob).iter():
        if fetch.tag(el) == "title":
            title = signpage.tidy(fetch.text(el), 200)
            break
    out = ""
    for word in re.split(r"[^A-Z0-9&'.]+", title):
        if len((out + " " + word).strip()) > MAX_NAME:
            break
        out = (out + " " + word).strip()
    out = out.strip(" &'.")
    host = re.sub(r"^(www|feeds?|rss)\.", "", urlsplit(link).hostname or "")
    return out or host.split(".")[0].upper()[:MAX_NAME]


def add(link, name=""):
    """Returns what went wrong, or ""."""
    import fetch
    import signpage
    link = re.sub(r"^feed:(//)?", "", link.strip())
    if "://" not in link:
        link = "https://" + link
    if urlsplit(link).scheme not in ("http", "https") or not urlsplit(link).hostname:
        return "Paste a link that starts with http."
    try:
        link, blob = _get(link)
        try:
            fetch.parse(blob, "")
        except ValueError:
            found = _listed_in(blob, link)
            if not found or urlsplit(found).scheme not in ("http", "https"):
                return "That isn't a news feed, and the page doesn't point to one."
            link, blob = _get(found)
            fetch.parse(blob, "")
    except ValueError as e:
        why = str(e)
        return why if why.endswith(".") else "That feed has no stories the board can read."
    name = signpage.tidy(name, MAX_NAME) or _named(blob, link)
    with lock():
        lst = load()
        if link in [u for _, u in lst]:
            return "You already have that one."
        if name in [n for n, _ in lst]:
            return "%s is taken. Give this one a different name." % name
        if len(lst) >= MOST:
            return "That's %d feeds already. Remove one first." % MOST
        safefile.write(_path("feeds.json"), lst + [(name, link)])
    threading.Thread(target=fetch.headlines, daemon=True).start()     # its stories, soon
    return ""


def remove(name):
    """Its headlines go now, not at the next fetch."""
    with lock():
        safefile.write(_path("feeds.json"), [f for f in load() if f[0] != name])
        try:
            with open(_path("news.json")) as f:
                doc = json.load(f)
        except (OSError, ValueError):
            return ""
        doc["items"] = [i for i in doc.get("items") or [] if i.get("source") != name]
        for key in ("sources", "failed"):
            doc[key] = [n for n in doc.get(key) or [] if n != name]
        write("news.json", doc)
    return ""
