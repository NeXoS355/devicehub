"""Tests for mapping stream colours onto terminal colours."""

import unittest

from huesync import palette
from huesync import tui


def rgb16(r, g, b):
    return (r * 257, g * 257, b * 257)


class Cube(unittest.TestCase):
    def test_pure_colours_land_on_the_cube_corners(self):
        self.assertEqual(palette.to256(*rgb16(255, 0, 0)), 16 + 36 * 5)
        self.assertEqual(palette.to256(*rgb16(0, 255, 0)), 16 + 6 * 5)
        self.assertEqual(palette.to256(*rgb16(0, 0, 255)), 16 + 5)

    def test_black_and_white(self):
        self.assertEqual(palette.to256(*rgb16(0, 0, 0)), 16)
        self.assertEqual(palette.to256(*rgb16(255, 255, 255)), 16 + 36 * 5 + 6 * 5 + 5)

    def test_every_index_is_in_range(self):
        for value in range(0, 256, 7):
            for shift in (0, 40, 120):
                index = palette.to256(*rgb16(value, (value + shift) % 256, shift))
                self.assertGreaterEqual(index, 16)
                self.assertLessEqual(index, 255)

    def test_clamps_out_of_range_input(self):
        self.assertEqual(palette.to256(-5000, 70000, 0), palette.to256(0, 65535, 0))


class GreyRamp(unittest.TestCase):
    def test_neutral_colours_use_the_grey_ramp(self):
        # The ramp has 24 steps against the cube's 6, which matters because
        # desktop content averages close to grey.
        for level in (40, 90, 128, 170, 210):
            index = palette.to256(*rgb16(level, level, level))
            self.assertGreaterEqual(index, 232, f"level {level} missed the ramp")
            self.assertLessEqual(index, 255)

    def test_ramp_is_monotonic(self):
        indices = [palette.to256(*rgb16(v, v, v)) for v in range(20, 240, 10)]
        self.assertEqual(indices, sorted(indices))

    def test_tinted_colours_do_not_use_the_ramp(self):
        index = palette.to256(*rgb16(200, 60, 60))
        self.assertLess(index, 232)


class Basic(unittest.TestCase):
    def test_eight_colour_fallback(self):
        self.assertEqual(palette.to8(*rgb16(250, 0, 0)), 1)
        self.assertEqual(palette.to8(*rgb16(0, 250, 0)), 2)
        self.assertEqual(palette.to8(*rgb16(0, 0, 250)), 4)
        self.assertEqual(palette.to8(*rgb16(0, 0, 0)), 0)

    def test_swatch_picks_a_depth_by_colour_count(self):
        self.assertGreaterEqual(palette.swatch(*rgb16(120, 120, 120), 256), 16)
        self.assertLessEqual(palette.swatch(*rgb16(120, 120, 120), 8), 7)


class Luminance(unittest.TestCase):
    def test_known_points(self):
        self.assertAlmostEqual(palette.luminance(*rgb16(0, 0, 0)), 0.0, places=3)
        self.assertAlmostEqual(palette.luminance(*rgb16(255, 255, 255)), 1.0, places=3)

    def test_green_weighs_most(self):
        self.assertGreater(palette.luminance(*rgb16(0, 255, 0)),
                           palette.luminance(*rgb16(255, 0, 0)))
        self.assertGreater(palette.luminance(*rgb16(255, 0, 0)),
                           palette.luminance(*rgb16(0, 0, 255)))


class Rows(unittest.TestCase):
    """The control column is the whole interface, so its row model matters."""

    def setUp(self):
        self.app = tui.App.__new__(tui.App)  # no curses, no bridge

    def test_header_detection(self):
        self.assertTrue(tui.Row("head:lights", "lights").is_header)
        self.assertFalse(tui.Row("exposure", "Exposure").is_header)

    def test_first_selectable_skips_headers(self):
        rows = [tui.Row("head:a", "a"), tui.Row("x", "x")]
        self.assertEqual(tui.App.first_selectable(rows), 1)

    def test_move_skips_headers_and_wraps(self):
        app = self.app
        app.lock = __import__("threading").Lock()
        app.rows = [tui.Row("head:a", "a"), tui.Row("one", "one"),
                    tui.Row("head:b", "b"), tui.Row("two", "two")]
        app.cursor = 1
        app.move(+1)
        self.assertEqual(app.cursor, 3)      # jumped over the header
        app.move(+1)
        self.assertEqual(app.cursor, 1)      # wrapped, still not a header
        app.move(-1)
        self.assertEqual(app.cursor, 3)

    def test_labels_leave_room_for_the_value_column(self):
        # Every label has to fit before VALUE_COL or the two collide on screen.
        app = tui.App.__new__(tui.App)
        app.lock = __import__("threading").Lock()
        app.rows = []
        app.lights = []
        app.cursor = 0
        app.tuning = tui.ss.Tuning()
        app.mapping = tui.ss.Mapping()
        app.area_name = "Monitor"
        app.fps = 25
        app.on_exit, app.exit_mirek, app.exit_brightness = "warm", 370, 50.0
        app.layout_version = 0
        app.sync_thread = None
        app.build_rows()
        for row in app.rows:
            if row.is_header:
                continue
            printed = 1 + len(f"{tui.STRIPE}> {row.label}")
            self.assertLess(printed, tui.VALUE_COL,
                            f"{row.label!r} reaches into the value column")

    def test_every_setting_row_is_adjustable_or_activatable(self):
        app = tui.App.__new__(tui.App)
        app.lock = __import__("threading").Lock()
        app.rows, app.lights, app.cursor = [], [], 0
        app.tuning, app.mapping = tui.ss.Tuning(), tui.ss.Mapping()
        app.area_name, app.fps = "Monitor", 25
        app.on_exit, app.exit_mirek, app.exit_brightness = "warm", 370, 50.0
        app.layout_version = 0
        app.sync_thread = None
        app.build_rows()
        for row in app.rows:
            if row.is_header:
                continue
            self.assertTrue(
                row.adjust is not None or row.activate is not None,
                f"{row.key} cannot be changed from the UI",
            )
            self.assertTrue(row.hint, f"{row.key} has no explanation")


class Cpu(unittest.TestCase):
    """CPU share, measured against injected clocks rather than real load."""

    def meter(self, interval=1.0, cores=16, tau=0.0):
        from huesync import metrics
        self.wall = [0.0]
        self.cpu = [0.0]
        return metrics.CpuMeter(interval=interval, cores=cores, tau=tau,
                                clock=lambda: self.wall[0],
                                cpu=lambda: self.cpu[0])

    def test_no_reading_before_the_first_window(self):
        m = self.meter()
        self.assertIsNone(m.sample())
        self.assertEqual(m.format(), "cpu --")

    def test_half_a_core(self):
        m = self.meter()
        self.wall[0], self.cpu[0] = 2.0, 1.0
        self.assertAlmostEqual(m.sample(), 50.0, places=6)

    def test_both_denominators_are_reported(self):
        # The exact case that looked like a contradiction: 0.4 of a core on a
        # 16-core box is 2.5 % of the machine, which is what KDE shows.
        m = self.meter(cores=16)
        self.wall[0], self.cpu[0] = 1.0, 0.4
        m.sample()
        self.assertAlmostEqual(m.percent, 40.0, places=6)
        self.assertAlmostEqual(m.machine_percent, 2.5, places=6)
        self.assertAlmostEqual(m.cores_used, 0.4, places=6)
        self.assertEqual(m.format(), "cpu 2.5%  ·  0.40 core")

    def test_single_core_machine_agrees_with_itself(self):
        m = self.meter(cores=1)
        self.wall[0], self.cpu[0] = 1.0, 0.3
        m.sample()
        self.assertAlmostEqual(m.percent, m.machine_percent, places=6)

    def test_core_count_is_never_zero(self):
        from huesync import metrics
        self.assertGreaterEqual(metrics.CpuMeter(cores=0).cores, 1)
        self.assertGreaterEqual(metrics.CpuMeter(cores=None).cores, 1)

    def test_can_exceed_one_hundred_on_several_threads(self):
        m = self.meter()
        self.wall[0], self.cpu[0] = 1.0, 2.4
        self.assertAlmostEqual(m.sample(), 240.0, places=6)

    def test_holds_the_previous_value_between_windows(self):
        m = self.meter(interval=1.0)
        self.wall[0], self.cpu[0] = 1.0, 0.25
        self.assertAlmostEqual(m.sample(), 25.0, places=6)
        self.wall[0], self.cpu[0] = 1.5, 10.0   # inside the window
        self.assertAlmostEqual(m.sample(), 25.0, places=6)

    def test_idle_process_reads_zero_not_negative(self):
        m = self.meter()
        self.wall[0] = 5.0
        self.assertEqual(m.sample(), 0.0)

    def test_smoothing_damps_a_spike(self):
        m = self.meter(interval=1.0, tau=3.0)
        self.wall[0], self.cpu[0] = 1.0, 0.1       # steady 10% of a core
        m.sample()
        steady = m.percent
        self.wall[0], self.cpu[0] = 2.0, 1.1       # one-second spike to 100%
        m.sample()
        self.assertEqual(m.raw_percent, 100.0)
        self.assertLess(m.percent, 50.0, "spike was not damped")
        self.assertGreater(m.percent, steady, "spike was ignored entirely")

    def test_smoothing_converges_on_a_steady_load(self):
        m = self.meter(interval=1.0, tau=3.0)
        for step in range(1, 40):
            self.wall[0], self.cpu[0] = float(step), 0.25 * step
            m.sample()
        self.assertAlmostEqual(m.percent, 25.0, delta=0.5)

    def test_tau_zero_is_unsmoothed(self):
        m = self.meter(interval=1.0, tau=0.0)
        self.wall[0], self.cpu[0] = 1.0, 0.4
        m.sample()
        self.assertAlmostEqual(m.percent, 40.0, places=6)
        self.assertEqual(m.percent, m.raw_percent)

    def test_real_source_is_monotonic(self):
        from huesync import metrics
        first = metrics.process_cpu_seconds()
        for _ in range(200000):
            pass
        self.assertGreaterEqual(metrics.process_cpu_seconds(), first)


class FrameRateCeiling(unittest.TestCase):
    """25 Hz per area is the bridge's limit, so the UI must not offer more."""

    def app(self, stored_fps):
        import threading
        from unittest import mock
        with mock.patch("huesync.config.load",
                        return_value={"screensync": {"fps": stored_fps}}):
            app = tui.App.__new__(tui.App)
            app.lock = threading.Lock()
            app.rows, app.lights, app.cursor = [], [], 0
            app.status = ""
            app.tuning, app.mapping = tui.ss.Tuning(), tui.ss.Mapping()
            app.area_name = "Monitor"
            app.on_exit, app.exit_mirek, app.exit_brightness = "warm", 370, 50.0
            app.layout_version = 0
            app.sync_thread = None
            app.fps, _ = tui.ss.clamp_fps(int(stored_fps))
        return app

    def test_stored_value_above_the_ceiling_is_clamped_on_load(self):
        self.assertEqual(self.app(60).fps, tui.ss.MAX_FPS)

    def test_stepping_up_stops_at_the_ceiling(self):
        app = self.app(25)
        app.step_fps(+1)
        self.assertEqual(app.fps, tui.ss.MAX_FPS)
        self.assertIn("ceiling", app.status)

    def test_stepping_down_still_works(self):
        app = self.app(25)
        app.step_fps(-1)
        self.assertEqual(app.fps, 20)

    def test_cannot_go_below_the_floor(self):
        app = self.app(5)
        app.step_fps(-1)
        self.assertEqual(app.fps, tui.ss.MIN_FPS)

    def test_clamp_reports_what_it_changed(self):
        fps, note = tui.ss.clamp_fps(60)
        self.assertEqual(fps, 25)
        self.assertIn("25", note)
        self.assertEqual(tui.ss.clamp_fps(25), (25, ""))


if __name__ == "__main__":
    unittest.main()


class LightGraphTest(unittest.TestCase):
    def test_scale_is_zoomed_padded_and_at_least_ten_points(self):
        lo, hi = tui.App.light_scale(0.40, 0.65)
        self.assertLessEqual(lo, 0.40)
        self.assertGreaterEqual(hi, 0.65)
        self.assertLess(hi - lo, 0.45)
        lo, hi = tui.App.light_scale(0.55, 0.55)
        self.assertAlmostEqual(hi - lo, 0.10)
        lo, hi = tui.App.light_scale(0.97, 1.0)
        self.assertEqual(hi, 1.0)
        self.assertGreaterEqual(hi - lo, 0.1 - 1e-9)

    def test_ticks_are_round_and_spaced(self):
        ticks = tui.App.light_ticks(0.35, 0.70, 29)
        values = sorted(round(v * 100) for v in ticks.values())
        self.assertEqual(values, list(range(35, 71, 5)))
        rows = sorted(ticks)
        self.assertTrue(all(b - a >= 2 for a, b in zip(rows, rows[1:])))
        few = tui.App.light_ticks(0.0, 1.0, 6)
        self.assertLessEqual(len(few), 3)

