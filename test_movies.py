"""Intermissions, new movies, and picking one to watch."""

import datetime as dt
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import control
import jellyfin
import movies
import pixoomodern
import signlink
import signpage
import test_together as tt
import test_quiet
import ticker
import together

NOW = dt.datetime(2026, 12, 29, 20, 0).astimezone()
T = NOW.timestamp()
INK = ticker.INK


def session(name="Heat", paused=False, total=170, at=50, **item):
    return {"UserName": "d", "NowPlayingItem": {"Name": name, "Id": name, "Type": "Movie", "MediaType": "Video", "RunTimeTicks": total * 6e8, **item},
            "PlayState": {"IsPaused": paused, "PositionTicks": at * 6e8}}


def film(n, name=None, mins=100, year=2000, poster=True):
    return {"Id": "id%s" % n, "Name": name or "Movie %s" % n, "ProductionYear": year, "RunTimeTicks": mins * 6e8,
            "ImageTags": {"Primary": "x"} if poster else {}}


def jpeg():
    out = io.BytesIO()
    jellyfin.example().save(out, "JPEG")
    return out.getvalue()
test_quiet.on()


class Intermission(unittest.TestCase):
    def test_what_counts(self):
        rest = jellyfin.Rest()
        jf = lambda **k: jellyfin.build([session(**k)], {})
        self.assertIsNone(rest.on(jf(), T))
        self.assertIsNone(rest.on(jf(paused=True), T + 5))                    # maybe only skipping back
        self.assertEqual(rest.on(jf(paused=True), T + 15), T + 5)
        self.assertIsNone(rest.on(jf(paused=True), T + 5 + jellyfin.LONGEST))            # fell asleep
        self.assertIsNone(rest.on(jf(), T + 700))
        self.assertIsNone(rest.on(jf(paused=True), T + 705))
        self.assertIsNone(rest.on({}, T + 800))
        for at in (0, 60):
            self.assertIsNone(rest.on(jf(paused=True, Type="Audio", MediaType="Audio"), T + 900 + at))
        self.assertEqual(jf()["left"], 120)
        self.assertIsNone(jf(total=0)["left"])
        # Somebody else still watching is what's playing.
        both = jellyfin.build([session("A", paused=True, at=1), session("B", at=90)], {})
        self.assertEqual((both["title"], both["paused"]), ("B", False))

    def test_on_the_sign(self):
        for left in (None, 1, 48, 99, 120, 605):
            for inks in (None, {"title": "#ff2020"}):
                parts = movies.paused_parts({"rest": 1, "left": left, "inks": inks}, INK)
                columns, _ = signlink.arrange(parts)[:2]
                self.assertEqual(len(columns), 96, left)
        self.assertEqual([t.strip() for _, t in parts], ["INTERMISSION", "10H 5M LEFT"])
        self.assertEqual(movies.paused_parts({"paused": True, "left": 5}, INK), [])

    def pick(self, director, at, paused, messages=(), hour=20, news=()):
        now = NOW.replace(hour=hour) + dt.timedelta(seconds=at)
        deck = [("now", [("white", "NOW 34    ")], None), *news] + (
            [("paused", movies.paused_parts({"rest": 1, "left": 48}, INK), None)] if paused else [])
        return director.pick(now, [("white", "8:00")], deck, messages, ticker.settings(None))[0]

    def test_it_holds_until_play(self):
        for hour in (20, 2):
            d = ticker.Director()
            self.assertEqual(self.pick(d, 0, False, hour=hour)[0], "clock")
            keys = {self.pick(d, at, True, hour=hour) for at in range(10, 500, 10)}
            self.assertEqual({k[:2] for k in keys}, {("card", "paused")})
            self.assertEqual(len(keys), 1)                                    # sent once
            self.assertEqual(self.pick(d, 510, False, hour=hour)[0], "clock")
        # A message, and trouble, still come through.
        d = ticker.Director()
        self.pick(d, 0, True)
        said = [{"text": "HI", "color": "white", "sent": T + 15, "until": T + 9999, "from": "Sam"}]
        self.assertEqual(self.pick(d, 20, True, said)[0], "message")
        self.assertEqual(self.pick(d, 30, True, said, news=[("outage", [("red", "DOWN: X    ")], ("x",))])[:2], ("news", "outage"))

    def test_on_the_pixoo(self):
        art = jellyfin.cover(jellyfin.example())
        for left in (None, 5, 48, 131):
            for a in (art, None):
                self.assertEqual(pixoomodern.jellyfin(None, {}, {"art": a, "rest": 1, "left": left, "title": "X"}, {}).size, (64, 64))
        self.assertEqual(pixoomodern.poster(None, "A Very Long Title That Has No Poster At All").size, (64, 64))

        bath = lambda at: {"playing": True, "title": "X", "paused": 20 <= at < 220, "art_id": "x", "video": True}
        t = tt.Together()
        # Going with the sign.
        rest = {"cards": ["paused"], "id": "p", "break": True}
        got = t.play(300, [(0, {}), (30, rest), (222, {"id": "2"})], bath=bath)
        during = [n for at, n in got if 30 <= at < 220]
        self.assertEqual(during, ["jellyfin"])
        self.assertTrue(any(220 <= at <= 226 and n == "photo" for at, n in got), got)
        # A message gets its turn, then it's back.
        got = t.names(200, [(0, rest), (60, {"cards": ["message"], "id": "m", "break": True}), (100, rest)],
                      bath=lambda at: {**bath(50)})
        self.assertEqual(got, ["jellyfin", "message", "jellyfin"])
        # Switched off for the sign, or the Pixoo's side of it is: photos.
        self.assertNotIn("jellyfin", t.names(200, [(0, {"break": False})], bath=bath))
        # With no sign it works by itself.
        got = t.play(300, [], bath=bath)
        self.assertTrue(any(30 <= at <= 60 and n == "jellyfin" for at, n in got), got)


class New(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.items = [film(n) for n in range(5)]

    def lib(self):
        return movies.Library(self.dir, "http://x", "k")

    def names(self, lib, at=T):
        return [n["title"] for n in lib.news(at)]

    def test_only_what_is_really_new(self):
        lib = self.lib()
        lib.take(self.items, T)
        self.assertEqual(self.names(lib), [])                                 # not the whole library
        lib.take(self.items + [film(5)], T)
        self.assertEqual(self.names(self.lib()), ["Movie 5"])                 # through a restart
        lib.take(self.items[:2], T)
        lib.take(self.items + [film(5)], T)                                   # a drive that went away and came back
        self.assertEqual(self.names(lib), [])
        lib.take(self.items + [film("better", "Movie 3")], T)
        self.assertEqual(self.names(lib), [])                                 # a better copy
        lib.take(self.items + [film("remake", "Movie 3", year=2026)], T)
        self.assertEqual(self.names(lib), ["Movie 3"])
        self.assertEqual(self.names(lib, T + movies.NEWS_FOR), [])

    def test_waits_for_the_poster(self):
        lib = self.lib()
        lib.take(self.items, T)
        bare = self.items + [film(9, "file.name.1080p", poster=False)]
        lib.take(bare, T)
        self.assertEqual(self.names(lib), [])
        lib.take(self.items + [film(9, "Real Name")], T + 300)
        self.assertEqual(self.names(lib, T + 300), ["Real Name"])
        lib.take(self.items + [film(10, poster=False)], T + 400)
        lib.take(self.items + [film(10, poster=False)], T + 400 + movies.PATIENCE)
        self.assertEqual(self.names(lib, T + 400 + movies.PATIENCE), ["Movie 10"])

    def test_asks_only_when_it_needs_to(self):
        asked, count = [], [5]

        def get(base, key, path, raw=False, wait=0):
            asked.append(path.split("?")[0])
            return {"MovieCount": count[0]} if path == "/Items/Counts" else {"Items": self.items}
        lib = self.lib()
        with patch.object(jellyfin, "_get", get):
            for _ in range(3):
                lib.refresh(T)
            self.assertEqual(asked.count("/Items"), 1)
            self.items, count[0] = self.items + [film(7)], 6
            lib.refresh(T)
        self.assertEqual(self.names(lib), ["Movie 7"])
        with patch.object(jellyfin, "_get", side_effect=OSError), patch("sys.stderr", io.StringIO()):
            lib._try(T)                                                       # says so, and carries on
        with patch.object(jellyfin, "_get", return_value={"MovieCount": 0, "Items": []}):
            fresh = movies.Library(tempfile.mkdtemp(dir=self.dir), "x", "k")
            fresh.refresh(T)
            self.assertEqual(fresh.ids, set())                                # not everything next time

    def test_what_it_says(self):
        new = [{"id": str(n), "title": "Film %d" % n, "year": 2026, "at": T} for n in range(12)]
        self.assertEqual("".join(t for _, t in movies.new_parts(new[:1], INK)).split(), ["NEW", "IN", "LIBRARY", "FILM", "0", "2026"])
        self.assertEqual(movies.new_parts(new, INK)[0][1].strip(), "12 NEW MOVIES")
        self.assertEqual(len(signlink.arrange(movies.new_parts(new, INK))[0]), 96)
        self.assertEqual(len(movies.posters(new)), 3)
        # It pops up once, by day, and then takes turns.
        said = lambda new, now, d: d.pick(now, [("white", "8:00")], ticker.cards({}, None, None, now, home={"new": new}), (), ticker.settings(None))[0]
        d = ticker.Director()
        said([], NOW, d)
        self.assertEqual(said(new[:1], NOW + dt.timedelta(seconds=10), d)[:2], ("news", "new"))
        d = ticker.Director()
        night = NOW.replace(hour=3)
        said([], night, d)
        self.assertEqual(said(new[:1], night + dt.timedelta(seconds=10), d)[0], "clock")

    def test_the_pixoo_gets_the_posters(self):
        new = [{"id": "a", "title": "Film", "year": 2026, "at": T}]
        n = ticker.Now([], [], {}, ticker.settings(None), None, new=new)
        doc = ticker.companion(("news", "new", 5), n, T)
        self.assertEqual((doc["words"]["new"], doc["match"]["new"]), ([{"id": "a", "title": "Film"}], ["poster", 30]))
        self.assertEqual(tt.Together().names(60, [(0, {"cards": ["new"], "words": doc["words"], "id": "n"})]), ["poster", "photo"])
        turns = [(20 * i, {"cards": ["roulette"], "words": {"roulette": doc["words"]["new"]}, "id": str(i),
                           "match": {"roulette": together.USUAL["roulette"]}}) for i in range(4)]
        self.assertEqual(tt.Together().names(80, turns), ["poster"])           # no photo between them
        self.assertEqual(together.match({"now": ["poster", 30]}, "now")[0], "weather")          # only for movies


class Roulette(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.films, self.asked, self.down = [film(n, mins=60 + n * 10) for n in range(12)], [], False
        control._choices[:] = None, 0
        for p in (patch.object(signpage, "DATA_DIR", tmp.name), patch.object(signpage, "SIGN", os.path.join(tmp.name, "sign.json")),
                  patch.object(control, "_jelly", lambda: ("http://x", "k")), patch.object(jellyfin, "_get", self.get),
                  patch.object(ticker, "level_at", lambda *a: 100)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: control._choices.__setitem__(slice(None), (None, 0)))

    def get(self, base, key, path, raw=False, wait=0):
        if self.down:
            raise OSError("down")
        url = urlsplit(path)
        self.asked.append((url.path, {k: v[0] for k, v in parse_qs(url.query).items()}))
        if raw:
            return jpeg()
        return {"/Users": [{"Id": "u1", "Name": "Dave", "LastActivityDate": "2026-12-01"}, {"Id": "u2", "Name": "Sam", "LastActivityDate": "2026-12-20"},
                           {"Id": "u3", "Name": "Gone", "Policy": {"IsDisabled": True}}],
                "/Genres": {"Items": [{"Name": "Comedy"}, {"Name": "Sci-Fi & Fantasy"}]}, "/Items": {"Items": list(self.films)}}[url.path]

    def test_picks_three_that_fit(self):
        got = control.movie_picks({"most": "90", "genre": "Sci-Fi & Fantasy", "user": "u1"})
        self.assertEqual(len(got["picks"]), 3)
        saved = signpage.load()["roulette"]
        self.assertTrue(all(p["mins"] <= 90 and p["ink"] for p in saved["picks"]))
        ask = next(q for p, q in self.asked if p == "/Items")
        self.assertEqual((ask["userId"], ask["Filters"], ask["Genres"], ask["IncludeItemTypes"]), ("u1", "IsUnplayed", "Sci-Fi & Fantasy", "Movie"))
        self.assertEqual(signpage.load()["show"]["card"], "roulette")
        self.assertTrue(got["picks"][0]["poster"].startswith("data:image/jpeg"))
        self.assertEqual(control.movie_choices()["user"], "u1")               # remembers who

    def test_three_more_are_different(self):
        seen = []
        for _ in range(4):
            control.movie_picks({"most": "0"})
            seen += [p["id"] for p in signpage.load()["roulette"]["picks"]]
        self.assertEqual(len(set(seen)), 12)
        self.assertEqual(len(control.movie_picks({})["picks"]), 3)            # then around again

    def test_nonsense_and_trouble(self):
        self.assertEqual(control.movie_choices()["user"], "u2")               # who watched last
        self.assertEqual([u["name"] for u in control.movie_choices()["users"]], ["Sam", "Dave"])
        control.movie_picks({"user": "../x", "genre": "<b>", "most": "9e9"})
        ask = [q for p, q in self.asked if p == "/Items"][-1]
        self.assertEqual((ask["userId"], "Genres" in ask), ("u2", False))
        self.films = [film(1, mins=0), film(2, mins=200)]
        self.assertIn("Nothing unwatched", control.movie_picks({"most": "90"})["error"])
        self.assertEqual(len(control.movie_picks({})["picks"]), 2)
        with signpage.changing() as d:
            d["off"] = True
        self.assertIn("The sign is off", control.movie_picks({})["said"])

    def test_taking_turns(self):
        control.movie_picks({})
        sign = signpage.load()
        picks, at = sign["roulette"]["picks"], sign["show"]["at"]
        self.assertEqual([movies.turn(picks, at, at + s) for s in (-1, 0, 19, 20, 119, 120)], [None, 0, 0, 1, 5, None])
        long = {**picks[0], "title": "A TITLE THAT TAKES UP SEVERAL LINES OF THE SIGN TO SAY"}
        for p in [*picks, long, {**long, "year": None, "mins": 0}]:
            self.assertTrue(ticker.signpages.turn(movies.pick_parts([p], 0)).frames is None or p["title"] == long["title"])
        with tempfile.TemporaryDirectory() as home, patch.object(ticker, "DATA_DIR", home), patch.object(ticker, "_web", return_value=None), \
                patch.object(ticker, "JELLYFIN_KEY", ""), patch.object(ticker, "STOCKS_KEY", ""), patch.object(ticker.threading, "Thread"):
            src, d, keys = ticker.Sources(), ticker.Director(), []
            # At 3 PM, whenever this runs. Worked out once, or it jumps as the hour changes.
            shift = dt.datetime.fromtimestamp(at).astimezone().replace(hour=15, minute=0).timestamp() - at
            for s in range(0, 140, 10):
                now = dt.datetime.fromtimestamp(at + s + shift).astimezone()
                with open(os.path.join(home, "sign.json"), "w") as f:
                    json.dump({**sign, "show": {**sign["show"], "at": at + shift}}, f)
                n = src.look(now)
                pick, parts, _ = ticker.choose(n, now, d)
                if pick not in keys:
                    keys.append(pick)
                    doc = ticker.companion(pick, n, now.timestamp())
                    if pick[1] == "roulette":
                        self.assertEqual(doc["words"]["roulette"][0]["id"], picks[pick[2][1] % 3]["id"])
                        self.assertEqual(ticker.label(pick), "Movie picks")
            self.assertEqual([k[2][1] for k in keys if k[1] == "roulette"], [0, 1, 2, 3, 4, 5])

    def test_the_page(self):
        import http.client
        import threading
        srv = control.ThreadingHTTPServer(("127.0.0.1", 0), control.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def ask(method, body=None, **head):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port)
            c.request(method, "/movies", body, head)
            r = c.getresponse()
            return r.status, r.read()
        with patch.object(control.Handler, "log_message"), patch("builtins.print"):
            self.assertEqual(json.loads(ask("GET")[1])["genres"], ["Comedy", "Sci-Fi & Fantasy"])
            self.assertEqual(len(json.loads(ask("POST", "most=0")[1])["picks"]), 3)
            self.assertEqual(ask("POST", "most=0", Origin="http://evil.example")[0], 403)
            self.down, control._choices[0] = True, None
            self.assertIn("didn't answer", json.loads(ask("GET")[1])["error"])
        self.assertIn('id="movies"', signpage.page(pixoo={"MOVIES": signpage.MOVIES, "BRIGHT": ""}))
        self.assertNotIn('id="movies"', signpage.page())


if __name__ == "__main__":
    unittest.main()
