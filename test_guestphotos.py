import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

import board
import control
import guest
import guestphotos as gp
import signpage


def png(color=(200, 30, 30), size=(64, 64), fmt="PNG", **kw):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format=fmt, **kw)
    return out.getvalue()


class GuestPhotos(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for mod, name, value in (
                (signpage, "DATA_DIR", tmp.name), (signpage, "SIGN", os.path.join(tmp.name, "sign.json")),
                (guest, "GUESTS", os.path.join(tmp.name, "guests.json")), (board, "DATA_DIR", tmp.name),
                (gp, "HOME", os.path.join(tmp.name, "apart")), (board, "_met", [None]), (board, "_just", [None]), (board, "_photo_at", [0])):
            p = patch.object(mod, name, value)
            p.start()
            self.addCleanup(p.stop)
        guest.add("Sam")
        self.token, self.now = guest.guests()[0]["token"], time.time()

    def send(self, blob=None, at=0):
        return guest.send_photo(self.token, png() if blob is None else blob, self.now + at)

    def test_goes_up_for_a_day(self):
        self.assertEqual(self.send(), ("", "Sent! It will be up soon."))
        name, = gp.listing(gp.SHOWN, self.now)
        self.assertEqual(gp.about(gp.SHOWN, name), ("Sam", int(self.now)))
        self.assertEqual(board.photo_list(), [gp.path(gp.SHOWN, name)])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "photos")))      # apart from the owner's
        self.assertEqual(len(gp.listing(gp.SHOWN, self.now + gp.KEPT - 60)), 1)
        self.assertEqual(gp.paths(self.now + gp.KEPT + 1), [])
        self.assertFalse(os.path.exists(gp.path(gp.SHOWN, name)))               # really gone

    def test_keep_and_delete(self):
        self.send()
        self.send(at=1)
        a, b = gp.listing(gp.SHOWN, self.now)
        act = lambda act, state, f: signpage.handle({"do": "guestphoto", "act": act, "state": state, "f": f})
        self.assertEqual(act("save", "shown", a), "")
        self.assertEqual(act("delete", "shown", b), "")
        self.assertEqual(gp.paths(self.now + 400 * 86400), [gp.path(gp.SAVED, a)])
        self.assertIn("From Sam's link", control.guest_shots(gp.SAVED))
        self.assertEqual(act("delete", "saved", a), "")
        self.assertEqual(gp.paths(), [])
        self.assertIn("gone", act("save", "shown", a))
        victim = os.path.join(self.dir, "guests.json")
        for bad in ("../../guests.json", "", victim, "../" + a):                # only ever its own files
            self.assertEqual(act("delete", "shown", bad), "")
            self.assertTrue(act("save", "shown", bad))
            self.assertTrue(act("save", "..", bad))
        self.assertTrue(os.path.exists(victim))

    def test_check_first(self):
        guest.set_rules("Sam", photos="ask")
        self.assertIn("quick look", self.send()[1])
        self.assertEqual(board.photo_list(), [])
        name, = gp.listing(gp.WAITING, self.now)
        self.assertIn(name, control.new_shots())
        self.assertEqual(gp.move(name, gp.WAITING, gp.SHOWN, self.now + 3600), "")
        self.assertEqual(control.new_shots(), "")
        self.assertEqual(len(gp.paths(self.now + 24.5 * 3600)), 1)              # its day starts then
        self.assertEqual(gp.about(gp.SHOWN, gp.listing(gp.SHOWN)[0])[1], int(self.now))

    def test_who_may(self):
        for rule, says in (({"photos": "off"}, "can't send photos"), ({"on": False}, "paused"), ({"ends": 5}, "ended")):
            was = {k: guest.rules(guest.guests()[0])[k] for k in rule}
            guest.set_rules("Sam", **rule)
            self.assertIn(says, self.send()[0])
            self.assertNotIn('id="photo"', guest.page(self.token, "n"))
            guest.set_rules("Sam", **was)
        self.assertIn('id="photo"', guest.page(self.token, "n"))
        guest.set_rules("Sam", daily=1)
        self.assertEqual(self.send()[0], "")
        self.assertIn("all for today", self.send()[0])
        guest.set_rules("Sam", daily=0)
        with patch.object(gp, "MOST", 1):
            self.assertIn("room", self.send()[0])
        self.assertTrue(guest.send_photo("A" * 32, png())[0])

    def test_only_a_finished_picture(self):
        note = PngInfo()
        note.add_text("Secret", "where it was taken")
        self.assertEqual(self.send(png(pnginfo=note))[0], "")
        with open(gp.paths()[0], "rb") as f:
            self.assertNotIn(b"Secret", f.read())
        for bad in (b"", b"hello", png()[:60], png(size=(65, 64)), png(size=(4000, 4000)), png(fmt="JPEG"),
                    png(fmt="GIF"), png() + b"x" * gp.MAX_BYTES):
            self.assertIn("didn't come through", self.send(bad)[0])
        self.assertEqual(len(gp.paths()), 1)

    def test_a_clip(self):
        shades = [(i * 4, 10, 200) for i in range(20)] + [(76, 10, 200)] * 3 + [(0, 250, 0)]
        dots = lambda colors: b"".join(bytes(c) * (64 * 64) for c in colors)
        clip = lambda blob, at=0: guest.send_photo(self.token, blob, self.now + at, clip=True)
        self.assertEqual(clip(dots(shades)), ("", "Sent! It will be up soon."))
        name, = gp.listing(gp.SHOWN, self.now)
        self.assertEqual(gp.about(gp.SHOWN, name), ("Sam", int(self.now)))
        frames, step = board.open_photo(gp.path(gp.SHOWN, name))
        self.assertEqual(([f.getpixel((9, 9)) for f in frames], step), (shades, 125))   # stills in it keep their time
        self.assertEqual(gp.paths(self.now + gp.KEPT + 1), [])                          # a day, like a photo
        for bad in (b"", b"hello", dots(shades)[:-1], dots(shades[:1]), dots([(1, 2, 3)] * 61), png()):
            self.assertIn("clip didn't come through", clip(bad, 5)[0])
        self.assertTrue(self.send(dots(shades[:2]))[0])                                 # and not as a photo
        guest.set_rules("Sam", photos="ask")
        self.assertIn("quick look", clip(dots(shades), 6)[1])
        self.assertEqual((len(gp.listing(gp.WAITING, self.now + 6)), board.photo_list()), (1, []))
        guest.set_rules("Sam", photos="off")
        self.assertIn("can't send", clip(dots(shades), 7)[0])

    def test_a_new_one_is_next(self):
        os.mkdir(os.path.join(self.dir, "photos"))
        for n in "abc":
            with open(os.path.join(self.dir, "photos", n + ".png"), "wb") as f:
                f.write(png())
        turn = lambda: (board._photo_at.__setitem__(0, board._photo_at[0] + 1), board._next_photo(board.photo_list()))[1]
        self.assertEqual([turn() for _ in range(2)], ["b.png", "c.png"])
        self.send()
        sent = gp.paths()[0]
        self.assertEqual([turn() for _ in range(4)], [sent, "a.png", "b.png", "c.png"])
        gp.move(os.path.basename(sent), gp.SHOWN, gp.SAVED)                     # keeping it isn't news
        self.assertEqual([turn() for _ in range(2)], [gp.paths()[0], "a.png"])
        self.assertEqual(board.screen_photo({}, {}, {}, {}).getpixel((5, 5)), (200, 30, 30))

    def test_over_http(self):
        for mod in (guest, control):
            srv = guest.ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            threading.Thread(target=srv.serve_forever, daemon=True).start()

            def ask(method, path, body=None, size=None):
                """size only says how much is coming: it hangs up on too much before it's all sent."""
                c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                c.request(method, path, body, {"Content-Length": str(size)} if size else {})
                r = c.getresponse()
                out = r.status, r.read()
                c.close()
                return out
            if mod is guest:
                at = "/%s/photo" % self.token
                code, body = ask("POST", at, png())
                self.assertEqual((code, json.loads(body)["ok"]), (200, True))
                code, body = ask("POST", at, b"junk")
                self.assertEqual((code, json.loads(body)["ok"]), (400, False))
                self.assertEqual(ask("POST", at, size=gp.MAX_BYTES + 1)[0], 413)
                self.assertEqual(ask("GET", at)[0], 404)
                film = "/%s/clip" % self.token
                self.assertEqual(ask("POST", film, size=gp.MAX_CLIP + 1)[0], 413)
                self.assertEqual(ask("POST", film, b"junk")[0], 400)
                self.assertEqual(ask("GET", film)[0], 404)
                self.assertEqual(ask("POST", "/" + "A" * 32 + "/photo", png())[0], 404)
                name, = gp.listing(gp.SHOWN)
                self.assertEqual(ask("GET", "/guestphoto/shown/" + name)[0], 404)      # not from outside
            else:
                self.assertEqual(ask("GET", "/guestphoto/shown/" + name)[0], 200)
                for bad in ("shown/../../guests.json", "x/" + name, "shown/", ""):
                    self.assertEqual(ask("GET", "/guestphoto/" + bad)[0], 404)


if __name__ == "__main__":
    unittest.main()
