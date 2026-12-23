"""
signstocks.py — the day's biggest stock movers, for the LED sign.

From Financial Modeling Prep, whose free plan covers this. Put the key in
local_config.py as STOCKS_KEY; without one there is no stock card.

The raw lists are mostly tiny companies nobody has heard of, so each candidate's
size is looked up once a day and anything under MIN_SIZE is skipped.
"""

import datetime as dt
import sys
import time

BASE = "https://financialmodelingprep.com/stable/"
MIN_PRICE, MIN_SIZE = 5, 2_000_000_000
EACH, LOOKUPS_A_DAY = 4, 120
EVERY, RETRY, OLD = 1800, 900, 4 * 86400


def _get(path, key, **query):
    import requests
    # The key goes in a header so it can't end up in a log with the address.
    r = requests.get(BASE + path, params=query, headers={"apikey": key}, timeout=10)
    if r.status_code != 200:
        raise OSError("%s answered %d" % (path, r.status_code))
    return r.json()


def eastern(now):
    from zoneinfo import ZoneInfo
    return now.astimezone(ZoneInfo("America/New_York"))


def market_open(now):
    t = eastern(now)
    return t.weekday() < 5 and dt.time(9, 40) <= t.time() <= dt.time(16, 20)


class Movers:
    def __init__(self, key, saved=None):
        self.key, self.data = key, saved
        self.sizes, self.day, self.used = {}, None, 0
        self.tried, self.new = None, False

    def size(self, symbol):
        if symbol not in self.sizes and self.used < LOOKUPS_A_DAY:
            self.used += 1
            got = _get("profile", self.key, symbol=symbol)
            row = got[0] if isinstance(got, list) and got else {}
            self.sizes[symbol] = row.get("marketCap") or row.get("mktCap") or 0
        return self.sizes.get(symbol, 0)

    def pick(self, rows):
        out = []
        for r in rows if isinstance(rows, list) else []:
            symbol, price = str(r.get("symbol") or ""), r.get("price") or 0
            pct = r.get("changesPercentage", r.get("changePercentage"))
            pct = float(str(pct).strip("%()+ ")) if pct is not None else None
            if not symbol.isalpha() or price < MIN_PRICE or pct is None:
                continue
            if self.size(symbol) >= MIN_SIZE:
                out.append([symbol, round(pct, 1)])
            if len(out) == EACH:
                break
        return out

    def changed(self):
        """True once after each time there's something new to save."""
        was, self.new = self.new, False
        return was

    def due(self, now):
        """Whether it's time to ask again."""
        if not self.key:
            return False
        clock = time.monotonic()
        wait = EVERY if self.data else RETRY
        if self.tried is not None and (clock - self.tried < wait
                                       or (self.data and not market_open(now))):
            return False
        if self.tried is None and self.data and not market_open(now) \
                and now.timestamp() - self.data["at"] < 12 * 3600:
            return False                      # restarted overnight; keep it
        return True

    def refresh(self, now):
        """True if there is something new to save."""
        if not self.due(now):
            return False
        self.tried = time.monotonic()
        if self.day != now.date():
            self.sizes, self.day, self.used = {}, now.date(), 0
        try:
            up = self.pick(_get("biggest-gainers", self.key))
            down = self.pick(_get("biggest-losers", self.key))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            print("stocks: %s" % e, file=sys.stderr)
            return False
        if up or down:
            self.data = {"at": now.timestamp(), "up": up, "down": down}
            self.new = True
            return True
        return False


def parts(data, now, gap="    ", colors=("white", "green", "red")):
    if not data or now.timestamp() - data["at"] > OLD:
        return []
    out = [(colors[0], "MOVERS" + gap)]
    for color, key in ((colors[1], "up"), (colors[2], "down")):
        out += [(color, "%s %+.1f%%%s" % (s, p, gap)) for s, p in data.get(key) or []]
    return out if len(out) > 1 else []
