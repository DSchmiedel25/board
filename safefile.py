"""
safefile.py — settings that survive the power going out.

A plain write can come back empty after a power cut. This one waits for the
card to really have it, and keeps the version before in case it doesn't.
"""

import json
import os


def write(path, doc, mode=0o644):
    tmp = path + ".tmp"
    with open(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, mode), "w") as f:
        json.dump(doc, f)
        f.flush()
        os.fsync(f.fileno())
    if _good(path):                       # never keep a broken one as the spare
        try:
            os.link(path, path + ".bak.tmp")
            os.replace(path + ".bak.tmp", path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)


def _good(path):
    try:
        with open(path) as f:
            json.load(f)
        return True
    except (OSError, ValueError):
        return False


def read(path):
    """The file, or the one before it if it's damaged. Raises OSError if there
    isn't one, ValueError if neither can be read."""
    with open(path) as f:
        try:
            return json.load(f)
        except ValueError:
            pass
    try:
        with open(path + ".bak") as f:
            return json.load(f)
    except OSError:
        raise ValueError("damaged, and no spare: " + path) from None
