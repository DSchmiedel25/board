"""Two Pi-holes read as one, against pretend ones that answer like the real API."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import control
import pihole
import piholepage

T = 1798700400


class Fake(ThreadingHTTPServer):
    def __init__(self, password="", total=100, blocked=20, lists=500, on=True, devices=(), sites=(), stopped=(), start=0):
        self.password, self.sids, self.signins = password, set(), 0
        self.answers = {"/api/stats/summary": {"queries": {"total": total, "blocked": blocked, "percent_blocked": 20.0, "unique_domains": 9, "forwarded": 5, "cached": 6},
                                               "clients": {"active": len(devices)}, "gravity": {"domains_being_blocked": lists}},
                        "/api/dns/blocking": {"blocking": "enabled" if on else "disabled"},
                        "/api/history": {"history": [{"timestamp": T + 600 * i, "total": 10, "blocked": 2} for i in range(start, 6)]},
                        "/api/stats/top_clients": {"clients": [{"ip": i, "name": n, "count": c} for i, n, c in devices]}}
        self.sites, self.stopped = ([{"domain": d, "count": c} for d, c in x] for x in (sites, stopped))
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.at = "127.0.0.1:%d" % self.server_port

    def stop(self):
        self.shutdown()
        self.server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def say(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        s = self.server
        given = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["password"]
        if not s.password:
            return self.say(200, {"session": {"valid": True, "sid": None}})
        if given != s.password:
            return self.say(401, {"session": {"valid": False, "sid": None}})
        if len(s.sids) >= 3:
            return self.say(429, {})                 # the real one runs out of seats too
        s.signins += 1
        s.sids.add("s%d" % s.signins)
        self.say(200, {"session": {"valid": True, "sid": "s%d" % s.signins}})

    def do_DELETE(self):
        self.server.sids.discard(self.headers.get("X-FTL-SID"))
        self.say(204)

    def do_GET(self):
        s, path = self.server, self.path.split("?")[0]
        if s.password and self.headers.get("X-FTL-SID") not in s.sids:
            return self.say(401, {})
        if path == "/api/stats/top_domains":
            return self.say(200, {"domains": s.stopped if "blocked=true" in self.path else s.sites})
        self.say(200, s.answers[path])


class Both(unittest.TestCase):
    def setUp(self):
        pihole._KEPT.clear()
        self.a = Fake(total=300, blocked=30, devices=[("10.0.0.2", "iPhone.lan", 100), ("10.0.0.3", "TV.lan", 50), ("10.0.0.9", "Idle", 0)],
                      sites=[("apple.com", 9), ("a.com", 3)], stopped=[("ads.com", 7)])
        self.b = Fake("pw", total=100, blocked=50, lists=490, devices=[("10.0.0.2", "", 60), ("10.0.0.4", "iPhone.lan", 5)],
                      sites=[("a.com", 8)], stopped=[("ads.com", 1), ("t.com", 2)], start=3)
        for s in (self.a, self.b):
            self.addCleanup(s.stop)
        self.pair = [(self.a.at, ""), (self.b.at, "pw")]

    def test_the_page_adds_them_up(self):
        d = pihole.together(self.pair)
        self.assertEqual((d["total"], d["blocked"], d["pct"], d["devices"], d["lists"]), (400, 80, 20.0, 3, 500))
        self.assertEqual(d["sites"], [("a.com", 11), ("apple.com", 9)])
        self.assertEqual(d["stopped"], [("ads.com", 8), ("t.com", 2)])
        self.assertEqual(d["busiest"], [["iPhone (10.0.0.2)", 160], ["TV", 50], ["iPhone (10.0.0.4)", 5]])
        self.assertEqual(d["history"], [[T, 30, 6], [T + 1800, 60, 12]])       # the same half hours, lined up
        self.assertNotIn("pw", json.dumps(d))

    def test_it_signs_in_once_and_again_only_when_signed_out(self):
        for _ in range(10):
            pihole.together(self.pair)
            pihole.both(self.pair)
        self.assertEqual(self.b.signins, 1)
        self.b.sids.clear()
        self.assertTrue(all(p["ok"] for p in pihole.together(self.pair)["parts"]))
        self.assertEqual(self.b.signins, 2)

    def test_one_down_or_locked_leaves_the_other(self):
        d = pihole.together([(self.a.at, ""), ("127.0.0.1:9", "")])
        self.assertEqual((d["total"], [p["ok"] for p in d["parts"]]), (300, [True, False]))
        d = pihole.together([(self.a.at, ""), (self.b.at, "old")])
        self.assertEqual(d["total"], 300)
        self.assertFalse(d["parts"][1]["ok"])
        self.assertEqual(pihole.together([("", ""), ("", "")])["parts"], [])

    def test_the_board_gets_one_set_of_numbers(self):
        d = pihole.both(self.pair)
        self.assertEqual((d["total"], d["blocked"], d["pct"], d["enabled"], d["gravity"]), (400, 80, 20.0, True, 500))
        self.assertEqual(d["history"], [(10, 2)] * 3 + [(20, 4)] * 3)
        self.assertEqual(pihole.both([(self.a.at, ""), ("", "")]), pihole.build(self.a.at))
        self.assertIsNone(pihole.both([("127.0.0.1:9", ""), ("", "")]))
        self.b.answers["/api/dns/blocking"] = {"blocking": "disabled"}
        self.assertFalse(pihole.both(self.pair)["enabled"])

    def test_setup_asks_only_where_needed_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "local_config.py")
            with open(path, "w") as f:
                f.write('PIXOO_IP = "10.0.0.7"\nPIHOLE_HOST = "192.168.1.202"\nPIHOLE_PASSWORD = ""\n')
            os.chmod(path, 0o640)
            asked, said = [], []
            answers = iter(["wrong", "pw"])
            self.assertTrue(pihole.setup([self.a.at, self.b.at], path, lambda q: asked.append(q) or next(answers), said.append))
            self.assertEqual(len(asked), 2)
            self.assertNotIn(self.a.at, " ".join(asked))
            got = {}
            with open(path) as f:
                exec(f.read(), got)
            self.assertEqual([got[k] for k in ("PIXOO_IP", "PIHOLE_HOST", "PIHOLE_PASSWORD", "PIHOLE2_HOST", "PIHOLE2_PASSWORD")],
                             ["10.0.0.7", self.a.at, "", self.b.at, "pw"])
            self.assertEqual((os.stat(path).st_mode & 0o777, self.b.sids), (0o640, set()))
            with open(path) as f:
                before = f.read()
            self.assertFalse(pihole.setup(["127.0.0.1:9"], path, lambda q: "", said.append))
            self.assertFalse(pihole.setup([self.b.at], path, lambda q: "no", said.append))
            with open(path) as f:
                self.assertEqual(f.read(), before)

    def test_the_panel_serves_it(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), control.Handler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_port
        import urllib.request
        with patch.object(control.Handler, "log_message", lambda *a: None), patch.object(piholepage, "_last", [0.0, ""]), \
                patch.multiple(piholepage, PIHOLE_HOST=self.a.at, PIHOLE_PASSWORD="", PIHOLE2_HOST=self.b.at, PIHOLE2_PASSWORD="pw"):
            self.assertIn(b"<h1>Pi-hole</h1>", urllib.request.urlopen(base + "/pihole").read())
            pic = urllib.request.urlopen(base + "/pihole/icon.png")
            self.assertEqual((pic.headers["Content-Type"], pic.read(4)), ("image/png", b"\x89PNG"))
            d = json.load(urllib.request.urlopen(base + "/pihole/stats"))
        self.assertEqual([(p["name"], p["ok"]) for p in d["parts"]], [("Main", True), ("Second", True)])


if __name__ == "__main__":
    unittest.main()
