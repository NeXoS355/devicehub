"""Terminal UI: every setting is a row with its current value.

Design intent: nothing is reachable only through a keystroke you have to
remember. Lights and screen-sync settings form one list of rows, each showing
its own value, and the footer explains the selected row in plain words.

The right-hand panel is where the tool shows what it actually does: it paints
the zone colours currently being streamed and marks where each lamp stands in
the room, so the mapping is visible rather than described.
"""

from __future__ import annotations

import curses
import math
import locale
import threading
import time
from dataclasses import dataclass, field

from . import audiosync as aus
from . import config, metrics, palette, zones
from . import screensync as ss
from .bridge import Bridge, Light

REFRESH_SEC = 6.0        # bridge poll while idle
TICK_SEC = 0.1           # redraw cadence, fast enough for live colour
LEFT_WIDTH = 46          # control column; the panel takes the rest
VALUE_COL = 22           # where values line up inside the control column

DEFAULTS = {
    "area": "Monitor", "zones": "8x1", "blend": 1.0, "mapping": "weighted",
    "flip_y": False, "spread": 1.0, "fps": 25, "gamma": 1.0, "saturation": 1.35,
    "brightness": 1.0, "smoothing": 0.6, "on_exit": "warm",
    "exit_mirek": 370, "exit_brightness": 50.0,
}
EXIT_CHOICES = ["warm", "off", "keep"]

# Colour roles as xterm indices, with an 8-colour fallback. Stream colours are
# allocated on demand instead; see huesync/palette.py.
ROLE_LABEL, ROLE_RULE, ROLE_MUTED, ROLE_LIVE, ROLE_WARN = 1, 2, 3, 4, 5
# One accent per sync, so screen and music settings read as two blocks: the
# section head, its rule and a stripe down every row carry it.
ROLE_SCREEN, ROLE_MUSIC = 6, 7
SECTION_ROLE = {"screen": ROLE_SCREEN, "music": ROLE_MUSIC}
STRIPE = "▎"
_ROLE_FG = {
    ROLE_SCREEN: (74, curses.COLOR_CYAN),     # steel blue: light from the screen
    ROLE_MUSIC: (140, curses.COLOR_MAGENTA),  # lavender: light from the music
    ROLE_LABEL: (67, curses.COLOR_CYAN),
    ROLE_RULE: (238, curses.COLOR_BLUE),
    ROLE_MUTED: (245, curses.COLOR_WHITE),
    ROLE_LIVE: (214, curses.COLOR_YELLOW),
    ROLE_WARN: (173, curses.COLOR_RED),
}
FIRST_SWATCH_PAIR = 16


def spaced(text: str) -> str:
    """Letterspacing, used only for the brand and the section heads."""
    return " ".join(text)


@dataclass
class Row:
    """One line in the control column.

    `value` renders the current state, `adjust` takes a signed step for the
    arrow keys, `activate` handles enter. `hint` is footer text saying what the
    setting does -- never which key to press.
    """

    key: str
    label: str
    hint: str = ""
    value: object = None
    adjust: object = None
    activate: object = None
    light: Light | None = None
    section: str = ""     # key of the head above, without "head:"

    @property
    def is_header(self) -> bool:
        return self.key.startswith("head:")


@dataclass
class Live:
    """Last frame the stream handed over."""

    grid: list = field(default_factory=list)
    colors: list = field(default_factory=list)
    channels: list = field(default_factory=list)
    cols: int = 0
    rows: int = 0


class App:
    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self.lights: list[Light] = []
        self.rows: list[Row] = []
        self.cursor = 1
        self.status = "loading"
        self.lock = threading.Lock()
        self.stop = threading.Event()

        opts = {**DEFAULTS, **(config.load().get("screensync") or {})}
        cols, rows = ss.parse_zones(str(opts["zones"]))
        self.tuning = ss.Tuning(
            gamma=float(opts["gamma"]), saturation=float(opts["saturation"]),
            brightness=float(opts["brightness"]), smoothing=float(opts["smoothing"]),
        )
        self.mapping = ss.Mapping(
            cols=cols, rows=rows, blend=ss.blend_from_config(opts),
            mode=str(opts["mapping"]), flip_y=bool(opts["flip_y"]),
            spread=float(opts["spread"]),
        )
        self.area_name = str(opts["area"])
        self.fps, _ = ss.clamp_fps(int(opts["fps"]))
        self.on_exit = str(opts["on_exit"])
        self.exit_mirek = int(opts["exit_mirek"])
        self.exit_brightness = float(opts["exit_brightness"])

        music = config.load().get("audiosync") or {}
        self.music = aus.AudioTuning()
        for name in ("mode", "intensity", "vocal_filter", "bass_focus", "base",
                     "sensitivity", "release", "beat_flash", "warmth"):
            if name in music:
                try:
                    value = (aus.parse_intensity(music[name])
                             if name == "intensity" else music[name])
                    setattr(self.music, name,
                            type(getattr(self.music, name))(value))
                except (TypeError, ValueError):
                    pass   # a broken entry keeps the safe default
        # What the user asked for; the stream thread follows these two.
        self.screen_on = False
        self.music_on = False
        # The running analysis, for the music panel; None while not streaming.
        self.music_mod: aus.MusicModulator | None = None

        self.areas: list = []
        self.positions: dict[int, tuple[float, float]] = {}
        self.names: dict[int, str] = {}
        self.capture_geometry = ""
        self.live = Live()
        self.warnings: list[str] = []

        self.sync_stop = threading.Event()
        self.sync_thread: threading.Thread | None = None
        self.sync_pick = False
        self._swatch_pairs: dict[int, int] = {}
        self._next_pair = FIRST_SWATCH_PAIR
        self.cpu = metrics.CpuMeter()
        self.layout_version = 0
        self._painted_version = -1
        self.ready = False

    # -- data -------------------------------------------------------------- #

    def streaming(self) -> bool:
        return bool(self.sync_thread and self.sync_thread.is_alive())

    def reload(self) -> None:
        from . import entertainment as ent
        try:
            lights = self.bridge.groups() + self.bridge.lights()
            areas = ent.areas(self.bridge)
            area = next(
                (a for a in areas if a.name.lower() == self.area_name.lower()),
                areas[0] if areas else None,
            )
            positions = ent.channel_positions(self.bridge, area.id) if area else {}
            names = ent.channel_names(self.bridge, area.id) if area else {}
        except Exception as exc:
            self.set_status(f"bridge error: {exc}")
            return
        with self.lock:
            self.ready = True
            self.lights = lights
            self.areas = areas
            if area:
                self.area_name = area.name
            self.positions = positions
            self.names = names
            self.status = f"{len(lights)} lights · updated {time.strftime('%H:%M:%S')}"
        self.refresh_warnings()
        self.build_rows()

    def _poller(self) -> None:
        while not self.stop.wait(REFRESH_SEC):
            if not self.streaming():
                self.reload()

    def set_status(self, text: str) -> None:
        with self.lock:
            self.status = text

    def refresh_warnings(self) -> None:
        with self.lock:
            positions = dict(self.positions)
            cols, rows = self.mapping.cols, self.mapping.rows
        notes = zones.mapping_warnings(positions, cols, rows)
        with self.lock:
            self.warnings = notes

    # -- rows -------------------------------------------------------------- #

    def build_rows(self) -> None:
        t, m = self.tuning, self.mapping
        rows: list[Row] = [Row("head:lights", "lights & groups")]

        for light in self.lights:
            rows.append(Row(
                key=f"light:{light.id}",
                label=("▣ " if light.is_group else "  ") + light.name,
                hint=("A group. Turning it off turns off every light in it."
                      if light.is_group else
                      "A single light. Brightness and warmth apply to it."),
                light=light,
            ))

        rows.append(Row("head:screen", "screen sync"))
        rows += [
            Row("sync", "Screen sync",
                "Streams the screen to the lamps in the chosen area. Replaces any "
                "other Hue entertainment stream on the bridge.",
                value=lambda: (f"streaming · {self.fps} fps"
                               if self.streaming() and self.screen_on else "off"),
                activate=self.toggle_sync),
            Row("screen", "Captured screen",
                "The screen the system handed over. Choosing again reopens the "
                "system's screen picker.",
                value=lambda: self.capture_geometry or "picked when sync starts",
                activate=self.repick_screen),
            Row("cols", "Zones across",
                "How many columns the picture is split into. Splitting only pays "
                "off along an axis the lamps spread across.",
                value=lambda: str(m.cols),
                adjust=lambda d: self.step_mapping("cols", d)),
            Row("rows", "Zones down",
                "How many rows the picture is split into. Lamps at the same depth "
                "cannot tell rows apart.",
                value=lambda: str(m.rows),
                adjust=lambda d: self.step_mapping("rows", d)),
            Row("blend", "Zone blend",
                "How wide each lamp's window is, in zone widths. 1.00 reads "
                "mostly its own zone; higher mixes neighbours in, which is why "
                "a lamp can glow while its marker sits on a dark zone.",
                value=lambda: f"{m.blend:.2f} zones",
                adjust=lambda d: self.step_mapping("blend", d)),
            Row("mode", "Zone pick",
                "Weighted blends neighbouring zones. Nearest gives each lamp "
                "exactly one zone.",
                value=lambda: m.mode,
                adjust=lambda d: self.step_mapping("mode", d)),
            Row("spread", "Sample spread",
                "How far apart the sampled points sit on screen. 1.00 uses the "
                "lamp positions as they are; higher pushes them towards the "
                "edges, lower pulls them to the centre.",
                value=lambda: f"{m.spread:.2f}",
                adjust=lambda d: self.step_mapping("spread", d)),
            Row("flip", "Depth flip",
                "Off: the top of the picture drives the back of the room. On: it "
                "drives the lamps nearest you.",
                value=lambda: "on" if m.flip_y else "off",
                adjust=lambda d: self.step_mapping("flip", d)),
            Row("exposure", "Exposure",
                "Multiplies the picture before gamma. The quickest way to make "
                "the lamps brighter.",
                value=lambda: f"{t.brightness:.2f}",
                adjust=lambda d: self.step_tuning("brightness", d * 0.1, 0.1, 8.0)),
            Row("gamma", "Gamma",
                "1.00 passes the picture through unchanged. Higher darkens "
                "mid-tones and deepens contrast.",
                value=lambda: f"{t.gamma:.2f}",
                adjust=lambda d: self.step_tuning("gamma", d * 0.1, 0.4, 4.0)),
            Row("saturation", "Saturation",
                "Pushes colours away from grey. Greys stay grey.",
                value=lambda: f"{t.saturation:.2f}",
                adjust=lambda d: self.step_tuning("saturation", d * 0.05, 1.0, 4.0)),
            Row("smoothing", "Smoothing",
                "How slowly colours follow the picture. 0 is instant, 0.90 drifts.",
                value=lambda: f"{t.smoothing:.2f}",
                adjust=lambda d: self.step_tuning("smoothing", d * 0.05, 0.0, 0.95)),
        ]
        rows.append(Row("head:music", "music sync"))
        rows += [
            Row("music", "Music sync",
                "The music playing on this computer sets the brightness. The "
                "colour stays the screen's; without screen sync the lamps "
                "use a neutral warm white.",
                value=lambda: (("on · screen colours" if self.screen_on
                                else "on · warm white")
                               if self.streaming() and self.music_on else "off"),
                activate=self.toggle_music),
            Row("music_mode", "Reacts",
                "Together: every lamp pulses on the kick drum. Per lamp: each "
                "lamp follows its own pitch range, bass on the left.",
                value=lambda: ("together" if self.music.mode == "pulse"
                               else "per lamp"),
                adjust=self.step_music_mode),
            Row("music_intensity", "Intensity",
                "How far and how fast the brightness swings around the base: "
                "less means calmer, not brighter. Up to 30 % is safe for "
                "photosensitive people: no more than three flashes a second, "
                "whatever plays. Above 30 % the lamps can flash faster.",
                value=self.music_intensity_label,
                adjust=self.step_music_intensity),
            Row("music_base", "Base",
                "The brightness the music swings around: quiet moments dip "
                "below it, hits rise above it, and the lamps rest on it while "
                "nothing plays (warm white only; screen sync then shows the "
                "screen as is).",
                value=self.music_base_label,
                adjust=lambda d: self.step_music_base(d * 0.05)),
            Row("music_bass", "Bass focus",
                "How much the kick drum outweighs everything else, vocals "
                "included. High: centre-panned vocals are cancelled and the "
                "lamps pulse on the beat only. Low: melody and voices count "
                "too. The bass itself is always kept.",
                value=lambda: self.percent_bar(self.music.bass_focus),
                adjust=lambda d: aus.set_focus(
                    self.music, self.music.bass_focus + d * 0.05)),
            Row("music_sensitivity", "Sensitivity",
                "How strongly the lamps react to the music. Higher reaches "
                "full on quieter hits. The intensity limits still apply.",
                value=lambda: f"{self.music.sensitivity:.1f}",
                adjust=lambda d: self.step_music_sensitivity(d * 0.1)),
        ]
        rows.append(Row("head:both", "for both"))
        rows += [
            Row("area", "Area",
                "Which entertainment area receives the stream. Build areas with "
                "'huesync area create'.",
                value=lambda: self.area_name, adjust=self.step_area),
            Row("fps", "Frame rate",
                f"Frames per second sent to the bridge. {ss.MAX_FPS} is the "
                "ceiling per area; faster frames get coalesced. Changing this "
                "restarts the stream.",
                value=lambda: f"{self.fps} fps", adjust=self.step_fps),
            Row("on_exit", "When sync ends",
                "Warm leaves the lamps on a neutral warm white. Off turns them "
                "off. Keep leaves the last streamed colour.",
                value=lambda: ("warm white" if self.on_exit == "warm"
                               else "lamps off" if self.on_exit == "off"
                               else "last colour"),
                adjust=self.step_on_exit),
            Row("exit_warmth", "Ending warmth",
                "Colour temperature the lamps return to. 153 is cold daylight, "
                "500 is candlelight, 370 is about 2700 K.",
                value=lambda: f"{self.exit_mirek} mirek",
                adjust=lambda d: self.step_exit("mirek", d)),
            Row("exit_level", "Ending brightness",
                "How bright the lamps are left when sync ends.",
                value=lambda: f"{self.exit_brightness:.0f}%",
                adjust=lambda d: self.step_exit("brightness", d)),
            Row("save", "Save settings",
                "Writes the screen and music settings to the config file so "
                "they come back next time.",
                value=lambda: "enter", activate=self.save_settings),
        ]
        section = ""
        for row in rows:
            if row.is_header:
                section = row.key[len("head:"):]
            row.section = section
        shape = [row.key for row in rows]
        with self.lock:
            changed = shape != [row.key for row in self.rows]
            self.rows = rows
            if changed:
                # The incremental update cannot be trusted across a layout
                # change: inserting the light rows above the settings left
                # fragments of the previous longer labels on screen. Bump a
                # version and repaint that one frame in full.
                self.layout_version += 1
            if self.cursor >= len(rows) or rows[self.cursor].is_header:
                self.cursor = self.first_selectable(rows)

    @staticmethod
    def first_selectable(rows: list[Row]) -> int:
        return next((i for i, row in enumerate(rows) if not row.is_header), 0)

    def current(self) -> Row | None:
        with self.lock:
            return self.rows[self.cursor] if self.rows else None

    def move(self, delta: int) -> None:
        with self.lock:
            if not self.rows:
                return
            index = self.cursor
            for _ in range(len(self.rows)):
                index = (index + delta) % len(self.rows)
                if not self.rows[index].is_header:
                    self.cursor = index
                    return

    # -- actions ----------------------------------------------------------- #

    def run_write(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            self.set_status(f"error: {exc}")
            return
        threading.Thread(target=self.reload, daemon=True).start()

    def step_tuning(self, name: str, delta: float, low: float, high: float) -> None:
        value = getattr(self.tuning, name) + delta
        setattr(self.tuning, name, max(low, min(high, round(value, 2))))
        self.set_status(f"{name} {getattr(self.tuning, name):.2f}")

    def step_mapping(self, what: str, delta: int) -> None:
        m = self.mapping
        if what == "cols":
            m.cols = max(1, min(64, m.cols + delta))
        elif what == "rows":
            m.rows = max(1, min(32, m.rows + delta))
        elif what == "blend":
            m.blend = max(0.2, min(6.0, round(m.blend + delta * 0.1, 2)))
        elif what == "mode":
            m.mode = "nearest" if m.mode == "weighted" else "weighted"
        elif what == "spread":
            m.spread = max(0.1, min(3.0, round(m.spread + delta * 0.05, 2)))
        elif what == "flip":
            m.flip_y = not m.flip_y
        self.set_status(f"zones {m.cols}×{m.rows} · blend {m.blend:.2f} · "
                        f"spread {m.spread:.2f} · {m.mode}")
        self.refresh_warnings()

    def step_on_exit(self, delta: int) -> None:
        index = EXIT_CHOICES.index(self.on_exit) if self.on_exit in EXIT_CHOICES else 0
        self.on_exit = EXIT_CHOICES[(index + (1 if delta > 0 else -1))
                                    % len(EXIT_CHOICES)]
        self.set_status(f"when sync ends: {self.on_exit}")

    def step_exit(self, what: str, delta: int) -> None:
        if what == "mirek":
            self.exit_mirek = max(153, min(500, self.exit_mirek + delta * 10))
            self.set_status(f"ending warmth {self.exit_mirek} mirek")
        else:
            self.exit_brightness = max(
                1.0, min(100.0, self.exit_brightness + delta * 5)
            )
            self.set_status(f"ending brightness {self.exit_brightness:.0f}%")

    def rest_lights(self) -> None:
        """Leave the area's lamps in a predictable state.

        Only called once the stream is released: during a stream the next frame
        overwrites these writes.
        """
        if self.on_exit == "keep":
            return
        from . import entertainment as ent
        try:
            area = ent.find_area(self.bridge, self.area_name)
            light_ids = ent.area_light_ids(self.bridge, area.id)
            if self.on_exit == "off":
                for light_id in light_ids:
                    self.bridge._put(f"light/{light_id}", {"on": {"on": False}})
                self.set_status("lamps off")
            else:
                self.bridge.rest_state(
                    light_ids, mirek=self.exit_mirek, percent=self.exit_brightness
                )
                self.set_status(
                    f"lamps back to warm white at {self.exit_brightness:.0f}%"
                )
        except Exception as exc:
            self.set_status(f"could not reset lamps: {exc}")

    def step_area(self, delta: int) -> None:
        with self.lock:
            names = [area.name for area in self.areas]
        if not names:
            return
        index = names.index(self.area_name) if self.area_name in names else 0
        self.area_name = names[(index + delta) % len(names)]
        self.set_status(f"area {self.area_name}")
        if self.streaming():
            self.restart_sync()
        else:
            threading.Thread(target=self.reload, daemon=True).start()

    def step_fps(self, delta: int) -> None:
        wanted = self.fps + (5 if delta > 0 else -5)
        self.fps, _ = ss.clamp_fps(wanted)
        if wanted > ss.MAX_FPS:
            self.set_status(
                f"{ss.MAX_FPS} fps is the bridge's ceiling per area"
            )
            return
        self.set_status(f"frame rate {self.fps} fps"
                        + (" · restarting stream" if self.streaming() else ""))
        if self.streaming():
            self.restart_sync()

    def repick_screen(self) -> None:
        self.sync_pick = True
        self.screen_on = True   # picking a screen means syncing it
        self.set_status("the system will ask which screen to share")
        if self.streaming():
            self.restart_sync()
        else:
            self.start_sync()

    def step_music_mode(self, _delta: int) -> None:
        self.music.mode = "spectrum" if self.music.mode == "pulse" else "pulse"

    def music_base_label(self) -> str:
        lo, hi = aus.swing(self.music)
        return (self.percent_bar(self.music.base)
                + f" {lo * 100:.0f}–{hi * 100:.0f}%")

    @staticmethod
    def percent_bar(fraction: float) -> str:
        filled = int(round(fraction * 10))
        return "█" * filled + "·" * (10 - filled) + f" {fraction * 100:3.0f}%"

    def music_intensity_label(self) -> str:
        p = self.music.intensity
        filled = int(round(p / 10))
        bar = "█" * filled + "·" * (10 - filled)
        # Must fit the value column (24 chars): bar, percent, one word.
        note = "safe" if aus.flash_safe(p) else "flashes"
        return f"{bar} {p:3.0f}% {note}"

    def step_music_intensity(self, delta: int) -> None:
        # One arrow step is 5 %, shift-arrow 25 %.
        self.music.intensity = max(0.0, min(100.0, self.music.intensity + 5.0 * delta))

    def step_music_sensitivity(self, delta: float) -> None:
        self.music.sensitivity = round(
            max(0.3, min(3.0, self.music.sensitivity + delta)), 1)

    def step_music_base(self, delta: float) -> None:
        self.music.base = round(max(0.1, min(0.9, self.music.base + delta)), 2)

    def save_settings(self) -> None:
        mu = self.music
        config.set_device(
            "audiosync", mode=mu.mode, intensity=mu.intensity,
            vocal_filter=mu.vocal_filter, bass_focus=mu.bass_focus, base=mu.base,
            sensitivity=mu.sensitivity, release=mu.release,
            beat_flash=mu.beat_flash, warmth=mu.warmth,
        )
        t, m = self.tuning, self.mapping
        config.set_device(
            "screensync", area=self.area_name, zones=f"{m.cols}x{m.rows}",
            blend=m.blend, mapping=m.mode, flip_y=m.flip_y, spread=m.spread,
            fps=self.fps,
            gamma=t.gamma, saturation=t.saturation,
            brightness=t.brightness, smoothing=t.smoothing,
            on_exit=self.on_exit, exit_mirek=self.exit_mirek,
            exit_brightness=self.exit_brightness,
        )
        self.set_status(f"saved to {config.PATH}")

    def all_off(self) -> None:
        with self.lock:
            groups = [r.light for r in self.rows if r.light and r.light.is_group]
        for group in groups:
            self.run_write(self.bridge.set_on, group, False)

    # -- screen sync -------------------------------------------------------- #

    def restart_sync(self) -> None:
        """Stop and start again, without the neutral-white step in between."""
        def worker() -> None:
            self.sync_stop.set()
            thread = self.sync_thread
            if thread:
                thread.join(timeout=5.0)
            self.sync_thread = None
            self.start_sync()
        threading.Thread(target=worker, daemon=True).start()

    def toggle_sync(self) -> None:
        self.screen_on = not (self.screen_on and self.streaming())
        self.apply_sync()

    def toggle_music(self) -> None:
        self.music_on = not (self.music_on and self.streaming())
        self.apply_sync()

    def apply_sync(self) -> None:
        """Bring the stream in line with the two switches. Switching between
        screen and warm white restarts it without the neutral-white step."""
        if self.screen_on or self.music_on:
            self.restart_sync()
        else:
            threading.Thread(target=self.stop_sync, daemon=True).start()

    def stop_sync(self) -> None:
        self.sync_stop.set()
        thread = self.sync_thread
        if thread:
            thread.join(timeout=5.0)
        self.sync_thread = None
        self.screen_on = self.music_on = False
        self.set_status("sync stopped")
        self.rest_lights()

    def start_sync(self) -> None:
        from . import entertainment as ent
        if not (self.screen_on or self.music_on):
            # Called from paths that mean "screen" (repick, restart while
            # streaming the screen); nothing chosen means screen.
            self.screen_on = True
        if not self.screen_on:
            return self.start_music_only()
        from .capture import ScreenCapture

        cfg = config.load()
        clientkey = (cfg.get("bridge") or {}).get("clientkey")
        if not clientkey:
            self.set_status("no client key stored. Run 'huesync pair' again.")
            return
        self.sync_stop.clear()
        pick = self.sync_pick
        self.sync_pick = False

        def on_frame(grid, colors, channels, mapping) -> None:
            with self.lock:
                self.live = Live(grid, colors, channels, mapping.cols, mapping.rows)

        def worker() -> None:
            try:
                area = ent.find_area(self.bridge, self.area_name)
                cap = ScreenCapture(
                    fps=self.fps,
                    grid=(max(64, self.mapping.cols * 12),
                          max(36, self.mapping.rows * 12)),
                    restore_token=None if pick else (
                        cfg.get("capture") or {}).get("restore_token"),
                    on_restore_token=lambda tok: config.set_device(
                        "capture", restore_token=tok),
                )
                self.set_status("starting capture")
                with cap:
                    if cap.layout:
                        first = cap.layout[0]
                        self.capture_geometry = (
                            f"{first['w']}×{first['h']}"
                            f"+{first['x']}+{first['y']}"
                        )
                    self.set_status(f"streaming to {area.name}")
                    if self.music_on:
                        from .audio import AudioCapture
                        with AudioCapture() as audio:
                            ss.run(
                                self.bridge, clientkey, area, cap,
                                tuning=self.tuning, mapping=self.mapping,
                                fps=self.fps, stop=self.sync_stop.is_set,
                                on_frame=on_frame,
                                modulate=self.new_music_mod(audio, area),
                            )
                    else:
                        ss.run(
                            self.bridge, clientkey, area, cap,
                            tuning=self.tuning, mapping=self.mapping,
                            fps=self.fps, stop=self.sync_stop.is_set,
                            on_frame=on_frame,
                        )
            except Exception as exc:
                self.screen_on = self.music_on = False
                self.set_status(f"screen sync failed: {exc}")
            finally:
                self.music_mod = None
                with self.lock:
                    self.live = Live()

        self.sync_thread = threading.Thread(target=worker, daemon=True)
        self.sync_thread.start()

    def new_music_mod(self, audio, area) -> "aus.MusicModulator":
        from . import entertainment as ent
        self.music_mod = aus.MusicModulator(
            audio, ent.channel_positions(self.bridge, area.id), self.music)
        return self.music_mod

    def start_music_only(self) -> None:
        """No screen: neutral warm white, brightness from the music."""
        from . import entertainment as ent
        from .audio import AudioCapture

        clientkey = (config.load().get("bridge") or {}).get("clientkey")
        if not clientkey:
            self.set_status("no client key stored. Run 'huesync pair' again.")
            return
        self.sync_stop.clear()

        def on_tick(_reading, colors) -> None:
            with self.lock:
                self.live = Live([], colors, self.live.channels or [], 0, 0)

        def worker() -> None:
            try:
                area = ent.find_area(self.bridge, self.area_name)
                with self.lock:
                    self.live = Live([], [], sorted(self.positions), 0, 0)
                with AudioCapture() as audio:
                    self.set_status(f"music to {area.name} in warm white")
                    aus.run(self.bridge, clientkey, area, audio,
                            tuning=self.music, fps=self.fps,
                            stop=self.sync_stop.is_set, on_tick=on_tick,
                            modulator=self.new_music_mod(audio, area))
            except Exception as exc:
                self.screen_on = self.music_on = False
                self.set_status(f"music sync failed: {exc}")
            finally:
                self.music_mod = None
                with self.lock:
                    self.live = Live()

        self.sync_thread = threading.Thread(target=worker, daemon=True)
        self.sync_thread.start()

    # -- colour ------------------------------------------------------------- #

    def swatch_attr(self, rgb16) -> int:
        """Colour pair with `rgb16` as background, allocated on first use."""
        if not curses.has_colors():
            return curses.A_REVERSE
        index = palette.swatch(*rgb16, curses.COLORS)
        pair = self._swatch_pairs.get(index)
        if pair is None:
            if self._next_pair >= min(curses.COLOR_PAIRS, 240):
                return curses.A_REVERSE  # out of pairs, still legible
            pair = self._next_pair
            foreground = curses.COLOR_BLACK if palette.luminance(*rgb16) > 0.45 else 7
            try:
                curses.init_pair(pair, foreground, index)
            except curses.error:
                return curses.A_REVERSE
            self._next_pair += 1
            self._swatch_pairs[index] = pair
        return curses.color_pair(pair)

    @staticmethod
    def role(name: int) -> int:
        return curses.color_pair(name) if curses.has_colors() else curses.A_NORMAL

    # -- drawing ------------------------------------------------------------ #

    def draw(self, scr) -> None:
        scr.erase()
        height, width = scr.getmaxyx()
        if height < 8 or width < 30:
            scr.addnstr(0, 0, "window too small", max(0, width - 1))
            scr.noutrefresh()
            curses.doupdate()
            return
        with self.lock:
            rows, cursor, status = list(self.rows), self.cursor, self.status
            live, warnings = self.live, list(self.warnings)
            version, ready = self.layout_version, self.ready
        if version != self._painted_version:
            scr.clearok(True)
            self._painted_version = version

        if not ready:
            self.draw_connecting(scr, height, width)
            return

        self.draw_header(scr, width)
        left = min(LEFT_WIDTH, max(24, width - 30))
        top, bottom = 2, height - 3
        self.draw_rows(scr, rows, cursor, top, bottom, left)
        if width > left + 20:
            current = rows[cursor] if rows and cursor < len(rows) else None
            if current is not None and current.section == "music":
                self.draw_music(scr, top, bottom, left + 2, width - left - 3)
            else:
                self.draw_room(scr, top, bottom, left + 2, width - left - 3, live)
        self.draw_footer(scr, height, width, rows, cursor, status, warnings)
        scr.noutrefresh()
        curses.doupdate()

    def draw_connecting(self, scr, height: int, width: int) -> None:
        """Shown until the bridge answers, so the layout never visibly reflows."""
        message = f"Reading lights from the bridge at {self.bridge.ip}"
        scr.addnstr(max(0, height // 2 - 1), max(1, (width - len(spaced("HUESYNC"))) // 2),
                    spaced("HUESYNC"), width - 2, curses.A_BOLD)
        scr.addnstr(height // 2 + 1, max(1, (width - len(message)) // 2),
                    message, width - 2, self.role(ROLE_MUTED))
        scr.noutrefresh()
        curses.doupdate()

    def draw_header(self, scr, width: int) -> None:
        brand = spaced("HUESYNC")
        self.cpu.sample()
        right = f"{self.cpu.format()}  ·  bridge {self.bridge.ip}"
        scr.addnstr(0, 1, brand, width - 2, curses.A_BOLD)
        if width > len(brand) + len(right) + 6:
            scr.addnstr(0, width - len(right) - 2, right, len(right),
                        self.role(ROLE_MUTED))
        scr.addnstr(1, 1, "─" * max(0, width - 2), width - 2, self.role(ROLE_RULE))

    @staticmethod
    def blank(scr, y: int, x: int, width: int) -> None:
        """Clear a span before writing it.

        Writing only the new text and trusting the diff is what lets a long
        value from a previous frame survive next to a short one.
        """
        if width > 0:
            try:
                scr.addnstr(y, x, " " * width, width)
            except curses.error:
                pass

    def draw_rows(self, scr, rows, cursor, top, bottom, width) -> None:
        visible = bottom - top
        if visible <= 0:
            return
        start = max(0, min(cursor - visible // 2, len(rows) - visible))
        y = top
        for index in range(start, len(rows)):
            if y >= bottom:
                break
            row = rows[index]
            if row.is_header:
                if y > top:
                    self.blank(scr, y, 1, width - 2)
                    y += 1
                if y >= bottom:
                    break
                self.blank(scr, y, 1, width - 2)
                self.draw_section_head(scr, y, row, width)
                y += 1
                continue

            selected = index == cursor
            attr = curses.A_REVERSE if selected else curses.A_NORMAL
            self.blank(scr, y, 1, width - 2)
            accent = SECTION_ROLE.get(row.section)
            if accent:
                scr.addnstr(y, 1, STRIPE, 1, self.role(accent))
            marker = ">" if selected else " "
            label = row.label[: VALUE_COL - 5]   # keep a gap before the value
            scr.addnstr(y, 2, f"{marker} {label}".ljust(width - 3), width - 3, attr)

            if row.light is not None:
                self.draw_light_value(scr, y, row.light, width, selected)
            elif row.value is not None:
                text = str(row.value())
                if selected:
                    value_attr = attr
                elif self.row_live(row):
                    value_attr = self.role(ROLE_LIVE) | curses.A_BOLD
                else:
                    value_attr = curses.A_BOLD
                scr.addnstr(y, VALUE_COL, text[: width - VALUE_COL - 1],
                            max(1, width - VALUE_COL - 1), value_attr)
            y += 1

    def section_on(self, section: str) -> bool:
        if not self.streaming():
            return False
        return {"screen": self.screen_on, "music": self.music_on}.get(section, False)

    def row_live(self, row: Row) -> bool:
        return row.key in ("sync", "music") and self.section_on(row.section)

    def draw_section_head(self, scr, y: int, row: Row, width: int) -> None:
        """Spaced name, then a rule in the section's accent to the column edge,
        ending in the sync's state: `S C R E E N  S Y N C ───── on`."""
        accent = SECTION_ROLE.get(row.section)
        colour = self.role(accent) if accent else self.role(ROLE_LABEL)
        name = spaced(row.label.upper())
        scr.addnstr(y, 1, name, width - 2, colour | curses.A_BOLD)
        if not accent:
            return
        state = "on" if self.section_on(row.section) else "off"
        rule = width - 2 - len(name) - len(state) - 3
        if rule < 2:
            return
        x = 1 + len(name) + 1
        scr.addnstr(y, x, "─" * rule, rule, colour)
        scr.addnstr(y, x + rule + 1, state, len(state),
                    (self.role(ROLE_LIVE) | curses.A_BOLD) if state == "on"
                    else self.role(ROLE_MUTED))

    def draw_light_value(self, scr, y, light: Light, width: int, selected: bool) -> None:
        attr = curses.A_REVERSE if selected else curses.A_NORMAL
        if not light.on:
            scr.addnstr(y, VALUE_COL, "off", 3,
                        attr if selected else self.role(ROLE_MUTED))
            return
        bar_width = max(4, min(10, width - VALUE_COL - 8))
        filled = int(round(bar_width * light.brightness / 100))
        bar = "█" * filled + "·" * (bar_width - filled)
        scr.addnstr(y, VALUE_COL, f"{bar} {light.brightness:3.0f}%",
                    max(1, width - VALUE_COL - 1), attr)

    def draw_room(self, scr, top, bottom, x, width, live: Live) -> None:
        if width < 20 or bottom - top < 8:
            return
        for line in range(top, bottom):
            self.blank(scr, line, x, width)
        scr.addnstr(top, x, spaced("WHAT YOUR ROOM SEES")[:width], width,
                    self.role(ROLE_LABEL) | curses.A_BOLD)

        cols = live.cols or self.mapping.cols
        rows = live.rows or self.mapping.rows
        y = top + 2
        scr.addnstr(y, x, f"screen · {cols}×{rows} zones"[:width], width,
                    self.role(ROLE_MUTED))
        y += 1

        cell = max(1, min(6, (width - 4) // max(1, cols)))
        strip = cell * cols
        scr.addnstr(y, x, "┌" + "─" * strip + "┐", width, self.role(ROLE_RULE))
        y += 1
        for row_index in range(rows):
            if y >= bottom - 3:
                break
            scr.addnstr(y, x, "│", 1, self.role(ROLE_RULE))
            for col in range(cols):
                zone = row_index * cols + col
                if live.grid and zone < len(live.grid):
                    r, g, b = live.grid[zone]
                    rgb16 = (int(r * 257), int(g * 257), int(b * 257))
                    scr.addnstr(y, x + 1 + col * cell, " " * cell, cell,
                                self.swatch_attr(rgb16))
                else:
                    scr.addnstr(y, x + 1 + col * cell, "·" * cell, cell,
                                self.role(ROLE_RULE))
            scr.addnstr(y, x + 1 + strip, "│", 1, self.role(ROLE_RULE))
            y += 1
        scr.addnstr(y, x, "└" + "─" * strip + "┘", width, self.role(ROLE_RULE))
        y += 1

        with self.lock:
            positions = dict(self.positions)
            names = dict(self.names)
        if not positions:
            scr.addnstr(y + 1, x, "This area has no lamps yet."[:width], width,
                        self.role(ROLE_MUTED))
            return

        # Markers show where each lamp *samples*, which is its room position
        # scaled by the spread -- not the room position itself.
        centers = zones.sample_centers(positions, self.mapping.spread)
        marks = [" "] * (strip + 2)
        for _channel, (px, _py) in centers.items():
            slot = int(round((px + 1.0) / 2.0 * (strip - 1)))
            marks[1 + max(0, min(strip - 1, slot))] = "▲"
        scr.addnstr(y, x, "".join(marks)[:width], width, self.role(ROLE_LIVE))
        y += 1
        caption = (f"▲ centre · shading below = window "
                   f"({self.mapping.blend:.2f} zones)")
        scr.addnstr(y, x, caption[:width], width, self.role(ROLE_MUTED))
        y += 2

        weights = self.sample_weights(positions)
        for channel in sorted(positions):
            if y + 2 >= bottom:
                break
            px, py = positions[channel]
            sx, _sy = centers[channel]
            name = names.get(channel, f"channel {channel}")
            scr.addnstr(y, x, name[: max(1, width - 6)], width, curses.A_BOLD)
            if live.colors and channel in live.channels:
                rgb = live.colors[live.channels.index(channel)]
                if width > 6:
                    scr.addnstr(y, x + width - 4, "   ", 3, self.swatch_attr(rgb))
                detail = (f"room {px:+.2f}  samples {sx:+.2f}   "
                          f"{max(rgb) / 65535 * 100:.0f}% of full")
            else:
                detail = f"room {px:+.2f}  samples {sx:+.2f}"
            # One character per zone would not line up under the strip, which
            # is `cell` columns per zone -- stretch it so each shade sits
            # directly below the zone it refers to.
            profile = "".join(
                shade * cell
                for shade in zones.weight_profile(weights.get(channel, []))
            )
            scr.addnstr(y + 1, x + 1, profile[:max(0, width - 2)],
                        max(0, width - 2), self.role(ROLE_LIVE))
            scr.addnstr(y + 2, x, detail[:width], width, self.role(ROLE_MUTED))
            y += 3

    # -- music panel -------------------------------------------------------- #

    BLOCKS = " ▁▂▃▄▅▆▇█"

    def draw_music(self, scr, top, bottom, x, width) -> None:
        """What the music does to the lamps, while the cursor is on a music
        setting: the recent wave split into the part that drives the lamps
        and the part that does not, the beats, and -- large, zoomed in on the
        range actually used -- the brightness sent."""
        if width < 24 or bottom - top < 10:
            return
        for line in range(top, bottom):
            self.blank(scr, line, x, width)
        accent = self.role(ROLE_MUSIC)
        muted = self.role(ROLE_MUTED)
        scr.addnstr(top, x, spaced("WHAT THE MUSIC DRIVES")[:width], width,
                    accent | curses.A_BOLD)
        mod = self.music_mod
        if mod is None or not mod.scope.history:
            scr.addnstr(top + 2, x, "Music sync is off. Switch it on to see "
                        "the wave and what the lamps take from it."[:width],
                        width, muted)
            return
        t = self.music
        axis_w = 5                       # "100%" plus a gap
        gx = x + axis_w                  # both graphs share this x, so a beat
        cols = width - axis_w - 1        # sits right above its light column
        history = list(mod.scope.history)[-cols:]
        n = len(history)
        gx += cols - n                   # newest frame at the right edge
        seconds = n / max(1, self.fps)
        free = bottom - top - 2
        wave_h = max(2, min(5, free // 5))
        light_h = max(4, free - wave_h - 7)
        y = top + 2

        # wave: loudest sample per frame, scaled to the loudest on screen
        silent = history[-1].silent
        scr.addnstr(y, x, (f"wave · last {seconds:.0f} s"
                           + ("  ·  silent" if silent else ""))[:width], width, muted)
        y += 1
        loudest = max((f.peak for f in history), default=0.0) or 1.0
        for row in range(wave_h):
            level_lo = (wave_h - 1 - row) / wave_h   # bottom of this cell
            mid = level_lo + 0.5 / wave_h
            for i, f in enumerate(history):
                h = f.peak / loudest
                ch = self.cell(h, level_lo, wave_h)
                if ch == " ":
                    continue
                # Stacked bottom-up: driving part, weighted part, the rest.
                if mid <= h * f.drives:
                    attr = accent | curses.A_BOLD
                elif mid <= h * (f.drives + f.weighs):
                    attr = accent
                else:
                    attr = self.role(ROLE_RULE)
                scr.addnstr(y + row, gx + i, ch, 1, attr)
        y += wave_h
        legend = [("█", accent | curses.A_BOLD, " drives  ")]
        if t.mode != "spectrum":
            legend.append(("█", accent, " counts less  "))
        legend.append(("█", self.role(ROLE_RULE), " ignored or filtered out"))
        cx = x
        for sym, attr, text in legend:
            if cx + 1 + len(text) > x + width:
                break
            scr.addnstr(y, cx, sym, 1, attr)
            scr.addnstr(y, cx + 1, text, len(text), muted)
            cx += 1 + len(text)
        y += 2

        # light sent, zoomed to what was used so small steps stay visible
        lo, hi = aus.swing(t)
        seen = [f.light for f in history]
        s_lo, s_hi = min(seen), max(seen)
        scr.addnstr(y, x, (f"light sent · now {seen[-1] * 100:.0f}% · "
                           f"{s_lo * 100:.0f}–{s_hi * 100:.0f}% seen · "
                           f"swing {lo * 100:.0f}–{hi * 100:.0f}%")[:width],
                    width, muted)
        y += 1
        beats = "".join("▾" if f.beat else " " for f in history)
        scr.addnstr(y, gx, beats, n, self.role(ROLE_LIVE) | curses.A_BOLD)
        y += 1
        v_lo, v_hi = self.light_scale(s_lo, s_hi)
        span = v_hi - v_lo
        base_row = None
        if v_lo < t.base < v_hi:
            base_row = light_h - 1 - int((t.base - v_lo) / span * light_h)
        labels = self.light_ticks(v_lo, v_hi, light_h)
        if base_row is not None:
            labels[base_row] = t.base
        for row in range(light_h):
            level_lo = (light_h - 1 - row) / light_h
            if row in labels:
                scr.addnstr(y + row, x, f"{labels[row] * 100:3.0f}%", 4, muted)
            for i, f in enumerate(history):
                ch = self.cell((f.light - v_lo) / span, level_lo, light_h)
                if ch != " ":
                    scr.addnstr(y + row, gx + i, ch, 1, self.role(ROLE_LIVE))
                elif row == base_row:
                    scr.addnstr(y + row, gx + i, "┄", 1, self.role(ROLE_RULE))
        y += light_h
        if y < bottom:
            scr.addnstr(y, x, ("┄ base  ·  scale follows the range seen"
                               )[:width], width, muted)

    @staticmethod
    def light_ticks(v_lo: float, v_hi: float, rows: int) -> dict[int, float]:
        """Axis labels for the light graph: every 5 % (or 10 %, 20 % when
        rows are scarce) at the row whose bar first reaches it, two rows
        apart at least."""
        span = v_hi - v_lo
        for step in (0.05, 0.10, 0.20, 0.50):
            if span / step * 2 <= rows:
                break
        out: dict[int, float] = {}
        k = math.ceil(v_lo / step - 1e-9)
        while k * step <= v_hi + 1e-9:
            value = k * step
            row = rows - 1 - min(rows - 1, int((value - v_lo) / span * rows))
            if all(abs(row - other) >= 2 for other in out):
                out[row] = value
            k += 1
        return out

    @staticmethod
    def light_scale(s_lo: float, s_hi: float) -> tuple[float, float]:
        """Graph range around the brightness seen: at least 10 points tall,
        padded a little, on whole 5 % steps, inside 0..100 %."""
        mid = (s_lo + s_hi) / 2
        half = max(0.05, (s_hi - s_lo) / 2 * 1.15)
        lo = max(0.0, math.floor((mid - half) * 20 + 1e-9) / 20)
        hi = min(1.0, math.ceil((mid + half) * 20 - 1e-9) / 20)
        if hi - lo < 0.1:
            hi, lo = (min(1.0, lo + 0.1), lo) if lo + 0.1 <= 1.0 else (1.0, 0.9)
        return lo, hi

    def cell(self, value: float, level_lo: float, rows: int) -> str:
        """Block character for one cell of a bar `value` (0..1) tall, the cell
        covering level_lo .. level_lo + 1/rows."""
        fill = (value - level_lo) * rows
        if fill <= 0:
            return " "
        return self.BLOCKS[max(1, min(8, int(round(fill * 8))))]

    def sample_weights(self, positions) -> dict[int, list[float]]:
        """Per-channel zone weights, rebuilt only when the mapping changes."""
        key = ss._mapping_key(self.mapping) + (tuple(sorted(positions.items())),)
        if getattr(self, "_weights_key", None) != key:
            self._weights_key = key
            self._weights = zones.channel_weights(
                positions, self.mapping.cols, self.mapping.rows,
                blend=self.mapping.blend, mode=self.mapping.mode,
                flip_y=self.mapping.flip_y, spread=self.mapping.spread,
            )
        return self._weights

    def draw_footer(self, scr, height, width, rows, cursor, status, warnings) -> None:
        scr.addnstr(height - 3, 1, "─" * max(0, width - 2), width - 2,
                    self.role(ROLE_RULE))
        row = rows[cursor] if rows and cursor < len(rows) else None

        if warnings and row is not None and row.key in ("cols", "rows", "blend"):
            message, attr = warnings[0], self.role(ROLE_WARN)
        elif row is not None and row.hint:
            message, attr = row.hint, curses.A_NORMAL
        else:
            message, attr = status, curses.A_NORMAL
        scr.addnstr(height - 2, 1, message[: width - 2], width - 2, attr)
        scr.addnstr(height - 1, 1, self.key_hint(row)[: width - 2], width - 2,
                    self.role(ROLE_MUTED))

    def key_hint(self, row: Row | None) -> str:
        parts = ["↑↓ move"]
        if row is not None:
            if row.light is not None:
                parts += ["space on/off", "←→ brightness", "0-9 set", "[ ] warmth"]
            else:
                if row.adjust is not None:
                    parts.append("←→ change")
                if row.activate is not None:
                    toggle = row.key in ("sync", "music")
                    stop = toggle and self.section_on(row.section)
                    parts.append("enter " + ("stop" if stop else "start"
                                             if toggle else "do it"))
        parts += ["a all off", "r reload", "q quit"]
        return " · ".join(parts)

    # -- loop ---------------------------------------------------------------- #

    def setup_colors(self) -> None:
        if not curses.has_colors():
            return
        curses.start_color()
        try:
            curses.use_default_colors()
            background = -1
        except curses.error:
            background = curses.COLOR_BLACK
        for role, (rich, basic) in _ROLE_FG.items():
            foreground = rich if curses.COLORS >= 256 else basic
            try:
                curses.init_pair(role, foreground, background)
            except curses.error:
                pass

    def handle(self, key: int) -> bool:
        """Returns False when the UI should quit."""
        row = self.current()
        # Quit on q only. ESC used to be bound here, which meant any escape
        # sequence that failed to decode as a single key -- an arrow, a
        # function key -- closed the UI instead of doing nothing.
        if key in (ord("q"), ord("Q")):
            return False
        if key in (curses.KEY_DOWN, ord("j")):
            self.move(+1)
        elif key in (curses.KEY_UP, ord("k")):
            self.move(-1)
        elif key in (curses.KEY_RIGHT, ord("l")):
            self.adjust_row(row, +1, 5)
        elif key in (curses.KEY_LEFT, ord("h")):
            self.adjust_row(row, -1, -5)
        elif key in (curses.KEY_SRIGHT, ord("L")):
            self.adjust_row(row, +5, 20)
        elif key in (curses.KEY_SLEFT, ord("H")):
            self.adjust_row(row, -5, -20)
        elif key in (curses.KEY_ENTER, 10, 13, ord(" ")):
            if row is None:
                return True
            if row.light is not None:
                self.toggle_light(row.light)
            elif row.activate is not None:
                row.activate()
        elif ord("0") <= key <= ord("9") and row is not None and row.light is not None:
            percent = 100.0 if key == ord("0") else (key - ord("0")) * 10.0
            row.light.brightness, row.light.on = percent, True
            self.run_write(self.bridge.set_brightness, row.light, percent)
        elif key in (ord("["), ord("]")) and row is not None and row.light is not None:
            self.nudge_warmth(row.light, 25 if key == ord("]") else -25)
        elif key == ord("a"):
            self.all_off()
        elif key == ord("r"):
            threading.Thread(target=self.reload, daemon=True).start()
        return True

    def adjust_row(self, row: Row | None, step: int, light_step: float) -> None:
        if row is None:
            return
        if row.light is not None:
            target = max(0.0, min(100.0, row.light.brightness + light_step))
            row.light.brightness, row.light.on = target, target > 0
            self.run_write(self.bridge.set_brightness, row.light, target)
        elif row.adjust is not None:
            row.adjust(step)

    def toggle_light(self, light: Light) -> None:
        light.on = not light.on
        self.run_write(self.bridge.set_on, light, light.on)

    def nudge_warmth(self, light: Light, delta: int) -> None:
        if light.is_group or light.mirek is None:
            self.set_status("this item has no colour temperature")
            return
        self.run_write(self.bridge.set_mirek, light, light.mirek + delta)

    def loop(self, scr) -> None:
        curses.curs_set(0)
        self.setup_colors()
        scr.keypad(True)
        try:
            curses.set_escdelay(25)  # don't sit on a lone ESC for a second
        except (AttributeError, curses.error):
            pass
        curses.halfdelay(max(1, int(TICK_SEC * 10)))

        self.build_rows()
        threading.Thread(target=self.reload, daemon=True).start()
        threading.Thread(target=self._poller, daemon=True).start()

        while True:
            self.draw(scr)
            try:
                key = scr.getch()
            except KeyboardInterrupt:
                break
            if key in (-1, curses.KEY_RESIZE):
                continue
            if not self.handle(key):
                break

        was_streaming = self.streaming()
        self.sync_stop.set()
        thread = self.sync_thread
        if thread:
            thread.join(timeout=5.0)
        self.sync_thread = None
        self.stop.set()
        if was_streaming:
            self.rest_lights()


def main() -> int:
    # ncurses needs the locale set before it can place multibyte glyphs (the
    # box drawing, the bars, the markers). Without it the cursor accounting
    # drifts and rows overprint each other.
    locale.setlocale(locale.LC_ALL, "")
    br = config.load().get("bridge") or {}
    if not (br.get("ip") and br.get("key")):
        print("No bridge paired yet. Run: huesync pair")
        return 1
    app = App(Bridge(br["ip"], br["key"]))
    curses.wrapper(app.loop)
    return 0
