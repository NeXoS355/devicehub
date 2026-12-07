"""Tests for the iOS update helpers, dependency install commands and the terminal wrapper."""

import unittest
from datetime import datetime, timedelta, timezone

from devicehub.core import terminal
from devicehub.devices.phone import deps
from devicehub.devices.phone import update as up

GB = 1_000_000_000
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
FW = up.Firmware("27.3", "24C50", 11 * GB, "https://updates.cdn-apple.com/x.ipsw")


class Versions(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(up.newer("27.3", "27.2.1"))
        self.assertTrue(up.newer("27.10", "27.9"))
        self.assertFalse(up.newer("27.2.1", "27.2.1"))
        self.assertFalse(up.newer("27.2", "27.2.0"))
        self.assertFalse(up.newer("26.6.2", "27.0"))

    def test_parse_only_signed_newest_first(self):
        data = {"identifier": "iPad15,7", "firmwares": [
            {"version": "27.2", "buildid": "a", "signed": False, "filesize": 1, "url": "u"},
            {"version": "27.2.1", "buildid": "b", "signed": True, "filesize": 2, "url": "u"},
            {"version": "27.3", "buildid": "c", "signed": True, "filesize": 3, "url": "u"},
        ]}
        self.assertEqual([f.version for f in up.parse_firmwares(data, "iPad15,7")], ["27.3", "27.2.1"])

    def test_parse_rejects_other_device(self):
        with self.assertRaises(ValueError):
            up.parse_firmwares({"identifier": "iPhone18,1", "firmwares": []}, "iPad15,7")


class Command(unittest.TestCase):
    def test_update_never_erases_or_skips_prompts(self):
        cmd = up.command("0000-ABC", "/usr/local/bin/idevicerestore")
        self.assertIn("&& /usr/local/bin/idevicerestore -u 0000-ABC -l -C", cmd)
        for flag in (" -e", "--erase", " -y", "--no-input"):
            self.assertNotIn(flag, cmd)


class Checks(unittest.TestCase):
    def run_checks(self, **kw):
        args = dict(has_tool=True, fw=FW, installed="27.2.1", battery=80, charging=False,
                    backup_date=NOW - timedelta(hours=2), cloud_date=None, now=NOW)
        args.update(kw)
        return [c.ok for c in up.checks(**args)][:4]

    def test_all_fine(self):
        self.assertEqual(self.run_checks(), [True] * 4)

    def test_low_battery_ok_when_charging(self):
        self.assertFalse(self.run_checks(battery=20)[2])
        self.assertTrue(self.run_checks(battery=20, charging=True)[2])

    def test_old_backup_but_recent_icloud(self):
        old = NOW - timedelta(days=3)
        self.assertFalse(self.run_checks(backup_date=old)[3])
        self.assertTrue(self.run_checks(backup_date=old, cloud_date=NOW - timedelta(hours=1))[3])

    def test_already_current(self):
        self.assertFalse(self.run_checks(installed="27.3")[1])

    def test_space_need(self):
        self.assertEqual(up.space_need(FW), 23 * GB)


class Deps(unittest.TestCase):
    def test_os_family(self):
        self.assertEqual(deps.os_family('ID=cachyos\nID_LIKE=arch\n'), "arch")
        self.assertEqual(deps.os_family('ID=ubuntu\nID_LIKE="debian"\n'), "debian")
        self.assertEqual(deps.os_family('ID="fedora"\n'), "fedora")
        self.assertEqual(deps.os_family('ID=gentoo\n'), "unknown")

    def tools(self, *names):
        return [t for t in deps.TOOLS if t.binary in names]

    def test_debian(self):
        self.assertEqual(deps.install_command(self.tools("idevicebackup2", "idevicerestore"), "debian"),
                         "sudo apt install libimobiledevice-utils idevicerestore")

    def test_arch_without_restore_uses_pacman(self):
        self.assertEqual(deps.install_command(self.tools("usbmuxd"), "arch", helper="paru"),
                         "sudo pacman -S --needed usbmuxd")

    def test_arch_restore_with_helper_builds_own_pkgbuild(self):
        cmd = deps.install_command(self.tools("idevicerestore"), "arch", helper="paru")
        self.assertTrue(cmd.startswith("paru -S --needed libirecovery && "))
        self.assertIn("packaging/idevicerestore/PKGBUILD", cmd)
        self.assertIn("makepkg -si", cmd)

    def test_arch_restore_without_helper_builds_libirecovery(self):
        cmd = deps.install_command(self.tools("idevicerestore"), "arch", helper=None)
        self.assertIn("aur.archlinux.org/libirecovery.git", cmd)

    def test_nothing_missing_or_unknown_system(self):
        self.assertIsNone(deps.install_command([], "arch"))
        self.assertIsNone(deps.install_command(self.tools("usbmuxd"), "unknown"))

    def test_sources(self):
        restore, mux = self.tools("idevicerestore")[0], self.tools("usbmuxd")[0]
        self.assertIn("AUR (über paru)", deps.source(restore, "arch", helper="paru"))
        self.assertIn("PKGBUILD", deps.source(restore, "arch", helper=None))
        self.assertEqual(deps.source(mux, "arch"), "Arch-Paketquelle (pacman, Paket usbmuxd)")
        self.assertIn("apt", deps.source(restore, "debian"))

    def test_pkgbuild_exists(self):
        self.assertTrue((deps.PKGBUILD_DIR / "PKGBUILD").is_file())


class Terminal(unittest.TestCase):
    def test_script_waits_for_enter(self):
        s = terminal.script("echo hi", "Titel")
        self.assertIn("echo hi;", s)
        self.assertIn("read -rp", s)


if __name__ == "__main__":
    unittest.main()
