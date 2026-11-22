"""KDE Connect über D-Bus (Sitzungsbus) – Telefone im WLAN, ohne Oberfläche.

Es wird nur gefragt, wenn der KDE-Connect-Dienst schon läuft – die App startet ihn nicht
nebenbei (keine D-Bus-Aktivierung). Alle Aufrufe sind lokal und kurz.

Schnittstellen (KDE Connect 23+):
  org.kde.kdeconnect.daemon          /modules/kdeconnect                 devices(b,b) → as
  org.kde.kdeconnect.device          /modules/kdeconnect/devices/<id>    name, type, isReachable, isPaired,
                                                                         supportedPlugins
  org.kde.kdeconnect.device.battery  …/<id>/battery                      charge, isCharging
  org.kde.kdeconnect.device.findmyphone …/<id>/findmyphone               ring()
  org.kde.kdeconnect.device.ping     …/<id>/ping                         sendPing()
  org.kde.kdeconnect.device.share    …/<id>/share                        shareUrl(s)
  org.kde.kdeconnect.device.sftp     …/<id>/sftp                         startBrowsing() (nur Android)
"""

from __future__ import annotations

from dataclasses import dataclass, field

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS = "org.kde.kdeconnect"
ROOT = "/modules/kdeconnect"
IFACE = "org.kde.kdeconnect."
PHONE_TYPES = {"phone", "smartphone", "tablet"}

# Plugin → (Knopftext, Teilpfad, Schnittstelle, Methode)
ACTIONS = {
    "kdeconnect_findmyphone": ("Klingeln lassen", "findmyphone", "device.findmyphone", "ring"),
    "kdeconnect_ping": ("Ping senden", "ping", "device.ping", "sendPing"),
    "kdeconnect_sftp": ("Dateien durchsuchen", "sftp", "device.sftp", "startBrowsing"),
}


@dataclass
class KDevice:
    id: str
    name: str
    type: str
    reachable: bool
    plugins: list[str] = field(default_factory=list)
    battery: int | None = None
    charging: bool = False


def _bus() -> Gio.DBusConnection | None:
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return None


def running(bus: Gio.DBusConnection | None = None) -> bool:
    bus = bus or _bus()
    if bus is None:
        return False
    try:
        res = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                            "NameHasOwner", GLib.Variant("(s)", (BUS,)), GLib.VariantType("(b)"),
                            Gio.DBusCallFlags.NONE, 1000, None)
        return bool(res.unpack()[0])
    except GLib.Error:
        return False


def _props(bus, path: str, iface: str) -> dict:
    res = bus.call_sync(BUS, path, "org.freedesktop.DBus.Properties", "GetAll",
                        GLib.Variant("(s)", (IFACE + iface,)), GLib.VariantType("(a{sv})"),
                        Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
    return res.unpack()[0]


def phones() -> list[KDevice]:
    """Gekoppelte Telefone/Tablets, die gerade im WLAN erreichbar sind."""
    bus = _bus()
    if bus is None or not running(bus):
        return []
    try:
        ids = bus.call_sync(BUS, ROOT, IFACE + "daemon", "devices", GLib.Variant("(bb)", (True, True)),
                            GLib.VariantType("(as)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]
    except GLib.Error:
        return []
    out = []
    for did in ids:
        path = f"{ROOT}/devices/{did}"
        try:
            p = _props(bus, path, "device")
        except GLib.Error:
            continue
        if p.get("type", "") not in PHONE_TYPES:
            continue
        d = KDevice(did, p.get("name", "Telefon"), p.get("type", ""), bool(p.get("isReachable")),
                    list(p.get("supportedPlugins", [])))
        if "kdeconnect_battery" in d.plugins:
            try:
                b = _props(bus, f"{path}/battery", "device.battery")
                charge = int(b.get("charge", -1))
                d.battery = charge if charge >= 0 else None
                d.charging = bool(b.get("isCharging"))
            except GLib.Error:
                pass
        out.append(d)
    return out


def call(did: str, plugin: str) -> tuple[bool, str]:
    """Eine Aktion aus ACTIONS auslösen."""
    _, sub, iface, method = ACTIONS[plugin]
    bus = _bus()
    if bus is None:
        return False, "Kein Sitzungsbus"
    try:
        bus.call_sync(BUS, f"{ROOT}/devices/{did}/{sub}", IFACE + iface, method, None, None,
                      Gio.DBusCallFlags.NO_AUTO_START, 10000, None)
        return True, ""
    except GLib.Error as e:
        return False, e.message.split(":")[-1].strip()


def share_file(did: str, path: str) -> tuple[bool, str]:
    bus = _bus()
    if bus is None:
        return False, "Kein Sitzungsbus"
    try:
        bus.call_sync(BUS, f"{ROOT}/devices/{did}/share", IFACE + "device.share", "shareUrl",
                      GLib.Variant("(s)", (GLib.filename_to_uri(path, None),)), None,
                      Gio.DBusCallFlags.NO_AUTO_START, 10000, None)
        return True, ""
    except GLib.Error as e:
        return False, e.message.split(":")[-1].strip()
