"""Angaben für den Reiter „Info“ – für alle Gerätetypen, ohne Oberfläche.

Jedes Modul liefert über device_info() seine Geräte als Target: Firmware-Version,
weitere Angaben (USB-ID, Seriennummer …) und wo es Firmware-Updates gibt.
Firmware-Updates über fwupd zeigt KDE Discover ohnehin systemweit an.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .system import usb_info, usb_speed_text

# Hersteller (USB-Hersteller-ID) → wo es Firmware-Updates gibt
VENDOR_TOOLS = {
    "1038": "SteelSeries GG (Windows/macOS)",
    "046d": "Logitech G HUB (Windows/macOS)",
    "045e": "Xbox-Zubehör-App (Windows) oder direkt an einer Xbox",
    "054c": "PlayStation-Zubehör-Updater (Windows) oder direkt an einer PS5",
    "2833": "Oculus-/Meta-PC-App (Windows) – aktualisiert Headset und Sensoren beim Verbinden",
}
DEFAULT_TOOL = "der Software des Herstellers"
MONITOR_TOOL = "dem Hersteller-Support (meist USB-Stick am Monitor oder Service-Menü)"


@dataclass
class Target:
    name: str                       # Anzeigename, z. B. „Logitech G502“
    version: str = "–"              # installierte Firmware laut Gerät
    updates: str = DEFAULT_TOOL     # wo es Updates gibt, z. B. „Logitech G HUB …“
    details: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # längere Angaben, je eine eigene Zeile (z. B. Kernel-Log)


def tool_for(vid: str) -> str:
    return VENDOR_TOOLS.get(vid.lower().removeprefix("0x"), DEFAULT_TOOL)


def usb_target(name: str, vid: str, pid: str, extra: list[tuple[str, str]] | None = None) -> Target:
    """USB-Gerät mit den gemeinsamen Angaben (USB-ID/Port, Seriennummer, Firmware aus bcdDevice)."""
    vid, pid = vid.lower().removeprefix("0x"), pid.lower().removeprefix("0x")
    u = usb_info(vid, pid)
    details = [("USB-ID / Port", f"{vid}:{pid}" + (f" @ {u['path']}" if u else "")),
               ("Seriennummer", u.get("serial", "–") if u else "–"), *(extra or [])]
    fw = f"{u['fw']}  (bcdDevice 0x{u['bcd']})" if u else "–"
    return Target(name, fw, tool_for(vid), details)


def usb_dev_target(name: str, d: dict, extra: list[tuple[str, str]] | None = None,
                   firmware: str | None = None) -> Target:
    """Wie usb_target, aber für ein bestimmtes Gerät aus system.usb_devices()."""
    details = [("USB-ID / Port", f"{d['vid']}:{d['pid']} @ {d['path']}"),
               ("Verbindung", usb_speed_text(d["speed"])), ("Seriennummer", d["serial"]), *(extra or [])]
    fw = firmware or f"{d['fw']}  (bcdDevice 0x{d['bcd']})"
    return Target(name, fw, tool_for(d["vid"]), details)
