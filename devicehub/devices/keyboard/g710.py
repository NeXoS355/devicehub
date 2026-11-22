"""Logitech G710+: Protokoll, Belegungen und Zustand – gemeinsam für Dienst und App.

Herausgefunden durch Mitlesen am Gerät (USB 046d:c24d, Schnittstelle input1 / hidraw):
  Report 3 (Eingabe):  Byte 1 Bit 0–5 = G1–G6, Byte 2 Bit 4–7 = M1, M2, M3, MR
  Report 6 (Feature):  LEDs der M-Tasten, gleiche Bits wie Byte 2 (0x10 M1 … 0x80 MR)
  Report 9 (Feature):  HID-Tastencodes, die G1–G6 zusätzlich senden (Standard 1–6);
                       0 = G-Tasten senden nur noch Report 3
Ohne Hersteller-Doku – keine anderen Feature-Reports beschreiben.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path

VENDOR, PRODUCT = 0x046D, 0xC24D
G_KEYS = [f"G{i}" for i in range(1, 7)]
PROFILES = ["M1", "M2", "M3"]
M_BITS = {"M1": 0x10, "M2": 0x20, "M3": 0x40, "MR": 0x80}
MIRROR_DEFAULT = bytes([0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23])  # G1–G6 → Tasten 1–6

from ...core.config import CONFIG_DIR  # noqa: E402  (übernimmt auch den alten Ordner)

CONFIG_FILE = CONFIG_DIR / "g710.json"
STATE_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "devicehub-g710.json"

MODES = {
    "once": "Einmal abspielen",
    "hold": "Wiederholen, solange gedrückt",
    "toggle": "Wiederholen an/aus (Taste erneut drücken)",
}


# ------------------------------------------------------------ hidraw
def _ioc(n: int, nr: int) -> int:
    return (3 << 30) | (n << 16) | (ord("H") << 8) | nr


def get_feature(fd: int, report_id: int, size: int) -> bytes:
    buf = bytearray([report_id] + [0] * size)
    n = fcntl.ioctl(fd, _ioc(len(buf), 0x07), buf, True)
    return bytes(buf[:n])


def set_feature(fd: int, data: bytes) -> None:
    fcntl.ioctl(fd, _ioc(len(data), 0x06), data)


def find_interfaces() -> tuple[str | None, str | None]:
    """(hidraw-Pfad der Sonderfunktionen, evdev-Pfad der normalen Tasten)."""
    hidraw = phys0 = None
    for d in Path("/sys/class/hidraw").glob("hidraw*"):
        try:
            ue = (d / "device" / "uevent").read_text()
        except OSError:
            continue
        if f"HID_ID=0003:0000{VENDOR:04X}:0000{PRODUCT:04X}" in ue and "/input1" in ue:
            hidraw = f"/dev/{d.name}"
            phys = next(l.split("=", 1)[1] for l in ue.splitlines() if l.startswith("HID_PHYS="))
            phys0 = phys.rsplit("/", 1)[0] + "/input0"
    evdev_path = None
    if phys0:
        for d in Path("/sys/class/input").glob("event*"):
            try:
                if (d / "device" / "phys").read_text().strip() == phys0:
                    evdev_path = f"/dev/input/{d.name}"
                    break
            except OSError:
                continue
    return hidraw, evdev_path


# Report 9 im Werkszustand (ausgelesen) und mit abgeschalteter Ziffern-Spiegelung.
# Byte 7 lautet nach dem Einstecken ff, nach dem ersten Schreiben 00 – egal was man
# schreibt (offenbar nur ein Status). Wirksam sind die Bytes 1–6 (HID-Codes für G1–G6).
REPORT9_FACTORY = bytes.fromhex("091e1f20212223ff0000000000")
REPORT9_NO_MIRROR = bytes.fromhex("09000000000000ff0000000000")


def set_mirroring(fd: int, on: bool) -> None:
    """Ob G1–G6 zusätzlich die Ziffern 1–6 senden."""
    set_feature(fd, REPORT9_FACTORY if on else REPORT9_NO_MIRROR)


def set_leds(fd: int, mask: int) -> None:
    set_feature(fd, bytes([6, mask & 0xF0]))


# ------------------------------------------------------------ Belegungen
def default_config() -> dict:
    """Alle Profile leer. (F13–F18 wie früher taugen nicht als Vorgabe: KDE legt z. B.
    F13 = XF86Tools auf „Systemeinstellungen öffnen“.)"""
    return {"version": 1, "start_profile": "M1", "profiles": {p: {} for p in PROFILES}}


def load_config() -> dict:
    """Belegungen laden. Eine unlesbare Datei wird gesichert (g710.json.defekt-<Zeit>),
    damit sie beim nächsten Speichern nicht stillschweigend überschrieben wird."""
    try:
        cfg = json.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        return default_config()
    except (OSError, ValueError):
        try:
            CONFIG_FILE.replace(CONFIG_FILE.with_name(f"g710.json.defekt-{int(time.time())}"))
        except OSError:
            pass
        return default_config()
    if not isinstance(cfg, dict):
        cfg = default_config()
    cfg.setdefault("profiles", {})
    for prof in PROFILES:
        cfg["profiles"].setdefault(prof, {})
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    tmp.replace(CONFIG_FILE)


def config_mtime() -> float:
    try:
        return CONFIG_FILE.stat().st_mtime
    except OSError:
        return 0.0


# ------------------------------------------------------------ Zustand des Dienstes
def write_state(**state) -> None:
    state["updated"] = time.time()
    state["pid"] = os.getpid()
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE_FILE)


def read_state() -> dict:
    try:
        st = json.loads(STATE_FILE.read_text())
        os.kill(st.get("pid", 0), 0)  # Dienst lebt noch?
        return st
    except (OSError, ValueError, ProcessLookupError):
        return {}


# ------------------------------------------------------------ Anzeige
KEY_LABELS = {
    "LEFTCTRL": "Strg", "RIGHTCTRL": "Strg rechts", "LEFTSHIFT": "Umschalt", "RIGHTSHIFT": "Umschalt rechts",
    "LEFTALT": "Alt", "RIGHTALT": "AltGr", "LEFTMETA": "Meta", "RIGHTMETA": "Meta rechts",
    "ENTER": "Eingabe", "KPENTER": "Eingabe (Ziffernblock)", "SPACE": "Leertaste", "BACKSPACE": "Rücktaste",
    "DELETE": "Entf", "INSERT": "Einfg", "TAB": "Tab", "ESC": "Esc", "CAPSLOCK": "Feststell",
    "UP": "↑", "DOWN": "↓", "LEFT": "←", "RIGHT": "→", "HOME": "Pos1", "END": "Ende",
    "PAGEUP": "Bild↑", "PAGEDOWN": "Bild↓", "PRINT": "Druck", "SYSRQ": "Druck", "PAUSE": "Pause",
    "MUTE": "Stumm", "VOLUMEUP": "Lauter", "VOLUMEDOWN": "Leiser", "PLAYPAUSE": "Play/Pause",
    "NEXTSONG": "Nächster Titel", "PREVIOUSSONG": "Vorheriger Titel", "STOPCD": "Stopp",
}
MODIFIERS = {"KEY_LEFTCTRL", "KEY_RIGHTCTRL", "KEY_LEFTSHIFT", "KEY_RIGHTSHIFT", "KEY_LEFTALT",
             "KEY_RIGHTALT", "KEY_LEFTMETA", "KEY_RIGHTMETA"}


def key_label(code: str, label: str | None = None) -> str:
    if label:
        return label
    name = code.removeprefix("KEY_")
    return KEY_LABELS.get(name, name.capitalize() if len(name) > 3 else name)


def summarize(action: dict | None) -> str:
    """Kurzbeschreibung einer Belegung, z. B. „Strg + C“ oder „Makro: 14 Tasten“."""
    if not action:
        return "Nicht belegt"
    if action.get("type") == "command":
        return f"Programm: {action.get('command', '')}"
    events = action.get("events", [])
    downs = [e for e in events if e.get("down")]
    # einfache Kombination: erst alle drücken, dann alle loslassen, jede Taste einmal
    n = len(downs)
    is_combo = n and len(events) == 2 * n and all(e.get("down") for e in events[:n]) and \
        len({e["code"] for e in downs}) == n
    if is_combo and n <= 4:
        text = " + ".join(key_label(e["code"], e.get("label")) for e in downs)
    else:
        text = f"Makro: {n} Tasten"
    name = action.get("name")
    if name and name != text and not is_combo:
        text = f"{name} ({text})"
    if action.get("mode", "once") != "once":
        text += ", " + ("solange gedrückt" if action["mode"] == "hold" else "an/aus")
    return text
