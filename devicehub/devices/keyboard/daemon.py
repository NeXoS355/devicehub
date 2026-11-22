"""Dienst für die G- und M-Tasten der Logitech G710+.

Start:  python3 -m devicehub.devices.keyboard.daemon
Läuft als systemd-Benutzerdienst (devicehub-g710.service), unabhängig vom Fenster.

- schaltet ab, dass G1–G6 zusätzlich 1–6 senden (normale Tasten bleiben unberührt)
- M1–M3 wechseln das Profil, die LED zeigt es an
- MR nimmt ein Makro auf: MR → G-Taste wählen → tippen → MR speichert
- führt Belegungen aus (Tasten/Makros über ein virtuelles Eingabegerät, Programme)
- liest die Belegungen aus g710.json neu ein, sobald die App sie ändert
"""

from __future__ import annotations

import os
import select
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime

from evdev import InputDevice, UInput, ecodes

from . import g710

RECONNECT_S = 2.0


def log(msg: str) -> None:
    print(f"g710: {msg}", flush=True)


class MacroPlayer:
    """Spielt Tastenfolgen über uinput ab; je G-Taste höchstens ein laufendes Makro."""

    def __init__(self) -> None:
        codes = sorted(c for c, n in ecodes.KEY.items()
                       if c < 0x2FF and any(x.startswith("KEY_") for x in ([n] if isinstance(n, str) else n)))
        self.ui = UInput({ecodes.EV_KEY: codes}, name="devicehub-g710-macros")
        self.lock = threading.Lock()
        self.running: dict[str, threading.Event] = {}

    def _emit(self, code: int, down: bool) -> None:
        with self.lock:
            self.ui.write(ecodes.EV_KEY, code, 1 if down else 0)
            self.ui.syn()

    def _play_once(self, action: dict, stop: threading.Event, held: set[int]) -> None:
        use_delays = action.get("use_delays", True)
        fixed = action.get("fixed_delay", 30) / 1000
        for ev in action.get("events", []):
            if stop.is_set():
                return
            delay = ev.get("delay", 0) / 1000 if use_delays else fixed
            if delay > 0 and stop.wait(delay):
                return
            code = ecodes.ecodes.get(ev["code"])
            if code is None:
                continue
            self._emit(code, ev.get("down", True))
            (held.add if ev.get("down", True) else held.discard)(code)

    def start(self, gkey: str, action: dict) -> None:
        mode = action.get("mode", "once")
        if gkey in self.running:
            if mode == "toggle":  # zweiter Druck beendet die Wiederholung
                self.running[gkey].set()
            return
        stop = threading.Event()
        self.running[gkey] = stop

        def run():
            held: set[int] = set()
            try:
                while True:
                    self._play_once(action, stop, held)
                    if mode == "once" or stop.is_set():
                        break
                    if stop.wait(0.03):
                        break
            finally:
                for code in held:  # nie Tasten gedrückt zurücklassen
                    self._emit(code, False)
                self.running.pop(gkey, None)
        threading.Thread(target=run, daemon=True).start()

    def release(self, gkey: str) -> None:
        ev = self.running.get(gkey)
        if ev is not None:
            ev.set()

    def stop_all(self) -> None:
        for ev in list(self.running.values()):
            ev.set()

    def close(self) -> None:
        self.stop_all()
        time.sleep(0.1)
        self.ui.close()


class Daemon:
    def __init__(self) -> None:
        self.cfg = g710.load_config()
        self.cfg_mtime = g710.config_mtime()
        self.profile = self.cfg.get("start_profile", "M1")
        self.player = MacroPlayer()
        self.fd: int | None = None
        self.evdev_path: str | None = None
        self.prev = (0, 0)
        self.stop = False
        # Aufnahme: None | "target" (warte auf G-Taste) | "keys" (zeichne auf)
        self.rec_state: str | None = None
        self.rec_target: str | None = None
        self.rec_dev: InputDevice | None = None
        self.rec_events: list[dict] = []
        self.rec_last = 0.0

    # ---------------------------------------------------- Zustand
    def publish(self, connected: bool) -> None:
        g710.write_state(connected=connected, profile=self.profile, recording=self.rec_state,
                         target=self.rec_target)

    def leds(self) -> None:
        if self.fd is None:
            return
        mask = g710.M_BITS[self.profile] | (g710.M_BITS["MR"] if self.rec_state else 0)
        try:
            g710.set_leds(self.fd, mask)
        except OSError:
            pass

    # ---------------------------------------------------- Verbindung
    def connect(self) -> bool:
        hidraw, evdev_path = g710.find_interfaces()
        if not hidraw:
            return False
        try:
            self.fd = os.open(hidraw, os.O_RDWR | os.O_NONBLOCK)
            g710.set_mirroring(self.fd, False)
        except OSError as e:
            log(f"{hidraw} nicht nutzbar: {e}")
            self.disconnect()
            return False
        self.evdev_path = evdev_path
        self.prev = (0, 0)
        log(f"verbunden: {hidraw}, Profil {self.profile}")
        self.leds()
        self.publish(True)
        return True

    def disconnect(self, restore: bool = False) -> None:
        self.cancel_recording()
        self.player.stop_all()
        if self.fd is not None:
            if restore:  # Tastatur wieder im Werkszustand hinterlassen
                try:
                    g710.set_leds(self.fd, 0)
                    g710.set_mirroring(self.fd, True)
                except OSError:
                    pass
            os.close(self.fd)
        self.fd = None

    # ---------------------------------------------------- Tasten
    def on_report(self, data: bytes) -> None:
        if len(data) < 3 or data[0] != 3:
            return
        gbits, mbits = data[1] & 0x3F, data[2] & 0xF0
        pg, pm = self.prev
        self.prev = (gbits, mbits)
        for i, g in enumerate(g710.G_KEYS):
            bit = 1 << i
            if gbits & bit and not pg & bit:
                self.on_g(g, True)
            elif pg & bit and not gbits & bit:
                self.on_g(g, False)
        for name, bit in g710.M_BITS.items():
            if mbits & bit and not pm & bit:
                self.on_m(name)

    def on_m(self, name: str) -> None:
        if name == "MR":
            if self.rec_state is None:
                self.rec_state, self.rec_target = "target", None
                log("Aufnahme: G-Taste wählen")
            elif self.rec_state == "keys":
                self.finish_recording()
            else:
                self.cancel_recording()
        else:
            self.cancel_recording()
            self.profile = name
            log(f"Profil {name}")
        self.leds()
        self.publish(True)

    def on_g(self, g: str, down: bool) -> None:
        if self.rec_state == "target":
            if down:
                self.start_recording(g)
            return
        if self.rec_state == "keys":
            return
        action = self.cfg["profiles"].get(self.profile, {}).get(g)
        if not action:
            return
        if not down:
            if action.get("mode") == "hold":
                self.player.release(g)
            return
        if action.get("type") == "command":
            cmd = action.get("command", "").strip()
            if cmd:
                try:
                    subprocess.Popen(cmd if action.get("shell") else shlex.split(cmd), shell=bool(action.get("shell")),
                                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except (OSError, ValueError) as e:
                    log(f"{g}: Start fehlgeschlagen: {e}")
        else:
            self.player.start(g, action)

    # ---------------------------------------------------- Aufnahme (MR)
    def start_recording(self, g: str) -> None:
        if not self.evdev_path:
            log("Aufnahme nicht möglich: Tastatur-Eingabegerät fehlt")
            self.cancel_recording()
            return
        try:
            self.rec_dev = InputDevice(self.evdev_path)
        except OSError as e:
            log(f"Aufnahme nicht möglich: {e}")
            self.cancel_recording()
            return
        self.rec_state, self.rec_target = "keys", g
        self.rec_events, self.rec_last = [], 0.0
        log(f"Aufnahme für {g} läuft – MR beendet")
        self.publish(True)

    def on_record_event(self) -> None:
        try:
            for ev in self.rec_dev.read():
                if ev.type != ecodes.EV_KEY or ev.value == 2:
                    continue
                name = ecodes.KEY.get(ev.code)
                if isinstance(name, list):
                    name = name[0]
                if not name:
                    continue
                t = ev.timestamp()
                delay = 0 if not self.rec_events else int((t - self.rec_last) * 1000)
                self.rec_last = t
                self.rec_events.append({"code": name, "down": ev.value == 1, "delay": min(delay, 10_000)})
        except OSError:
            pass

    def finish_recording(self) -> None:
        g, events = self.rec_target, self._balanced(self.rec_events)
        self.close_rec_dev()
        self.rec_state = self.rec_target = None
        if not g or not events:
            log("Aufnahme leer – nichts gespeichert")
            return
        cfg = g710.load_config()
        cfg["profiles"].setdefault(self.profile, {})[g] = {
            "type": "keys", "mode": "once", "use_delays": True,
            "name": f"Aufgenommen {datetime.now():%d.%m. %H:%M}", "events": events,
        }
        g710.save_config(cfg)
        self.cfg, self.cfg_mtime = cfg, g710.config_mtime()
        log(f"Makro für {self.profile}/{g} gespeichert ({len(events)} Ereignisse)")

    @staticmethod
    def _balanced(events: list[dict]) -> list[dict]:
        """Loslassen ohne vorheriges Drücken entfernen (z. B. von MR selbst)."""
        down: set[str] = set()
        out = []
        for e in events:
            if e["down"]:
                down.add(e["code"])
            elif e["code"] not in down:
                continue
            else:
                down.discard(e["code"])
            out.append(e)
        out.extend({"code": c, "down": False, "delay": 10} for c in down)
        if out:
            out[0] = {**out[0], "delay": 0}
        return out

    def cancel_recording(self) -> None:
        if self.rec_state:
            log("Aufnahme abgebrochen")
        self.close_rec_dev()
        self.rec_state = self.rec_target = None

    def close_rec_dev(self) -> None:
        if self.rec_dev is not None:
            try:
                self.rec_dev.close()
            except OSError:
                pass
            self.rec_dev = None

    # ---------------------------------------------------- Hauptschleife
    def reload_if_changed(self) -> None:
        m = g710.config_mtime()
        if m != self.cfg_mtime:
            self.cfg, self.cfg_mtime = g710.load_config(), m
            log("Belegungen neu geladen")

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "stop", True))
        self.publish(False)
        while not self.stop:
            if self.fd is None:
                if not self.connect():
                    self.publish(False)
                    time.sleep(RECONNECT_S)
                    continue
            fds = [self.fd] + ([self.rec_dev.fd] if self.rec_dev else [])
            try:
                ready, _, _ = select.select(fds, [], [], 0.5)
            except (OSError, ValueError, InterruptedError):
                ready = []
            if self.fd in ready:
                try:
                    self.on_report(os.read(self.fd, 64))
                except OSError:
                    log("Tastatur getrennt")
                    self.disconnect()
                    self.publish(False)
                    continue
            if self.rec_dev is not None and self.rec_dev.fd in ready:
                self.on_record_event()
            self.reload_if_changed()
        self.disconnect(restore=True)
        self.player.close()
        try:
            g710.STATE_FILE.unlink()
        except OSError:
            pass
        log("beendet")


def main() -> int:
    from ...core.config import migrate_config_dir
    migrate_config_dir()  # falls der Dienst vor der App startet
    if not g710.CONFIG_FILE.exists():
        g710.save_config(g710.default_config())
    Daemon().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
