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


def text(parts):
    return "".join(t for _, t in parts)


def state(**kw):
    s = {"generated": NOW.isoformat(),
         "nascar": {"rows": [
             {"label": "TRK", "when": "--", "net": ""},
             {"label": "CUP", "date": "Sun Feb 14", "time": "2:30 PM",
              "net": "FOX", "venue": "DAYTONA"},
             {"label": "XFN", "date": "Sat Feb 20", "time": "5:00 PM",
              "net": "CW", "venue": "ATLANTA"}]},
         "dirt": {"state": "standby", "track": "FONDA", "countdown": "5D 3H",
                  "label": "TO GATES", "status": "OK"},
         "services": {"down": []}}
    return {**s, **kw}


def live(**kw):
    names = ["* Kyle Larson #", "William Byron", "Ricky Stenhouse Jr.",
             "Joey Logano", "Chase Elliott", "Denny Hamlin"]
    f = {"run_type": 3, "race_id": 7, "series_id": 1, "flag_state": 1,
         "lap_number": 42, "laps_in_race": 267,
         "time_of_day_os": NOW.isoformat().replace("-05:00", ".0732524-05:00"),
         "vehicles": [{"running_position": i, "driver": {"full_name": n}}
                      for i, n in reversed(list(enumerate(names, 1)))]}
    return {**f, **kw}


class Messages(unittest.TestCase):
    def test_race(self):
        key, parts = ticker.compose(state(), live(), NOW)
        self.assertEqual(text(parts), "GREEN  CUP LAP 42/267  1 LARSON  2 BYRON  "
                                      "3 STENHOUSE JR.  4 LOGANO  5 ELLIOTT  ")
        self.assertEqual(parts[0][0], "green")

    def test_caution_is_new_news_but_a_lap_waits(self):
        k1, p1 = ticker.compose(state(), live(), NOW)
        k2, p2 = ticker.compose(state(), live(lap_number=43), NOW)
        k3, p3 = ticker.compose(state(), live(flag_state=2), NOW)
        self.assertFalse(ticker.due((k1, p1, 100), k2, p2, 110))
        self.assertTrue(ticker.due((k1, p1, 100), k2, p2, 146))
        self.assertTrue(ticker.due((k1, p1, 100), k3, p3, 101))
        self.assertFalse(ticker.due((k1, p1, 0), k1, p1, 9999))

    def test_checkered(self):
        parts = ticker.compose(state(), live(flag_state=4), NOW)[1]
        self.assertTrue(text(parts).startswith("CHECKERED  CUP WINNER LARSON  2 BYRON"))

    def test_not_a_race(self):
        old = (NOW - dt.timedelta(hours=1)).isoformat()
        for feed in (None, {}, live(flag_state=9), live(run_type=1),
                     live(vehicles=[]), live(time_of_day_os=old)):
            self.assertIn("DAYTONA", text(ticker.compose(state(), feed, NOW)[1]))

    def test_countdown_crosses_new_year(self):
        self.assertEqual(text(ticker.compose(state(), None, NOW)[1]),
                         "CUP AT DAYTONA  55 DAYS  SUN FEB 14 2:30 PM  FOX  "
                         "FONDA  5D 3H TO GATES  ")

    def test_outage_goes_first_and_sends_at_once(self):
        k1, p1 = ticker.compose(state(), live(), NOW)
        k2, p2 = ticker.compose(state(services={"down": ["JELLYFIN"]}), live(), NOW)
        self.assertEqual(p2[0], ("red", "DOWN: JELLYFIN   "))
        self.assertIn("LAP 42", text(p2))
        self.assertTrue(ticker.due((k1, p1, 0), k2, p2, 1))

    def test_rainout_and_empty_and_stale(self):
        rain = state(dirt={"state": "rained", "track": "FONDA"})
        self.assertIn("FONDA RAINED OUT", text(ticker.compose(rain, None, NOW)[1]))
        bare = state(nascar={}, dirt={}, services={"offline": True})
        self.assertIn("NO RACES", text(ticker.compose(bare, None, NOW)[1]))
        stuck = state(generated=(NOW - dt.timedelta(hours=2)).isoformat())
        self.assertIn("NOT UPDATING", text(ticker.compose(stuck, None, NOW)[1]))
        self.assertIn("NOT UPDATING", text(ticker.compose(None, None, NOW)[1]))


class Protocol(unittest.TestCase):
    def test_matches_the_app(self):
        msg, colors = signlink.flatten([("red", "HELLO")])
        body = signlink.words(msg, colors, still=True)
        self.assertEqual(signlink.packet(5, body), APP_HELLO)

    def test_repeats_and_limits(self):
        self.assertEqual(signlink.shapes("LL").count(signlink.glyph("L")), 2)
        msg, colors = signlink.flatten([("red", "é" + "A" * 200)])
        self.assertEqual((msg[0], len(msg), len(colors)), ("?", 150, 150))
        for body in (signlink.shapes(msg), signlink.words(msg, colors)):
            self.assertLess(len(signlink.packet(1, body)), 7280)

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
            signlink.show("x", [("red", "HELLO")], still=True)
        t.join(5)
        self.assertEqual(got[0], signlink.GREETING)
        self.assertEqual(got[-1], APP_HELLO)
        self.assertEqual(len(got), 5)

    def test_refusal_is_an_error(self):
        ours, _, t = self.fake(refuse=True)
        with patch.object(signlink, "_dial", return_value=ours):
            with self.assertRaises(OSError):
                signlink.show("x", [("red", "HI")])
        t.join(5)

    def test_bad_address(self):
        with self.assertRaises(OSError):
            signlink._dial("")


if __name__ == "__main__":
    unittest.main()
