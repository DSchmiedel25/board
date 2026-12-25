"""
shownow.py — one thing for the Pixoo to show right away, picked by hand.

The settings page writes it, and board.py puts it up within a second or so, once.
It's a file of its own so it can't get mixed up with the settings.
"""

import os
import time

import safefile

FILE = "pixoonow.json"
LATE = 60                             # seconds. Not something from before a restart
LEAST = 30                            # it stays up at least this long
_read = [None, None]                  # (path, what it looked like on disk), what it said


def ask(data_dir, screen, pic="", file=""):
    """pic is a finished picture, for an example or the sign's own words. file is a photo."""
    safefile.write(os.path.join(data_dir, FILE), {"screen": screen, "pic": pic, "file": file, "at": time.time()})


def latest(data_dir, now):
    """What's been asked for lately, or None. Cheap enough to ask twelve times a second."""
    path = os.path.join(data_dir, FILE)
    try:
        st = os.stat(path)
        key = path, st.st_mtime_ns, st.st_ino
        if key != _read[0]:
            _read[:] = key, safefile.read(path)
        doc = _read[1]
        return doc if doc["screen"] and 0 <= now - doc["at"] < LATE else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
