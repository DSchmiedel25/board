"""Offline checks for the panel's front door and what it asks of the LED sign."""
import datetime as dt
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import control
import guest
import safefile
import board
import feeds
import fetch
import signpage
import ticker
from test_ticker import NOW, live


class Panel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod, name, value in ((signpage, "DATA_DIR", tmp.name), (ticker, "DATA_DIR", tmp.name),
                                 (feeds, "DATA_DIR", tmp.name),
                                 (fetch, "DEST", os.path.join(tmp.name, "news.json")),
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

    def test_news_feeds(self):
        def rss(name, *titles):
            return ("<rss><channel><title>%s</title>%s</channel></rss>" % (name, "".join(
                "<item><title>%s</title><link>https://x.example/%s</link></item>" % (t, t[:5])
                for t in titles))).encode()
        web = {"https://news.example/feed": rss("Times &amp; Union - Local News", "First story"),
               "https://site.example": b'<html><LINK rel=alternate type="application/rss+xml" '
                                       b'href="/rss?a=1&amp;b=2"></html>',
               "https://site.example/rss?a=1&b=2": rss("", "Second story"),
               "https://plain.example": b"<html><p>Hi</html>",
               "https://empty.example": rss("Empty"),
               "https://big.example": b"x" * (feeds.MAX_BYTES + 1)}

        class Reply:
            def __init__(self, link):
                self.url, self.content = link, web.get(link, b"")
                self.status_code = 200 if link in web else 404
            __enter__ = lambda self: self
            __exit__ = lambda self, *a: None

            def iter_content(self, n):
                return iter([self.content])

            def raise_for_status(self):
                if self.status_code != 200:
                    raise fetch.requests.HTTPError("404")

        class Now:                                   # do it here, not in the background
            def __init__(self, target, daemon):
                self.start = target

        def do(what, **form):
            return signpage.handle({"do": what, **form})
        with patch.object(fetch.requests, "get", lambda link, **kw: Reply(link)), \
                patch.object(feeds.threading, "Thread", Now), \
                patch.object(feeds, "NEWS_FEEDS", [("OLD", "https://old.example/feed")]):
            self.assertEqual(feeds.load(), [("OLD", "https://old.example/feed")])
            self.assertEqual(do("feed", link=" news.example/feed "), "")
            self.assertEqual(do("feed", link="https://site.example", name="mine"), "")
            self.assertEqual([n for n, _ in feeds.load()], ["OLD", "TIMES", "MINE"])
            self.assertEqual(feeds.failing(), {"OLD"})
            self.assertIn("Not loading", signpage.page())
            for link, why in (("news.example/feed", "already"), ("https://plain.example", "isn't a news"),
                              ("https://empty.example", "isn't a news"), ("https://gone.example", "404"),
                              ("https://big.example", "too big"), ("file:///etc/passwd", "http"),
                              ("javascript:alert(1)", ""), ("", "http")):
                self.assertIn(why, do("feed", link=link) or "accepted!", link)
            self.assertEqual(do("unfeed", name="MINE"), "")

            def shown():
                with open(fetch.DEST) as f:
                    return [i["title"] for i in json.load(f)["items"]]
            self.assertEqual(shown(), ["First story"])                     # gone right away
            self.assertIn("taken", do("feed", link="https://site.example", name="old"))
            for name in ("OLD", "TIMES"):
                do("unfeed", name=name)
            self.assertEqual((feeds.load(), shown()), ([], []))            # stays empty
            self.assertTrue(fetch.headlines())
            self.assertIn("No feeds yet", signpage.page())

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
        self.assertEqual([c[0] for c in ticker.watch_cards(doc, NOW)], ["watch 1", "watch 2"])

    def test_a_statement_says_what_its_about(self):
        about = lambda headline=None, text="": fetch.about(
            {"parameters": {"NWSheadline": [headline]} if headline else {}, "description": text})
        for got, want in (
                (about("SLICK SPOTS DEVELOPING INTO CHRISTMAS MORNING"), "SLICK SPOTS DEVELOPING INTO CHRISTMAS MORNING"),
                (about("...BLACK ICE THIS MORNING..."), "BLACK ICE THIS MORNING"),
                (about("A strong thunderstorm will impact portions of southern Saratoga and\nnorthern Albany Counties "
                       "through 530 PM EDT"), "A strong thunderstorm NEARBY through 5:30 PM"),
                (about("SNOW UNTIL 1000 AM EST"), "SNOW UNTIL 10 AM"),
                (about(None, "...PATCHY DENSE FOG...\n\nFog will lower visibility."), "PATCHY DENSE FOG"),
                (about(None, "Snow will change to rain by 9 a.m. today. Then it ends."), "Snow will change to rain by 9 a.m. today"),
                (about(None, ""), ""), (fetch.about({"parameters": None, "description": None}), "")):
            self.assertEqual(got, want)
        self.assertLessEqual(len(about("ICY ROADS " * 40)), fetch.ABOUT_LONG)

        doc = lambda *said: {"ts": NOW.timestamp(), "alerts": [
            {"event": "Special Weather Statement", "about": s, "ends": (NOW + dt.timedelta(minutes=90)).isoformat()} for s in said]}
        end = "UNTIL " + ticker._hour(NOW + dt.timedelta(minutes=90), NOW)[0]
        long, short = "Slick spots developing into Christmas morning", "Dense fog"
        cards = ticker.watch_cards(doc(long, short), NOW)                   # two of them are two cards
        self.assertEqual([c[1][0][1].strip() for c in cards], [(s.upper() + " " + end) for s in (long, short)])
        self.assertFalse(hasattr(cards[0][1], "columns"))                   # scrolls, being too long
        self.assertLessEqual(len(cards[1][1].columns), 96)
        self.assertEqual(ticker.halves({}, None, doc(long), NOW)["watch 1"], None)      # so it gets the whole sign
        self.assertEqual(ticker.warning_parts(doc(long, "Tornado nearby"), NOW), [])    # not cause to interrupt
        said = "SNOW " + end
        self.assertEqual(ticker.watch_cards(doc(said), NOW)[0][1][0][1].strip(), said)  # not told twice
        # Nothing to go by, or saved before there was: the name, as ever.
        for old in ({"about": ""}, {}):
            d = doc("")
            d["alerts"][0].pop("about")
            d["alerts"][0].update(old)
            self.assertIn("STATEMENT", ticker.watch_cards(d, NOW)[0][1][0][1])

        # The Pixoo is told the same, and it fits.
        n = ticker.Now([], [], None, {}, ticker.settings(None), None, cards)
        told = ticker.companion(("card", "watch 1+watch 2", 1.0), n, NOW.timestamp())["words"]["watch"]
        self.assertEqual(told, [{"about": s.upper(), "when": end} for s in (long, short)])
        for t in told + [{"about": "ICY ROADS " * 12, "when": ""}, {"about": "FOG"}]:
            img = board.alert_picture([t])
            for page in img[0] if isinstance(img, tuple) else [img]:
                self.assertEqual(page.size, (64, 64))
        self.assertNotIsInstance(board.alert_picture(told[:1]), tuple)      # all on one page

    def test_checks_for_alerts_when_cron_doesnt(self):
        runs, clock, now = [], [1000.], NOW
        alerts = {"ts": 0, "alerts": []}

        class Now:
            def __init__(self, target, daemon):
                self.start = lambda: runs.append(target)
        sign = {"settings": {"cards": {"race": False, "stocks": False, "playing": False}}}
        with patch.object(ticker, "_file", lambda n: {"sign.json": sign, "alerts.json": alerts}.get(n)), \
                patch.object(ticker, "_web", lambda *a: None), \
                patch.object(ticker.threading, "Thread", Now), \
                patch.object(ticker.time, "monotonic", lambda: clock[0]):
            s = ticker.Sources()
            for ago, passed, want in ((0, 0, 0), (900, 10, 0), (1300, 10, 1), (1310, 10, 1),
                                      (2000, 700, 2)):
                alerts["ts"], clock[0] = now.timestamp() - ago, clock[0] + passed
                s.look(now)
                self.assertEqual(len(runs), want, ago)
        self.assertIs(runs[0], ticker._fetch)
        with patch.object(fetch, "write_alerts", side_effect=OSError("x")):
            ticker._fetch()                                               # never raises

    def test_settings_survive_a_power_cut(self):
        with signpage.changing() as d:
            d["countdowns"] = [{"name": "ONE", "date": "2030-01-01"}]
        with signpage.changing() as d:
            d["off"] = True
        for damage in (b"", b'{"countdo', b"\0" * 400):
            with open(signpage.SIGN, "wb") as f:                          # what one leaves
                f.write(damage)
            self.assertEqual([c["name"] for c in signpage.load()["countdowns"]], ["ONE"])
            self.assertEqual(ticker._file("sign.json")["countdowns"][0]["name"], "ONE")
        with signpage.changing() as d:                                    # saving over the wreck
            d["off"] = False
        self.assertEqual(signpage.load()["countdowns"][0]["name"], "ONE")
        with open(signpage.SIGN, "w"):
            pass
        self.assertEqual(signpage.load()["countdowns"][0]["name"], "ONE")
        path = os.path.join(os.path.dirname(signpage.SIGN), "g.json")
        for n in range(3):
            safefile.write(path, [n], 0o600)
        for p in (path, path + ".bak"):                                   # links stay private
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        with self.assertRaises(OSError):
            safefile.read(path + ".none")

    def test_waits_for_the_time_after_a_power_cut(self):
        d = os.path.dirname(signpage.SIGN)
        slept, shown = [], []

        def sleep(s):
            slept.append(s)
            if len(slept) == 3:
                open(os.path.join(d, "synchronized"), "w").close()
        with patch.object(ticker.time, "sleep", sleep), \
                patch.object(ticker.signlink, "show", lambda a, parts, **k: shown.append(parts)):
            ticker.wait_for_time(d + "/none")                             # another kind of clock
            self.assertEqual((slept, shown), ([], []))
            ticker.wait_for_time(d)
            self.assertEqual((len(slept), len(shown)), (3, 1))
            ticker.wait_for_time(d)                                       # already knows it
            self.assertEqual((len(slept), len(shown)), (3, 1))
            os.remove(os.path.join(d, "synchronized"))
            slept.extend([0] * 5)
            ticker.wait_for_time(d, longest=20)                           # no internet: go on
            self.assertEqual(len(slept), 18)

    def test_a_crowd_at_the_guest_page_is_turned_away(self):
        srv = guest.Server(("127.0.0.1", 0), guest.Handler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        import socket
        import time
        held = [socket.create_connection(srv.server_address) for _ in range(guest.MOST_AT_ONCE)]
        time.sleep(.3)
        extra = socket.create_connection(srv.server_address, timeout=3)
        self.assertEqual(extra.recv(10), b"")                             # hung up on
        for s in held + [extra]:
            s.close()
        time.sleep(.3)
        c = http.client.HTTPConnection(*srv.server_address, timeout=3)
        c.request("GET", "/x")
        self.assertEqual(c.getresponse().status, 404)                     # and back to normal
        c.close()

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
