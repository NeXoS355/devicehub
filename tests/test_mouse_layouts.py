"""Tests for the per-model mouse button layouts (no ratbagd needed)."""

import unittest

from devicehub.devices.mouse import layouts


class Layouts(unittest.TestCase):
    def test_usb_id(self):
        self.assertEqual(layouts.usb_id("usb:046d:c332:0"), "046d:c332")
        self.assertEqual(layouts.usb_id("USB:046D:C332:0"), "046d:c332")
        self.assertEqual(layouts.usb_id("bluetooth:046d:b023:0"), "046d:b023")
        self.assertEqual(layouts.usb_id(""), "")
        self.assertEqual(layouts.usb_id("unknown"), "")

    def test_lookup(self):
        self.assertIs(layouts.for_model("usb:046d:c332:0"), layouts.G502)
        self.assertIs(layouts.for_model("usb:1532:0084:0"), layouts.GENERIC)
        self.assertIs(layouts.for_model(""), layouts.GENERIC)

    def test_names(self):
        self.assertEqual(layouts.G502.name(6), "Neben links, hinten (G7)")
        self.assertEqual(layouts.G502.name(11), "Taste 12")
        self.assertEqual(layouts.GENERIC.name(5), "Taste 6")

    def test_parts_match_names(self):
        for lay in (layouts.G502, layouts.GENERIC, *layouts.LAYOUTS.values()):
            self.assertLessEqual(max(lay.parts), len(lay.names) - 1)
            for p in lay.parts.values():
                self.assertIn(p.view, ("top", "side"))

    def test_generic_only_safe_buttons(self):
        self.assertEqual(sorted(layouts.GENERIC.parts), [0, 1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
