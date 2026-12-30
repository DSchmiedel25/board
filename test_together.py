"""The Pixoo going with the sign: python -m unittest test_together."""
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import board
import needed
import control
import signpage
import test_quiet
import ticker
import together

T0 = 1_800_000_000.0
test_quiet.on()


class Done(BaseException):                # past everything the loop catches
    pass


class Clock:
    def __init__(self):
        self.now, self.end, self.events = T0, None, []

    def time(self):
        return self.now

    monotonic = time

    def sleep(self, seconds):
        self.now += max(seconds, .001)
        while self.events and self.events[0][0] <= self.now:
            self.events.pop(0)[1]()
        if self.now >= self.end:
            raise Done


class Device:
    def set_brightness(self, level):
        pass

    def push_image(self, img):
        pass

    def push_frames(self, frames, ms):
        pass


class Together(unittest.TestCase):
    def play(self, seconds, says, photos=("a.png", "b.png"), pin=None, screens=None, bath=None, dirt=None, always=None):
        """Run the Pixoo for a while. says: [(at, what the sign says)].
        Gives back [(seconds in, screen)], each as it comes up."""
        clock, seen = Clock(), []
        clock.end = T0 + seconds
        cfg = {"screens": screens, "pin": pin, "dwell": {}, "brightness": "auto", "command_id": 0,
               "command": None, "race_scroll_speed": 5, "weather_look": "modern", "always": always or []}
        wx = {"rain": 0, "wind": 5, "code": 1, "nascar": {}}

        def draw(name):
            def screen(*a, **k):
                at = round(clock.now - T0)
                if not seen or seen[-1][1] != name or name == "photo":
                    seen.append((at, name))
                return Image.new("RGB", (64, 64))
            return screen
        with tempfile.TemporaryDirectory() as d:
            def say(doc):
                with open(os.path.join(d, together.FILE), "w") as f:
                    json.dump({"at": clock.now, "mode": "photos", "off": False, "cards": [], "id": "x",
                               "words": {c: [c.upper()] for c in doc.get("cards", []) if c in (*together.ALERTS, "message")}, "timer": None,
                               "match": {c: together.USUAL.get(c, ["", 30]) for c in doc.get("cards", [])},
                               **doc}, f)
            for at, doc in says:
                # The sign repeats itself every minute until it has something new.
                stop = min([a for a, _ in says if a > at] + [seconds])
                for again in range(at, stop, 60):
                    clock.events.append((T0 + again, lambda doc=doc: say(doc)))
            clock.events.sort(key=lambda e: e[0])
            while clock.events and clock.events[0][0] <= T0:
                clock.events.pop(0)[1]()
            with patch.object(board, "time", clock), patch.object(board, "DATA_DIR", d), \
                    patch.object(board, "SCREENS", {n: draw(n) for n in board.SCREENS}), \
                    patch.object(board, "alert_picture", draw("alert")), \
                    patch.object(board, "message_picture", draw("message")), \
                    patch.object(board, "timer_picture", draw("timer")), \
                    patch.object(board, "poster_picture", draw("poster")), \
                    patch.object(board, "scene_picture", draw("scene")), \
                    patch.object(board, "fetch", lambda: (dirt or {}, {}, wx, {})), \
                    patch.object(board, "fetch_jellyfin", lambda: {**(bath(clock.now - T0) if callable(bath) else bath or {})}), \
                    patch.object(board, "settings", lambda: cfg), patch.object(board, "mirror"), \
                    patch.object(board, "photo_list", lambda: list(photos)), \
                    patch.object(needed, "screen", needed.screen if always is not None else lambda *a: True), \
                    patch.object(board.pixoohome, "holiday_now", lambda *a: None), \
                    patch.object(board.pixoohome, "plans", lambda *a: []), \
                    patch.object(board, "race_candidates", lambda nc: [{"rows": [("1", "BELL", "")], "series": "CUP"}]), \
                    patch.object(board, "is_race_night", lambda now=None: False):
                with self.assertRaises(Done):
                    board.run(Device())
        return seen

    def names(self, *a, **k):
        out = []
        for _, n in self.play(*a, **k):
            if not out or out[-1] != n:
                out.append(n)
        return out

    def test_photos_unless_the_sign_has_a_match(self):
        for cards in ([], ["stocks"], ["countdown"], ["pihole"]):
            self.assertEqual(self.names(200, [(0, {"cards": cards})]), ["photo"])
        got = self.play(200, [(0, {}), (60, {"cards": ["now"], "id": "1"}), (120, {"id": "2"})])
        weather = [at for at, n in got if n == "weather"]
        self.assertEqual(len(weather), 1)
        self.assertTrue(60 <= weather[0] <= 73, weather)           # a photo gets to finish
        after = [e for e in got if e[0] > weather[0]][0]
        self.assertEqual((after[1], after[0] - weather[0]), ("photo", 20))

    def test_each_card_has_the_right_screen(self):
        for card, want in (("weather", "weather"), ("freeze", "weather"), ("soon", "alert"), ("watch", "alert"),
                           ("message", "message"), ("outage", "services")):
            self.assertEqual(self.names(60, [(0, {"cards": [card]})]), [want, "photo"], card)
        self.assertEqual(self.names(60, [(0, {"cards": ["freeze", "pihole"]})]), ["weather", "photo"])
        self.assertEqual(self.names(60, [(0, {"cards": ["playing"]})]), ["photo"])
        self.assertEqual(self.names(60, [(0, {"cards": ["playing"]})], bath={"playing": True, "title": "X"}),
                         ["jellyfin", "photo"])
        # Switched off on the control page stays off.
        self.assertEqual(self.names(60, [(0, {"cards": ["pihole"]})], screens={"photo", "weather"}), ["photo"])

    def test_a_warning_cuts_in_at_once(self):
        warn = {"cards": ["warning"], "id": "w", "words": {"warning": ["HIGH WIND WARNING"]}}
        for before in ({}, {"cards": ["now"], "id": "1"}, {"cards": ["outage"], "id": "1"},
                       {"timer": {"name": "", "secs": 900, "ends": T0 + 900}}):
            got = self.play(160, [(0, before), (15, warn)])
            self.assertEqual([at for at, n in got if n == "alert"], [15], before)
            self.assertEqual([at for at, n in got if at > 15][0], 75)     # a full minute
        got = self.play(160, [(0, warn), (10, {"cards": ["outage"], "id": "o"})])
        self.assertEqual([n for _, n in got][:3], ["alert", "services", "photo"])

    def test_an_alert_always_has_its_words(self):
        now = dt.datetime(2026, 12, 23, 15).astimezone()
        conf = ticker.settings(None)
        want = {"WIND ADVISORY": "WIND ADVISORY TO THU 11AM", "FLOOD WATCH": "FLOOD WATCH TO THU 11AM"}
        parts = lambda n: ticker.watch_parts(n, now + dt.timedelta(hours=20), now)
        full = [("watch 1", parts("WIND ADVISORY"), None), ("watch 2", parts("FLOOD WATCH"), None),
                ("weather", ticker.samples(now)["weather"], None)]
        for pick, words in (("watch 1", ["WIND ADVISORY"]), ("watch 1+watch 2", ["WIND ADVISORY", "FLOOD WATCH"]),
                            ("weather+watch 2", ["FLOOD WATCH"])):          # sharing the sign, or not
            n = ticker.Now([], [(pick, [("white", "SHARED")], None)], {}, conf, None, full)
            self.assertEqual(ticker.companion(("card", pick, 1.0), n, now.timestamp())["words"],
                             {"watch": [want[w] for w in words]}, pick)
        # Picked by hand on the page when there isn't one: the example's words.
        n = ticker.Now([], [], {}, conf, {"card": "soon", "parts": ticker.samples(now)["soon"]}, [])
        self.assertEqual(ticker.companion(("show", "soon", 1), n, now.timestamp())["words"],
                         {"soon": [{"scene": "storm", "word": "RAIN", "mins": 20}]})

    def test_messages_come_with_their_name(self):
        now = dt.datetime(2026, 12, 21, 12).astimezone()
        ts, conf = now.timestamp(), ticker.settings(None)
        msgs = [{"text": t, "color": "red", "sent": ts + i, "until": ts + 900, "from": w, "who": ""}
                for i, (t, w) in enumerate((("HI", "Sam"), ("YO", "Sam"), ("MINE", "")))]
        n = ticker.Now([], [], {"messages": msgs}, conf, None)
        for m in msgs:
            got = ticker.companion(("message", (m["from"], (m["sent"],)), ts, True), n, ts)
            self.assertEqual((got["cards"], got["match"]), (["message"], {"message": ["message", 30]}))
            self.assertEqual(got["words"], {"message": [{"text": m["text"], "color": "red", "who": m["from"]}]})
        got = ticker.companion(("message", ("Sam", (ts, ts + 1)), ts, True), n, ts)["words"]["message"]        # one list
        self.assertEqual(got, [{"who": "Sam", "list": [{"text": "HI", "color": "red", "at": "12:00"}, {"text": "YO", "color": "red", "at": "12:00"}]}])
        # Switched to photos on the Match tab, it leaves the Pixoo alone.
        picked = ticker.settings({"settings": {"match": {"message": ["", 30], "now": ["message", 30]}}})["match"]
        self.assertEqual((picked["message"], picked["now"]), (["", 30], ["weather", 30]))

    def test_message_pictures(self):
        import pixoomodern
        from signemoji import EMOJI
        from signfont import GLYPHS
        for text in ("HI", "I <3 U", "LOVE YOU \u2764", "W" * 90, "GOOD NIGHT " * 8, "".join(EMOJI), " ".join(EMOJI),
                     "".join(sorted(GLYPHS)), "A \u2764 " * 22):
            for who in ("", "Sam", "Christopher Alexander", "W" * 30):
                img = pixoomodern.message(board, {"text": text, "color": "blue", "who": who})
                pages = img[0] if isinstance(img, tuple) else [img]
                self.assertTrue(1 <= len(pages) <= 8)
                for page in pages:                                  # nothing runs off an edge
                    self.assertEqual(page.size, (64, 64))
                    down = 14 if who else 0
                    for x, y in [(x, y) for x in (0, 63) for y in range(down, 64)] + [(x, 63) for x in range(64)]:
                        self.assertLess(max(page.getpixel((x, y))), 130, (text, who, x, y))
        # As many words as a guest can send, or the owner, fit without turning a page.
        for text, who in (("PICK UP MILK, EGGS AND BREAD ON THE WAY HOME PLEASE AND TNX", "Mom"),
                          ("THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG AND THEN RUNS ALL THE WAY BACK HOME AGAIN NOW", "")):
            self.assertNotIsInstance(pixoomodern.message(board, {"text": text, "color": "red", "who": who}), tuple)
        for size in (6, 10, 12, 14, 18):
            have = pixoomodern.pixootype._face(pixoomodern.face(size, True))
            self.assertEqual([c for c in GLYPHS if c not in have], [])

    def test_a_list_of_messages(self):
        import pixoomodern
        from signemoji import EMOJI
        say = lambda *texts: {"who": "Sam", "list": [{"text": t, "color": "red", "at": "12:48"} for t in texts]}
        pages = lambda said: (lambda got: got[0] if isinstance(got, tuple) else [got])(pixoomodern.message(board, said))
        self.assertEqual(len(pages(say("HI", "YO"))), 1)
        ground = lambda: pixoomodern.Image.new("RGB", (64, 64))
        long = say("LEAVING WORK NOW", "WANT TACOS?", "HOME SOON \u2764", "OPEN THE DOOR", "PLEASE")
        frames, ms = pixoomodern._listed(long, ground)
        self.assertTrue(10000 <= len(frames) * ms <= 15000)
        # The first is there to begin with, and the last at the end.
        self.assertNotEqual(frames[0].tobytes(), frames[-1].tobytes())
        for texts in (("W" * 90, "HI"), ("".join(EMOJI), "I <3 U"), ("GOOD NIGHT " * 8,) * 6, ("HI",) * 40, ("\u2764",) * 5):
            got = pages(say(*texts))
            self.assertLessEqual(len(got), 60)
            for page in got if len(got) < 4 else [f for f, after in zip(got, got[1:]) if f.tobytes() == after.tobytes()]:     # at rest
                self.assertEqual(page.size, (64, 64))
                for x, y in [(x, y) for x in (0, 63) for y in range(14, 64)] + [(x, 63) for x in range(64)]:
                    self.assertLess(max(page.getpixel((x, y))), 130, (texts, x, y))

    def test_a_screen_for_each_alert(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, together.FILE)

            def take(words, id):
                with open(path, "w") as f:
                    json.dump({"at": T0, "mode": "photos", "cards": ["watch"], "id": id, "words": words,
                               "match": {"watch": ["alert", 30]}}, f)
                p = together.Partner(path)
                return [(n, s) for n, s, _ in p.take(T0, lambda n: True)], p.saying
            self.assertEqual(take({"watch": ["A", "B"]}, "1"), ([("alert", 15), ("alert", 15)], ["A", "B"]))
            self.assertEqual(take({"watch": ["A"]}, "2"), ([("alert", 30)], ["A"]))
            for none in ({}, {"watch": []}, ["OLD"], None):                 # no words, no screen
                self.assertEqual(take(none, "3"), ([], []))

    def test_a_pin_stays_but_for_a_warning(self):
        got = self.names(200, [(0, {}), (30, {"cards": ["outage"], "id": "1"}),
                               (90, {"cards": ["warning"], "id": "2"})], pin="nascar")
        self.assertEqual(got, ["nascar", "alert", "nascar"])

    def test_alerts_take_turns_for_as_long_as_the_sign_has_them(self):
        both = {"cards": ["warning", "outage"], "id": "1", "hold": True}
        got = self.names(600, [(0, {}), (20, both), (320, {"id": "2"})])
        self.assertEqual(got[:7], ["photo", "alert", "services", "alert", "services", "alert", "services"])
        self.assertEqual(got[-1], "photo")
        self.assertEqual(self.names(300, [(0, {}), (20, {**both, "hold": False})]), ["photo", "alert", "services", "photo"])
        t = {"name": "EGGS", "secs": 60, "ends": T0 + 260}                      # a timer isn't kept waiting
        self.assertIn("timer", self.names(200, [(0, {}), (20, both), (100, {**both, "timer": t})]))
        self.assertEqual(self.names(400, [(0, {}), (20, both)], pin="nascar")[:3], ["nascar", "alert", "nascar"])

    def test_timer(self):
        t = {"name": "EGGS", "secs": 60, "ends": T0 + 80}
        got = self.names(200, [(0, {}), (20, {"timer": t}), (150, {})])
        self.assertEqual(got, ["photo", "timer", "photo"])
        for left in (4000, 3600, 599, 61, 59, 0, -1):
            self.assertEqual(board.timer_picture({**t, "ends": T0 + left}, T0).size, (64, 64))

    def test_on_its_own_without_the_sign(self):
        with patch.object(board, "is_race_night", lambda now=None: False):
            alone = [n for n, _ in board.rotation() if n not in (
                "jellyfin", "agenda", "pi", "holiday", "power", "pihole", "bathroom")]       # mornings differ
        for says in ([], [(0, {"off": True, "cards": ["now"]})], [(0, {"mode": "off", "cards": ["warning"]})],
                     [(0, {"at": T0 - 900})], [(0, {"at": "junk"})]):
            self.assertEqual(self.names(60 + 38, says)[:len(alone)], alone, says)
        got = self.names(300, [(0, {"mode": "mix"}), (5, {"mode": "mix", "cards": ["soon"], "id": "2"}),
                               (40, {"mode": "mix"})])
        self.assertIn("nascar", got)
        self.assertEqual(got[got.index("alert") + 1], "photo")

    def test_quiet_unless_it_matters(self):
        self.assertEqual(set(self.names(400, [], always=[])), {"photo"})
        self.assertEqual(set(self.names(400, [], always=["weather"])), {"weather", "photo"})
        self.assertEqual(set(self.names(100, [], always=[], photos=[])), {"weather"})   # rather than something old
        got = self.names(120, [(0, {}), (10, {"cards": ["outage"], "id": "2"})], always=[])
        self.assertIn("services", got)                                        # but the sign can still bring it up

    def test_only_on_for_the_pixoo(self):
        """What no card on the sign brings up joins the photos, and so does what's set to always show."""
        got = self.names(400, [(0, {"solo": ["nascar", "flag"]})])
        self.assertEqual([n for n in got if n != "photo"][:4], ["flag", "nascar", "flag", "nascar"])
        self.assertEqual(got[:2], ["photo", "flag"])
        self.assertEqual(self.names(400, [(0, {"solo": ["nascar", "flag"]})], always=[]), ["photo"])   # nothing on this week
        self.assertEqual(set(self.names(400, [(0, {})], always=["pi", "services"])), {"photo", "services"})     # no Pi readings here
        self.assertEqual(self.names(400, [(0, {"solo": ["nascar"]})], screens={"photo"}), ["photo"])
        conf = ticker.settings(None)
        self.assertEqual(together.solo(conf), ["nascar", "podium", "flag", "pihole"])   # never on the sign, or off to begin with
        conf["cards"] = {**conf["cards"], "pihole": True, "pi": False}
        self.assertEqual(together.solo(conf), ["nascar", "podium", "flag", "pi"])

    def test_an_alert_only_the_pixoo_shows(self):
        now = dt.datetime(2026, 12, 21, 12).astimezone()
        conf = ticker.settings(None)
        n = lambda **kw: ticker.Now([], [], {}, {**conf, **kw}, None, [("warning", [("red", "HIGH WIND WARNING    ")], None)])
        tell = lambda n: ticker.companion(("clock", [("white", "12:00 PM")]), n, now.timestamp())["also"]
        off = {**conf["cards"], "warning": False}
        self.assertEqual(tell(n()), [])                                       # the sign has it
        self.assertEqual(tell(n(cards=off)), [["warning", 60, ["HIGH WIND WARNING"]]])
        self.assertEqual(tell(n(cards=off, match={**conf["match"], "warning": ["", 60]})), [])
        also = {"also": [["warning", 60, ["HIGH WIND WARNING"]]]}
        got = self.play(900, [(0, {}), (15, also), (100, {**also, "id": "2"})])
        self.assertEqual([at for at, what in got if what == "alert"], [15, 615])

    def test_no_photos_or_nothing_to_show(self):
        self.assertIn("nascar", self.names(200, [(0, {})], photos=()))
        self.assertIn("nascar", self.names(200, [(0, {})], screens={"nascar", "weather"}))
        self.assertEqual(self.names(200, [], screens={"jellyfin"}), [])       # and doesn't spin
        self.assertEqual(len(self.play(200, [(0, {})], photos=("a.png",))), 1)

    def test_what_the_sign_says(self):
        now = dt.datetime(2026, 12, 21, 12).astimezone()
        conf = ticker.settings(None)
        n = ticker.Now([], [("warning", [("red", "HIGH WIND WARNING    ")], None)], {}, conf, None)
        ts = now.timestamp()
        say = lambda *pick: ticker.companion(pick, n, ts)
        self.assertEqual(say("card", "freeze+pihole", 1.0)["cards"], ["freeze", "pihole"])
        self.assertEqual(say("card", "watch 1", 1.0)["cards"], ["watch"])
        self.assertEqual(say("card", "weather 2", 1.0)["cards"], ["weather 2"])
        self.assertEqual(say("clock", ())["cards"], [])
        self.assertTrue(say("off")["off"])
        self.assertEqual(say("news", "warning", now)["words"], {"warning": ["HIGH WIND WARNING"]})
        json.dumps(say("news", "warning", now))
        for card in together.USUAL:
            self.assertIn(card, {"message", "roulette", *(k for k, _, _ in ticker.CARDS)})
        self.assertEqual(say("news", "warning", now)["match"], {"warning": ["alert", 60]})
        for odd in (None, 5, {"now": "x"}, {"now": ["rm -rf", 3]}, {"now": [None, 20]}, {"now": ["alert", 20]}):
            self.assertEqual(ticker.settings({"settings": {"match": odd}})["match"]["now"], ["weather", 20])
        picked = ticker.settings({"settings": {"match": {"stocks": ["nascar", 45]}}})["match"]
        self.assertEqual((picked["stocks"], picked["countdown"]), (["nascar", 45], ["", 30]))
        self.assertEqual(ticker.settings({"settings": {"pixoo": "nope"}})["pixoo"], "photos")

    def test_order_on_the_sign(self):
        cards = ["now", "countdown", "pihole", "stocks"]
        for order in (["stocks", "now", "pihole", "countdown"], ["countdown", "junk", "countdown"], None):
            conf = ticker.settings({"settings": {"order": order, "clock": 10, "secs": dict.fromkeys(cards, 10)}})
            want = [k for k in conf["order"] if k in cards]
            self.assertEqual(sorted(conf["order"]), sorted(k for k, _, _ in ticker.CARDS))
            d, noon, seen = ticker.Director(), dt.datetime(2026, 12, 21, 12).astimezone(), []
            deck = [(n, ticker.signlink.Picture([("white", n)], ticker.signlink.blank(96)), None) for n in cards]
            for i in range(60):
                key, _, _ = d.pick(noon + dt.timedelta(seconds=10 * i), [("white", "x")], deck, conf=conf)
                if key[0] == "card" and (not seen or seen[-1] != key[1:]):
                    seen.append(key[1:])
            names = [n for n, _ in seen]
            self.assertEqual(names[:8], want * 2)

    def test_order_on_the_pixoo(self):
        with patch.object(board, "is_race_night", lambda now=None: False):
            got = [n for n, _ in board.rotation(order=["photo", "nascar"])]
            self.assertEqual(sorted(got, key=["photo", "nascar"].__contains__, reverse=True)[:2], ["photo", "nascar"])
            self.assertEqual(got.index("podium"), got.index("nascar") + 1)       # a new one by its neighbor
            self.assertEqual(len(board.rotation(order=["photo", "photo", "x"])), len(board.SCREENS))
            self.assertEqual(board.rotation(order=None), board.rotation())

    def test_saved_from_the_page(self):
        with tempfile.TemporaryDirectory() as d, patch.object(signpage, "SIGN", os.path.join(d, "sign.json")), \
                patch.object(signpage, "DATA_DIR", d), patch.object(ticker, "DATA_DIR", d), \
                patch.object(control, "STATE", os.path.join(d, "screens.json")), \
                patch.object(control, "DATA_DIR", d), patch.object(board, "DATA_DIR", d), \
                patch.object(control, "PHOTO_DIR", d):
            conf = lambda: ticker.settings(signpage.load())
            self.assertEqual(signpage.handle({"do": "settings", "order": "stocks,junk,now", "pixoo": "mix",
                                              "m_countdown": "nascar", "ms_countdown": "45", "m_now": "junk", "ms_now": "7",
                                              "t_now": "30", "c_now": "on"}), "")
            self.assertEqual([k for k in conf()["order"] if k in ("stocks", "now", "weather")], ["stocks", "now", "weather"])
            self.assertEqual((conf()["match"]["countdown"], conf()["match"]["now"], conf()["pixoo"]),
                             (["nascar", 45], ["weather", 20], "mix"))
            signpage.handle({"do": "settings", "m_message": "", "ms_message": "45"})
            self.assertEqual(conf()["match"]["message"], ["", 45])
            self.assertIn('name="m_message"', signpage.page())
            signpage.handle({"do": "settings", "t_now": "30"})         # an old page says nothing about it
            self.assertEqual((conf()["order"][0], conf()["match"]["countdown"][0]), ("stocks", "nascar"))

            def post(body):
                h = object.__new__(control.Handler)
                h.path, h.headers, h.rfile = "/", {"Content-Length": str(len(body))}, io.BytesIO(body.encode())
                with patch.object(h, "_send") as send:
                    h.do_POST()
                return send.call_args[0][0].decode()
            page = post("do=save&order=nascar,photo,radar&nascar=on&photo=on&d_nascar=25&pin=x&brightness=abc")
            self.assertEqual([k for k in board.settings()["order"] if k in ("nascar", "photo")], ["nascar", "photo"])
            self.assertEqual(board.settings()["screens"], {"nascar", "photo"})
            self.assertEqual((board.settings()["pin"], board.settings()["brightness"]), (None, "auto"))
            self.assertNotIn("{{", page)
            for tab in ("now", "modules", "send", "settings"):
                self.assertIn('id="p_%s"' % tab, page)

    def test_real_drawings(self):
        """The loop with nothing faked but the clock and the device."""
        clock, dev = Clock(), Device()
        clock.end, sent = T0 + 400, []
        dev.push_image = lambda img: sent.append(img.size)
        dev.push_frames = lambda frames, ms: sent.extend(f.size for f in frames)
        with tempfile.TemporaryDirectory() as d:
            def say(i, card):
                with open(os.path.join(d, together.FILE), "w") as f:
                    json.dump({"at": clock.now, "mode": "mix", "cards": [card], "id": str(i), "words": {card: [{"text": "HI " * 30, "color": "red", "who": "Sam"}] if card == "message" else [{"id": "", "title": "Heat"}] if card in together.POSTERS else ["TORNADO WARNING", "FLOOD WATCH THU 1AM"]},
                               "timer": {"name": "EGGS", "secs": 60, "ends": T0 + 390} if i > 11 else None,
                               "match": {card: together.USUAL[card]}}, f)
            clock.events = [(T0 + 30 * i, lambda i=i, c=c: say(i, c)) for i, c in enumerate(together.USUAL)]
            with patch.object(board, "time", clock), patch.object(board, "DATA_DIR", d), \
                    patch.object(board, "fetch", lambda: (board.DEMO_DIRT, {}, board.DEMO_WX, {})), \
                    patch.object(board, "fetch_jellyfin", lambda: board.DEMO_JF):
                with self.assertRaises(Done):
                    board.run(dev)
        self.assertEqual(set(sent), {(64, 64)})

    def test_back_up(self):
        s = ticker.Sources()
        svc = lambda *down, **k: {"rows": [1], "down": list(down), **k}
        s._recovered(svc("PLEX", "KUMA"), 0)
        s._recovered({"offline": True}, 10)                        # not an all clear
        self.assertEqual(s.back, [])
        s._recovered(svc("KUMA"), 20)
        self.assertEqual(s.back, ["PLEX"])
        s._recovered(svc("KUMA"), 200)
        self.assertEqual(s.back, [])


if __name__ == "__main__":
    unittest.main()
