"""Reminders, the Pi's health and holidays."""
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import board
import control
import guest
import pixoohome
import pixoomodern
import pixootype
import signhome
import signholiday
import signlink
import signpage
import signpower
import sysnet
import test_quiet
import ticker

NOW = dt.datetime(2026, 12, 23, 16, 20).astimezone()                      # a Wednesday
INK = ticker.Ink()
def text(parts):
    return " ".join("".join(t for _, t in parts).split())
test_quiet.on()


class Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = d = tmp.name
        for mod, name, value in (
                (signpage, "DATA_DIR", d), (ticker, "DATA_DIR", d), (board, "DATA_DIR", d), (control, "DATA_DIR", d),
                (signpage, "SIGN", os.path.join(d, "sign.json")), (guest, "GUESTS", os.path.join(d, "guests.json"))):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)

    def assertFits(self, parts):
        self.assertIsInstance(parts, signlink.Picture)
        self.assertEqual(len(parts.columns), signlink.WIDTH)
        self.assertTrue(all(len(c) == signlink.HEIGHT for c in parts.columns))

    # ---- reminders
    def test_reminders(self):
        self.assertIn("name", signpage.handle({"do": "chore", "name": "", "at": "18:00"}))
        self.assertIn("time", signpage.handle({"do": "chore", "name": "x", "at": "25:00"}))
        c = {"id": "a", "name": "TRASH", "at": "18:00", "days": [2]}      # Wednesdays
        sign, on = {"chores": [c]}, lambda day, h: dt.datetime(2026, 12, day, h).astimezone()
        self.assertEqual([len(signhome.due(sign, on(23, h))) for h in (17, 18, 23)], [0, 1, 1])
        self.assertEqual([len(signhome.due(sign, on(24, h))) for h in (1, 5, 6, 19)], [1, 1, 0, 0])
        self.assertTrue(signhome.finish(sign, "a", on(24, 1)))            # after midnight, still last night's
        self.assertEqual(signhome.due(sign, on(24, 1)), [])
        self.assertFalse(signhome.finish(sign, "a", on(24, 1)))
        self.assertEqual(len(signhome.due(sign, on(30, 18))), 1)          # and back next week
        once = {"chores": [{"id": "b", "name": "CALL", "at": "09:00", "days": [], "date": "2026-12-24"}]}
        self.assertEqual([len(signhome.due(once, on(d, 10))) for d in (23, 24, 26)], [0, 1, 1])
        self.assertTrue(signhome.finish(once, "b", on(26, 10)))
        self.assertEqual(once["chores"], [])
        self.assertEqual(signhome.due({"chores": [{"id": "x"}, {"id": "y", "at": "zz", "days": [1]}]}, NOW), [])
        for name in ("TRASH", "TRASH TONIGHT", "FEED THE DOGS DINNER NOW"):
            self.assertFits(signhome.chore_parts(name, INK))

    def test_reminder_from_the_page(self):
        now = dt.datetime.now().astimezone()
        ago = (now - dt.timedelta(minutes=2)).strftime("%H:%M")
        self.assertEqual(signpage.handle({"do": "chore", "name": "trash", "at": ago,
                                          **{"day%d" % i: "on" for i in range(7)}}), "")
        self.assertEqual(signhome.due(signpage.load(), now), [])          # starts with the next one
        with signpage.changing() as d:
            d["chores"] = [{"id": "z", "name": "DOGS <b>", "at": ago, "days": list(range(7))}]
        page = signpage.page()
        self.assertIn("DOGS &lt;b&gt;", page)
        self.assertNotIn("{{", page)
        guest.add("Sam")
        token = guest.guests()[0]["token"]
        if ago < now.strftime("%H:%M"):                                   # not just after midnight
            self.assertNotIn("DOGS", guest.page(token, "n"))
            self.assertIn("can't", guest.finish(token, {"id": "z"}))
            signpage.handle({"do": "rules", "name": "Sam", "on": "on", "chores": "on"})
            self.assertIn("DOGS &lt;b&gt;", guest.page(token, "n"))
            self.assertEqual(guest.finish(token, {"id": "z"}), "")
            self.assertEqual(signhome.due(signpage.load(), now), [])
        signpage.handle({"do": "unchore", "name": "z"})
        self.assertEqual(signpage.load()["chores"], [])

    # ---- the Pi
    def test_pi(self):
        kinds = lambda s: [k for k, _ in signhome.troubles(s)]
        fine = {"temp_c": 62, "disks": [{"mount": "/", "pct": 60}, {"mount": "/mnt/media", "pct": 95}],
                "throttled": {"uv_now": False, "uv_ever": True}, "net": {"wan": {"loss": 0}, "tailscale": {"up": True}}}
        self.assertEqual(kinds(fine), [])
        for s in ({}, None, fine):
            self.assertEqual(signhome.pi_parts(s, INK), [])
        bad = {"temp_c": 83, "disks": [{"mount": "/", "pct": 93}, {"mount": "/mnt/media", "pct": 0, "missing": True}],
               "throttled": {"uv_now": True}, "net": {"wan": {"loss": 100}, "tailscale": {"up": False}}}
        self.assertEqual(kinds(bad), ["power", "hot", "full PI", "gone MEDIA", "internet", "tailscale"])
        for one in ({"temp_c": 83}, {"disks": bad["disks"]}, {"disks": [{"mount": "/", "pct": 100}]}):
            self.assertFits(signhome.pi_parts(one, INK))
        for s in ({}, fine, bad):
            self.assertEqual(pixoomodern.pi(board, s).size, (64, 64))
        self.assertTrue([d for d in sysnet.disks([self.dir]) if d["missing"]])
        self.assertNotIn("missing", sysnet.disks(["/"])[0])
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump({"sysnet": bad}, f)
        rows = control.pi_rows()
        for words in ("83", "Too low", "93% full", "Missing", "Down"):
            self.assertIn(words, rows)

    # ---- holidays
    def test_holidays(self):
        on, d = signholiday.choices(None), dt.date
        self.assertFalse(on["hanukkah"])
        for day, key, words in (
                (d(2026, 12, 16), None, None), (d(2026, 12, 17), "christmas", ""), (d(2026, 12, 25), "christmas", "MERRY CHRISTMAS"),
                (d(2026, 12, 26), None, None), (d(2026, 12, 31), "newyear", "NEW YEAR'S EVE"), (d(2027, 1, 1), "newyear", "HAPPY NEW YEAR"),
                (d(2027, 3, 28), "easter", "HAPPY EASTER"), (d(2028, 4, 16), "easter", "HAPPY EASTER"), (d(2027, 5, 31), "memorial", "MEMORIAL DAY"),
                (d(2027, 9, 6), "labor", "LABOR DAY"), (d(2026, 11, 26), "thanksgiving", "HAPPY THANKSGIVING"),
                (d(2026, 10, 26), "halloween", ""), (d(2027, 7, 5), None, None)):
            got = signholiday.today(day, on)
            self.assertEqual((got and got[0], got and got[3]), (key, words), day)
        both = signholiday.choices({"hanukkah": True, "christmas": False})
        self.assertEqual(signholiday.today(d(2027, 12, 25), both)[0], "hanukkah")
        day = d(2026, 1, 1)
        while day.year < 2028:                                            # every one can be drawn
            found = signholiday.today(day, {**on, "hanukkah": True})
            if found:
                self.assertEqual(len(signholiday.art(found[2])), 16)
                if found[3]:
                    self.assertFits(signholiday.parts(found))
                frames, _ = pixoomodern.holiday(board, found)
                self.assertEqual({f.size for f in frames}, {(64, 64)})
                self.assertLessEqual(len(frames), 60)                     # as many as the Pixoo takes
            day += dt.timedelta(days=1)

    def test_holiday_clock_colors_take_turns(self):
        at = lambda h, m: [c for c, _ in ticker.clock_parts(None, dt.datetime(2026, 12, 24, h, m), colors=("red", "green"))]
        self.assertEqual(at(9, 10)[:4], ["red", "green", "red", "green"])
        self.assertEqual(at(9, 11)[:4], ["green", "red", "green", "red"])
        self.assertEqual([at(9, 58)[0], at(9, 59)[0], at(10, 0)[0], at(10, 1)[0]], ["red", "green", "red", "green"])
        three = [ticker.clock_parts(None, dt.datetime(2027, 7, 4, 8, m), colors=signholiday.RWB)[0][0] for m in range(4)]
        self.assertEqual(three, [*signholiday.RWB, signholiday.RWB[0]])

    def test_holiday_clock_still_changes_at_once(self):
        state = lambda t: {"generated": t.isoformat(), "weather": {"temp": 32, "code": 73}}
        for day in (dt.date(2026, 12, 25), dt.date(2027, 7, 4), dt.date(2026, 11, 26)):
            found = signholiday.today(day, signholiday.choices(None))
            for minute in range(0, 1440, 7):
                t = dt.datetime.combine(day, dt.time(minute // 60, minute % 60)).astimezone()
                columns, _ = signlink.arrange(ticker.face(state(t), t, INK, found), True)
                sent = signlink.encode(signlink._items(signlink.as_letters(columns)), still=True)
                self.assertLess(sum(map(len, sent)), signlink.QUICK)

    def test_midnight(self):
        year = dt.datetime(2027, 1, 1).astimezone()
        at = lambda s: year + dt.timedelta(seconds=s)
        self.assertEqual([bool(signholiday.takeover(at(s))) for s in (-61, -60, -1, 0, 299, 300)],
                         [False, True, True, True, True, False])
        self.assertEqual([signholiday.takeover(at(s))[0][2] for s in (-60, -45, -10, -3)], ["1:00", "0:50", "0:10", "0:10"])
        for s in range(-60, 300, 5):
            columns, _ = signlink.arrange(signholiday.takeover(at(s))[1], True)
            self.assertTrue(signlink.as_letters(columns), s)
        t, looks = at(-75), []
        while t < at(310):
            t += dt.timedelta(seconds=min(10, signholiday.wake(t, 10) or 10))
            looks.append((t - year).total_seconds())
        self.assertTrue(any(0 <= x < .2 for x in looks))                  # on the stroke
        n = ticker.Now([("white", "11:59 PM")], [], {"settings": {}}, ticker.settings(None), None)
        for off, want in ((None, "party"), ({"settings": {"holidays": {"newyear": False}}}, "clock")):
            n.conf = ticker.settings(off)
            pick, _, _ = ticker.choose(n, at(5), ticker.Director())
            self.assertEqual(pick[0], want)
        n.conf = ticker.settings(None)
        said = ticker.companion(("party", 2027, 1), n, at(-30).timestamp())
        self.assertEqual((said["timer"]["ends"], said["timer"]["name"], said["party"]), (year.timestamp(), "2027", True))
        n.sign = {"off": True}
        self.assertEqual(ticker.choose(n, at(5), ticker.Director())[0][0], "off")
        for left in (60, 9.4, .2):
            self.assertEqual(pixoomodern.party(board, "2027", left).size, (64, 64))

    # ---- losing power
    WIND = ("* WHAT...Southeast winds 20 to 30 mph with gusts up to 50 mph expected.\n\n* IMPACTS...Gusty winds will "
            "blow around unsecured objects.\nTree limbs could be blown down and a few power outages may result.")

    def outlook(self, gusts=lambda h: 15, rain=lambda h: 0, snow=lambda h: 0, temp=lambda h: 45, code=lambda h: 3):
        hours = range(-24, 60)                                            # from the top of this hour
        top = NOW.replace(minute=0, tzinfo=None)
        return {"hourly": {"time": [(top + dt.timedelta(hours=h)).isoformat(timespec="minutes") for h in hours],
                           "wind_gusts_10m": [gusts(h) for h in hours], "precipitation": [rain(h) for h in hours],
                           "snowfall": [snow(h) for h in hours], "temperature_2m": [temp(h) for h in hours],
                           "weather_code": [code(h) for h in hours]}}

    def risk(self, alerts=(), now=NOW, **k):
        doc = {"ts": now.timestamp(), "alerts": list(alerts)}
        return signpower.read(signpower.risk(self.outlook(**k), doc, now), now)

    def test_what_alerts_say(self):
        for words, level in ((self.WIND, 1), ("", 0), (None, 0), ("Trees may fall. Widespread power outages are expected.", 2),
                             ("Power\noutages are possible.", 1), ("Prolonged power outages could occur.", 2),
                             ("Power outages are not expected.", 0), ("Flooding of rivers, creeks, streams.", 0)):
            self.assertEqual(signpower.mentions(words), level, words)

    def test_outage_risk(self):
        self.assertIsNone(self.risk())                                    # an ordinary day
        self.assertIsNone(self.risk(gusts=lambda h: 40 if 5 < h < 9 else 10))
        self.assertIsNone(self.risk(snow=lambda h: 3 if 5 < h < 12 else 0, temp=lambda h: 15))   # dry powder
        # Hours 9 to 27 from 4 PM are 1 AM to 7 PM on the 24th.
        blow = lambda peak: lambda h: peak if 10 <= h <= 27 else 20
        advisory = {"event": "Wind Advisory", "onset": "2026-12-24T01:00:00-05:00", "ends": "2026-12-24T19:00:00-05:00", "power": 1}
        flood = {"event": "Flood Watch", "onset": "2026-12-24T01:00:00-05:00", "ends": "2026-12-25T01:00:00-05:00", "power": 0}
        got = self.risk([advisory, flood], gusts=blow(50))
        self.assertEqual((got["level"], got["gust"], got["why"]), (1, 50, ["wind", "nws"]))
        self.assertEqual(signpower.when(got, NOW), "THU 1AM-7PM")
        self.assertEqual(signpower.when(got, NOW + dt.timedelta(hours=12)), "UNTIL 7PM")
        self.assertIn("Gusts to 50 mph", signpower.reasons(got))
        self.assertEqual(self.risk([advisory])["why"], ["nws"])           # its word is enough
        self.assertEqual(self.risk(gusts=blow(60))["level"], 2)
        self.assertIsNone(self.risk(gusts=blow(42)))
        self.assertEqual(self.risk(gusts=blow(42), rain=lambda h: 2)["level"], 1)       # soaked ground
        self.assertEqual(self.risk([{**advisory, "event": "Ice Storm Warning"}])["level"], 2)
        ice = dict(code=lambda h: 66 if 6 < h < 12 else 3, temp=lambda h: 30)
        self.assertEqual([(r and r["level"], r and r["why"]) for r in (
            self.risk(rain=lambda h, m=m: m if 6 < h < 12 else 0, **ice) for m in (.2, 1, 3))],
            [(None, None), (1, ["ice"]), (2, ["ice"])])
        self.assertEqual(self.risk(snow=lambda h: 3 if 5 < h < 12 else 0, temp=lambda h: 32)["why"], ["snow"])
        self.assertIsNone(self.risk(gusts=lambda h: 60 if h > 45 else 10))                # too far off to say
        self.assertIsNone(self.risk(gusts=lambda h: 60 if h < 0 else 10))                 # been and gone
        two = self.risk(gusts=lambda h: 50 if h in (5, 6, 30) else 10)
        self.assertEqual(two["end"].hour, 22)                             # the next one is another day's
        for bad in (None, {}, {"hourly": {}}, {"hourly": {"time": ["2026-12-24T01:00"], "wind_gusts_10m": [None]}}):
            self.assertIsNone(signpower.risk(bad, None, NOW))
        for bad in (None, {}, [], {"start": "x"}, {"start": NOW.isoformat(), "end": NOW.isoformat(), "level": 1}):
            self.assertIsNone(signpower.read(bad, NOW))

    def test_outage_risk_shows(self):
        blow = lambda h: 62 if 10 <= h <= 27 else 20
        for level, gusts in ((1, lambda h: 47 if 3 <= h <= 40 else 5), (2, blow)):
            got = self.risk(gusts=gusts)
            self.assertEqual(got["level"], level)
            for later in range(0, 30, 3):
                self.assertFits(signpower.parts(got, NOW + dt.timedelta(hours=later), INK))
            self.assertEqual(pixoomodern.power(board, got, NOW).size, (64, 64))
        self.assertEqual(text(signpower.parts(got, NOW, INK)), "HIGH OUTAGE RISK THU 1AM-7PM")
        self.assertEqual(pixoomodern.power(board, None, NOW).size, (64, 64))
        self.assertEqual(signpower.parts(None, NOW, INK), [])
        now = dt.datetime.now().astimezone()
        self.assertNotIn("Power outage risk:", signpage.page())
        s = ticker.Sources()
        s.outlook_try = ticker.time.monotonic()                           # don't go and ask
        alert = {"ts": now.timestamp(), "alerts": [{"event": "High Wind Warning", "power": 2,
                 "onset": (now + dt.timedelta(hours=3)).isoformat(), "ends": (now + dt.timedelta(hours=9)).isoformat()}]}
        s._outlook(alert, now)
        self.assertIn("Power outage risk: high", signpage.page())
        self.assertTrue(pixoohome.power_now(self.dir, now))
        names = [n for n, _, _ in ticker.cards({}, None, None, now, home=ticker.home_now(now))]
        self.assertIn("power", names)
        s._outlook({"ts": now.timestamp(), "alerts": []}, now)            # called off
        self.assertNotIn("Power outage risk:", signpage.page())

    # ---- the Pixoo's lettering
    def test_weather_takes_turns_with_the_typed_one(self):
        look = pixoomodern.LOOK
        with patch.dict(look, typed=False, seed=0):
            turns = lambda style: [(pixoomodern.next_look(style), look["typed"])[1] for _ in range(4)]
            self.assertEqual(turns("both"), [True, False, True, False])
            self.assertEqual((turns("typed"), turns("modern")), ([True] * 4, [False] * 4))
            look["typed"] = True
            self.assertTrue(pixoomodern.moves(board, "weather", {**board.DEMO_WX, "code": 0}))
            self.assertFalse(pixoomodern.moves(board, "weather", {}))
            pixoomodern.weather(board, {}, {}, {"status": "OFFLINE"})              # still says there's none
            img = board.SCREENS["weather"]({}, {}, board.DEMO_WX, {}, phase=60)
            self.assertEqual(getattr(img, "size", None), (64, 64))
        with tempfile.TemporaryDirectory() as tmp, patch.object(control, "STATE", os.path.join(tmp, "screens.json")), \
                patch.object(control, "DATA_DIR", tmp), patch.object(board, "DATA_DIR", tmp):
            self.assertEqual(control.load()["weather_look"], "both")
            self.assertEqual(control.save({**control.load(), "weather_look": "typed"}), "")
            self.assertEqual([control.load()["weather_look"], board.settings()["weather_look"]], ["typed", "typed"])

    def test_typed_weather_always_fits(self):
        import pixooterm as term
        write, wide = pixoomodern.write, pixoomodern.wide
        for words in (*term.NAMES.values(), "CLEAR", "MOSTLY CLEAR"):
            self.assertLessEqual(wide(words, 6, True), 60, words)
        for words in (w for group in term.QUIPS.values() for w in group):
            self.assertLessEqual(wide("> " + words, 6, True), 55, words)
        seen = []

        def spy(img, x, y, text, *a):
            seen.append((text, x + wide(text, 6, True), y))
            write(img, x, y, text, *a)
        for code in (*term.NAMES, 42):
            for dark in (False, True):
                for i, theme in enumerate((None, "christmas", "halloween", "july4", "patrick")):
                    wx = {"code": code, "temp": (-24, 104, 31, 72, 55)[i], "feels": (-40, 112, 20, 72, 55)[i], "high": 104, "low": -24,
                          "wind": (0, 45, 12, 26, 3)[i], "wind_dir": (None, 315, 225, 90, 0)[i], "status": "STALE" if i == 4 else "OK"}
                    for t in (0, .5, 1.2, 1.35, 2.2, 3.1, 4.6, 6.3, 7.9, 9.4, 12.8, 40):
                        self.assertEqual(term.screen(spy, wide, wx, t, i + code, dark, theme).size, (64, 64))
        term.screen(spy, wide, {"temp": 5}, 9)                                      # next to nothing known
        self.assertEqual({s for s in seen if s[1] > 64 or not 9 <= s[2] <= 63}, set())
        self.assertIn("HO HO HO!", {s[0] for s in seen})

    def test_typed_weather_pictures(self):
        import pixelart
        for what in ("sun", "night", "part", "cloud", "fog", "rain", "snow", "ice", "storm"):
            for t in (0, 1, 2.65, 7, 40):
                img = Image.new("RGB", (64, 64))
                pixelart.scene(img, what, t, 45, 3, 90)
                box = img.getbbox()
                self.assertTrue(box and box[1] >= 2 and box[3] <= pixelart.LOW + 1, (what, box))      # clear of the words

    def test_day_pictures_follow_the_forecast(self):
        kind = lambda *day: pixoomodern.day_kind(day)
        for code, want in ((0, "sun"), (1, "sun"), (2, "part"), (3, "cloud"), (45, "cloud"), (53, "rain"), (65, "rain"),
                           (73, "snow"), (81, "rain"), (86, "snow"), (95, "storm"), (99, "storm")):
            self.assertEqual(kind("THU", 40, 30, 100, code), want, code)
        self.assertEqual(kind("THU", 60, 41, 100), "rain")          # saved before the code was asked for
        self.assertEqual(kind("THU", 30, 21, 100, None), "snow")
        self.assertEqual(kind("THU", 60, 41, None), "part")

    def test_each_display_has_its_own_holiday_switch(self):
        day = dt.datetime(2026, 12, 23, 12).astimezone()
        for sign, pixoo in ((True, True), (True, False), (False, True), (False, False)):
            saved = {"festive": {"sign": sign, "pixoo": pixoo}}
            self.assertEqual(bool(signholiday.today(day, signholiday.shown(saved, "sign"))), sign)
            self.assertEqual(bool(signholiday.today(day, signholiday.shown(saved, "pixoo"))), pixoo)
        for saved in ({}, None, {"festive": "x"}):                  # never touched: both on
            self.assertTrue(signholiday.today(day, signholiday.shown(saved, "pixoo")))

    def test_new_year_countdown_follows_each_switch(self):
        eve = dt.datetime(2026, 12, 31, 23, 59, 30).astimezone()
        for sign, pixoo in ((True, True), (True, False), (False, True), (False, False)):
            conf = ticker.settings({"settings": {"festive": {"sign": sign, "pixoo": pixoo}}})
            self.assertEqual((conf["sign_days"]["newyear"], conf["pixoo_days"]["newyear"]), (sign, pixoo))
            n = ticker.Now([], [], {}, conf, None)
            told = ticker.companion(("clock", "11:59"), n, eve.timestamp())
            self.assertEqual((told["party"], bool(told["timer"])), (pixoo, pixoo))

    def test_pixoo_brightness(self):
        at = lambda h, m=0: dt.datetime(2026, 12, 23, h, m)
        with tempfile.TemporaryDirectory() as tmp, patch.object(signpage, "SIGN", os.path.join(tmp, "sign.json")), \
                patch.object(signpage, "DATA_DIR", tmp), patch.object(board, "DATA_DIR", tmp):
            now = lambda h, m=0, old="auto": pixoohome.brightness(tmp, at(h, m), old)
            self.assertEqual((now(12), now(21, 59), now(22), now(5, 59), now(6)), (75, 75, 12, 12, 75))
            self.assertEqual((now(12, old=40), now(23, old=40)), (40, 40))      # the one level picked before
            self.assertEqual(signpage.handle({"do": "settings", "clock": "90"}), "")
            self.assertEqual(now(12, old=40), 40)                               # saving something else keeps it
            self.assertEqual(signpage.handle({"do": "brightness", "day": "80", "night": "7", "pixoo_day": "55", "pixoo_night": "0",
                                              "from": "23:30", "to": "07:00"}), "")
            self.assertEqual((now(12, old=40), now(23, 29), now(23, 30), now(6, 59), now(7)), (55, 55, 0, 0, 55))
            conf = ticker.settings(signpage.load())
            self.assertEqual((conf["day"], conf["night"], conf["clock"]), (80, 7, 90))
            page = signpage.bright()
            for key, value in (("day", 80), ("night", 7), ("pixoo_day", 55), ("pixoo_night", 0)):
                self.assertRegex(page, 'name="%s" min="0" max="100" step="1" value="%d"' % (key, value))
            # It changes while a screen is up, but isn't sent over and over.
            sent, ticks = [], iter(range(100, 200, 2))
            dev = type("Dev", (), {"set_brightness": lambda self, v: sent.append(v)})()
            with patch.object(board.time, "monotonic", lambda: next(ticks)), \
                    patch.object(pixoohome, "brightness", side_effect=[55, 55, 30, 30]):
                board.shine(dev)
                for _ in range(3):
                    board.shine(dev, check=True)
            self.assertEqual(sent, [55, 30])

    def test_pixoo_dresses_up_only_near_a_holiday(self):
        xmas = signholiday.today(dt.date(2026, 12, 23), signholiday.choices({}))
        self.assertTrue(xmas)
        args = board.DEMO_DIRT, board.DEMO_JF, board.DEMO_WX, {}
        for name in ("flag", "weather", "nascar", "services"):
            with patch.object(pixoohome, "theme", lambda *a: None):
                plain = board.SCREENS[name](*args)
            with patch.object(pixoohome, "theme", lambda *a: xmas):
                frames, _ms = board.SCREENS[name](*args)
                moving = board.SCREENS[name](*args, phase=3)
            self.assertNotIsInstance(plain, tuple)
            self.assertNotIsInstance(moving, tuple)
            self.assertEqual(len(frames), 2)
            self.assertNotEqual(list(frames[0].getdata()), list(frames[1].getdata()))
            self.assertIsNone(pixoomodern.THEME)

    def test_words_are_crisp_and_fit(self):
        written, lines, real = [], {}, pixoomodern.write

        def write(img, x, y, text, size=9, fill=(255, 255, 255), bold=False, align="l"):
            before = img.copy()
            real(img, x, y, text, size, fill, bold, align)
            changed = {b for a, b in zip(before.getdata(), img.getdata()) if a != b}
            self.assertLessEqual(changed, {tuple(fill)}, text)            # every dot fully lit, or untouched
            w = pixoomodern.wide(text, size, bold)
            left = x - {"l": 0, "m": w / 2, "r": w}[align]
            written.append((text, left, left + w, y))
            lines.setdefault(id(img), (img, []))[1].append(written[-1])      # kept, so ids stay unique
        m, b, wx = pixoomodern, board, board.DEMO_WX
        risk = lambda level, hours: {"level": level, "start": NOW + dt.timedelta(hours=hours), "gust": 104, "why": ["wind"],
                                     "end": NOW + dt.timedelta(hours=hours + 18)}
        with patch.object(m, "write", write):
            for temp in (-24, -4, 7, 68, 104):
                for code in (0, 3, 63, 73, 95):
                    m.weather(b, {}, {}, {**wx, "temp": temp, "code": code, "high": 104, "low": -24,
                                          "days": [("WED", 104, -24, 100, 95), ("SAT", 7, -4, 0, 73), ("MON", 71, 55, None)]})
            for state in ("racing", "rained", "watch", "dark"):
                m.dirt_tracks(b, {**b.DEMO_DIRT, "rows": [{**r, "state": state, "prob": 100} for r in b.DEMO_DIRT["rows"]]}, {}, wx)
            m.nascar(b, {}, {}, wx)
            m.race_field(b, {}, {}, {"nascar": {"field": {"venue": "INDIANAPOLIS ROAD COURSE", "label": "Starting lineup", "rows": [
                [str(i), "STENHOUSE JR."] for i in range(1, 4)]}}})
            m.services(b, {}, {}, wx)
            m.services(b, {}, {}, {})
            m.jellyfin(b, {}, {"title": "X", "sub": "S12E104 A very long episode name", "pct": 5}, wx)
            for found in ([], ["Trash"], ["Feed the dogs dinner now", "A very long reminder indeed", "Gym", "Bills", "One too many"]):
                m.reminders(NOW, found)
            for s in ({}, {"temp_c": 104, "disks": [{"mount": "/", "pct": 100}, {"mount": "/mnt/backupdrive", "pct": 100, "missing": True}],
                           "mem": {"pct": 100}}, {"temp_c": 50, "throttled": {"uv_now": True}},
                      {"temp_c": 50, "net": {"tailscale": {"up": False}}}, {"temp_c": 50, "net": {"wan": {"loss": 100}}}):
                m.pi(b, s)
            for found in (None, risk(1, 9), risk(2, 20), risk(1, -2), {**risk(1, 9), "gust": 0, "why": ["snow"]},
                          {**risk(1, 9), "gust": 0, "why": ["nws"]}):
                m.power(b, found, NOW)
            for words in ("HIGH WIND WARNING FROM THU 1AM", "SEVERE THUNDERSTORM WARNING", "FLOOD WATCH THU 1AM", "WINTER WEATHER ADVISORY TO THU 11PM",
                          "LAKE EFFECT SNOW WARNING FROM WED 11PM", "RAIN IN 20 MIN", "SNOW IN 5 MIN", "SOMETHING NEW", ""):
                m.alert(b, [words])
            for left in (35999, 3600, 600, 9, 0, -1):
                m.timer(b, {"name": "PEPPERONI", "secs": 36000, "ends": 1000 + left}, 1000)
            for left in (60, 9.5, .1):
                m.party(b, "2027", left)
            for h in signholiday.HOLIDAYS:
                for _, words in h[6][:2]:
                    m.holiday(b, (h[0], h[2], h[3], words))
        self.assertGreater(len(written), 300)
        self.assertEqual([w for w in dict.fromkeys(written) if w[1] < 0 or w[2] > 64.5 or not 7 <= w[3] <= 63], [])
        clash = {(a[0], c[0]) for _, screen in lines.values() for i, a in enumerate(screen) for c in screen[i + 1:]
                 if abs(a[3] - c[3]) < 7 and a[1] < c[2] and c[1] < a[2]}
        self.assertEqual(clash, set())
        self.assertEqual(pixootype.wide("Caf\u00e9"), pixootype.wide("Cafe"))
        self.assertEqual(pixootype.wide("\U0001f600"), 0)
        shapes = [tuple(map(tuple, pixootype._face("small")[c][1])) for c in "ABCDEFGHIJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz0123456789"]
        self.assertEqual(len(set(shapes)), len(shapes))                   # no two alike, but 0 and O, and I and l

    # ---- together
    def test_on_the_sign_and_the_pixoo(self):
        sign = {"chores": [{"id": "a", "name": "TRASH", "at": "16:00", "days": [2]}]}
        with open(signpage.SIGN, "w") as f:
            json.dump(sign, f)
        state = {"generated": NOW.isoformat(), "weather": {"temp": 28, "code": 73}, "sysnet": {"temp_c": 90}}
        deck = {n: (text(p), news) for n, p, news in ticker.cards(state, None, None, NOW, sign=sign)}
        self.assertEqual((deck["chore 1"][0], deck["pi"][0]),
                         ("TRASH", "PI IS HOT 90\u00b0C"))
        self.assertNotIn("holiday", deck)                                 # two days early
        self.assertEqual(pixoohome.plans(self.dir, NOW), ["TRASH"])
        for due in ([], ["Trash tonight"], ["A long reminder about something"] * 9):
            self.assertEqual(pixoomodern.reminders(NOW, due).size, (64, 64))
        for name in ("agenda", "pi", "holiday"):
            board.SCREENS[name]({}, {}, {}, {})
        # What was saved about the news, the calendar and the rooms before they were taken out does no harm.
        gone = ["news", "agenda", "inside"]
        old = {"settings": {"cards": dict.fromkeys(gone, True), "order": [*gone, "pihole"], "secs": dict.fromkeys(gone, 60), "lead": 60,
                            "match": {k: ["agenda", 30] for k in gone}, "pages": {"news": True}, "always": gone, "colors": {"news.text": "#ff0000"},
                            "back": {"news": {"pick": "7d", "at": "", "until": 9e9}}},
               "show": {"card": "news", "at": NOW.timestamp()}}
        conf = ticker.settings(old)
        self.assertEqual(conf["order"][0], "pihole")
        self.assertNotIn("news", {*conf["cards"], *conf["order"], *conf["match"], *conf["pages"], *conf["secs"], *conf["back"]})
        with open(signpage.SIGN, "w") as f:
            json.dump(old, f)
        page = signpage.page(pixoo=control.pixoo_parts())
        for word in ("News", "Calendar", "Inside temperature", "{{"):
            self.assertNotIn(word, page)
        self.assertNotIn("news", {n for n, _, _ in ticker.cards(state, None, None, NOW, sign=old)})
        # A reminder at night waits for morning; the card has its own turn by day.
        d, night = ticker.Director(), NOW.replace(hour=2)
        key = lambda t: d.pick(t, [("white", "x")], [("chore 1", [("white", "T")], "1")])[0][0]
        self.assertEqual([key(night), key(night + dt.timedelta(seconds=10))], ["clock", "clock"])


if __name__ == "__main__":
    unittest.main()
