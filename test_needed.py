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
        for name in ("photo", "jellyfin", "agenda", "holiday", "power"):
            self.assertTrue(show(name))                                          # these have rules of their own

    def test_cards(self):
        state = {"generated": NOW.isoformat(), "pihole": {"total": 9, "pct": 20, "enabled": True}}
        every = {k: True for k, _, _ in ticker.CARDS}
        names = lambda st, **kw: [c[0] for c in ticker.cards(st, None, None, NOW, conf={**ticker.settings(None), "cards": every, **kw})]
        self.assertFalse({"pihole"} & set(names(state)))
        self.assertLessEqual({"pihole"}, set(names(state, always=["pihole"])))
        self.assertIn("pihole", names({**state, "pihole": {"total": 9, "enabled": False}}))

    def test_weather_that_matters(self):
        for wx, want in (({"code": 1, "feels": 40, "wind": 8}, False), ({"code": 73, "feels": 28}, True),
                         ({"code": 61, "feels": 50}, True), ({"code": 45, "feels": 50}, True), ({"code": 0, "feels": 9}, True),
                         ({"code": 0, "temp": 96}, True), ({"code": 2, "feels": 50, "wind": 30}, True), ({}, False), (None, False)):
            self.assertEqual(needed.outside(wx), want, wx)
            self.assertEqual(needed.screen("weather", {}, {"services": {}, **(wx or {})}, NOW), want, wx)
            self.assertEqual(needed.card("now", {"weather": wx}, NOW), want, wx)

    def test_days_ahead_that_matter(self):
        def week(i, code=1, hi=40, lo=25, pct=80):
            row = lambda usual, odd: [odd if n == i else usual for n in range(7)]
            return {"daily": {"time": [(NOW.date() + dt.timedelta(days=n)).isoformat() for n in range(7)],
                              "weather_code": row(1, code), "temperature_2m_max": row(40, hi),
                              "temperature_2m_min": row(25, lo), "precipitation_probability_max": row(0, pct)}}
        both = lambda doc: (needed.card("weather", {}, NOW, doc), needed.card("weather 2", {}, NOW, doc))
        for doc, want in ((week(0, 75), (False, False)), (week(1, 75), (True, False)), (week(3, 66), (True, False)),
                          (week(4, 95), (False, True)), (week(6, lo=-5), (False, True)), (week(2, 75, pct=20), (False, False)),
                          (week(2, 63), (False, False)), (week(2, 75, pct=None), (True, False)), (None, (False, False)), ({}, (False, False))):
            self.assertEqual(both(doc), want, doc)

    def test_countdowns_when_close(self):
        sign = {"countdowns": [{"name": "TRIP", "date": "2027-02-01"}, {"name": "NEW YEAR", "date": "2026-12-28"},
                               {"name": "PAST", "date": "2026-12-01"}]}
        got = lambda **kw: [c[0] for c in ticker.cards({"generated": NOW.isoformat()}, None, None, NOW, sign=sign,
                            conf={**ticker.settings(None), **kw}) if "countdown" in c[0]]
        self.assertEqual(got(), ["countdown 1"])
        self.assertEqual(got(always=["countdown"]), ["countdown 1", "countdown 2"])

    def test_new_things_are_said_once(self):
        """It comes up when it's new, in the morning if that was overnight, and then the clock has the sign back."""
        def run(start, minutes, always=()):
            d, conf, seen = ticker.Director(), {**ticker.settings(None), "always": list(always)}, []
            for s in range(0, minutes * 60, 10):
                now = start + dt.timedelta(seconds=s)
                deck = [("update", [("white", "UPDATE")], "1")] if s >= 60 else []
                key = d.pick(now, [("white", "12:00")], deck, conf=conf)[0]
                if key[0] != "clock" and (not seen or seen[-1][1] != key):
                    seen.append((now.strftime("%H:%M"), key))
            return [(at, k[0]) for at, k in seen]
        noon = NOW.replace(hour=12, minute=0)
        self.assertEqual(run(noon, 60), [("12:01", "news")])
        self.assertGreater(len(run(noon, 60, ["update"])), 5)
        self.assertEqual(run(NOW.replace(hour=5, minute=30), 120), [("06:00", "news")])

    PAUSED = ("paused", [("white", "PAUSED")], None)              # otherwise up for as long as it lasts

    def shown(self, *cards, minutes=60, start=None, messages=(), hold=None, director=None):
        """[(what was up, for how many minutes)], with a paused movie besides."""
        conf, out = ticker.settings({"settings": {"hold": hold or {}}}), []
        d, start = director or ticker.Director(), start or NOW.replace(hour=12, minute=0)
        for s in range(0, minutes * 60, 10):
            now = start + dt.timedelta(seconds=s)
            deck = [c[:3] for c in cards if len(c) < 4 or c[3] <= s / 60] + [self.PAUSED]
            said = [{**m, "sent": start.timestamp() + m["sent"], "until": start.timestamp() + 9999} for m in messages if m["sent"] <= s]
            key = d.pick(now, [("white", "12:00")], deck, said, conf)[0]
            name = key[1] if key[0] in ("news", "card") else key[0]
            if not out or out[-1][0] != name:
                out.append([name, 0])
            out[-1][1] += 1 / 6
        return [(n, round(m)) for n, m in out]

    WARN = ("warning", [("red", "TORNADO WARNING    ")], ("TORNADO WARNING",))
    DOWN = ("outage", [("red", "DOWN: JELLYFIN    ")], (False, "Jellyfin"))
    WATCH = ("watch 1", [("orange", "WIND ADVISORY    ")], "WIND ADVISORY")

    def test_alerts_stay_and_come_back(self):
        self.assertEqual(self.shown(self.WARN, minutes=36), [("warning", 10), ("paused", 2)] * 3)
        for card in (self.DOWN, self.WATCH, ("snow", [("white", "SNOW")], "SNOW"), ("power", [("red", "x")], ("HIGH", "x"))):
            self.assertEqual(self.shown(card, minutes=30), [(card[0], 5), ("paused", 5)] * 3)
        self.assertEqual(self.shown(("freeze", [("cyan", "FREEZE")], None), minutes=40), [("freeze", 5), ("paused", 15)] * 2)
        self.assertEqual(self.shown(self.DOWN, minutes=12, hold={"outage": 60}), [("outage", 1), ("paused", 5)] * 2)
        for card in (("outage", [("green", "BACK UP")], (True, "Jellyfin")), ("pi", [("green", "OK")], ()), ("update", [("white", "x")], "1")):
            self.assertEqual(self.shown(card), [("paused", 60)])                              # nothing's wrong

    def test_alerts_go_together(self):
        self.assertEqual(self.shown(self.WATCH, self.WARN, self.DOWN, minutes=12), [("warning+outage+watch 1", 10), ("paused", 2)])
        got = self.shown(self.WATCH, (*self.DOWN, 3), minutes=14)     # one joining in brings its own time
        self.assertEqual(got, [("watch 1", 3), ("outage+watch 1", 5), ("paused", 5), ("outage+watch 1", 1)])
        [(name, parts)] = ticker.together_now([self.WARN, self.DOWN])
        self.assertEqual("".join(t for _, t in parts), "TORNADO WARNING    DOWN: JELLYFIN    ")
        self.assertEqual([c for c, _ in parts], ["red", "red"])
        self.assertIs(ticker.together_now([self.WARN])[0][1], self.WARN[1])
        # Too much for one scroll, so they take turns.
        long = [("watch %d" % i, [("orange", " ".join("ADVISORY%d%d" % (i, n) for n in range(30)) + "    ")], "A%d" % i) for i in (1, 2, 3)]
        runs = ticker.together_now(long)
        self.assertGreater(len(runs), 1)
        self.assertEqual("+".join(n for n, _ in runs), "watch 1+watch 2+watch 3")
        seen = {n for n, _ in self.shown(*long, minutes=5, hold={"watch": 900})}
        self.assertGreater(len(seen), 1)

    def test_a_message_gets_through(self):
        got = self.shown(self.WARN, minutes=10, messages=[{"text": "HI", "color": "white", "sent": 120}, {"text": "YO", "color": "white", "sent": 400}])
        self.assertEqual([n for n, _ in got], ["warning", "message", "warning", "message", "warning"])
        self.assertEqual(got[0][1], 2)

    def test_worse_news_cuts_in_and_the_rest_waits(self):
        got = self.shown(self.WATCH, ("sunset", [("orange", "SUNSET")], "now", 1), ("playing", [("white", "HEAT")], "HEAT", 2), minutes=8)
        self.assertEqual([n for n, _ in got], ["watch 1", "sunset", "watch 1", "playing", "paused"])

    def test_only_severe_weather_repeats_at_night(self):
        late = NOW.replace(hour=23, minute=0)
        self.assertEqual(self.shown(self.WARN, start=late, minutes=40), [("warning", 10), ("paused", 10)] * 2)
        self.assertEqual(self.shown(self.DOWN, start=late), [("outage", 5), ("paused", 55)])
        got = self.shown(("power", [("red", "x")], ("HIGH", "x"), 1), start=NOW.replace(hour=5, minute=0), minutes=65)
        self.assertEqual(got, [("paused", 60), ("power", 5)])          # it waited for morning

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
            signpage.handle({"do": "settings", "w_pihole": "always", "w_now": "always"})
            self.assertEqual(ticker.settings(signpage.load())["always"], ["now", "pihole"])
            self.assertEqual(signpage.page().count('name="w_'), len(needed.CARDS))


if __name__ == "__main__":
    unittest.main()
