"""Single-key reader for long-running commands.

`screensync` streams at 25 fps and the lights ignore ordinary CLIP v2 commands
while it does, so the only way to change brightness during a run is to adjust
the live Tuning. That needs keystrokes without a newline, hence raw mode.

Falls back to doing nothing when stdin is not a terminal (pipes, cron, the
background task runner), so the stream still runs unattended.
"""

from __future__ import annotations

import os
import select
import sys
import termios
import threading
import tty


class KeyReader:
    """Calls `on_key(ch)` for each keypress until stopped."""

    def __init__(self, on_key, stop: threading.Event | None = None):
        self.on_key = on_key
        self.stop = stop or threading.Event()
        self._thread: threading.Thread | None = None
        self._saved = None

    @property
    def available(self) -> bool:
        return sys.stdin.isatty()

    def _loop(self) -> None:
        fd = sys.stdin.fileno()
        while not self.stop.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                return
            if not ready:
                continue
            try:
                ch = os.read(fd, 1).decode(errors="replace")
            except OSError:
                return
            if not ch:
                return
            try:
                self.on_key(ch)
            except Exception:
                # A broken key handler must not kill the stream.
                pass

    def start(self) -> bool:
        if not self.available:
            return False
        fd = sys.stdin.fileno()
        self._saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)  # cbreak, not raw: Ctrl-C still raises
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def close(self) -> None:
        self.stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._saved is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._saved)
            self._saved = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.close()
