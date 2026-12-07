"""Bluetooth erkennen – nur lesend, ohne Oberfläche.

  Adapter   /sys/class/bluetooth/hciN: Anbindung (USB/PCI/UART), Treiber, USB-ID, Funksperre
  BlueZ     busctl → org.bluez GetManagedObjects: Name, Adresse, Geräte, Akku, Profile
  Firmware  Kernel-Log dieses Starts: was der Treiber beim Laden gemeldet hat
  Chip      btmgmt info (lesend, ohne root) – für BlueZ-Versionen, die Manufacturer/Version nicht melden

Distributionen: nur Werkzeuge, die mit systemd und bluez überall mitkommen (busctl ab systemd 240,
journalctl, btmgmt). Das Kernel-Log ist je nach Distribution unterschiedlich zugänglich – auf
Ubuntu/Mint z. B. nur für die Gruppe „adm“ und ohne dmesg (dmesg_restrict) –, daher mehrere Quellen.

Alle Abfragen dauern ein paar Millisekunden, laufen aber trotzdem im Hintergrund (snapshot()).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SYS_BT = Path("/sys/class/bluetooth")

# HCI-/LMP-Version → Bluetooth-Kernspezifikation
BT_VERSIONS = {0: "1.0b", 1: "1.1", 2: "1.2", 3: "2.0", 4: "2.1", 5: "3.0", 6: "4.0", 7: "4.1", 8: "4.2",
               9: "5.0", 10: "5.1", 11: "5.2", 12: "5.3", 13: "5.4", 14: "6.0", 15: "6.1"}

# Bluetooth-SIG-Firmenkennungen (Auszug) – Chiphersteller und häufige Gerätehersteller
COMPANIES = {0x0002: "Intel", 0x0006: "Microsoft", 0x000A: "Qualcomm (CSR)", 0x000D: "Texas Instruments",
             0x000F: "Broadcom", 0x001D: "Qualcomm", 0x0046: "MediaTek", 0x004C: "Apple", 0x0057: "Harman",
             0x005D: "Realtek", 0x0075: "Samsung", 0x009E: "Bose", 0x00E0: "Google", 0x012D: "Sony",
             0x0131: "Cypress"}

# USB-Hersteller-IDs (Auszug) für Geräte, deren Kennung aus dem USB-Namensraum stammt
USB_VENDORS = {"046d": "Logitech", "045e": "Microsoft", "054c": "Sony", "057e": "Nintendo", "05ac": "Apple",
               "1038": "SteelSeries", "2dc8": "8BitDo", "1d6b": "Linux Foundation (BlueZ)"}

# USB-Hersteller-ID des Adapters → Chiphersteller (wenn weder BlueZ noch btmgmt ihn nennen)
USB_CHIPS = {"8087": "Intel", "0bda": "Realtek", "0e8d": "MediaTek", "0a5c": "Broadcom",
             "0cf3": "Qualcomm Atheros", "0a12": "CSR (Qualcomm)", "13d3": "IMC Networks (Modul)",
             "0489": "Foxconn (Modul)", "04ca": "Lite-On (Modul)", "2357": "TP-Link", "0b05": "ASUS"}

BLUETOOTHD = ("/usr/lib/bluetooth/bluetoothd", "/usr/libexec/bluetooth/bluetoothd", "/usr/sbin/bluetoothd")

# BlueZ-Symbolname → Geräteart
KINDS = {"audio-headset": "Headset", "audio-headphones": "Kopfhörer", "audio-card": "Lautsprecher/Audio",
         "input-keyboard": "Tastatur", "input-mouse": "Maus", "input-gaming": "Controller",
         "input-tablet": "Grafiktablett", "phone": "Telefon", "computer": "Computer",
         "camera-video": "Kamera", "camera-photo": "Kamera", "printer": "Drucker", "modem": "Modem",
         "network-wireless": "Netzwerk", "video-display": "Bildschirm", "multimedia-player": "Medienplayer",
         "scanner": "Scanner"}

# 16-Bit-Dienstkennungen → Profil (mehrere Kennungen können dasselbe Profil ergeben)
PROFILES = {"1101": "Serielle Schnittstelle", "1105": "Datei senden (OPP)", "1106": "Dateiübertragung (FTP)",
            "1108": "Headset (HSP)", "1112": "Headset (HSP)", "110a": "Audio-Quelle (A2DP)",
            "110b": "Audio (A2DP)", "110c": "Fernbedienung (AVRCP)", "110e": "Fernbedienung (AVRCP)",
            "1115": "Netzwerk (PAN)", "1116": "Netzwerk (PAN)", "111e": "Freisprechen (HFP)",
            "111f": "Freisprechen (HFP)", "1124": "Eingabegerät (HID)", "112f": "Telefonbuch (PBAP)",
            "1132": "Nachrichten (MAP)", "180f": "Akkustand", "1812": "Eingabegerät (HID über LE)",
            "184e": "LE Audio", "1850": "LE Audio"}
BASE_UUID = "-0000-1000-8000-00805f9b34fb"

# Kernel-Meldungen, die etwas über Chip und Firmware sagen (Intel, Realtek, MediaTek, Broadcom, Qualcomm …)
FW_LINE = re.compile(r"firmware|fw version|fw build|hw/sw version|build \d|version|patch|loading|downloading|"
                     r"chip id|rom.?version|hci_ver|lmp_ver", re.I)
FW_NOISE = re.compile(r"waiting for|device booted|bootloader|setup in|loaded in|reset|rf_kill|opcode", re.I)
FW_FILE = re.compile(r"[\w-]+/[\w.+-]+\.(?:sfi|bseq|ddc|bin|hcd|tlv|nvm|dfu)\b")
FW_VERSION = [re.compile(p, re.I) for p in (
    r"firmware revision\s+(.+)", r"firmware timestamp\s+(.+)", r"fw version\s+(\S+)", r"fw build\s+(.+)",
    r"hw/sw version:\s*(.+)", r"patch version:?\s*(\S+)", r"(\(\d{3}\.\d{3}\.\d{3}\) build \d+)",
    r"firmware \w+ (0x\S+ build 0x\S+)")]


@dataclass
class Adapter:
    hci: str                       # „hci0“
    bus: str = "–"                 # usb | pci | serial | sdio …
    driver: str = "–"              # Kerneltreiber, z. B. „btusb“
    module: str = ""               # Kernelmodul, wenn anders benannt
    helpers: list[str] = field(default_factory=list)  # geladene Hersteller-Hilfsmodule (btintel, btrtl …)
    usb: dict | None = None        # vid, pid, bcd, path, product, manufacturer, speed
    pci: str = ""                  # „8086:a0f0“
    soft_blocked: bool = False
    hard_blocked: bool = False
    props: dict = field(default_factory=dict)  # BlueZ Adapter1 (leer, wenn der Dienst nicht läuft)
    log: list[str] = field(default_factory=list)  # Firmware-Meldungen aus dem Kernel-Log
    log_note: str = ""             # warum das Kernel-Log fehlt (Rechte o. Ä.)
    mgmt: dict = field(default_factory=dict)   # btmgmt info: version, manufacturer

    @property
    def address(self) -> str:
        return self.props.get("Address") or _read(SYS_BT / self.hci / "address") or "–"

    @property
    def name(self) -> str:
        return self.props.get("Alias") or self.props.get("Name") or self.hci

    @property
    def chip(self) -> str:
        """Chiphersteller und Produkt, so gut es sich ermitteln lässt."""
        m = self.props.get("Manufacturer", self.mgmt.get("manufacturer"))
        maker = COMPANIES.get(m, f"Firmenkennung {m}") if isinstance(m, int) else ""
        product = (self.usb or {}).get("product", "")
        if not maker and self.usb:
            maker = USB_CHIPS.get(self.usb["vid"], "") or (self.usb.get("manufacturer") or "").strip()
        return " – ".join(x for x in (maker, product) if x) or "–"

    @property
    def bt_version(self) -> str:
        v = self.props.get("Version", self.mgmt.get("version"))
        if not isinstance(v, int):  # ältere BlueZ-Versionen melden sie nicht – Realtek steht im Log
            m = next((re.search(r"hci_ver=([0-9a-f]+)", line) for line in self.log if "hci_ver=" in line), None)
            v = int(m.group(1), 16) if m else None
        return f"Bluetooth {BT_VERSIONS.get(v, '?')} (HCI {v})" if v is not None else "–"

    @property
    def firmware(self) -> str:
        """Firmware laut Treiber; ohne Meldung die USB-Geräteversion."""
        for line in reversed(self.log):  # die letzte Meldung gilt (nach erneutem Laden)
            for rx in FW_VERSION:
                if m := rx.search(line):
                    return m.group(1).strip().rstrip(",")
        f = self.firmware_file
        if f:
            return f
        if self.usb:
            return f"{self.usb['fw']}  (bcdDevice 0x{self.usb['bcd']})"
        return "–"

    @property
    def firmware_file(self) -> str:
        for line in reversed(self.log):
            if m := FW_FILE.search(line):
                return m.group(0)
        return ""


@dataclass
class Device:
    path: str                      # D-Bus-Pfad, z. B. /org/bluez/hci0/dev_AA_BB_…
    props: dict
    battery: int | None = None

    def get(self, key: str, default=None):
        return self.props.get(key, default)

    @property
    def name(self) -> str:
        return self.get("Alias") or self.get("Name") or self.get("Address", "Unbekanntes Gerät")

    @property
    def adapter(self) -> str:
        return self.get("Adapter", "").rsplit("/", 1)[-1]

    @property
    def connected(self) -> bool:
        return bool(self.get("Connected"))

    @property
    def paired(self) -> bool:
        return bool(self.get("Paired") or self.get("Bonded"))

    @property
    def kind(self) -> str:
        return KINDS.get(self.get("Icon", ""), "Gerät")

    @property
    def profiles(self) -> list[str]:
        out = []
        for u in self.get("UUIDs", []):
            u = u.lower()
            short = u[4:8] if u.startswith("0000") and u.endswith(BASE_UUID) else ""
            p = PROFILES.get(short)
            if p and p not in out:
                out.append(p)
        return out

    @property
    def device_id(self) -> tuple[str, str, str, str] | None:
        """(Herkunft, Hersteller, Produkt, Version) aus der Modalias, z. B. usb:v046DpB023d0010."""
        m = re.fullmatch(r"(\w+):v([0-9A-Fa-f]{4})p([0-9A-Fa-f]{4})d([0-9A-Fa-f]{4})", self.get("Modalias", ""))
        if not m:
            return None
        src, v, p, d = m.groups()
        if src == "bluetooth":
            vendor = COMPANIES.get(int(v, 16), f"Firmenkennung 0x{v.upper()}")
        else:
            vendor = USB_VENDORS.get(v.lower(), f"USB-Hersteller {v.lower()}")
        return src, vendor, f"{v.lower()}:{p.lower()}", d.lower()

    @property
    def version(self) -> str:
        """Geräteversion aus der Device-ID – bei vielen Geräten die Firmware-Version."""
        did = self.device_id
        if not did:
            return "wird über Bluetooth nicht gemeldet"
        d = did[3]
        return f"{int(d[:2], 16)}.{d[2:]}  (Device-ID 0x{d})"


@dataclass
class Snapshot:
    adapters: list[Adapter]
    devices: list[Device]
    service: bool                  # BlueZ antwortet
    error: str = ""


# ---------------------------------------------------------------- sysfs
def _read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def _link_name(p: Path) -> str:
    try:
        return p.resolve(strict=True).name
    except OSError:
        return ""


def adapter_names() -> list[str]:
    """hci0, hci1 … – Verbindungen (hci0:256) zählen nicht."""
    return sorted(p.name for p in SYS_BT.glob("hci*") if ":" not in p.name) if SYS_BT.exists() else []


def read_adapter(hci: str) -> Adapter:
    a = Adapter(hci)
    dev = SYS_BT / hci / "device"
    if not dev.exists():
        return a
    a.bus = _link_name(dev / "subsystem") or "–"
    a.driver = _link_name(dev / "driver") or "–"
    mod = _link_name(dev / "driver" / "module")
    a.module = mod if mod and mod != a.driver else ""
    a.helpers = [m for m in ("btintel", "btrtl", "btmtk", "btbcm", "btqca", "btmrvl", "btnxpuart")
                 if Path("/sys/module", m).exists()]
    if a.bus == "usb":
        u = dev.resolve().parent  # Schnittstelle → USB-Gerät
        bcd = _read(u / "bcdDevice")
        if bcd:
            a.usb = {"vid": _read(u / "idVendor"), "pid": _read(u / "idProduct"), "bcd": bcd,
                     "fw": f"{int(bcd[:2], 16)}.{bcd[2:]}", "path": u.name, "product": _read(u / "product"),
                     "manufacturer": _read(u / "manufacturer"), "speed": int(_read(u / "speed") or 0)}
    elif a.bus == "pci":
        v, d = _read(dev / "vendor"), _read(dev / "device")
        a.pci = f"{v.removeprefix('0x')}:{d.removeprefix('0x')}" if v else ""
    for rf in (SYS_BT / hci).glob("rfkill*"):
        a.soft_blocked = _read(rf / "soft") == "1"
        a.hard_blocked = _read(rf / "hard") == "1"
    return a


# ---------------------------------------------------------------- Kernel-Log
def firmware_lines(log: str, hci: str) -> list[str]:
    """Firmware-/Chip-Meldungen eines Adapters aus dem Kernel-Log, ohne Präfix und doppelte Zeilen."""
    prefix = f"{hci}: "
    out: list[str] = []
    for line in log.splitlines():
        i = line.find(prefix)
        if i < 0 or "Bluetooth" not in line[:i]:
            continue
        msg = line[i + len(prefix):].strip()
        if FW_LINE.search(msg) and not FW_NOISE.search(msg) and msg not in out:
            out.append(msg)
    return out[-10:]


def _stdout(cmd: list[str], timeout: float = 5) -> str | None:
    """Nur stdout (Warnungen auf stderr würden JSON und Log verfälschen); None bei Fehler."""
    exe = shutil.which(cmd[0]) or shutil.which(cmd[0], path="/usr/sbin:/sbin")  # Debian: Teile in sbin
    if not exe:
        return None
    try:
        p = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def kernel_log_from_file(text: str) -> str:
    """Klassische Logdatei (rsyslog, z. B. /var/log/kern.log): nur der Teil seit dem letzten Start."""
    i = text.rfind("Linux version ")
    return text[text.rfind("\n", 0, i) + 1:] if i >= 0 else text


def kernel_log() -> tuple[str, str]:
    """(Kernel-Log dieses Starts, Hinweis falls nicht lesbar). Reihenfolge: journald, dmesg, Logdatei."""
    cmd = ["journalctl", "-k", "-b", "-o", "cat", "--no-pager", "-q"]
    out = _stdout([*cmd, "-g", "Bluetooth: hci"])
    if out is None:  # keine Treffer, journalctl ohne PCRE2 oder kein journald
        out = _stdout(cmd, timeout=8)
    if out:  # ohne Leserechte zeigt journalctl nur das eigene Benutzer-Journal – ohne Kernel-Meldungen
        return out, ""
    out = _stdout(["dmesg"])  # auf Ubuntu/Mint meist gesperrt (kernel.dmesg_restrict = 1)
    if out:
        return out, ""
    for f in ("/var/log/kern.log", "/var/log/messages", "/var/log/syslog"):
        try:
            return kernel_log_from_file(Path(f).read_text(errors="replace")), ""
        except OSError:
            continue
    return "", ("Kernel-Log nicht lesbar – dafür den Benutzer in die Gruppe „adm“ (Ubuntu/Mint) bzw. "
                "„systemd-journal“ (andere) aufnehmen und neu anmelden.")


def parse_btmgmt(text: str) -> dict:
    """btmgmt info → {"version": 12, "manufacturer": 2}."""
    m = re.search(r"version (\d+) manufacturer (\d+)", text)
    return {"version": int(m.group(1)), "manufacturer": int(m.group(2))} if m else {}


def btmgmt_info(hci: str) -> dict:
    out = _stdout(["btmgmt", "--index", hci.removeprefix("hci"), "info"], timeout=3)
    return parse_btmgmt(out or "")


def bluez_installed() -> bool:
    return any(Path(p).exists() for p in BLUETOOTHD) or bool(shutil.which("bluetoothd"))


# ---------------------------------------------------------------- BlueZ
def _unwrap(v):
    """busctl-JSON: Varianten {"type": …, "data": …} auspacken."""
    if isinstance(v, dict) and set(v) == {"type", "data"}:
        return _unwrap(v["data"])
    if isinstance(v, dict):
        return {k: _unwrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    return v


def parse_objects(text: str) -> dict[str, dict[str, dict]]:
    """Ausgabe von busctl --json=short call … GetManagedObjects → {Pfad: {Schnittstelle: {Eigenschaft: Wert}}}."""
    data = json.loads(text)["data"][0]
    return {path: _unwrap(ifaces) for path, ifaces in data.items()}


def bluez_objects() -> tuple[dict[str, dict[str, dict]] | None, str]:
    out = _stdout(["busctl", "--system", "--json=short", "call", "org.bluez", "/",
                   "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"], timeout=4)
    if out is None:
        if not shutil.which("busctl"):
            return None, "busctl fehlt (gehört zu systemd, ab Version 240)"
        return None, "" if bluez_installed() else "BlueZ ist nicht installiert (Paket bluez)"
    try:
        return parse_objects(out), ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return None, f"Antwort von BlueZ nicht lesbar: {e}"


def devices_from(objects: dict[str, dict[str, dict]]) -> list[Device]:
    devs = []
    for path, ifaces in objects.items():
        if "org.bluez.Device1" not in ifaces:
            continue
        bat = ifaces.get("org.bluez.Battery1", {}).get("Percentage")
        devs.append(Device(path, ifaces["org.bluez.Device1"], bat if isinstance(bat, int) else None))
    # verbundene zuerst, dann gekoppelte, jeweils nach Name
    return sorted(devs, key=lambda d: (not d.connected, not d.paired, d.name.lower()))


# ---------------------------------------------------------------- alles zusammen
_log_cache: dict[tuple[str, str], tuple[list[str], str]] = {}
_mgmt_cache: dict[tuple[str, str], dict] = {}


def snapshot() -> Snapshot:
    adapters = [read_adapter(h) for h in adapter_names()]
    # Kernel-Log nur lesen, wenn ein Adapter neu ist (Firmware ändert sich erst beim erneuten Laden)
    keys = [(a.hci, (a.usb or {}).get("path", a.pci)) for a in adapters]
    if any(k not in _log_cache for k in keys):
        log, note = kernel_log()
        for a, k in zip(adapters, keys):
            _log_cache[k] = (firmware_lines(log, a.hci), note)
    for a, k in zip(adapters, keys):
        a.log, a.log_note = _log_cache.get(k, ([], ""))
    objects, err = bluez_objects() if adapters else ({}, "")
    for a, k in zip(adapters, keys):
        a.props = (objects or {}).get(f"/org/bluez/{a.hci}", {}).get("org.bluez.Adapter1", {})
        # ältere BlueZ (z. B. 5.64 in Ubuntu 22.04) melden Chiphersteller und Version nicht
        if not isinstance(a.props.get("Version"), int):
            if k not in _mgmt_cache:
                _mgmt_cache[k] = btmgmt_info(a.hci)
            a.mgmt = _mgmt_cache[k]
    if objects is None:
        return Snapshot(adapters, [], False, err)
    return Snapshot(adapters, devices_from(objects), True)
