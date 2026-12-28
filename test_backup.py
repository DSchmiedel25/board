"""The nightly copy, and getting everything back from it."""

import datetime as dt
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

import backup

NIGHT = dt.datetime(2026, 12, 28, 3, 40).timestamp()
DAY = 86400


class Backup(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.repo, self.data, self.home, self.drive = (os.path.join(self.top, n) for n in ("board", "data", "home", "drive"))
        for d in (self.repo, self.data, self.home, self.drive):
            os.makedirs(d)
        self.mounted = {self.drive}
        for p in (patch.multiple(backup, HERE=self.repo, DATA_DIR=self.data, USER_HOME=self.home, UNITS=self.top + "/units",
                                 STATUS=self.data + "/backup.json", BACKUP_TO=self.drive, STAGE=self.top + "/stage"),
                  patch.object(backup.os.path, "ismount", lambda p: p in self.mounted),
                  patch.object(backup.subprocess, "run", self.program), redirect_stderr(StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        self.put("board/local_config.py", 'JELLYFIN_KEY = "k"')
        self.put("board/guests.json", '[{"name": "Sam"}]')
        self.put("board/guest_photos/saved/kept.png", "kept")
        self.put("board/guest_photos/shown/today.png", "today only")
        self.put("data/sign.json", '{"a": 1}')
        self.put("data/state.json", "{}")
        self.put("data/photos/1.png", "one")
        self.put("data/wall/index.json", "[1]")
        self.put("home/sys.py", "print(1)")
        self.at = os.path.join(self.drive, backup.FOLDER)

    def program(self, words, real=subprocess.run, **kw):
        if words[0] == "crontab":
            raise OSError
        return real(words, **kw)

    def put(self, name, words):
        path = os.path.join(self.top, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(words)

    def get(self, name):
        with open(os.path.join(self.top, name)) as f:
            return f.read()

    def test_there_and_back(self):
        self.assertEqual(backup.says(), (None, "Not set up"))
        worked, said = backup.run(NIGHT)
        self.assertTrue(worked, said)
        self.assertEqual(backup.says(NIGHT + DAY), (True, "Mon 3:40 AM"))
        self.assertEqual(set(backup.read(self.at + "/settings-2026-12-28.tar.gz")),
                         {"board/local_config.py", "board/guests.json", "data/sign.json", "home/sys.py"})
        self.assertFalse(os.path.exists(self.at + "/pictures/guests/today.png"))         # promised to be gone in a day
        # A new card, with only what setup.sh leaves. Even if a night goes by first, nothing there is lost.
        for d in (self.repo, self.data, self.home, self.top + "/stage"):
            shutil.rmtree(d)
            os.makedirs(d)
        self.put("data/sign.json", '{"fresh": 1}')
        self.assertTrue(backup.run(NIGHT + DAY)[0])
        self.assertIn("4 settings files from Dec 28, and 3 pictures", backup.restore("2026-12-28"))
        self.assertEqual((self.get("board/local_config.py"), self.get("data/sign.json"), self.get("data/photos/1.png"),
                          self.get("board/guest_photos/saved/kept.png"), self.get("home/sys.py")),
                         ('JELLYFIN_KEY = "k"', '{"a": 1}', "one", "kept", "print(1)"))
        self.assertEqual(self.get("data/sign.json.before"), '{"fresh": 1}')              # nothing is lost by it
        self.assertEqual(os.stat(self.repo + "/local_config.py").st_mode & 0o077, 0)     # it has keys in it
        with self.assertRaisesRegex(backup.Trouble, "no backup from 2020"):
            backup.restore("2020-01-01")

    def test_never_onto_its_own_card(self):
        self.mounted.clear()
        self.assertEqual(backup.run(NIGHT), (False, "The backup drive isn't connected"))
        self.assertEqual(os.listdir(self.drive), [])
        self.assertEqual(backup.says(NIGHT), (False, "The backup drive isn't connected"))

    def test_says_when_its_not_working(self):
        backup.run(NIGHT)
        self.assertEqual(backup.says(NIGHT + 2 * DAY)[0], True)
        self.assertEqual(backup.says(NIGHT + 4 * DAY), (False, "Hasn't run since Dec 28"))
        with patch.object(backup, "_save", side_effect=OSError(28, "full")):
            self.assertEqual(backup.run(NIGHT + DAY), (False, "The Pi's card is full"))
        with patch.object(backup, "read", return_value={}):
            self.assertIn("didn't match", backup.run(NIGHT + DAY)[1])
        self.assertEqual(backup.status()["good"], NIGHT)
        self.assertTrue(backup.run(NIGHT + 2 * DAY)[0])
        self.assertTrue(backup.says(NIGHT + 2 * DAY)[0])

    def test_how_long_things_stay(self):
        for i in range(500):
            backup.save_settings(self.drive, dt.date(2026, 1, 1) + dt.timedelta(days=i))
        days = [d for d, _ in backup.nights(self.drive)]
        self.assertEqual(days[-14:], [dt.date(2027, 5, 15) - dt.timedelta(days=13 - i) for i in range(14)])
        self.assertEqual([d.day for d in days[:-14]], [1] * 12)
        self.assertEqual(days[0], dt.date(2026, 6, 1))

    def test_deleted_pictures_go_a_month_later(self):
        backup.run(NIGHT)
        there = self.at + "/pictures/photos/1.png"
        copied = os.stat(there).st_ino
        backup.run(NIGHT + DAY)
        self.assertEqual(os.stat(there).st_ino, copied)                             # not sent again
        self.put("data/photos/1.png", "one, changed")
        backup.run(NIGHT + 2 * DAY)
        self.assertEqual(os.path.getsize(there), 12)
        os.remove(self.data + "/photos/1.png")
        backup.run(NIGHT + 30 * DAY)
        self.assertTrue(os.path.exists(there))
        backup.run(NIGHT + 34 * DAY)
        self.assertFalse(os.path.exists(there))
        with open(self.at + "/pictures.json") as f:
            self.assertNotIn("photos/1.png", json.load(f))

    def test_over_the_network(self):
        said, answer = [], [0, ""]

        def program(words, **kw):
            said.append(words)
            if words[0] == "crontab":
                raise OSError
            return subprocess.CompletedProcess(words, answer[0], "", answer[1])
        with patch.object(backup.subprocess, "run", program), patch.object(backup, "BACKUP_TO", "me@mac.local"):
            self.assertTrue(backup.run(NIGHT)[0])
            calls = [w for w in said if w[0] != "crontab"]
            self.assertEqual([w[0] for w in calls], ["ssh", "rsync", "rsync"])
            self.assertEqual(calls[0][-2:], ("me@mac.local", "mkdir -p -m 700 board-backup"))
            self.assertEqual(calls[1][-2], "me@mac.local:board-backup/")                 # gets what's there first
            self.assertNotIn("--delete", calls[1])
            self.assertEqual(calls[2][-1], "me@mac.local:board-backup/")
            said.clear()
            backup.run(NIGHT + DAY)
            self.assertEqual([w[0] for w in said if w[0] != "crontab"], ["ssh", "rsync"])
            for code, words, why in ((255, "ssh: connect to host mac.local port 22: Connection refused", "Can't reach"),
                                     (255, "me@mac.local: Permission denied (publickey,password).", "didn't accept the Pi's key"),
                                     (255, "Host key verification failed.", "doesn't know that computer"),
                                     (11, "rsync: write failed: No space left on device (28)", "drive is full"), (23, "?", "didn't go through")):
                answer[:] = code, words
                self.assertIn(why, backup.run(NIGHT)[1])
        with patch.object(backup, "BACKUP_TO", ""):
            self.assertEqual((backup.run(NIGHT), backup.says()), ((False, "Not set up"), (None, "Not set up")))

    def test_on_the_settings_page(self):
        import control
        with patch.object(control, "DATA_DIR", self.data):
            self.assertIn("Not set up", control.pi_rows())
            self.assertNotIn("dot bad", control.pi_rows())
            self.mounted.clear()
            backup.run()
            self.assertIn("isn&#x27;t connected", control.pi_rows())
            self.assertEqual(control.well(control.pi_rows()), "Needs a look")


if __name__ == "__main__":
    unittest.main()
