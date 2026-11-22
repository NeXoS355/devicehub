"""The run loop must re-read Tuning every frame, not snapshot it at start.

That is what makes brightness adjustable while a stream is running, which
matters because the lights ignore ordinary CLIP v2 commands during a stream.
"""

import unittest

from huesync import screensync as ss


class FakeStream:
    """Stand-in for entertainment.Stream: records what would be sent."""

    def __init__(self, _bridge, _clientkey, _area):
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def send(self, colors, channel_ids=None):
        self.sent.append((list(colors), list(channel_ids or [])))


class FakeCapture:
    def __init__(self, w=8, h=4, value=100):
        self.w, self.h = w, h
        self.data = bytes([value, value, value] * w * h)

    def frame(self):
        return (self.w, self.h, self.data)


class FakeBridge:
    """Only the two reads screensync.run performs."""

    ip = "198.51.100.1"

    def __init__(self, positions):
        self._positions = positions

    def _get(self, path):
        if path == "entertainment_configuration":
            return [{
                "id": "area-id",
                "metadata": {"name": "Test"},
                "channels": [
                    {"channel_id": ch, "position": {"x": x, "y": y, "z": 0.0},
                     "members": []}
                    for ch, (x, y) in self._positions.items()
                ],
            }]
        return []


class Area:
    id = "area-id"
    name = "Test"
    channels = [0, 1]


def run_frames(tuning, n, mutate_after=None, mutation=None):
    """Run n frames, optionally mutating the tuning part-way through."""
    bridge = FakeBridge({0: (-0.7, 0.0), 1: (0.7, 0.0)})
    streams = []

    def factory(*args):
        s = FakeStream(*args)
        streams.append(s)
        return s

    state = {"i": 0}

    def stop():
        if mutate_after is not None and state["i"] == mutate_after:
            mutation(tuning)
        done = state["i"] >= n
        state["i"] += 1
        return done

    ss.run(
        bridge, "clientkey", Area(), FakeCapture(), tuning=tuning,
        mapping=ss.Mapping(cols=4, rows=1), fps=1000, stop=stop,
        stream_factory=factory,
    )
    return streams[0].sent


class LiveTuning(unittest.TestCase):
    def test_brightness_change_takes_effect_mid_run(self):
        tuning = ss.Tuning(smoothing=0.0, brightness=1.0)
        sent = run_frames(
            tuning, 10, mutate_after=5,
            mutation=lambda t: setattr(t, "brightness", 2.0),
        )
        self.assertGreaterEqual(len(sent), 8)
        before = sent[2][0][0][0]
        after = sent[-1][0][0][0]
        self.assertGreater(after, before)
        self.assertAlmostEqual(after / before, 2.0, delta=0.05)

    def test_gamma_change_takes_effect_mid_run(self):
        tuning = ss.Tuning(smoothing=0.0, gamma=1.0, saturation=1.0)
        sent = run_frames(
            tuning, 10, mutate_after=5, mutation=lambda t: setattr(t, "gamma", 2.2)
        )
        self.assertLess(sent[-1][0][0][0], sent[2][0][0][0])

    def test_unchanged_tuning_is_stable(self):
        tuning = ss.Tuning(smoothing=0.0)
        sent = run_frames(tuning, 8)
        self.assertEqual(len({frame[0][0] for frame in sent[2:]}), 1)

    def test_channel_ids_travel_with_the_colours(self):
        sent = run_frames(ss.Tuning(smoothing=0.0), 4)
        for colors, ids in sent:
            self.assertEqual(ids, [0, 1])
            self.assertEqual(len(colors), 2)

    def test_smoothing_change_takes_effect_mid_run(self):
        # From fully smoothed (frozen output) to none: the value must move.
        tuning = ss.Tuning(smoothing=0.95)
        sent = run_frames(
            tuning, 30, mutate_after=15,
            mutation=lambda t: setattr(t, "smoothing", 0.0),
        )
        self.assertGreater(sent[-1][0][0][0], sent[10][0][0][0])


if __name__ == "__main__":
    unittest.main()
