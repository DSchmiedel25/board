import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import patch

import board
import control
import needed
import signpage
import ticker

NOW = dt.datetime(2026, 12, 25, 13, 30).astimezone()


class Needed(unittest.TestCase):
    def test_races(self):
        cup = lambda date, **kw: {"rows": [{"date": date, "time": "2:30 PM", **kw}]}
        for date, want in (("Fri Dec 25", True), ("Fri Jan 1", True), ("Sat Jan 2", False), ("Sun Feb 14", False),
                           ("Thu Dec 24", False), ("TBD", False)):
            self.assertEqual(needed.nascar_soon(cup(date), NOW), want, date)
        self.assertTrue(needed.nascar_soon(cup("Sun Feb 14", live=True), NOW))
        for none in (None, {}, {"rows": [{}]}, {"rows": None}):
            self.assertFalse(needed.nascar_soon(none, NOW))
        track = lambda date, state="standby", **kw: {"state": state, "rows": [{"code": "AS", "date": date}], **kw}
        for d, want in ((track("2027-01-01"), True), (track("2027-04-16"), False), (track("2027-04-16", "racing"), True),
                        (track(None), False), (track("soon"), False), ({}, False), (None, False),
                        ({"state": "racing", "status": "OFFLINE"}, False)):
            self.assertEqual(needed.dirt_soon(d, NOW), want, d)

    def test_screens(self):
        well = {"temp_c": 50, "disks": [{"mount": "/", "pct": 40}]}
        show = lambda name, dirt=None, **wx: needed.screen(name, dirt or {}, wx, NOW)
        self.assertFalse(show("services", services={"rows": [{"name": "A", "up": True}], "down": []}))
        self.assertTrue(show("services", services={"rows": [{"name": "A", "up": False}], "down": ["A"]}))
        self.assertTrue(show("services", services={"offline": True}))            # nobody's watching
        self.assertFalse(show("pi", sysnet=well))
        self.assertTrue(show("pi", sysnet={**well, "temp_c": 85}))
        for name in ("flag", "nascar", "podium", "pihole"):
            self.assertFalse(show(name))
        self.assertFalse(show("pihole", pihole={"total": 9, "enabled": True}))
        self.assertTrue(show("pihole", pihole={"total": 9, "enabled": False}))
        for name in ("weather", "photo", "jellyfin", "agenda", "holiday", "power"):
            self.assertTrue(show(name))                                          # these have rules of their own

    def test_cards(self):
        state = {"generated": NOW.isoformat(), "pihole": {"total": 9, "pct": 20, "enabled": True},
                 "nascar": {"rows": [{"label": "CUP", "date": "Sun Feb 14", "time": "2:30 PM"}]}}
        every = {k: True for k, _, _ in ticker.CARDS}
        names = lambda st, **kw: [c[0] for c in ticker.cards(st, None, None, NOW, conf={**ticker.settings(None), "cards": every, **kw})]
        self.assertFalse({"pihole", "nascar"} & set(names(state)))
        self.assertLessEqual({"pihole", "nascar"}, set(names(state, always=["pihole", "nascar"])))
        self.assertIn("pihole", names({**state, "pihole": {"total": 9, "enabled": False}}))

    def test_the_settings(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(signpage, "SIGN", os.path.join(tmp, "sign.json")), \
                patch.object(signpage, "DATA_DIR", tmp), patch.object(ticker, "DATA_DIR", tmp), \
                patch.object(board, "DATA_DIR", tmp), patch.object(control, "DATA_DIR", tmp), \
                patch.object(control, "STATE", os.path.join(tmp, "screens.json")):
            self.assertEqual((board.settings()["always"], control.load()["always"]), ([], []))
            cfg = control.load()
            cfg["always"] = needed.update(cfg["always"], {"w_pi": "always", "w_flag": "needed"}, needed.SCREENS)
            self.assertEqual(control.save(cfg), "")
            self.assertEqual(board.settings()["always"], ["pi"])
            self.assertEqual(needed.update(["pi"], {}, needed.SCREENS), ["pi"])  # an older page says nothing about it
            self.assertEqual(signpage.page(pixoo=control.pixoo_parts()).count('form="pixoo" name="w_'), len(needed.SCREENS))
            signpage.handle({"do": "settings", "w_dirt": "always"})
            self.assertEqual(ticker.settings(signpage.load())["always"], ["dirt"])
            self.assertEqual(signpage.page().count('name="w_'), len(needed.CARDS))


if __name__ == "__main__":
    unittest.main()
