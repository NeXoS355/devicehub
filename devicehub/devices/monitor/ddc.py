"""Monitore über DDC/CI steuern (ddcutil) – ohne Oberfläche.

DDC ist langsam (rund 50–100 ms pro Befehl) und erlaubt pro Monitor nur einen
Befehl gleichzeitig. Deshalb läuft hier alles pro I2C-Bus nacheinander.
Ausgabeformate an ddcutil 3.0 geprüft.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import threading
from pathlib import Path

from ...core.system import run

BRIGHTNESS, CONTRAST, COLOR_PRESET = 0x10, 0x12, 0x14
GAIN_RED, GAIN_GREEN, GAIN_BLUE = 0x16, 0x18, 0x1A
INPUT, VOLUME, MUTE = 0x60, 0x62, 0x8D
READ_CODES = [BRIGHTNESS, CONTRAST, COLOR_PRESET, GAIN_RED, GAIN_GREEN, GAIN_BLUE, INPUT, VOLUME]

VENDORS = {"SAM": "Samsung", "GSM": "LG", "DEL": "Dell", "ACR": "Acer", "AUS": "ASUS", "BNQ": "BenQ",
           "AOC": "AOC", "HWP": "HP", "LEN": "Lenovo", "PHL": "Philips", "MSI": "MSI", "GBT": "Gigabyte",
           "VSC": "ViewSonic", "IVM": "iiyama", "EIZ": "EIZO", "NEC": "NEC"}
PRESET_NAMES = {"User 1": "Benutzer 1", "User 2": "Benutzer 2", "User 3": "Benutzer 3", "Native": "Nativ"}

_locks: dict[int, threading.Lock] = {}


def installed() -> bool:
    return shutil.which("ddcutil") is not None


def _lock(bus: int) -> threading.Lock:
    return _locks.setdefault(bus, threading.Lock())


def _ddc(bus: int | None, *args: str, timeout: float = 20) -> tuple[int, str]:
    cmd = ["ddcutil", *(["--bus", str(bus)] if bus is not None else []), *args]
    if bus is None:
        return run(cmd, timeout)
    with _lock(bus):
        return run(cmd, timeout)


def pretty_name(mfg: str, model: str) -> str:
    vendor = VENDORS.get(mfg, mfg)
    if model.isupper() and not any(c.isdigit() for c in model):  # „LG ULTRAGEAR“ → „LG Ultragear“
        model = " ".join(w if len(w) <= 3 else w.capitalize() for w in model.split())
    if model.lower().startswith(vendor.lower()):
        model = model[len(vendor):].strip()
    model = {"Ultragear": "UltraGear"}.get(model, model)
    return f"{vendor} {model}".strip()


def drm_signature() -> dict[str, str]:
    """{Anschluss: EDID-Prüfsumme} aller verbundenen Bildschirme – aus sysfs, ganz ohne I²C-Verkehr.

    „ddcutil detect“ fragt alle I²C-Busse der Grafikkarte ab; mit dem NVIDIA-Treiber
    stockt dabei kurz die Bildausgabe (Mauszeiger ruckelt). Bleibt diese Kennung gleich,
    hängen dieselben Monitore an denselben Anschlüssen – dann ist keine Suche nötig."""
    sig = {}
    for c in Path("/sys/class/drm").glob("card*-*"):
        try:
            if (c / "status").read_text().strip() != "connected":
                continue
            edid = (c / "edid").read_bytes()
        except OSError:
            continue
        sig[c.name.split("-", 1)[1]] = hashlib.sha1(edid).hexdigest()[:16] if edid else ""
    return sig


def edid_instance(connector: str) -> str | None:
    """Kennung eines Monitors aus der EDID (Hersteller und Modell), z. B. DRM\\VEN_SAM&DEV_0C4D."""
    for c in Path("/sys/class/drm").glob(f"card*-{connector}"):
        try:
            e = (c / "edid").read_bytes()
        except OSError:
            continue
        if len(e) >= 12:
            v = int.from_bytes(e[8:10], "big")
            mfg = "".join(chr(((v >> s) & 0x1F) + 64) for s in (10, 5, 0))
            return f"DRM\\VEN_{mfg}&DEV_{int.from_bytes(e[10:12], 'little'):04X}"
    return None


def caps_to_json(caps: dict[int, dict]) -> dict:
    return {f"{c:02X}": {"name": v["name"], "values": {str(k): l for k, l in v["values"].items()}}
            for c, v in caps.items()}


def caps_from_json(data: dict) -> dict[int, dict]:
    return {int(c, 16): {"name": v["name"], "values": {int(k): l for k, l in v["values"].items()}}
            for c, v in data.items()}


def detect() -> list[dict]:
    """Angeschlossene Monitore mit DDC/CI: [{bus, connector, mfg, model, serial, name}]."""
    code, out = _ddc(None, "detect", "--brief", timeout=40)
    monitors, cur = [], None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Display "):
            cur = {}
            monitors.append(cur)
        elif line.startswith("Invalid display"):
            cur = None
        elif cur is not None and ":" in line:
            key, val = (x.strip() for x in line.split(":", 1))
            if key == "I2C bus":
                cur["bus"] = int(val.rsplit("-", 1)[-1])
            elif key == "DRM connector":
                cur["connector"] = val.split("-", 1)[-1]  # card1-DP-1 → DP-1
            elif key == "Monitor":
                mfg, model, serial = (val.split(":") + ["", "", ""])[:3]
                cur.update(mfg=mfg, model=model, serial=serial, name=pretty_name(mfg, model))
    return [m for m in monitors if "bus" in m and "model" in m]


def capabilities(bus: int) -> dict[int, dict]:
    """{VCP-Code: {'name': str, 'values': {Wert: Bezeichnung}}} laut Monitor."""
    code, out = _ddc(bus, "capabilities", timeout=40)
    caps: dict[int, dict] = {}
    cur = None
    in_values = False
    for line in out.splitlines():
        m = re.match(r"\s*Feature:\s*([0-9A-Fa-f]{2})\s*\((.*)\)", line)
        if m:
            cur = int(m.group(1), 16)
            caps[cur] = {"name": m.group(2), "values": {}}
            in_values = False
            continue
        if cur is None:
            continue
        if line.strip().startswith("Values:"):
            in_values = True
            continue
        v = re.match(r"\s*([0-9A-Fa-f]{2}):\s*(.+)", line)
        if in_values and v:
            label = v.group(2).strip()
            caps[cur]["values"][int(v.group(1), 16)] = PRESET_NAMES.get(label, label)
    return caps


def read(bus: int, codes: list[int]) -> dict[int, tuple]:
    """{Code: ('C', aktuell, max)} für stufenlose Werte, {Code: ('S', Wert)} für Auswahlwerte."""
    code, out = _ddc(bus, "getvcp", *[f"{c:02X}" for c in codes], "--terse")
    vals: dict[int, tuple] = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) < 4 or p[0] != "VCP":
            continue
        try:
            c = int(p[1], 16)
            if p[2] == "C" and len(p) >= 5:
                vals[c] = ("C", int(p[3]), int(p[4]))
            elif p[2] in ("SNC", "CNC") and p[3].startswith("x"):
                vals[c] = ("S", int(p[3][1:], 16))
        except ValueError:
            continue
    return vals


def write(bus: int, code: int, value: int) -> tuple[bool, str]:
    # --noverify: kein Zurücklesen nach dem Schreiben – halbiert den DDC-Verkehr
    rc, out = _ddc(bus, "setvcp", f"{code:02X}", str(value), "--noverify")
    return rc == 0, out
