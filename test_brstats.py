import datetime as dt
import unittest

import brstats


def doc(days, sc=None):
    return {"ga4": {"daily": {k: {"activeUsers": v} for k, v in days.items()}, "tapsByDate": {"2026-12-26": 22}},
            "searchConsole": {"daily": sc or {}}}


class BrStats(unittest.TestCase):
    TODAY = dt.date(2026, 12, 27)

    def test_last_whole_day_against_the_week(self):
        days = {"2026-12-%02d" % d: 50 for d in range(19, 26)}
        days.update({"2026-12-26": 75, "2026-12-27": 9})          # today isn't a whole day
        got = brstats.build(doc(days, {"2026-12-24": {"clicks": 56, "impressions": 30347},
                                       "2026-12-25": {"clicks": 45, "impressions": 41137}}), self.TODAY)
        self.assertEqual((got["day"], got["people"], got["pct"], got["taps"]), ("2026-12-26", 75, 50, 22))
        self.assertEqual((got["sc_day"], got["clicks"], got["shown"]), ("2026-12-25", 45, 41137))
        self.assertEqual(len(got["spark"]), 8)
        self.assertTrue(got["record"])

    def test_not_a_record_when_beaten_before(self):
        got = brstats.build(doc({"2026-12-20": 90, "2026-12-26": 75}), self.TODAY)
        self.assertFalse(got["record"])
        self.assertNotIn("clicks", got)

    def test_nothing_to_go_on(self):
        self.assertIsNone(brstats.build(None, self.TODAY))
        self.assertIsNone(brstats.build({"ga4": {"daily": {"2026-12-27": {"activeUsers": 3}}}}, self.TODAY))


if __name__ == "__main__":
    unittest.main()
