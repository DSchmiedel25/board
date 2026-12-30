"""Things to see in the sky, bad air, updates, sunsets and a guest's photo."""

import datetime as dt
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PIL import Image

import board
import guestphotos
import jellyfin
import pixooscenes
import signair
import signlink
import signpage
import signrain
import skywatch
import sundown
import test_quiet
import test_together as tt
import ticker
import together
import updates

ZONE = ZoneInfo("America/New_York")
HERE = 42.8, -73.9
INK = ticker.INK
AT = lambda *a: dt.datetime(*a, tzinfo=ZONE)
CSV = ("OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,"
       "CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\r\n"
       "ISS (ZARYA),1998-067A,2026-12-29T12:00:00.000000,15.49,.0006,51.63,120.5,80.2,33.3,0,U,25544,999,1,.00025,.00014,0\r\n")


def cloudy(pct, now):
    first = now.replace(minute=0, second=0, microsecond=0, tzinfo=None)
    return {"hourly": {"time": [(first + dt.timedelta(hours=i)).isoformat(timespec="minutes") for i in range(20)], "cloud_cover": [pct] * 20}}
test_quiet.on()


class Sky(unittest.TestCase):
    def setUp(self):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        skywatch.time.tzset()
        self.addCleanup(skywatch.time.tzset)
        self.addCleanup(lambda: os.environ.update(TZ=old) if old else os.environ.pop("TZ"))

    def test_the_nights_things_peak(self):
        """Checked against the astronomy-engine library when it was written."""
        year = {}
        for i in range(365):
            now = AT(2027, 1, 1, 20) + dt.timedelta(days=i)
            got = skywatch.shower(now)
            if got:
                year[got[0]] = now.strftime("%b %d")
        self.assertEqual(year["QUADRANTIDS"], "Jan 03")
        self.assertEqual(year["PERSEIDS"], "Aug 12")
        self.assertNotIn("GEMINIDS", year)                                    # a full moon that night
        self.assertEqual(skywatch.shower(AT(2027, 1, 4, 3)), ("QUADRANTIDS", "BEFORE DAWN"))         # still that night
        self.assertIsNone(skywatch.shower(AT(2027, 1, 4, 20)))
        start, total = skywatch.eclipse(AT(2028, 1, 11, 20), *HERE)
        self.assertEqual((dt.datetime.fromtimestamp(start, ZONE).strftime("%H:%M"), total), ("22:43", False))
        self.assertIsNone(skywatch.eclipse(AT(2028, 7, 6, 20), *HERE))        # on the other side of the world

    def test_the_station(self):
        o = skywatch.orbit(CSV)
        self.assertIsNone(skywatch.orbit("No GP data found"))
        r = skywatch.station(o, o["at"] + 5000)
        self.assertTrue(6750 < sum(x * x for x in r) ** .5 < 6830)
        found = []
        for node in range(0, 360, 40):                                        # an orbit turned each way in turn
            for t in range(int(o["at"]), int(o["at"]) + 86400, 600):
                p = skywatch.next_pass({**o, "node": node}, t, 600, *HERE)
                if p and (not found or abs(p["start"] - found[-1]["start"]) > 60):
                    found.append({**p, "node": node})
        self.assertTrue(found)
        for p in found:
            self.assertGreaterEqual(p["high"], skywatch.HIGH)
            self.assertTrue(20 <= p["end"] - p["start"] <= 420)
            self.assertLess(skywatch.sun_height(p["start"], *HERE), -5)       # dark here, and sunlit up there
            self.assertTrue(skywatch._seen({**o, "node": p["node"]}, p["start"], *HERE)[2])
        p = found[0]
        o["node"] = p["node"]
        now = dt.datetime.fromtimestamp(p["start"] - 500, ZONE)
        with patch.object(skywatch.next_pass, "__defaults__", HERE):
            got = skywatch.look_up({"orbit": o}, cloudy(10, now), now)
            self.assertEqual((got["kind"], got["from"]), ("iss", p["from"]))
            self.assertIsNone(skywatch.look_up({"orbit": {**o, "at": o["at"] - 9 * 86400}}, cloudy(10, now), now))        # too old to trust
        for sky in (cloudy(90, now), None, {}):                               # or no telling
            self.assertIsNone(skywatch.look_up({"orbit": o}, sky, now))

    def test_the_aurora(self):
        rows = [["time_tag", "kp", "observed", "noaa_scale"], ["2027-02-03 00:00:00", "7.33", "predicted", "G3"], ["2027-02-03 12:00:00", "9.0", "predicted", "G5"]]
        records = [{"time_tag": "2027-02-03T00:00:00", "kp": 7.33}, {"time_tag": "2027-02-03T12:00:00", "kp": 9.0}, {"kp": None}]
        self.assertEqual(skywatch.outlook(rows), skywatch.outlook(records))   # NOAA changed it in 2026
        now = AT(2027, 2, 2, 18)
        with patch.object(skywatch.aurora, "__defaults__", HERE):
            self.assertEqual(skywatch.aurora(skywatch.outlook(records), now), 7.33)      # not the one that's in daylight
            self.assertEqual(skywatch.look_up({"kp": skywatch.outlook(records)}, cloudy(5, now), now)["kind"], "aurora")
            self.assertIsNone(skywatch.aurora([[t, 4] for t, _ in skywatch.outlook(records)], now))
        self.assertTrue(5.5 < skywatch.needed_kp(*HERE) < 6.5)

    def test_only_by_evening_and_only_if_clear(self):
        for hour, pct, want in ((15, 0, None), (17, 0, "meteors"), (17, 80, None)):
            now = AT(2027, 1, 3, hour)
            self.assertEqual((skywatch.look_up({}, cloudy(pct, now), now) or {}).get("kind"), want)

    def test_on_the_sign(self):
        for got in ({"kind": "iss", "at": AT(2027, 1, 3, 22, 42).timestamp(), "from": "NORTHWEST"}, {"kind": "meteors", "at": 0, "name": "X", "when": "AFTER MIDNIGHT"},
                    {"kind": "aurora", "at": 0, "kp": 8}, {"kind": "aurora", "at": 0, "kp": 6.3}, {"kind": "eclipse", "at": AT(2028, 1, 11, 22, 43).timestamp()}):
            self.assertEqual(len(signlink.arrange(skywatch.parts(got, INK))[0]), 96, got)

    def test_keeping_up(self):
        class R:
            text = CSV
            raise_for_status = lambda s: None
            json = lambda s: [{"time_tag": "2027-02-03T00:00:00", "kp": 7}]
        import requests
        with tempfile.TemporaryDirectory() as d, redirect_stderr(StringIO()):
            w = skywatch.Watch(d)
            self.assertEqual(w.due(1000.0 + 9e8), ["orbit", "kp"])
            with patch.object(requests, "get", lambda url, **k: R() if "noaa" in url else (_ for _ in ()).throw(OSError("down"))):
                w.refresh(["orbit", "kp"], 9e8)
            self.assertEqual((w.due(9e8 + 5), "kp" in w.data), (["orbit"], True))       # one doesn't cost the other
            with patch.object(requests, "get", lambda url, **k: R()):
                w.refresh(["orbit"], 9e8)
            self.assertEqual(skywatch.Watch(d).due(9e8 + 60), [])             # through a restart


class Around(unittest.TestCase):
    def test_air(self):
        for aqi, want in ((None, None), (42, None), (100, None), (101, "POOR"), (151, "UNHEALTHY"), (230, "VERY BAD"), (400, "HAZARDOUS")):
            self.assertEqual((signair.level(aqi) or (None,))[0], want)
            if want:
                self.assertEqual(len(signlink.arrange(signair.parts(aqi, INK))[0]), 96, aqi)
        a = signair.Air()
        self.assertEqual(a.now(lambda *x: {"current": {"us_aqi": 125.0}}, 1000), 125)
        self.assertEqual(a.now(lambda *x: 1 / 0, 1000 + 3600), 125)           # not asked again yet
        self.assertIsNone(a.now(lambda *x: None, 1000 + signair.OLD))
        for odd in (None, {}, {"current": None}, {"current": {"us_aqi": "x"}}, []):
            with redirect_stderr(StringIO()):
                self.assertIsNone(signair.Air().now(lambda *x: odd, 5))

    def test_updates(self):
        import requests
        out, have = {"Jellyfin": "v12.1.0", "Pi-hole": "v6.4.1", "Home Assistant": "2026.12.3", "Uptime Kuma": "2.5.13"}, ["12.1.0"]
        names = {repo: n for n, repo in updates.WATCHED.items()}

        def get(url, **k):
            r = type("R", (), {})()
            tag = out[names["/".join(url.split("/")[4:6])]]
            r.raise_for_status = lambda: None if tag else (_ for _ in ()).throw(OSError("404"))
            r.json = lambda: {"tag_name": tag}
            return r
        with tempfile.TemporaryDirectory() as d, patch.object(requests, "get", get), redirect_stderr(StringIO()):
            u = updates.Releases(d, {"Jellyfin": lambda: have[0]})
            u.refresh(1000)
            self.assertEqual(u.news(1000), [])                                # the first look only learns
            out.update({"Jellyfin": "v13.0", "Pi-hole": "v6.4.9", "Home Assistant": "2027.1.0", "Uptime Kuma": ""})
            u.refresh(2000)
            self.assertEqual(u.news(2000), [{"name": "Jellyfin", "v": "13.0"}, {"name": "Home Assistant", "v": "2027.1"}])
            u = updates.Releases(d, {"Jellyfin": lambda: have[0]})
            u.refresh(3000)
            self.assertEqual(len(u.news(3000)), 2)
            have[0] = "13.0.1"                                                # installed, so that's that
            u.refresh(4000)
            self.assertEqual([n["name"] for n in u.news(4000)], ["Home Assistant"])
            self.assertEqual(u.news(2000 + updates.NEWS_FOR), [])
            late = updates.Releases(tempfile.mkdtemp(dir=d), {"Jellyfin": lambda: "12.0.2"})      # already behind
            late.refresh(1000)
            self.assertEqual(late.news(1000), [{"name": "Jellyfin", "v": "13.0"}])
        for new in ([{"name": "Home Assistant", "v": "2027.1"}], [{"name": n, "v": "1.0"} for n in updates.WATCHED]):
            self.assertTrue(signlink.arrange(updates.parts(new, INK)))

    def test_sunset(self):
        with patch.object(sundown, "LAT", 42.8), patch.object(sundown, "LON", -73.9):
            for day, want in (((2026, 12, 30), "16:3"), ((2027, 6, 21), "20:3")):
                sundown._last[:] = None, None
                self.assertTrue(dt.datetime.fromtimestamp(sundown.sets(AT(*day, 9)), ZONE).strftime("%H:%M").startswith(want))
        sundown._last[:] = None, None
        with patch.object(sundown, "LAT", 80), patch.object(sundown, "LON", 0):
            self.assertIsNone(sundown.sets(AT(2027, 6, 21, 9)))
        sundown._last[:] = None, None
        p = ticker.sunset_parts()
        self.assertEqual((len(p.frames), {len(f) for f in p.frames}, len(p.frames) * p.ms), (8, {96}, 60000))
        first, last = p.frames[0][0][8], p.frames[-1][95][8]
        self.assertTrue(first[0] > 200 > last[0] and last[2] > last[0])       # amber to indigo
        now = AT(2026, 12, 30, 16, 32)
        names = lambda jf: [c[0] for c in ticker.all_cards({"jellyfin": jf}, None, None, now, home={"sunset": 5.0})]
        self.assertIn("sunset", names({}))
        self.assertNotIn("sunset", names({"playing": True, "title": "X"}))    # don't interrupt a movie

    def test_every_scene_draws(self):
        for said in ({"scene": "storm", "word": w, "mins": 20} for w in ("RAIN", "SNOW", "ICE", "STORMS", "?")):
            pixooscenes.draw(said)
        for name in pixooscenes.SCENES:
            for said in ({"scene": name}, {"scene": name, "top": "A long line of words", "low": "Another long line of them", "aqi": 301, "word": "HAZARDOUS"}):
                got = pixooscenes.draw(said)
                frames = got[0] if isinstance(got, tuple) else [got]
                self.assertTrue(len(frames) <= 60 and all(f.size == (64, 64) and f.mode == "RGB" for f in frames), name)


class SnowAhead(unittest.TestCase):
    """The night of Dec 29, 2026: a 50% chance of an inch after 1 AM, and the sign said nothing."""

    NOW = dt.datetime(2026, 12, 29, 17, 20)

    def doc(self, rows, now=None):
        """rows is {hours from now: (cm, code, chance)}."""
        top = (now or self.NOW).replace(minute=0)
        hours = [rows.get(i, (0, 3, 10)) for i in range(27)]
        return {"hourly": {"time": [(top + dt.timedelta(hours=i)).isoformat(timespec="minutes") for i in range(27)],
                           **{k: [h[n] for h in hours] for n, k in enumerate(("snowfall", "weather_code", "precipitation_probability"))}}}

    def lines(self, rows, now=None):
        got = signrain.ahead(self.doc(rows, now), now or self.NOW)
        return got and signrain.ahead_lines(got)

    def test_that_night(self):
        night = {h: (.3, 71, 55) for h in range(9, 16)}                       # from 1 AM
        self.assertEqual(self.lines(night), ("SNOW AT 1 AM", "ABOUT AN INCH"))
        self.assertEqual(self.lines({9: (.05, 71, 55), 10: (.1, 71, 60)}), ("SNOW AT 1 AM", "UNDER AN INCH"))        # little, but likely
        self.assertIsNone(self.lines({9: (.05, 71, 30), 10: (.1, 71, 30)}))
        self.assertIsNone(self.lines({9: (.2, 71, 90)}))                      # one stray flurry
        self.assertIsNone(self.lines({h: (1, 73, 90) for h in range(21, 26)}))           # tomorrow afternoon can wait
        self.assertIsNone(self.lines({}))

    def test_the_rest(self):
        self.assertEqual(self.lines({h: (2, 75, 95) for h in range(3, 12)}), ("SNOW AT 7 PM", "5-9 INCHES"))
        self.assertEqual(self.lines({6: (0, 66, 40)}), ("ICE AT 10 PM", "SLICK ROADS"))
        self.assertEqual(self.lines({h: (1, 73, 95) for h in range(1, 6)}), ("MORE SNOW", "1-3 INCHES"))              # it's started
        self.assertIsNone(self.lines({1: (.6, 73, 95)}))                      # and nearly done
        # Two spells a long way apart are two.
        self.assertEqual(self.lines({4: (.6, 71, 80), 5: (.6, 71, 80), 14: (5, 75, 80)}), ("SNOW AT 8 PM", "UNDER AN INCH"))
        for bad in (None, {}, {"hourly": {}}, {"hourly": {"time": ["2026-12-29T20:00"], "snowfall": [None], "weather_code": [71]}}):
            self.assertIsNone(signrain.ahead(bad, self.NOW))
        for cm in (0, 1, 2.5, 5, 40, 100):
            for word in ("SNOW", "ICE"):
                for at in (None, dt.datetime(2026, 12, 30, 12)):
                    parts = signrain.ahead_parts({"word": word, "at": at, "cm": cm}, "white", "white")
                    self.assertEqual(len(signlink.arrange(parts)[0]), 96)

    def test_it_speaks_up_even_at_night(self):
        conf = ticker.settings({"settings": {"from": "22:00", "to": "07:00"}})
        for hour, card, news, want in ((23, "snow", "SNOW", "news"), (2, "soon", "SNOW", "news"), (2, "soon", "ICE", "news"), (2, "soon", "RAIN", "clock"), (18, "soon", "RAIN", "news")):
            d, now = ticker.Director(), AT(2026, 12, 30, hour)
            d.pick(now, [("white", "1:00")], [], (), conf, None)
            got = d.pick(now + dt.timedelta(seconds=10), [("white", "1:00")], [(card, [("white", "X    ")], news)], (), conf, None)
            self.assertEqual(got[0][0], want, (hour, card, news))

    def test_the_whole_way_through(self):
        doc = self.doc({h: (.3, 71, 55) for h in range(9, 16)})
        now = self.NOW.replace(tzinfo=ZONE)
        deck = {c[0]: c for c in ticker.all_cards({}, doc, None, now)}
        self.assertEqual((deck["snow"][2], "SNOW AT 1 AM" in deck["snow"][1][0][1]), ("SNOW", True))
        n = ticker.Now([], [], {}, ticker.settings(None), None, home={}, snow=signrain.ahead(doc, now))
        said = ticker.companion(("news", "snow", 1), n, now.timestamp())["words"]["snow"][0]
        self.assertEqual((said["top"], said["low"]), ("Snow 1 am", "About an inch"))
        self.assertEqual(len(pixooscenes.draw(said)[0]), pixooscenes.FRAMES)


class Snap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for p in (patch.object(guestphotos, "HOME", tmp.name + "/g"), patch.object(ticker, "DATA_DIR", tmp.name), patch.object(board, "DATA_DIR", tmp.name)):
            p.start()
            self.addCleanup(p.stop)
        self.now = AT(2026, 12, 30, 19)
        self.ts = self.now.timestamp()

    def keep(self, who, ago, state=guestphotos.SHOWN):
        return guestphotos.keep(Image.new("RGB", (64, 64), (200, 60, 20)), who, state, self.ts - ago)

    def home(self):
        return {"snap": ticker.snapped(self.now)}

    def test_whose_and_which(self):
        self.assertIsNone(ticker.snapped(self.now))
        self.keep("Sam", 400)
        self.keep("Jo", 5, guestphotos.WAITING)                               # not looked at yet
        self.assertIsNone(ticker.snapped(self.now))
        a, b, c = self.keep("Sam", 60), self.keep("Jo", 40), self.keep("Sam", 20)
        self.assertEqual(ticker.snapped(self.now), {"who": "Sam", "names": [a, c]})
        n = ticker.Now([], [], {}, ticker.settings(None), None, home=self.home())
        doc = ticker.companion(("news", "snap", 1), n, self.ts)
        self.assertEqual(doc["words"]["snap"], [{"photo": a}, {"photo": c}])
        self.assertEqual(board.scene_picture(doc["words"]["snap"][0]).getpixel((5, 5)), (200, 60, 20))
        self.assertEqual(board.scene_picture({"photo": "../../etc/passwd"}).size, (64, 64))
        self.assertEqual(tt.Together().names(70, [(0, {"cards": ["snap"], "words": doc["words"], "id": "s"})]), ["scene", "photo"])
        with open(self.dir + "/screens.json", "w") as f:
            json.dump({"photos": {"guests": False}}, f)
        self.assertIsNone(ticker.snapped(self.now))                           # they're switched off
        self.assertTrue(b)

    def test_what_it_says(self):
        for who in ("Sam", "", "Bartholomew Smith", "Somebody With A Long Name"):
            for many in (1, 3):
                parts = ticker.signhome.snap_parts({"who": who, "names": ["x"] * many}, INK)
                self.assertTrue(signlink.arrange(parts))
        self.assertEqual([t.strip() for _, t in ticker.signhome.snap_parts({"who": "Sam", "names": ["x"] * 2}, INK)], ["2 PHOTOS FROM", "SAM"])

    def test_the_lamps_cue(self):
        self.keep("Sam", 10)
        conf = ticker.settings(None)
        n = ticker.Now([], [], {}, conf, None, home=self.home())
        got = ticker.cue(("news", "snap", 1), n, self.ts)
        want = jellyfin.colors_of(Image.new("RGB", (64, 64), (200, 60, 20)))["title"]
        self.assertEqual(got, {"color": want, "until": self.ts + 120})
        self.assertEqual(ticker.cue(("news", "sunset", 1), n, self.ts)["color"], "#ff7a18")
        for pick in (("card", "soon", 1), ("clock", ()), ("news", "outage", 1), ("off",), ("message", ("a", (1,)), 1)):
            self.assertIsNone(ticker.cue(pick, n, self.ts), pick)
        off = ticker.Now([], [], {}, ticker.settings({"settings": {"lamp": False}}), None, home=self.home())
        self.assertIsNone(ticker.cue(("news", "soon", 1), off, self.ts))

    def test_the_lamp_switch(self):
        with patch.object(signpage, "DATA_DIR", self.dir), patch.object(signpage, "SIGN", self.dir + "/sign.json"), redirect_stdout(StringIO()):
            signpage.handle({"do": "settings", "changed": "lamp"})
            self.assertFalse(ticker.settings(signpage.load())["lamp"])
            signpage.handle({"do": "settings", "changed": "scrolls", "scrolls": "3"})
            self.assertFalse(ticker.settings(signpage.load())["lamp"])
            signpage.handle({"do": "settings", "changed": "lamp", "lamp": "on"})
            self.assertTrue(ticker.settings(signpage.load())["lamp"])
            for ip, there in (("", False), ("10.0.0.9", True)):
                with patch.object(signpage, "LIFX_IP", ip):
                    self.assertEqual('id="d_lamp"' in signpage.page(), there)


class Matching(unittest.TestCase):
    def test_only_their_own_picture(self):
        for card in together.SCENES:
            self.assertEqual(together.match({card: [card, 30]}, card), [card, 30])
            self.assertEqual(together.match({"now": [card, 30]}, "now")[0], "weather")


if __name__ == "__main__":
    unittest.main()
