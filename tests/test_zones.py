"""Tests for the zone grid and the screen-to-room mapping."""

import unittest

from huesync import zones


def solid(w, h, rgb):
    return bytes(bytes(rgb) * w * h)


def quadrants(w, h, tl, tr, bl, br):
    """Frame split into four solid quadrants."""
    out = bytearray()
    for y in range(h):
        top = y < h // 2
        for x in range(w):
            left = x < w // 2
            out += bytes((tl if left else tr) if top else (bl if left else br))
    return bytes(out)


class ZoneColors(unittest.TestCase):
    def test_solid_frame_gives_same_colour_everywhere(self):
        data = solid(32, 18, (10, 20, 30))
        got = zones.zone_colors(data, 32, 18, 4, 4)
        self.assertEqual(len(got), 16)
        for z in got:
            self.assertEqual(z, (10.0, 20.0, 30.0))

    def test_quadrants_land_in_the_right_corners(self):
        data = quadrants(32, 16, (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
        got = zones.zone_colors(data, 32, 16, 2, 2)
        self.assertEqual(got[0], (255.0, 0.0, 0.0))    # top-left
        self.assertEqual(got[1], (0.0, 255.0, 0.0))    # top-right
        self.assertEqual(got[2], (0.0, 0.0, 255.0))    # bottom-left
        self.assertEqual(got[3], (255.0, 255.0, 0.0))  # bottom-right

    def test_every_pixel_counted_exactly_once(self):
        # A gradient makes double-counting or gaps visible: the mean of all zone
        # means (zones are equal-sized here) must equal the frame mean.
        w, h = 24, 12
        data = bytearray()
        for y in range(h):
            for x in range(w):
                data += bytes((x * 10 % 256, y * 20 % 256, (x + y) % 256))
        data = bytes(data)
        got = zones.zone_colors(data, w, h, 4, 3)
        for ch in range(3):
            zone_mean = sum(z[ch] for z in got) / len(got)
            frame_mean = sum(data[ch::3]) / (w * h)
            self.assertAlmostEqual(zone_mean, frame_mean, places=6)

    def test_indivisible_grid_does_not_crash_or_skip(self):
        got = zones.zone_colors(solid(7, 5, (1, 2, 3)), 7, 5, 4, 4)
        self.assertEqual(len(got), 16)
        for z in got:
            self.assertEqual(z, (1.0, 2.0, 3.0))


class ZoneCenters(unittest.TestCase):
    def test_corners_and_order(self):
        c = zones.zone_centers(4, 4)
        self.assertEqual(len(c), 16)
        self.assertAlmostEqual(c[0][0], -0.75)   # first zone is left ...
        self.assertAlmostEqual(c[0][1], -0.75)   # ... and at the back
        self.assertAlmostEqual(c[3][0], +0.75)   # top-right
        self.assertAlmostEqual(c[12][1], +0.75)  # bottom-left is at the front

    def test_flip_y_mirrors_the_depth_axis(self):
        normal = zones.zone_centers(2, 2)
        flipped = zones.zone_centers(2, 2, flip_y=True)
        for a, b in zip(normal, flipped):
            self.assertAlmostEqual(a[0], b[0])
            self.assertAlmostEqual(a[1], -b[1])


class Weights(unittest.TestCase):
    def test_weighted_is_normalised(self):
        w = zones.channel_weights({0: (-0.5, 0.0), 1: (0.5, 0.0)}, 4, 4)
        for weights in w.values():
            self.assertAlmostEqual(sum(weights), 1.0, places=9)

    def test_light_reads_mostly_its_own_corner(self):
        # Light at back-left must weight the top-left zone highest.
        w = zones.channel_weights({0: (-0.75, -0.75)}, 4, 4, blend=0.5)[0]
        self.assertEqual(max(range(len(w)), key=w.__getitem__), 0)

    def test_front_right_light_picks_bottom_right_zone(self):
        w = zones.channel_weights({0: (0.75, 0.75)}, 4, 4, blend=0.5)[0]
        self.assertEqual(max(range(len(w)), key=w.__getitem__), 15)

    def test_nearest_is_a_single_zone(self):
        w = zones.channel_weights({0: (-0.9, -0.9)}, 4, 4, mode="nearest")[0]
        self.assertEqual(sum(w), 1.0)
        self.assertEqual(w.count(0.0), 15)
        self.assertEqual(w[0], 1.0)

    def test_smaller_sigma_concentrates_weight(self):
        tight = zones.channel_weights({0: (-0.75, -0.75)}, 4, 4, blend=0.25)[0]
        loose = zones.channel_weights({0: (-0.75, -0.75)}, 4, 4, blend=1.5)[0]
        self.assertGreater(tight[0], loose[0])

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            zones.channel_weights({0: (0.0, 0.0)}, 4, 4, mode="bogus")
        with self.assertRaises(ValueError):
            zones.channel_weights({0: (0.0, 0.0)}, 4, 4, blend=0.0)


class Mixing(unittest.TestCase):
    def test_mix_picks_out_the_weighted_zone(self):
        zs = [(0.0, 0.0, 0.0)] * 4
        zs[2] = (100.0, 200.0, 50.0)
        weights = [0.0, 0.0, 1.0, 0.0]
        self.assertEqual(zones.mix(zs, weights), (100.0, 200.0, 50.0))

    def test_mix_averages(self):
        zs = [(0.0, 0.0, 0.0), (100.0, 100.0, 100.0)]
        got = zones.mix(zs, [0.25, 0.75])
        self.assertEqual(got, (75.0, 75.0, 75.0))

    def test_end_to_end_corner_light_follows_its_corner(self):
        # Red top-left, green top-right, blue bottom-left, yellow bottom-right.
        data = quadrants(32, 16, (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
        zs = zones.zone_colors(data, 32, 16, 4, 4)
        pos = {
            0: (-0.75, -0.75),  # back-left   -> red
            1: (+0.75, -0.75),  # back-right  -> green
            2: (-0.75, +0.75),  # front-left  -> blue
            3: (+0.75, +0.75),  # front-right -> yellow
        }
        w = zones.channel_weights(pos, 4, 4, blend=0.35)
        dominant = {}
        for ch in pos:
            r, g, b = zones.mix(zs, w[ch])
            dominant[ch] = max((("r", r), ("g", g), ("b", b)), key=lambda t: t[1])[0]
        self.assertEqual(dominant[0], "r")
        self.assertEqual(dominant[1], "g")
        self.assertEqual(dominant[2], "b")
        # yellow is r+g; assert both are high and blue is not
        r, g, b = zones.mix(zs, w[3])
        self.assertGreater(min(r, g), b * 2)


class AsciiMap(unittest.TestCase):
    def test_map_shape_and_labels(self):
        pos = {0: (-0.75, -0.75), 1: (0.75, 0.75)}
        w = zones.channel_weights(pos, 4, 4, blend=0.4)
        text = zones.ascii_map(pos, w, 4, 4, names={0: "Links", 1: "Rechts"})
        lines = text.splitlines()
        self.assertEqual(len(lines), 1 + 4 + 1)  # header + rows + legend
        self.assertIn("L", lines[1])             # back row dominated by "Links"
        self.assertIn("R", lines[4])             # front row by "Rechts"


class NumpyEquivalence(unittest.TestCase):
    """The numpy fast path must agree with the reference implementation."""

    def frames(self):
        import random
        rng = random.Random(1234)
        for w, h, cols, rows in [
            (32, 18, 4, 4), (64, 36, 8, 4), (24, 12, 4, 3),
            (7, 5, 4, 4), (31, 17, 5, 3), (16, 9, 1, 1),
        ]:
            data = bytes(rng.randrange(256) for _ in range(w * h * 3))
            yield data, w, h, cols, rows

    def test_paths_match(self):
        for data, w, h, cols, rows in self.frames():
            ref = zones._zone_colors_py(data, w, h, cols, rows)
            got = zones.zone_colors(data, w, h, cols, rows)
            self.assertEqual(len(ref), len(got), (w, h, cols, rows))
            for a, b in zip(ref, got):
                for ca, cb in zip(a, b):
                    self.assertAlmostEqual(ca, cb, places=9, msg=(w, h, cols, rows))

    def test_numpy_path_was_actually_exercised(self):
        self.assertIsNotNone(zones._np, "numpy missing: equivalence test is vacuous")


class LabelCollisions(unittest.TestCase):
    def test_same_initial_still_distinguishable(self):
        pos = {0: (-0.9, 0.0), 1: (0.9, 0.0)}
        w = zones.channel_weights(pos, 4, 1, blend=0.4)
        text = zones.ascii_map(
            pos, w, 4, 1, names={0: "Hue color lamp 1", 1: "Hue color lamp 2"}
        )
        row = text.splitlines()[1]
        marks = [c for c in row if c.isalpha()]
        self.assertEqual(len(set(marks)), 2, f"labels collided: {row!r}")
        # leftmost zone belongs to the left light, rightmost to the right one
        self.assertNotEqual(marks[0], marks[-1])


class MappingWarnings(unittest.TestCase):
    def test_warns_when_lights_share_depth_but_rows_split(self):
        pos = {0: (-0.7, -0.6), 1: (0.7, -0.6)}
        notes = zones.mapping_warnings(pos, 8, 4)
        self.assertTrue(any("depth" in n for n in notes), notes)
        self.assertTrue(any("rows=1" in n for n in notes), notes)

    def test_quiet_with_one_row(self):
        pos = {0: (-0.7, -0.6), 1: (0.7, -0.6)}
        self.assertEqual(zones.mapping_warnings(pos, 8, 1), [])

    def test_warns_about_columns_too(self):
        pos = {0: (0.0, -0.7), 1: (0.0, 0.7)}
        notes = zones.mapping_warnings(pos, 4, 4)
        self.assertTrue(any("width" in n and "cols=1" in n for n in notes), notes)

    def test_quiet_when_lights_really_spread(self):
        pos = {0: (-0.7, -0.6), 1: (0.7, -0.6), 2: (-0.7, 0.6), 3: (0.7, 0.6)}
        self.assertEqual(zones.mapping_warnings(pos, 4, 4), [])

    def test_no_positions_no_warnings(self):
        self.assertEqual(zones.mapping_warnings({}, 8, 4), [])

    def test_single_row_and_col_weights_every_zone_of_that_axis_equally(self):
        # The claim the warning rests on: with rows=1 the depth of a light no
        # longer biases anything, because every zone centre shares one y.
        for y in (-0.9, -0.6, 0.0, 0.8):
            w = zones.channel_weights({0: (0.0, y)}, 4, 1, blend=0.5)[0]
            self.assertAlmostEqual(w[0], w[3], places=12)
            self.assertAlmostEqual(w[1], w[2], places=12)

    def test_the_bias_the_warning_describes_is_real(self):
        # rows=4 with a light at y=-0.6: back row must dominate the front row.
        w = zones.channel_weights({0: (0.0, -0.6)}, 1, 4, blend=0.5)[0]
        self.assertGreater(w[0] / w[3], 10.0)


class SampleSpread(unittest.TestCase):
    """Spread decides how far apart the sampled points sit on screen."""

    POS = {0: (-0.5, 0.0), 1: (0.5, 0.0)}

    def test_one_is_identity(self):
        self.assertEqual(zones.sample_centers(self.POS, 1.0), self.POS)

    def test_above_one_pushes_outwards(self):
        got = zones.sample_centers(self.POS, 1.5)
        self.assertAlmostEqual(got[0][0], -0.75)
        self.assertAlmostEqual(got[1][0], +0.75)

    def test_below_one_pulls_to_the_centre(self):
        got = zones.sample_centers(self.POS, 0.4)
        self.assertAlmostEqual(got[0][0], -0.2)
        self.assertAlmostEqual(got[1][0], +0.2)

    def test_clamped_to_the_grid_box(self):
        got = zones.sample_centers({0: (-0.9, 0.8)}, 4.0)
        self.assertEqual(got[0], (-1.0, 1.0))

    def test_scales_both_axes(self):
        got = zones.sample_centers({0: (0.5, -0.5)}, 2.0)
        self.assertAlmostEqual(got[0][0], 1.0)
        self.assertAlmostEqual(got[0][1], -1.0)

    def test_weights_follow_the_spread(self):
        tight = zones.channel_weights(self.POS, 8, 1, blend=0.3, spread=0.3)
        wide = zones.channel_weights(self.POS, 8, 1, blend=0.3, spread=2.0)
        peak = lambda w: max(range(len(w)), key=w.__getitem__)
        self.assertEqual(peak(wide[0]), 0)          # pushed to the left edge
        self.assertEqual(peak(wide[1]), 7)          # and the right edge
        self.assertGreater(peak(tight[0]), peak(wide[0]))
        self.assertLess(peak(tight[1]), peak(wide[1]))

    def test_spread_one_matches_the_old_behaviour(self):
        without = zones.channel_weights(self.POS, 6, 2, blend=0.4)
        with_one = zones.channel_weights(self.POS, 6, 2, blend=0.4, spread=1.0)
        self.assertEqual(without, with_one)

    def test_spread_is_part_of_the_mapping_identity(self):
        # Otherwise a live change would not rebuild the weights.
        from huesync import screensync as ss
        a = ss.Mapping(spread=1.0)
        b = ss.Mapping(spread=1.4)
        self.assertNotEqual(ss._mapping_key(a), ss._mapping_key(b))


class BlendInZoneWidths(unittest.TestCase):
    """blend is a window width in zone widths, not an absolute distance."""

    POS = {0: (-0.70, -0.60), 1: (0.70, -0.60)}

    def half_black_half_red(self, w=96, h=36):
        data = bytearray()
        for _y in range(h):
            for x in range(w):
                data += bytes((255, 0, 0) if x >= w // 2 else (0, 0, 0))
        return bytes(data)

    def test_a_lamp_over_black_stays_black_at_one_zone(self):
        # The reported bug: the lamp glowed red while its marker sat on black.
        data = self.half_black_half_red()
        grid = zones.zone_colors(data, 96, 36, 8, 1)
        w = zones.channel_weights(self.POS, 8, 1, blend=1.0)
        left = zones.mix(grid, w[0])
        self.assertLess(max(left), 1.0, f"left lamp still picked up {left}")

    def test_two_zone_window_is_what_leaked(self):
        data = self.half_black_half_red()
        grid = zones.zone_colors(data, 96, 36, 8, 1)
        w = zones.channel_weights(self.POS, 8, 1, blend=2.0)
        left = zones.mix(grid, w[0])
        self.assertGreater(left[0], 20.0, "the old leak should still be visible")

    def test_window_keeps_its_meaning_across_grids(self):
        # Same blend, different splits: the share of weight landing more than
        # 1.5 zone widths away must stay comparable, which an absolute sigma
        # could not do.
        shares = []
        for cols in (4, 8, 16, 32):
            w = zones.channel_weights({0: (0.0, 0.0)}, cols, 1, blend=1.0)[0]
            centre = max(range(cols), key=w.__getitem__)
            far = sum(v for i, v in enumerate(w) if abs(i - centre) > 1)
            shares.append(far)
        self.assertLess(max(shares) - min(shares), 0.15, shares)

    def test_bigger_blend_reaches_further(self):
        near = zones.channel_weights({0: (0.0, 0.0)}, 16, 1, blend=0.5)[0]
        wide = zones.channel_weights({0: (0.0, 0.0)}, 16, 1, blend=3.0)[0]
        # A wider window is flatter at the peak and heavier at the edges.
        self.assertLess(max(wide), max(near))
        self.assertGreater(sum(wide[:4]), sum(near[:4]))

    def test_rejects_non_positive(self):
        with self.assertRaises(ValueError):
            zones.channel_weights(self.POS, 8, 1, blend=0.0)

    def test_single_row_grid_is_not_dominated_by_depth(self):
        # With rows=1 every zone shares one y, so a lamp's depth must not tilt
        # the window along x.
        w = zones.channel_weights({0: (0.0, -0.9)}, 8, 1, blend=1.0)[0]
        self.assertAlmostEqual(w[3], w[4], places=9)


class WeightProfile(unittest.TestCase):
    def test_length_matches_the_grid(self):
        self.assertEqual(len(zones.weight_profile([0.1] * 7)), 7)

    def test_peak_is_the_densest_shade(self):
        text = zones.weight_profile([0.0, 0.1, 1.0, 0.1])
        self.assertEqual(text[2], "█")
        self.assertEqual(text[0], " ")

    def test_flat_weights_render_flat(self):
        self.assertEqual(zones.weight_profile([0.25] * 4), "████")

    def test_all_zero_is_blank(self):
        self.assertEqual(zones.weight_profile([0.0, 0.0]), "  ")

    def test_empty_input(self):
        self.assertEqual(zones.weight_profile([]), "")

    def test_shading_is_monotonic_in_weight(self):
        shades = " ░▒▓█"
        text = zones.weight_profile([0.0, 0.25, 0.5, 0.75, 1.0], shades)
        self.assertEqual(list(text), list(shades))


class BlendMigration(unittest.TestCase):
    def test_legacy_absolute_sigma_is_converted(self):
        from huesync import screensync as ss
        # 0.5 across an 8-column grid was two zone widths.
        self.assertAlmostEqual(
            ss.blend_from_config({"sigma": 0.5, "zones": "8x1"}), 2.0, places=6
        )
        self.assertAlmostEqual(
            ss.blend_from_config({"sigma": 0.5, "zones": "4x1"}), 1.0, places=6
        )

    def test_explicit_blend_wins(self):
        from huesync import screensync as ss
        self.assertEqual(
            ss.blend_from_config({"blend": 1.3, "sigma": 0.9, "zones": "8x1"}), 1.3
        )

    def test_default_when_nothing_is_stored(self):
        from huesync import screensync as ss
        self.assertEqual(ss.blend_from_config({}), ss.Mapping.blend)


if __name__ == "__main__":
    unittest.main()
