import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import board
import pixoomodern
import sundown
import ticker

NY = ZoneInfo("America/New_York")


class Sundown(unittest.TestCase):
    def test_by_the_season(self):
        for when, dark in ((dt.datetime(2026, 12, 25, 16, 0), False), (dt.datetime(2026, 12, 25, 17, 0), True),
                           (dt.datetime(2026, 12, 26, 7, 0), True), (dt.datetime(2026, 12, 26, 7, 50), False),
                           (dt.datetime(2026, 6, 21, 20, 0), False), (dt.datetime(2026, 6, 21, 21, 0), True)):
            self.assertEqual(sundown.is_dark(when.replace(tzinfo=NY)), dark, when)
        self.assertIs(ticker.is_dark, sundown.is_dark)                       # one answer for every display

    def test_every_sky(self):
        wx = {**board.DEMO_WX, "status": "OK"}
        for dark in (False, True):
            with patch.object(sundown, "is_dark", return_value=dark), patch.dict(pixoomodern.LOOK, typed=False), \
                    tempfile.TemporaryDirectory() as tmp:
                self.assertEqual([board.sky_name(c) for c in (0, 1, 2, 3, 45, 61, 73, 95)], ["night" if dark else "clear"] * 2 + [
                    "cloudy"] * 3 + ["rain", "snow", "storms"])
                for code in (0, 2, 3, 45, 61, 73, 95):
                    img = pixoomodern.weather(board, {}, {}, {**wx, "code": code}, phase=5).convert("RGB")
                    corner = [img.getpixel((x, y)) for x in range(34, 64) for y in range(28)]
                    sunny = sum(r > 220 and 170 < g < 225 and b < 130 for r, g, b in corner)
                    if dark and code != 95:                                  # lightning is that color
                        self.assertEqual(sunny, 0, code)
                    if not dark and code in (0, 2):
                        self.assertGreater(sunny, 5, code)
                    if dark:
                        self.assertLess(sum(img.getpixel((0, 0))), 160, code)
                path = os.path.join(tmp, "state.json")
                board.snapshot({}, {}, {**wx, "code": 2}, path)
                with open(path) as f:
                    self.assertEqual(json.load(f)["weather"]["dark"], dark)


if __name__ == "__main__":
    unittest.main()
