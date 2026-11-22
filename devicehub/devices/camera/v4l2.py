"""Webcams über V4L2: Erkennung, Regler, Formate – ohne Oberfläche.

Regler laufen über „v4l2-ctl“, die Vorschau über „ffmpeg“ (siehe module.py).
Das Öffnen eines Geräts zur Erkennung (VIDIOC_QUERYCAP) startet keine Aufnahme –
die Kamera-LED bleibt aus.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

from ...core.system import run

EXCLUDED_VENDORS = {"2833"}  # Oculus: Rift-Sensoren sind keine Webcams (devices/vr)
VIDIOC_QUERYCAP = 0x80685600
CAP_VIDEO_CAPTURE = 0x00000001

LABELS = {
    "brightness": "Helligkeit", "contrast": "Kontrast", "saturation": "Sättigung", "hue": "Farbton",
    "gamma": "Gamma", "sharpness": "Schärfe", "gain": "Verstärkung",
    "backlight_compensation": "Gegenlichtausgleich",
    "white_balance_automatic": "Weißabgleich automatisch", "white_balance_temperature": "Farbtemperatur",
    "power_line_frequency": "Netzfrequenz (gegen Flimmern)",
    "auto_exposure": "Belichtung", "exposure_time_absolute": "Belichtungszeit",
    "exposure_dynamic_framerate": "Bildrate an Licht anpassen",
    "focus_automatic_continuous": "Autofokus", "focus_absolute": "Fokus",
    "zoom_absolute": "Zoom", "pan_absolute": "Schwenken", "tilt_absolute": "Neigen",
    "led1_mode": "LED", "led1_frequency": "LED-Blinkfrequenz",
}
MENU_LABELS = {
    "Manual Mode": "Manuell", "Aperture Priority Mode": "Automatisch (Blendenpriorität)",
    "Shutter Priority Mode": "Verschlusspriorität", "Auto Mode": "Automatisch",
    "Disabled": "Aus", "50 Hz": "50 Hz (Europa)", "60 Hz": "60 Hz", "Off": "Aus", "On": "An",
    "Blink": "Blinken", "Auto": "Automatisch",
}


def installed() -> list[str]:
    return [p for p in ("v4l2-ctl", "ffmpeg") if not shutil.which(p)]


@dataclass
class Camera:
    path: str            # /dev/videoN
    name: str
    vid: str
    pid: str
    usb: dict            # aus system.usb_devices()

    @property
    def key(self) -> str:
        """Kennung zum Merken der Einstellungen."""
        s = self.usb.get("serial", "–")
        return f"{self.vid}:{self.pid}:{s}" if s != "–" else f"{self.vid}:{self.pid}"


@dataclass
class Control:
    name: str
    type: str            # int | bool | menu | button | …
    min: int = 0
    max: int = 0
    step: int = 1
    default: int = 0
    value: int = 0
    inactive: bool = False
    menu: dict[int, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return LABELS.get(self.name, self.name.replace("_", " ").capitalize())


def signature() -> frozenset[str]:
    return frozenset(p.name for p in Path("/sys/class/video4linux").glob("video*"))


def _is_capture(path: str) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        buf = fcntl.ioctl(fd, VIDIOC_QUERYCAP, bytes(104))
        device_caps = struct.unpack_from("<I", buf, 88)[0]  # driver16 card32 bus32 version caps device_caps
        return bool(device_caps & CAP_VIDEO_CAPTURE)
    except OSError:
        return False
    finally:
        os.close(fd)


def find_cameras(usb: list[dict]) -> list[Camera]:
    by_dir = {d["dir"].resolve(): d for d in usb}
    cams = []
    for v in sorted(Path("/sys/class/video4linux").glob("video*"), key=lambda p: int(p.name[5:])):
        try:
            u = by_dir.get((v / "device").resolve().parent)
            name = (v / "name").read_text().strip()
        except OSError:
            continue
        if u is None or u["vid"] in EXCLUDED_VENDORS:
            continue
        path = f"/dev/{v.name}"
        if not _is_capture(path):
            continue  # Metadaten-Knoten u. Ä.
        if any(c.usb is u for c in cams):
            continue  # pro Kamera nur der erste Bildknoten
        cams.append(Camera(path, u.get("product") or name, u["vid"], u["pid"], u))
    return cams


_CTRL = re.compile(r"^\s*(\w+) 0x[0-9a-f]+ \((\w+)\)\s*:\s*(.*)$")
_MENU = re.compile(r"^\s+(\d+): (.+?)(?: \(\d+\))?$")


def controls(path: str) -> list[Control]:
    code, out = run(["v4l2-ctl", "-d", path, "--list-ctrls-menus"], timeout=5)
    ctrls: list[Control] = []
    for line in out.splitlines():
        m = _CTRL.match(line)
        if m:
            kv = dict(x.split("=", 1) for x in m.group(3).split() if "=" in x)
            num = lambda k, d=0: int(kv.get(k, d))  # noqa: E731
            ctrls.append(Control(m.group(1), m.group(2), num("min"), num("max"), num("step", 1),
                                 num("default"), num("value"), "inactive" in kv.get("flags", "")))
            continue
        mm = _MENU.match(line)
        if mm and ctrls and ctrls[-1].type in ("menu", "intmenu"):
            label = mm.group(2).strip()
            ctrls[-1].menu[int(mm.group(1))] = MENU_LABELS.get(label, label)
    return [c for c in ctrls if c.type in ("int", "bool", "menu")]


def set_control(path: str, name: str, value: int) -> tuple[bool, str]:
    code, out = run(["v4l2-ctl", "-d", path, "-c", f"{name}={int(value)}"], timeout=5)
    return code == 0, out


def apply(path: str, values: dict[str, int]) -> list[str]:
    """Gemerkte Werte setzen – Automatiken zuerst, sonst werden manuelle Werte abgelehnt.
    Liefert die Namen der abgelehnten Regler."""
    failed = []
    for name in sorted(values, key=lambda n: ("auto" not in n, n)):
        ok, _ = set_control(path, name, values[name])
        if not ok:
            failed.append(name)
    return failed


def preview_mode(path: str) -> tuple[str | None, int, int]:
    """(Eingangsformat für ffmpeg, Breite, Höhe): MJPEG bevorzugt, höchstens 1280 Pixel breit."""
    code, out = run(["v4l2-ctl", "-d", path, "--list-formats-ext"], timeout=5)
    fmts: dict[str, list[tuple[int, int]]] = {}
    cur = None
    for line in out.splitlines():
        m = re.search(r"'(\w+)'", line)
        if m and "[" in line:
            cur = m.group(1)
            fmts[cur] = []
        s = re.search(r"Size: Discrete (\d+)x(\d+)", line)
        if s and cur:
            fmts[cur].append((int(s.group(1)), int(s.group(2))))
    for fourcc, ff in (("MJPG", "mjpeg"), ("YUYV", "yuyv422"), ("NV12", "nv12")):
        sizes = [s for s in fmts.get(fourcc, []) if s[0] <= 1280]
        if sizes:
            w, h = max(sizes)
            return ff, w, h
    for sizes in fmts.values():  # anderes Format: ffmpeg wählt es selbst, nur die Größe vorgeben
        sizes = [s for s in sizes if s[0] <= 1280] or sizes
        if sizes:
            w, h = max(sizes)
            return None, w, h
    return None, 640, 480
