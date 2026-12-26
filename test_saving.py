import io
import json
import os
import unittest
from unittest.mock import patch

import board
import control
import signpage
import ticker
import together
from test_modules import Modules as _Base


class Saving(_Base):
    """The page sends only what changed. Nothing else may move."""

    def post(self, path, **form):
        from urllib.parse import urlencode
        body = urlencode(form)
        h, code = object.__new__(control.Handler), []
        h.path, h.headers, h.rfile, h.wfile = path, {"Content-Length": str(len(body))}, io.BytesIO(body.encode()), io.BytesIO()
        with patch.multiple(h, send_response=lambda c, *a: code.append(c), send_header=lambda *a: None, end_headers=lambda: None), \
                patch("builtins.print"):
            h.do_POST()
        return code[0]

    def sign(self, changed, **form):
        self.assertEqual(self.post("/sign", do="settings", changed=changed, **form), 303)
        return ticker.settings(signpage.load())

    def pixoo(self, changed, **form):
        self.assertEqual(self.post("/", do="save", changed=changed, **form), 200)
        return control.load()

    def test_nothing_changed_changes_nothing(self):
        for conf in (ticker.settings(None),
                     ticker.settings({"settings": {"cards": {"pihole": True, "now": False}, "colors": {"now.text": "#ff0000"},
                                                   "always": ["pihole"], "split": {"stocks": True}, "guests": False, "animate": True,
                                                   "holidays": {"halloween": False}, "festive": {"sign": False, "pixoo": True},
                                                   "back": {"now": {"pick": "7d", "at": "", "until": 9e9}},
                                                   "match": {"countdown": ["weather", 60], "now": ["", 20]}, "pages": {"stocks": True},
                                                   "secs": {"countdown": 90}, "order": ["countdown", "pihole"]}})):
            with signpage.changing() as d:
                d["settings"] = conf
            self.assertEqual(self.sign(""), conf)
        cfg = control.load()
        self.assertEqual(self.pixoo(""), cfg)

    def test_one_at_a_time(self):
        was = ticker.settings(None)
        got = self.sign("c_pihole", c_pihole="on")
        self.assertEqual(got, {**was, "cards": {**was["cards"], "pihole": True}})
        got = self.sign("c_pihole")                                           # named but not there: switched off
        self.assertEqual(got, was)
        self.assertEqual(self.sign("t_countdown", t_countdown="120")["secs"]["countdown"], 120)
        self.assertEqual(self.sign("k_now.text", **{"k_now.text": "#00ff00"})["colors"]["now.text"], "#00ff00")
        got = self.sign("k_now.text", **{"k_now.text": ""})
        self.assertFalse(got["colors"].get("now.text"))
        self.assertEqual(got["secs"]["countdown"], 120)
        self.assertEqual(self.sign("m_now", m_now="")["match"]["now"], ["", was["match"]["now"][1]])
        got = self.sign("c_countdown,b_countdown", b_countdown="4h")
        self.assertTrue(got["back"]["countdown"]["until"])
        self.assertEqual(self.sign("clock", clock="60")["back"], got["back"])         # and that stays

        cfg = control.load()
        got = self.pixoo("pi")
        self.assertEqual(got, {**cfg, "screens": {**cfg["screens"], "pi": False}})
        got = self.pixoo("pin", pin="weather")
        self.assertEqual((got["pin"], got["screens"]["pi"]), ("weather", False))
        self.assertEqual(self.pixoo("w_flag", w_flag="always")["pin"], "weather")
        self.assertIsNone(self.pixoo("pin", pin="")["pin"])

    def test_times_stay_automatic(self):
        """Changing something else used to save all twelve times, which switched off the race-night ones."""
        self.assertEqual(self.pixoo("power")["dwell"], {})
        self.assertEqual(self.pixoo("d_flag", d_flag="14")["dwell"], {"flag": 14})            # picked, so it's kept
        self.assertEqual(board.settings()["dwell"], {"flag": 14})
        self.assertEqual(self.pixoo("d_flag")["dwell"], {})                                   # back to automatic
        # What the old page left behind goes back to automatic, except the ones that were really moved.
        with open(control.STATE, "w") as f:
            json.dump({"dwell": {**together.USUALLY, "photo": 45}}, f)
        self.assertEqual((control.load()["dwell"], board.settings()["dwell"]), ({"photo": 45}, {"photo": 45}))
        # A page still open from before sends everything.
        os.remove(control.STATE)
        self.assertEqual(self.post("/", do="save", **{"d_" + k: str(v) for k, v in {**together.USUALLY, "pi": 30}.items()}), 200)
        self.assertEqual(control.load()["dwell"], {"pi": 30})
        for bad in (None, 5, [], {"dwell": 5}, {"dwell": {"flag": "x", "nope": 5}}):
            self.assertEqual(together.times(bad if isinstance(bad, dict) else {"dwell": bad}), {})

    def test_two_phones(self):
        self.pixoo("power")                                                   # one phone
        self.sign("c_pihole", c_pihole="on")
        self.pixoo("services")                                                # the other, opened before that
        self.sign("c_countdown", c_countdown="on")
        got = control.load()["screens"], ticker.settings(signpage.load())["cards"]
        self.assertEqual((got[0]["power"], got[0]["services"], got[1]["pihole"], got[1]["countdown"]), (False, False, True, True))


for _name in [n for n in dir(_Base) if n.startswith("test_")]:
    setattr(Saving, _name, None)
del _Base

if __name__ == "__main__":
    unittest.main()
