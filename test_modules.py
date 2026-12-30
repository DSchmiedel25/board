import io
import json
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import board
import control
import modules
import pixoolook
import signpage
import ticker
import together


class Modules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for m in (signpage, ticker, board, control):
            p = patch.object(m, "DATA_DIR", self.dir)
            p.start()
            self.addCleanup(p.stop)
        for m, name, file in ((signpage, "SIGN", "sign.json"), (control, "STATE", "screens.json")):
            p = patch.object(m, name, os.path.join(self.dir, file))
            p.start()
            self.addCleanup(p.stop)
        pixoolook._had[:] = [(0, ""), None]
        self.addCleanup(lambda: pixoolook._had.__setitem__(1, None))

    def page(self):
        return signpage.page(pixoo=control.pixoo_parts())

    def test_nothing_is_left_out(self):
        """Every card and every screen has one module, one switch and one picture."""
        cards = [c for _, _, cs, _ in modules.MODULES for c in cs]
        screens = [s for _, _, _, s in modules.MODULES if s and s not in together.SAYS]
        self.assertEqual(sorted(cards), sorted(k for k, _, _ in ticker.CARDS))
        self.assertEqual(sorted(screens), sorted(control.KEYS))
        page = self.page()
        self.assertNotIn("{{", page)
        for c in cards:
            for want in ('name="c_%s"', 'name="t_%s"', '<canvas width="768" height="128" data-card="%s"', '<select name="b_%s"'):
                self.assertEqual(page.count(want % c), 1, want % c)
        for s in screens:
            for want in ('form="pixoo" type="checkbox" name="%s"', 'name="d_%s"', '<img data-look="%s"', '<select form="pixoo" name="b_%s"'):
                self.assertEqual(page.count(want % s), 1, want % s)
        for key in modules.LINKS:                                 # and every button leads somewhere
            for _, tab, box in modules.LINKS[key]:
                self.assertIn('id="p_%s"' % tab, page)
                self.assertIn('id="%s"' % box, page) if box else None
        ids = re.findall(r'\bid="([^"]+)"', page.partition("<script>")[0])
        self.assertEqual(sorted({i for i in ids if ids.count(i) > 1}), [])

    def test_a_real_alert_is_pictured(self):
        import datetime as dt
        for card, parts in (("watch", [("yellow", "WINTER STORM WATCH    ")]), ("soon", [("white", "RAIN IN 20 MIN    ")])):
            with patch.object(ticker, "all_cards", lambda *a, **k: [(card, parts, None)]):
                self.assertEqual(pixoolook._alert(dt.datetime.now().astimezone()), [" ".join(parts[0][1].split())] if card == "watch" else [
                    {"scene": "storm", "word": "RAIN", "mins": 20}])

    def test_colors_are_in_view(self):
        """Under each of the sign's pictures, not in what opens under the name."""
        with open(signpage.SIGN, "w") as f:
            json.dump({"settings": {"colors": {"pihole.label": "#ff00ff"}}}, f)
        page = self.page()
        for row in page.split('<li ')[1:]:
            self.assertNotIn("data-slot", row.partition('<div class="more"')[2].partition("</li>")[0])
        for slot in ticker.SLOTS:
            for want in ('data-slot="%s"', 'data-dot="%s"', 'name="k_%s"'):
                self.assertEqual(page.count(want % slot), 1, want % slot)
        self.assertIn('data-dot="pihole.label" style="background:#ff00ff"', page)
        self.assertIn('data-dot="now.temp" style="background:none"', page)                # automatic
        self.assertIn('data-dot="pihole.text" style="background:#ffffff"', page)
        tags = page.partition("<script>")[0]
        self.assertEqual(tags.count("data-auto="), tags.count("data-auto"))               # the Pixoo's sliders' own

    def test_order(self):
        cards, screens = [k for k, _, _ in ticker.CARDS], list(control.KEYS)
        names = [m[0] for m in modules.in_order(cards, screens)]
        self.assertEqual(sorted(names), sorted(m[0] for m in modules.MODULES))
        self.assertEqual(names[0], "weather")
        self.assertEqual(names[names.index("photo") - 1], "dirt")            # as on the Pixoo
        cards.remove("pihole")
        self.assertEqual(modules.in_order(["pihole"] + cards, screens)[0][0], "pihole")
        self.assertEqual(modules.in_order(cards + ["pihole"], ["photo"] + [s for s in screens if s != "photo"])[0][0], "photo")
        self.assertEqual(len(modules.in_order(cards + ["pihole"], [])), len(modules.MODULES))

    def test_pictures(self):
        every = set(control.KEYS) | set(together.SAYS)
        got = json.loads(control.pixoo_looks())
        self.assertEqual(set(got), every)
        self.assertTrue(got["weather"]["sample"] and got["services"]["sample"] and got["message"]["sample"])
        for name, p in got.items():
            import base64
            img = Image.open(io.BytesIO(base64.b64decode(p["src"].partition(",")[2])))
            self.assertEqual(img.size, (64, 64), name)
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump({"weather": {k: v for k, v in board.DEMO_WX.items() if k not in ("services", "nascar")},
                       "services": board.DEMO_WX["services"], "nascar": board.DEMO_WX["nascar"], "dirt": board.DEMO_DIRT,
                       "sysnet": {"temp_c": 50}}, f)
        signpage.handle({"do": "message", "text": "hi", "stay": "5"})
        pixoolook._had[1] = None
        got = json.loads(control.pixoo_looks())
        self.assertEqual({k for k in every if not got[k]["sample"]} - {"holiday"},
                         {"weather", "services", "nascar", "podium", "flag", "pi", "photo", "message"})
        # Bad data loses that picture, not the page.
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump({"weather": {"temp": "?", "days": 5}, "nascar": {"rows": 5}, "services": {"rows": [1]}}, f)
        pixoolook._had[1] = None
        self.assertIn("photo", json.loads(control.pixoo_looks()))
        with patch.object(pixoolook, "_screens", side_effect=ValueError):
            pixoolook._had[1] = None
            self.assertEqual(control.pixoo_looks(), "{}")

    def test_pihole_starts_off(self):
        off = lambda: "pihole" not in board.settings()["screens"] and not control.load()["screens"]["pihole"]
        self.assertTrue(off())                                               # nothing saved
        cfg = control.load()
        cfg["screens"].pop("pihole")                                         # saved before there was one
        with open(os.path.join(self.dir, "screens.json"), "w") as f:
            json.dump({"screens": cfg["screens"]}, f)
        self.assertTrue(off())
        self.assertIn("photo", board.settings()["screens"])
        cfg = control.load()
        cfg["screens"]["pihole"] = True
        self.assertEqual(control.save(cfg), "")
        self.assertFalse(off())
        self.assertIn("pihole", board.settings()["screens"])
        self.assertIn("pihole", [n for n, _ in board.rotation()])
        self.assertEqual(ticker.settings(None)["match"]["pihole"], ["pihole", 20])
        self.assertEqual(self.page().count('data-brings="pihole"'), 1)
        draw = lambda **kw: board.SCREENS["pihole"]({}, {}, {"pihole": {**board.DEMO_WX["pihole"], **kw}}, {})
        for kw in ({}, {"enabled": False}, {"history": []}, {"history": [[0, 0]] * 144}, {"history": None}, {"pct": 100, "blocked": 10 ** 7},
                   {"total": 0}):
            img = draw(**kw)                                                 # one that twinkles for a holiday is a list
            self.assertEqual((img[0][0] if isinstance(img, tuple) else img).size, (64, 64), kw)

    def test_weather_types_itself_out(self):
        import pixoomodern
        held = dict(pixoomodern.LOOK)
        moving = Image.open(io.BytesIO(pixoolook.typing()))
        self.assertGreater(moving.n_frames, 50)
        self.assertEqual((moving.size, moving.info.get("loop")), ((64, 64), 1))
        lit = []
        for i in (3, moving.n_frames - 1):
            moving.seek(i)
            lit.append(sum(max(p) > 60 for p in moving.convert("RGB").getdata()))
        self.assertLess(lit[0] * 3, lit[1])                                  # a command first, then the answer
        self.assertIs(pixoolook.typing(), pixoolook.typing())                # drawn once
        self.assertEqual(pixoomodern.LOOK, held)

    def test_going_along(self):
        """The switch for alerts and messages is what the Match tab says."""
        on = lambda k: re.search(r'<input type="checkbox"( checked)? data-says="[^"]*%s' % k, self.page()).group(1)
        self.assertTrue(on("warning") and on("message"))

        def post(body):
            h = object.__new__(control.Handler)
            h.path, h.headers, h.rfile = "/sign", {"Content-Length": str(len(body))}, io.BytesIO(body.encode())
            with patch.multiple(h, send_response=lambda *a: None, send_header=lambda *a: None, end_headers=lambda: None):
                h.do_POST()
        post("do=settings&m_message=&ms_message=30&t_countdown=60&b_countdown=4h")
        self.assertTrue(on("warning") and not on("message"))
        back = lambda: ticker.settings(signpage.load())["back"]
        self.assertIn("countdown", back())
        post("do=settings&t_countdown=60&b_countdown=")                     # "When I turn it on"
        self.assertNotIn("countdown", back())


if __name__ == "__main__":
    unittest.main()
