"""Modul „Mobile“: iPhone, iPad und Android gemeinsam – Akku, Akkuzustand, Speicher, Kopplung, iOS-Backup.

Verbindungen: USB (alle Details) und KDE Connect über WLAN (Akku, Aktionen). Hängt dasselbe
Telefon an beiden, wird es zu einem Eintrag zusammengeführt.
"""

from __future__ import annotations

import shutil

from PyQt6.QtCore import QProcess, QSize, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QStyle, QToolButton,
    QWidget,
)

from ...core.system import background, dir_signature
from ...ui.theme import AMBER, EDGE, INK
from ...ui.widgets import BatteryGauge, clear_layout, form_layout, hbox, hint, page
from .. import KDECONNECT, install_hint
from ..base import BatteryState, DeviceModule
from . import android, ios, phones
from .backup_view import BackupPage, device_word
from .phones import Phone, fmt_bytes

POLL_MS = 3000         # USB prüfen (billig)
DETAIL_MS = 30_000     # Akku usw. vom Telefon lesen, solange das Fenster offen ist
DETAIL_BG_MS = 300_000  # im Tray: Akku fürs Tray seltener


def _kdc():
    """KDE-Connect-Anbindung (braucht python-gobject) – erst bei Bedarf laden, damit Mobile auch ohne läuft."""
    try:
        from . import kdeconnect
        return kdeconnect
    except (ImportError, ValueError):  # ValueError: gi ohne passende Gio-Version
        return None


class PhoneModule(DeviceModule):
    key = "phone"
    title = "Mobile"
    kind = "phone"

    def __init__(self, host) -> None:
        super().__init__(host)
        self.phones: list[Phone] = []
        self.sel = 0
        self.sig: frozenset[str] = frozenset()
        self.usb_found: list = []
        self.kdc_state: tuple = ()
        self.busy = False

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        self.detail_timer = QTimer(self, interval=DETAIL_MS, timeout=self.read_details)
        self.backup = BackupPage(self)
        return [("Übersicht", self.build_overview()), ("Backup", self.backup.widget),
                ("Update", self.backup.update_widget)]

    def start(self) -> None:
        self.timer.start()
        self.detail_timer.start()
        self.poll(force=True)

    def shutdown(self) -> None:
        self.backup.shutdown()

    def on_window_shown(self) -> None:
        self.poll(force=True)

    def set_background(self, background: bool) -> None:
        self.timer.setInterval(30_000 if background else POLL_MS)
        self.detail_timer.setInterval(DETAIL_BG_MS if background else DETAIL_MS)

    def available(self) -> bool:
        return bool(self.phones)

    @property
    def phone(self) -> Phone | None:
        return self.phones[self.sel] if self.sel < len(self.phones) else None

    def battery(self) -> BatteryState | None:
        p = self.phone
        if not p or p.battery is None:
            return None
        return BatteryState(p.name, p.battery, p.charging, f"{p.battery} %" + (" (lädt)" if p.charging else ""))

    def status_text(self) -> str:
        p = self.phone
        if not p:
            return "Nicht verbunden"
        name = p.model or p.name
        txt = f"{name}, {p.battery} %" if p.battery is not None else name
        return txt + (" · WLAN" if not p.usb else "")

    def device_info(self) -> list:
        from ...core.deviceinfo import Target, usb_dev_target
        out = []
        for p in self.phones:
            plat = {"ios": "iOS/iPadOS", "android": "Android"}.get(p.platform, "unbekannt")
            extra = [("Plattform", plat), ("Verbindung", " + ".join(p.via))]
            if p.kdc is not None:
                extra.append(("KDE-Connect-ID", p.kdc.id))
            if p.usb:
                t = usb_dev_target(p.model or p.name, p.usb, extra + p.details, p.os or "–")
            else:  # nur über WLAN: keine USB-Angaben
                t = Target(p.model or p.name, p.os or "–", details=extra + p.details)
            t.updates = ("der Update-Funktion des Geräts (Einstellungen → Allgemein → Softwareupdate)"
                             if p.platform == "ios" else
                             "der Update-Funktion des Telefons (Einstellungen → System → Systemupdate)")
            out.append(t)
        return out

    # ================================================== Seite
    def build_overview(self) -> QWidget:
        w, v = page()
        head = QHBoxLayout()
        names = QHBoxLayout()
        self.lbl_name = QLabel("Suche Mobilgerät …")
        self.lbl_name.setObjectName("deviceName")
        names.addWidget(self.lbl_name)
        self.cmb = QComboBox()
        self.cmb.setVisible(False)
        self.cmb.currentIndexChanged.connect(self.select_index)
        names.addWidget(self.cmb)
        names.addStretch()
        head.addLayout(names, 1)
        self.gauge = BatteryGauge()
        head.addWidget(self.gauge)
        v.addLayout(head)
        self.lbl_sub = hint()
        v.addWidget(self.lbl_sub)

        self.box_state = QGroupBox("Verbindung")
        fs = form_layout(self.box_state)
        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        self.btn_pair = QPushButton("Koppeln")
        self.btn_pair.clicked.connect(self.pair)
        fs.addRow(self.lbl_state)
        fs.addRow(self.btn_pair)
        v.addWidget(self.box_state)

        self.box_kdc = QGroupBox("KDE Connect")
        self.kdc_lay = QHBoxLayout(self.box_kdc)
        self.kdc_lay.setSpacing(8)
        v.addWidget(self.box_kdc)

        self.box_bat = QGroupBox("Akku")
        self.f_bat = form_layout(self.box_bat)
        v.addWidget(self.box_bat)

        self.btn_files = QToolButton()
        icon = QIcon.fromTheme("folder-open", QIcon.fromTheme("folder"))
        if icon.isNull():  # kein Symbolthema → Qt-eigenes Ordnersymbol
            icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon)
        self.btn_files.setIcon(icon)
        self.folder_icon = icon
        self.btn_files.setIconSize(QSize(22, 22))
        self.btn_files.setAutoRaise(True)
        self.btn_files.clicked.connect(self.open_files)
        self.btn_files.setVisible(False)
        self.box_disk = QGroupBox("Speicher")
        fd = form_layout(self.box_disk)
        self.bar_disk = QProgressBar()
        self.bar_disk.setTextVisible(False)
        self.bar_disk.setFixedHeight(12)
        self.bar_disk.setStyleSheet(f"QProgressBar {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 6px; }}"
                                    f"QProgressBar::chunk {{ background: {AMBER}; border-radius: 5px; }}")
        self.lbl_disk = QLabel()
        self.lbl_disk_title = QLabel("Belegt")
        fd.addRow(self.lbl_disk_title, hbox(self.bar_disk, self.btn_files))
        fd.addRow("", self.lbl_disk)
        # Sprungziele in einzelne Ordner (iPhone: Fotos, App-Downloads …)
        self.links_host = QWidget()
        self.links_lay = QHBoxLayout(self.links_host)
        self.links_lay.setContentsMargins(0, 4, 0, 0)
        self.links_lay.setSpacing(8)
        fd.addRow("Ordner", self.links_host)
        self.disk_form = fd
        v.addWidget(self.box_disk)

        btn = QPushButton("Aktualisieren")
        btn.clicked.connect(self.read_details)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn)
        v.addLayout(row)
        self.lbl_help = hint()
        v.addWidget(self.lbl_help)
        v.addStretch()
        return w

    # ================================================== Erkennung
    def poll(self, force: bool = False) -> None:
        sig = dir_signature("/sys/bus/usb/devices")
        usb_changed = force or sig != self.sig
        if usb_changed:
            self.sig = sig
            self.usb_found = phones.find_usb()
        kdevs = (_kdc().phones() if _kdc() else [])
        kdc_state = tuple((k.id, k.reachable, k.battery, k.charging) for k in kdevs)
        if not usb_changed and kdc_state == self.kdc_state:
            return
        self.kdc_state = kdc_state
        old = {p.key: p for p in self.phones}
        self.phones = []
        for plat, d in self.usb_found:
            p = Phone(plat, d, d.get("product") or "Mobilgerät")
            prev = old.get(p.key)
            if prev:  # bisherige Details behalten, bis neu gelesen
                p = prev
                p.usb = d
            p.kdc = None
            self.phones.append(p)
        self.merge_kdeconnect(kdevs, old)
        self.cmb.blockSignals(True)
        self.cmb.clear()
        self.cmb.addItems([p.model or p.name for p in self.phones])
        self.cmb.setVisible(len(self.phones) > 1)
        self.sel = min(self.sel, max(0, len(self.phones) - 1))
        self.cmb.setCurrentIndex(self.sel)
        self.cmb.blockSignals(False)
        self.render()
        self.host.battery_changed()
        if any(p.key not in old for p in self.phones):
            QTimer.singleShot(1500, self.read_details)  # Telefon braucht nach dem Einstecken einen Moment

    def merge_kdeconnect(self, kdevs: list, old: dict) -> None:
        """KDE-Connect-Geräte dem passenden USB-Telefon zuordnen (gemerkte Zuordnung oder gleicher Name),
        sonst als eigenes WLAN-Telefon aufnehmen – mit Modell/System vom letzten USB-Kontakt."""
        known = self.cfg.get("kdc_map", {})
        for k in kdevs:
            m = known.get(k.id, {})
            match = next((p for p in self.phones if p.usb and p.kdc is None and (
                (m.get("serial") and p.usb.get("serial") == m["serial"]) or p.name.casefold() == k.name.casefold())),
                None)
            if match is not None:
                match.kdc = k
                if match.battery is None and k.battery is not None:
                    match.battery, match.charging = k.battery, k.charging
                continue
            p = old.get(f"kdc:{k.id}") or Phone(m.get("platform", "unknown"), {}, k.name,
                                               m.get("model", ""), m.get("os", ""), ready=True)
            p.usb, p.kdc, p.name = {}, k, k.name
            p.battery, p.charging = k.battery, k.charging
            p.health, p.storage, p.links = {}, None, []
            self.phones.append(p)

    def remember_kdc(self) -> None:
        """Zuordnung KDE-Connect-ID → Telefon merken, solange beide Wege gleichzeitig bestehen."""
        known = dict(self.cfg.get("kdc_map", {}))
        changed = False
        for p in self.phones:
            if p.usb and p.kdc is not None and p.ready:
                entry = {"serial": p.usb.get("serial", ""), "platform": p.platform, "model": p.model, "os": p.os}
                if known.get(p.kdc.id) != entry:
                    known[p.kdc.id] = entry
                    changed = True
        if changed:
            self.cfg.set("kdc_map", known)

    def kdc_action(self, plugin: str) -> None:
        p = self.phone
        if not p or p.kdc is None:
            return
        did, label = p.kdc.id, _kdc().ACTIONS[plugin][0]
        background(lambda: _kdc().call(did, plugin),
                   lambda r: self.host.message(f"✔ {label}" if r[0] else f"✖ {label}: {r[1]}", 5000))

    def kdc_share(self) -> None:
        p = self.phone
        if not p or p.kdc is None:
            return
        files, _ = QFileDialog.getOpenFileNames(self.box_kdc.window(), f"An {p.name} senden")
        did = p.kdc.id
        for f in files:
            background(lambda f=f: _kdc().share_file(did, f),
                       lambda r, f=f: self.host.message(f"✔ Gesendet: {f.rsplit('/', 1)[-1]}" if r[0]
                                                        else f"✖ Senden fehlgeschlagen: {r[1]}", 5000))

    def select_index(self, i: int) -> None:
        self.sel = max(0, i)
        self.render()

    def read_details(self) -> None:
        todo = [p for p in self.phones if p.usb]
        if self.busy or not todo:
            return
        self.busy = True

        def work():
            for p in todo:
                p.state, p.ready = "", False
                (ios.read if p.platform == "ios" else android.read)(p)
                if p.platform == "android" and not p.links:  # MTP geht auch ohne adb
                    p.links = android.folder_links(p)
            return todo

        def done(_res):
            self.busy = False
            # Erst jetzt ist der Gerätename bekannt (vorher nur „iPhone“) → USB und WLAN neu abgleichen
            self.kdc_state = ()
            self.poll()
            self.remember_kdc()
            self.cmb.blockSignals(True)
            for i, p in enumerate(self.phones):
                if i < self.cmb.count():
                    self.cmb.setItemText(i, p.model or p.name)
            self.cmb.blockSignals(False)
            self.render()
            self.host.battery_changed()
        background(work, done)

    @staticmethod
    def files_url(p: Phone) -> str | None:
        """KIO-Adresse für den Dateimanager: iPhone über AFC (Medien/DCIM), Android über MTP."""
        if not p.usb or not (shutil.which("dolphin") or shutil.which("kioclient")):
            return None
        if p.platform == "ios":
            return f"afc://{p.udid}/" if p.udid else None
        return "mtp:/"

    def open_files(self) -> None:
        p = self.phone
        url = self.files_url(p) if p else None
        if url:
            self.open_url(url)

    @staticmethod
    def open_url(url: str) -> None:
        if shutil.which("dolphin"):
            QProcess.startDetached("dolphin", ["--new-window", url])
        else:
            QProcess.startDetached("kioclient", ["exec", url])

    def pair(self) -> None:
        p = self.phone
        if not p or p.platform != "ios":
            return
        self.btn_pair.setEnabled(False)
        self.host.message(f"Auf dem {device_word(p)} „Vertrauen“ tippen …", 10000)

        def done(res):
            ok, out = res
            self.btn_pair.setEnabled(True)
            self.host.message(f"✔ {device_word(p)} gekoppelt" if ok else f"✖ {out}", 8000)
            self.read_details()
        background(lambda: ios.pair(p.usb["serial"]), done)

    # ================================================== Anzeige
    def render(self) -> None:
        p = self.phone
        if not p:
            self.lbl_name.setText("Kein Mobilgerät gefunden")
            for w in (self.backup.widget, self.backup.update_widget):
                self.host.set_page_visible(w, False)
            self.backup.set_phone(None)
            return
        self.lbl_name.setText(p.name)
        for w in (self.backup.widget, self.backup.update_widget):
            self.host.set_page_visible(w, p.platform == "ios" and bool(p.usb))
        self.backup.set_phone(p if p.platform == "ios" and p.usb else None)
        url = self.files_url(p)
        self.btn_files.setVisible(url is not None)
        self.btn_files.setToolTip(
            f"Fotos und Medien des {device_word(p)}s im Dateimanager öffnen (über KDE, afc://)" if p.platform == "ios" else
            "Speicher des Telefons im Dateimanager öffnen (über KDE, mtp:/ – Dateiübertragung am Telefon erlauben)")
        if not p.usb:
            help_text = ("Kabellos über KDE Connect: Akku und Aktionen. Für Akkuzustand, Speicher und alle "
                         "Geräteangaben das Telefon per USB anschließen.")
        elif p.platform == "ios":
            help_text = f"Daten über libimobiledevice – das {device_word(p)} muss entsperrt sein und diesem PC vertrauen."
        else:
            help_text = ("Daten über adb – dafür in den Entwickleroptionen des Telefons „USB-Debugging“ "
                         "einschalten und die Abfrage auf dem Telefon bestätigen.")
        if p.usb and p.kdc is None:
            help_text += (" Kabellos: die App „KDE Connect“ auf dem Telefon installieren und mit diesem PC koppeln."
                          if shutil.which("kdeconnectd") or shutil.which("kdeconnect-cli") else
                          f" Kabellos: KDE Connect am PC („{install_hint([KDECONNECT])}“) und auf dem Telefon "
                          "installieren.")
        self.lbl_help.setText(help_text)
        self.lbl_sub.setText(" · ".join(x for x in (p.model, p.os, " + ".join(p.via)) if x))
        self.render_kdc(p)
        self.gauge.setVisible(p.battery is not None)
        if p.battery is not None:
            self.gauge.setLevel(p.battery, p.charging)

        self.box_state.setVisible(not p.ready)
        self.lbl_state.setText(p.state or "Lese Daten vom Telefon …")
        self.btn_pair.setVisible(p.platform == "ios" and "vertrauen" in p.state.lower())

        while self.f_bat.rowCount():
            self.f_bat.removeRow(0)
        rows = []
        if p.battery is not None:
            rows.append(("Ladestand", f"{p.battery} %" + (" – lädt" if p.charging else "")))
        h = p.health
        if "capacity" in h:
            rows.append(("Maximale Kapazität", f"{h['capacity']} % des Neuzustands"))
        if "cycles" in h:
            rows.append(("Ladezyklen", str(h["cycles"])))
        if "state" in h:
            rows.append(("Zustand", h["state"]))
        if "temp" in h:
            rows.append(("Temperatur", f"{h['temp']:.1f} °C".replace(".", ",")))
        for k, val in rows:
            self.f_bat.addRow(k, QLabel(val))
        self.box_bat.setVisible(bool(rows))

        if p.storage:
            total, free = p.storage
            used = total - free
            self.bar_disk.setRange(0, 1000)
            self.bar_disk.setValue(round(1000 * used / total) if total else 0)
            self.lbl_disk.setText(f"{fmt_bytes(used)} von {fmt_bytes(total)} · {fmt_bytes(free)} frei")
        # Ohne Speicherwerte (z. B. Android ohne adb) bleibt nur der Ordner-Knopf
        self.bar_disk.setVisible(p.storage is not None)
        self.disk_form.setRowVisible(self.lbl_disk, p.storage is not None)
        self.lbl_disk_title.setText("Belegt" if p.storage else "Dateien")
        self.box_disk.setVisible(p.storage is not None or url is not None)
        clear_layout(self.links_lay)
        links = p.links if url else []
        for name, target in links:
            b = QPushButton(self.folder_icon, name)
            b.setToolTip(f"Im Dateimanager öffnen: {target}")
            b.clicked.connect(lambda _=False, t=target: self.open_url(t))
            self.links_lay.addWidget(b)
        self.links_lay.addStretch()
        self.disk_form.setRowVisible(self.links_host, bool(links))
        self.host.status_changed()

    def render_kdc(self, p: Phone) -> None:
        clear_layout(self.kdc_lay)
        k = p.kdc
        self.box_kdc.setVisible(k is not None)
        if k is None:
            return
        if "kdeconnect_share" in k.plugins:
            b = QPushButton("Datei senden …")
            b.clicked.connect(self.kdc_share)
            self.kdc_lay.addWidget(b)
        for plugin, (label, *_rest) in _kdc().ACTIONS.items():
            if plugin in k.plugins:
                b = QPushButton(label)
                b.clicked.connect(lambda _=False, pl=plugin: self.kdc_action(pl))
                self.kdc_lay.addWidget(b)
        self.kdc_lay.addStretch()

