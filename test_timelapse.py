"""Offline checks for the time lapse: when photos are taken, what's kept, the day's video, and its page."""
import datetime as dt
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import control
import timelapse
import timelapsepage

NY = ZoneInfo("America/New_York")
JPG = b"\xff\xd8 a photo \xff\xd9"
CLOCK_OK = timelapse.clock_ok


def at(day, hour, minute=0, month=1):
    return dt.datetime(2027, month, day, hour, minute, tzinfo=NY)


class Lapse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.made = Path(tmp.name), []

        def fake(day):
            self.made.append(day)
            timelapse.film(day).write_bytes(b"video")
        for name, value in (("ROOT", self.root), ("SHORT", 1), ("make_video", fake), ("room", lambda: True), ("clock_ok", lambda: True)):
            p = patch.object(timelapse, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.x = timelapse.Lapse(take=lambda: JPG)

    def set(self, **new):
        (self.root / "settings.json").write_text(json.dumps(new))

    def settle(self, now):
        for _ in range(2):
            self.x.chores_at = 0
            self.x.step(now)
            if self.x.maker:
                self.x.maker.join()
        self.x.step(now)

    def test_one_a_minute_in_daylight_with_dawn_and_dusk(self):
        for s in range(0, 600, 20):
            self.x.step(at(5, 12) + dt.timedelta(seconds=s))
        self.x.step(at(5, 23))
        self.assertEqual(len(timelapse.photos("2027-01-05")), 10)
        self.assertTrue(timelapse.light(at(5, 7)) and timelapse.light(at(5, 17)))       # the sun is up 7:25 to 4:35
        self.assertFalse(timelapse.light(at(5, 5)) or timelapse.light(at(5, 19)))

    def test_all_night_when_asked(self):
        self.set(daylight=False, make=["week"])
        for m in (0, 1, 10):
            self.x.step(at(5, 23, m))
        self.assertEqual(len(timelapse.photos("2027-01-05")), 2)
        self.settle(at(5, 23, 19))
        self.assertEqual(self.made, [])
        self.set(daylight=False, make=["day"])
        self.settle(at(6, 0, 0))
        self.assertEqual(self.made, ["2027-01-05"])

    def test_off_but_one_by_hand_still_works(self):
        self.set(on=False)
        self.x.step(at(5, 12))
        self.assertFalse((self.root / "latest.jpg").exists())
        (self.root / "ask-photo").touch()
        self.x.step(at(5, 23))
        self.assertEqual((self.root / "latest.jpg").read_bytes(), JPG)
        self.assertEqual(timelapse.days(), [])

    def test_one_video_after_dark_and_photos_go_later(self):
        self.x.step(at(5, 12))
        self.settle(at(5, 15))
        self.assertEqual(self.made, [])
        for now in (at(5, 20), at(5, 21), at(6, 3)):
            self.settle(now)
        self.assertEqual(self.made, ["2027-01-05"])
        self.settle(at(10, 1))
        self.assertEqual(self.made[1:], ["w2027-01-03"])      # the week is over at midnight on Saturday
        for _ in range(2):
            self.settle(at(4, 20, month=2))
        self.assertEqual(self.made[2:], ["m2027-01"])
        self.assertTrue(timelapse.photos("2027-01-05"))
        for _ in range(4):
            self.settle(at(5, 12) + dt.timedelta(days=timelapse.KEEP + 1))
        self.assertFalse(timelapse.photos("2027-01-05"))
        self.assertTrue(timelapse.film("2027-01-05").exists())

    def test_a_year_at_a_photo_every_half_hour(self):
        self.set(make=["month", "year", "noon"])
        timelapse.SHORT = 72                                  # setUp puts it back
        for day in (5, 6, 7):
            for m in range(0, 1440, 10):
                self.x.step(at(day, m // 60, m % 60))
            self.settle(at(day, 23))
        self.assertEqual(self.made, [])                       # a second each isn't worth a video
        each = len(timelapse.photos("2027-01-05"))
        self.assertTrue(18 <= each <= 24, each)
        v = self.videos(at(8, 1))
        self.assertEqual({k: x["photos"] for k, x in v.items()},
                         {"m2027-01": 48, "y2027": 48, "all": 48, "noon": 3})
        self.assertEqual([p.stem[-6:] for p in timelapse.picked("noon")], ["120000"] * 3)
        (self.root / "ask-video").write_text("all")
        self.settle(at(8, 1))
        self.assertEqual(self.made, ["all"])
        self.assertTrue((self.root / "videos" / "Whole time lapse.mp4").exists())
        self.assertEqual(len(timelapse.days()), 3)
        self.x.chores(at(5, 12) + dt.timedelta(days=366), timelapse.settings())
        self.assertEqual(self.videos(at(8, 1))["all"]["photos"], 48)

    def test_how_often_follows_whats_picked(self):
        for make, minutes in ((["day", "year"], 1), (["week", "month"], 10), (["month"], 30), (["noon"], 30), ([], 1)):
            self.set(make=make)
            self.assertEqual(timelapse.every(timelapse.settings()), minutes, make)
        self.set(every_min=30, photo_days=30)                 # from before, and no longer used
        self.assertEqual(timelapse.settings(), timelapse.USUAL)

    def test_only_noon_takes_a_few_around_noon(self):
        self.set(make=["noon"])
        for m in range(0, 1440, 10):
            self.x.step(at(5, m // 60, m % 60))
        self.assertEqual([p.stem[-6:-2] for p in timelapse.photos("2027-01-05")], ["1100", "1130", "1200", "1230"])
        self.settle(at(6, 1))
        self.assertEqual(self.made, [])
        self.assertEqual(list(self.videos(at(6, 1))), ["noon"])

    def test_a_deleted_video_stays_deleted_but_can_be_made_again(self):
        self.x.step(at(5, 12))
        self.settle(at(5, 20))
        timelapse.film("2027-01-05").unlink()
        self.settle(at(5, 21))
        self.x = timelapse.Lapse(take=lambda: JPG)            # and through a restart
        self.settle(at(6, 3))
        self.assertEqual(self.made, ["2027-01-05"])
        (self.root / "ask-video").write_text("2027-01-05")
        self.settle(at(6, 4))
        self.assertEqual(self.made, ["2027-01-05"] * 2)

    def test_deleting_one_made_early_doesnt_cost_the_finished_one(self):
        self.x.step(at(5, 12))
        (self.root / "ask-video").write_text("w2027-01-03")
        self.settle(at(5, 13))
        timelapse.film("w2027-01-03").unlink()
        self.x.step(at(6, 12))
        for _ in range(3):
            self.settle(at(10, 1))
        self.assertEqual(self.made.count("w2027-01-03"), 2)
        self.assertTrue(timelapse.film("w2027-01-03").exists())

    def test_unticking_never_deletes_photos(self):
        self.x.step(at(5, 12))
        self.set(make=["day"])
        for _ in range(4):
            self.settle(at(5, 12) + dt.timedelta(days=390))
        self.assertTrue(timelapse.photos("2027-01-05"))

    def videos(self, now):
        return {v["key"]: v for v in timelapse.videos(now, timelapse.settings())}

    def test_longer_videos_use_fewer_photos(self):
        for m in range(0, 120):
            self.x.step(at(5, 11, 0) + dt.timedelta(minutes=m))
        v = self.videos(at(5, 13))
        self.assertEqual([v[k]["photos"] for k in ("2027-01-05", "w2027-01-03", "m2027-01", "y2027", "all", "noon")], [120, 12, 4, 4, 4, 1])
        for k, x in v.items():                                # what it says is what it uses, in order
            got = timelapse.picked(k)
            self.assertEqual((len(got), got), (x["photos"], sorted(got)))

    def test_month_and_year_use_the_same_hours_and_no_dark_ones(self):
        self.set(daylight=False)
        for day in (5, 6):
            for m in range(0, 1440, 10):
                self.x.step(at(day, m // 60, m % 60))
        for key in ("m2027-01", "y2027", "all"):
            times = [(p.parent.name, p.stem[-6:-2]) for p in timelapse.picked(key)]
            one = [t for d, t in times if d == "2027-01-05"]
            self.assertEqual(one, ["%02d%02d" % (h, m) for h in range(8, 16) for m in (0, 30)])
            self.assertEqual([t for d, t in times if d == "2027-01-06"], one)
        self.assertEqual(len(timelapse.picked("2027-01-05")), 144)               # day and week keep the night
        self.assertEqual(len(timelapse.picked("w2027-01-03")), 288)
        sun = [dt.datetime(2027, 1, 1, h, tzinfo=NY) + dt.timedelta(days=d) for d in range(365) for h in timelapse.HOURS]
        self.assertFalse([t for t in sun if timelapse.is_dark(t)])               # light at both ends, all year

    def test_when_each_is_over_and_what_its_called(self):
        self.assertEqual(timelapse.keys_for("2027-01-03")[1], "w2027-01-03")      # a Sunday
        self.assertEqual(timelapse.keys_for("2027-01-02")[1:4], ["w2026-12-27", "m2027-01", "y2027"])
        conf = timelapse.settings()
        for key, last, after in (("w2026-12-27", at(2, 23), at(3, 0)), ("m2027-01", at(31, 23), at(1, 0, month=2)),
                                 ("y2027", at(31, 23, month=12), at(1, 0) + dt.timedelta(days=365))):
            self.assertEqual((timelapse.over(key, last, conf), timelapse.over(key, after, conf)), (False, True), key)
        self.assertFalse(timelapse.over("all", at(5, 1), conf) or timelapse.over("noon", at(5, 1), conf))
        for key in ("2027-01-05", "w2027-01-03", "m2027-01", "y2027", "all", "noon"):
            self.assertTrue(timelapse.KEY.fullmatch(key))
            self.assertEqual(timelapse.key_of(timelapse.film(key).stem), key)
        self.assertEqual([timelapsepage.name(k) for k in ("2027-01-05", "w2027-01-31", "m2027-01", "y2027")],
                         ["Tue, Jan 5", "Jan 31 to Feb 6", "January 2027", "2027"])

    def test_a_bad_video_isnt_tried_all_night(self):
        tries = []

        def bad(day):
            tries.append(day)
            raise timelapse.Trouble("Couldn't make the video.")
        self.x.step(at(5, 12))
        with patch.object(timelapse, "make_video", bad):
            for h in (20, 21, 22):
                self.settle(at(5, h))
        self.assertEqual(len(tries), 1)
        self.assertTrue(timelapse.status()["video_error"])
        self.assertTrue(timelapse.photos("2027-01-05"))

    def test_a_camera_that_refuses_isnt_hammered(self):
        tries = []

        def no():
            tries.append(1)
            raise timelapse.Trouble("The camera isn't answering, or its password is wrong.")
        self.x.take = no
        for m in range(10):
            self.x.step(at(5, 12, m))
        self.assertEqual(len(tries), timelapse.PATIENCE)
        self.assertIn("password", timelapse.status()["error"])
        self.x.take, self.x.wait_until = (lambda: JPG), 0
        self.x.step(at(5, 12, 11))
        self.assertIsNone(timelapse.status()["error"])

    def test_after_a_power_cut_it_waits_for_the_time(self):
        with patch.object(timelapse, "clock_ok", lambda: False):
            for m in range(10):
                self.x.step(at(5, 12, m))
            self.assertEqual(timelapse.days(), [])
            self.assertIn("time", timelapse.status()["error"])
            (self.root / "ask-photo").touch()
            self.x.step(at(5, 12, 10))
            self.assertTrue((self.root / "latest.jpg").exists())          # one by hand still works
        self.x.step(at(5, 12, 11))
        self.assertEqual(len(timelapse.photos("2027-01-05")), 1)
        self.assertIsNone(timelapse.status()["error"])

    def test_knowing_whether_the_clock_is_right(self):
        with patch.object(timelapse, "clock_ok", CLOCK_OK):
            self.assertTrue(timelapse.clock_ok(self.root / "nothing"))    # a Pi that keeps time some other way
            (self.root / "sync").mkdir()
            self.assertFalse(timelapse.clock_ok(self.root / "sync"))
            (self.root / "sync" / "synchronized").touch()
            self.assertTrue(timelapse.clock_ok(self.root / "sync"))

    def test_half_a_photo_from_a_power_cut_is_cleared_out(self):
        self.x.step(at(5, 12))
        folder = self.root / "photos" / "2027-01-05"
        for name, data in (("1-120100.jpg", b""), ("2-120200.jpg", JPG[:5]), ("3-120300.jpg.tmp", JPG)):
            (folder / name).write_bytes(data)
        timelapse.Lapse(take=lambda: JPG)
        self.assertEqual([p.read_bytes() for p in folder.iterdir()], [JPG])

    def test_stops_before_the_drive_is_full(self):
        with patch.object(timelapse, "room", lambda: False):
            self.x.step(at(5, 12))
        self.assertIn("full", timelapse.status()["error"])
        self.assertEqual(timelapse.days(), [])

    def test_what_the_reader_sends(self):
        reply = [200, JPG]

        class R(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(reply[0])
                self.end_headers()
                self.wfile.write(reply[1])

            def log_message(self, *a):
                pass
        s = self.serve(R)
        self.assertEqual(timelapse.grab(s), JPG)
        for reply[:] in ([200, b""], [200, b"\xff\xd8 cut off"], [500, b"bubble://admin:hunter2@x"]):
            with self.assertRaises(timelapse.Trouble) as e:
                timelapse.grab(s)
            self.assertNotIn("hunter2", str(e.exception))

    def serve(self, handler):
        s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d" % s.server_port

    def test_the_page(self):
        base = self.serve(control.Handler) + "/timelapse"
        self.x.step(at(5, 12))
        self.settle(at(5, 20))

        def post(**form):
            with urllib.request.urlopen(base, "&".join("%s=%s" % x for x in form.items()).encode()) as r:
                return json.load(r)["error"]
        with patch.object(control.Handler, "log_message", lambda *a: None):
            self.assertIn(b"<h1>Time lapse</h1>", urllib.request.urlopen(base).read())
            s = json.load(urllib.request.urlopen(base + "/state"))
            self.assertTrue(s["set_up"] and s["videos"][0]["video"] and s["videos"][0]["key"] == "2027-01-05")
            self.assertEqual(urllib.request.urlopen(base + "/latest.jpg").read(), JPG)
            for asked, code, got, span in (("bytes=0-1", 206, b"vi", "bytes 0-1/5"), ("bytes=3-", 206, b"eo", "bytes 3-4/5"),
                                           ("bytes=-2", 206, b"eo", "bytes 3-4/5"), ("bytes=1-99", 206, b"ideo", "bytes 1-4/5"), ("", 200, b"video", None)):
                r = urllib.request.urlopen(urllib.request.Request(base + "/2027-01-05.mp4", headers={"Range": asked} if asked else {}))
                self.assertEqual((r.status, r.read(), r.headers["Content-Range"]), (code, got, span))
            for bad, code in (("/2027-01-06.mp4", 404), ("/../settings.json", 404), ("/settings.json", 404), ("/2027-01-05.mp4", 416)):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(urllib.request.Request(base + bad, headers={"Range": "bytes=9-"}))
                self.assertEqual(e.exception.code, code)
                e.exception.close()
            self.assertIn("Pick", post(do="save", on="on"))
            self.assertEqual(post(do="save", make_noon="on", make_week="on", on="on"), "")
            self.assertEqual(timelapse.settings(), {"on": True, "daylight": False, "hide_name": False, "make": ["week", "noon"]})
            self.assertEqual({v["key"] for v in json.load(urllib.request.urlopen(base + "/state"))["videos"]},
                             {"2027-01-05", "w2027-01-03", "noon"})           # the day's video is there already, so it stays
            self.assertTrue(post(do="video", day="../photos"))
            self.assertEqual(post(do="video", day="2027-01-05"), "")
            self.assertEqual((self.root / "ask-video").read_text(), "2027-01-05")
            self.assertTrue(post(do="video", day="noon") == "" and post(do="delete-day", day="all"))
            self.assertTrue(post(do="delete-day", day="..") and post(do="delete-video", day="../x"))
            timelapse.film("m2027-01").write_bytes(b"x")
            self.assertTrue(post(do="delete-video", day="m2027-01,../x"))     # all or nothing
            self.assertTrue(timelapse.film("m2027-01").exists())
            self.assertEqual(post(do="delete-video", day="2027-01-05,m2027-01"), "")
            self.assertFalse(timelapse.film("m2027-01").exists())
            self.assertFalse(timelapse.film("2027-01-05").exists())
            self.assertEqual(len(timelapse.photos("2027-01-05")), 1)
            self.assertEqual(post(do="delete-day", day="2027-01-05"), "")
            self.assertEqual(timelapse.days(), [])
            self.assertTrue((self.root / "photos").exists())

    def test_looking_through_photos(self):
        import io
        from PIL import Image
        big = io.BytesIO()
        Image.new("RGB", (2304, 1296), "teal").save(big, "JPEG")
        self.x.take = big.getvalue
        for h in (11, 12, 13):
            self.x.step(at(5, h))
        self.x.step(at(6, 9))
        base = self.serve(control.Handler) + "/timelapse/"
        with patch.object(control.Handler, "log_message", lambda *a: None):
            self.assertIn(b"<h1>Photos</h1>", urllib.request.urlopen(base + "photos").read())
            days = json.load(urllib.request.urlopen(base + "photos/all.json"))
            self.assertEqual([d[:2] for d in days], [["2027-01-05", 3], ["2027-01-06", 1]])
            names = json.load(urllib.request.urlopen(base + "photos/2027-01-05.json"))
            self.assertEqual([n[-6:] for n in names], ["110000", "120000", "130000"])
            self.assertEqual(days[0][2], names[1])            # the one nearest noon stands for the day
            self.assertEqual(urllib.request.urlopen(base + "photos/2027-01-05/%s.jpg" % names[0]).read(), big.getvalue())
            small = urllib.request.urlopen(base + "thumbs/2027-01-05/%s.jpg" % names[0]).read()
            self.assertEqual(Image.open(io.BytesIO(small)).size, (480, 270))
            for bad in ("photos/2027-01-05/%s.jpg" % names[0].replace("11", "10"), "photos/../settings.json", "photos/2027-01-05/..%2f..%2fsettings.jpg",
                        "thumbs/2027-01-05/nope.jpg", "thumbs/2027-01-09/1799172000-130000.jpg", "photos/x.json", "thumbs"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(base + bad)
                self.assertEqual(e.exception.code, 404, bad)
                e.exception.close()

    def test_page_before_its_set_up(self):
        (self.root / "status.json").unlink()
        s = json.load(urllib.request.urlopen(self.serve(control.Handler) + "/timelapse/state"))
        self.assertEqual((s["set_up"], s["videos"]), (False, []))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class Video(unittest.TestCase):
    def test_real_one_even_when_the_camera_changes_size(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(timelapse, "ROOT", Path(tmp)):
            timelapse.Lapse()
            folder = Path(tmp, "photos", "2027-01-05")
            folder.mkdir()
            for i, size in enumerate(["2304x1296"] * 3 + ["640x480"] * 3):
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=" + size, "-frames:v", "1",
                                str(folder / ("%d-120000.jpg" % (1000 + i)))], check=True)
            (folder / "1002-120000.jpg").rename(folder / "1009-120000.jpg")
            (folder / "1002-120000.jpg").write_bytes(b"\xff\xd8 half of one")    # mustn't end the video
            timelapse.make_video("2027-01-05")
            (folder / "1002-120000.jpg").unlink()
            out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=codec_name,width,height,nb_read_frames",
                                  "-of", "csv=p=0", str(timelapse.film("2027-01-05"))], capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, "h264,1920,1080,6")
            shutil.copytree(folder, folder.with_name("2027-01-06"))
            timelapse.make_video("all")
            out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0",
                                  str(timelapse.film("all"))], capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, "2")                        # six photos in one half hour, twice, count once each
            self.assertFalse(Path(tmp, "lined-up").exists())


    def test_the_cameras_name_is_covered_and_the_time_isnt(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as tmp, patch.object(timelapse, "ROOT", Path(tmp)):
            timelapse.Lapse()
            folder = Path(tmp, "photos", "2027-01-05")
            folder.mkdir()
            im = Image.new("RGB", (2304, 1296), (40, 60, 90))
            pen = ImageDraw.Draw(im)
            pen.rectangle((24, 10, 550, 42), fill="white")       # the time
            pen.rectangle((24, 64, 272, 99), fill="white")       # the name
            im.save(folder / "1000-120000.jpg", quality=95)

            def bright(hide):
                timelapse.safefile.write(str(Path(tmp, "settings.json")), {"hide_name": hide})
                timelapse.make_video("2027-01-05")
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(timelapse.film("2027-01-05")), "-frames:v", "1", tmp + "/out.png"], check=True)
                out = Image.open(tmp + "/out.png").convert("L")
                return [out.getpixel(at) > 150 for at in ((200, 22), (30, 68), (120, 68), (220, 68))]
            self.assertEqual(bright(True), [True, False, False, False])
            self.assertEqual(bright(False), [True, True, True, True])


if __name__ == "__main__":
    unittest.main()
