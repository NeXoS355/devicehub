"""Gamepads über evdev – Erkennung, Tasten, Akku, Vibration, Lightbar – ohne Oberfläche.

Am Gerät geprüft: Xbox One S Controller per USB (045e:02ea, Treiber xpad).
PlayStation (DualShock 4, DualSense, DualSense Edge über hid-playstation) nach
Kernel-Doku umgesetzt, noch nicht am Gerät geprüft.

Hinweis zur Belegung: xpad meldet die Taste X als BTN_X (= Code von BTN_NORTH) und
Y als BTN_Y (= BTN_WEST) – also vertauscht gegenüber der Linux-Gamepad-Norm, der
hid-playstation folgt. Deshalb werden Codes hier je Treiber auf Rollen abgebildet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from evdev import InputDevice, ecodes as e, ff, list_devices

FAMILIES = {0x045E: "xbox", 0x054C: "playstation"}

MODEL_NAMES = {
    (0x045E, 0x028E): "Xbox 360 Controller",
    (0x045E, 0x02D1): "Xbox One Controller",
    (0x045E, 0x02DD): "Xbox One Controller",
    (0x045E, 0x02EA): "Xbox One S Controller",
    (0x045E, 0x02E0): "Xbox One S Controller",
    (0x045E, 0x02FD): "Xbox One S Controller",
    (0x045E, 0x0B00): "Xbox Elite Controller Series 2",
    (0x045E, 0x0B05): "Xbox Elite Controller Series 2",
    (0x045E, 0x0B12): "Xbox Series X|S Controller",
    (0x045E, 0x0B13): "Xbox Series X|S Controller",
    (0x054C, 0x05C4): "DualShock 4",
    (0x054C, 0x09CC): "DualShock 4",
    (0x054C, 0x0CE6): "DualSense",
    (0x054C, 0x0DF2): "DualSense Edge",
}
DUALSHOCK4 = {0x05C4, 0x09CC}

# Rollen = Position am Controller, unabhängig von der Beschriftung
ROLE_CODES = {
    e.BTN_SOUTH: "south", e.BTN_EAST: "east", e.BTN_NORTH: "north", e.BTN_WEST: "west",
    e.BTN_TL: "lb", e.BTN_TR: "rb", e.BTN_TL2: "lt", e.BTN_TR2: "rt",
    e.BTN_SELECT: "select", e.BTN_START: "start", e.BTN_MODE: "mode",
    e.BTN_THUMBL: "ls", e.BTN_THUMBR: "rs",
    e.BTN_DPAD_UP: "up", e.BTN_DPAD_DOWN: "down", e.BTN_DPAD_LEFT: "left", e.BTN_DPAD_RIGHT: "right",
}
XPAD_SWAP = {e.BTN_NORTH: "west", e.BTN_WEST: "north"}  # siehe Moduldoku

LABELS = {
    "xbox": {"south": "A", "east": "B", "west": "X", "north": "Y", "lb": "LB", "rb": "RB",
             "lt": "LT", "rt": "RT", "select": "View", "start": "Menu", "mode": "Xbox",
             "ls": "LS", "rs": "RS"},
    "playstation": {"south": "✕", "east": "○", "west": "□", "north": "△", "lb": "L1", "rb": "R1",
                    "lt": "L2", "rt": "R2", "select": "Create", "start": "Options", "mode": "PS",
                    "ls": "L3", "rs": "R3"},
    "generic": {"south": "A", "east": "B", "west": "X", "north": "Y", "lb": "L", "rb": "R",
                "lt": "LT", "rt": "RT", "select": "Select", "start": "Start", "mode": "Home",
                "ls": "LS", "rs": "RS"},
}
FAMILY_NAMES = {"xbox": "Xbox", "playstation": "PlayStation", "generic": "Gamepad"}

_HID_DIR = re.compile(r"^[0-9A-F]{4}:[0-9A-F]{4}:[0-9A-F]{4}\.[0-9A-F]{4}$")


@dataclass
class Pad:
    path: str        # /dev/input/eventN
    name: str        # Anzeigename
    raw_name: str    # Name laut Treiber
    family: str      # xbox | playstation | generic
    vid: int
    pid: int
    bus: str         # USB | Bluetooth | …
    driver: str
    uniq: str        # meist MAC-Adresse (Bluetooth) oder leer
    sysfs: Path      # /sys/devices/…/inputN
    has_rumble: bool

    @property
    def usb_id(self) -> str:
        return f"{self.vid:04x}:{self.pid:04x}"

    @property
    def key(self) -> str:
        """Kennung zum Merken von Einstellungen je Controller."""
        return self.uniq or self.usb_id

    def labels(self) -> dict[str, str]:
        lab = dict(LABELS[self.family])
        if self.family == "playstation" and self.pid in DUALSHOCK4:
            lab["select"] = "Share"
        return lab


# ------------------------------------------------------------ Erkennung
def event_nodes() -> frozenset[str]:
    """Billiger Vergleichswert, um An- und Abstecken zu bemerken."""
    return frozenset(p.name for p in Path("/sys/class/input").glob("event*"))


def _driver(sysfs: Path) -> str:
    for p in (sysfs.parent, sysfs.parent.parent):
        drv = p / "driver"
        if drv.exists():
            return drv.resolve().name
    return "–"


def find_pads() -> list[Pad]:
    pads = []
    for path in list_devices():
        try:
            d = InputDevice(path)
        except OSError:
            continue
        try:
            caps = d.capabilities(absinfo=False)
            if e.BTN_SOUTH not in caps.get(e.EV_KEY, []) or e.ABS_X not in caps.get(e.EV_ABS, []):
                continue
            vid, pid = d.info.vendor, d.info.product
            sysfs = Path(f"/sys/class/input/{Path(path).name}/device").resolve()
            pads.append(Pad(
                path=path,
                name=MODEL_NAMES.get((vid, pid), d.name),
                raw_name=d.name,
                family=FAMILIES.get(vid, "generic"),
                vid=vid, pid=pid,
                bus={e.BUS_USB: "USB", e.BUS_BLUETOOTH: "Bluetooth"}.get(d.info.bustype, f"Bus {d.info.bustype}"),
                driver=_driver(sysfs),
                uniq=(d.uniq or "").strip(),
                sysfs=sysfs,
                has_rumble=e.FF_RUMBLE in caps.get(e.EV_FF, []),
            ))
        finally:
            d.close()
    return sorted(pads, key=lambda p: p.path)


def _ancestors(pad: Pad, depth: int = 4):
    p = pad.sysfs
    for _ in range(depth):
        yield p
        p = p.parent


def hid_dir(pad: Pad) -> Path | None:
    return next((p for p in _ancestors(pad) if _HID_DIR.match(p.name)), None)


# ------------------------------------------------------------ Akku
def battery(pad: Pad) -> tuple[int | None, bool] | None:
    """(Prozent oder None, lädt) – None, wenn der Controller keinen Akku meldet (z. B. Xbox per Kabel)."""
    for p in _ancestors(pad):
        for ps in sorted((p / "power_supply").glob("*")):
            try:
                status = (ps / "status").read_text().strip() if (ps / "status").exists() else ""
                level = int((ps / "capacity").read_text()) if (ps / "capacity").exists() else None
            except (OSError, ValueError):
                continue
            return level, status in ("Charging", "Full")
    return None


# ------------------------------------------------------------ Lightbar (PlayStation)
def lightbar_dir(pad: Pad) -> Path | None:
    h = hid_dir(pad)
    if h is None:
        return None
    return next(iter(sorted((h / "leds").glob("*:rgb:indicator"))), None)


def get_lightbar(led: Path) -> tuple[int, int, int] | None:
    try:
        r, g, b = (int(x) for x in (led / "multi_intensity").read_text().split()[:3])
        return r, g, b
    except (OSError, ValueError):
        return None


def set_lightbar(led: Path, rgb: tuple[int, int, int]) -> None:
    """Wirft PermissionError ohne udev-Regel (udev/71-peripherie-playstation.rules)."""
    (led / "multi_intensity").write_text(" ".join(str(int(c)) for c in rgb))
    (led / "brightness").write_text((led / "max_brightness").read_text().strip())


# ------------------------------------------------------------ Eingaben
class Reader:
    """Hält den aktuellen Zustand eines Controllers; drain() bei lesbarem fd aufrufen."""

    def __init__(self, pad: Pad) -> None:
        self.pad = pad
        self.dev = InputDevice(pad.path)
        caps = self.dev.capabilities(absinfo=False)
        self.abs_codes = list(caps.get(e.EV_ABS, []))
        self.ranges = {c: self.dev.absinfo(c) for c in self.abs_codes}
        self.roles = dict(ROLE_CODES)
        if pad.driver == "xpad":
            self.roles.update(XPAD_SWAP)
        self.keys: set[int] = set()
        self.abs: dict[int, int] = {}
        self.sync()

    @property
    def fd(self) -> int:
        return self.dev.fd

    def close(self) -> None:
        try:
            self.dev.close()
        except OSError:
            pass

    def sync(self) -> None:
        self.keys = set(self.dev.active_keys())
        self.abs = {c: self.dev.absinfo(c).value for c in self.abs_codes}

    def drain(self) -> bool:
        """Anstehende Ereignisse lesen. OSError = Gerät weg."""
        changed = False
        try:
            for ev in self.dev.read():
                if ev.type == e.EV_KEY:
                    (self.keys.add if ev.value else self.keys.discard)(ev.code)
                    changed = True
                elif ev.type == e.EV_ABS:
                    self.abs[ev.code] = ev.value
                    changed = True
                elif ev.type == e.EV_SYN and ev.code == e.SYN_DROPPED:
                    self.sync()
                    changed = True
        except BlockingIOError:
            pass
        return changed

    # --- normierte Werte
    def _centered(self, code: int) -> float:
        info = self.ranges.get(code)
        if info is None or info.max == info.min:
            return 0.0
        mid, half = (info.max + info.min) / 2, (info.max - info.min) / 2
        return max(-1.0, min(1.0, (self.abs.get(code, mid) - mid) / half))

    def _unit(self, code: int) -> float:
        info = self.ranges[code]
        return max(0.0, min(1.0, (self.abs.get(code, info.min) - info.min) / ((info.max - info.min) or 1)))

    def sticks(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """(links, rechts) als (x, y) in −1…1; y positiv = nach unten."""
        return ((self._centered(e.ABS_X), self._centered(e.ABS_Y)),
                (self._centered(e.ABS_RX), self._centered(e.ABS_RY)))

    def triggers(self) -> tuple[float, float]:
        out = []
        for analog, alt, btn in ((e.ABS_Z, e.ABS_BRAKE, e.BTN_TL2), (e.ABS_RZ, e.ABS_GAS, e.BTN_TR2)):
            code = analog if analog in self.ranges else alt if alt in self.ranges else None
            out.append(self._unit(code) if code is not None else (1.0 if btn in self.keys else 0.0))
        return out[0], out[1]

    def pressed(self) -> set[str]:
        roles = {self.roles[k] for k in self.keys if k in self.roles}
        hx, hy = self.abs.get(e.ABS_HAT0X, 0), self.abs.get(e.ABS_HAT0Y, 0)
        if hx < 0: roles.add("left")
        if hx > 0: roles.add("right")
        if hy < 0: roles.add("up")
        if hy > 0: roles.add("down")
        lt, rt = self.triggers()
        if lt > 0.5: roles.add("lt")
        if rt > 0.5: roles.add("rt")
        return roles

    # --- Vibration
    def rumble(self, strong: float, weak: float, ms: int) -> int:
        """Effekt hochladen und abspielen; Rückgabe = Effekt-ID (danach erase_effect)."""
        eff = ff.Effect(e.FF_RUMBLE, -1, 0, ff.Trigger(0, 0), ff.Replay(ms, 0),
                        ff.EffectType(ff_rumble_effect=ff.Rumble(
                            strong_magnitude=int(strong * 0xFFFF), weak_magnitude=int(weak * 0xFFFF))))
        eid = self.dev.upload_effect(eff)
        self.dev.write(e.EV_FF, eid, 1)
        return eid

    def erase(self, eid: int) -> None:
        try:
            self.dev.erase_effect(eid)
        except OSError:
            pass
