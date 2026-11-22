"""Process CPU usage, for keeping an eye on what the capture pipeline costs.

Two numbers, because the obvious one is ambiguous: a task manager usually
divides by every core (KDE's System Monitor does), while "percent of one core"
is what tells you whether a single thread is saturating. On a 16-core machine
the same load reads 2.5 % one way and 40 % the other, which looks like a
contradiction until the denominator is named. So both are shown.

`os.times()` already covers the GStreamer threads, since they live in this
process -- no /proc parsing and no dependency needed.
"""

from __future__ import annotations

import math
import os
import time


def process_cpu_seconds() -> float:
    """CPU seconds burned by this process and any children so far."""
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


class CpuMeter:
    """Rolling CPU share, sampled no faster than `interval`.

    The clock and the CPU source are injectable so the behaviour can be tested
    without sleeping or spinning.
    """

    def __init__(self, interval: float = 0.5, tau: float = 3.0,
                 clock=time.monotonic, cpu=process_cpu_seconds,
                 cores: int | None = None):
        # The load is bursty -- polling the bridge every few seconds costs a
        # spike of HTTP and JSON work -- so a raw one-second window jumps
        # between 0 and half a core and is unreadable. Sample often, then
        # smooth with a time constant of `tau` seconds.
        self.interval = interval
        self.tau = max(0.0, tau)
        self.cores = max(1, cores if cores is not None else (os.cpu_count() or 1))
        self._clock = clock
        self._cpu = cpu
        self._last_wall = clock()
        self._last_cpu = cpu()
        self.percent: float | None = None   # of one core, smoothed
        self.raw_percent: float | None = None   # the last unsmoothed window

    @property
    def machine_percent(self) -> float | None:
        """Share of the whole machine -- what a task manager reports."""
        return None if self.percent is None else self.percent / self.cores

    @property
    def cores_used(self) -> float | None:
        return None if self.percent is None else self.percent / 100.0

    def sample(self) -> float | None:
        """Update and return the per-core percentage, None before the first window."""
        wall = self._clock()
        elapsed = wall - self._last_wall
        if elapsed < self.interval:
            return self.percent
        cpu = self._cpu()
        used = cpu - self._last_cpu
        self._last_wall, self._last_cpu = wall, cpu
        if elapsed > 0:
            raw = max(0.0, 100.0 * used / elapsed)
            self.raw_percent = raw
            if self.percent is None or self.tau <= 0:
                self.percent = raw
            else:
                alpha = 1.0 - math.exp(-elapsed / self.tau)
                self.percent += (raw - self.percent) * alpha
        return self.percent

    def format(self) -> str:
        """Machine share first, so it matches a task manager, then core count."""
        if self.percent is None:
            return "cpu --"
        return f"cpu {self.machine_percent:.1f}%  ·  {self.cores_used:.2f} core"
