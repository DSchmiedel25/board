"""Now playing: the whole poster on the Pixoo, and its colors on the sign."""

import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import board
import jellyfin
import pixoomodern
import signlink
import ticker


def art(ground, *spots):
    img = Image.new("RGB", (300, 450), ground)
    for i, color in enumerate(spots):
        ImageDraw.Draw(img).rectangle([40, 40 + 130 * i, 260, 150 + 130 * i], fill=color)
    return img


def jpeg(img):
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=92)
    return out.getvalue()


class Playing(unittest.TestCase):
    def setUp(self):
        for name, value in (("_art_cache", (None, None)), ("_inks_cache", (None, None, 0.0))):
            p = patch.object(jellyfin, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_colors(self):
        rgb = {k: signlink.rgb_of(v) for k, v in jellyfin.colors_of(art((10, 14, 40), (180, 20, 20), (20, 120, 40))).items()}
        self.assertEqual(max(rgb["title"]), rgb["title"][0])                     # red and green, in some order
        self.assertEqual(max(rgb["label"]), rgb["label"][1])
        for ground in ((0, 0, 0), (255, 255, 255), (4, 6, 60), (60, 0, 90), (128, 128, 128)):
            for color in jellyfin.colors_of(art(ground, ground)).values():
                r, g, b = signlink.rgb_of(color)
                self.assertGreater(.299 * r + .587 * g + .114 * b, 90, (ground, color))      # always bright enough to read
        self.assertEqual(jellyfin.colors_of(art((20, 20, 20), (200, 200, 200)))["title"], "#ffffff")

    def test_asks_once(self):
        with patch.object(jellyfin, "_get", return_value=jpeg(art((0, 0, 0), (200, 0, 0)))) as get:
            first = jellyfin.inks("u", "k", "a", 100)
            self.assertEqual(jellyfin.inks("u", "k", "a", 5000), first)
            self.assertEqual(get.call_count, 1)
            self.assertIsNone(jellyfin.inks("u", "k", None))
        with patch.object(jellyfin, "_get", side_effect=OSError) as get:
            self.assertEqual([jellyfin.inks("u", "k", "b", t) for t in (100, 110, 170)], [None] * 3)
            self.assertEqual(get.call_count, 2)                                  # not every ten seconds

    def test_sign(self):
        jf = {"playing": True, "title": "Heat", "sub": "1995"}
        colors = lambda jf, picked=None: [c for c, _ in ticker.playing_parts(jf, ticker.Ink(picked))]
        self.assertEqual(colors(jf), [ticker.VIOLET, "white", "white"])                # no poster, or none yet
        jf["inks"] = {"label": "#00ffff", "title": "#ff2020", "sub": "#ffeedd"}
        self.assertEqual(colors(jf), ["#00ffff", "#ff2020", "#ffeedd"])
        self.assertEqual(colors(jf, {"playing.title": "#123456"})[1], "#123456")          # one picked by hand wins
        with patch.object(ticker, "JELLYFIN_KEY", "k"), patch.object(jellyfin, "sessions", return_value=[
                {"NowPlayingItem": {"Name": "Heat", "Id": "x"}, "PlayState": {}}]), patch.object(
                ticker, "JELLYFIN_USER", None), patch.object(jellyfin, "_get", return_value=jpeg(art((0, 0, 0), (200, 0, 0)))):
            self.assertEqual(ticker.with_jellyfin({})["jellyfin"]["inks"]["title"][:3], "#ff")

    def test_signs_in_the_way_jellyfin_12_wants(self):
        import http.server
        import json
        import threading

        class Twelve(http.server.BaseHTTPRequestHandler):
            """Turns away the older ways of sending a key."""
            def do_GET(self):
                ok = self.headers.get("Authorization") == 'MediaBrowser Token="secret"'
                body = b"" if not ok else jpeg(art((0, 0, 0), (200, 0, 0))) if "/Images/" in self.path else json.dumps(
                    [{"NowPlayingItem": {"Name": "Heat", "Id": "x", "Type": "Movie"}, "UserName": "d"}] if self.path == "/Sessions"
                    else {"MovieCount": 5}).encode()
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Twelve)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = "http://127.0.0.1:%d" % srv.server_port
        with patch.multiple(board, JELLYFIN_URL=url, JELLYFIN_KEY="secret", JELLYFIN_USER=None), patch.object(board, "HEALTH", {}):
            got = board.fetch_jellyfin()
            self.assertEqual((got["playing"], got["title"], got["art"].size), (True, "Heat", (64, 64)))
            self.assertTrue(board.HEALTH["jellyfin"]["ok"])
            with patch.object(board, "JELLYFIN_KEY", "old"):
                self.assertFalse(board.fetch_jellyfin()["playing"])
            self.assertEqual((board.HEALTH["jellyfin"]["ok"], board.HEALTH["jellyfin"]["error"]), (False, "Key not accepted"))
        with patch.multiple(ticker, JELLYFIN_URL=url, JELLYFIN_KEY="secret", JELLYFIN_USER=None):
            self.assertEqual(ticker.with_jellyfin({})["jellyfin"]["inks"]["title"][:3], "#ff")
        jellyfin.sessions("http://127.0.0.1:9", "k")
        self.assertEqual(jellyfin.trouble, "No answer")

    def test_whole_poster(self):
        for size, wide in (((300, 450), 33), ((400, 400), 37), ((640, 360), 37)):
            img = jellyfin.lay_out(Image.new("RGB", size, (0, 200, 0)), clear=50, left=2)
            self.assertEqual(img.info["art"], wide)
            shown = pixoomodern.jellyfin(board, {}, {"art": img, "title": "A very long title indeed", "sub": "S2E4", "pct": 5}, {})
            high = round(wide * size[1] / size[0]) if wide == 37 else 50
            top = (50 - high) // 2
            for x in (2, 1 + wide):
                for y in (top + 1, top + high - 2):
                    self.assertEqual(shown.getpixel((x, y)), (0, 200, 0), (size, x, y))    # nothing over it
        for sub in ("S12E10", "2024", "Pilot, part one", ""):
            for bath in ({"paused": True}, {"pct": 0}, {"pct": 100}, {"art": None}):
                got = pixoomodern.jellyfin(board, {}, {"art": img, "title": "Heat", "sub": sub, **bath}, {})
                self.assertEqual(got.size, (64, 64))


if __name__ == "__main__":
    unittest.main()
