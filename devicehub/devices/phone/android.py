"""Android über adb – Details nur mit erlaubtem USB-Debugging."""

from __future__ import annotations

import re
import shutil

from ...core.system import run
from .phones import ANDROID_VENDORS, Phone

HEALTH = {"2": "Gut", "3": "Überhitzt", "4": "Defekt", "5": "Überspannung", "7": "Zu kalt"}


# Standardordner im internen Speicher jedes Android-Telefons → Anzeigename
STANDARD_FOLDERS = [("DCIM", "Kamera"), ("Download", "Download"), ("Pictures", "Bilder"),
                    ("Documents", "Dokumente"), ("Music", "Musik"), ("Movies", "Filme")]


def _kio_ls(url: str) -> list[str]:
    _, out = run(["kioclient", "ls", url], timeout=15)
    return [ln.strip() for ln in out.splitlines() if ln.strip() and ln.strip() != "."]


def folder_links(p: Phone) -> list[tuple[str, str]]:
    """Sprungziele über KDE-MTP. Geräte- und Speichername vergibt das Telefon (je nach Sprache),
    daher werden sie hier ermittelt. Leer, wenn am Telefon keine Dateiübertragung erlaubt ist."""
    if not shutil.which("kioclient"):
        return []
    devices = _kio_ls("mtp:/")
    if not devices:
        return []
    product = p.usb.get("product", "").lower()
    dev = next((d for d in devices if product and (product in d.lower() or d.lower() in product)), devices[0])
    storages = _kio_ls(f"mtp:/{dev}/")
    if not storages:
        return []
    base = f"mtp:/{dev}/{storages[0]}/"  # erster Speicher = interner Speicher
    present = set(_kio_ls(base))
    return [(name, base + folder + "/") for folder, name in STANDARD_FOLDERS if folder in present]


def available() -> bool:
    return shutil.which("adb") is not None


def _sh(serial: str, cmd: str) -> str:
    return run(["adb", "-s", serial, "shell", cmd], timeout=8)[1].strip()


def read(p: Phone) -> Phone:
    maker = ANDROID_VENDORS.get(p.usb["vid"], "")
    p.model = f"{maker} {p.usb.get('product', '')}".strip()
    if not available():
        from .. import ADB, install_hint
        p.state = f"Für Details fehlt adb – installieren mit „{install_hint([ADB])}“."
        return p
    if not p.usb.get("adb"):
        p.state = "USB-Debugging ist aus – in den Entwickleroptionen des Telefons einschalten."
        return p
    serial = p.usb.get("serial", "")
    _, devs = run(["adb", "devices"], timeout=10)
    line = next((ln for ln in devs.splitlines() if ln.startswith(serial)), "")
    if "unauthorized" in line:
        p.state = "Auf dem Telefon „USB-Debugging zulassen“ bestätigen."
        return p
    if "device" not in line:
        p.state = "adb erreicht das Telefon nicht – Kabel neu einstecken."
        return p
    p.ready = True
    props = _sh(serial, "getprop ro.product.manufacturer; getprop ro.product.model; "
                        "getprop ro.build.version.release; getprop ro.build.display.id; settings get global device_name")
    man, model, ver, build, name = (props.splitlines() + [""] * 5)[:5]
    p.model = f"{man.capitalize()} {model}".strip()
    p.os = f"Android {ver}"
    p.name = name if name and name != "null" else p.model
    bat = dict(re.findall(r"^\s*([\w ]+): (.+)$", _sh(serial, "dumpsys battery"), re.M))
    if bat.get("level", "").isdigit():
        p.battery = int(bat["level"])
        p.charging = bat.get("status") in ("2", "5")
    h = {}
    if bat.get("health") in HEALTH:
        h["state"] = HEALTH[bat["health"]]
    if bat.get("temperature", "").lstrip("-").isdigit():
        h["temp"] = int(bat["temperature"]) / 10
    p.health = h
    df = _sh(serial, "df /data | tail -1").split()
    if len(df) >= 4 and df[1].isdigit():
        p.storage = (int(df[1]) * 1024, int(df[3]) * 1024)
    p.details = [("Build", build or "–"), ("adb-Seriennummer", serial)]
    return p
