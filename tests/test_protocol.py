"""Tests for the HueStream frame layout and the small parsers around it."""

import struct
import unittest

from huesync import entertainment as ent
from huesync import screensync as ss

AREA = "033ea848-24f3-4d16-9e6e-b6a1e9c5ce92"  # 36 chars, like a real area id


class Frame(unittest.TestCase):
    def test_header_and_fixed_fields(self):
        data = ent.frame(AREA, [(0, (1, 2, 3))], seq=7)
        self.assertEqual(data[:9], b"HueStream")
        self.assertEqual(data[9:11], bytes([0x02, 0x00]))  # version 2.0
        self.assertEqual(data[11], 7)                      # sequence
        self.assertEqual(data[12:14], b"\x00\x00")         # reserved
        self.assertEqual(data[14], ent.COLORSPACE_RGB)
        self.assertEqual(data[15], 0)                      # reserved
        self.assertEqual(data[16:52].decode(), AREA)

    def test_channel_payload_is_big_endian_16_bit(self):
        data = ent.frame(AREA, [(3, (0x1234, 0xABCD, 0x00FF))])
        body = data[52:]
        self.assertEqual(len(body), 7)
        self.assertEqual(body[0], 3)
        self.assertEqual(struct.unpack(">HHH", body[1:]), (0x1234, 0xABCD, 0x00FF))

    def test_length_grows_by_seven_per_channel(self):
        base = len(ent.frame(AREA, []))
        self.assertEqual(base, 52)
        for n in (1, 2, 4, 10):
            chans = [(i, (0, 0, 0)) for i in range(n)]
            self.assertEqual(len(ent.frame(AREA, chans)), 52 + 7 * n)

    def test_non_contiguous_channel_ids_are_preserved(self):
        # Channel ids come from the bridge and need not start at 0.
        data = ent.frame(AREA, [(5, (0, 0, 0)), (2, (0, 0, 0))])
        self.assertEqual(data[52], 5)
        self.assertEqual(data[59], 2)

    def test_sequence_wraps_into_one_byte(self):
        self.assertEqual(ent.frame(AREA, [], seq=256)[11], 0)
        self.assertEqual(ent.frame(AREA, [], seq=511)[11], 255)

    def test_rejects_wrong_area_id_length(self):
        with self.assertRaises(ValueError):
            ent.frame("too-short", [(0, (0, 0, 0))])

    def test_rejects_out_of_range_channel(self):
        with self.assertRaises(ValueError):
            ent.frame(AREA, [(256, (0, 0, 0))])


class ParseZones(unittest.TestCase):
    def test_parses_both_separators(self):
        self.assertEqual(ss.parse_zones("4x4"), (4, 4))
        self.assertEqual(ss.parse_zones("8X4"), (8, 4))
        self.assertEqual(ss.parse_zones("6*3"), (6, 3))

    def test_rejects_nonsense(self):
        for bad in ("4", "4x", "x4", "4x4x4", "axb", ""):
            with self.assertRaises(ValueError, msg=bad):
                ss.parse_zones(bad)

    def test_rejects_zero_or_negative(self):
        for bad in ("0x4", "4x0", "-1x4"):
            with self.assertRaises(ValueError, msg=bad):
                ss.parse_zones(bad)


class ColourShaping(unittest.TestCase):
    def test_black_stays_black(self):
        self.assertEqual(ss._shape((0.0, 0.0, 0.0), ss.Tuning()), (0, 0, 0))

    def test_white_reaches_full_scale(self):
        self.assertEqual(ss._shape((255.0, 255.0, 255.0), ss.Tuning()), (65535,) * 3)

    def test_grey_stays_neutral_under_saturation_boost(self):
        r, g, b = ss._shape((128.0, 128.0, 128.0), ss.Tuning(saturation=2.0))
        self.assertEqual(r, g)
        self.assertEqual(g, b)

    def test_saturation_pushes_a_tinted_colour_further_apart(self):
        plain = ss._shape((120.0, 30.0, 40.0), ss.Tuning(saturation=1.0))
        boosted = ss._shape((120.0, 30.0, 40.0), ss.Tuning(saturation=1.6))
        self.assertGreater(boosted[0] - max(boosted[1:]), plain[0] - max(plain[1:]))

    def test_output_always_within_16_bit_range(self):
        extreme = ss.Tuning(saturation=4.0, brightness=8.0, gamma=0.5)
        for rgb in [(0.0, 0.0, 0.0), (255.0, 0.0, 0.0), (255.0, 255.0, 255.0),
                    (3.0, 250.0, 7.0)]:
            for c in ss._shape(rgb, extreme):
                self.assertGreaterEqual(c, 0)
                self.assertLessEqual(c, 65535)

    def test_black_floor_suppresses_near_black(self):
        t = ss.Tuning(black_floor=10)
        self.assertEqual(ss._shape((5.0, 5.0, 5.0), t), (0, 0, 0))
        self.assertNotEqual(ss._shape((40.0, 40.0, 40.0), t), (0, 0, 0))


class Brightness(unittest.TestCase):
    """brightness is an exposure applied before gamma, not a gain after it."""

    def test_neutral_at_one(self):
        base = ss._shape((128.0, 100.0, 60.0), ss.Tuning(brightness=1.0))
        self.assertEqual(base, ss._shape((128.0, 100.0, 60.0), ss.Tuning()))

    def test_scales_output_by_brightness_to_the_power_of_gamma(self):
        t1 = ss.Tuning(brightness=1.0, gamma=2.2, saturation=1.0)
        t2 = ss.Tuning(brightness=1.5, gamma=2.2, saturation=1.0)
        # 64/255 is well clear of both the black floor and the clipping point.
        a = ss._shape((64.0, 64.0, 64.0), t1)[0]
        b = ss._shape((64.0, 64.0, 64.0), t2)[0]
        self.assertAlmostEqual(b / a, 1.5 ** 2.2, delta=0.02)

    def test_post_gamma_gain_would_have_been_weaker(self):
        # Guards the actual fix: the old behaviour scaled by brightness only.
        t = ss.Tuning(brightness=1.5, gamma=2.2, saturation=1.0)
        a = ss._shape((64.0, 64.0, 64.0), ss.Tuning(gamma=2.2, saturation=1.0))[0]
        b = ss._shape((64.0, 64.0, 64.0), t)[0]
        self.assertGreater(b / a, 2.0)

    def test_below_one_dims(self):
        t = ss.Tuning(brightness=0.5, gamma=2.2, saturation=1.0)
        a = ss._shape((128.0, 128.0, 128.0), ss.Tuning(gamma=2.2, saturation=1.0))[0]
        b = ss._shape((128.0, 128.0, 128.0), t)[0]
        self.assertLess(b, a)
        self.assertAlmostEqual(b / a, 0.5 ** 2.2, delta=0.02)

    def test_clips_instead_of_overflowing(self):
        t = ss.Tuning(brightness=4.0)
        self.assertEqual(ss._shape((200.0, 200.0, 200.0), t), (65535,) * 3)

    def test_greys_stay_grey_at_any_brightness(self):
        for b in (0.3, 1.0, 1.7, 3.0):
            r, g, bl = ss._shape((90.0, 90.0, 90.0), ss.Tuning(brightness=b))
            self.assertEqual(r, g)
            self.assertEqual(g, bl)

    def test_default_gamma_passes_srgb_through(self):
        # Guards the corrected default: 2.2 put a normal desktop at well under
        # 1% of full scale, which looks like "not working".
        self.assertEqual(ss.Tuning().gamma, 1.0)
        for v in (40.0, 128.0, 200.0):
            got = ss._shape((v, v, v), ss.Tuning(saturation=1.0))[0]
            self.assertAlmostEqual(got / 65535, v / 255.0, delta=0.002)

    def test_gamma_above_one_darkens_mid_tones(self):
        # Ratio is exactly v**(gamma-1) for a grey of value v, so check that
        # relation rather than a hand-picked threshold.
        for v in (20.0, 40.0, 128.0):
            plain = ss._shape((v, v, v), ss.Tuning(saturation=1.0))[0]
            deep = ss._shape((v, v, v), ss.Tuning(saturation=1.0, gamma=2.2))[0]
            self.assertLess(deep, plain)
            self.assertAlmostEqual(deep / plain, (v / 255.0) ** 1.2, delta=0.01)

    def test_gamma_2_2_crushes_a_dark_desktop(self):
        # The measured case: zone means around 0.3 of full scale ended up at
        # well under a fifth of their pass-through value.
        plain = ss._shape((77.0, 77.0, 77.0), ss.Tuning(saturation=1.0))[0]
        deep = ss._shape((77.0, 77.0, 77.0), ss.Tuning(saturation=1.0, gamma=2.2))[0]
        self.assertLess(deep / plain, 0.25)

    def test_brightness_still_helps_at_the_default_gamma(self):
        dim = ss._shape((40.0, 40.0, 40.0), ss.Tuning())[0]
        brighter = ss._shape((40.0, 40.0, 40.0), ss.Tuning(brightness=1.4))[0]
        self.assertGreater(brighter, dim)


if __name__ == "__main__":
    unittest.main()
