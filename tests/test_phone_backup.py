"""Tests for the iOS backup helpers (space estimate, progress parsing, backup status)."""

import plistlib
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from devicehub.devices.phone import backup as bk

GB = 1_000_000_000


class Estimate(unittest.TestCase):
    def test_first_backup_needs_used_space_plus_reserve(self):
        e = bk.estimate(used=30 * GB, existing=0, free=100 * GB)
        self.assertEqual(e.need, 31 * GB)
        self.assertTrue(e.enough)

    def test_existing_backup_counts_towards_space(self):
        e = bk.estimate(used=30 * GB, existing=25 * GB, free=7 * GB)
        self.assertEqual(e.need, 6 * GB)
        self.assertTrue(e.enough)

    def test_too_little_space(self):
        e = bk.estimate(used=30 * GB, existing=0, free=20 * GB)
        self.assertFalse(e.enough)

    def test_space_levels(self):
        self.assertEqual(bk.space_level(bk.estimate(used=9 * GB, existing=0, free=100 * GB)), "ok")
        self.assertEqual(bk.space_level(bk.estimate(used=9 * GB, existing=0, free=11 * GB)), "tight")
        self.assertEqual(bk.space_level(bk.estimate(used=9 * GB, existing=0, free=5 * GB)), "low")

    def test_backup_larger_than_used_needs_only_reserve(self):
        self.assertEqual(bk.estimate(used=10 * GB, existing=12 * GB, free=0).need, GB)


class Progress(unittest.TestCase):
    def test_last_overall_percentage_wins(self):
        self.assertEqual(bk.parse_progress("\r[===   ]  12% Finished\r[=====  ]  47% Finished"), 47.0)

    def test_per_block_progress_is_ignored(self):
        out = "\r[==   ]  12% Finished\n\r[====   ]  80% (2.7 MB/3.4 MB)     \r[=====]  100% (3.4 MB/3.4 MB)     "
        self.assertEqual(bk.parse_progress(out), 12.0)
        self.assertIsNone(bk.parse_progress("\r[====   ]  80% (2.7 MB/3.4 MB)     "))

    def test_no_percentage(self):
        self.assertIsNone(bk.parse_progress("Receiving files"))

    def test_device_error_with_description(self):
        out = "*** Waiting for passcode to be entered on the device ***\nErrorCode 208: Passcode timeout\nBackup Failed (Error Code 208).\n"
        ok, txt = bk.result_text(208, out)
        self.assertFalse(ok)
        self.assertIn("Fehler 208 (Passcode timeout)", txt)
        self.assertIn("Gerätecode", txt)

    def test_command_is_line_buffered(self):
        cmd = bk.backup_command("abc", Path("/tmp/x"))
        self.assertEqual(cmd[-4:], ["-u", "abc", "backup", "/tmp/x"])
        if cmd[0] == "stdbuf":
            self.assertEqual(cmd[1:4], ["-oL", "-eL", "idevicebackup2"])

    def test_result_texts(self):
        self.assertTrue(bk.result_text(0, "...\nBackup Successful.\n")[0])
        self.assertEqual(bk.result_text(1, "Backup Aborted.")[1], "Backup abgebrochen.")
        self.assertFalse(bk.result_text(0, "something odd")[0])


class Status(unittest.TestCase):
    def test_missing_backup(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(bk.read_status(Path(d), "abc").exists)

    def test_finished_encrypted_backup(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "abc"
            b.mkdir()
            date = datetime(2026, 12, 7, 12, 0)
            (b / "Status.plist").write_bytes(plistlib.dumps({"SnapshotState": "finished", "Date": date}))
            (b / "Manifest.plist").write_bytes(plistlib.dumps({"IsEncrypted": True}))
            (b / "data").write_bytes(b"x" * 1000)
            s = bk.read_status(Path(d), "abc")
            self.assertTrue(s.complete)
            self.assertTrue(s.encrypted)
            self.assertEqual(s.date, date.replace(tzinfo=timezone.utc))
            self.assertGreaterEqual(s.size, 1000)

    def test_apple_time(self):
        self.assertEqual(bk.apple_time(0).year, 2001)


if __name__ == "__main__":
    unittest.main()
