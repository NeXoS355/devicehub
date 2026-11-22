"""Oculus Rift: Geräte erkennen und Anschlüsse prüfen – nur lesend über sysfs, ohne Oberfläche."""

from __future__ import annotations

from pathlib import Path

from ...core.system import usb_devices, usb_speed_text

OCULUS = "2833"
PRODUCTS = {  # PID → (Art, Name)
    "0031": ("headset", "Rift CV1 Headset"),
    "0021": ("headset", "Rift DK2 Headset"),
    "0211": ("sensor", "Rift CV1 Sensor"),
    "0201": ("sensor", "Rift DK2 Kamera"),
    "2031": ("hub", "Rift CV1 Kabel-Hub (USB 2)"),
    "3031": ("hub", "Rift CV1 Kabel-Hub (USB 3)"),
}


def usb_signature() -> frozenset[str]:
    """Billiger Vergleichswert für An-/Abstecken."""
    return frozenset(p.name for p in Path("/sys/bus/usb/devices").iterdir())


def _video_node(usb_dir: Path) -> str | None:
    for v in sorted(Path("/sys/class/video4linux").glob("video*")):
        try:
            if (v / "index").read_text().strip() == "0" and \
                    (v / "device").resolve().parent == usb_dir.resolve():
                return f"/dev/{v.name}"
        except OSError:
            continue
    return None


def find() -> list[dict]:
    devs = []
    for d in usb_devices(OCULUS):
        kind, name = PRODUCTS.get(d["pid"], ("other", d["product"] or "Oculus-Gerät"))
        d.update(kind=kind, name=name)
        if kind == "sensor":
            d["video"] = _video_node(d["dir"])
        devs.append(d)
    sensors = [d for d in devs if d["kind"] == "sensor"]
    for i, d in enumerate(sensors, 1):
        if len(sensors) > 1:
            d["name"] = f"{d['name']} {i}"
    order = {"headset": 0, "sensor": 1, "hub": 2, "other": 3}
    return sorted(devs, key=lambda d: (order[d["kind"]], d["path"]))


def _rift_display() -> str | None:
    """Anschluss, an dem das Headset-Display gerade als verbunden gemeldet wird (EDID-Hersteller „OVR“)."""
    for c in Path("/sys/class/drm").glob("card*-*"):
        try:
            if (c / "status").read_text().strip() != "connected":
                continue
            e = (c / "edid").read_bytes()
        except OSError:
            continue
        if len(e) >= 10:
            v = int.from_bytes(e[8:10], "big")
            if "".join(chr(((v >> s) & 0x1F) + 64) for s in (10, 5, 0)) == "OVR":
                return c.name.split("-", 1)[1]
    return None


def checks(devs: list[dict]) -> list[tuple[bool | None, str]]:
    """(True = in Ordnung, False = Problem, None = Hinweis, Klartext)."""
    out: list[tuple[bool | None, str]] = []
    headset = [d for d in devs if d["kind"] == "headset"]
    hub3 = next((d for d in devs if d["pid"] == "3031"), None)
    sensors = [d for d in devs if d["kind"] == "sensor"]

    if headset:
        if hub3 and hub3["speed"] >= 5000:
            out.append((True, "Headset-USB-Kabel steckt an USB 3."))
        elif headset[0]["pid"] == "0031":
            out.append((False, "Headset-USB-Kabel steckt nicht an USB 3 – die Rift CV1 braucht einen USB-3-Anschluss."))
        disp = _rift_display()
        out.append((True, f"Headset-Display über {disp} erkannt.") if disp else
                   (None, "Headset-Display meldet sich gerade nicht – normal, es schaltet sich erst ein, "
                          "wenn eine VR-Software das Headset aktiviert."))
    else:
        out.append((None, "Kein Rift-Headset per USB gefunden."))

    for s in sensors:
        if s["speed"] >= 5000:
            out.append((True, f"{s['name']}: {usb_speed_text(s['speed'])}."))
        else:
            out.append((False, f"{s['name']}: nur {usb_speed_text(s['speed'])} – bis zu zwei Sensoren "
                               "sollten an USB 3 hängen (ab dem dritten ist USB 2 üblich)."))
    usb3 = [s for s in sensors if s["speed"] >= 5000]
    if len(usb3) >= 2:
        buses = {s["bus"] for s in usb3}
        out.append((True, "Sensoren hängen an getrennten USB-Controllern.") if len(buses) == len(usb3) else
                   (None, "Mehrere Sensoren teilen sich einen USB-Controller – bei Aussetzern im Tracking "
                          "auf getrennte Controller verteilen."))
    return out
