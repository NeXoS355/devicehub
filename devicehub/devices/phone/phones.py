"""Smartphones über USB erkennen – ohne Oberfläche, ohne Zugriff aufs Telefon."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ...core.system import usb_devices

APPLE = "05ac"
# Bekannte Android-Hersteller (USB-Hersteller-ID); zusätzlich zählt jedes Gerät mit ADB- oder MTP-Schnittstelle
ANDROID_VENDORS = {
    "18d1": "Google", "04e8": "Samsung", "2717": "Xiaomi", "2a70": "OnePlus", "12d1": "Huawei",
    "22b8": "Motorola", "0fce": "Sony", "1004": "LG", "22d9": "OPPO", "2d95": "vivo", "05c6": "Qualcomm",
    "0b05": "ASUS", "19d2": "ZTE", "2ae5": "Fairphone", "1949": "Amazon", "17ef": "Lenovo", "0e8d": "MediaTek",
}


@dataclass
class Phone:
    platform: str            # ios | android | unknown (nur über WLAN bekannt, noch nie per USB gesehen)
    usb: dict                # aus system.usb_devices()
    name: str                # vom Telefon (z. B. „iPhone von Max“) oder USB-Produktname
    model: str = ""          # z. B. „iPhone 15“ / „Pixel 8“
    os: str = ""             # z. B. „iOS 18.1“ / „Android 15“
    state: str = ""          # Klartext, wenn Details fehlen (Werkzeug fehlt, nicht gekoppelt …)
    ready: bool = False      # Details verfügbar
    udid: str = ""           # iPhone: Gerätekennung für afc://
    product_type: str = ""   # iPhone/iPad: z. B. „iPad15,7“ (für die Update-Suche)
    links: list[tuple[str, str]] = field(default_factory=list)  # Ordner-Sprungziele (Name, KIO-Adresse)
    battery: int | None = None
    charging: bool = False
    health: dict = field(default_factory=dict)    # Zyklen, Kapazität …
    storage: tuple[int, int] | None = None         # (gesamt, frei) in Byte
    details: list[tuple[str, str]] = field(default_factory=list)
    kdc: object | None = None  # kdeconnect.KDevice, wenn über KDE Connect (WLAN) erreichbar

    @property
    def key(self) -> str:
        if not self.usb and self.kdc is not None:
            return f"kdc:{self.kdc.id}"
        return f"{self.platform}:{self.usb.get('serial', '')}"

    @property
    def via(self) -> list[str]:
        return (["USB"] if self.usb else []) + (["WLAN (KDE Connect)"] if self.kdc is not None else [])


def _interfaces(d: dict) -> list[tuple[str, str, str, str]]:
    out = []
    for i in Path(d["dir"]).glob("*:*"):
        try:
            rd = lambda n: (i / n).read_text().strip() if (i / n).exists() else ""  # noqa: E731
            out.append((rd("bInterfaceClass"), rd("bInterfaceSubClass"), rd("bInterfaceProtocol"), rd("interface")))
        except OSError:
            continue
    return out


def find_usb() -> list[tuple[str, dict]]:
    """[(Plattform, USB-Gerät)] aller angeschlossenen Telefone."""
    found = []
    for d in usb_devices():
        if d["vid"] == APPLE and d["product"].startswith(("iPhone", "iPad", "iPod")):
            found.append(("ios", d))
            continue
        ifs = _interfaces(d)
        adb = any(c == "ff" and s == "42" and p == "01" for c, s, p, _ in ifs)
        mtp = any(n == "MTP" or (c == "06" and s == "01") for c, s, p, n in ifs)
        if adb or (d["vid"] in ANDROID_VENDORS and mtp):
            d["adb"] = adb
            found.append(("android", d))
    return found


def fmt_bytes(n: int) -> str:
    for unit, f in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6)):
        if n >= f:
            return f"{n / f:.1f} {unit}".replace(".", ",")
    return f"{n} B"
