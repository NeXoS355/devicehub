"""Bluetooth-Modul: Adapter und aktuelle Geräte anzeigen; Treiber, Chip und Firmware im Reiter „Info“."""

from __future__ import annotations

import os
import shutil

from PyQt6.QtCore import QProcess, QTimer
from PyQt6.QtWidgets import QGroupBox, QLabel, QPushButton, QWidget

from ...core.system import background, dir_signature, usb_speed_text
from ...ui.widgets import form_layout, hbox, hint, page, repolish
from ..base import DeviceModule
from . import bluez

POLL_MS = 3000
LINUX_FIRMWARE = "Systemupdates (Paket linux-firmware; der Treiber lädt sie beim Start in den Chip)"


# Bluetooth-Einstellungen je Desktop (XDG_CURRENT_DESKTOP enthält …) → Programme in Vorzugsreihenfolge
SETTINGS = [
    ("KDE", [("systemsettings", ["kcm_bluetooth"]), ("systemsettings5", ["kcm_bluetooth"])]),
    ("GNOME", [("gnome-control-center", ["bluetooth"])]),          # Ubuntu, Zorin, Pop!_OS (bis 22.04)
    ("UNITY", [("gnome-control-center", ["bluetooth"])]),
    ("BUDGIE", [("gnome-control-center", ["bluetooth"])]),
    ("COSMIC", [("cosmic-settings", ["bluetooth"])]),
    ("X-CINNAMON", [("blueman-manager", []), ("blueberry", [])]),  # Linux Mint
    ("CINNAMON", [("blueman-manager", []), ("blueberry", [])]),
]
FALLBACK = [("blueman-manager", []), ("blueberry", []), ("gnome-control-center", ["bluetooth"]),
            ("systemsettings", ["kcm_bluetooth"])]


def settings_command() -> tuple[str, list[str]] | None:
    """Passendes Einstellungsprogramm für die laufende Desktop-Umgebung, sonst irgendein vorhandenes."""
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    preferred = [c for name, cmds in SETTINGS if name in desktops for c in cmds]
    return next(((p, a) for p, a in preferred + FALLBACK if shutil.which(p)), None)


def _yes(v) -> str:
    return "ja" if v else "nein"


class BluetoothModule(DeviceModule):
    key = "bluetooth"
    title = "Bluetooth"
    kind = "bluetooth"

    def __init__(self, host) -> None:
        super().__init__(host)
        self.snap = bluez.Snapshot([], [], False)
        self.busy = False
        self.sig: frozenset[str] = frozenset()

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        return [("Übersicht", self.build_overview())]

    def start(self) -> None:
        self.timer.start()
        self.poll()

    def on_window_shown(self) -> None:
        self.poll()

    def set_background(self, background: bool) -> None:
        if background:  # im Tray nur An-/Abstecken des Adapters beobachten (billig über sysfs)
            self.timer.stop()
            self.bg_timer = getattr(self, "bg_timer", None) or QTimer(self, interval=15_000, timeout=self.poll_bg)
            self.bg_timer.start()
        else:
            if getattr(self, "bg_timer", None):
                self.bg_timer.stop()
            self.timer.start()

    def available(self) -> bool:
        return bool(self.snap.adapters)

    def status_text(self) -> str:
        s = self.snap
        if not s.adapters:
            return ""
        if not s.service:
            return "BlueZ fehlt" if "nicht installiert" in s.error else "Dienst läuft nicht"
        if not any(a.props.get("Powered") for a in s.adapters):
            return "ausgeschaltet"
        n = sum(d.connected for d in s.devices)
        return f"{n} verbunden" if n else "kein Gerät verbunden"

    def device_info(self) -> list:
        from ...core.deviceinfo import DEFAULT_TOOL, Target
        out = []
        for a in self.snap.adapters:
            notes = (["Kernel-Meldungen zur Firmware (dieser Start):", *a.log] if a.log else
                     [a.log_note] if a.log_note else [])
            out.append(Target(f"Adapter {a.hci} – {a.name}" if a.name != a.hci else f"Adapter {a.hci}",
                              a.firmware, LINUX_FIRMWARE, self.adapter_details(a), notes))
        for d in self.snap.devices:
            if d.connected or d.paired:
                out.append(Target(d.name, d.version, DEFAULT_TOOL, self.device_details(d)))
        return out

    # ================================================== Angaben für „Info“
    @staticmethod
    def adapter_details(a: bluez.Adapter) -> list[tuple[str, str]]:
        drv = a.driver + (f" (Modul {a.module})" if a.module else "")
        if a.helpers:
            drv += f", Hersteller-Hilfsmodul {', '.join(a.helpers)}"
        rows = [("Treiber", drv), ("Chip", a.chip), ("Version", a.bt_version), ("Adresse", a.address)]
        if a.usb:
            u = a.usb
            rows += [("USB-ID / Port", f"{u['vid']}:{u['pid']} @ {u['path']}"),
                     ("Verbindung", usb_speed_text(u["speed"])),
                     ("USB-Geräteversion", f"{u['fw']}  (bcdDevice 0x{u['bcd']})")]
        elif a.pci:
            rows.append(("PCI-ID", a.pci))
        else:
            rows.append(("Anbindung", a.bus))
        if a.firmware_file:
            rows.append(("Firmware-Datei", a.firmware_file))
        roles = a.props.get("Roles")
        if roles:
            rows.append(("Rollen", ", ".join(roles)))
        bz = bluez.Device("", {"Modalias": a.props.get("Modalias", "")}).device_id
        if bz:  # BlueZ meldet seine eigene Version als Device-ID des Adapters
            rows.append(("BlueZ", f"{int(bz[3][:2], 16)}.{int(bz[3][2:], 16)}"))
        return rows

    @staticmethod
    def device_details(d: bluez.Device) -> list[tuple[str, str]]:
        rows = [("Art", d.kind), ("Adresse", d.get("Address", "–") + (f" ({d.get('AddressType')})" if d.get("AddressType") else "")),
                ("Adapter", d.adapter or "–")]
        did = d.device_id
        if did:
            rows += [("Hersteller", did[1]), ("Geräte-ID", f"{did[2]} ({did[0]})")]
        if d.battery is not None:
            rows.append(("Akku", f"{d.battery} %"))
        if d.get("RSSI") is not None:
            rows.append(("Signal", f"{d.get('RSSI')} dBm"))
        if d.get("Class"):
            rows.append(("Geräteklasse", f"0x{d.get('Class'):06x}"))
        rows += [("Gekoppelt / vertraut", f"{_yes(d.paired)} / {_yes(d.get('Trusted'))}"),
                 ("Profile", ", ".join(d.profiles) or "–")]
        return rows

    # ================================================== Seite
    def build_overview(self) -> QWidget:
        w, v = page()
        self.lbl_name = QLabel("Bluetooth")
        self.lbl_name.setObjectName("deviceName")
        v.addWidget(self.lbl_name)
        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        v.addWidget(self.lbl_state)
        self.con_box = QGroupBox("Verbunden")
        self.con_form = form_layout(self.con_box)
        v.addWidget(self.con_box)
        self.pair_box = QGroupBox("Gekoppelt, nicht verbunden")
        self.pair_form = form_layout(self.pair_box)
        v.addWidget(self.pair_box)
        cmd = settings_command()
        if cmd:
            btn = QPushButton("Bluetooth-Einstellungen öffnen")
            btn.clicked.connect(lambda: QProcess.startDetached(*cmd))
            v.addWidget(hbox(btn, stretch_first=False, stretch_end=True))
        v.addWidget(hint("Koppeln, Verbinden und Ein-/Ausschalten erledigen die Bluetooth-Einstellungen des "
                         "Desktops. Treiber, Chip und Firmware des Adapters stehen im Reiter „Info“."))
        v.addStretch()
        return w

    def poll(self) -> None:
        if self.busy:
            return
        self.busy = True
        background(bluez.snapshot, self.apply)

    def poll_bg(self) -> None:
        sig = dir_signature("/sys/class/bluetooth")
        if sig != self.sig:
            self.poll()

    def apply(self, snap: bluez.Snapshot) -> None:
        self.busy = False
        self.sig = dir_signature("/sys/class/bluetooth")
        self.snap = snap
        self.render()
        self.host.status_changed()

    def render(self) -> None:
        s = self.snap
        a = s.adapters[0] if s.adapters else None
        self.lbl_name.setText(a.name if a and a.name != a.hci else "Bluetooth")
        state, problem = self.state_text(s)
        self.lbl_state.setText(state)
        self.lbl_state.setProperty("state", "rec" if problem else "empty")
        repolish(self.lbl_state)
        for form in (self.con_form, self.pair_form):
            while form.rowCount():
                form.removeRow(0)
        for d in s.devices:
            if d.connected:
                self.con_form.addRow(d.name, QLabel(self.device_line(d)))
            elif d.paired:
                self.pair_form.addRow(d.name, QLabel(d.kind))
        if not self.con_form.rowCount():
            self.con_form.addRow(QLabel("Kein Gerät verbunden."))
        self.pair_box.setVisible(self.pair_form.rowCount() > 0)

    @staticmethod
    def state_text(s: bluez.Snapshot) -> tuple[str, bool]:
        """(Zustandszeile, Problem?)"""
        if not s.service:
            return (s.error or "Der Bluetooth-Dienst läuft nicht – einschalten mit "
                    "„sudo systemctl enable --now bluetooth“.", True)
        parts = []
        for a in s.adapters:
            if a.hard_blocked:
                parts.append(f"{a.hci}: per Schalter/Taste gesperrt")
            elif a.soft_blocked:
                parts.append(f"{a.hci}: Funk gesperrt (rfkill / Flugmodus)")
            elif not a.props:
                parts.append(f"{a.hci}: von BlueZ nicht übernommen")
            else:
                p = a.props
                txt = "eingeschaltet" if p.get("Powered") else "ausgeschaltet"
                if p.get("Discoverable"):
                    txt += ", sichtbar"
                if p.get("Discovering"):
                    txt += ", sucht Geräte"
                parts.append(f"{a.hci} ({a.address}): {txt}")
        problem = any(a.hard_blocked or a.soft_blocked or not a.props.get("Powered") for a in s.adapters)
        return " · ".join(parts), problem

    @staticmethod
    def device_line(d: bluez.Device) -> str:
        parts = [d.kind]
        if d.battery is not None:
            parts.append(f"Akku {d.battery} %")
        prof = [p for p in d.profiles if p not in ("Akkustand",)]
        if prof:
            parts.append(", ".join(prof[:3]))
        return " · ".join(parts)
