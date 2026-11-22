"""Capture what the computer is playing, via PipeWire.

No portal and no dialog are needed for audio: a PipeWire stream with
`stream.capture.sink=true` records the *monitor* of an output device instead of
a microphone. Without a target that is the default output, so whatever is
playing -- browser, Spotify, a game -- arrives here, after the system mixer and
volume.

GStreamer converts to stereo 16-bit at a fixed rate before anything reaches
Python; it is split into mid (L+R)/2 and side (L-R)/2 here. Side is what is
left after cancelling everything panned dead centre -- usually the vocals, but
also the bass, which is why the analysis takes the bass from mid. PipeWire hands out small packets (~120 samples at 22 kHz), so they are
appended to a ring buffer and the analysis reads the newest N samples from it,
independent of how the packets happened to be cut.
"""

from __future__ import annotations

import array
import threading

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import GLib, Gst, GstApp  # noqa: E402,F401

RATE = 22050          # Hz; enough for everything up to ~11 kHz
RING = RATE           # keep one second of samples


class _Ring:
    """Fixed-size int16 ring; `last(n)` returns the newest n as -1..1."""

    def __init__(self, size: int = RING):
        self.size = size
        self.data = array.array("h", bytes(2 * size))
        self.pos = 0
        self.total = 0

    def push(self, chunk: array.array) -> None:
        n, size = len(chunk), self.size
        if not n:
            return
        if n >= size:
            self.data[:] = chunk[-size:]
            self.pos = 0
        else:
            end = self.pos + n
            if end <= size:
                self.data[self.pos:end] = chunk
            else:
                split = size - self.pos
                self.data[self.pos:] = chunk[:split]
                self.data[: n - split] = chunk[split:]
            self.pos = end % size
        self.total += n

    def last(self, n: int) -> list[float]:
        n = min(n, self.size)
        start = (self.pos - n) % self.size
        if start + n <= self.size:
            raw = self.data[start:start + n]
        else:
            raw = self.data[start:] + self.data[: self.pos]
        out = [v / 32768.0 for v in raw]
        have = min(n, self.total)
        if have < n:
            out[: n - have] = [0.0] * (n - have)
        return out


class AudioCapture:
    """Latest audio samples from the default output's monitor.

    `samples(n)` returns the newest n mid (mono) samples as floats in -1..1,
    `stereo(n)` returns (mid, side); both zero-padded at the front until
    enough have arrived.
    """

    def __init__(self, target: str | None = None, rate: int = RATE):
        self.target = target
        self.rate = rate
        self._mid = _Ring()
        self._side = _Ring()
        self._lock = threading.Lock()
        self._loop = GLib.MainLoop()
        self._thread: threading.Thread | None = None
        self._pipeline = None
        self._ready = threading.Event()
        self._error: Exception | None = None

    def describe(self) -> str:
        return f"monitor of {self.target or 'the default output'}, {self.rate} Hz"

    def _desc(self) -> str:
        target = f'target-object="{self.target}" ' if self.target else ""
        return (
            f'pipewiresrc {target}'
            f'stream-properties="props,stream.capture.sink=true,'
            f'media.role=Music,node.name=huesync-audio" ! '
            f"audioconvert ! audioresample ! "
            f"audio/x-raw,format=S16LE,channels=2,rate={self.rate} ! "
            f"appsink name=sink emit-signals=true max-buffers=64 drop=true sync=false"
        )

    def _push(self, data: bytes) -> None:
        chunk = array.array("h")
        chunk.frombytes(data[: len(data) & ~3])   # whole L/R frames only
        left, right = chunk[0::2], chunk[1::2]
        # Halved, so neither can overflow int16.
        mid = array.array("h", [(l + r) >> 1 for l, r in zip(left, right)])
        side = array.array("h", [(l - r) >> 1 for l, r in zip(left, right)])
        with self._lock:
            self._mid.push(mid)
            self._side.push(side)

    def _on_sample(self, sink) -> int:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if ok:
            try:
                self._push(bytes(info.data))
            finally:
                buf.unmap(info)
        self._ready.set()
        return Gst.FlowReturn.OK

    def _run(self) -> None:
        try:
            self._pipeline = Gst.parse_launch(self._desc())
        except GLib.Error as exc:
            self._error = RuntimeError(f"gstreamer: {exc.message}")
            self._ready.set()
            return
        self._pipeline.get_by_name("sink").connect("new-sample", self._on_sample)
        bus = self._pipeline.get_bus()
        bus.add_signal_watch()

        def on_message(_bus, msg):
            if msg.type == Gst.MessageType.ERROR:
                err, _dbg = msg.parse_error()
                self._error = RuntimeError(f"gstreamer: {err.message}")
                self._ready.set()
                self._loop.quit()
            elif msg.type == Gst.MessageType.EOS:
                self._loop.quit()

        bus.connect("message", on_message)
        self._pipeline.set_state(Gst.State.PLAYING)
        self._loop.run()
        self._pipeline.set_state(Gst.State.NULL)

    # -- public ------------------------------------------------------------- #

    def start(self, timeout: float = 5.0) -> None:
        Gst.init(None)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        # PipeWire delivers buffers even while nothing plays (silence), so a
        # missing first packet means the pipeline is really broken.
        if not self._ready.wait(timeout):
            raise RuntimeError("no audio from PipeWire -- is the output device up?")
        if self._error:
            raise self._error

    def samples(self, n: int) -> list[float]:
        with self._lock:
            return self._mid.last(n)

    def stereo(self, n: int) -> tuple[list[float], list[float]]:
        with self._lock:
            return self._mid.last(n), self._side.last(n)

    def stop(self) -> None:
        if self._loop.is_running():
            self._loop.quit()
        if self._thread:
            self._thread.join(timeout=2.0)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.stop()
