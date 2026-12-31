"""
pihole.py — Pi-hole stats for the board.

Same split as dirtcheck.py and nascar.py: this module knows the API, board.py
knows the pixels. If Pi-hole changes its API, this is the only file that moves.

Handles both v6 (session auth, or open when no password is set) and v5 (token),
detected at call time rather than configured. Standard library only — the board
already carries requests, but there is nothing here that needs it.

Returns None on any failure so board.py can fall back to last-known-good, the
same way a failed DirtCheck pull does. Never returns partial or invented data:
a wrong "0% BLOCKED" on the wall is worse than an honest OFFLINE.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TIMEOUT = 6


def _json(url, method="GET", body=None, headers=None, timeout=TIMEOUT):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def clean_domain(d):
    """Strip the noise prefix so the footer shows the part that identifies who
    is phoning home, not fifteen characters of 'analytics.'."""
    if not d:
        return ""
    return re.sub(r"^(www|ssl|api|ads?|track(er)?|analytics|telemetry)\.",
                  "", d.strip().lower())


def client_name(name):
    """'Living-Room-TV.lan' -> 'LIVING-ROOM-TV'. A bare IP keeps its last two
    octets, since the first two are the same for everything on this LAN and
    spending characters on '192.168.' tells you nothing."""
    if not name:
        return "?"
    name = name.strip()
    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", name):
        return ".".join(name.split(".")[2:])
    name = re.sub(r"\.(lan|local|home|localdomain)$", "", name, flags=re.I)
    return name.upper()


# ------------------------------------------------------------------ v6

class _V6:
    def __init__(self, base, password):
        self.base = base
        self.password = password
        self.sid = ""
        self.authed = False

    def auth(self):
        r = _json(f"{self.base}/api/auth", "POST", {"password": self.password})
        sess = r.get("session") or {}
        if not sess.get("valid", False):
            raise RuntimeError("password rejected")
        # No password configured -> valid session, null sid, open API.
        self.sid = sess.get("sid") or ""
        self.authed = True

    def once(self):
        """Whether the password works, signing out again."""
        self.auth()
        if self.sid:
            _json(f"{self.base}/api/auth", "DELETE", headers={"X-FTL-SID": self.sid})
        return True

    def get(self, path):
        if not self.authed:
            self.auth()
        head = {"X-FTL-SID": self.sid} if self.sid else {}
        try:
            return _json(f"{self.base}{path}", headers=head)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                self.authed = False
                self.auth()
                head = {"X-FTL-SID": self.sid} if self.sid else {}
                return _json(f"{self.base}{path}", headers=head)
            raise

    def build(self):
        s = self.get("/api/stats/summary")
        q = s.get("queries", {})
        out = {
            "total": int(q.get("total", 0)),
            "blocked": int(q.get("blocked", 0)),
            "pct": float(q.get("percent_blocked", 0.0)),
            "domains": int(q.get("unique_domains", 0)),
            "forwarded": int(q.get("forwarded", 0)),
            "cached": int(q.get("cached", 0)),
            "clients": int((s.get("clients") or {}).get("active", 0)),
            "gravity": int((s.get("gravity") or {}).get("domains_being_blocked", 0)),
            "enabled": True,
            "top": "",
            "history": [],
        }
        try:
            b = self.get("/api/dns/blocking")
            out["enabled"] = str(b.get("blocking", "enabled")).lower() == "enabled"
        except Exception:
            pass
        try:
            t = self.get("/api/stats/top_domains?blocked=true&count=1")
            doms = t.get("domains") or []
            if doms:
                out["top"] = clean_domain(doms[0].get("domain", ""))
        except Exception:
            pass
        try:
            h = self.get("/api/history")
            out["history"] = [(int(e.get("total", 0)), int(e.get("blocked", 0)))
                              for e in (h.get("history") or [])]
        except Exception:
            pass
        try:
            c = self.get("/api/stats/top_clients?count=6")
            out["top_clients"] = [
                (client_name(e.get("name") or e.get("ip") or ""), int(e.get("count", 0)))
                for e in (c.get("clients") or [])
            ]
        except Exception:
            pass
        return out


# ------------------------------------------------------------------ v5

class _V5:
    def __init__(self, base, token):
        self.base = base
        self.token = token

    def get(self, params):
        return _json(f"{self.base}/admin/api.php?{params}"
                     f"&auth={urllib.parse.quote(self.token)}")

    def build(self):
        s = self.get("summaryRaw")
        out = {
            "total": int(s.get("dns_queries_today", 0)),
            "blocked": int(s.get("ads_blocked_today", 0)),
            "pct": float(s.get("ads_percentage_today", 0.0)),
            "domains": int(s.get("unique_domains", 0)),
            "forwarded": int(s.get("queries_forwarded", 0)),
            "cached": int(s.get("queries_cached", 0)),
            "clients": int(s.get("unique_clients", 0)),
            "gravity": int(s.get("domains_being_blocked", 0)),
            "enabled": str(s.get("status", "enabled")).lower() == "enabled",
            "top": "",
            "history": [],
        }
        try:
            t = self.get("topItems=1")
            ads = t.get("top_ads") or {}
            if ads:
                out["top"] = clean_domain(next(iter(ads)))
        except Exception:
            pass
        try:
            h = self.get("overTimeData10mins")
            dom = h.get("domains_over_time") or {}
            ad = h.get("ads_over_time") or {}
            keys = sorted(dom.keys(), key=lambda k: int(k))
            out["history"] = [(int(dom.get(k, 0)), int(ad.get(k, 0))) for k in keys]
        except Exception:
            pass
        try:
            c = self.get("getQuerySources=6")
            src = c.get("top_sources") or {}
            out["top_clients"] = [(client_name(k.split("|")[0]), int(v))
                                  for k, v in src.items()]
        except Exception:
            pass
        return out


# ------------------------------------------------------------------ public

_KEPT = {}                   # (address, password, token) -> signed-in client


def _client(host, password="", token=""):
    """One client per Pi-hole, kept between reads. Pi-hole v6 allows only a
    handful of sign-ins at a time, so signing in for every read locks us out."""
    base = (host if host.startswith("http") else "http://" + host).rstrip("/")
    key = (base, password, token)
    if key not in _KEPT:
        # v6 answers /api/auth; v5 404s it. Detect rather than make it a setting.
        c = _V6(base, password or "")
        try:
            c.auth()
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            c = _V5(base, token or password or "")
        _KEPT[key] = c
    return _KEPT[key]


def build(host, password="", token=""):
    """Fetch everything the Pi-hole screen needs. None if unreachable.

    `host` may be a bare address ("192.168.1.128") or a full base URL.
    """
    if not host:
        return None
    try:
        out = _client(host, password, token).build()
    except Exception:
        return None

    # A summary with no queries at all is more likely a broken read than a
    # genuinely silent network, so treat it as a miss and keep last-known-good.
    if not out or out.get("total", 0) <= 0 and not out.get("history"):
        return None
    return out


def both(pair, token=""):
    """The same as build(), added up over every Pi-hole that answers.
    `pair` is [(address, password), ...]; blank addresses are skipped."""
    got = [p for p in _each(lambda a: build(a[0], a[1], token), [a for a in pair if a[0]]) if p]
    if len(got) < 2:
        return got[0] if got else None
    out = {k: sum(p.get(k, 0) for p in got) for k in ("total", "blocked", "forwarded", "cached")}
    # A device or a site can turn up at both, so these can't be added.
    out.update({k: max(p.get(k, 0) for p in got) for k in ("domains", "clients", "gravity")})
    out["pct"] = 100.0 * out["blocked"] / out["total"] if out["total"] else 0.0
    out["enabled"] = all(p["enabled"] for p in got)
    out["top"] = max(got, key=lambda p: p["blocked"])["top"]
    longest = max(len(p["history"]) for p in got)
    pad = [[(0, 0)] * (longest - len(p["history"])) + p["history"] for p in got]      # they all end now
    out["history"] = [tuple(map(sum, zip(*slot))) for slot in zip(*pad)]
    seen = {}
    for p in got:
        for name, n in p.get("top_clients") or []:
            seen[name] = seen.get(name, 0) + n
    out["top_clients"] = sorted(seen.items(), key=lambda x: -x[1])[:6]
    return out


def _each(what, over):
    with ThreadPoolExecutor(max(1, len(over))) as pool:
        return list(pool.map(what, over))


def _detail(host, password):
    """Everything the stats page shows about one Pi-hole."""
    me = {"address": host, "ok": False, "why": "Not answering"}
    try:
        c = _client(host, password)
        if not isinstance(c, _V6):
            return {**me, "why": "Too old for this page. Update it with: pihole -up"}
        s = c.get("/api/stats/summary")
        me.update(ok=True, why="", total=int(s["queries"]["total"]), blocked=int(s["queries"]["blocked"]),
                  lists=int((s.get("gravity") or {}).get("domains_being_blocked", 0)),
                  on=str(c.get("/api/dns/blocking").get("blocking")).lower() == "enabled",
                  history=[(int(h["timestamp"]), int(h["total"]), int(h["blocked"])) for h in c.get("/api/history").get("history") or []])
        for name, path, field in (("sites", "top_domains?count=60", "domains"), ("stopped", "top_domains?blocked=true&count=60", "domains"),
                                  ("devices", "top_clients?count=200", "clients")):
            me[name] = c.get("/api/stats/" + path).get(field) or []
    except RuntimeError:
        return {**me, "ok": False, "why": "Its password has changed"}
    except Exception as e:
        print("pihole %s: %r" % (host, e), flush=True)
        return {"address": host, "ok": False, "why": "Not answering"}
    return me


def together(pair, most=8):
    """The last 24 hours at every Pi-hole, as one."""
    parts = _each(lambda a: _detail(*a), [a for a in pair if a[0]])
    good = [p for p in parts if p["ok"]]
    total, blocked = sum(p["total"] for p in good), sum(p["blocked"] for p in good)
    slots, sites, stopped, devices = {}, {}, {}, {}
    for p in good:
        for t, a, b in p.pop("history"):
            was = slots.setdefault(t // 1800 * 1800, [0, 0])
            was[0] += a
            was[1] += b
        for into, key in ((sites, "sites"), (stopped, "stopped")):
            for d in p.pop(key):
                into[d["domain"]] = into.get(d["domain"], 0) + int(d["count"])
        for d in p.pop("devices"):
            was = devices.setdefault(d["ip"], ["", 0])
            was[0] = was[0] or re.sub(r"\.(lan|local|home|localdomain)$", "", d.get("name") or "", flags=re.I)
            was[1] += int(d["count"])

    def top(d):
        return sorted(d.items(), key=lambda x: (-x[1], x[0]))[:most]
    used = {ip: v for ip, v in devices.items() if v[1]}
    names = [v[0] for v in used.values()]
    return {"parts": parts, "total": total, "blocked": blocked, "pct": 100.0 * blocked / total if total else 0.0,
            "devices": len(used), "lists": max((p["lists"] for p in good), default=0),
            "history": [[t, *v] for t, v in sorted(slots.items())], "sites": top(sites), "stopped": top(stopped),
            # Two phones can both be called iPhone, so those keep their address too.
            "busiest": [[(v[0] + (" (%s)" % ip if names.count(v[0]) > 1 else "")) if v[0] else ip, v[1]]
                        for ip, v in sorted(used.items(), key=lambda x: -x[1][1])[:most]]}


# ------------------------------------------------------------------ setup

def setup(hosts, path, ask, say=print):
    """Save each Pi-hole's address in local_config.py, asking for a password only where there is one."""
    put = {}
    for (h_name, p_name), host in zip((("PIHOLE_HOST", "PIHOLE_PASSWORD"), ("PIHOLE2_HOST", "PIHOLE2_PASSWORD")), hosts):
        password = ""
        for _ in range(4):
            try:
                if not _V6("http://" + host, password).once():
                    raise RuntimeError
                break
            except (RuntimeError, urllib.error.HTTPError) as e:
                if getattr(e, "code", 401) not in (400, 401, 403):
                    say("The Pi-hole at %s is too old or too busy. Update it, or wait a minute. Nothing was saved." % host)
                    return False
                if password:
                    say("That password isn't right.")
                password = ask("Password for the Pi-hole at %s (nothing shows as you type): " % host)
            except Exception:
                say("Can't reach a Pi-hole at %s. Nothing was saved." % host)
                return False
        else:
            say("Nothing was saved.")
            return False
        say("%s works." % host)
        put.update({h_name: host, p_name: password})
    try:
        with open(path) as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    for k, v in put.items():
        line = "%s = %r" % (k, v)
        text, n = re.subn(r"(?m)^%s\s*=.*$" % k, lambda m: line, text)
        if not n:
            text = text.rstrip("\n") + ("\n" if text.strip() else "") + line + "\n"
    compile(text, path, "exec")                 # never leave a file the board can't start with
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as f:
        f.write(text)
    os.replace(path + ".new", path)
    say("Saved.")
    return True


if __name__ == "__main__":
    import getpass
    import sys
    if not 2 <= len(sys.argv) <= 3 or not all(re.fullmatch(r"[\w.:-]+", a) for a in sys.argv[1:]):
        sys.exit("Usage: python3 pihole.py MAIN-ADDRESS [SECOND-ADDRESS]")
    sys.exit(0 if setup(sys.argv[1:], os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_config.py"), getpass.getpass) else 1)
