"""Philips Hue für die App – ohne Oberfläche. Baut auf dem Paket `huesync` auf.

Lädt Lampen, Räume/Zonen und Szenen und steuert Bildschirm- und Musik-Sync genau so,
wie es die Terminal-Oberfläche (huesync/tui.py) tut: dieselben Einstellungen aus
~/.config/huesync/config.json, dieselben Tuning-/Mapping-Objekte, die der Stream jedes
Bild neu liest – Änderungen wirken also sofort, ohne Neustart.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from huesync import audiosync as aus
from huesync import config
from huesync import entertainment as ent
from huesync import screensync as ss
from huesync.bridge import Bridge, Light
from huesync.http import request

# wie huesync/tui.py
DEFAULTS = {
    "area": "Monitor", "zones": "8x1", "blend": 1.0, "mapping": "weighted",
    "flip_y": False, "spread": 1.0, "fps": 25, "gamma": 1.0, "saturation": 1.35,
    "brightness": 1.0, "smoothing": 0.6, "on_exit": "warm",
    "exit_mirek": 370, "exit_brightness": 50.0,
}
EXIT_CHOICES = {"warm": "Warmweiß", "off": "Ausschalten", "keep": "Letzte Farbe lassen"}
MUSIC_FIELDS = ("mode", "intensity", "vocal_filter", "bass_focus", "base",
                "sensitivity", "release", "beat_flash", "warmth")


@dataclass
class Room:
    """Raum oder Zone mit seinen Lampen und Szenen."""
    group: Light
    kind: str                      # room | zone
    lights: list[Light] = field(default_factory=list)
    scenes: list[tuple[str, str]] = field(default_factory=list)   # (id, Name)


@dataclass
class Live:
    """Was gerade gestreamt wird – für die Raumleiste."""
    grid: list = field(default_factory=list)        # Zonenfarben (8 bit) zeilenweise
    colors: list = field(default_factory=list)      # gesendete Farben (16 bit) je Kanal
    channels: list = field(default_factory=list)
    cols: int = 0
    rows: int = 0


def bridge_from_config() -> tuple[Bridge | None, dict]:
    b = config.load().get("bridge") or {}
    if b.get("ip") and b.get("key"):
        return Bridge(b["ip"], b["key"]), b
    return None, b


def bridge_info(ip: str) -> dict:
    """Öffentliche Angaben der Bridge (ohne Schlüssel lesbar): Name, Modell, Firmware."""
    try:
        r = request("GET", f"https://{ip}/api/config", timeout=3)
        return r if isinstance(r, dict) else {}
    except Exception:
        return {}


def load_rooms(bridge: Bridge) -> tuple[list[Room], list[Light]]:
    """Räume/Zonen mit ihren Lampen und Szenen; dazu Lampen, die in keinem Raum stehen."""
    lights = {l.id: l for l in bridge.lights()}
    owner = {}  # Gerät → Lampe (Räume listen Geräte, Zonen listen Lampen)
    for item in bridge._get("light"):
        owner[(item.get("owner") or {}).get("rid", "")] = item["id"]
    kinds = {}
    for kind in ("room", "zone"):
        for item in bridge._get(kind):
            for s in item.get("services", []):
                if s.get("rtype") == "grouped_light":
                    kinds[s["rid"]] = kind
    scenes: dict[str, list] = {}
    for sid, name, group in bridge.scenes():
        scenes.setdefault(group, []).append((sid, name))
    rooms, placed = [], set()
    for g in bridge.groups():
        member_ids = [owner.get(m, m) for m in g.members]
        members = [lights[i] for i in member_ids if i in lights]
        placed.update(l.id for l in members)
        rooms.append(Room(g, kinds.get(g.id, "room"), members, []))
    # Szenen hängen am Raum/an der Zone (nicht am grouped_light)
    group_rid = {}
    for kind in ("room", "zone"):
        for item in bridge._get(kind):
            for s in item.get("services", []):
                if s.get("rtype") == "grouped_light":
                    group_rid[s["rid"]] = item["id"]
    for r in rooms:
        r.scenes = sorted(scenes.get(group_rid.get(r.group.id, ""), []), key=lambda x: x[1].lower())
    rooms.sort(key=lambda r: (r.kind != "room", r.group.name.lower()))
    loose = sorted((l for l in lights.values() if l.id not in placed), key=lambda l: l.name.lower())
    return rooms, loose


class SyncEngine:
    """Bildschirm- und Musik-Sync. Läuft in einem eigenen Thread weiter, auch wenn das Fenster zu ist."""

    def __init__(self, bridge: Bridge, on_status) -> None:
        self.bridge = bridge
        self.on_status = on_status          # aus beliebigem Thread aufgerufen
        self.lock = threading.Lock()
        opts = {**DEFAULTS, **(config.load().get("screensync") or {})}
        cols, rows = ss.parse_zones(str(opts["zones"]))
        self.tuning = ss.Tuning(gamma=float(opts["gamma"]), saturation=float(opts["saturation"]),
                                brightness=float(opts["brightness"]), smoothing=float(opts["smoothing"]))
        self.mapping = ss.Mapping(cols=cols, rows=rows, blend=ss.blend_from_config(opts),
                                  mode=str(opts["mapping"]), flip_y=bool(opts["flip_y"]),
                                  spread=float(opts["spread"]))
        self.area_name = str(opts["area"])
        self.fps, _ = ss.clamp_fps(int(opts["fps"]))
        self.on_exit = str(opts["on_exit"]) if str(opts["on_exit"]) in EXIT_CHOICES else "warm"
        self.exit_mirek = int(opts["exit_mirek"])
        self.exit_brightness = float(opts["exit_brightness"])
        music = config.load().get("audiosync") or {}
        self.music = aus.AudioTuning()
        for name in MUSIC_FIELDS:
            if name in music:
                try:
                    value = aus.parse_intensity(music[name]) if name == "intensity" else music[name]
                    setattr(self.music, name, type(getattr(self.music, name))(value))
                except (TypeError, ValueError):
                    pass  # kaputter Eintrag → sicherer Standard
        self.screen_on = False
        self.music_on = False
        self.music_mod: aus.MusicModulator | None = None
        self.live = Live()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.pick = False
        self.capture_geometry = ""

    # ---------------------------------------------------- Zustand
    def streaming(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def status(self, text: str) -> None:
        self.on_status(text)

    def area_info(self) -> tuple[list, dict[int, tuple[float, float]], dict[int, str]]:
        """(Bereiche, Positionen, Namen) des gewählten Bereichs – blockiert (Netz)."""
        areas = ent.areas(self.bridge)
        area = next((a for a in areas if a.name.lower() == self.area_name.lower()), areas[0] if areas else None)
        if area is None:
            return areas, {}, {}
        self.area_name = area.name
        return areas, ent.channel_positions(self.bridge, area.id), ent.channel_names(self.bridge, area.id)

    # ---------------------------------------------------- Schalten
    def apply(self) -> None:
        """Stream an die beiden Schalter angleichen (aus beliebigem Thread)."""
        if self.screen_on or self.music_on:
            self.restart()
        else:
            threading.Thread(target=self.stop, daemon=True).start()

    def restart(self) -> None:
        def worker() -> None:
            self._join()
            self._start()
        threading.Thread(target=worker, daemon=True).start()

    def _join(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5.0)
        self.thread = None

    def stop(self, rest: bool = True) -> None:
        """Stream beenden und die Lampen in einen benutzbaren Zustand bringen (blockiert)."""
        was = self.streaming()
        self._join()
        self.screen_on = self.music_on = False
        if was and rest:
            self.rest_lights()
        elif was:
            self.status("Sync beendet")

    def rest_lights(self) -> None:
        """Wie in der TUI: erst nach dem Stream möglich, sonst überschreibt ihn das nächste Bild."""
        if self.on_exit == "keep":
            self.status("Sync beendet – Lampen behalten die letzte Farbe")
            return
        try:
            area = ent.find_area(self.bridge, self.area_name)
            ids = ent.area_light_ids(self.bridge, area.id)
            if self.on_exit == "off":
                for i in ids:
                    self.bridge._put(f"light/{i}", {"on": {"on": False}})
                self.status("Sync beendet – Lampen aus")
            else:
                self.bridge.rest_state(ids, mirek=self.exit_mirek, percent=self.exit_brightness)
                self.status(f"Sync beendet – Lampen in Warmweiß, {self.exit_brightness:.0f} %")
        except Exception as exc:
            self.status(f"Lampen konnten nicht zurückgesetzt werden: {exc}")

    def _start(self) -> None:
        clientkey = (config.load().get("bridge") or {}).get("clientkey")
        if not clientkey:
            self.screen_on = self.music_on = False
            self.status("Kein Entertainment-Schlüssel gespeichert – Bridge unter „Einrichtung“ neu koppeln.")
            return
        self.stop_event.clear()
        target = self._screen_worker if self.screen_on else self._music_worker
        self.thread = threading.Thread(target=target, args=(clientkey,), daemon=True)
        self.thread.start()

    def _new_music_mod(self, audio, area) -> aus.MusicModulator:
        self.music_mod = aus.MusicModulator(audio, ent.channel_positions(self.bridge, area.id), self.music)
        return self.music_mod

    def _screen_worker(self, clientkey: str) -> None:
        from huesync.capture import ScreenCapture
        cfg = config.load()
        pick, self.pick = self.pick, False

        def on_frame(grid, colors, channels, mapping) -> None:
            with self.lock:
                self.live = Live(grid, colors, channels, mapping.cols, mapping.rows)
        try:
            area = ent.find_area(self.bridge, self.area_name)
            cap = ScreenCapture(
                fps=self.fps,
                grid=(max(64, self.mapping.cols * 12), max(36, self.mapping.rows * 12)),
                restore_token=None if pick else (cfg.get("capture") or {}).get("restore_token"),
                on_restore_token=lambda tok: config.set_device("capture", restore_token=tok),
            )
            self.status("Bildschirmaufnahme startet – beim ersten Mal fragt KDE, welcher Bildschirm")
            with cap:
                if cap.layout:
                    f = cap.layout[0]
                    self.capture_geometry = f"{f['w']}×{f['h']}"
                self.status(f"Sync läuft auf „{area.name}“" + (" mit Musik" if self.music_on else ""))
                kwargs = dict(tuning=self.tuning, mapping=self.mapping, fps=self.fps,
                              stop=self.stop_event.is_set, on_frame=on_frame)
                if self.music_on:
                    from huesync.audio import AudioCapture
                    with AudioCapture() as audio:
                        ss.run(self.bridge, clientkey, area, cap, modulate=self._new_music_mod(audio, area), **kwargs)
                else:
                    ss.run(self.bridge, clientkey, area, cap, **kwargs)
        except Exception as exc:
            self.screen_on = self.music_on = False
            self.status(f"Bildschirm-Sync fehlgeschlagen: {exc}")
        finally:
            self.music_mod = None
            with self.lock:
                self.live = Live()

    def _music_worker(self, clientkey: str) -> None:
        from huesync.audio import AudioCapture

        def on_tick(_reading, colors) -> None:
            with self.lock:
                self.live = Live([], colors, self.live.channels, 0, 0)
        try:
            area = ent.find_area(self.bridge, self.area_name)
            with self.lock:
                self.live = Live([], [], sorted(ent.channel_positions(self.bridge, area.id)), 0, 0)
            with AudioCapture() as audio:
                self.status(f"Musik-Sync läuft auf „{area.name}“ in Warmweiß")
                aus.run(self.bridge, clientkey, area, audio, tuning=self.music, fps=self.fps,
                        stop=self.stop_event.is_set, on_tick=on_tick,
                        modulator=self._new_music_mod(audio, area))
        except Exception as exc:
            self.screen_on = self.music_on = False
            self.status(f"Musik-Sync fehlgeschlagen: {exc}")
        finally:
            self.music_mod = None
            with self.lock:
                self.live = Live()

    # ---------------------------------------------------- Speichern
    def save(self) -> None:
        """In ~/.config/huesync/config.json – gilt auch für huesync im Terminal."""
        m, t = self.mapping, self.tuning
        config.set_device("screensync", area=self.area_name, zones=f"{m.cols}x{m.rows}", blend=m.blend,
                          mapping=m.mode, flip_y=m.flip_y, spread=m.spread, fps=self.fps, gamma=t.gamma,
                          saturation=t.saturation, brightness=t.brightness, smoothing=t.smoothing,
                          on_exit=self.on_exit, exit_mirek=self.exit_mirek,
                          exit_brightness=self.exit_brightness)
        config.set_device("audiosync", **{n: getattr(self.music, n) for n in MUSIC_FIELDS})

    def snapshot(self) -> Live:
        with self.lock:
            return self.live

