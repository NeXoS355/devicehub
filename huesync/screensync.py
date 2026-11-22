"""Drive an entertainment area from the screen contents.

The screen is projected flat onto the room (see huesync/zones.py): horizontal
screen position maps to room x, vertical screen position to room y (depth).
Each light therefore reads the part of the picture that lies "above" it in that
projection, so the top-left of the screen lights up the back-left of the room.

Colours are gamma-corrected, saturation-boosted and time-smoothed before they go
out, or the result looks washed out and twitchy.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import zones
from .bridge import Bridge
from .capture import ScreenCapture
from .entertainment import Area, Stream, channel_names, channel_positions


@dataclass
class Tuning:
    """Colour knobs. Read once per frame, so mutating a live instance from
    another thread changes the output immediately -- that is how interactive
    brightness control works while a stream is running."""

    # Pass the sRGB zone mean straight through. An earlier default of 2.2 was
    # based on the assumption that the bridge wants linear light; measured
    # against real lamps it put a normal desktop at 0.5-0.8% of full scale,
    # i.e. visually off, where 1.0 lands at 9-11%. Raise it above 1.0 only to
    # deepen contrast and darken mid-tones on purpose.
    gamma: float = 1.0
    saturation: float = 1.35  # screens look duller than lamps should
    brightness: float = 1.0
    smoothing: float = 0.6    # 0 = instant and jumpy, 0.9 = very slow
    black_floor: int = 2      # below this (0..255) treat a zone as black


@dataclass
class Mapping:
    cols: int = 4             # zones across the screen
    rows: int = 4             # zones down the screen
    blend: float = 1.0        # window width in zone widths, per axis
    mode: str = "weighted"    # "weighted" or "nearest"
    flip_y: bool = False      # True: top of screen drives the front of the room
    spread: float = 1.0       # scales the sampled points apart (>1) or together

    @property
    def zone_count(self) -> int:
        return self.cols * self.rows


# The bridge streams 25 updates per second per entertainment area, so anything
# above that is coalesced on the way to the lamps: measured locally the pipeline
# happily runs at 60 fps, but the extra frames buy nothing and cost CPU and
# Zigbee airtime, which is shared across the lamps in the area.
MAX_FPS = 25
MIN_FPS = 5


def clamp_fps(value: int) -> tuple[int, str]:
    """Return a usable frame rate and a note when the request was changed."""
    fps = max(MIN_FPS, min(MAX_FPS, int(value)))
    if fps == int(value):
        return fps, ""
    if int(value) > MAX_FPS:
        return fps, (f"{int(value)} fps requested; the bridge streams at most "
                     f"{MAX_FPS} per area, so using {fps}")
    return fps, f"{int(value)} fps is below the useful minimum, using {fps}"


def blend_from_config(opts: dict) -> float:
    """Read the blend, converting a legacy absolute `sigma` if that is what is
    stored. The old value was a distance in room units; dividing by the zone
    width of the grid it was saved with recovers the same window."""
    if "blend" in opts:
        return float(opts["blend"])
    if "sigma" in opts:
        cols, _rows = parse_zones(str(opts.get("zones", "8x1")))
        return max(0.1, float(opts["sigma"]) / (2.0 / max(1, cols)))
    return Mapping.blend


def parse_zones(text: str) -> tuple[int, int]:
    """Parse "4x4" into (cols, rows)."""
    parts = text.lower().replace("*", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"expected COLSxROWS, got {text!r}")
    cols, rows = (int(p) for p in parts)
    if cols < 1 or rows < 1:
        raise ValueError("zone counts must be >= 1")
    return cols, rows


def _mapping_key(m: "Mapping") -> tuple:
    return (m.cols, m.rows, m.blend, m.mode, m.flip_y, m.spread)


def _shape(rgb: tuple[float, float, float], t: Tuning) -> tuple[int, int, int]:
    """sRGB zone mean -> 16-bit RGB for the stream.

    brightness is an exposure applied BEFORE gamma, not a gain on the result,
    so the output scales by roughly brightness**gamma. Multiplying after gamma
    barely registered while gamma was 2.2: it scaled an already crushed value,
    turning 148/65535 into 222/65535 -- both visually off.
    """
    r, g, b = (c / 255.0 for c in rgb)
    if max(r, g, b) * 255 < t.black_floor:
        return 0, 0, 0
    # Saturation boost around the luma, so greys stay grey.
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    r, g, b = (max(0.0, min(1.0, luma + (c - luma) * t.saturation)) for c in (r, g, b))
    out = []
    for c in (r, g, b):
        v = max(0.0, min(1.0, c * t.brightness)) ** t.gamma
        out.append(int(max(0.0, min(1.0, v)) * 65535))
    return out[0], out[1], out[2]


def describe(bridge: Bridge, area: Area, mapping: Mapping) -> str:
    """Human-readable picture of which light reads which part of the screen."""
    positions = channel_positions(bridge, area.id)
    names = channel_names(bridge, area.id)
    weights = zones.channel_weights(
        positions, mapping.cols, mapping.rows,
        blend=mapping.blend, mode=mapping.mode, flip_y=mapping.flip_y,
        spread=mapping.spread,
    )
    text = zones.ascii_map(
        zones.sample_centers(positions, mapping.spread), weights,
        mapping.cols, mapping.rows, names,
    )
    # The dominance map alone hides the window: with two lamps the left/right
    # split never changes, however wide each lamp actually reads.
    text += f"\nwindow per channel ({mapping.blend:.2f} zones):"
    for channel in sorted(weights):
        label = names.get(channel, f"channel {channel}")
        for row in range(mapping.rows):
            start = row * mapping.cols
            profile = zones.weight_profile(
                weights[channel][start : start + mapping.cols]
            )
            prefix = f"  {label:<20}" if row == 0 else " " * 22
            text += f"\n{prefix}|{profile}|"
    notes = zones.mapping_warnings(
        positions, mapping.cols, mapping.rows, blend=mapping.blend
    )
    for note in notes:
        text += f"\nwarning: {note}"
    return text


def run(
    bridge: Bridge,
    clientkey: str,
    area: Area,
    capture: ScreenCapture,
    tuning: Tuning | None = None,
    mapping: Mapping | None = None,
    fps: int = 25,
    stop=None,
    on_tick=None,
    on_frame=None,
    stream_factory=Stream,
    modulate=None,
) -> None:
    """Stream until `stop()` returns True (or forever if stop is None).

    `tuning` and `mapping` are both re-read every frame, so callers may mutate
    them while this runs. `on_tick(colors)` gets what was sent;
    `on_frame(grid, colors, channels, mapping)` additionally gets the zone
    colours behind it, which is what the UI paints. `modulate(colors,
    channels)` may rescale the finished colours just before they are sent --
    that is how music drives the brightness (audiosync.MusicModulator).
    `stream_factory` exists so tests can run the loop without a bridge.
    """
    t = tuning or Tuning()
    m = mapping or Mapping()

    positions = channel_positions(bridge, area.id)
    if not positions:
        raise RuntimeError(f"area {area.name} has no channels")
    channels = sorted(positions)

    def weights_for(mapping: Mapping) -> dict[int, list[float]]:
        return zones.channel_weights(
            positions, mapping.cols, mapping.rows,
            blend=mapping.blend, mode=mapping.mode, flip_y=mapping.flip_y,
            spread=mapping.spread,
        )

    # Mapping is re-read every frame like Tuning, but weights only get rebuilt
    # when one of its fields actually changed -- rebuilding 32 Gaussian windows
    # per frame would be pure waste.
    shape = _mapping_key(m)
    weights = weights_for(m)
    smoothed: dict[int, tuple[float, float, float]] = {
        ch: (0.0, 0.0, 0.0) for ch in channels
    }
    period = 1.0 / max(1, fps)

    with stream_factory(bridge, clientkey, area) as stream:
        while stop is None or not stop():
            started = time.monotonic()
            frame = capture.frame()
            if frame is not None:
                current = _mapping_key(m)
                if current != shape:
                    shape = current
                    weights = weights_for(m)
                w, h, data = frame
                grid = zones.zone_colors(data, w, h, m.cols, m.rows)
                colors = []
                for ch in channels:
                    raw = zones.mix(grid, weights[ch])
                    prev = smoothed[ch]
                    cur = tuple(
                        prev[i] * t.smoothing + raw[i] * (1.0 - t.smoothing)
                        for i in range(3)
                    )
                    smoothed[ch] = cur
                    colors.append(_shape(cur, t))
                if modulate is not None:
                    colors = modulate(colors, channels)
                stream.send(colors, channel_ids=channels)
                if on_tick:
                    on_tick(colors)
                if on_frame:
                    on_frame(grid, colors, channels, m)
            slack = period - (time.monotonic() - started)
            if slack > 0:
                time.sleep(slack)
