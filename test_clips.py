import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import board
import control


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Clips(unittest.TestCase):
    def test_a_long_clip_is_read_only_as_far_as_its_used(self):
        with tempfile.TemporaryDirectory() as d, patch.object(control, "PHOTO_DIR", os.path.join(d, "photos")), \
                patch.object(board, "DATA_DIR", d):
            clip = os.path.join(d, "clip.mp4")
            made = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x568:r=15:d=40",
                                   "-pix_fmt", "yuv420p", clip], capture_output=True)
            if made.returncode:
                self.skipTest("this ffmpeg can't make a test clip")
            calls, real = [], subprocess.run
            with patch.object(control.subprocess, "run", lambda *a, **k: calls.append(a[0]) or real(*a, **k)):
                out = control.save_photo_anim("clip.mov", clip)
            args = next(a for a in calls if "-vf" in a)
            self.assertLess(args.index("-t"), args.index("-i"))
            frames, speed = board.open_photo(os.path.basename(out))
            self.assertTrue(50 <= len(frames) <= 60, len(frames))
            self.assertEqual(frames[0].size, (64, 64))
            self.assertTrue(100 <= speed <= 150)
            self.assertNotEqual(frames[0].tobytes(), frames[-1].tobytes())

    def test_a_failed_one_leaves_nothing(self):
        def half(args, **kw):
            if "-vf" in args:
                with open(args[-1], "wb") as f:
                    f.write(b"GIF89a")
                raise subprocess.TimeoutExpired("ffmpeg", 180)
        with tempfile.TemporaryDirectory() as d, patch.object(control, "PHOTO_DIR", d), patch.object(control.subprocess, "run", half):
            with self.assertRaises(subprocess.TimeoutExpired):
                control.save_photo_anim("a.mov", "x")
            self.assertEqual(os.listdir(d), [])

    def test_says_when_the_pixoo_didnt_get_it(self):
        import io
        with tempfile.TemporaryDirectory() as d, patch.object(control, "PHOTO_DIR", os.path.join(d, "photos")), \
                patch.object(control, "UPLOAD_TMP", os.path.join(d, "tmp")):
            def upload(anim=None, wall=None, blob=b"\0\0\0\x18ftypmp42xxxx"):
                body = b'--B\r\nContent-Disposition: form-data; name="pic"; filename="a.mov"\r\n\r\n' + blob + b"\r\n--B--\r\n"
                h = object.__new__(control.Handler)
                h.path, h.rfile = "/upload", io.BytesIO(body)
                h.headers = {"Content-Length": str(len(body)), "Content-Type": "multipart/form-data; boundary=B"}
                with patch.object(control, "save_photo_anim", side_effect=anim), patch.object(control._wall, "add", side_effect=wall), \
                        patch.object(h, "_page") as page, patch("builtins.print"):
                    h.do_POST()
                return page.call_args[0]
            self.assertEqual(upload(), ("Added 1.", "", 200))
            msg, err, code = upload(anim=subprocess.TimeoutExpired("ffmpeg", 180))
            self.assertEqual((msg, code), ("", 400))
            self.assertIn("only went to the wall board", err)
            self.assertIn("couldn't be opened", upload(anim=ValueError, wall=ValueError)[1])
            with patch.object(control, "MAX_PHOTOS", 0):
                self.assertIn("Delete some first", upload()[1])
            self.assertEqual(os.listdir(os.path.join(d, "tmp")), [])          # nothing left behind


if __name__ == "__main__":
    unittest.main()
