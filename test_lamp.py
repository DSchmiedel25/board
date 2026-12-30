"""The lamp that takes the poster's color."""

import sys
import types
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

sys.modules.setdefault("lifxlan", types.SimpleNamespace(LifxLAN=None, Light=None))
import lifx_jf                                             # noqa: E402

RED = {"title": "#e02020"}


class Bulb:
    def __init__(self, power=0):
        self.color, self.power, self.lit = [1, 2, 60000, 2700], power, []

    def get_color(self):
        return self.color

    def get_power(self):
        return self.power

    def set_color(self, color, duration=0):
        self.color = color
        self.note()

    def set_power(self, power, duration=0):
        self.power = 65535 if power else 0
        self.note()

    def note(self):
        if self.power:
            self.lit.append(round(self.color[2] / 655.35))


def jf(playing=True, paused=False, art="a"):
    return {"playing": playing, "paused": paused, "art_id": art, "title": "Movie"}


class Lamp(unittest.TestCase):
    def setUp(self):
        self.inks = RED
        for p in (patch.object(lifx_jf.jellyfin, "inks", lambda *a: self.inks), patch.object(lifx_jf.time, "sleep"),
                  patch.multiple(lifx_jf, LIFX_BRIGHT=5, LIFX_PAUSED=4, LIFX_AUTO_POWER=True), redirect_stdout(StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def test_dim_from_start_to_end(self):
        bulb = Bulb()
        lamp = lifx_jf.Follower(bulb)
        for state in (jf(), jf(), jf(paused=True), jf(), jf(art="b")):
            lamp.apply(state)
        self.assertEqual(set(bulb.lit), {5})                       # never the 92% it was left at
        lamp.apply(jf(playing=False))
        self.assertEqual((bulb.power, bulb.color), (0, [1, 2, 60000, 2700]))

    def test_warm_white_for_an_intermission(self):
        bulb = Bulb()
        lamp = lifx_jf.Follower(bulb)
        for at, paused, want in ((0, False, 5), (4, True, 5), (8, True, 5), (16, True, 4), (5000, True, 4), (5004, False, 5)):
            with patch.object(lifx_jf.time, "time", return_value=1000 + at):
                lamp.apply(jf(paused=paused))
            self.assertEqual((round(bulb.color[2] / 655.35), bulb.color[1] == 0), (want, want == 4), at)
        self.assertEqual(lifx_jf.look(None, 4, lifx_jf.WARM)[3], 2700)

    def test_the_posters_color(self):
        self.assertEqual(lifx_jf.look(RED, 5)[0], 0)
        self.assertGreater(lifx_jf.look({"title": "#4b4bff"}, 5)[1], .8 * 65535)
        for none in ({"title": "#ffffff"}, None):
            self.assertEqual(lifx_jf.look(none, 5)[1:3], [0, 3277])

    def test_switched_off_by_hand_stays_off(self):
        bulb = Bulb()
        lamp = lifx_jf.Follower(bulb)
        lamp.apply(jf())
        bulb.power = 0
        lamp.apply(jf())
        self.assertEqual(bulb.power, 0)
        with patch.object(lifx_jf, "LIFX_AUTO_POWER", False):
            bulb = Bulb()
            lifx_jf.Follower(bulb).apply(jf())
            self.assertEqual(bulb.power, 0)

    def test_a_missed_answer_is_tried_again(self):
        bulb = Bulb()
        lamp = lifx_jf.Follower(bulb)
        with patch.object(bulb, "set_power", side_effect=OSError), self.assertRaises(OSError):
            lamp.apply(jf())
        lamp.apply(jf())
        self.assertTrue(bulb.power)


if __name__ == "__main__":
    unittest.main()
