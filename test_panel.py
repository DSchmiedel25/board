"""Offline checks for the panel's front door and what it asks of the LED sign."""
import datetime as dt
import http.client
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import control
import fetch
import signpage
import ticker
from test_ticker import NOW, live


class Panel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod, name, value in ((signpage, "DATA_DIR", tmp.name), (ticker, "DATA_DIR", tmp.name),
                                 (signpage, "SIGN", os.path.join(tmp.name, "sign.json")),
                                 (ticker, "level_at", lambda conf, now: 50)):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_other_websites_cant_post(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), control.Handler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        here = "127.0.0.1:%d" % srv.server_port

        def post(path="/sign", host=here, **headers):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            try:
                c.request("POST", path, "do=message&text=hi", {
                    "Content-Type": "application/x-www-form-urlencoded", "Host": host, **headers})
                return c.getresponse().status
            finally:
                c.close()
        with patch.object(control.Handler, "log_message", lambda *a: None):
            for origin in ("https://evil.example", "null", "http://127.0.0.1", "http://" + here + ".evil"):
                for path in ("/sign", "/", "/delete", "/wall/delete", "/layout/save", "/homekit/reading"):
                    self.assertEqual(post(path, Origin=origin), 403, (origin, path))
            self.assertEqual(signpage.load()["messages"], [])
            self.assertEqual(post(Origin="http://" + here), 303)          # its own page
            self.assertEqual(post(host="Jellyfin.local:8081",
                                  Origin="http://jellyfin.local:8081"), 303)
            self.assertEqual(post(), 303)                                 # Shortcuts, curl
            self.assertEqual(len(signpage.load()["messages"]), 1)

    def test_show_it_now_says_why_not(self):
        def show(card="now"):
            return signpage.handle({"do": "show", "card": card})

        def timer(left):
            with signpage.changing() as d:
                d["timers"] = [{"id": "a", "name": "", "secs": 600,
                                "ends": dt.datetime.now().timestamp() + left}]
        self.assertEqual(show(), "")
        timer(600)
        self.assertEqual(show(), "")
        timer(30)
        self.assertIn("last minute", show())
        timer(-5)
        self.assertIn("Dismiss", show())
        self.assertEqual(show("clock"), "")                               # which dismisses it
        self.assertEqual(show(), "")
        with patch.object(ticker, "level_at", return_value=0):
            self.assertIn("0%", show())

    def test_revised_alerts_still_count(self):
        def feature(event, kind):
            return {"properties": {"event": event, "messageType": kind, "severity": "Moderate",
                                   "ends": (NOW + dt.timedelta(hours=9)).isoformat()}}

        class Reply:
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: {"features": [
                feature("Flood Watch", "Update"), feature("Wind Advisory", "Alert"),
                feature("Heat Advisory", "Cancel")]})
        with patch.object(fetch.requests, "get", return_value=Reply) as get:
            got = fetch.alerts()
        self.assertNotIn("message_type", get.call_args[0][0])
        self.assertEqual({a["event"] for a in got}, {"Flood Watch", "Wind Advisory"})
        doc = {"ts": NOW.timestamp(), "alerts": got}
        self.assertEqual(ticker.warning_parts(doc, NOW)[0][1].strip(), "WIND ADVISORY")
        self.assertEqual([c[0] for c in ticker.watch_cards(doc, NOW)], ["watch 1"])

    def test_a_missed_poll_doesnt_end_the_race(self):
        now, clock = NOW.replace(hour=14), [1000.]
        sign = {"settings": {"cards": {"race": True, "stocks": False, "playing": False}}}
        good = live(time_of_day_os=now.isoformat())
        feed = {}
        with patch.object(ticker, "_file", lambda n: sign if n == "sign.json" else None), \
                patch.object(ticker, "_web", lambda url, what: feed["now"] if "live" in what else None), \
                patch.object(ticker.time, "monotonic", lambda: clock[0]):
            s, seen = ticker.Sources(), []
            for t in range(0, 300, 10):
                feed["now"] = good if t < 20 or 40 <= t < 60 else None
                seen.append(bool(s.look(now + dt.timedelta(seconds=t)).race))
                clock[0] += 10
        self.assertTrue(all(seen[:17]))                                   # rides out a gap
        self.assertFalse(any(seen[20:]))                                  # but not forever


if __name__ == "__main__":
    unittest.main()
