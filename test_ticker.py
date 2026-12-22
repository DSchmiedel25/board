"""Offline checks for the LED sign ticker.  python3 -m unittest test_ticker"""
import datetime as dt
import socket
import threading
import unittest
from unittest.mock import patch

import signlink
import ticker

NOW = dt.datetime(2026, 12, 21, 22, 0).astimezone()

# What the phone app sent for a red HELLO, letter shapes aside.
APP_HELLO = bytes.fromhex(
    "0000000f8004000000050000007bed0000000a0004000501140000000a0002ff0000f5"
    "0000000900030048540000000a0002ff0000f50000000900030045510000000a0002ff"
    "0000f5000000090003004c580000000a0002ff0000f5000000090003004c580000000a"
    "0002ff0000f5000000090003004f5b0000000a00070000c8d90000000800080010")


ADDR = "17:C9:93:5D:5A:A0"


def text(parts):
    return "".join(t for _, t in parts)


def state(**kw):
    s = {"generated": NOW.isoformat(),
         "weather": {"temp": 31},
         "nascar": {"rows": [
             {"label": "TRK", "when": "--", "net": ""},
             {"label": "CUP", "date": "Sun Feb 14", "time": "2:30 PM",
              "net": "FOX", "venue": "DAYTONA"},
             {"label": "XFN", "date": "Sat Feb 20", "time": "5:00 PM",
              "net": "CW", "venue": "ATLANTA"}]},
         "dirt": {"state": "standby", "track": "SEASON OVER"},
         "pihole": {"total": 9000, "pct": 23.4, "enabled": True},
         "jellyfin": {"playing": False},
         "services": {"down": []}}
    return {**s, **kw}


FORECAST = {"daily": {
    "time": ["2026-12-%d" % d for d in range(21, 28)],
    "weather_code": [3, 73, 0, 2, 61, 66, 45],
    "temperature_2m_max": [31.4, 28.6, 25, 30, 41, 33, 36],
    "temperature_2m_min": [20, 15, -4.2, 18, 33, 27, 29],
    "precipitation_probability_max": [10, 80, 0, 5, 65, 40, 20]}}
SHOW = {"playing": True, "paused": False, "title": "Severance", "sub": "S2E4",
        "streams": 2}


def live(**kw):
    names = ["* Kyle Larson #", "William Byron", "Ricky Stenhouse Jr.",
             "Joey Logano", "Chase Elliott", "Denny Hamlin"]
    f = {"run_type": 3, "race_id": 7, "series_id": 1, "flag_state": 1,
         "lap_number": 42, "laps_in_race": 267,
         "time_of_day_os": NOW.isoformat().replace("-05:00", ".0732524-05:00"),
         "vehicles": [{"running_position": i, "driver": {"full_name": n}}
                      for i, n in reversed(list(enumerate(names, 1)))]}
    return {**f, **kw}


class Cards(unittest.TestCase):
    def deck(self, now=NOW, forecast=FORECAST, alerts=None, **kw):
        return {n: text(p) for n, p, _ in
                ticker.cards(state(**kw), forecast, alerts, now)}

    def test_clock_always_fits(self):
        for h in range(24):
            for m in range(60):
                for temp in (None, -18, -5, 0, 31, 101):
                    parts = ticker.clock_parts(temp, NOW.replace(hour=h, minute=m))
                    self.assertEqual(len(signlink.layout(parts)), 6, parts)
        self.assertEqual(ticker.clock_parts(31, NOW),
                         [("white", "10:00 PM"), ("cyan", "31\u00b0")])

    def test_week(self):
        d = self.deck()
        self.assertEqual(d["weather"], "MON DEC 21    TODAY 31/20 CLOUDY    TUE 29/15 SNOW 80%    "
                                       "WED 25/-4 SUNNY    THU 30/18 PARTLY SUNNY    ")
        self.assertEqual(d["weather 2"], "FRI 41/33 RAIN 65%    SAT 33/27 ICE 40%    SUN 36/29 FOG    ")
        tomorrow = self.deck(now=NOW + dt.timedelta(hours=3), generated=(
            NOW + dt.timedelta(hours=3)).isoformat())["weather"]
        self.assertTrue(tomorrow.startswith("TUE DEC 22    TODAY 29/15"))

    def test_other_cards(self):
        d = self.deck(jellyfin=SHOW)
        self.assertEqual(d["playing"], "NOW PLAYING    SEVERANCE    S2E4    +1 MORE    ")
        self.assertEqual(d["pihole"], "PI-HOLE 23% BLOCKED TODAY    ")
        self.assertEqual(d["nascar"], "CUP AT DAYTONA    55 DAYS    SUN FEB 14 2:30 PM    FOX    ")
        self.assertNotIn("dirt", d)
        self.assertNotIn("playing", self.deck(jellyfin={**SHOW, "paused": True}))
        self.assertIn("RAINED OUT", self.deck(dirt={"state": "rained", "track": "Fonda"})["dirt"])

    def test_warnings(self):
        end = (NOW + dt.timedelta(hours=5)).isoformat()
        doc = {"ts": NOW.timestamp(), "alerts": [
            {"event": "Winter Storm Warning", "ends": end},
            {"event": "Winter Storm Warning", "ends": end},
            {"event": "Flood Watch", "ends": (NOW - dt.timedelta(hours=1)).isoformat()}]}
        self.assertEqual(self.deck(alerts=doc)["warning"], "WINTER STORM WARNING    ")
        self.assertNotIn("warning", self.deck(alerts={**doc, "ts": 0}))

    def test_missing_everything(self):
        self.assertEqual([c[0] for c in ticker.cards(None, None, None, NOW)], ["stale"])

    def test_race(self):
        key, parts = ticker.race_parts(live(), NOW)
        self.assertEqual(text(parts), "GREEN    CUP LAP 42/267    1 LARSON    2 BYRON    "
                                      "3 STENHOUSE JR.    4 LOGANO    5 ELLIOTT    ")
        won = text(ticker.race_parts(live(flag_state=4), NOW)[1])
        self.assertTrue(won.startswith("CHECKERED    CUP WINNER LARSON    2 BYRON"))
        old = (NOW - dt.timedelta(hours=1)).isoformat()
        for feed in (None, {}, live(flag_state=9), live(run_type=1),
                     live(vehicles=[]), live(time_of_day_os=old)):
            self.assertIsNone(ticker.race_parts(feed, NOW))


class Directing(unittest.TestCase):
    NOON = NOW.replace(hour=12, minute=0)

    def run_for(self, d, start, minutes, race=None, **kw):
        """What the sign was sent, in order."""
        sent, last = [], None
        for s in range(0, minutes * 60, 10):
            now = start + dt.timedelta(seconds=s)
            deck = ticker.cards(state(generated=now.isoformat(), **kw), FORECAST, None, now)
            key, parts, still = d.pick(now, 31, deck, race)
            if key != last:
                sent.append(text(parts))
                last = key
        return sent

    def test_clock_with_cards_between(self):
        got = self.run_for(ticker.Director(), self.NOON, 12)
        self.assertEqual(len(got), 12)
        starts = [g[:7] for g in got if not g.endswith("31\u00b0")]
        self.assertEqual(starts, ["MON DEC", "FRI 41/", "CUP AT ", "PI-HOLE"])
        self.assertEqual(got[1], "12:01 PM31\u00b0")

    def test_night_is_just_the_clock(self):
        got = self.run_for(ticker.Director(), NOW, 9)
        self.assertTrue(all(g.endswith("31\u00b0") for g in got), got)

    def test_news_interrupts_once(self):
        d = ticker.Director()
        self.run_for(d, self.NOON, 1)
        t = self.NOON + dt.timedelta(minutes=1)
        got = self.run_for(d, t, 2, jellyfin=SHOW)
        self.assertEqual([g[:11] for g in got], ["NOW PLAYING", "12:01 PM31\u00b0", "12:02 PM31\u00b0"])
        got = self.run_for(d, NOW, 2, services={"down": ["JELLYFIN"]})
        self.assertEqual(got[0], "DOWN: JELLYFIN    ")

    def test_race_keeps_the_clock_and_flags_are_instant(self):
        d = ticker.Director()
        race = ticker.race_parts(live(), NOW)
        got = self.run_for(d, self.NOON, 3, race=race)
        self.assertEqual([g[:5] for g in got], ["12:00", "GREEN", "GREEN"])
        t = self.NOON + dt.timedelta(minutes=1)
        k1 = d.pick(t, 31, [], race)[0]
        k2 = d.pick(t, 31, [], ticker.race_parts(live(flag_state=2), NOW))[0]
        self.assertNotEqual(k1, k2)


class Protocol(unittest.TestCase):
    def test_matches_the_app(self):
        _, body = signlink.encode(signlink.letters([("red", "HELLO")]), still=True)
        self.assertEqual(signlink.packet(5, body), APP_HELLO)

    def test_repeats_and_limits(self):
        shapes, _ = signlink.encode(signlink.letters([("red", "LL")]))
        self.assertEqual(shapes.count(signlink.glyph("L")), 2)
        items = signlink.letters([("red", "\u00e9" + "a" * 200)])
        self.assertEqual((chr(items[0][0]), chr(items[1][0]), len(items)), ("?", "A", 150))
        for body in signlink.encode(items):
            self.assertLess(len(signlink.packet(1, body)), 7280)

    def test_long_still_text_falls_back_to_letters(self):
        self.assertIsNone(signlink.layout([("red", "THIS IS TOO LONG")]))
        self.assertIsNone(signlink.layout([("red", "  ")]))

    def fake(self, refuse=False):
        ours, sign = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        got = []

        def run():
            buf = b""
            while p := sign.recv(1024):
                if p[0] == 2:
                    sign.send(b"\x03\xb9\x00")
                elif p[0] == 0x12:
                    sign.send(b"\x13")
                elif p[1] == 80:
                    self.assertLessEqual(len(p) - 3, 182)
                    buf += p[3:]
                elif p[4] in (1, 3):
                    if p[4] == 1:
                        buf = b""
                    else:
                        got.append(buf)
                    sign.send(b"\x1b\x4d\x00\x07" + bytes([2 if p[4] == 1 else 4])
                              + p[5:7] + bytes([refuse]) + p[7:9])
            sign.close()
        t = threading.Thread(target=run)
        t.start()
        return ours, got, t

    def test_whole_conversation(self):
        ours, got, t = self.fake()
        with patch.object(signlink, "_dial", return_value=ours):
            signlink.show(ADDR, [("red", "HELLO")])
        t.join(5)
        self.assertEqual(got[0], signlink.GREETING)
        self.assertEqual(got[-1], signlink.packet(5, signlink.encode(
            signlink.letters([("red", "HELLO")]))[1]))
        self.assertEqual(len(got), 5)

    def test_brightness_comes_before_the_text(self):
        ours, got, t = self.fake()
        with patch.object(signlink, "_dial", return_value=ours):
            signlink.show(ADDR, [("red", "HI")], brightness=10)
        t.join(5)
        self.assertEqual(got[3][15:], bytes.fromhex("00000008000e0a20"))
        self.assertEqual(len(got), 6)

    def test_refusal_is_an_error(self):
        ours, _, t = self.fake(refuse=True)
        with patch.object(signlink, "_dial", return_value=ours):
            with self.assertRaises(OSError):
                signlink.show(ADDR, [("red", "HI")], tries=1)
        t.join(5)

    def test_bad_address(self):
        with self.assertRaises(OSError):
            signlink.show("", [("red", "HI")])

    def test_tries_again_when_the_connection_fails(self):
        ours, got, t = self.fake()
        flaky = [signlink.SignError(38, "nope"), signlink.SignError(38, "nope"), ours]
        with patch.object(signlink, "_dial", side_effect=flaky), \
                patch.object(signlink.time, "sleep"):
            signlink.show(ADDR, [("red", "HI")])
        t.join(5)
        self.assertEqual(len(got), 5)
        with patch.object(signlink, "_dial", side_effect=signlink.SignError(38, "nope")) as dial, \
                patch.object(signlink.time, "sleep"), self.assertRaises(OSError):
            signlink.show(ADDR, [("red", "HI")])
        self.assertEqual(dial.call_count, 4)


if __name__ == "__main__":
    unittest.main()
