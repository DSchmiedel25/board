"""What the board does when a source, a screen or the Pixoo itself lets it down."""

import copy
import datetime as dt
import http.client
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from io import StringIO
from unittest.mock import patch

import requests

import board
import control
import ticker
from pixoo_client import PixooError
from test_ticker import NOW

DAYS = [(dt.date.today() + dt.timedelta(days=i)).isoformat() for i in range(7)]
GOOD = {
    "weather": {"current": {"temperature_2m": 30.1, "apparent_temperature": 22, "weather_code": 73, "wind_speed_10m": 9},
                "daily": {"time": DAYS, "temperature_2m_max": [30] * 7, "temperature_2m_min": [20] * 7,
                          "precipitation_probability_max": [10] * 7, "weather_code": [3] * 7}},
    "bathroomreport": {"ga4": {"daily": {(dt.date.today() - dt.timedelta(days=i)).isoformat(): {"activeUsers": 50}
                                         for i in range(1, 9)}}},
    "dirtcheck events": {"events": []}, "dirtcheck status": {"tracks": {}}}


class Sources(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.docs = copy.deepcopy(GOOD)
        for p in (patch.multiple(board, DATA_DIR=d.name, CACHE={}, HEALTH={}, BR_TRIED=0, PIHOLE_HOST="", JELLYFIN_KEY="", SYS_MOUNTS=["/"],
                                 _get=lambda url, other, name: self.docs.get(name), fetch_radar=lambda: None,
                                 fetch_nascar=lambda: self.docs.get("nascar"), fetch_services=lambda: self.docs.get("services")),
                  patch("sysnet.build", lambda **k: {}), redirect_stderr(StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def test_nonsense_never_stops_it(self):
        w = GOOD["weather"]
        for name, doc in (
                ("weather", {**w, "current": {**w["current"], "temperature_2m": None}}), ("weather", {"current": w["current"]}),
                ("weather", {**w, "daily": {**w["daily"], "temperature_2m_max": [None] * 7}}), ("weather", {**w, "daily": {}}),
                ("weather", [1]), ("bathroomreport", {"ga4": {"daily": {"2026-01-01": None}}}), ("bathroomreport", "x"),
                ("dirtcheck events", {"events": None}), ("dirtcheck status", [1]), ("nascar", [1]), ("nascar", {"cup": 5})):
            self.docs = {**copy.deepcopy(GOOD), name: doc}
            board.CACHE.clear()
            board.HEALTH.clear()
            board.BR_TRIED = 0
            dirt, _, wx, _ = board.fetch()
            for draw in board.SCREENS.values():
                draw(dirt, {"playing": False}, wx, {})
            if name != "weather":                                   # the others carry on
                self.assertEqual(wx["temp"], 30, (name, doc))

    def test_keeps_the_last_good_one_and_says_so(self):
        board.fetch()
        self.docs["weather"]["current"]["temperature_2m"] = None
        _, _, wx, _ = board.fetch()
        self.assertEqual((wx["temp"], wx["status"]), (30, "OK"))
        self.assertEqual(board.HEALTH["weather"]["error"], "Its answer made no sense")
        value, at = board.CACHE["wx"]
        board.CACHE["wx"] = value, at - board.STALE_AFTER - 1
        self.assertEqual(board.fetch()[2]["status"], "STALE")
        self.docs["dirtcheck events"] = {"events": None}
        board.fetch()
        self.assertFalse(board.HEALTH["dirtcheck"]["ok"])
        self.docs = copy.deepcopy(GOOD)
        board.fetch()
        self.assertTrue(board.HEALTH["dirtcheck"]["ok"])             # and says when it's better

    def test_old_weather_isnt_on_the_sign(self):
        state = {"generated": NOW.isoformat(), "weather": {"temp": 30, "feels": 22, "wind": 9, "code": 3, "status": "OK"}}
        words = lambda: "".join(t for _, t in ticker.face(state, NOW))
        names = lambda: [c[0] for c in ticker.all_cards(state, None, None, NOW)]
        self.assertIn("30", words())
        self.assertIn("now", names())
        state["weather"]["status"] = "STALE"
        self.assertNotIn("30\u00b0", words())
        self.assertNotIn("now", names())


class Loop(unittest.TestCase):
    def run_board(self, device, screens=None, seconds=600):
        clock, fetched, waits = [1000.0], [], []

        class Time:
            time = monotonic = staticmethod(lambda: clock[0])

            @staticmethod
            def sleep(s):
                waits.append(s)
                clock[0] += max(s, .5)
                if clock[0] > 1000 + seconds:
                    raise KeyboardInterrupt
        err = StringIO()
        with tempfile.TemporaryDirectory() as d, redirect_stderr(err), \
                patch.multiple(board, time=Time, DATA_DIR=d, HEALTH={}, SCREENS={**board.SCREENS, **(screens or {})},
                               fetch=lambda: fetched.append(1) or (board.DEMO_DIRT, {}, board.DEMO_WX, {}),
                               fetch_jellyfin=lambda: {"playing": False}, photo_list=lambda *a: [], mirror=lambda img: None):
            with self.assertRaises(KeyboardInterrupt):
                board.run(device)
            health = dict(board.HEALTH)
        return len(fetched), err.getvalue(), health, waits

    def test_waits_for_a_pixoo_thats_unplugged(self):
        for error in (requests.ConnectTimeout("no"), PixooError("busy")):
            sent = []

            class Device:
                def set_brightness(self, level):
                    pass

                def push_image(self, img):
                    sent.append(1)
                    if 3 < len(sent) < 20:
                        raise error

                def push_frames(self, frames, ms=0):
                    self.push_image(None)
            fetched, said, health, waits = self.run_board(Device())
            self.assertGreater(len(sent), 30)                        # carried on once it was back
            self.assertLessEqual(fetched, 4)                         # and didn't ask every source each time
            self.assertEqual((said.count("isn't answering"), said.count("is back")), (1, 1))
            self.assertEqual(waits.count(board.PIXOO_RETRY), 16)
            self.assertTrue(health["pixoo"]["ok"])

    def test_one_bad_screen_only_loses_its_turn(self):
        sent = []

        class Device:
            set_brightness = lambda self, level: None
            push_image = lambda self, img: sent.append(img)
            push_frames = lambda self, frames, ms=0: sent.append(frames)

        def broken(*a, **k):
            raise KeyError("temp")
        _, said, _, _ = self.run_board(Device(), {"services": broken})
        self.assertIn("skipped services", said)
        self.assertGreater(len(sent), 10)


class Panel(unittest.TestCase):
    def setUp(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), control.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_port

    def ask(self, method, host, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, "/sign/preview?do=message&text=HI", skip_host=True)
        for k, v in {"Host": host, **headers}.items():
            c.putheader(k.replace("_", "-"), v)
        c.endheaders()
        return c.getresponse().status

    def test_only_by_its_own_address(self):
        """Another site can point its own name at the Pi, but not at its address."""
        for host in ("192.168.1.9:8081", "100.64.0.9:8081", "localhost:8081", "board:8081", "board.local:8081", "BOARD.LOCAL.",
                     "pi.example-name.ts.net:8081", "[::1]:8081"):
            self.assertEqual(self.ask("GET", host), 200, host)
        with patch.object(control, "save", side_effect=AssertionError("saved")):
            for host in ("evil.com", "evil.com:8081", "192.168.1.9.evil.com", "local.evil.com", "ts.net.evil.com:8081"):
                self.assertEqual(self.ask("GET", host), 403, host)
                self.assertEqual(self.ask("POST", host, Origin="http://" + host, Content_Length="0"), 403, host)

    def test_nonsense_lengths(self):
        for n in ("-5", "abc", "1e9", ""):
            self.assertEqual(self.ask("POST", "localhost", Content_Length=n), 400, n)


if __name__ == "__main__":
    unittest.main()
