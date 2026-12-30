"""The backup battery and Starlink, from GridWatch."""

import datetime as dt
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

import pixooscenes
import signbattery
import signlink
import ticker

INK = ticker.INK
NOW = dt.datetime(2027, 1, 5, 15, 0).astimezone()
FINE = {"soc": 64, "net_w": -21, "hours": 26.1, "hours_to": "empty", "starlink": True, "simulated": False}


class Trouble(unittest.TestCase):
    def test_quiet_unless_it_matters(self):
        t = signbattery.trouble
        for quiet in (None, [], {}, FINE, {**FINE, "soc": 21}, {**FINE, "soc": None, "starlink": None},
                      {**FINE, "soc": 12, "net_w": 80},                           # being charged
                      {**FINE, "soc": 5, "starlink": False, "simulated": True}):  # not real
            self.assertIsNone(t(quiet), quiet)
        self.assertEqual(t({**FINE, "soc": 18, "hours": 7}), {"low": 18, "hours": 7, "starlink": False})
        self.assertEqual(t({**FINE, "starlink": False}), {"low": None, "hours": None, "starlink": True})
        self.assertEqual(t({**FINE, "soc": 0, "net_w": None})["low"], 0)
        self.assertIsNone(t({**FINE, "soc": 15, "hours_to": "full"})["hours"])

    def test_news_when_it_gets_worse_not_with_every_percent(self):
        n = lambda **k: signbattery.news(signbattery.trouble({**FINE, **k}))
        self.assertEqual(n(soc=20), n(soc=11))
        self.assertEqual(len({n(soc=20), n(soc=10), n(soc=10, starlink=False), n(starlink=False)}), 4)
        self.assertIsNone(n())

    def test_words(self):
        for hours, want in ((None, ""), (26.1, "26 HRS LEFT"), (1.5, "2 HRS LEFT"), (1, "1 HR LEFT"), (.5, "30 MIN LEFT"), (.01, "5 MIN LEFT")):
            self.assertEqual(signbattery.left(hours), want)
        for found in ({"low": 100, "hours": 88, "starlink": False}, {"low": 8, "hours": None, "starlink": True},
                      {"low": None, "hours": None, "starlink": True}, signbattery.EXAMPLE):
            self.assertEqual(len(signlink.arrange(signbattery.parts(found, INK))[0]), 96, found)      # it stands still
        self.assertEqual(signbattery.parts(None, INK), [])

    def test_pictures(self):
        both = signbattery.scenes({"low": 8, "hours": 1, "starlink": True})
        self.assertEqual([s["scene"] for s in both], ["battery", "starlink"])
        self.assertEqual(both[0]["low"], "1 hour left")
        for said in both + signbattery.scenes(signbattery.EXAMPLE) + [{"scene": "battery"}]:
            self.assertEqual(pixooscenes.draw(said).size, (64, 64))


class Asking(unittest.TestCase):
    def ask(self, b, doc, ts):
        import requests
        seen = {}

        class R:
            def raise_for_status(self): pass
            def json(self): return doc

        def get(url, **k):
            seen.update(url=url, **k)
            if doc is None:
                raise requests.ConnectionError
            return R()
        with patch.object(requests, "get", get), redirect_stderr(StringIO()) as err:
            b.refresh(ts)
        return seen, err.getvalue()

    def test_blank_is_off(self):
        b = signbattery.Battery("", "")
        self.assertIsNone(b.now(1))
        self.assertIsNone(b.job)

    def test_asks_and_forgets(self):
        b = signbattery.Battery("http://pi:8080/", "secret")
        b.tried = float("inf")                    # only when told to
        seen, _ = self.ask(b, {**FINE, "soc": 9}, 1000)
        self.assertEqual((seen["url"], seen["headers"]), ("http://pi:8080/api/led", {"Authorization": "Bearer secret"}))
        self.assertEqual(b.now(1010)["low"], 9)
        _, said = self.ask(b, None, 1060)         # gone camping
        self.assertNotIn("secret", said)
        self.assertEqual(b.now(1070)["low"], 9)
        self.assertIsNone(b.now(1000 + signbattery.OLD))
        self.ask(b, ["odd"], 2000)
        self.assertIsNone(b.now(2000))

    def test_starlink_has_to_stay_down(self):
        b = signbattery.Battery("http://pi", "x")
        b.tried = float("inf")
        self.ask(b, {**FINE, "starlink": False}, 1)
        self.assertIsNone(b.now(2))
        self.ask(b, {**FINE, "starlink": False}, 61)
        self.assertTrue(b.now(62)["starlink"])
        self.ask(b, FINE, 121)
        self.assertIsNone(b.now(122))


class OnTheSign(unittest.TestCase):
    def test_card_and_its_switch(self):
        home = {"battery": {"low": 9, "hours": 2, "starlink": False}}
        deck = lambda sign=None, home=home: [c[0] for c in ticker.cards({}, None, None, NOW, sign=sign, home=home)]
        self.assertIn("battery", deck())
        self.assertNotIn("battery", deck(home={}))
        self.assertNotIn("battery", deck({"settings": {"cards": {"battery": False}}}))
        self.assertTrue(ticker.is_alert("battery", signbattery.news(home["battery"])))

    def test_worse_than_the_weather_but_not_a_warning(self):
        order = sorted(("power", "battery", "warning", "pi", "outage"), key=ticker.urgency)
        self.assertEqual(order[:3], ["warning", "outage", "battery"])


if __name__ == "__main__":
    unittest.main()
