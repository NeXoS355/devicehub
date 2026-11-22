"""Anbindung an ratbagd (libratbag) über D-Bus – ohne Oberfläche.

ratbagd startet bei Bedarf automatisch (D-Bus-Aktivierung). Änderungen werden an
den Objekten gesetzt und erst mit Commit() in den Speicher der Maus geschrieben.
Werte, die die Doku offenlässt, sind am Gerät (G502 Proteus Spectrum) abgeglichen.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS = "org.freedesktop.ratbag1"
ROOT = "/org/freedesktop/ratbag1"
IFACE = "org.freedesktop.ratbag1."

# Button.Mapping: (Typ, Wert)
ACTION_NONE, ACTION_BUTTON, ACTION_SPECIAL, ACTION_KEY, ACTION_MACRO = 0, 1, 2, 3, 4
SPECIAL_BASE = 1 << 30
SPECIALS = {  # Offset → Anzeigename (laut libratbag-Doku)
    1: "Doppelklick", 2: "Rad nach links", 3: "Rad nach rechts", 4: "Rad nach oben",
    5: "Rad nach unten", 6: "Rad-Modus umschalten", 7: "DPI durchschalten (aufwärts)",
    8: "DPI durchschalten (abwärts)", 9: "DPI höher", 10: "DPI niedriger",
    11: "Präzisionsmodus (DPI-Wechsel solange gedrückt)", 12: "DPI auf Standard",
    13: "Profil durchschalten (aufwärts)", 14: "Profil durchschalten (abwärts)",
    15: "Nächstes Profil", 16: "Vorheriges Profil", 17: "Zweitfunktion", 18: "Akkustand",
}
MOUSE_BUTTONS = {1: "Linksklick", 2: "Rechtsklick", 3: "Mittelklick", 4: "Zurück", 5: "Vor"}
# Makro-Ereignisse a(uu): (Art, Wert)
MACRO_PRESS, MACRO_RELEASE, MACRO_WAIT = 1, 2, 3
LED_MODES = {0: "Aus", 1: "Dauerhaft", 2: "Farbwechsel", 3: "Atmen"}


def installed() -> bool:
    return shutil.which("ratbagd") is not None or Path("/usr/bin/ratbagd").exists()


class Ratbag:
    def __init__(self) -> None:
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    # ---------------------------------------------------- Grundfunktionen
    def _props(self, path: str, iface: str) -> dict:
        res = self.bus.call_sync(BUS, path, "org.freedesktop.DBus.Properties", "GetAll",
                                 GLib.Variant("(s)", (IFACE + iface,)), GLib.VariantType("(a{sv})"),
                                 Gio.DBusCallFlags.NONE, 5000, None)
        return res.unpack()[0]

    def set(self, path: str, iface: str, name: str, value: GLib.Variant) -> None:
        self.bus.call_sync(BUS, path, "org.freedesktop.DBus.Properties", "Set",
                           GLib.Variant("(ssv)", (IFACE + iface, name, value)), None,
                           Gio.DBusCallFlags.NONE, 5000, None)

    def call(self, path: str, iface: str, method: str, args: GLib.Variant | None = None,
             reply: str | None = None, timeout_ms: int = 5000):
        res = self.bus.call_sync(BUS, path, IFACE + iface, method, args,
                                 GLib.VariantType(reply) if reply else None,
                                 Gio.DBusCallFlags.NONE, timeout_ms, None)
        return res.unpack() if res is not None else None

    # ---------------------------------------------------- Lesen
    def devices(self) -> list[str]:
        return list(self._props(ROOT, "Manager").get("Devices", []))

    def read_device(self, path: str) -> dict:
        """Kompletter Stand einer Maus als verschachteltes dict."""
        d = self._props(path, "Device")
        dev = {"path": path, "name": d.get("Name", ""), "model": d.get("Model", ""),
               "firmware": d.get("FirmwareVersion", ""), "profiles": []}
        for ppath in d.get("Profiles", []):
            p = self._props(ppath, "Profile")
            prof = {
                "path": ppath, "index": p["Index"], "name": p.get("Name", ""),
                "active": p.get("IsActive", False), "disabled": p.get("Disabled", False),
                "dirty": p.get("IsDirty", False), "rate": p.get("ReportRate", 0),
                "rates": list(p.get("ReportRates", [])), "resolutions": [], "buttons": [], "leds": [],
            }
            for rpath in p.get("Resolutions", []):
                r = self._props(rpath, "Resolution")
                val = r.get("Resolution")
                dpi = val[0] if isinstance(val, tuple) else val
                prof["resolutions"].append({
                    "path": rpath, "index": r["Index"], "dpi": dpi, "xy": isinstance(val, tuple),
                    "active": r.get("IsActive", False), "default": r.get("IsDefault", False),
                    "disabled": r.get("IsDisabled", False), "choices": list(r.get("Resolutions", [])),
                })
            for bpath in p.get("Buttons", []):
                b = self._props(bpath, "Button")
                kind, value = b.get("Mapping", (0, 0))
                prof["buttons"].append({"path": bpath, "index": b["Index"], "type": kind, "value": value,
                                        "types": list(b.get("ActionTypes", []))})
            for lpath in p.get("Leds", []):
                led = self._props(lpath, "Led")
                prof["leds"].append({
                    "path": lpath, "index": led["Index"], "mode": led.get("Mode", 0),
                    "modes": list(led.get("Modes", [])), "color": tuple(led.get("Color", (0, 0, 0))),
                    "depth": led.get("ColorDepth", 0), "duration": led.get("EffectDuration", 0),
                    "brightness": led.get("Brightness", 255),
                })
            dev["profiles"].append(prof)
        return dev

    # ---------------------------------------------------- Schreiben (vor Commit)
    def set_profile_active(self, ppath: str) -> None:
        self.call(ppath, "Profile", "SetActive")

    def set_profile_disabled(self, ppath: str, disabled: bool) -> None:
        self.set(ppath, "Profile", "Disabled", GLib.Variant("b", disabled))

    def set_report_rate(self, ppath: str, hz: int) -> None:
        self.set(ppath, "Profile", "ReportRate", GLib.Variant("u", hz))

    def set_dpi(self, rpath: str, dpi: int, xy: bool = False) -> None:
        val = GLib.Variant("(uu)", (dpi, dpi)) if xy else GLib.Variant("u", dpi)
        # Die Eigenschaft hat selbst den Typ „v“ → der Wert muss zusätzlich verpackt werden
        self.set(rpath, "Resolution", "Resolution", GLib.Variant("v", val))

    def set_resolution_disabled(self, rpath: str, disabled: bool) -> None:
        self.set(rpath, "Resolution", "IsDisabled", GLib.Variant("b", disabled))

    def set_resolution_default(self, rpath: str) -> None:
        self.call(rpath, "Resolution", "SetDefault")

    def set_resolution_active(self, rpath: str) -> None:
        self.call(rpath, "Resolution", "SetActive")

    def set_button(self, bpath: str, kind: int, value) -> None:
        if kind == ACTION_MACRO:
            inner = GLib.Variant("a(uu)", value)
        else:
            inner = GLib.Variant("u", int(value))
        self.set(bpath, "Button", "Mapping", GLib.Variant("(uv)", (kind, inner)))

    def set_led(self, lpath: str, mode: int, color: tuple[int, int, int], duration: int, brightness: int) -> None:
        self.set(lpath, "Led", "Mode", GLib.Variant("u", mode))
        self.set(lpath, "Led", "Color", GLib.Variant("(uuu)", tuple(int(c) for c in color)))
        self.set(lpath, "Led", "EffectDuration", GLib.Variant("u", int(duration)))
        self.set(lpath, "Led", "Brightness", GLib.Variant("u", int(brightness)))

    def commit(self, dpath: str) -> int:
        """In den Speicher der Maus schreiben (kann einige Sekunden dauern)."""
        res = self.call(dpath, "Device", "Commit", reply="(u)", timeout_ms=30000)
        return res[0] if res else 0


# ------------------------------------------------------------ Anzeige
def describe_button(kind: int, value) -> str:
    if kind == ACTION_NONE:
        return "Keine Funktion"
    if kind == ACTION_BUTTON:
        return MOUSE_BUTTONS.get(value, f"Maustaste {value}")
    if kind == ACTION_SPECIAL:
        return SPECIALS.get(value - SPECIAL_BASE, "Unbekannte Sonderfunktion")
    if kind == ACTION_KEY:
        from evdev import ecodes
        name = ecodes.KEY.get(value, f"Taste {value}")
        name = name[0] if isinstance(name, list) else name
        from ..keyboard.g710 import key_label
        return f"Taste {key_label(name)}"
    if kind == ACTION_MACRO:
        presses = [v for t, v in value if t == MACRO_PRESS] if isinstance(value, (list, tuple)) else []
        return f"Makro: {len(presses)} Tasten"
    return "Unbekannt"
