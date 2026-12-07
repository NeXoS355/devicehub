"""Verfügbare Gerätemodule – Reihenfolge = Reihenfolge in der Seitenleiste.

REGISTRY beschreibt jedes Modul, ohne es zu importieren: Name, Symbol, Kurzbeschreibung und was es
braucht. So kann die App abgeschaltete Module gar nicht erst laden (keine Abfragen, kein Hinweis auf
fehlende Programme) und die Einstellungsseite trotzdem alle zeigen.

Ein- oder ausgeschaltet ist ein Modul nach der Wahl in den Einstellungen (Abschnitt „app“, Schlüssel
„modules“); ohne eigene Wahl ist es an, sobald alles da ist, was es braucht.

Neuer Gerätetyp: Ordner unter devices/ (siehe base.py) und hier einen Eintrag anlegen. Importe erst
in ModuleInfo.load(), damit z. B. der Tastatur-Dienst dieses Paket nutzt, ohne PyQt zu laden.
"""

from __future__ import annotations

import importlib
import importlib.util
import shutil
from dataclasses import dataclass, field
from pathlib import Path


FAMILIES = {  # Paketverwaltung je Distributionsfamilie (core.system.os_family)
    "debian": ("Debian / Ubuntu / Mint", "sudo apt install"),
    "fedora": ("Fedora / RHEL", "sudo dnf install"),
    "arch": ("Arch / CachyOS / Manjaro", "sudo pacman -S --needed"),
}


@dataclass(frozen=True)
class Need:
    """Etwas, das ein Modul braucht.

    kind: bin (Programm), py (Python-Modul) oder file (Datei, z. B. GStreamer-Plugin – paths sind Globs).
    Paketnamen je Familie; mehrere durch Leerzeichen. Leer = nicht in den Paketquellen, dann gilt note/url.
    """
    kind: str
    name: str                         # Programm / Python-Modul / Anzeigename bei file
    arch: str = ""
    debian: str = ""
    fedora: str = ""
    purpose: str = ""                 # bei optionalen: wofür, z. B. „Bildschirm-Sync“
    paths: tuple[str, ...] = ()       # weitere Orte (bin) bzw. Globs ab / (file)
    label: str = ""                   # Anzeigename, wenn name nichtssagend ist (z. B. Python-Modul „gi“)
    note: str = ""                    # Hinweis, wenn es kein normales Paket gibt
    url: str = ""                     # Bezugsquelle außerhalb der Paketquellen

    def present(self) -> bool:
        if self.kind == "py":
            try:
                return importlib.util.find_spec(self.name) is not None
            except (ImportError, ValueError):
                return False
        if self.kind == "file":
            return any(next(Path("/").glob(g.lstrip("/")), None) for g in self.paths)
        return bool(shutil.which(self.name)) or any(Path(p).exists() for p in self.paths)

    def package(self, family: str) -> str:
        """Paketname(n) für die Familie; "" = nicht in den Paketquellen."""
        return {"arch": self.arch, "debian": self.debian, "fedora": self.fedora}.get(family, "")

    @property
    def title(self) -> str:
        return self.label or self.name


@dataclass(frozen=True)
class ModuleInfo:
    key: str                          # Konfigurationsabschnitt, wie DeviceModule.key
    title: str
    kind: str                         # Symbol/Kennfarbe (ui.theme.HUES)
    target: str                       # „paket.modul:Klasse“ relativ zu devicehub.devices
    summary: str                      # was das Modul kann, eine Zeile
    needs: tuple[Need, ...] = field(default_factory=tuple)      # notwendig – ohne sie läuft das Modul nicht
    optional: tuple[Need, ...] = field(default_factory=tuple)   # schalten einzelne Funktionen frei
    probe: str = ""                   # billige Geräteprüfung ohne das Modul zu laden (PROBES)

    def device_present(self) -> bool | None:
        """Ist ein passendes Gerät da? None = lässt sich ohne das Modul nicht sagen."""
        fn = PROBES.get(self.probe)
        try:
            return fn() if fn else None
        except OSError:
            return None

    def missing(self) -> list[Need]:
        return [n for n in self.needs if not n.present()]

    def missing_optional(self) -> list[Need]:
        return [n for n in self.optional if not n.present()]

    def load(self) -> type:
        mod, cls = self.target.split(":")
        return getattr(importlib.import_module(f"{__name__}.{mod}"), cls)


# Paketnamen nach bestem Wissen für Arch, Debian/Ubuntu und Fedora; in der App geprüft wird nur, ob das
# Programm/Modul da ist – ein falscher Name zeigt sich also höchstens als nicht passender Befehl.
EVDEV = Need("py", "evdev", "python-evdev", "python3-evdev", "python3-evdev", label="python-evdev")
GOBJECT = Need("py", "gi", "python-gobject", "python3-gi", "python3-gobject", label="python-gobject")
GST_PIPEWIRE = Need("file", "GStreamer-PipeWire-Plugin", "gst-plugin-pipewire", "gstreamer1.0-pipewire",
                    "pipewire-gstreamer", purpose="Bildschirm- und Musik-Sync",
                    paths=("/usr/lib*/gstreamer-1.0/libgstpipewire.so", "/usr/lib/*/gstreamer-1.0/libgstpipewire.so"))
GST_GIR = Need("file", "GStreamer für Python", "gstreamer gst-plugins-base",
               "gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0", "gstreamer1 gstreamer1-plugins-base",
               purpose="Bildschirm- und Musik-Sync",
               paths=("/usr/lib*/girepository-1.0/GstApp-1.0.typelib", "/usr/lib/*/girepository-1.0/GstApp-1.0.typelib"))
IMOBILE = Need("bin", "ideviceinfo", "libimobiledevice", "libimobiledevice-utils", "libimobiledevice-utils",
               purpose="iPhone/iPad: Akku, Speicher, Backup", label="libimobiledevice")
USBMUXD = Need("bin", "usbmuxd", "usbmuxd", "usbmuxd", "usbmuxd", purpose="iPhone/iPad: Verbindung",
               paths=("/usr/sbin/usbmuxd", "/usr/bin/usbmuxd"))
IDEVICERESTORE = Need("bin", "idevicerestore", "", "idevicerestore", "idevicerestore", purpose="iPhone/iPad-Update",
                      note="Arch: eigenes PKGBUILD – Knopf „Fehlende Programme installieren“ unter Mobile → Update")
ADB = Need("bin", "adb", "android-tools", "adb", "android-tools", purpose="Android: Akku, Speicher, Details")
KDECONNECT = Need("bin", "kdeconnect-cli", "kdeconnect", "kdeconnect", "kde-connect",
                  purpose="Telefon kabellos (KDE Connect)", label="KDE Connect", paths=("/usr/bin/kdeconnectd",))
KIO_EXTRAS = Need("bin", "kioclient", "kio-extras", "kio-extras", "kio-extras",
                  purpose="Telefon-Ordner im Dateimanager", label="kio-extras", paths=("/usr/bin/dolphin",))

REGISTRY: list[ModuleInfo] = [
    ModuleInfo("headset", "Headset", "headset", "headset.module:HeadsetModule",
               "Akku, Sidetone, ChatMix, Equalizer",
               (Need("bin", "headsetcontrol", "headsetcontrol", "headsetcontrol", "headsetcontrol",
                     url="https://github.com/Sapd/HeadsetControl",
                     note="nicht in allen Paketquellen – sonst von GitHub bauen"),),
               (Need("bin", "pipewire", "pipewire", "pipewire", "pipewire", purpose="Software-Equalizer"),
                Need("bin", "pactl", "libpulse", "pulseaudio-utils", "pulseaudio-utils",
                     purpose="Software-Equalizer als Standardausgabe setzen"))),
    ModuleInfo("keyboard", "Tastatur", "keyboard", "keyboard.module:KeyboardModule",
               "G-Tasten mit Makros und Programmen (Logitech G710+)", (EVDEV,), probe="g710"),
    ModuleInfo("mouse", "Maus", "mouse", "mouse.module:MouseModule",
               "Profile, DPI-Stufen, Tasten, Beleuchtung (libratbag)",
               (Need("bin", "ratbagd", "libratbag", "ratbagd", "libratbag-ratbagd",
                     paths=("/usr/bin/ratbagd", "/usr/sbin/ratbagd"), label="libratbag (ratbagd)"), GOBJECT)),
    ModuleInfo("controller", "Controller", "controller", "controller.module:ControllerModule",
               "Live-Test, Stick-Drift, Vibration, Akku, Lightbar", (EVDEV,), probe="gamepad"),
    ModuleInfo("phone", "Mobile", "phone", "phone.module:PhoneModule",
               "iPhone/iPad/Android: Akku, Speicher, Dateien, Backup, Update", (),
               (IMOBILE, USBMUXD, IDEVICERESTORE, ADB, KDECONNECT,
                Need("py", "gi", "python-gobject", "python3-gi", "python3-gobject",
                     purpose="KDE-Connect-Anbindung", label="python-gobject"), KIO_EXTRAS), probe="apple"),
    ModuleInfo("camera", "Webcam", "camera", "camera.module:CameraModule",
               "Vorschau, Bildregler, Einstellungen merken",
               (Need("bin", "v4l2-ctl", "v4l-utils", "v4l-utils", "v4l-utils", label="v4l-utils"),
                Need("bin", "ffmpeg", "ffmpeg", "ffmpeg", "ffmpeg-free")), probe="webcam"),
    ModuleInfo("vr", "VR", "vr", "vr.module:VRModule",
               "Oculus Rift: Anschluss-Prüfung, Firmware, Seriennummern", probe="rift"),
    ModuleInfo("hue", "Licht", "light", "hue.module:HueModule",
               "Philips Hue: Lampen, Szenen, Bildschirm- und Musik-Sync", (),
               (Need("py", "gi", "python-gobject", "python3-gi", "python3-gobject",
                     purpose="Bildschirm- und Musik-Sync", label="python-gobject"), GST_GIR, GST_PIPEWIRE,
                Need("py", "numpy", "python-numpy", "python3-numpy", "python3-numpy",
                     purpose="schnellere Bildauswertung beim Sync", label="numpy"))),
    ModuleInfo("monitors", "Monitore", "monitor", "monitor.module:MonitorModule",
               "Helligkeit, Kontrast, Farbe, Eingang (DDC/CI)",
               (Need("bin", "ddcutil", "ddcutil", "ddcutil", "ddcutil"),)),
    ModuleInfo("bluetooth", "Bluetooth", "bluetooth", "bluetooth.module:BluetoothModule",
               "Verbundene Geräte, Treiber und Firmware des Adapters",
               (Need("bin", "bluetoothd", "bluez", "bluez", "bluez", label="BlueZ",
                     paths=("/usr/lib/bluetooth/bluetoothd", "/usr/libexec/bluetooth/bluetoothd",
                            "/usr/sbin/bluetoothd")),),
               (Need("bin", "btmgmt", "bluez-utils", "bluez", "bluez",
                     purpose="Chip und Bluetooth-Version bei älteren BlueZ-Versionen"),), probe="bluetooth"),
]


# ---------------------------------------------------------------- Geräteprüfung ohne Modul (nur sysfs)
def _usb_ids() -> set[tuple[str, str]]:
    out = set()
    for d in Path("/sys/bus/usb/devices").glob("[0-9]*"):
        try:
            out.add(((d / "idVendor").read_text().strip(), (d / "idProduct").read_text().strip()))
        except OSError:
            continue
    return out


def _webcam() -> bool:
    for v in Path("/sys/class/video4linux").glob("video*"):
        usb = (v / "device").resolve().parent
        try:
            if (usb / "idVendor").read_text().strip() != "2833":  # Rift-Sensoren gehören zu VR
                return True
        except OSError:
            return True  # keine USB-Kamera (z. B. eingebaut über PCI) – zählt trotzdem
    return False


def _apple() -> bool | None:
    # iPhone/iPad: Apple mit Produkt-ID 0x12xx; Android lässt sich ohne adb nicht sicher erkennen
    return True if any(v == "05ac" and p.startswith("12") for v, p in _usb_ids()) else None


PROBES = {
    "g710": lambda: ("046d", "c24d") in _usb_ids(),
    "gamepad": lambda: any(Path("/dev/input/by-id").glob("*-event-joystick")) or any(Path("/dev/input").glob("js*")),
    "apple": _apple,
    "webcam": _webcam,
    "rift": lambda: any(v == "2833" for v, _ in _usb_ids()),
    "bluetooth": lambda: any(p for p in Path("/sys/class/bluetooth").glob("hci*") if ":" not in p.name)
    if Path("/sys/class/bluetooth").exists() else False,
}


def enabled(info: ModuleInfo, choices: dict) -> bool:
    """Eigene Wahl aus den Einstellungen, sonst: an, wenn alles Nötige installiert ist."""
    choice = choices.get(info.key)
    return choice if isinstance(choice, bool) else not info.missing()


def install_command(needs: list[Need], family: str) -> str:
    """Befehl, der die Pakete für eine Distributionsfamilie installiert ("" = nichts in den Paketquellen)."""
    pkgs = " ".join(dict.fromkeys(p for n in needs for p in n.package(family).split()))
    return f"{FAMILIES[family][1]} {pkgs}" if pkgs and family in FAMILIES else ""


def install_hint(needs: list[Need], family: str | None = None) -> str:
    """Kurzer Hinweis für Meldungen in den Modulen: Befehl für dieses System, sonst die Paketnamen."""
    if not needs:
        return ""
    if family is None:
        from ..core.system import os_family  # erst hier: core.system lädt PyQt
        family = os_family()
    cmd = install_command(needs, family)
    if cmd:
        return cmd
    return "Paket " + ", ".join(dict.fromkeys(n.package("arch") or n.title for n in needs))


def modules() -> list[type]:
    """Alle Modulklassen (lädt jedes Modul) – für Werkzeuge und Tests; die App nutzt REGISTRY."""
    return [info.load() for info in REGISTRY]
