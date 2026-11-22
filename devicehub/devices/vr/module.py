"""VR-Modul: Rift-Geräte anzeigen und Anschlüsse prüfen; Details im allgemeinen Reiter „Info“."""

from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QGroupBox, QLabel, QVBoxLayout, QWidget

from ...core.system import usb_speed_text
from ...ui.widgets import form_layout, hint, page, repolish
from ..base import DeviceModule
from . import rift

POLL_MS = 3000


class VRModule(DeviceModule):
    key = "vr"
    title = "VR"
    kind = "vr"

    def __init__(self, host) -> None:
        super().__init__(host)
        self.devs: list[dict] = []
        self.sig: frozenset[str] = frozenset()

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        return [("Übersicht", self.build_overview())]

    def start(self) -> None:
        self.timer.start()
        self.poll(force=True)

    def on_window_shown(self) -> None:
        self.poll(force=True)

    def set_background(self, background: bool) -> None:
        self.timer.stop() if background else self.timer.start()  # keine Tray-Anzeige nötig

    def available(self) -> bool:
        return bool(self.devs)

    def status_text(self) -> str:
        n = sum(d["kind"] == "sensor" for d in self.devs)
        hs = any(d["kind"] == "headset" for d in self.devs)
        return ("Rift CV1" if hs else "Rift-Sensoren") + (f", {n} Sensor{'en' if n != 1 else ''}" if n else "")

    def device_info(self) -> list:
        from ...core.deviceinfo import usb_dev_target
        out = []
        for d in self.devs:
            extra = [("Gerätedatei", d["video"])] if d.get("video") else []
            fw = "wird über USB nicht gemeldet" if d["kind"] == "sensor" else None
            out.append(usb_dev_target(d["name"], d, extra, fw))
        return out

    # ================================================== Seite
    def build_overview(self) -> QWidget:
        w, v = page()
        self.lbl_name = QLabel("Oculus Rift")
        self.lbl_name.setObjectName("deviceName")
        v.addWidget(self.lbl_name)
        self.dev_box = QGroupBox("Geräte")
        self.dev_form = form_layout(self.dev_box)
        v.addWidget(self.dev_box)
        self.chk_box = QGroupBox("Anschluss-Prüfung")
        self.chk_lay = QVBoxLayout(self.chk_box)
        self.chk_lay.setSpacing(6)
        v.addWidget(self.chk_box)
        v.addWidget(hint(
            "Kalibrierung und Raum-Einrichtung (Boden, Spielbereich, Lage der Sensoren) übernimmt die "
            "VR-Software – unter Windows die Oculus-/Meta-App, unter Linux z. B. Monado oder OpenHMD "
            "(je nach Version mit eingeschränkter Positionsverfolgung). Die Werkskalibrierung steckt im "
            "Speicher jedes Sensors und wird von dieser Software gelesen. Die App greift deshalb nicht "
            "auf die Sensoren zu, sondern zeigt nur Anschluss und Firmware."))
        v.addStretch()
        return w

    def poll(self, force: bool = False) -> None:
        sig = rift.usb_signature()
        if not force and sig == self.sig:
            return
        self.sig = sig
        self.devs = rift.find()
        self.render()
        self.host.status_changed()

    def render(self) -> None:
        while self.dev_form.rowCount():
            self.dev_form.removeRow(0)
        hub3 = next((d for d in self.devs if d["pid"] == "3031"), None)
        for d in self.devs:
            if d["kind"] == "hub":
                continue  # steckt im Headset-Kabel, steht unter „Info“
            # Das Headset selbst hängt intern mit 12 Mbit/s am Kabel-Hub – entscheidend ist der Hub
            speed = hub3["speed"] if d["kind"] == "headset" and hub3 else d["speed"]
            self.dev_form.addRow(d["name"], QLabel(f"{usb_speed_text(speed)} · Seriennummer {d['serial']}"))
        while self.chk_lay.count():
            self.chk_lay.takeAt(0).widget().deleteLater()
        for ok, text in rift.checks(self.devs):
            lbl = QLabel({True: "✔  ", False: "⚠  ", None: "ℹ  "}[ok] + text)
            lbl.setWordWrap(True)
            if ok is None:
                lbl.setProperty("state", "empty")
            elif ok is False:
                lbl.setProperty("state", "rec")
            repolish(lbl)
            self.chk_lay.addWidget(lbl)
