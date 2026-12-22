"""Offline checks for the LED sign ticker.  python3 -m unittest test_ticker"""
import datetime as dt
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import guest
import signlink
import signpage
import signweather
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


class Base(unittest.TestCase):
    def assertPicture(self, columns):
        self.assertEqual((len(columns), {len(c) for c in columns}), (96, {16}))
        self.assertTrue(any(d != signlink.DARK for c in columns for d in c))


class Cards(Base):
    def deck(self, now=NOW, forecast=FORECAST, alerts=None, **kw):
        return {n: text(p) for n, p, _ in
                ticker.cards(state(**kw), forecast, alerts, now)}

    def test_clock_always_fits(self):
        for h in range(24):
            for m in range(60):
                for temp in (None, -18, -5, 0, 31, 101):
                    parts = ticker.clock_parts(temp, NOW.replace(hour=h, minute=m))
                    self.assertPicture(signlink.layout(parts))
        self.assertEqual(ticker.clock_parts(31, NOW),
                         [("white", "10:00 PM"), ("cyan", "31\u00b0")])

    def test_three_days_at_a_time(self):
        d = self.deck()                              # 10 PM, so from tomorrow
        self.assertEqual(d["weather"], "TUE 29/15 SNOW 80%    WED 25/-4 SUNNY    "
                                       "THU 30/18 PARTLY SUNNY    ")
        self.assertEqual(d["weather 2"], "FRI 41/33 RAIN 65%    SAT 33/27 ICE 40%    "
                                         "SUN 36/29 FOG    ")
        noon = ticker.forecast_parts(FORECAST, NOW.replace(hour=12))
        self.assertTrue(text(noon[0]).startswith("MON 31/20 CLOUDY"))

    def test_forecast_pictures_fill_the_sign(self):
        codes = (0, 2, 3, 45, 61, 66, 73, 95)
        for hi, lo in ((8, 5), (31, 20), (72, 55), (101, 77), (-2, -18), (108, -10)):
            for i in range(len(codes)):
                doc = {"daily": {**FORECAST["daily"], "weather_code": (codes * 2)[i:i + 7],
                                 "temperature_2m_max": [hi] * 7,
                                 "temperature_2m_min": [lo] * 7}}
                for page in ticker.forecast_parts(doc, NOW):
                    self.assertPicture(page.columns)
                    self.assertIn(signweather.LOW, page.columns[-2] + page.columns[-3]
                                  + page.columns[-1])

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
        self.assertEqual(starts, ["MON 31/", "THU 30/", "CUP AT ", "PI-HOLE"])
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


class Extras(Base):
    NOON = NOW.replace(hour=12, minute=0)

    def test_countdowns(self):
        def say(name, date):
            return text(ticker.countdown_parts(name, date, NOW)).strip()
        self.assertEqual(say("Christmas", "2026-12-25"), "4 DAYS TO CHRISTMAS")
        self.assertEqual(say("Christmas", "2026-12-22"), "1 DAY TO CHRISTMAS")
        self.assertEqual(say("Christmas", "2026-12-21"), "CHRISTMAS IS TODAY!")
        self.assertEqual(say("Christmas", "2026-12-20"), "")
        sign = {"countdowns": [{"name": "C", "date": "2027-03-01"},
                               {"name": "GONE", "date": "2026-01-01"},
                               {"name": "B", "date": "2027-02-01"},
                               {"name": "A", "date": "2026-12-25"}]}
        got = [text(c[1]).strip() for c in ticker.countdown_cards(sign, NOW)]
        self.assertEqual(got, ["4 DAYS TO A", "42 DAYS TO B"])

    def test_countdown_pictures(self):
        for name in ("Christmas", "Finals", "Miami trip", "I"):
            self.assertPicture(ticker.countdown_parts(name, "2027-02-25", NOW).columns)
        long = ticker.countdown_parts("My very long vacation", "2027-12-25", NOW)
        self.assertFalse(hasattr(long, "columns"))

    def test_message_shows_at_any_hour_and_ends(self):
        for start in (self.NOON, NOW):
            d, got, last = ticker.Director(), [], None
            msg = {"text": "DINNER", "color": "red", "sent": start.timestamp(),
                   "until": start.timestamp() + 300}
            for s in range(0, 420, 10):
                key, parts, still = d.pick(start + dt.timedelta(seconds=s), 31, [], None, msg)
                if key != last:
                    got.append(text(parts).strip()[:6])
                    last = key
            self.assertEqual([g == "DINNER" for g in got],
                             [True, False, True, False, False], got)

    def test_panel_page(self):
        with tempfile.TemporaryDirectory() as d, patch.object(signpage, "DATA_DIR", d), \
                patch.object(signpage, "SIGN", os.path.join(d, "sign.json")):
            self.assertEqual(signpage.handle({"do": "message", "stay": "0", "color": "red",
                                              "text": "Don\u2019t forget \U0001f996 <b>"}), "")
            m = signpage.load()["message"]
            self.assertEqual((m["text"], m["color"]), ("DON'T FORGET <B>", "red"))
            self.assertGreater(m["until"], time.time() + 1e8)
            self.assertIn("DON&#x27;T FORGET &lt;B&gt;", signpage.page())
            self.assertIn("emoji", signpage.handle({"do": "message", "text": "\U0001f996"}))
            self.assertEqual(signpage.handle({"do": "clear"}), "")
            self.assertIsNone(signpage.load()["message"])
            day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
            for _ in range(2):
                self.assertEqual(signpage.handle({"do": "countdown", "name": "Trip", "date": day}), "")
            self.assertEqual(len(signpage.load()["countdowns"]), 1)
            self.assertIn("3 days", signpage.page())
            for bad in ({"name": "x", "date": "2020-01-01"}, {"name": "x", "date": "?"},
                        {"name": " ", "date": day}):
                self.assertTrue(signpage.handle({"do": "countdown", **bad}))
            signpage.handle({"do": "remove", "name": "TRIP"})
            self.assertEqual(signpage.load()["countdowns"], [])
            self.assertNotIn("{{", signpage.page())


class Guests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod, name, value in (
                (signpage, "DATA_DIR", tmp.name),
                (signpage, "SIGN", os.path.join(tmp.name, "sign.json")),
                (guest, "GUESTS", os.path.join(tmp.name, "guests.json"))):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(guest.add("Sam"), "")
        self.token = guest.guests()[0]["token"]
        self.noon = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))

    def send(self, text_="hi", at=None, **kw):
        return guest.send(self.token, {"text": text_, **kw}, at or self.noon)

    def test_sends_with_limits(self):
        self.assertEqual(self.send("x" * 200, stay="0", color="nope"), "")
        m = signpage.load()["message"]
        self.assertEqual((len(m["text"]), m["color"], m["from"]), (60, "white", "Sam"))
        self.assertEqual(m["until"] - m["sent"], 300)
        for _ in range(30):                     # no cooldown
            self.assertEqual(self.send(), "")

    def test_night(self):
        late = self.noon + 11 * 3600
        self.assertIn("asleep", self.send(at=late))
        guest.set_night("Sam", True)
        self.assertEqual(self.send(at=late), "")

    def test_turned_off_and_duplicates(self):
        self.assertTrue(guest.add("sam"))
        guest.remove("Sam")
        self.assertIn("turned off", self.send())
        self.assertIsNone(guest.find(self.token))

    def test_private(self):
        self.assertGreaterEqual(len(self.token), 32)
        self.assertEqual(os.stat(guest.GUESTS).st_mode & 0o077, 0)
        self.send()
        with open(signpage.SIGN) as f:          # nginx serves this one
            self.assertNotIn(self.token, f.read())

    def test_over_http(self):
        srv = guest.ThreadingHTTPServer(("127.0.0.1", 0), guest.Handler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def ask(method, path, body=None, headers={}):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            c.request(method, path, body, headers)
            r = c.getresponse()
            out = r.status, r.read().decode(), r.getheader("Location")
            c.close()
            return out
        ok = "/" + self.token
        self.assertEqual(ask("GET", ok)[0], 200)
        for path in ("/", "/sign", "/gallery", "/guests.json", "/../guests.json",
                     ok[:-1], ok + "/x", "/" + "A" * 32):
            self.assertEqual(ask("GET", path)[0], 404, path)
        self.assertEqual(ask("POST", "/" + "A" * 32, "text=hi")[0], 404)
        self.assertEqual(ask("POST", ok, "x" * 5000)[0], 413)
        self.assertEqual(ask("POST", ok, "text=")[0], 400)
        guest.set_night("Sam", True)
        self.assertEqual(ask("POST", ok, "text=love+you"), (303, "", ok + "?sent"))
        self.assertEqual(signpage.load()["message"]["text"], "LOVE YOU")
        self.assertIn("Sent!", ask("GET", ok + "?sent")[1])
        pv = json.loads(ask("GET", ok + "/preview?text=hi&do=countdown&name=x&date=2030-01-01")[1])
        self.assertEqual((pv["still"], pv["width"] <= 96), (True, True))
        self.assertEqual(ask("GET", "/" + "A" * 32 + "/preview?text=hi")[0], 404)
        self.assertEqual(ask("POST", ok + "/preview", "text=hi")[0], 404)

    def test_preview_is_what_gets_sent(self):
        for words in ("Dinner!", "Pick up milk on the way home please", "It\u2019s 5:30"):
            pv = json.loads(signpage.preview({"do": "message", "text": words, "color": "red"}))
            parts = [("red", signpage.tidy(words, 90) + ticker.GAP)]
            columns, shapes = signlink.arrange(parts, True)
            self.assertEqual(pv["still"], bool(columns))
            if columns:
                seen = [[signlink.DARK] * 16 for _ in range(96)]
                for s in pv["shapes"]:
                    for y, row in enumerate(s["rows"]):
                        for x, d in enumerate(row):
                            if d == "1":
                                seen[x][y] = tuple(bytes.fromhex(s["color"][1:]))
                self.assertEqual(seen, columns)
            else:
                self.assertEqual([s["rows"] for s in pv["shapes"]],
                                 [r for rgb, r in shapes if any(rgb)])
        self.assertEqual(json.loads(signpage.preview({"text": "\U0001f996"})), {"shapes": []})
        self.assertEqual(json.loads(signpage.preview({"do": "countdown", "name": "x", "date": ""})),
                         {"shapes": []})

    def test_owner_page(self):
        with patch.object(guest, "address", return_value="https://pi.example.ts.net"):
            self.assertIn("https://pi.example.ts.net/" + self.token, signpage.page())
        with patch.object(guest, "address", return_value=""):
            self.assertNotIn(self.token, signpage.page())
        self.assertEqual(signpage.handle({"do": "unguest", "name": "Sam"}), "")
        self.assertEqual(guest.guests(), [])


class Protocol(Base):
    def test_matches_the_app(self):
        items = [(ord(c), (255, 0, 0), bytes(32)) for c in "HELLO"]
        shapes, body = signlink.encode(items, still=True)
        self.assertEqual(signlink.packet(5, body), APP_HELLO)
        self.assertEqual(len(shapes), 9 + 5 * 47)   # the second L is sent too

    def test_gaps_come_out_as_asked(self):
        """Lay shapes out the way the sign was seen to, and measure."""
        for slim in (True, False):
            for text_, gap in (("HH", signlink.LETTER), ("H H", signlink.WORD),
                               ("H    H", signlink.SECTION)):
                dots, first = "", True
                for rgb, rows in signlink.compose([("red", text_)], slim):
                    dots += ("" if first else "0") + (
                        rows[0] if any(rgb) else "0" * len(rows[0]))
                    first = False
                inner = dots.strip("0").replace("11001100", "")
                self.assertIn("1" + "0" * gap + "1", dots, (text_, slim, inner))
        for gap in range(3, 97):
            self.assertEqual(signlink.width(signlink._spacer(gap)) + 2, gap)

    def test_no_shape_has_blank_edges_or_is_too_wide(self):
        everything = "".join(signlink.GLYPHS)
        for slim in (True, False):
            for _, rows in signlink.compose([("red", everything)], slim):
                self.assertLessEqual(len(rows[0]), 16)
                self.assertTrue(any(r[0] == "1" for r in rows))
                self.assertTrue(any(r[-1] == "1" for r in rows))

    def test_cards_fit_the_sign(self):
        worst = {"daily": {**FORECAST["daily"], "weather_code": [95] * 7,
                           "temperature_2m_max": [101] * 7,
                           "temperature_2m_min": [-10] * 7,
                           "precipitation_probability_max": [100] * 7}}
        decks = [p for _, p, _ in ticker.cards(state(jellyfin=SHOW), worst, None, NOW)]
        for parts in decks + [ticker.race_parts(live(), NOW)[1]]:
            items = signlink._items(signlink.compose(parts))
            self.assertLess(len(items), 150, text(parts))
            for body in signlink.encode(items):
                self.assertLess(len(signlink.packet(1, body)), 7280)

    def test_emoji(self):
        for c, art in signlink.EMOJI.items():
            for rgb, rows in art:
                self.assertEqual((len(rows), len({len(r) for r in rows})), (16, 1), c)
                self.assertLessEqual(len(rows[0]), 16, c)
                self.assertTrue(any(r[0] == "1" for r in rows) and any(r[-1] == "1" for r in rows), c)
            self.assertEqual(signpage.tidy("a" + c + "\ufe0f", 9), "A" + c)
        self.assertEqual(signpage.tidy("\U0001f44d\U0001f3fd", 9), "\U0001f44d")   # skin tone
        heart = signlink.EMOJI["\u2764"]
        self.assertEqual(signlink.compose([("white", "\u2764")]), heart)
        both = signlink.compose([("white", "A\u2764B")])
        self.assertEqual([len(r[0]) for _, r in both], [6, 1, 15, 1, 6])
        self.assertEqual(both[2], heart[0])
        still = signlink.arrange([("white", "HI \u2764    ")], True)[0]
        self.assertPicture(still)
        self.assertGreater(len({d for c in still for d in c}), 3)       # shaded
        self.assertEqual(set(signlink.COLOR), set(signlink.EMOJI))
        for c, (palette, rows) in signlink.COLOR.items():
            self.assertEqual((len(rows), len({len(r) for r in rows})), (16, 1), c)
            self.assertLessEqual(set("".join(rows)) - {"."}, set(palette), c)

    def test_long_still_text_does_not_fit(self):
        self.assertIsNone(signlink.layout([("red", "THIS IS TOO LONG")]))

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
        self.assertEqual(len(got), 5)

    def test_brightness_comes_before_the_text(self):
        ours, got, t = self.fake()
        with patch.object(signlink, "_dial", return_value=ours):
            signlink.show(ADDR, [("red", "HI")], brightness=10)
        t.join(5)
        self.assertEqual(got[3][15:], bytes.fromhex("00000008000e0a20"))
        self.assertEqual(len(got), 6)

    def test_picture_format(self):
        """The bytes behind the picture that was photographed working."""
        body = signlink.program([signlink.blank(95) + [[(1, 2, 3)] * 16]])
        self.assertEqual(body[:9].hex(), "00000009000b000115")
        self.assertEqual(body[9:20].hex(), "0000120c00600060001018")
        self.assertEqual(len(body), 9 + 4620 + 10 + 8)
        self.assertEqual(body[20 + 95 * 3:20 + 96 * 3], b"\x01\x02\x03")

    def test_long_uploads_wait_for_the_buffer(self):
        ours, sign = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        data = signlink.packet(4, bytes(range(256)) * 100)
        got = bytearray()

        def run():
            while p := sign.recv(1024):
                if p[1] == 80:
                    got.extend(p[3:])
                    if len(got) % 7280 == 0:
                        sign.send(b"\x1b\x4d\x00\x0a\xff" + bytes(4)
                                  + len(got).to_bytes(4, "big"))
                else:
                    sign.send(b"\x1b\x4d\x00\x07" + bytes([{1: 2, 3: 4}[p[4]]])
                              + p[5:7] + b"\0" + p[7:9])
            sign.close()
        t = threading.Thread(target=run)
        t.start()
        signlink.Link(ours).upload(data)
        ours.close()
        t.join(5)
        self.assertEqual(bytes(got), data)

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
