"""Audio analysis and colour mapping, without PipeWire or a bridge."""

import math
import unittest
from unittest import mock

from huesync import audiosync as aus

RATE = 22050


def tone(freq, amp=0.5, n=aus.SIZE, phase=0):
    return [amp * math.sin(2 * math.pi * freq * (i + phase) / RATE) for i in range(n)]


def silence(n=aus.SIZE):
    return [0.0] * n


class FFTTest(unittest.TestCase):
    def test_pure_python_matches_numpy(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        samples = [math.sin(i * 0.37) + 0.3 * math.cos(i * 1.9) for i in range(256)]
        window = aus.hann(256)
        fast = aus.power_spectrum(samples, window)
        with mock.patch.object(aus, "_np", None):
            slow = aus.power_spectrum(samples, window)
        self.assertEqual(len(fast), len(slow))
        for a, b in zip(fast, slow):
            self.assertAlmostEqual(a, b, delta=1e-6 * max(1.0, a))

    def test_tone_peaks_in_its_bin(self):
        spec = aus.power_spectrum(tone(1000), aus.hann(aus.SIZE))
        peak = max(range(len(spec)), key=spec.__getitem__)
        self.assertAlmostEqual(peak * RATE / aus.SIZE, 1000, delta=RATE / aus.SIZE)


class BandsTest(unittest.TestCase):
    def test_log_bands_are_adjacent_and_cover_range(self):
        bands = aus.log_bands(4)
        self.assertAlmostEqual(bands[0][0], aus.LOW_HZ)
        self.assertAlmostEqual(bands[-1][1], aus.HIGH_HZ)
        for (_, hi), (lo, _) in zip(bands, bands[1:]):
            self.assertAlmostEqual(hi, lo)

    def test_every_band_gets_a_bin(self):
        for start, stop in aus.band_bins(aus.log_bands(16), RATE, aus.SIZE):
            self.assertGreater(stop, start)
            self.assertGreaterEqual(start, 1)  # DC never counts


def pattern(freq, loud=0.5, frames=40, every=4):
    """A hit every `every` frames, 20 dB quieter in between -- music-like
    enough for the auto gain to have a mean and a spread to work with."""
    return [tone(freq, loud if i % every == 0 else loud * 0.1, phase=i * 900)
            for i in range(frames)]


class AnalyzerTest(unittest.TestCase):
    def run_frames(self, an, frames, t=None):
        t = t or aus.AudioTuning()
        return [an.step(f, 0.04, t) for f in frames]

    def test_band_follows_tone(self):
        an = aus.Analyzer(2, RATE)
        r = self.run_frames(an, pattern(80, frames=101))[-1]   # ends on a hit
        self.assertGreater(r.bands[0], 0.75)
        self.assertGreater(r.bass, 0.75)
        self.assertEqual(r.bands[1], 0.0)   # nothing but leakage up there
        an2 = aus.Analyzer(2, RATE)
        r2 = self.run_frames(an2, pattern(5000, frames=101))[-1]
        self.assertGreater(r2.bands[1], 0.75)
        self.assertEqual(r2.bands[0], 0.0)

    def test_steady_tone_sits_low_not_full(self):
        an = aus.Analyzer(1, RATE)
        r = self.run_frames(an, [tone(80, phase=i * 900) for i in range(100)])[-1]
        self.assertLess(r.bands[0], 0.5)

    def test_volume_does_not_matter_after_settling(self):
        loud = self.run_frames(aus.Analyzer(2, RATE), pattern(80, 0.8, 41))
        quiet = self.run_frames(aus.Analyzer(2, RATE), pattern(80, 0.02, 41))
        for a, b in zip(loud[-8:], quiet[-8:]):
            self.assertAlmostEqual(a.bass, b.bass, delta=0.05)

    def test_silence_fades_everything_and_holds_gain(self):
        an = aus.Analyzer(2, RATE)
        self.run_frames(an, pattern(80))
        mean = an.fixed_gains[0].mean
        r = self.run_frames(an, [silence()] * 50)[-1]
        self.assertTrue(r.silent)
        self.assertLess(max(r.bands), 0.01)
        self.assertLess(r.activity, 0.5)
        self.assertEqual(an.fixed_gains[0].mean, mean)

    def test_envelope_attacks_instantly_and_releases_slowly(self):
        an = aus.Analyzer(1, RATE)
        t = aus.AudioTuning(release=0.2)
        hit = self.run_frames(an, pattern(80, frames=101), t)[-1].bands[0]
        after = an.step(tone(80, 0.001), 0.04, t).bands[0]
        # one 40 ms frame at a 0.2 s release keeps exp(-0.2) of the level
        self.assertAlmostEqual(after / hit, math.exp(-0.2), delta=0.01)

    def test_kick_after_quiet_is_a_beat_and_not_twice(self):
        an = aus.Analyzer(2, RATE)
        frames = [tone(80, 0.02, phase=i * 900) for i in range(15)]
        readings = self.run_frames(an, frames)
        self.assertFalse(any(r.beat for r in readings))
        kick = an.step(tone(80, 0.9), 0.04, aus.AudioTuning())
        self.assertTrue(kick.beat)
        self.assertEqual(kick.flash, 1.0)
        again = an.step(tone(80, 0.9), 0.04, aus.AudioTuning())
        self.assertFalse(again.beat)  # within 0.25 s

    def test_regular_hits_are_beats(self):
        an = aus.Analyzer(2, RATE)
        readings = self.run_frames(an, pattern(80, frames=80, every=10))
        beats = [i for i, r in enumerate(readings) if r.beat]
        self.assertEqual(beats[-4:], [40, 50, 60, 70])


def reading(bands, bass=0.0, mid=0.0, beat=False, activity=1.0):
    return aus.Reading(bands=bands, bass=bass, mid=mid, treble=0.0, beat=beat,
                       flash=1.0 if beat else 0.0, silent=activity < 1.0,
                       activity=activity, rms_db=-20.0)


class GainTest(unittest.TestCase):
    def test_channel_order_left_to_right(self):
        pos = {0: (0.7, -0.6), 3: (-0.7, -0.6), 5: (0.0, 0.5)}
        self.assertEqual(aus.channel_order(pos), [3, 5, 0])

    def test_pulse_moves_all_lamps_together(self):
        t = aus.AudioTuning(mode="pulse", base=0.5, beat_flash=0.0, intensity=100.0)
        g = aus.gains(reading([0.0, 1.0], bass=0.5), [3, 1], t)
        self.assertAlmostEqual(g[3], 0.5)
        self.assertEqual(g[3], g[1])

    def test_spectrum_gives_each_lamp_its_band(self):
        t = aus.AudioTuning(mode="spectrum", base=0.5, beat_flash=0.0, bass_focus=0.0,
                             intensity=100.0)
        g = aus.gains(reading([0.0, 1.0]), [3, 1], t)
        self.assertAlmostEqual(g[3], 0.0)   # left lamp, quiet bass
        self.assertAlmostEqual(g[1], 1.0)

    def test_no_music_rests_on_base(self):
        t = aus.AudioTuning(base=0.4)
        g = aus.gains(reading([0.0], activity=0.0), [0], t)
        self.assertAlmostEqual(g[0], 0.4)

    def test_less_intensity_is_calmer_not_brighter(self):
        # The swing shrinks from both ends, around the base.
        quiet, loud = reading([0.0], bass=0.0), reading([1.0], bass=1.0)
        t = aus.AudioTuning(base=0.55, beat_flash=0.0, intensity=100.0)
        self.assertAlmostEqual(aus.gains(quiet, [0], t)[0], 0.10)
        self.assertAlmostEqual(aus.gains(loud, [0], t)[0], 1.00)
        t.intensity = 30.0
        self.assertAlmostEqual(aus.gains(quiet, [0], t)[0], 0.55 - 0.45 * 0.3)
        self.assertAlmostEqual(aus.gains(loud, [0], t)[0], 0.55 + 0.45 * 0.3)

    def test_swing_stays_inside_zero_and_one(self):
        for base in (0.1, 0.3, 0.55, 0.8, 0.9):
            lo, hi = aus.swing(aus.AudioTuning(base=base, intensity=100.0))
            self.assertGreaterEqual(lo, 0.0)
            self.assertLessEqual(hi, 1.0)
            self.assertAlmostEqual((lo + hi) / 2, base)

    def test_gain_never_exceeds_one(self):
        t = aus.AudioTuning(beat_flash=1.0, intensity=100.0)
        g = aus.gains(reading([1.0], bass=1.0, beat=True), [0], t)
        self.assertEqual(g[0], 1.0)


def flashes_per_second(levels, fps=25, threshold=0.10):
    """Worst one-second window, counting like WCAG 2.3.1: a flash is a pair of
    opposing changes of at least `threshold` between turning points."""
    turns = []          # (frame, level) at each confirmed turning point
    anchor_i, anchor = 0, levels[0]
    direction = 0
    for i, v in enumerate(levels[1:], 1):
        d = v - anchor
        if direction >= 0 and d <= -threshold:
            turns.append(i); anchor_i, anchor, direction = i, v, -1
        elif direction <= 0 and d >= threshold:
            turns.append(i); anchor_i, anchor, direction = i, v, 1
        elif (direction > 0 and v > anchor) or (direction < 0 and v < anchor):
            anchor_i, anchor = i, v
    worst = 0
    for i, start in enumerate(turns):
        n = sum(1 for f in turns[i:] if f - start < fps)
        worst = max(worst, n / 2)
    return worst


class PhotosensitivityTest(unittest.TestCase):
    """The gentle intensity must stay within three flashes per second for any
    input whatsoever, so feed it the worst: full-scale random hits."""

    def levels_for(self, intensity, frames=500):
        import random
        rng = random.Random(7)
        t = aus.AudioTuning(intensity=intensity, beat_flash=1.0,
                            release=0.03, sensitivity=3.0)
        self.tuning = t

        class Chaos:
            rate = RATE

            def samples(self, n):
                amp = rng.choice([0.9, 0.001])
                return tone(rng.choice([60, 90, 3000]), amp,
                            phase=rng.randrange(9999), n=n)

        mod = aus.MusicModulator(Chaos(), {0: (-0.5, 0), 1: (0.5, 0)}, t,
                                 clock=fake_clock(0.04))
        out = []
        for _ in range(frames):
            # Grey at the base: silence rests where the music swings around.
            grey = (int(t.base * 65535),) * 3
            colors = mod([grey] * 2, [0, 1])
            out.append(colors[0][0] / 65535)
        return out

    def test_default_is_flash_safe(self):
        self.assertEqual(aus.AudioTuning().intensity, aus.SAFE_INTENSITY)
        self.assertTrue(aus.flash_safe(aus.AudioTuning().intensity))

    def test_every_safe_setting_stays_under_three_flashes_per_second(self):
        for percent in range(0, int(aus.SAFE_INTENSITY) + 1, 5):
            with self.subTest(percent=percent):
                levels = self.levels_for(float(percent))
                self.assertLessEqual(flashes_per_second(levels), 3)

    def test_safe_limit_stays_within_its_swing(self):
        levels = self.levels_for(aus.SAFE_INTENSITY)
        lo, hi = aus.swing(self.tuning)
        self.assertGreaterEqual(min(levels), lo - 2 / 65535)
        self.assertLessEqual(max(levels), hi + 2 / 65535)
        self.assertLess(hi - lo, 0.3)

    def test_safe_limit_step_per_frame_is_bounded(self):
        levels = self.levels_for(aus.SAFE_INTENSITY)
        steps = [abs(b - a) for a, b in zip(levels, levels[1:])]
        self.assertLessEqual(max(steps), 0.6 * 0.04 + 1e-4)

    def test_full_intensity_really_is_unlimited(self):
        # Guards the test itself: the chaos input must be able to flash.
        self.assertGreater(flashes_per_second(self.levels_for(100.0)), 3)


class IntensityScaleTest(unittest.TestCase):
    def test_anchors_match_the_old_named_levels(self):
        for name, depth, flash, slew in (("gentle", 0.30, 0.0, 0.6),
                                         ("medium", 0.60, 0.15, 1.5)):
            lim = aus.intensity_limits(aus.parse_intensity(name))
            self.assertAlmostEqual(lim["depth"], depth)
            self.assertAlmostEqual(lim["flash"], flash)
            self.assertAlmostEqual(lim["slew"], slew)

    def test_limits_rise_monotonically(self):
        prev = None
        for p in range(0, 101):
            lim = aus.intensity_limits(p)
            if prev:
                for key in lim:
                    self.assertGreaterEqual(lim[key], prev[key] - 1e-12, (p, key))
            prev = lim

    def test_eighty_sits_between_medium_and_strong(self):
        mid, high = aus.intensity_limits(60), aus.intensity_limits(100)
        x = aus.intensity_limits(80)
        for key in x:
            self.assertGreater(x[key], mid[key])
            self.assertLess(x[key], high[key])

    def test_parse(self):
        self.assertEqual(aus.parse_intensity("strong"), 100.0)
        self.assertEqual(aus.parse_intensity("45%"), 45.0)
        self.assertEqual(aus.parse_intensity(" 80 "), 80.0)
        self.assertEqual(aus.parse_intensity(250), 100.0)
        self.assertEqual(aus.parse_intensity(-3), 0.0)
        with self.assertRaises(ValueError):
            aus.parse_intensity("loud")

    def test_safe_boundary(self):
        self.assertTrue(aus.flash_safe(30))
        self.assertFalse(aus.flash_safe(35))


class VocalTest(unittest.TestCase):
    """A centre-panned voice (L == R) over a wide, side-heavy guitar."""

    def mids(self, vocal_filter, voice=0.5, guitar=0.0, frames=120):
        an = aus.Analyzer(2, RATE)
        t = aus.AudioTuning(vocal_filter=vocal_filter)
        out = []
        for i in range(frames):
            amp = voice if i % 5 == 0 else voice / 10       # syllables
            v = tone(800, amp, phase=i * 900)
            g = tone(1300, guitar, phase=i * 900)
            left = [a + b for a, b in zip(v, g)]
            right = [a - b for a, b in zip(v, g)]
            mid = [(l + r) / 2 for l, r in zip(left, right)]
            side = [(l - r) / 2 for l, r in zip(left, right)]
            out.append(an.step(mid, 0.04, t, side=side).mid)
        return out[40:]

    def test_voice_drives_mids_without_filter(self):
        self.assertGreater(max(self.mids(0.0)), 0.8)

    def test_full_filter_removes_centred_voice(self):
        self.assertEqual(max(self.mids(1.0)), 0.0)

    def test_full_filter_keeps_side_instruments(self):
        self.assertGreater(max(self.mids(1.0, voice=0.0, guitar=0.3)), 0.2)

    def test_bass_below_cut_is_untouched(self):
        # Kick centred, so its side signal is zero; the filter must keep it.
        an = aus.Analyzer(2, RATE)
        t = aus.AudioTuning(vocal_filter=1.0)
        r = None
        for i in range(101):
            amp = 0.5 if i % 4 == 0 else 0.05
            r = an.step(tone(80, amp, phase=i * 900), 0.04, t,
                        side=silence())
        self.assertGreater(r.bass, 0.75)

    def test_mono_capture_still_works(self):
        an = aus.Analyzer(1, RATE)
        r = an.step(tone(80), 0.04, aus.AudioTuning(vocal_filter=1.0))
        self.assertFalse(r.silent)


class BassFocusTest(unittest.TestCase):
    def test_full_focus_ignores_mids_in_pulse(self):
        t = aus.AudioTuning(mode="pulse", base=0.5, beat_flash=0.0,
                            intensity=100.0, bass_focus=1.0)
        g = aus.gains(reading([0.0], bass=0.0, mid=1.0), [0], t)
        self.assertEqual(g[0], 0.0)

    def test_no_focus_lets_mids_count_fully(self):
        t = aus.AudioTuning(mode="pulse", base=0.5, beat_flash=0.0,
                            intensity=100.0, bass_focus=0.0)
        g = aus.gains(reading([0.0], bass=0.0, mid=1.0), [0], t)
        self.assertEqual(g[0], 1.0)

    def test_spectrum_focus_tones_down_upper_lamps(self):
        t = aus.AudioTuning(mode="spectrum", base=0.5, beat_flash=0.0,
                            intensity=100.0, bass_focus=1.0)
        g = aus.gains(reading([1.0, 1.0, 1.0]), [0, 1, 2], t)
        self.assertEqual(g[0], 1.0)
        self.assertGreater(g[1], g[2])
        self.assertAlmostEqual(g[2], 0.3)


class ScopeTest(unittest.TestCase):
    def shares(self, freq, **tuning):
        class Mono:
            rate = RATE

            def samples(self, n):
                return tone(freq, 0.5, n=n)

        mod = aus.MusicModulator(Mono(), {0: (0, 0)}, aus.AudioTuning(**tuning),
                                 clock=fake_clock(0.04))
        for _ in range(5):
            mod([(65535, 65535, 65535)], [0])
        return mod.scope.history[-1]

    def test_kick_drives(self):
        f = self.shares(80)
        self.assertGreater(f.drives, 0.95)
        self.assertGreater(f.peak, 0.45)

    def test_mids_count_less_by_bass_focus(self):
        f = self.shares(600, bass_focus=0.5)
        self.assertLess(f.drives, 0.05)
        self.assertAlmostEqual(f.weighs, 0.5, delta=0.05)
        self.assertLess(self.shares(600, bass_focus=1.0).weighs, 0.01)

    def test_treble_is_ignored_in_pulse_but_drives_in_spectrum(self):
        self.assertLess(self.shares(4000).drives + self.shares(4000).weighs, 0.05)
        self.assertGreater(self.shares(4000, mode="spectrum").drives, 0.95)

    def test_history_is_bounded(self):
        scope = aus.Scope(frames=3)
        for _ in range(10):
            scope.history.append(aus.ScopeFrame(0, 0, 0, 0, False, False))
        self.assertEqual(len(scope.history), 3)


class OneKnobTest(unittest.TestCase):
    def test_set_focus_moves_both_and_clamps(self):
        t = aus.AudioTuning()
        aus.set_focus(t, 0.8)
        self.assertEqual((t.vocal_filter, t.bass_focus), (0.8, 0.8))
        aus.set_focus(t, 1.7)
        self.assertEqual((t.vocal_filter, t.bass_focus), (1.0, 1.0))

    def test_cli_bass_focus_flag_sets_both_unless_vocal_given(self):
        import argparse
        from huesync import cli
        args = argparse.Namespace(bass_focus=70.0, vocal_filter=None)
        t = cli._music_tuning(args, {})
        self.assertEqual((t.vocal_filter, t.bass_focus), (0.7, 0.7))
        args = argparse.Namespace(bass_focus=70.0, vocal_filter=20.0)
        t = cli._music_tuning(args, {})
        self.assertEqual((t.vocal_filter, t.bass_focus), (0.2, 0.7))


class WarmTest(unittest.TestCase):
    def test_2700k_is_warm_white_not_a_colour(self):
        r, g, b = aus.warm_rgb(370)
        self.assertEqual(r, 1.0)
        self.assertTrue(0.55 < g < 0.75, g)
        self.assertTrue(0.25 < b < 0.5, b)

    def test_warmer_has_less_blue(self):
        self.assertLess(aus.warm_rgb(500)[2], aus.warm_rgb(250)[2])


class FakeStream:
    def __init__(self, *_a):
        self.sent = []
        FakeStream.last = self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def send(self, colors, channel_ids=None):
        self.sent.append((list(colors), list(channel_ids)))


class FakeBridge:
    def _get(self, path):
        if path != "entertainment_configuration":
            return []
        return [{"id": "a", "channels": [
            {"channel_id": 4, "position": {"x": 0.7, "y": 0}},
            {"channel_id": 1, "position": {"x": -0.7, "y": 0}},
        ]}]


class Area:
    id = "a"
    name = "Test"


class FakeAudio:
    rate = RATE

    def __init__(self, amp=0.5):
        self.i = 0
        self.amp = amp

    def samples(self, n):
        self.i += 1
        if not self.amp:
            return silence(n)
        return tone(80, self.amp if self.i % 4 == 0 else self.amp / 10,
                    phase=self.i * 900, n=n)


def stop_after(n):
    state = {"n": 0}

    def stop():
        state["n"] += 1
        return state["n"] > n
    return stop


def fake_clock(step=0.02):
    """Advances on every read; run() reads it twice per frame, so one frame
    is 40 ms like at 25 fps."""
    state = {"t": 0.0}

    def clock():
        state["t"] += step
        return state["t"]
    return clock


class RunTest(unittest.TestCase):
    def test_warm_white_pulses_but_keeps_its_colour(self):
        t = aus.AudioTuning(base=0.5, warmth=370,
                            intensity=100.0)
        aus.run(FakeBridge(), "00", Area(), FakeAudio(), tuning=t,
                stop=stop_after(60), stream_factory=FakeStream,
                sleep=lambda _s: None, clock=fake_clock())
        sent = FakeStream.last.sent
        self.assertEqual({tuple(ids) for _c, ids in sent}, {(1, 4)})
        warm = aus.warm_rgb(370)
        levels = []
        for colors, _ in sent[30:]:
            r, g, b = colors[0]
            self.assertGreater(r, 0)
            # same hue as the warm white, only scaled
            self.assertAlmostEqual(g / r, warm[1], delta=0.01)
            self.assertAlmostEqual(b / r, warm[2], delta=0.01)
            levels.append(r)
        self.assertGreater(max(levels), 60000)
        self.assertLess(min(levels), 40000)

    def test_silence_gives_steady_warm_white(self):
        t = aus.AudioTuning(base=0.8)
        aus.run(FakeBridge(), "00", Area(), FakeAudio(amp=0), tuning=t,
                stop=stop_after(10), stream_factory=FakeStream,
                sleep=lambda _s: None, clock=fake_clock())
        colors, _ = FakeStream.last.sent[-1]
        self.assertEqual(colors[0][0], int(0.8 * 65535))

    def run_screen(self, rgb, audio, tuning, frames=60):
        from huesync import screensync as ss

        class Capture:
            def frame(self):
                return (8, 1, bytes(list(rgb) * 8))

        mod = aus.MusicModulator(audio, {1: (-0.7, 0), 4: (0.7, 0)}, tuning,
                                 clock=fake_clock(0.04))
        ss.run(FakeBridge(), "00", Area(), Capture(),
               tuning=ss.Tuning(smoothing=0.0, saturation=1.0),
               mapping=ss.Mapping(cols=8, rows=1), stop=stop_after(frames),
               stream_factory=FakeStream, modulate=mod, fps=1000)
        return [colors[0] for colors, _ids in FakeStream.last.sent]

    def test_screen_sets_hue_music_sets_brightness(self):
        sent = self.run_screen((200, 40, 10), FakeAudio(),
                               aus.AudioTuning(base=0.5, intensity=100.0))
        reds = []
        for r, g, b in sent[40:]:
            self.assertAlmostEqual(g / r, 40 / 200, delta=0.01)
            reds.append(r)
        # Lifted past the screen's own level: the music owns brightness.
        self.assertGreater(max(reds), 0.95 * 65535)
        self.assertLess(min(reds), 0.7 * 65535)

    def test_dark_screen_still_pulses_hard(self):
        # A dim blue used to stay a dim blue whatever the music did.
        sent = self.run_screen((10, 20, 60), FakeAudio(),
                               aus.AudioTuning(base=0.5, intensity=100.0))
        blues = [b for _r, _g, b in sent[40:]]
        self.assertGreater(max(blues), 0.9 * 65535)
        self.assertLess(min(blues), 0.5 * max(blues))
        r, g, b = sent[-1]
        self.assertAlmostEqual(r / b, 10 / 60, delta=0.02)

    def test_black_screen_turns_warm(self):
        sent = self.run_screen((0, 0, 0), FakeAudio(),
                               aus.AudioTuning(intensity=100.0, warmth=370))
        r, g, b = max(sent[40:])
        self.assertGreater(r, 0)
        self.assertGreater(r, g)
        self.assertGreater(g, b)

    def test_silence_leaves_screen_colours(self):
        sent = self.run_screen((200, 40, 10), FakeAudio(amp=0),
                               aus.AudioTuning(intensity=100.0))
        full = (int(200 / 255 * 65535), int(40 / 255 * 65535),
                int(10 / 255 * 65535))
        for c in sent:
            for got, want in zip(c, full):
                self.assertAlmostEqual(got, want, delta=2)

    def test_music_starting_fades_in(self):
        # Gentle: even the jump from the screen's dim level to the music's
        # bright one stays within the slew limit.
        sent = self.run_screen((10, 20, 60), FakeAudio(),
                               aus.AudioTuning(base=0.5, intensity=30.0),
                               frames=80)
        blues = [b / 65535 for _r, _g, b in sent]
        steps = [abs(b - a) for a, b in zip(blues, blues[1:])]
        self.assertLessEqual(max(steps), 0.6 * 0.04 + 1e-3)
        self.assertGreater(blues[-1], blues[0] + 0.1)

if __name__ == "__main__":
    unittest.main()
