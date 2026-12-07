"""iPhone/iPad über libimobiledevice (ideviceinfo, idevicepair, idevicediagnostics) – braucht usbmuxd."""

from __future__ import annotations

import base64
import plistlib
import re
import shutil

from ...core.system import run
from .phones import Phone

MODELS = {  # ProductType → Name (Auswahl, iPads nur getestete; sonst wird der ProductType angezeigt)
    "iPhone10,1": "iPhone 8", "iPhone10,4": "iPhone 8", "iPhone10,2": "iPhone 8 Plus", "iPhone10,5": "iPhone 8 Plus",
    "iPhone10,3": "iPhone X", "iPhone10,6": "iPhone X", "iPhone11,8": "iPhone XR", "iPhone11,2": "iPhone XS",
    "iPhone11,6": "iPhone XS Max", "iPhone12,1": "iPhone 11", "iPhone12,3": "iPhone 11 Pro",
    "iPhone12,5": "iPhone 11 Pro Max", "iPhone12,8": "iPhone SE (2. Gen.)", "iPhone13,1": "iPhone 12 mini",
    "iPhone13,2": "iPhone 12", "iPhone13,3": "iPhone 12 Pro", "iPhone13,4": "iPhone 12 Pro Max",
    "iPhone14,4": "iPhone 13 mini", "iPhone14,5": "iPhone 13", "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max", "iPhone14,6": "iPhone SE (3. Gen.)", "iPhone14,7": "iPhone 14",
    "iPhone14,8": "iPhone 14 Plus", "iPhone15,2": "iPhone 14 Pro", "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15", "iPhone15,5": "iPhone 15 Plus", "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max", "iPhone17,3": "iPhone 16", "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,1": "iPhone 16 Pro", "iPhone17,2": "iPhone 16 Pro Max", "iPhone17,5": "iPhone 16e",
    "iPhone18,1": "iPhone 17 Pro", "iPhone18,2": "iPhone 17 Pro Max", "iPhone18,3": "iPhone 17",
    "iPhone18,4": "iPhone Air",
    "iPad15,7": "iPad (A16)", "iPad15,8": "iPad (A16)",
}


CARRIERS = {  # (MCC, MNC) → Anbieter (DE, AT, CH)
    ("262", "01"): "Telekom", ("262", "06"): "Telekom", ("262", "02"): "Vodafone", ("262", "04"): "Vodafone",
    ("262", "09"): "Vodafone", ("262", "03"): "O2", ("262", "07"): "O2", ("262", "08"): "O2",
    ("262", "11"): "O2", ("262", "23"): "1&1", ("232", "01"): "A1", ("232", "03"): "Magenta",
    ("232", "05"): "Drei", ("232", "10"): "Drei", ("228", "01"): "Swisscom", ("228", "02"): "Sunrise",
    ("228", "03"): "Salt",
}
SIM_STATUS = {"kCTSIMSupportSIMStatusReady": "Bereit", "kCTSIMSupportSIMStatusNotInserted": "Keine SIM",
              "kCTSIMSupportSIMStatusPINLocked": "PIN-Sperre", "kCTSIMSupportSIMStatusPUKLocked": "PUK-Sperre"}
ACTIVATION = {"Activated": "Aktiviert", "Unactivated": "Nicht aktiviert", "FactoryActivated": "Werksaktiviert"}


def missing() -> list[str]:
    out = []
    if not shutil.which("ideviceinfo"):
        out.append("libimobiledevice")
    if not shutil.which("usbmuxd"):
        out.append("usbmuxd")
    return out


def udid_for(serial: str) -> str | None:
    """UDID zur USB-Seriennummer – neuere iPhones schreiben sie mit Bindestrich (8-16 Zeichen)."""
    _, out = run(["idevice_id", "-l"], timeout=5)
    return next((u for u in out.split() if u.replace("-", "").lower() == serial.lower()), None)


def _nested(raw: str, key: str) -> str:
    """Wert eines eingerückten Schlüssels (z. B. MCC in CarrierBundleInfoArray)."""
    m = re.search(rf"^\s+{re.escape(key)}: (.*)$", raw, re.M)
    return m.group(1).strip() if m else ""


def _b64_bool(v: str) -> str:
    try:
        return {"YES": "an", "NO": "aus"}.get(base64.b64decode(v).decode(), "–")
    except (ValueError, UnicodeDecodeError):
        return "–"


def _carrier(raw: str) -> str:
    mcc, mnc = _nested(raw, "MCC"), _nested(raw, "MNC")
    if not mcc:
        return "–"
    return CARRIERS.get((mcc, mnc.zfill(2)), f"MCC {mcc} / MNC {mnc}")


def folder_links(udid: str) -> list[tuple[str, str]]:
    """Sprungziele für den Dateimanager (KDE-AFC) – nur Ordner, die jedes iPhone/iPad hat."""
    base = f"afc://{udid}/"
    return [("Fotos und Videos", base + "DCIM/"), ("App-Dateien", base + "@apps/")]


def _kv(args: list[str]) -> tuple[int, dict[str, str]]:
    code, out = run(["ideviceinfo", *args], timeout=8)
    vals = {}
    for line in out.splitlines():
        if ": " in line and not line.startswith(" "):
            k, v = line.split(": ", 1)
            vals[k.strip()] = v.strip()
    return code, vals | {"_raw": out}


def read(p: Phone) -> Phone:
    """Details ergänzen (blockiert, ca. 1 s). Bei Problemen steht der Grund in p.state."""
    if missing():
        from .. import IMOBILE, USBMUXD, install_hint
        needs = [n for n in (IMOBILE, USBMUXD) if not n.present()] or [IMOBILE]
        p.state = f"Für Details fehlt: {', '.join(missing())} – installieren mit „{install_hint(needs)}“"
        return p
    word = next((w for w in ("iPad", "iPod") if p.usb.get("product", "").startswith(w)), "iPhone")
    u = udid_for(p.usb.get("serial", ""))
    if u is None:
        p.state = f"Verbindung zum {word} nicht möglich – läuft usbmuxd? (Kabel einmal neu einstecken)"
        return p
    p.udid = u
    udid = ["-u", u]
    code, out = run(["idevicepair", *udid, "validate"], timeout=8)
    if code != 0:
        low = out.lower()
        p.state = (f"{word} entsperren und „Diesem Computer vertrauen“ bestätigen, dann „Koppeln“."
                   if "pair" in low or "trust" in low or "password" in low else
                   f"Verbindung zum {word} nicht möglich – läuft usbmuxd? (Kabel einmal neu einstecken)")
        return p
    code, info = _kv(udid)
    if code != 0:
        p.state = f"{word} antwortet nicht – entsperren und erneut versuchen."
        return p
    p.ready = True
    p.name = info.get("DeviceName", p.name)
    ptype = info.get("ProductType", "")
    p.product_type = ptype
    p.model = MODELS.get(ptype, ptype or word)
    p.os = f"{'iPadOS' if ptype.startswith('iPad') else 'iOS'} {info.get('ProductVersion', '?')}"
    _, bat = _kv([*udid, "-q", "com.apple.mobile.battery"])
    if bat.get("BatteryCurrentCapacity", "").isdigit():
        p.battery = int(bat["BatteryCurrentCapacity"])
        p.charging = bat.get("BatteryIsCharging") == "true"
    _, disk = _kv([*udid, "-q", "com.apple.disk_usage"])
    total = disk.get("TotalDataCapacity") or disk.get("TotalDiskCapacity")
    free = disk.get("AmountDataAvailable") or disk.get("TotalDataAvailable")
    if total and free and total.isdigit() and free.isdigit():
        p.storage = (int(total), int(free))
    p.health = _battery_health(udid)
    raw = info.get("_raw", "")
    _, intl = _kv([*udid, "-q", "com.apple.international"])
    sim = SIM_STATUS.get(info.get("SIMStatus", ""), info.get("SIMStatus", "–"))
    if info.get("SIM1IsEmbedded") == "true":
        sim += " (eSIM)"
    g = info.get
    p.details = [
        ("Modellnummer", g("ModelNumber", "–") + g("RegionInfo", "")),
        ("Gerätetyp", f"{g('ProductType', '–')} ({g('HardwareModel', '–')}, {g('CPUArchitecture', '–')})"),
        ("Build", g("BuildVersion", "–")),
        ("Seriennummer (Apple)", g("SerialNumber", "–")),
        ("UDID", g("UniqueDeviceID", "–")),
        ("Telefonnummer", g("PhoneNumber", "–")),
        ("IMEI", g("InternationalMobileEquipmentIdentity", "–")),
        ("IMEI 2", g("InternationalMobileEquipmentIdentity2", "–")),
        ("Mobilfunkanbieter", _carrier(raw)),
        ("SIM", sim),
        ("Modem-Firmware", g("BasebandVersion", "–")),
        ("WLAN-Adresse", g("WiFiAddress", "–")),
        ("Bluetooth-Adresse", g("BluetoothAddress", "–")),
        ("Aktivierung", ACTIVATION.get(g("ActivationState", ""), g("ActivationState", "–"))),
        ("Aktivierungssperre (Wo ist?)", _b64_bool(_nested(raw, "fm-activation-locked"))),
        ("Code-Sperre", {"true": "an", "false": "aus"}.get(g("PasswordProtected", ""), "–")),
        ("Sprache / Region", f"{intl.get('Language', '–')} / {intl.get('Locale', '–')}"),
        ("Zeitzone", g("TimeZone", "–")),
    ]
    p.links = folder_links(u)
    return p


def _battery_health(udid: list[str]) -> dict:
    """Ladezyklen und Kapazität aus dem Akku-Controller – nicht jedes iOS liefert das."""
    code, out = run(["idevicediagnostics", *udid, "ioregentry", "AppleSmartBattery"], timeout=8)
    try:
        d = plistlib.loads(out[out.index("<?xml"):].encode()).get("IORegistry", {})
    except (ValueError, plistlib.InvalidFileException, AttributeError):
        return {}
    h = {}
    if "CycleCount" in d:
        h["cycles"] = int(d["CycleCount"])
    design = d.get("DesignCapacity")
    full = d.get("AppleRawMaxCapacity") or d.get("NominalChargeCapacity")
    if design and full:
        h["capacity"] = round(100 * full / design)
    if "Temperature" in d:
        h["temp"] = d["Temperature"] / 100
    return h


def pair(serial: str) -> tuple[bool, str]:
    udid = udid_for(serial) or serial
    code, out = run(["idevicepair", "-u", udid, "pair"], timeout=30)
    return code == 0, out.splitlines()[-1] if out else ""
