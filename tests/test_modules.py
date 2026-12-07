"""Tests for the module registry: defaults, explicit choices, install hints, restart arguments."""

import unittest

from devicehub import devices
from devicehub.devices import ModuleInfo, Need

MISSING = Need("bin", "gibt-es-nicht-xyz", "pkg-arch", "pkg-deb", "pkg-fed")
PRESENT = Need("bin", "sh")


class Registry(unittest.TestCase):
    def test_default_follows_installed_programs(self):
        ok = ModuleInfo("a", "A", "a", "x:y", "", (PRESENT,))
        missing = ModuleInfo("b", "B", "b", "x:y", "", (MISSING,))
        free = ModuleInfo("c", "C", "c", "x:y", "")
        self.assertTrue(devices.enabled(ok, {}))
        self.assertFalse(devices.enabled(missing, {}))
        self.assertTrue(devices.enabled(free, {}))

    def test_explicit_choice_wins(self):
        missing = ModuleInfo("b", "B", "b", "x:y", "", (MISSING,))
        self.assertTrue(devices.enabled(missing, {"b": True}))
        free = ModuleInfo("c", "C", "c", "x:y", "")
        self.assertFalse(devices.enabled(free, {"c": False}))
        self.assertTrue(devices.enabled(free, {"c": "kaputt"}))  # Unsinn in der Datei → Standard

    def test_install_hint_per_distribution(self):
        self.assertEqual(devices.install_hint([MISSING], "arch"), "sudo pacman -S --needed pkg-arch")
        self.assertEqual(devices.install_hint([MISSING], "debian"), "sudo apt install pkg-deb")
        self.assertEqual(devices.install_hint([MISSING, MISSING], "fedora"), "sudo dnf install pkg-fed")
        self.assertEqual(devices.install_hint([], "arch"), "")
        self.assertEqual(devices.install_hint([MISSING], "unknown"), "Paket pkg-arch")

    def test_multiple_packages_and_not_in_repos(self):
        multi = Need("file", "Gst", "a b", "c d", "e")
        no_arch = Need("bin", "tool", "", "tool-deb", "tool-fed", note="eigenes PKGBUILD")
        self.assertEqual(devices.install_command([multi, multi], "debian"), "sudo apt install c d")
        self.assertEqual(devices.install_command([no_arch], "arch"), "")       # nur Hinweis, kein Befehl
        self.assertEqual(devices.install_command([multi, no_arch], "arch"), "sudo pacman -S --needed a b")

    def test_registry_packages_complete(self):
        for info in devices.REGISTRY:
            for n in (*info.needs, *info.optional):
                for fam in devices.FAMILIES:
                    self.assertTrue(n.package(fam) or n.note, f"{info.key}/{n.title}: kein Paket für {fam}")
                if n in info.optional:
                    self.assertTrue(n.purpose, f"{info.key}/{n.title}: optional ohne Zweck")

    def test_python_need(self):
        self.assertTrue(Need("py", "json").present())
        self.assertFalse(Need("py", "gibt_es_nicht_xyz").present())

    def test_device_probe(self):
        self.assertIsNone(ModuleInfo("a", "A", "a", "x:y", "").device_present())  # ohne Prüfung: unbekannt
        for info in devices.REGISTRY:
            if info.probe:
                self.assertIn(info.probe, devices.PROBES)
                self.assertIn(info.device_present(), (True, False, None))  # läuft ohne Fehler

    def test_registry_unique_and_well_formed(self):
        keys = [i.key for i in devices.REGISTRY]
        self.assertEqual(len(keys), len(set(keys)))
        for i in devices.REGISTRY:
            self.assertRegex(i.target, r"^\w+\.module:\w+Module$")

    def test_registry_matches_classes(self):
        try:
            classes = devices.modules()
        except ImportError as e:  # PyQt oder ein Modul fehlt in dieser Umgebung
            self.skipTest(str(e))
        for info, cls in zip(devices.REGISTRY, classes):
            self.assertEqual((cls.key, cls.title, cls.kind), (info.key, info.title, info.kind))


class Restart(unittest.TestCase):
    def test_restart_argv(self):
        try:
            from devicehub.app import restart_argv
        except ImportError as e:
            self.skipTest(str(e))
        self.assertEqual(restart_argv("/usr/bin/python3", ["python3", "start.py", "--tray"]),
                         ["/usr/bin/python3", "start.py"])
        self.assertEqual(restart_argv("/usr/bin/python3", ["python3", "-m", "devicehub", "--test-device"]),
                         ["/usr/bin/python3", "-m", "devicehub", "--test-device"])


if __name__ == "__main__":
    unittest.main()
