import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import control
import guestphotos
import pixoolook
import shownow
import test_together as tt
from test_modules import Modules as _Base

T0 = tt.T0


class OnThePixoo(tt.Together):
    """The loop, with something picked by hand."""

    def picked(self, seconds, says, asks, **kw):
        """asks: [(seconds in, what was picked)]"""
        real = shownow.latest

        def latest(data_dir, now):
            up = [{"pic": "", "file": "", **doc, "at": T0 + at} for at, doc in asks if T0 + at <= now < T0 + at + shownow.LATE]
            return up[-1] if up else None
        self.assertTrue(callable(real))
        with patch.object(shownow, "latest", latest):
            return self.play(seconds, says, **kw)

    def test_it_goes_up_at_once_and_just_once(self):
        got = self.picked(200, [(0, {})], [(20, {"screen": "nascar"})])
        self.assertEqual([at for at, n in got if n == "nascar"], [20])
        self.assertEqual(next(at for at, n in got if at > 20), 50)            # then back to normal
        # Off, or held on something else, or a timer: it was picked, so it shows.
        got = self.picked(200, [(0, {})], [(20, {"screen": "nascar"})], screens={"photo"})
        self.assertIn((20, "nascar"), got)
        got = [n for _, n in self.picked(200, [(0, {})], [(20, {"screen": "nascar"})], pin="weather")]
        self.assertEqual(got[:3], ["weather", "nascar", "weather"])
        t = {"name": "", "secs": 900, "ends": T0 + 900}
        self.assertEqual([n for _, n in self.picked(100, [(0, {"timer": t})], [(20, {"screen": "nascar"})])],
                         ["timer", "nascar", "timer"])
        # A second pick replaces the first.
        got = self.picked(200, [(0, {})], [(20, {"screen": "nascar"}), (30, {"screen": "weather"})])
        self.assertIn((20, "nascar"), got)
        self.assertIn((30, "weather"), got)

    def test_a_warning_still_cuts_in(self):
        warn = {"cards": ["warning"], "id": "w", "words": {"warning": ["TORNADO WARNING"]}}
        got = self.picked(200, [(0, {}), (30, warn)], [(20, {"screen": "nascar"})])
        self.assertEqual([e for e in got if 20 <= e[0] <= 30], [(20, "nascar"), (30, "alert")])

    def test_both_at_once_shows_it_once(self):
        got = self.picked(200, [(0, {}), (35, {"cards": ["now"], "id": "2"})], [(20, {"screen": "weather"})])
        self.assertEqual([at for at, n in got if n == "weather"], [20])


for _name in [n for n in dir(tt.Together) if n.startswith("test_")]:          # only the new ones here
    setattr(OnThePixoo, _name, None)


class Asking(_Base):
    def ask(self, **form):
        return control.show_now(form)

    def said(self):
        with open(os.path.join(self.dir, shownow.FILE)) as f:
            return json.load(f)

    def test_picking(self):
        self.assertEqual(self.ask(screen="weather"), "")                      # nothing yet, so the example
        self.assertTrue(self.said()["pic"].startswith("data:image/png"))
        self.assertEqual(shownow.latest(self.dir, self.said()["at"] + 5)["screen"], "weather")
        self.assertIsNone(shownow.latest(self.dir, self.said()["at"] + 61))
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump({"sysnet": {"temp_c": 50}}, f)
        pixoolook._had[1] = None
        self.assertEqual((self.ask(screen="pi"), self.said()["pic"]), ("", ""))         # the board draws the real one
        self.assertEqual(self.ask(screen="alert"), "")
        self.assertTrue(self.said()["pic"])
        for bad in ("", "nope", "../x"):
            self.assertTrue(self.ask(screen=bad))
        with patch("pixoohome.brightness", return_value=0):
            self.assertIn("0%", self.ask(screen="pi"))

    def test_photos(self):
        home = os.path.join(self.dir, "guests")
        self.addCleanup(shutil.rmtree, home, True)
        with patch.object(control, "PHOTO_DIR", os.path.join(self.dir, "photos")), patch.object(guestphotos, "HOME", home):
            self.assertEqual(self.ask(screen="photo"), "Add a photo first.")
            os.makedirs(control.PHOTO_DIR)
            for n in ("1_a.png", "2_b.png"):
                Image.new("RGB", (64, 64), "red").save(os.path.join(control.PHOTO_DIR, n))
            self.assertEqual((self.ask(screen="photo"), self.said()["file"]), ("", "2_b.png"))
            self.assertEqual((self.ask(screen="photo", file="1_a.png"), self.said()["file"]), ("", "1_a.png"))
            for file, state in (("9_x.png", ""), ("../../etc/passwd", ""), ("../../etc/passwd", "saved"), ("1_a.png", "saved")):
                self.assertEqual(self.ask(screen="photo", file=file, state=state), "That photo is gone.")
            self.assertIn('data-file="1_a.png"', control.gallery())

    def test_the_page(self):
        page = self.page()
        self.assertEqual(page.count("<option data-card="), len(control._signpage.QUIET) + 2)
        self.assertIn('<option data-card="now" data-px="weather">', page)
        self.assertIn('<option data-card="stocks" data-px="">', page)


for _name in [n for n in dir(_Base) if n.startswith("test_")]:
    setattr(Asking, _name, None)
del _Base

if __name__ == "__main__":
    unittest.main()
