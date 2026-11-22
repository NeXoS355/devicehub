"""Let the music that is playing drive the lamps' brightness.

Pipeline per frame (25 fps):

1. **Window** -- the newest 1024 samples (46 ms at 22 kHz), Hann-weighted.
2. **Spectrum** -- one real FFT (numpy when installed, a small radix-2 FFT
   otherwise), summed into frequency bands.
3. **Auto gain** -- each band is measured in dB against its own mean and
   spread over the last ~2 s, so a quiet song still fills the lamps' range
   after a moment, and the system volume does not matter.
4. **Envelope** -- instant attack, exponential release, so a kick drum lights
   up immediately and fades instead of flickering.
5. **Beats** -- bass energy compared with its own average over the last second;
   a jump well above it is a beat and fires a short flash.
6. **Brightness** -- the music only scales brightness; the colour comes from
   screen sync, or is a neutral warm white when no screen is synced. Either
   all lamps pulse together on the bass ("pulse"), or each lamp follows its
   own frequency band, ordered left to right by room position ("spectrum").
"""

from __future__ import annotations

import cmath
import dataclasses
import math
import time
from collections import deque
from dataclasses import dataclass

from .entertainment import Area, Stream, channel_positions

try:  # optional speed-up, same as for the zone maths
    import numpy as _np
except ImportError:  # pragma: no cover - depends on the environment
    _np = None

MODES = ("pulse", "spectrum")

# Photosensitivity. WCAG 2.3.1 treats a pair of opposing luminance changes of
# 10 % or more as a flash and allows at most three per second. Limiting how
# fast the music may change a lamp's level makes that a property of the maths,
# not of the song: at 0.6 per second a 10 % step takes at least 1/6 s, so an
# up-and-down pair takes 1/3 s -- three per second at the very most.
#
# Intensity is a percentage. Between these anchors depth and flash are
# interpolated linearly, slew geometrically (it spans two decades):
#
#   percent: (depth, flash, slew)
#   depth  -- how much of the room around `base` the swing may use: at 1 the
#             lamps go from (nearly) off to full, at 0.3 they stay within
#             30 % of that
#   flash  -- ceiling on the beat flash
#   slew   -- largest change of level per second; 25/s is a full swing in
#             one 40 ms frame, i.e. no limit at all
INTENSITY_ANCHORS = (
    (0.0,   (0.10, 0.00, 0.3)),
    (30.0,  (0.30, 0.00, 0.6)),    # last flash-safe point (slew 0.6 / s)
    (60.0,  (0.60, 0.15, 1.5)),
    (100.0, (1.00, 1.00, 25.0)),
)
SAFE_INTENSITY = 30.0       # at or below this, <= 3 flashes / s guaranteed
DEFAULT_INTENSITY = SAFE_INTENSITY
INTENSITY_NAMES = {"gentle": 30.0, "medium": 60.0, "strong": 100.0}


def parse_intensity(value) -> float:
    """Percent 0..100 from a number, "80", "80%" or a legacy name."""
    if isinstance(value, str):
        text = value.strip().lower().rstrip("%").strip()
        if text in INTENSITY_NAMES:
            return INTENSITY_NAMES[text]
        value = float(text)
    return max(0.0, min(100.0, float(value)))


def intensity_limits(percent: float) -> dict[str, float]:
    p = max(0.0, min(100.0, float(percent)))
    for (p0, (d0, f0, s0)), (p1, (d1, f1, s1)) in zip(
            INTENSITY_ANCHORS, INTENSITY_ANCHORS[1:]):
        if p <= p1:
            k = (p - p0) / (p1 - p0)
            return {"depth": d0 + k * (d1 - d0), "flash": f0 + k * (f1 - f0),
                    "slew": s0 * (s1 / s0) ** k}
    _p, (d, f, s) = INTENSITY_ANCHORS[-1]
    return {"depth": d, "flash": f, "slew": s}


def flash_safe(percent: float) -> bool:
    return parse_intensity(percent) <= SAFE_INTENSITY
SIZE = 1024                 # FFT window in samples
LOW_HZ, HIGH_HZ = 40.0, 10000.0
# Bass is the kick drum and bass line only. 250 Hz used to be the edge, which
# let male vocals (fundamentals 100-250 Hz) drive the pulse.
BASS = (40.0, 150.0)
MID = (150.0, 2000.0)
VOCAL_CUT_HZ = 150.0        # the vocal filter leaves everything below alone
TREBLE = (2000.0, 10000.0)
SILENCE_DBFS = -60.0        # below this RMS the music counts as stopped
PRESENCE_DB = 45.0          # a band this far below the loudest one is "absent"
ABSENT_DB = -90.0           # band power (dB, full-scale sine ~ +48) that is nothing


@dataclass
class AudioTuning:
    """Knobs read once per frame, so a live instance can be changed while the
    stream runs -- same contract as screensync.Tuning."""

    mode: str = "pulse"
    # Percent. Safe by default: up to SAFE_INTENSITY the music cannot produce
    # more than three flashes a second (see INTENSITY_ANCHORS); above, it can.
    intensity: float = DEFAULT_INTENSITY
    # 0..1. The middle the brightness swings around: quiet moments dip
    # below it, hits rise above it, silence rests on it. The intensity sets
    # how far it swings, so less intensity means calmer, not brighter.
    base: float = 0.55
    sensitivity: float = 1.0  # higher = lamps reach full on smaller hits
    release: float = 0.15     # seconds for a lamp to fall back to ~37 %
    beat_flash: float = 0.3   # extra level on a detected beat, 0 = off
    # 0..1. Above VOCAL_CUT_HZ, replace the stereo mix by its side signal
    # (L-R), which cancels whatever is panned dead centre -- the lead vocal on
    # nearly every record. Interpolated in dB, so 0.5 is really halfway.
    vocal_filter: float = 0.5
    # 0..1. How much the kick outweighs everything else: pulse mode lets the
    # mids count (1 - bass_focus), spectrum mode tones the upper lamps down.
    bass_focus: float = 0.5
    # Only used when no screen supplies the colour:
    warmth: int = 370         # mirek of the neutral white, 370 is about 2700 K


# -- spectrum --------------------------------------------------------------- #

def _fft(values: list[complex]) -> list[complex]:
    """Iterative radix-2 FFT; len(values) must be a power of two."""
    n = len(values)
    a = list(values)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    length = 2
    while length <= n:
        step = cmath.exp(-2j * math.pi / length)
        half = length // 2
        for start in range(0, n, length):
            w = 1.0 + 0j
            for k in range(start, start + half):
                u, v = a[k], a[k + half] * w
                a[k], a[k + half] = u + v, u - v
                w *= step
        length <<= 1
    return a


def power_spectrum(samples: list[float], window: list[float]) -> list[float]:
    """|X|^2 for bins 0 .. n/2 of the windowed samples."""
    n = len(samples)
    if _np is not None:
        spec = _np.fft.rfft(_np.asarray(samples) * _np.asarray(window))
        return (spec.real ** 2 + spec.imag ** 2).tolist()
    spec = _fft([s * w for s, w in zip(samples, window)])
    return [abs(c) ** 2 for c in spec[: n // 2 + 1]]


def hann(n: int) -> list[float]:
    return [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]


def log_bands(count: int, low: float = LOW_HZ, high: float = HIGH_HZ
              ) -> list[tuple[float, float]]:
    """`count` adjacent bands, equally wide on a log scale -- the way pitch is
    heard, so each lamp gets a musically comparable slice."""
    count = max(1, count)
    ratio = (high / low) ** (1.0 / count)
    return [(low * ratio ** i, low * ratio ** (i + 1)) for i in range(count)]


def band_bins(bands: list[tuple[float, float]], rate: int, size: int
              ) -> list[tuple[int, int]]:
    """FFT bin range [start, stop) per band, at least one bin each."""
    hz = rate / size
    nyquist_bin = size // 2
    out = []
    for low, high in bands:
        start = max(1, min(nyquist_bin, int(round(low / hz))))
        stop = max(start + 1, min(nyquist_bin + 1, int(round(high / hz))))
        out.append((start, stop))
    return out


# -- dynamics --------------------------------------------------------------- #

@dataclass
class Reading:
    """What one frame of audio amounts to, all levels 0..1."""
    bands: list[float]        # one per lamp band, after gain and envelope
    bass: float
    mid: float
    treble: float
    beat: bool
    flash: float              # decaying 1.0 after each beat
    silent: bool
    activity: float           # 1 while music plays, fades out after it stops
    rms_db: float


class AutoGain:
    """dB level against the band's own recent behaviour, mapped onto 0..1.

    A fixed dB window does not work: measured on real music, a band's level
    spends 90 % of its time within 5-10 dB, so a 30 dB window kept every lamp
    at 0.9-1.0 and the music barely showed. Instead each band tracks its mean
    and mean deviation over the last ~2 s; the mean lands a third of the way
    up, and hits more than about two deviations above it reach full.
    """

    TAU = 2.0          # seconds of memory for mean and deviation
    MIN_DEV = 1.0      # dB; keeps near-constant signals from flickering

    def __init__(self) -> None:
        self.mean: float | None = None
        self.dev = 3.0

    def __call__(self, power: float, sensitivity: float, dt: float,
                 hold: bool = False) -> float:
        db = 10.0 * math.log10(power + 1e-12)
        if self.mean is None:
            self.mean = db
        elif not hold:
            k = 1.0 - math.exp(-dt / self.TAU)
            self.dev += k * (abs(db - self.mean) - self.dev)
            self.mean += k * (db - self.mean)
        dev = max(self.MIN_DEV, self.dev)
        bottom = self.mean - 1.0 * dev
        top = self.mean + 2.0 * dev / max(0.2, sensitivity)
        return max(0.0, min(1.0, (db - bottom) / (top - bottom)))


class Analyzer:
    """Turns successive sample windows into Readings. Holds all state that
    spans frames: gain statistics, envelopes, beat history."""

    def __init__(self, band_count: int, rate: int, size: int = SIZE):
        self.rate = rate
        self.size = size
        self.window = hann(size)
        self.bins = band_bins(log_bands(band_count), rate, size)
        self.fixed = band_bins([BASS, MID, TREBLE], rate, size)
        self.gains = [AutoGain() for _ in self.bins]
        self.fixed_gains = [AutoGain() for _ in self.fixed]
        self.env = [0.0] * len(self.bins)
        self.fixed_env = [0.0] * 3
        self.flash = 0.0
        self.activity = 0.0
        self.bass_history: deque[float] = deque(maxlen=25)
        self.mono_spec: list[float] = []
        self.spec: list[float] = []      # what the levels were computed from
        self.since_beat = 1e9

    def step(self, samples: list[float], dt: float, t: AudioTuning,
             side: list[float] | None = None) -> Reading:
        energy = sum(s * s for s in samples)
        if side is not None:
            # mid^2 + side^2 = (L^2 + R^2) / 2: what is actually audible,
            # including anything panned hard to one side.
            energy += sum(s * s for s in side)
        rms = math.sqrt(energy / max(1, len(samples)))
        rms_db = 20.0 * math.log10(rms + 1e-9)
        silent = rms_db < SILENCE_DBFS

        spec = power_spectrum(samples, self.window)
        self.mono_spec = spec           # before the vocal filter, for display
        v = max(0.0, min(1.0, t.vocal_filter))
        if side is not None and v > 0.0:
            spec = list(spec)
            # Geometric blend (= linear in dB): the side signal is typically
            # ~8 dB weaker, so a linear blend would stay almost all mid.
            side_spec = power_spectrum(side, self.window)
            cut = int(VOCAL_CUT_HZ * self.size / self.rate)
            for k in range(cut, len(spec)):
                spec[k] = spec[k] ** (1.0 - v) * side_spec[k] ** v

        def levels(bins, gains):
            # While silent the gains are not fed at all: the next song should
            # start at the gain the last one ended on, not at the noise floor's.
            if silent:
                return [0.0] * len(bins)
            powers = [sum(spec[a:b]) for a, b in bins]
            loudest = 10.0 * math.log10(max(powers) + 1e-12)
            out = []
            for p, g in zip(powers, gains):
                level = g(p, t.sensitivity, dt)
                # Auto gain alone would let a band that only receives leakage
                # from a loud neighbour mirror that neighbour's dynamics. A
                # band far below the loudest one is treated as absent.
                db = 10.0 * math.log10(p + 1e-12)
                if db < ABSENT_DB:
                    # Auto gain would scale even digital zero up to its mean;
                    # e.g. the side signal of a mono record. Nothing is nothing.
                    out.append(0.0)
                    continue
                present = (db - (loudest - PRESENCE_DB)) / 15.0
                out.append(level * max(0.0, min(1.0, present)))
            return out

        fall = math.exp(-dt / max(0.01, t.release))
        self.env = [max(v, e * fall) for v, e in
                    zip(levels(self.bins, self.gains), self.env)]
        self.fixed_env = [max(v, e * fall) for v, e in
                          zip(levels(self.fixed, self.fixed_gains), self.fixed_env)]

        # Beat: bass power well above its own recent average, not too soon
        # after the last one (0.25 s = 240 bpm ceiling).
        bass_power = 0.0 if silent else sum(spec[self.fixed[0][0]:self.fixed[0][1]])
        mean = (sum(self.bass_history) / len(self.bass_history)
                if self.bass_history else 0.0)
        self.since_beat += dt
        beat = (
            not silent
            and len(self.bass_history) >= 8
            and bass_power > 1.6 * mean
            and self.fixed_env[0] > 0.5
            and self.since_beat >= 0.25
        )
        if beat:
            self.since_beat = 0.0
        self.bass_history.append(bass_power)
        self.flash = 1.0 if beat else self.flash * math.exp(-dt / 0.12)

        self.activity = 1.0 if not silent else self.activity * math.exp(-dt / 1.5)
        self.spec = spec
        return Reading(
            bands=list(self.env), bass=self.fixed_env[0], mid=self.fixed_env[1],
            treble=self.fixed_env[2], beat=beat, flash=self.flash, silent=silent,
            activity=self.activity, rms_db=rms_db,
        )


# -- brightness ------------------------------------------------------------- #
#
# Music never picks a colour. The colour comes from the screen when screen sync
# runs, or is a neutral warm white otherwise. With screen sync the screen gives
# only the hue and the music sets the whole brightness (MusicModulator).
#
# The brightness swings around `base`: quiet moments below, hits above. The
# intensity sets how wide (depth), so turning it down makes the lamps calmer
# without making them brighter -- the peaks come down as the dips come up.
# With no music playing, screen sync looks exactly as it does without music
# and the warm white rests on `base`.

def set_focus(t: AudioTuning, fraction: float) -> None:
    """One knob for both: how much the kick outweighs everything else.

    The two overlap -- in pulse mode at full bass focus the mids are ignored,
    so the vocal filter has nothing left to act on -- and both push the same
    way, towards the bass. Moving them together leaves one obvious control;
    the CLI flags still set them apart for anyone who wants that.
    """
    f = round(max(0.0, min(1.0, fraction)), 2)
    t.vocal_filter = t.bass_focus = f


def channel_order(positions: dict[int, tuple[float, float]]) -> list[int]:
    """Channels left to right (then back to front), so low frequencies land on
    the left like on a mixing desk."""
    return sorted(positions, key=lambda ch: (positions[ch][0], positions[ch][1], ch))


def swing(t: AudioTuning) -> tuple[float, float]:
    """(lowest, highest) brightness the music may reach. Symmetric around
    `base`, as far as the room on the nearer side allows, times the depth the
    intensity grants."""
    base = max(0.05, min(0.95, t.base))
    half = min(base, 1.0 - base) * intensity_limits(t.intensity)["depth"]
    return base - half, base + half


def gains(r: Reading, order: list[int], t: AudioTuning) -> dict[int, float]:
    """One absolute brightness 0..1 per channel.

    Level 0 sits at the bottom of the swing, 1 at the top; a beat flash adds
    up to `beat_flash` of the swing on top. Silence (activity 0) rests on
    `base`.
    """
    lo, hi = swing(t)
    base = (lo + hi) / 2.0
    flash = min(max(0.0, t.beat_flash), intensity_limits(t.intensity)["flash"])
    focus = max(0.0, min(1.0, t.bass_focus))
    n = len(order)
    out = {}
    for i, ch in enumerate(order):
        if t.mode == "spectrum":
            level = r.bands[i] if i < len(r.bands) else 0.0
            # the highest lamp keeps (1 - 0.7 * focus) of its swing
            level *= 1.0 - 0.7 * focus * (i / (n - 1) if n > 1 else 0.0)
        else:  # pulse: every lamp on the kick, mids filling in
            level = max(r.bass, (1.0 - focus) * r.mid)
        g = lo + (hi - lo) * level * (1.0 + flash * r.flash)
        g = max(0.0, min(1.0, g))
        out[ch] = base + (g - base) * r.activity
    return out


def limit_slew(prev: dict[int, float], target: dict[int, float], dt: float,
               t: AudioTuning) -> dict[int, float]:
    """Move each level towards its target no faster than the intensity
    allows. This is the photosensitivity guarantee, so it runs last."""
    step = intensity_limits(t.intensity)["slew"] * dt
    return {
        ch: prev.get(ch, 1.0) + max(-step, min(step, g - prev.get(ch, 1.0)))
        for ch, g in target.items()
    }


def warm_rgb(mirek: int) -> tuple[float, float, float]:
    """Colour temperature -> RGB 0..1, normalised so the brightest channel is
    1. Tanner Helland's fit of the Planckian locus, good to a few percent
    between 1500 and 6500 K, which is all a lamp needs."""
    k = 1e6 / max(153, min(500, int(mirek))) / 100.0
    r = 255.0 if k <= 66 else 329.698727446 * (k - 60) ** -0.1332047592
    g = (99.4708025861 * math.log(k) - 161.1195681661 if k <= 66
         else 288.1221695283 * (k - 60) ** -0.0755148492)
    b = (255.0 if k >= 66 else 0.0 if k <= 19
         else 138.5177312231 * math.log(k - 10) - 305.0447927307)
    rgb = [max(0.0, min(255.0, c)) for c in (r, g, b)]
    top = max(rgb) or 1.0
    return rgb[0] / top, rgb[1] / top, rgb[2] / top


def scale(rgb16: tuple[int, int, int], g: float) -> tuple[int, int, int]:
    return tuple(max(0, min(65535, int(c * g))) for c in rgb16)


DARK = 0.03   # screen colours below this peak fade to warm white: no hue to keep
PASS = 0.02   # below this activity the screen passes through unchanged


def scale_unit(rgb: tuple[float, float, float], g: float) -> tuple[int, int, int]:
    return tuple(max(0, min(65535, int(c * g * 65535))) for c in rgb)


def hue_of(rgb16: tuple[int, int, int], fallback: tuple[float, float, float]
           ) -> tuple[float, float, float]:
    """The colour without its brightness: brightest channel = 1. Near black
    has no meaningful hue (it is mostly noise), so it fades to `fallback`."""
    top = max(rgb16) / 65535.0
    if top <= 0.0:
        return fallback
    hue = tuple(c / 65535.0 / top for c in rgb16)
    w = min(1.0, top / DARK)
    return tuple(f + (h - f) * w for h, f in zip(hue, fallback))


@dataclass
class ScopeFrame:
    """One frame of history for the TUI's music panel."""
    peak: float        # loudest sample of the window, 0..1
    drives: float      # share of the window's power that fully drives the lamps
    weighs: float      # share that counts, but weighted down (bass focus)
    light: float       # mean brightness sent, 0..1
    beat: bool
    silent: bool


class Scope:
    """What the music panel draws: a short history and the newest spectrum.

    Shares are of the *unfiltered* power, so whatever the vocal filter took
    out, or the bass focus ignores, is simply the part that is left over.
    """

    def __init__(self, frames: int = 400):
        self.history: deque[ScopeFrame] = deque(maxlen=frames)
        self.mono: list[float] = []      # power per FFT bin, before the filter
        self.used: list[float] = []      # after it
        self.rate = 22050
        self.size = SIZE

    def weight(self, hz: float, t: AudioTuning) -> float:
        """How much a frequency counts for the lamps right now: 1 drives,
        0..1 weighted down, 0 ignored."""
        if t.mode == "spectrum":
            return 1.0 if LOW_HZ <= hz < HIGH_HZ else 0.0
        if BASS[0] <= hz < BASS[1]:
            return 1.0
        if MID[0] <= hz < MID[1]:
            return 1.0 - max(0.0, min(1.0, t.bass_focus))
        return 0.0

    def record(self, an: "Analyzer", samples: list[float], r: Reading,
               levels: dict[int, float], t: AudioTuning) -> None:
        self.mono, self.used = an.mono_spec, an.spec
        self.rate, self.size = an.rate, an.size
        hz = an.rate / an.size
        total = drives = weighs = 0.0
        lo, hi = int(LOW_HZ / hz), int(HIGH_HZ / hz)
        for k in range(lo, min(hi, len(self.mono))):
            total += self.mono[k]
            w = self.weight(k * hz, t)
            if w >= 1.0:
                drives += self.used[k]
            elif w > 0.0:
                weighs += self.used[k] * w
        total = total or 1.0
        self.history.append(ScopeFrame(
            peak=max((abs(x) for x in samples), default=0.0),
            drives=min(1.0, drives / total),
            weighs=min(1.0 - min(1.0, drives / total), weighs / total),
            light=(sum(levels.values()) / len(levels)) if levels else 0.0,
            beat=r.beat, silent=r.silent,
        ))


class MusicModulator:
    """Screen colour in, music brightness out. Pass an instance as `modulate`
    to screensync.run; `tuning` is re-read every call.

    While music plays the screen only supplies the hue; the brightness is
    the music's alone, swinging around `base` (see gains). Merely scaling the
    screen's colours did next to nothing on a dark picture -- 40 % of a dim
    blue is still a dim blue. When the music stops the lamps fade back to the
    plain screen colours over the analyzer's activity fade (1.5 s).
    """

    def __init__(self, capture, positions: dict[int, tuple[float, float]],
                 tuning: AudioTuning | None = None, clock=time.monotonic):
        self.capture = capture
        self.tuning = tuning or AudioTuning()
        self.order = channel_order(positions)
        self.analyzer = Analyzer(len(self.order), getattr(capture, "rate", 22050))
        self.clock = clock
        self._last: float | None = None
        self.reading: Reading | None = None
        self.levels: dict[int, float] = {}   # brightness sent, last frame
        self.scope = Scope()

    def __call__(self, colors: list[tuple[int, int, int]], channels: list[int]
                 ) -> list[tuple[int, int, int]]:
        t = self.tuning
        now = self.clock()
        dt = 0.04 if self._last is None else max(1e-3, min(0.5, now - self._last))
        self._last = now
        if hasattr(self.capture, "stereo"):
            mid, side = self.capture.stereo(self.analyzer.size)
        else:
            mid, side = self.capture.samples(self.analyzer.size), None
        r = self.reading = self.analyzer.step(mid, dt, t, side=side)
        tops = [max(c) / 65535.0 for c in colors]
        if r.activity < PASS:
            # No music (yet): plain screen sync, untouched.
            self.levels = dict(zip(channels, tops))
            self.scope.record(self.analyzer, mid, r, self.levels, t)
            return list(colors)
        # Music levels as if fully on; the activity then blends from the
        # screen's own brightness, so starting and stopping glide too.
        music = gains(dataclasses.replace(r, activity=1.0), self.order, t)
        target = {ch: top + (music.get(ch, t.base) - top) * r.activity
                  for ch, top in zip(channels, tops)}
        # Slew on the brightness actually sent: that is what the eye sees, so
        # the photosensitivity limit holds for music, fade-in and fade-out.
        start = {ch: self.levels.get(ch, top) for ch, top in zip(channels, tops)}
        self.levels = limit_slew(start, target, dt, t)
        self.scope.record(self.analyzer, mid, r, self.levels, t)
        warm = warm_rgb(t.warmth)
        return [scale_unit(hue_of(c, warm), self.levels.get(ch, top))
                for c, ch, top in zip(colors, channels, tops)]


def run(
    bridge,
    clientkey: str,
    area: Area,
    capture,
    tuning: AudioTuning | None = None,
    fps: int = 25,
    stop=None,
    on_tick=None,
    stream_factory=Stream,
    sleep=time.sleep,
    clock=time.monotonic,
    modulator: "MusicModulator | None" = None,
) -> None:
    """Music without a screen: neutral warm white, brightness from the music.
    Streams until `stop()` returns True; `tuning` is re-read every frame.
    `on_tick(reading, colors)` gets the analysis and the colours sent."""
    t = tuning or AudioTuning()
    positions = channel_positions(bridge, area.id)
    if not positions:
        raise RuntimeError(f"area {area.name} has no channels")
    channels = sorted(positions)
    modulate = modulator or MusicModulator(capture, positions, t, clock=clock)
    period = 1.0 / max(1, fps)

    with stream_factory(bridge, clientkey, area) as stream:
        while stop is None or not stop():
            started = clock()
            # The white rests on `base`; the modulator swings it around that.
            level = max(0.0, min(1.0, t.base)) * 65535
            base = tuple(int(c * level) for c in warm_rgb(t.warmth))
            colors = modulate([base] * len(channels), channels)
            stream.send(colors, channel_ids=channels)
            if on_tick:
                on_tick(modulate.reading, colors)
            slack = period - (clock() - started)
            if slack > 0:
                sleep(slack)
