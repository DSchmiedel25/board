import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import backon
import board
import control
import signpage
import ticker

NOW = dt.datetime(2026, 12, 25, 9, 30).astimezone()


class BackOn(unittest.TestCase):
    def test_when(self):
        at = lambda pick, a="": dt.datetime.fromtimestamp(backon.when(pick, a, NOW)).strftime("%m-%d %H:%M")
        self.assertEqual([at("1h"), at("4h"), at("am"), at("7d"), at("at", "2027-02-14T19:05")],
                         ["12-25 10:30", "12-25 13:30", "12-26 07:00", "01-01 09:30", "02-14 19:05"])
        for bad in (("", ""), ("at", ""), ("at", "soon"), ("x", ""), ("at", None)):
            self.assertIsNone(backon.when(*bad, NOW))
        ts = lambda *a: dt.datetime(*a).astimezone().timestamp()
        self.assertEqual([backon.words(ts(*a), NOW) for a in ((2026, 12, 25, 15, 15), (2026, 12, 26, 7), (2027, 2, 14, 19, 5))],
                         ["3:15 PM", "Sat 7 AM", "Feb 14, 7:05 PM"])

    def test_the_page_sends_everything_every_time(self):
        later = lambda **k: NOW + dt.timedelta(**k)
        go = lambda rec, now, off=True, **form: backon.update(rec, form, ["a"], lambda k: not off, now)
        first = go({}, NOW, b_a="4h")
        until = first["a"]["until"]
        self.assertEqual(until, int(later(hours=4).timestamp()))
        self.assertEqual(go(first, later(hours=1), b_a="4h"), first)              # something else was changed
        self.assertEqual(go(first, later(hours=5), b_a="4h"), first)              # a page left open: it's still back
        self.assertTrue(backon.is_on(False, first["a"], until))
        self.assertFalse(backon.is_on(False, first["a"], until - 1))
        self.assertEqual(go(first, later(hours=5), b_a=""), {})                   # off again, for good
        self.assertEqual(go(first, NOW, off=False, b_a="4h"), {})                 # or on by hand
        self.assertEqual(go(first, NOW), first)                                   # a page from before there were any
        self.assertNotEqual(go(first, later(hours=1), b_a="1h")["a"]["until"], until)
        self.assertEqual(go({}, NOW, b_a="at", bt_a="2026-12-25T08:00"), {})      # already gone by
        for odd in (None, [], {"a": 5}, {"a": {"until": "x"}}, {"b": {"until": 5}}):
            self.assertEqual(backon.saved(odd, ["a"]), {})

    def test_both_displays(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(signpage, "SIGN", os.path.join(tmp, "sign.json")), \
                patch.object(signpage, "DATA_DIR", tmp), patch.object(ticker, "DATA_DIR", tmp), \
                patch.object(board, "DATA_DIR", tmp), patch.object(control, "DATA_DIR", tmp), \
                patch.object(control, "STATE", os.path.join(tmp, "screens.json")):
            self.assertEqual(signpage.handle({"do": "settings", "t_countdown": "60", "b_countdown": "1h", "t_weather 2": "60",
                                              "b_weather 2": "am", "t_stocks": "60", "c_stocks": "on", "b_stocks": ""}), "")
            cards = lambda: ticker.settings(signpage.load())["cards"]
            self.assertEqual([cards()[k] for k in ("countdown", "weather 2", "stocks", "now")], [False, False, True, True])
            page = signpage.page()
            self.assertIn("Back on ", page)
            self.assertIn('name="b_weather 2"', page)

            cfg = control.load()
            cfg["screens"]["flag"] = False
            cfg["back"] = backon.update(cfg["back"], {"b_flag": "1h"}, control.KEYS, lambda k: cfg["screens"][k])
            self.assertEqual(control.save(cfg), "")
            self.assertNotIn("flag", board.settings()["screens"])
            self.assertIn('name="b_flag"', signpage.page(pixoo=control.pixoo_parts()))
            soon = dt.datetime.now().timestamp() + 3700
            with patch.object(ticker.time, "time", lambda: soon):                   # one clock for them all
                self.assertEqual([cards()[k] for k in ("countdown", "stocks")], [True, True])
                self.assertIn("flag", board.settings()["screens"] or board.SCREENS)
                self.assertTrue(control.load()["screens"]["flag"])
            with open(os.path.join(tmp, "screens.json")) as f:
                self.assertFalse(json.load(f)["screens"]["flag"])


if __name__ == "__main__":
    unittest.main()
