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
import signpages
import signpage
import signrain
import signsky
import signsplit
import signstocks
import signtimer
import signweather
import sundown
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
ALL = {**ticker.settings(None), "always": ["pihole", "nascar", "dirt"], "cards": {k: True for k, _, _ in ticker.CARDS}}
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
                ticker.cards(state(**kw), forecast, alerts, now, conf=ALL)}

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
        for hour in (0, 12):                         # never today: that's with the weather now
            page = ticker.forecast_parts(FORECAST, NOW.replace(hour=hour))[0]
            self.assertTrue(text(page).startswith("TUE 29/15 SNOW"))

    def test_weather_types_itself_out_every_other_time(self):
        import signterm
        base = {"temp": 31, "feels": 24, "wind": 12, "wind_dir": 270, "high": 36, "low": 22}
        for code in (0, 1, 2, 3, 45, 56, 63, 73, 95, 99, 42):
            for dark, font in ((False, "vga"), (True, "vga"), (False, "sign")):
                for temp in (-24, 7, 104):
                    line = signterm.line({**base, "temp": temp, "feels": temp - 9, "code": code}, dark, font)
                    self.assertLess(max(len(rows[0]) for _, rows in line.shapes), 17)
                    self.assertLess(len(line.shapes), signlink.MAX_SHAPES)
                    self.assertLess(sum(map(len, signlink.encode(signlink._items(line.shapes)))), signlink.BUFFER)
                    self.assertFalse(signlink.preview(line)["still"])
                    self.assertEqual({len(f) for f in line.prompt.frames}, {96})
                    self.assertNotEqual(*line.prompt.frames)                 # the cursor blinks
        self.assertIsNone(signterm.line({"temp": 5}))
        # No letter is split between two shapes, which would leave a gap in it.
        got = signterm.shapes(signterm.lettering("LIGHT SNOW", (9, 9, 9)))
        self.assertLessEqual(signlink.width(got[:-len(signlink._spacer(signlink.SECTION))]), 80 + 2)
        inked = lambda shapes: sum(row.count("1") for c, rows in shapes if any(c) for row in rows)
        self.assertEqual(inked(got), sum(dot != signlink.DARK for col in signterm.lettering("LIGHT SNOW", (9, 9, 9)) for dot in col))

        noon = NOW.replace(hour=12)
        deck = [("now", ticker.now_parts({**base, "code": 71}, noon), None)]
        for look, typed in (("both", [True, False, True]), ("typed", [True] * 3), ("modern", [False] * 3)):
            conf, d, seen, told = {**ticker.settings(None), "look": look}, ticker.Director(), [], []
            for t in range(0, 1200, 5):
                at = noon + dt.timedelta(seconds=t)
                n = ticker.Now([("white", "12:00")], deck, None, {}, conf, None)
                pick, parts, _ = ticker.choose(n, at, d)
                if pick[0] != "card":
                    continue
                if not seen or seen[-1][0] != pick[2]:
                    seen.append((pick[2], []))
                if not seen[-1][1] or seen[-1][1][-1][0] != pick[-1]:
                    seen[-1][1].append((pick[-1], at.timestamp()))
                said = ticker.companion(pick, n, at.timestamp(), d.done)
                told.append((pick[2], said["look"], said["after"]))
            for (began, sides), want in zip(seen, typed):
                if want:                                                     # scrolls by, then waits with a cursor
                    self.assertEqual([k for k, _ in sides], ["typed", "prompt"])
                    after = {(x, a) for b, x, a in told if b == began}
                    self.assertEqual(len(after), 1)
                    (style, done), = after
                    self.assertEqual(style, "typed")
                    self.assertTrue(15 < done - began < 40)
                    self.assertTrue(0 <= sides[1][1] - done < 6)
                else:
                    self.assertNotIn("typed", [k for k, _ in sides])
                    self.assertEqual({(x, a) for b, x, a in told if b == began}, {("", 0)})
        # The page has a choice of each for the sign alone. Before one is made it goes by the Pixoo's.
        with tempfile.TemporaryDirectory() as tmp, patch.object(signpage, "SIGN", os.path.join(tmp, "sign.json")), \
                patch.object(signpage, "DATA_DIR", tmp), patch.object(ticker, "DATA_DIR", tmp):
            conf = lambda: ticker.settings(signpage.load())
            self.assertEqual((ticker.weather_look(conf()), conf()["typeface"]), ("both", "vga"))
            with open(os.path.join(tmp, "screens.json"), "w") as f:
                json.dump({"weather_look": "typed"}, f)
            self.assertEqual(ticker.weather_look(conf()), "typed")
            self.assertEqual(signpage.handle({"do": "settings", "look": "modern", "typeface": "sign"}), "")
            self.assertEqual((ticker.weather_look(conf()), conf()["typeface"]), ("modern", "sign"))
            signpage.handle({"do": "settings", "look": "?", "typeface": "?"})
            self.assertEqual((ticker.weather_look(conf()), conf()["typeface"]), ("modern", "sign"))
            page = signpage.page()
            self.assertIn('name="look"', page)
            self.assertIn('name="typeface"', page)
        # Too dim for all that: small red letters, as ever.
        conf = {**ticker.settings(None), "look": "typed", "day": 3}
        self.assertEqual(ticker.Director().typing("now", ticker.dim(deck[0][1]), 5, conf), 0)

    def test_todays_high_and_low_are_with_the_weather_now(self):
        noon = NOW.replace(hour=12)
        for temp in (-24, -4, 7, 44, 101):
            for high, low in ((54, 30), (8, 5), (101, 77), (-2, -18), (108, -10)):
                wx = {"temp": temp, "feels": temp, "wind": 12, "wind_dir": 225, "code": 73, "high": high, "low": low}
                then = ticker.now_parts(wx, noon).then
                self.assertIn("TODAY HIGH %d LOW %d" % (high, low), text(then))
                for f in then.frames:
                    self.assertPicture(f)
        self.assertFalse(hasattr(ticker.now_parts(wx, noon.replace(hour=21)), "then"))      # today is mostly over
        self.assertFalse(hasattr(ticker.now_parts({**wx, "high": None}, noon), "then"))
        # Halfway through its time, whichever way it came up. The Pixoo stays put.
        parts, conf = ticker.now_parts(wx, noon), ticker.settings(None)
        n = ticker.Now([], [], None, {}, conf, None)
        for kind in ("card", "show"):
            pick = (kind, "now", 1000.0), parts, False
            self.assertEqual(ticker.second_half(pick, conf, 1020), pick)
            key, other, _ = ticker.second_half(pick, conf, 1030)
            self.assertIs(other, parts.then)
            self.assertNotEqual(key, pick[0])
            self.assertEqual(ticker.companion(key, n, 1030)["id"], ticker.companion(pick[0], n, 1020)["id"])
        plain = ("card", "stocks", 1000.0), [("white", "X")], False
        self.assertEqual(ticker.second_half(plain, conf, 1050), plain)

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

    def test_watches_are_small_and_wait_their_turn(self):
        def cards(*events, hours=5):
            end = (NOW + dt.timedelta(hours=hours)).isoformat()
            doc = {"ts": NOW.timestamp(), "alerts": [{"event": e, "ends": end} for e in events]}
            return {n: (p, news) for n, p, news in ticker.cards(state(), FORECAST, doc, NOW,
                                                                conf={**ALL, "split": {}})}
        got = cards("Winter Storm Watch", "Flood Watch", "Wind Advisory", "High Wind Warning")
        self.assertEqual(text(got["warning"][0]), "HIGH WIND WARNING    ")
        self.assertEqual([k for k in got if k.startswith("watch")], ["watch 1", "watch 2", "watch 3"])
        self.assertIsNone(got["watch 1"][1])                      # doesn't interrupt
        self.assertEqual(ticker.label(("card", "watch 2")), "Watches and advisories")
        for big in ("Flash Flood Warning", "Extreme Fire Danger", "Civil Emergency Message"):
            self.assertIn("warning", cards(big))
        self.assertIn("warning", cards("Tornado Watch"))          # too serious to be small
        self.assertNotIn("watch 1", cards("Tornado Watch"))
        for name in ("Winter Storm", "Flood", "Severe Thunderstorm", "Extreme Cold", "High Wind",
                     "Lake Effect Snow", "Lakeshore Flood", "Fire Weather", "Tropical Storm"):
            for hours in (1, 30, 40):
                for kind in (" Watch", " Advisory"):
                    parts = cards(name + kind, hours=hours)["watch 1"][0]
                    self.assertPicture(signlink.arrange(parts)[0])
        parts = ticker.watch_parts("SOME VERY LONG KIND OF THING WATCH", None, NOW)
        self.assertGreater(signlink.travel(parts), 96)            # scrolls instead

    def test_news(self):
        def one(title, now=NOW, age=0, more=(), source="AP"):
            doc = {"ts": NOW.timestamp() - age, "items": [{"source": source, "title": title}, *more]}
            return ticker.news_parts(doc, now)
        self.assertEqual(text(one("Mayor\u2019s plan \u2014 it\u2019s \u201cdone\u201d")),
                         "AP: MAYOR'S PLAN - IT'S \"DONE\"    ")
        long = text(one("Word " * 60))
        self.assertLessEqual(len(long), 100)
        self.assertTrue(long.strip().endswith("WORD..."))
        self.assertLessEqual(len(signlink.arrange(one("W" * 300))[1]), signlink.MAX_SHAPES)
        self.assertEqual(one("Old", age=4 * 3600), [])
        for bad in (None, {}, {"items": []}, {"ts": NOW.timestamp(), "items": [{}]}):
            self.assertEqual(ticker.news_parts(bad, NOW), [])
        more = [{"source": "B", "title": "Two"}, {"source": "C", "title": "Three"}]
        seen = {text(one("One", NOW + dt.timedelta(minutes=m), more=more)) for m in range(3)}
        self.assertEqual(len(seen), 3)
        got = ticker.cards(state(), FORECAST, None, NOW, conf=ALL,
                           news={"ts": NOW.timestamp(), "items": more})
        self.assertIn(("news", None), [(n, news) for n, _, news in got])      # never interrupts

    def test_missing_everything(self):
        self.assertEqual([c[0] for c in ticker.cards(None, None, None, NOW, conf=ALL)], ["stale"])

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
            deck = ticker.cards(state(generated=now.isoformat(), **kw), FORECAST, None, now, conf=ALL)
            key, parts, still = d.pick(now, ticker.clock_parts(31, now), deck, race, conf=ALL)
            if key != last:
                sent.append(text(parts))
                last = key
        return sent

    def test_clock_with_cards_between(self):
        got = self.run_for(ticker.Director(), self.NOON, 12)
        self.assertEqual(len(got), 12)
        starts = [g[:7] for g in got if not g.endswith("31\u00b0")]
        self.assertEqual(starts, ["TUE 29/", "FRI 41/", "CUP AT ", "PI-HOLE"])
        self.assertEqual(got[1], "12:01 PM31\u00b0")

    def test_night_is_just_the_clock(self):
        got = self.run_for(ticker.Director(), NOW, 9)
        self.assertTrue(all(g.endswith("31\u00b0") for g in got), got)

    def test_news_interrupts_once(self):
        d = ticker.Director()
        self.run_for(d, self.NOON, 1)
        t = self.NOON + dt.timedelta(minutes=1)
        got = self.run_for(d, t, 2, jellyfin=SHOW)
        self.assertEqual([g[:11] for g in got], ["NOW PLAYING", "12:02 PM31\u00b0"])
        got = self.run_for(d, NOW, 2, services={"down": ["JELLYFIN"]})
        self.assertEqual(got[0], "DOWN: JELLYFIN    ")

    def test_race_keeps_the_clock_and_flags_are_instant(self):
        d = ticker.Director()
        race = ticker.race_parts(live(), NOW)
        got = self.run_for(d, self.NOON, 3, race=race)
        self.assertEqual([g[:5] for g in got], ["12:00", "GREEN", "GREEN"])
        t = self.NOON + dt.timedelta(minutes=1)
        k1 = d.pick(t, ticker.clock_parts(31, t), [], race)[0]
        k2 = d.pick(t, ticker.clock_parts(31, t), [], ticker.race_parts(live(flag_state=2), NOW))[0]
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
                key, parts, still = d.pick(start + dt.timedelta(seconds=s), ticker.clock_parts(31, start + dt.timedelta(seconds=s)), [], None, [msg])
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
            m = signpage.load()["messages"][-1]
            self.assertEqual((m["text"], m["color"]), ("DON'T FORGET <B>", "red"))
            self.assertGreater(m["until"], time.time() + 1e8)
            self.assertIn("DON&#x27;T FORGET &lt;B&gt;", signpage.page())
            self.assertIn("emoji", signpage.handle({"do": "message", "text": "\U0001f996"}))
            self.assertEqual(signpage.handle({"do": "clear"}), "")
            self.assertEqual(signpage.load()["messages"], [])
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


class Settings(Base):
    NOON = NOW.replace(hour=12, minute=0)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod, name, value in ((signpage, "DATA_DIR", tmp.name), (ticker, "DATA_DIR", tmp.name),
                                 (signpage, "SIGN", os.path.join(tmp.name, "sign.json"))):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_defaults_and_nonsense(self):
        s = ticker.settings(None)
        self.assertEqual([k for k, on in s["cards"].items() if on],
                         ["now", "weather", "soon", "freeze", "warning", "watch", "power", "playing", "stocks", "news", "countdown", "outage",
                          "agenda", "chore", "inside", "pi", "holiday"])
        bad = ticker.settings({"settings": {"day": 900, "night": "x", "clock": 0, "cards": None,
                                            "secs": {"now": 9999, "stocks": "x"}}})
        self.assertEqual((bad["day"], bad["night"], bad["clock"]), (100, 10, 10))
        self.assertEqual((bad["secs"]["now"], bad["secs"]["stocks"]), (300, 60))
        self.assertEqual((s["clock"], ticker.settings({"settings": {"every": 5}})["clock"]), (120, 240))

    def test_saving_keeps_everything_else(self):
        signpage.handle({"do": "message", "text": "hi"})
        self.assertEqual(signpage.handle({"do": "settings", "day": "0", "night": "55", "clock": "300", "t_now": "90",
                                          "c_now": "on", "animate": "on", **{
                                              "t_" + k: "60" for k, _, _ in ticker.CARDS if k not in ("now", "soon")}}), "")
        d = signpage.load()
        self.assertEqual(d["messages"][0]["text"], "HI")
        s = ticker.settings(d)
        self.assertEqual((s["day"], s["night"], s["clock"], s["animate"]), (0, 55, 300, True))
        self.assertEqual((s["secs"]["now"], s["secs"]["stocks"]), (90, 60))
        self.assertIn("1 min 30 sec", signpage.page())
        self.assertEqual([k for k, on in s["cards"].items() if on], ["now", "soon"])   # soon: wasn't on the page
        self.assertIn("55%", signpage.page())
        self.assertNotIn("{{", signpage.page())

    def test_every_card_previews(self):
        got = json.loads(signpage.cards_now())
        self.assertEqual(got.pop("pps"), 20)
        self.assertEqual(set(got), {"clock", "split", "message"} | {k for k, _, _ in ticker.CARDS})
        for key, p in got.items():
            self.assertTrue(p["shapes"], key)

    def test_colors(self):
        everything = {"k_" + k: "#010203" for k in ticker.SLOTS}
        self.assertEqual(signpage.handle({"do": "settings", **everything}), "")
        ink = ticker.Ink(ticker.settings(signpage.load())["colors"])
        self.assertEqual(set(ink.picked), set(ticker.SLOTS))

        def used(parts):
            columns, shapes = signlink.arrange(parts, True)
            return {dot for c in columns for dot in c} if columns else {rgb for rgb, _ in shapes}
        plain = ticker.samples(NOW)
        for slot in ticker.SLOTS:                 # each really changes its card
            one, card = ticker.Ink({slot: "#010203"}), slot.split(".")[0]
            if card == "clock":
                got = ticker.clock_parts(31, NOW, "SNOW", one)
            else:
                got = ticker.samples(NOW, one)[card]
                self.assertNotIn((1, 2, 3), used(plain[card]), slot)
            self.assertIn((1, 2, 3), used(got), slot)
        self.assertEqual(ticker.Ink({"clock.time": "#000000", "clock.temp": "red",
                                     "x": "#111111"}).picked, {})
        signpage.handle({"do": "settings"})
        self.assertEqual(ticker.settings(signpage.load())["colors"], {})

    def test_custom_message_color(self):
        for color, own, want in (("custom", "#FF69B4", "#ff69b4"), ("custom", "#000000", "white"),
                                 ("custom", "nope", "white"), ("red", "#ff69b4", "red")):
            signpage.handle({"do": "message", "text": "hi", "color": color, "custom": own})
            self.assertEqual(signpage.load()["messages"][-1]["color"], want)
        self.assertEqual(signlink.rgb_of("#ff69b4"), (255, 105, 180))

    def test_switched_off_cards_stay_off(self):
        on = {"cards": {**{k: False for k, _, _ in ticker.CARDS}, "countdown": True}}
        sign = {"countdowns": [{"name": "A", "date": "2027-01-01"}, {"name": "B", "date": "2027-02-01"}]}
        names = [c[0] for c in ticker.cards(state(jellyfin=SHOW), FORECAST, None, NOW,
                                            conf=on, sign=sign)]
        self.assertEqual(names, ["countdown 1", "countdown 2"])

    def watch(self, d, start, seconds, conf, **kw):
        """[(first letters, how long it stayed)]"""
        out = []
        for s in range(0, seconds, 10):
            t = start + dt.timedelta(seconds=s)
            deck = ticker.cards(state(generated=t.isoformat(), **kw), FORECAST, None, t, conf=conf)
            key, parts, _ = d.pick(t, ticker.clock_parts(31, t), deck, None, conf=conf)
            name = key[1] if key[0] != "clock" else "clock"
            if out and out[-1][0] == name:
                out[-1][1] += 10
            else:
                out.append([name, 10])
        return [tuple(x) for x in out]

    def test_each_card_has_its_own_time(self):
        on = {k: k in ("weather", "weather 2") for k, _, _ in ticker.CARDS}
        conf = {**ticker.settings({"settings": {"clock": 30, "secs": {"weather": 90, "weather 2": 10}}}),
                "cards": on}
        self.assertEqual(self.watch(ticker.Director(), self.NOON, 200, conf),
                         [("clock", 30), ("weather", 90), ("clock", 30), ("weather 2", 10),
                          ("clock", 30), ("weather", 10)])

    def test_everything_scrolls_enough(self):
        conf = {**ticker.settings({"settings": {"clock": 10, "pps": 10, "secs": {
            k: 10 for k, _, _ in ticker.CARDS}}}), "cards": ALL["cards"]}
        deck = {n: p for n, p, _ in ticker.cards(state(), FORECAST, None, self.NOON, conf=conf)}
        for name, stayed in self.watch(ticker.Director(), self.NOON, 1200, conf)[:-1]:
            if name != "clock":
                dots = signlink.travel(deck[name])
                self.assertGreaterEqual(stayed, max(10, 2 * dots / 10), name)
                self.assertEqual(stayed == 10, not dots, name)
        long = [("red", "A VERY LONG OUTAGE NAME THAT GOES ON AND ON    ")]
        words = {"text": "PICK UP MILK AND BREAD ON THE WAY HOME AND CALL ME", "color": "red",
                 "sent": self.NOON.timestamp(), "until": self.NOON.timestamp() + 9000}
        d, up = ticker.Director(), 0
        while d.pick(self.NOON + dt.timedelta(seconds=up), [("white", "x")], [], None,
                     [words], conf)[0][0] == "message":
            up += 10
        self.assertGreaterEqual(up, 2 * signlink.travel([("red", words["text"])]) / 10)
        self.assertEqual(ticker.settings(None)["scrolls"], 2)
        d = ticker.Director()
        d.pick(self.NOON, [("white", "x")], [("outage", long, ("a",))], None, conf=conf)
        self.assertGreaterEqual((d.until - self.NOON).total_seconds(),
                                2 * signlink.travel(long) / 10)

    def test_on_and_off(self):
        d, clock = ticker.Director(), [("white", "12:00")]

        def now_up():
            sign = signpage.load()
            return ticker.choose(ticker.Now(clock, [], None, sign, ticker.settings(sign), None),
                                 self.NOON, d)
        self.assertEqual(now_up()[0][0], "clock")
        self.assertEqual(signpage.handle({"do": "power", "on": "0"}), "")
        key, parts, still = now_up()
        self.assertEqual((key, still), (("off",), True))
        columns, _ = signlink.arrange(parts, still)
        self.assertEqual(len(columns), 96)
        self.assertEqual({dot for c in columns for dot in c}, {(0, 0, 0)})
        self.assertIn("off", signpage.handle({"do": "message", "text": "hi"}))
        self.assertIn("off", signpage.handle({"do": "show", "card": "now"}))
        signpage.handle({"do": "settings", "day": "50"})          # doesn't wake it
        self.assertEqual(now_up()[0], ("off",))
        self.assertNotIn('id="power" checked', signpage.page())
        self.assertEqual(signpage.handle({"do": "power", "on": "1"}), "")
        self.assertEqual(now_up()[0][0], "clock")
        self.assertIn('id="power" checked', signpage.page())
        self.assertEqual(signpage.handle({"do": "message", "text": "hi"}), "")

    def test_dim_clock(self):
        def up(level, **kw):
            conf = ticker.settings({"settings": {"day": level}})
            n = ticker.Now(usual, [], None, kw, conf, None)
            return ticker.choose(n, self.NOON, ticker.Director())
        usual = ticker.clock_parts(32, self.NOON, "SNOW")
        self.assertEqual(up(0)[0], ("off",))
        self.assertEqual(up(6)[1], usual)
        for level in (1, 5):
            key, parts, still = up(level)
            self.assertEqual((key[0], still), ("clock", True))
            columns, _ = signlink.arrange(parts, still)
            self.assertEqual(len(columns), 96)
            self.assertTrue(all(len(c) == 16 for c in columns))
            self.assertEqual({d for c in columns for d in c}, {(0, 0, 0), (255, 0, 0)})

        def light(parts):
            return sum(sum(d) for c in signlink.arrange(parts, True)[0] for d in c)
        self.assertLess(light(up(1)[1]) * 6, light(usual))
        for h in range(24):                                     # every digit is drawn
            for m in range(60):
                ticker.dim_clock(self.NOON.replace(hour=h, minute=m))

    def test_night_hours(self):
        def nights(conf):
            return [h for h in range(24) if ticker.is_night(self.NOON.replace(hour=h), conf)]
        usual = [0, 1, 2, 3, 4, 5, 22, 23]
        self.assertEqual(nights(None), usual)
        self.assertEqual(nights(ticker.settings(None)), usual)
        signpage.handle({"do": "settings", "from": "23:30", "to": "08:00"})
        conf = ticker.settings(signpage.load())
        self.assertEqual((conf["from"], conf["to"]), ("23:30", "08:00"))
        self.assertFalse(ticker.is_night(self.NOON.replace(hour=23, minute=29), conf))
        self.assertTrue(ticker.is_night(self.NOON.replace(hour=23, minute=30), conf))
        self.assertTrue(ticker.is_night(self.NOON.replace(hour=7, minute=59), conf))
        self.assertFalse(ticker.is_night(self.NOON.replace(hour=8, minute=0), conf))
        self.assertIn('name="from" value="23:30"', signpage.page())
        signpage.handle({"do": "settings", "from": "01:00", "to": "09:00"})
        self.assertEqual(nights(ticker.settings(signpage.load())), list(range(1, 9)))
        signpage.handle({"do": "settings", "from": "", "to": "99:99"})      # junk
        conf = ticker.settings(signpage.load())
        self.assertEqual((conf["from"], conf["to"]), ("01:00", "06:00"))
        self.assertEqual(nights({"from": "05:00", "to": "05:00"}), [])

    def test_timing_the_scroll(self):
        dots = signlink.travel(ticker.SCROLL_TEST)
        self.assertGreater(dots, 200)
        self.assertEqual(signpage.handle({"do": "show", "card": "test"}), "")
        self.assertEqual(signpage.handle({"do": "pps", "took": "10"}), "")
        self.assertAlmostEqual(ticker.settings(signpage.load())["pps"], dots / 10, places=1)
        self.assertTrue(signpage.handle({"do": "pps", "took": "0.3"}))
        self.assertTrue(signpage.handle({"do": "pps", "took": "x"}))
        signpage.handle({"do": "settings", "day": "50"})
        self.assertAlmostEqual(ticker.settings(signpage.load())["pps"], dots / 10, places=1)

    def test_now_playing_gets_every_other_turn(self):
        d = ticker.Director()
        d.seen = {"playing": "Severance", "": True}
        got = [n for n, _ in self.watch(d, self.NOON, 1080, ALL, jellyfin=SHOW) if n != "clock"]
        self.assertEqual(got[::2], ["playing"] * 3)
        self.assertNotIn("playing", got[1::2])

    def test_jellyfin_is_asked_directly(self):
        session = [{"UserName": "x", "PlayState": {}, "NowPlayingItem": {
            "Type": "Movie", "Name": "Heat", "ProductionYear": 1995}}]
        old = (NOW - dt.timedelta(hours=9)).isoformat()
        with patch.object(ticker, "JELLYFIN_KEY", "k"):
            with patch("jellyfin.sessions", return_value=session):
                got = ticker.with_jellyfin(state(generated=old))
            deck = {n: text(p) for n, p, _ in ticker.cards(got, None, None, NOW, conf=ALL)}
            self.assertEqual(deck["playing"], "NOW PLAYING    HEAT    1995    ")
            with patch("jellyfin.sessions", return_value=[]):
                self.assertFalse(ticker.with_jellyfin(state(jellyfin=SHOW))["jellyfin"]["playing"])
        self.assertEqual(ticker.with_jellyfin(state(jellyfin=SHOW))["jellyfin"], SHOW)
        self.assertEqual(set(signpage.QUIET), {k for k, _, _ in ticker.CARDS})

    def test_playing_shows_at_night(self):
        d = ticker.Director()
        d.seen = {"": True}
        seen = []
        for s in range(0, 7 * 60, 10):
            t = NOW + dt.timedelta(seconds=s)
            deck = ticker.cards(state(generated=t.isoformat(), jellyfin=SHOW), FORECAST, None, t,
                                conf=ALL)
            got = text(d.pick(t, ticker.clock_parts(31, t), deck, None, conf=ALL)[1])[:3]
            if not seen or seen[-1] != got:
                seen.append(got)
        self.assertEqual(seen, ["NOW", "10:"] * 3)

    def test_show_it_now(self):
        self.assertTrue(signpage.handle({"do": "show", "card": "nope"}))
        self.assertEqual(signpage.handle({"do": "show", "card": "stocks"}), "")
        with patch.object(ticker, "_web", return_value=None):
            now = dt.datetime.now().astimezone()
            n = ticker.Sources().look(now)
            key, parts, _ = ticker.Director().pick(now, n.clock, n.deck, None, None, n.conf, n.show)
        self.assertEqual((key[0], text(parts)[:6]), ("show", "MOVERS"))

    def test_weather_now(self):
        for code in (0, 2, 3, 45, 61, 66, 73, 95):
            for hour in (12, 23):
                for temp, feels, wind in ((31, 25, 12), (-12, -25, 30), (101, 108, 5)):
                    p = ticker.now_parts({"temp": temp, "feels": feels, "wind": wind, "code": code},
                                         NOW.replace(hour=hour))
                    self.assertEqual(len(p.frames), 4)
                    for f in p.frames:
                        self.assertPicture(f)
                    self.assertPicture(signlink.arrange(ticker.clock_parts(
                        temp, NOW.replace(hour=hour), ticker.sky(code)[1]), True)[0])
        self.assertEqual(len(signlink.preview(p, animate=True)["frames"]), 4)
        self.assertEqual(signlink.preview(p)["frames"], [])

    def test_stocks(self):
        sizes = {"TINY": 5e6, "BIG": 9e10, "HUGE": 2e12, "DOWN": 5e10}

        def get(path, key, **q):
            self.assertEqual(key, "k")
            if path == "profile":
                return [{"marketCap": sizes[q["symbol"]]}]
            if path == "biggest-gainers":
                return [{"symbol": "TINY", "price": 9, "changesPercentage": 80},
                        {"symbol": "CENT", "price": .4, "changesPercentage": 70},
                        {"symbol": "BIG", "price": 50, "changesPercentage": 12.34},
                        {"symbol": "HUGE", "price": 99, "changesPercentage": "5.1%"}]
            return [{"symbol": "DOWN", "price": 20, "changesPercentage": -9.96}]
        open_ = dt.datetime(2026, 12, 21, 11, 0).astimezone()
        with patch.object(signstocks, "_get", side_effect=get):
            m = signstocks.Movers("k")
            self.assertTrue(m.refresh(open_))
            self.assertFalse(m.refresh(open_))
        self.assertEqual(text(signstocks.parts(m.data, open_)).split(),
                         ["MOVERS", "BIG", "+12.3%", "HUGE", "+5.1%", "DOWN", "-10.0%"])
        self.assertEqual(signstocks.parts(m.data, open_ + dt.timedelta(days=5)), [])
        self.assertFalse(signstocks.Movers("").refresh(open_))
        with patch.object(signstocks, "_get", side_effect=OSError("402")):
            self.assertFalse(signstocks.Movers("k").refresh(open_))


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
        m = signpage.load()["messages"][-1]
        self.assertEqual((len(m["text"]), m["color"], m["from"]), (60, "white", "Sam"))
        self.assertEqual(m["until"] - m["sent"], 300)
        for _ in range(30):                     # no cooldown
            self.assertEqual(self.send(), "")

    def test_night(self):
        late = self.noon + 11 * 3600
        self.assertIn("asleep", self.send(at=late))
        guest.set_rules("Sam", night=True)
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
        guest.set_rules("Sam", night=True)
        self.assertEqual(ask("POST", ok, "text=love+you"), (303, "", ok + "?sent"))
        self.assertEqual(signpage.load()["messages"][-1]["text"], "LOVE YOU")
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


class Messages(Guests):
    NOON = dt.datetime(2026, 12, 21, 12).astimezone()

    def turns(self, message, conf, seconds, deck=(), race=None):
        """[(what, seconds up), ...]"""
        d, out = ticker.Director(), []
        for t in range(0, seconds, 10):
            key, parts, _ = d.pick(self.NOON + dt.timedelta(seconds=t), [("white", "x")],
                                   list(deck), race,
                                   message if isinstance(message, list) else [message], conf)
            if not out or out[-1][0] != key:
                out.append([key, 0])
            out[-1][1] += 10
        return [(k[0], n) for k, n in out]

    def message(self, text="HI", minutes=60):
        ts = self.NOON.timestamp()
        return {"text": text, "color": "red", "sent": ts, "until": ts + minutes * 60}

    def conf(self, **s):
        return ticker.settings({"settings": {"secs": {"now": 50}, **s}})

    def test_shows_then_comes_back(self):
        conf = self.conf(msg_for=30, msg_gap=90)
        self.assertEqual(self.turns(self.message(), conf, 300),
                         [("message", 30), ("clock", 90)] * 2 + [("message", 30), ("clock", 30)])
        # Other cards run between showings, and finish before it comes back.
        conf = self.conf(msg_for=30, msg_gap=90, clock=60)
        deck = [("now", signlink.Picture([("white", "a")], signlink.blank(96)), None)]
        self.assertEqual(self.turns(self.message(), conf, 180, deck),
                         [("message", 30), ("clock", 60), ("card", 50), ("message", 30), ("clock", 10)])

    def test_everyone_takes_turns(self):
        ts = self.NOON.timestamp()
        three = [{**self.message(), "from": who, "text": who} for who in ("AL", "BO", "CY")]
        conf, d, got = self.conf(msg_for=60, msg_gap=30), ticker.Director(), []
        for t in range(0, 600, 10):
            key, parts, _ = d.pick(self.NOON + dt.timedelta(seconds=t), [("white", "x")],
                                   [], None, three if t >= 20 else three[:1], conf)
            who = parts[0][1].strip() if key[0] == "message" else "-"
            if not got or got[-1][0] != who:
                got.append([who, 0])
            got[-1][1] += 10
        # New ones cut in, each still seen, then it's one at a time.
        self.assertEqual(got[:9], [["AL", 20], ["BO", 10], ["CY", 60], ["-", 30], ["AL", 60],
                                   ["-", 30], ["BO", 60], ["-", 30], ["CY", 60]])
        # Every one stays, and clearing by name takes only theirs.
        for text, who in (("A", "Al"), ("MINE", ""), ("B", "Bo"), ("A2", "Al")):
            signpage.post(text, "red", 60, who, now=ts)
        self.assertEqual([m["text"] for m in signpage.load()["messages"]], ["A", "MINE", "B", "A2"])
        signpage.handle({"do": "clear", "name": "Bo"})
        self.assertEqual([m["text"] for m in signpage.load()["messages"]], ["A", "MINE", "A2"])
        signpage.handle({"do": "clear", "name": ""})
        self.assertEqual([m["text"] for m in signpage.load()["messages"]], ["A", "A2"])
        self.assertEqual(signpage.messages({"message": three[0]}), three[:1])       # old file
        self.assertEqual(signpage.messages({"message": None}), [])

    def test_kept_until_each_runs_out(self):
        ts = self.NOON.timestamp()
        up = lambda: [m["text"] for m in signpage.load()["messages"]]
        for i, (text, mins) in enumerate((("ONE", 60), ("TWO", 5), ("THREE", 30))):
            self.assertEqual(signpage.post(text, "red", mins, "Al", now=ts + i), "")
        self.assertEqual(up(), ["ONE", "TWO", "THREE"])
        signpage.post("ONE", "red", 60, "Al", now=ts + 9)                   # said again, so it starts over
        self.assertEqual(up(), ["TWO", "THREE", "ONE"])
        # Each gets its turn on the sign, and stops once its time is up.
        seen, d, conf = {}, ticker.Director(), self.conf(msg_for=30, msg_gap=30)
        for t in range(10, 5400, 10):
            key, parts, _ = d.pick(self.NOON + dt.timedelta(seconds=t), [("white", "x")], [], None,
                                   signpage.messages(signpage.load()), conf)
            if key[0] == "message":
                seen.setdefault(parts[-1][1].strip(), []).append(t)
        self.assertEqual(sorted(seen), ["ONE", "THREE", "TWO"])
        for text, mins in (("TWO", 5), ("THREE", 30), ("ONE", 60)):
            self.assertTrue(0 <= mins * 60 - seen[text][-1] < 200 or 0 < seen[text][-1] - mins * 60 < 40, text)
        # The page clears one at a time, or the lot.
        now = time.time()
        for i, text in enumerate(("A", "B", "C")):
            signpage.post(text, "red", 60, "Al", now=now)                   # the same instant, still told apart
        page = signpage.page()
        self.assertIn("Clear all", page)
        b = signpage.load()["messages"][-2]
        self.assertIn('name="sent" value="%r"' % b["sent"], page)
        signpage.handle({"do": "clear", "name": "Al", "sent": repr(b["sent"])})
        self.assertEqual(up()[-2:], ["A", "C"])
        signpage.handle({"do": "clear", "all": "1"})
        self.assertEqual(up(), [])
        with patch.object(signpage, "MAX_MESSAGES", 2):
            self.assertEqual([bool(signpage.post(t, "red", 5, "Al")) for t in "ABC"], [False, False, True])

    def test_erased_but_never_cut_off(self):
        conf = self.conf(msg_for=30, msg_gap=20)
        self.assertEqual(self.turns(self.message(minutes=1), conf, 200),
                         [("message", 30), ("clock", 20), ("message", 30), ("clock", 120)])
        long = self.message("A LONG MESSAGE THAT HAS TO SCROLL ALL THE WAY PAST", 1)
        need = ticker.least([("red", long["text"] + ticker.GAP)], conf, True)
        self.assertEqual(self.turns(long, conf, 600)[0], ("message", need))

    def test_with_a_race_on(self):
        got = self.turns(self.message(), self.conf(msg_for=30, msg_gap=90), 900,
                         race=(("flag",), [("green", "LAP 1")]))
        self.assertGreater([k for k, _ in got].count("message"), 3)
        self.assertGreater([k for k, _ in got].count("race"), 3)

    def test_guest_picks_when_its_erased(self):
        guest.add("Sam")
        token, noon = guest.guests()[0]["token"], self.NOON.timestamp()
        for stay, minutes in (("45", 45), ("9999", 120), ("0", 5), ("x", 30), ("", 30)):
            self.assertEqual(guest.send(token, {"text": "hi", "stay": stay}, noon), "")
            m = signpage.load()["messages"][-1]
            self.assertEqual(m["until"] - m["sent"], minutes * 60)
        self.assertIn('name="stay" min="5" max="120"', guest.page(token, "n"))

    def test_says_who_sent_it(self):
        guest.add("Sam")
        token, noon = guest.guests()[0]["token"], self.NOON.timestamp()

        def words():
            guest.send(token, {"text": "hi", "color": "white"}, noon)
            return "".join(t for _, t in ticker.message_parts(signpage.load()["messages"][-1])).strip()
        self.assertEqual(words(), "HI")                 # only one person it could be
        guest.add("Jo")
        self.assertEqual(words(), "SAM: HI")
        parts = ticker.message_parts(signpage.load()["messages"][-1])
        self.assertNotEqual(parts[0][0], parts[1][0])
        signlink.arrange(parts, True)
        signpage.post("MINE", "red", 5)
        self.assertEqual(ticker.message_parts(signpage.load()["messages"][-1])[0][1].strip(), "MINE")

    def test_guests_can_be_turned_off(self):
        guest.add("Sam")
        token, noon = guest.guests()[0]["token"], self.NOON.timestamp()
        guest.send(token, {"text": "hi"}, noon)

        def up():
            sign = signpage.load()
            n = ticker.Now([("white", "x")], [], None, sign, ticker.settings(sign), None)
            return ticker.choose(n, self.NOON, ticker.Director())[0][0]
        self.assertEqual(up(), "message")
        signpage.handle({"do": "settings", "day": "50"})        # an old page: no change
        self.assertTrue(ticker.settings(signpage.load())["guests"])
        signpage.handle({"do": "settings", "msg_for": "40", "msg_gap": "600"})
        conf = ticker.settings(signpage.load())
        self.assertEqual((conf["msg_for"], conf["msg_gap"], conf["guests"]), (40, 600, False))
        self.assertEqual(up(), "clock")
        self.assertIn("turned off", guest.send(token, {"text": "hi"}, noon))
        signpage.post("MINE", "white", 5, now=noon)
        self.assertEqual(up(), "message")


class Timers(Base):
    NOON = dt.datetime(2026, 12, 21, 12).astimezone()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod, name, value in ((signpage, "DATA_DIR", tmp.name), (ticker, "DATA_DIR", tmp.name),
                                 (signpage, "SIGN", os.path.join(tmp.name, "sign.json"))):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def up(self, seconds, timers, level=50, **sign):
        conf = ticker.settings({"settings": {"day": level}})
        now = self.NOON + dt.timedelta(seconds=seconds)
        n = ticker.Now([("white", "x")], [], None, {"timers": timers, **sign}, conf, None)
        return ticker.choose(n, now, ticker.Director())

    def timer(self, secs=600, name="PIZZA"):
        return {"id": "a", "name": name, "secs": secs, "ends": self.NOON.timestamp() + secs}

    def test_from_start_to_dismissed(self):
        t = [self.timer()]
        for at, want in ((0, "12:00    10 MIN"), (1, "12:00    10 MIN"), (60, "12:01    9 MIN"),
                         (539, "12:08    2 MIN"), (540, "PIZZA 1:00"), (551, "PIZZA 0:50"),
                         (595, "PIZZA 0:10"), (600, "TIME'S UP PIZZA"), (715, "TIME'S UP PIZZA")):
            key, parts, still = self.up(at, t)
            self.assertEqual((text(parts), still), (want, True), at)
            self.assertPicture(signlink.arrange(parts, True)[0])
            self.assertIn(ticker.label(key), ("Clock", "Timer"))
        self.assertEqual(text(self.up(721, t)[1]), "x")
        self.assertNotEqual(self.up(600, t)[0], self.up(605, t)[0])          # it flashes
        self.assertEqual(self.up(600, t, off=True)[0], ("off",))

    def test_fits_and_dims(self):
        for name in ("", "W" * signtimer.MAX_NAME):
            for secs in (30, 60, 61, 5999, 36000):
                for hour in (1, 10, 12):
                    t = {**self.timer(secs, name)}
                    now = self.NOON.replace(hour=hour, minute=58)
                    t["ends"] = now.timestamp() + secs
                    got = signtimer.takeover(t, now.timestamp())
                    self.assertPicture((got[1] if got else signtimer.beside(t, now)).columns)
        for at in (0, 550, 600, 605):
            columns, _ = signlink.arrange(self.up(at, [self.timer()], level=3)[1], True)
            self.assertEqual({d for c in columns for d in c}, {(0, 0, 0), (255, 0, 0)})

    def test_wakes_when_it_matters(self):
        ts = self.NOON.timestamp()
        for left, most in ((600, 10), (63, 3), (57, 7), (4, 4), (-1, 5)):
            sign = {"timers": [{**self.timer(), "ends": ts + left}]}
            self.assertLessEqual(signtimer.wake(sign, ts, 10), most + .1)
            self.assertGreater(signtimer.wake(sign, ts, 10), 0)
        self.assertAlmostEqual(signtimer.wake({}, ts, 10), 10.05)

    def test_from_the_page(self):
        with patch.object(ticker, "level_at", return_value=50):
            for bad in ("", "x", "0", "601", "nan", "inf"):
                self.assertTrue(signpage.handle({"do": "timer", "minutes": bad}), bad)
            self.assertEqual(signpage.handle({"do": "timer", "minutes": "5",
                                              "name": "Pizza \U0001f355 in oven"}), "")
            got = json.loads(signpage.now_up())["timers"]
            self.assertEqual([t["name"] for t in got], ["PIZZA IN"])
            for _ in range(2):
                self.assertEqual(signpage.handle({"do": "timer", "minutes": "10"}), "")
            self.assertIn("Cancel one", signpage.handle({"do": "timer", "minutes": "10"}))
            signpage.handle({"do": "untimer", "id": got[0]["id"]})
            self.assertEqual(len(json.loads(signpage.now_up())["timers"]), 2)
        with signpage.changing() as d:                   # one's done: Clock dismisses it
            d["timers"][0]["ends"] = d["timers"][0]["ends"] - 610
        self.assertEqual(signpage.handle({"do": "show", "card": "clock"}), "")
        self.assertEqual(len(signpage.load()["timers"]), 1)
        with patch.object(ticker, "level_at", return_value=0):
            self.assertIn("0%", signpage.handle({"do": "timer", "minutes": "5"}))

    def test_what_the_page_says_is_up(self):
        def label():
            return json.loads(signpage.now_up())["label"]
        ticker._save("signnow.json", {"at": time.time(), "label": "Clock", "pic": {}})
        self.assertEqual(label(), "Clock")
        ticker._save("signnow.json", {"at": time.time() - 9999, "label": "Clock"})
        self.assertIn("isn't updating", label())
        ticker._save("signnow.json", {"at": time.time(), "lost": True})
        self.assertIn("reach", label())
        signpage.handle({"do": "power", "on": "0"})
        self.assertEqual(label(), "Off")

    def test_clock_button_drops_whats_up(self):
        conf, d, at = ticker.settings(None), ticker.Director(), self.NOON
        deck = [("outage", [("red", "DOWN")], ("a",))]

        def up(s, deck=deck, messages=(), back=None):
            show = {"card": "clock", "at": at.timestamp() + back, "parts": []} if back else None
            return d.pick(at + dt.timedelta(seconds=s), [("white", "x")], deck, None,
                          messages, conf, show)[0][0]
        self.assertEqual(up(0), "news")
        self.assertEqual(up(10, back=5), "clock")
        new = deck + [("warning", [("red", "STORM")], ("b",))]
        self.assertEqual(up(20, new, back=5), "news")          # a new alert still gets in
        m = {"text": "HI", "color": "red", "sent": at.timestamp() + 200, "until": 9e9}
        self.assertEqual(up(200, new, back=195), "clock")
        self.assertEqual(up(210, new, [m], back=195), "message")


class Rain(Base):
    NOON = dt.datetime(2026, 12, 21, 12, 5).astimezone()

    def doc(self, wet, code=73, **kw):
        """wet: rain in each quarter hour from noon."""
        base = dt.datetime(2026, 12, 21, 12)
        times = [(base + dt.timedelta(minutes=15 * (i + 1))).isoformat()[:16] for i in range(len(wet))]
        return {"minutely_15": {"time": times, "precipitation": wet,
                                "weather_code": [code] * len(wet)}, **kw}

    def test_soon(self):
        def soon(wet, now=self.NOON, **kw):
            return signrain.coming(self.doc(wet, **kw), now, ticker.sky)
        self.assertEqual(soon([0, 0, .5, .5, 0]), ("SNOW", 25))
        self.assertEqual(soon([0, .5, .5], code=3), ("RAIN", 10))
        self.assertIsNone(soon([.5, .5, .5]))                       # already falling
        self.assertIsNone(soon([0, 0, .5, 0, 0]))                   # a passing drop
        self.assertIsNone(soon([0] * 6 + [1, 1]))                   # over an hour off
        self.assertIsNone(soon([0, 1, 1], now=self.NOON - dt.timedelta(hours=1)))
        for bad in (None, {}, {"minutely_15": {}}, self.doc([None, None])):
            self.assertIsNone(signrain.coming(bad, self.NOON, ticker.sky))
        for word in ("RAIN", "SNOW", "ICE", "STORMS"):
            for m in (5, 60):
                self.assertPicture(signrain.soon_parts(word, m, "cyan").columns)

    def test_freeze(self):
        def low(temps, high, hour=18):
            times = [(dt.datetime(2026, 12, 21, hour) + dt.timedelta(hours=i)).isoformat()[:16]
                     for i in range(len(temps))]
            return signrain.freezing({"hourly": {"time": times, "temperature_2m": temps},
                                      "daily": {"time": ["2026-12-21"], "temperature_2m_max": [high]}},
                                     dt.datetime(2026, 12, 21, hour).astimezone())
        self.assertEqual(low([45, 38, 30.4, 28.2, 33], 52), 28)
        self.assertIsNone(low([45, 38, 34], 52))
        self.assertIsNone(low([30, 25, 20], 31))                    # cold all day: no news
        self.assertIsNone(low([45, 30], 52, hour=9))
        self.assertPicture(signrain.freeze_parts(-12, "cyan").columns)

    def test_interrupts_once_but_not_at_night(self):
        doc = self.doc([0, 0, 1, 1])
        parts = {n: (p, news) for n, p, news in ticker.cards(state(), doc, None, self.NOON, conf=ALL)}
        self.assertEqual(text(parts["soon"][0]), "SNOW IN 25 MIN    ")
        conf = ticker.settings(None)
        for hour, want in ((12, "news"), (2, "clock")):
            d, now = ticker.Director(), self.NOON.replace(hour=hour)
            d.pick(now, [("white", "x")], [], None, conf=conf)
            got = d.pick(now, [("white", "x")], [("soon", *parts["soon"])], None, conf=conf)
            self.assertEqual(got[0][0], want)


class GuestRules(Guests):
    def save(self, name="Sam", **kw):
        return signpage.handle({"do": "rules", "name": name, **kw})

    def test_each_has_their_own(self):
        guest.add("Jo")
        jo = guest.guests()[1]["token"]
        night = self.noon + 11 * 3600
        self.save(on="on", night="on", now="on", most="15")          # Sam; name off
        self.assertEqual(self.send(at=night, stay="90"), "")
        m = signpage.load()["messages"][-1]
        self.assertEqual((m["until"] - m["sent"], m["who"], m["wait"]), (900, "", False))
        self.assertIn('max="15"', guest.page(self.token, "n"))
        self.assertIn("asleep", guest.send(jo, {"text": "hi"}, night))
        self.assertEqual(guest.send(jo, {"text": "hi", "stay": "90"}, self.noon), "")
        self.assertEqual([m["who"] for m in signpage.load()["messages"]], ["", "JO"])
        self.save(night="on")                                        # paused
        self.assertEqual([m["from"] for m in signpage.load()["messages"]], ["Jo"])
        self.assertIn("paused", self.send())
        self.assertIn("paused", guest.page(self.token, "n"))
        self.assertNotIn("paused", guest.page(jo, "n"))
        self.save(on="on", most="5")
        self.assertNotIn('name="stay"', guest.page(self.token, "n"))
        self.assertEqual(self.send(), "")

    def test_wait_and_daily_limit(self):
        guest.add("Jo")
        jo = guest.guests()[1]["token"]
        for _ in range(5):                                       # off unless asked for
            self.assertEqual(self.send(), "")
        self.save(on="on", gap="300", daily="3", ends="keep")
        with signpage.changing() as d:
            d["messages"] = []
        with guest.changing() as lst:
            lst[0].update(count=0, last=0)
        self.assertEqual(self.send(at=self.noon), "")
        self.assertIn("another in 5 min", self.send(at=self.noon + 1))
        self.assertIn("another in 30 sec", self.send(at=self.noon + 270))
        self.assertEqual(self.send(at=self.noon + 300), "")
        self.assertEqual(self.send(at=self.noon + 600), "")
        self.assertIn("all for today", self.send(at=self.noon + 9000))
        self.assertEqual(guest.send(jo, {"text": "hi"}, self.noon + 9000), "")      # not theirs
        self.assertEqual(self.send(at=self.noon + 86400), "")                       # a new day
        g = guest.guests()[0]
        self.assertEqual(guest.allowance(g, self.noon + 86400), "One every 5 min. 2 left today. Messages and photos both count.")
        self.assertIn("One every", guest.page(self.token, "n"))
        self.assertNotIn("One every", guest.page(jo, "n"))
        self.assertEqual([guest._span(s) for s in (30, 60, 3600, 21600, 5400)],
                         ["30 sec", "1 min", "1 hr", "6 hr", "1 hr 30 min"])
        self.save(on="on", gap="7", daily="x")                   # junk changes nothing
        self.assertEqual((guest.guests()[0]["gap"], guest.guests()[0]["daily"]), (300, 3))

    def test_limit_by_the_hour(self):
        self.save(on="on", daily="3", per="hour")
        for at in (0, 60, 120):
            self.assertEqual(self.send(at=self.noon + at), "")
        self.assertIn("this hour. Try again in 20 min", self.send(at=self.noon + 2400))
        g = guest.guests()[0]
        self.assertEqual(guest.allowance(g, self.noon + 2400), "0 left this hour. Messages and photos both count.")
        self.assertEqual(guest.allowance(g, self.noon + 3600), "3 left this hour. Messages and photos both count.")
        self.assertEqual(self.send(at=self.noon + 3600), "")
        self.assertIn("Sent this hour", signpage.page())
        self.save(on="on", per="day")
        self.assertEqual(guest.rules(guest.guests()[0])["per"], "day")
        self.save(on="on", per="year")
        self.assertEqual(guest.rules(guest.guests()[0])["per"], "day")

    def test_a_refusal_isnt_counted_and_a_crowd_cant_slip_by(self):
        self.save(on="on", daily="3")
        self.send(text="")
        self.send(at=self.noon + 11 * 3600)                      # asleep
        self.assertEqual(guest.used(guest.guests()[0], self.noon), 0)
        got = []
        crowd = [threading.Thread(target=lambda: got.append(self.send(at=self.noon))) for _ in range(20)]
        [t.start() for t in crowd]
        [t.join() for t in crowd]
        self.assertEqual(got.count(""), 3)

    def test_link_ends(self):
        self.save(on="on", ends="3600")
        ends = guest.guests()[0]["ends"]
        self.assertAlmostEqual(ends, time.time() + 3600, delta=5)
        self.save(on="on", ends="keep")                          # other changes don't extend it
        self.assertEqual(guest.guests()[0]["ends"], ends)
        with guest.changing() as lst:
            lst[0]["ends"] = int(self.noon)
        self.assertEqual(self.send(at=self.noon - 1), "")
        self.assertIn("ended", self.send(at=self.noon))
        self.save(on="on", ends="0")
        self.assertEqual(self.send(at=self.noon), "")

    def test_easy_to_share(self):
        with patch.object(guest, "address", return_value="https://pi.example.ts.net"):
            page = signpage.page()
            self.assertIn("sms:?&amp;body=Send%20a%20message", page)
            self.assertIn("pi.example.ts.net%2F" + self.token, page)
            self.assertEqual(page.count('<button type="button" data-copy'), 1)
        with patch.object(guest, "address", return_value=""):
            self.assertNotIn("sms:", signpage.page())

    def test_new_link(self):
        self.assertEqual(signpage.handle({"do": "renew", "name": "Sam"}), "")
        self.assertIsNone(guest.find(self.token))
        self.assertEqual(len(guest.guests()), 1)
        self.save("Nobody", on="on")
        self.assertEqual(len(guest.guests()), 1)
        signpage.post("MINE", "red", 5)
        self.save("")                                                # mine isn't a guest's
        self.assertEqual(len(signpage.load()["messages"]), 1)

    def test_waiting_a_turn(self):
        noon = dt.datetime(2026, 12, 21, 12).astimezone()
        conf, d = ticker.settings({"settings": {"clock": 10, "msg_gap": 20}}), ticker.Director()
        deck = [("now", signlink.Picture([("white", "a")], signlink.blank(96)), None)]
        m = {"text": "HI", "color": "red", "from": "Sam", "wait": True,
             "sent": noon.timestamp() + 35, "until": 9e9}
        got = [d.pick(noon + dt.timedelta(seconds=t), [("white", "x")], deck, None, [m],
                      conf)[0][0] for t in range(0, 130, 10)]
        self.assertEqual(got, ["clock"] + ["card"] * 6 + ["message"] * 6)


class Pages(Base):
    def words(self, parts):
        return ["".join(ch for _, ch in line) for line in signpages._lines(parts)]

    def test_lines(self):
        self.assertEqual(self.words([("cyan", "NR: "), ("white", "MAYOR ANNOUNCES NEW PLAN FOR DOWNTOWN    ")]),
                         ["NR: MAYOR", "ANNOUNCES NEW", "PLAN FOR", "DOWNTOWN"])
        self.assertEqual(self.words([("white", "MOVERS    "), ("green", "ABC +9.4%    "), ("red", "DEF -8.2%    ")]),
                         ["MOVERS", "ABC +9.4%", "DEF -8.2%"])
        self.assertEqual(self.words([("white", "A" * 40)]), ["A" * 16, "A" * 16, "A" * 8])
        self.assertEqual(self.words([("white", "SIXTEEN LETTERS! X")]), ["SIXTEEN LETTERS!", "X"])

    def test_screens(self):
        for t in ("HI", "TWO  LINES", "WORD " * 5, "W" * 16 + " " + "M" * 16, "LONG " * 90):
            got = signpages.turn([("white", t)])
            for f in got.frames or [got.columns]:
                self.assertPicture(f)
            self.assertLessEqual(len(got.frames or [1]), signpages.MOST)
        odd = [("white", "\U0001f355")]
        self.assertIs(signpages.turn(odd), odd)
        self.assertIsNone(signpages.turn([("white", "HI")]).frames)

    def test_chosen_per_card(self):
        news = {"ts": NOW.timestamp(), "items": [{"source": "AP", "title": "word " * 14}]}
        sign = {"settings": {"pages": {"news": True}, "scrolls": 2}}
        for on in (sign, None):
            got = {n: p for n, p, _ in ticker.cards(state(), FORECAST, None, NOW, sign=on, news=news, conf=ALL)}
            self.assertEqual(bool(getattr(got["news"], "frames", None)), on is not None)
            self.assertTrue(text(got["news"]).startswith("AP: WORD"))
        conf = ticker.settings(sign)
        parts = {n: p for n, p, _ in ticker.cards(state(), None, None, NOW, sign=sign, news=news, conf=ALL)}["news"]
        self.assertGreaterEqual(ticker.least(parts, conf), 2 * len(parts.frames) * 3)
        self.assertGreater(len(ticker.dim(parts)), 0)
        self.assertFalse(any(ticker.settings(None)["pages"].values()))


class Split(Base):
    ON = {k: True for k in signsplit.CAN}

    def deck(self, *watches, split=None, sign=None, **kw):
        end = (NOW + dt.timedelta(hours=30)).isoformat()
        doc = {"ts": NOW.timestamp(), "alerts": [{"event": w if " " in w and w.split()[-1] in ("Watch", "Advisory") else w + " Watch",
                                                   "ends": end} for w in watches]}
        conf = {**ALL, "split": {**ALL["split"], **(split or {})}}
        return ticker.cards(state(**kw), FORECAST, doc, NOW, sign=sign, conf=conf)

    def test_forecast_and_watch_share(self):
        for name in ("Winter Storm", "Severe Thunderstorm", "Flood", "Freeze"):
            deck = {n: p for n, p, _ in self.deck(name)}
            self.assertNotIn("weather", deck)
            self.assertNotIn("watch 1", deck)
            both = deck["weather+watch 1"]
            for f in [both.columns] + both.frames:
                self.assertPicture(f)
        self.assertEqual(ticker.label(("card", "weather+watch 1", 0)), "3-day forecast and Watches and advisories")
        self.assertEqual(ticker.base("weather+watch 1"), "weather")

    def test_watch_and_advisory_go_together(self):
        deck = {n: p for n, p, _ in self.deck("Flood Watch", "Wind Advisory")}
        self.assertPicture(deck["watch 1+watch 2"].columns)
        self.assertIn("weather", deck)                            # keeps its three days
        self.assertEqual(ticker.label(("card", "watch 1+watch 2", 0)), "Watches and advisories")
        three = [n for n, _, _ in self.deck("Flood Watch", "Wind Advisory", "Heat Watch")]
        self.assertIn("watch 1+watch 2", three)
        self.assertIn("weather+watch 3", three)
        alone = [n for n, _, _ in self.deck("Wind Advisory")]     # no room for two days
        self.assertIn("weather", alone)
        self.assertIn("watch 1", alone)

    def test_alone_or_off_gets_the_whole_sign(self):
        self.assertIn("weather", [n for n, _, _ in self.deck()])
        names = [n for n, _, _ in self.deck("Flood", split={"weather": False})]
        self.assertIn("weather", names)
        self.assertIn("watch 1", names)

    def test_everything_sharing(self):
        soon = (NOW + dt.timedelta(days=3)).strftime("%Y-%m-%d")
        sign = {"countdowns": [{"name": "XMAS", "date": soon},
                               {"name": "A NAME TOO LONG FOR HALF", "date": soon}]}
        stocks = {"at": NOW.timestamp(), "up": [["GOOGL", 109.4]], "down": [["BRK-B", -8.2]]}
        deck = ticker.cards(state(), FORECAST, None, NOW, sign=sign, stocks=stocks,
                            conf={**ALL, "split": self.ON})
        names = [n for n, _, _ in deck]
        self.assertEqual(sum("+" in n for n in names), 2, names)
        self.assertIn("countdown 2", names)                       # keeps the full sign
        self.assertEqual(len(names), len(set(names)))
        for n, p, _ in deck:
            if "+" in n:
                self.assertPicture(p.columns)
        whole = ticker.cards(state(), FORECAST, None, NOW, sign=sign, stocks=stocks,
                             conf={**ALL, "split": {k: False for k in self.ON}})
        self.assertEqual(sorted(x for n in names for x in n.split("+")), sorted(n for n, _, _ in whole))

    def test_saved_from_the_page(self):
        self.assertEqual(ticker.settings(None)["split"], signsplit.CAN)
        got = ticker.settings({"settings": {"split": {"stocks": True, "weather": False, "junk": 1}}})
        self.assertEqual((got["split"]["stocks"], got["split"]["weather"], got["split"]["watch"]),
                         (True, False, True))
        self.assertNotIn("junk", got["split"])

    def test_old_data_never_sneaks_in(self):
        deck = self.deck(split=self.ON, generated="2020-01-01T00:00:00-05:00")
        self.assertFalse([n for n, _, _ in deck if "pihole" in n or "nascar" in n])


class Moving(Base):
    def test_wind(self):
        for args, want in (((12, 225), "SW 12 MPH"), ((12, 359), "N 12 MPH"), ((12, 22), "N 12 MPH"),
                           ((12, 23), "NE 12 MPH"), ((12, None), "12 MPH"), ((0, 90), "CALM")):
            self.assertEqual(signsky.breeze(*args), want)
        small, real = [], signlink.two_lines
        for temp in range(-30, 121):                              # nothing runs off the end
            for off in (-30, 0, 15):
                for wind in (0, 8, 25, 104):
                    for way in (None, 0, 225):
                        with patch.object(signlink, "two_lines",
                                          lambda a, b: small.append((a, b)) or real(a, b)):
                            p = ticker.now_parts({"temp": temp, "feels": temp + off, "wind": wind,
                                                  "wind_dir": way, "code": 73}, NOW)
                        self.assertPicture(p.columns)
                        feels, blows = small[-1]
                        self.assertTrue(feels.endswith(str(temp + off)))
                        self.assertTrue(blows == "CALM" or blows.endswith("MPH"))
                        if way and 0 < wind < 100:
                            self.assertIn("SW", blows)

    def test_alerts_that_havent_begun(self):
        def cards(event, start, end):
            doc = {"ts": NOW.timestamp(), "alerts": [{
                "event": event, "onset": (NOW + dt.timedelta(hours=start)).isoformat(),
                "ends": (NOW + dt.timedelta(hours=end)).isoformat()}]}
            return {n: (text(p).strip(), news) for n, p, news in
                    ticker.cards(state(), None, doc, NOW, conf={**ALL, "split": {}})}
        at = lambda h: (NOW + dt.timedelta(hours=h)).strftime("%a %-I%p").upper()
        self.assertEqual(cards("Flood Watch", 30, 90)["watch 1"][0], "FLOOD WATCH " + at(30))
        self.assertEqual(cards("Flood Watch", -2, 90)["watch 1"][0], "FLOOD WATCH TO " + at(90))
        before, during = (cards("High Wind Warning", h, 90)["warning"] for h in (30, -2))
        self.assertEqual(before[0], "HIGH WIND WARNING FROM " + at(30))
        self.assertEqual(during[0], "HIGH WIND WARNING")
        self.assertEqual(before[1], during[1])                    # announced once, not twice

    def test_a_warning_isnt_pushed_off(self):
        card = lambda n, news: (n, [("red", n)], news)
        for hour in (12, 2):                                      # the same by night
            d, t0 = ticker.Director(), dt.datetime(2026, 12, 24, hour).astimezone()
            conf = ticker.settings({"settings": {"secs": {k: 60 for k, _, _ in ticker.CARDS}}})

            def at(s, *deck):
                key, _, _ = d.pick(t0 + dt.timedelta(seconds=s), [("white", "x")], list(deck), None, conf=conf)
                return key[1] if key[0] == "news" else key[0]
            warn, film = card("warning", ("HIGH WIND WARNING",)), card("playing", "HEAT")
            watch, down = card("watch 1", "FLOOD WATCH"), card("outage", ("PLEX",))
            at(0)
            self.assertEqual(at(10, warn), "warning")
            self.assertEqual(at(20, warn, film), "warning")       # used to be the film
            self.assertEqual(at(60, warn, film), "warning")
            self.assertEqual(at(80, warn, film), "playing")       # then it gets its turn
            self.assertEqual(at(90, warn, film, watch), "watch 1")
            self.assertEqual(at(100, warn, film, watch, down), "outage")
            self.assertEqual(at(170, warn, film, watch, down), "watch 1")
            self.assertEqual(at(180, warn, film, watch, card("outage", ("PLEX", "KUMA"))), "outage")
            self.assertEqual(at(190, warn, film), "playing")      # what ended isn't shown late

    def test_every_card_gets_a_turn(self):
        d, noon = ticker.Director(), dt.datetime(2026, 12, 21, 12).astimezone()
        conf, seen = ticker.settings({"settings": {"clock": 10, "secs": {
            k: 10 for k, _, _ in ticker.CARDS}}}), []
        card = lambda n: (n, signlink.Picture([("white", n)], signlink.blank(96)), None)
        for i in range(120):                                      # one that comes and goes
            deck = [card(n) for n in ("now", "news", "nascar", "pihole") + (("dirt",) if i % 4 < 2 else ())]
            key, _, _ = d.pick(noon + dt.timedelta(seconds=10 * i), [("white", "x")], deck, None, conf=conf)
            if key[0] == "card" and (not seen or seen[-1] != key[1:]):
                seen.append(key[1:])
        names = [n for n, _ in seen]
        for i in range(len(names) - 6):
            self.assertLessEqual({"now", "news", "nascar", "pihole"}, set(names[i:i + 6]), names)

    def test_moon_comes_out_at_sunset(self):
        utc = dt.timezone.utc
        with patch.object(sundown, "LAT", 40.7128), patch.object(sundown, "LON", -74.0060):
            # New York: 7:17 AM to 4:32 PM on Dec 22, 5:25 AM to 8:31 PM on Jun 21.
            for day, rise, sets in ((dt.datetime(2026, 12, 22, tzinfo=utc), 12 * 60 + 17, 21 * 60 + 32),
                                    (dt.datetime(2026, 6, 21, tzinfo=utc), 9 * 60 + 25, 24 * 60 + 31)):
                for minute, dark in ((rise - 5, True), (rise + 5, False), (sets - 5, False), (sets + 5, True)):
                    self.assertEqual(ticker.is_dark(day + dt.timedelta(minutes=minute)), dark, (day, minute))
        with patch.object(ticker, "is_dark", return_value=True):
            got = ticker.clock_parts(31, NOW, "SUNNY")
            self.assertIsNone(got.frames)                     
            night = got.columns
            self.assertIn("CLEAR", text(ticker.now_parts({"temp": 30, "code": 0}, NOW)))
        with patch.object(ticker, "is_dark", return_value=False):
            self.assertNotEqual(ticker.clock_parts(31, NOW, "SUNNY").columns, night)

    def test_clock_icon_changes_with_the_minute(self):
        for dark in (True, False):
            with patch.object(ticker, "is_dark", return_value=dark):
                for word in signweather.ICONS:
                    got = [ticker.clock_parts(31, NOW.replace(minute=m), word) for m in range(10, 15)]
                    icons = [signsky.plain(word, dark, m % 4) for m in range(10, 15)]
                    self.assertEqual(len({len(i) for i in icons}), 1, word)     # stays put
                    for a, b in zip(icons, icons[1:]):
                        self.assertNotEqual(a, b, (word, dark))
                    for p in got:
                        self.assertPicture(p.columns)
                        self.assertIsNone(p.frames)                             # one small load

    def test_small_loads(self):
        at = lambda temp, t="12:01 PM", **k: ("clock", (("white", t), ("green", "%d\u00b0" % temp)), True)
        self.assertTrue(ticker.only_degrees(at(34), at(35)))
        self.assertFalse(ticker.only_degrees(at(34, "12:02 PM"), at(35)))
        self.assertFalse(ticker.only_degrees(at(34), None))
        self.assertFalse(ticker.only_degrees(at(34), ("card", "now", 1)))
        self.assertFalse(ticker.only_degrees(at(34), at(35)[:2] + (False,)))     # a setting changed
        timer = lambda n: ("clock", (("white", "12:01    "), ("orange", "%d MIN" % n)), True)
        self.assertFalse(ticker.only_degrees(timer(4), timer(5)))

    def drawn(self, shapes):
        """What the sign makes of text-mode shapes: trimmed, one dot apart."""
        out = []
        for i, (rgb, rows) in enumerate(shapes):
            self.assertLessEqual(len(rows[0]), 16)
            self.assertTrue(any(r[0] == "1" for r in rows) and any(r[-1] == "1" for r in rows))
            out += (signlink.blank(1) if i else []) + signlink.ink(rows, rgb)
        return out

    def test_letters_come_out_the_same(self):
        def same(columns):
            shapes = signlink.as_letters(columns)
            if not shapes:
                return False
            got = self.drawn(shapes)
            self.assertEqual(len(got), 96)
            self.assertIn(columns, (got, got[1:] + got[:1], got[-1:] + got[:-1]))
            return True
        for dark in (True, False):                # every clock there can be
            with patch.object(ticker, "is_dark", return_value=dark):
                for h in range(24):
                    for m in range(h % 3, 60, 7):
                        now = NOW.replace(hour=h, minute=m)
                        for word in signweather.ICONS:
                            for temp in (-12, 5, 34, 101):
                                got = ticker.clock_parts(temp, now, word)
                                got = getattr(got, "columns", None) or signlink.layout(got)
                                self.assertTrue(same(got), (h, m, word, temp, dark))
        for m in range(60):
            self.assertTrue(same(signlink.arrange(ticker.dim_clock(NOW.replace(minute=m)), True)[0]))
        self.assertTrue(same(ticker.watch_parts("WINTER STORM WATCH", NOW, NOW).columns))
        same(ticker.watch_parts("WIND ADVISORY", NOW, NOW).columns)     # right if it can be at all
        self.assertFalse(same(ticker.samples(NOW)["weather"].columns))           # too many colors
        self.assertFalse(same(signlink.blank(96)))

    def test_quick_loads_arent_hidden(self):
        sent = []
        with patch.object(signlink, "_send", lambda a, c, b, t, hide: sent.append((sum(map(len, c)), hide))):
            for parts in (ticker.clock_parts(34, NOW, "SUNNY"), ticker.samples(NOW)["weather"]):
                signlink.show("AA:BB:CC:DD:EE:FF", parts, still=True, brightness=50, hide=True)
        self.assertLess(sent[0][0], 1000)
        self.assertEqual([h for _, h in sent], [False, True])

    def test_dark_while_it_loads(self):
        log, fail = [], []

        class Link:
            def __init__(self, sock): pass
            def open(self): pass
            def brightness(self, level): log.append(level)
            def show(self, contents):
                log.append("show")
                if fail:
                    raise fail.pop()
        with patch.object(signlink, "Link", Link), patch.object(signlink, "_dial"), \
                patch.object(signlink, "QUICK", 0), \
                patch.object(signlink.time, "sleep"):
            def show(**kw):
                log.clear()
                signlink.show("AA:BB:CC:DD:EE:FF", [("white", "HI")], still=True, **kw)
                return log
            self.assertEqual(show(brightness=40, hide=True), [0, "show", 40])
            self.assertEqual(show(brightness=40), [40, "show"])
            self.assertEqual(show(hide=True), ["show"])               # nothing to go back to
            fail.append(OSError("dropped"))
            self.assertEqual(show(brightness=40, hide=True), [0, "show", 40, 0, "show", 40])

    def test_the_sun_is_round_and_moves(self):
        got = signsky.frames("SUNNY")
        for f in got:
            self.assertEqual(f, f[::-1])                                  # left and right
            self.assertEqual(f, [c[::-1] for c in f])                     # top and bottom
            self.assertEqual(f, [list(r) for r in zip(*f)])               # as wide as tall
        rays = [{(x, y) for x in range(16) for y in range(16) if f[x][y] == signsky.O} for f in got]
        for a, b in zip(rays, rays[1:] + rays[:1]):
            self.assertGreaterEqual(len(a ^ b), 12)                       # enough to notice

    def test_forecast_icons_move_in_place(self):
        for word in signweather.ICONS:
            got = [signweather.moving(word, f) for f in range(4)]
            for rows in got:
                self.assertEqual((len(rows), {len(r) for r in rows}), (9, {11}), word)
            self.assertGreater(len({tuple(r) for r in got}), 1, word)
        for card in ticker.forecast_parts(FORECAST, NOW):
            self.assertEqual(len(card.frames), 4)
            for f in card.frames:
                self.assertPicture(f)


class Protocol(Base):
    def test_matches_the_app(self):
        items = [(ord(c), (255, 0, 0), bytes(32)) for c in "HELLO"]
        shapes, body = signlink.encode(items, still=True)
        self.assertEqual(signlink.packet(5, body), APP_HELLO)
        self.assertEqual(len(shapes), 9 + 5 * 47)   # the second L is sent too

    def test_gaps_come_out_as_asked(self):
        """In scrolling text, laid out the way the sign was seen to, and in
        still text, where it's exact."""
        for words, gap in (("HH", 1), ("H H", signlink.WORD), ("H    H", signlink.SECTION)):
            dots = "0".join(rows[0] if any(rgb) else "0" * len(rows[0])
                            for rgb, rows in signlink.compose([("red", words)]))
            still = "".join("1" if any(c[0]) else "0"
                            for c in signlink.typeset([("red", words)]))
            for row in (dots, still):
                self.assertEqual(row, "1100011" + "0" * gap + "1100011", words)
        for gap in range(3, 97):
            self.assertEqual(signlink.width(signlink._spacer(gap)) + 2, gap)

    def test_no_shape_has_blank_edges_or_is_too_wide(self):
        for _, rows in signlink.compose([("red", "".join(signlink.GLYPHS))]):
            self.assertLessEqual(len(rows[0]), 16)
            self.assertTrue(any(r[0] == "1" for r in rows))
            self.assertTrue(any(r[-1] == "1" for r in rows))

    def test_cards_fit_the_sign(self):
        worst = {"daily": {**FORECAST["daily"], "weather_code": [95] * 7,
                           "temperature_2m_max": [101] * 7,
                           "temperature_2m_min": [-10] * 7,
                           "precipitation_probability_max": [100] * 7}}
        decks = [p for _, p, _ in ticker.cards(state(jellyfin=SHOW), worst, None, NOW, conf=ALL)]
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
        self.assertEqual([len(r[0]) for _, r in both], [7, 1, 15, 1, 7])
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
