"""Monitore-Modul: Helligkeit, Voreinstellungen, Eingang, Farbe und Ton über DDC/CI.

Auflösung, Bildrate und HDR stellt KDE ein (Systemeinstellungen → Anzeige) –
das läuft nicht über DDC und wird hier bewusst nicht gedoppelt.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtWidgets import (
    QButtonGroup, QComboBox, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QMenu, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

from ...core.system import background
from ...ui.theme import HUES
from ...ui.widgets import ToggleSwitch, form_layout, hint, labeled_slider, page
from ..base import DeviceModule
from . import ddc

POLL_MS = 60_000     # Werte gelegentlich neu lesen (z. B. nach Änderung im Monitormenü)
SEND_DELAY_MS = 600  # Tastatur-/Radänderungen sammeln, bevor gesendet wird
# Hinweis: DDC-Verkehr kann bei NVIDIA den Bildaufbau kurz bremsen (Mauszeiger hakt),
# beim Samsung U28E590 nachgewiesen. Deshalb so wenige Befehle wie möglich senden.

DEFAULT_PRESETS = {
    "Tag": {"*": {"brightness": 70}},
    "Abend": {"*": {"brightness": 25}},
}


class MonitorModule(DeviceModule):
    key = "monitors"
    title = "Monitore"
    kind = "monitor"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        return [] if ddc.installed() else ["ddcutil (sudo pacman -S ddcutil)"]

    def __init__(self, host) -> None:
        super().__init__(host)
        self.monitors: list[dict] = list(self.cfg.get("known", []))  # schneller Start
        self.values: dict[int, dict] = {}   # Bus → {Code: Wert}
        self.caps: dict[int, dict] = {}     # Bus → Fähigkeiten
        self.sel = 0
        self._loading = False
        self._timers: dict[tuple, QTimer] = {}
        self._sent: dict[tuple, int] = {}   # zuletzt gesendete Werte
        self.cards: dict[int, dict] = {}
        self._last_read = 0.0

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        pages = [("Übersicht", self.build_overview()), ("Bild und Farbe", self.build_detail())]
        self.page_widgets = [w for _, w in pages]
        for w in self.page_widgets:
            w.installEventFilter(self)  # Werte erst lesen, wenn eine Monitor-Seite sichtbar wird
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.refresh)
        return pages

    def start(self) -> None:
        self.render_cards()
        self.timer.start()
        # Gleiche Bildschirme wie beim letzten Mal? Dann ohne DDC-Verkehr starten
        # (kein „ddcutil detect“, Fähigkeiten aus dem Zwischenspeicher).
        cached = self.cfg.get("caps", {})
        if ddc.drm_signature() == self.cfg.get("drm") and all(m.get("serial") in cached for m in self.monitors):
            self.caps = {m["bus"]: ddc.caps_from_json(cached[m["serial"]]) for m in self.monitors}
            self.load_values()
            self.render_cards()
            self.host.status_changed()
        else:
            self.detect()

    def eventFilter(self, obj, ev) -> bool:
        # Nur lesen, wenn für einen Monitor noch gar keine Werte bekannt sind – sonst die gemerkten zeigen
        if ev.type() == QEvent.Type.Show and obj in self.page_widgets \
                and any(not self.values.get(m["bus"]) for m in self.monitors) \
                and time.monotonic() - self._last_read > 5:
            QTimer.singleShot(0, self.read_values)
        return False

    # Gemerkte Werte je Monitor (Seriennummer) – jeder DDC-Lesezugriff lässt mit dem
    # NVIDIA-Treiber kurz den Mauszeiger stocken, daher nur auf Wunsch neu lesen.
    def load_values(self) -> None:
        saved = self.cfg.get("values", {})
        self.values = {m["bus"]: {int(c, 16): v for c, v in saved.get(m["serial"], {}).items()}
                       for m in self.monitors if saved.get(m["serial"])}
        self._sent = {(b, c): v for b, d in self.values.items() for c, v in d.items()}

    def store_values(self) -> None:
        saved = dict(self.cfg.get("values", {}))
        for m in self.monitors:
            if self.values.get(m["bus"]):
                saved[m["serial"]] = {f"{c:02X}": v for c, v in self.values[m["bus"]].items()}
        self.cfg.set("values", saved)

    def on_window_shown(self) -> None:
        self.refresh()

    def available(self) -> bool:
        return bool(self.monitors)

    def device_info(self) -> list:
        from ...core.deviceinfo import MONITOR_TOOL, Target
        out = []
        for m in self.monitors:
            inst = ddc.edid_instance(m.get("connector", "")) or f"DRM\\VEN_{m['mfg']}"
            caps = self.caps.get(m["bus"], {})
            out.append(Target(m["name"], "–", MONITOR_TOOL, [  # Version per DDC zu lesen würde ruckeln
                ("Anschluss", f"{m.get('connector', '–')} (I²C-Bus {m['bus']})"),
                ("Seriennummer", m.get("serial") or "–"),
                ("Kennung (EDID)", inst.split("\\", 1)[-1]),
                ("DDC-Funktionen", f"{len(caps)} VCP-Codes" if caps else "–"),
            ]))
        return out

    def set_background(self, background: bool) -> None:
        self.timer.stop() if background else self.timer.start()

    def status_text(self) -> str:
        if not self.monitors:
            return "Kein Monitor mit DDC/CI"
        b = [self.values.get(m["bus"], {}).get(ddc.BRIGHTNESS) for m in self.monitors]
        b = [str(x) for x in b if x is not None]
        n = len(self.monitors)
        return f"{n} Monitor{'e' if n > 1 else ''}" + (f", {' / '.join(b)} %" if b else "")

    # ================================================== Seiten
    def build_overview(self) -> QWidget:
        w, v = page()
        w.setStyleSheet(f"QPushButton#segment:checked {{ border-color: {HUES['monitor']}; }}")
        name = QLabel("Monitore")
        name.setObjectName("deviceName")
        v.addWidget(name)
        self.lbl_found = hint("Suche Monitore …")
        btn_read = QPushButton("Werte vom Monitor lesen")
        btn_read.setToolTip("Nur nötig, wenn du etwas direkt im Monitormenü verstellt hast.\n"
                            "Das Lesen kann den Mauszeiger kurz stocken lassen.")
        btn_read.clicked.connect(self.read_values)
        top = QHBoxLayout()
        top.addWidget(self.lbl_found, 1)
        top.addWidget(btn_read)
        v.addLayout(top)

        pre = QGroupBox("Voreinstellungen")
        pl = QVBoxLayout(pre)
        self.preset_row = QHBoxLayout()
        self.preset_row.setSpacing(8)
        pl.addLayout(self.preset_row)
        pl.addWidget(hint("Ein Klick stellt alle Monitore um. „Aktuellen Stand speichern“ merkt sich "
                          "Helligkeit, Kontrast und Farbe jedes Monitors. Rechtsklick auf eine "
                          "Voreinstellung zum Überschreiben oder Löschen."))
        v.addWidget(pre)

        self.sw_sync = ToggleSwitch("Helligkeit aller Monitore gemeinsam regeln")
        self.sw_sync.setChecked(self.cfg.get("sync_brightness", False))
        self.sw_sync.toggled.connect(lambda on: self.cfg.set("sync_brightness", on))
        v.addWidget(self.sw_sync)

        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(14)
        v.addLayout(self.cards_box)
        v.addWidget(hint("Auflösung, Bildrate und HDR stellst du in den KDE-Systemeinstellungen unter "
                         "„Anzeige und Monitor“ ein."))
        v.addStretch()
        self.render_presets()
        return w

    def build_detail(self) -> QWidget:
        w, v = page()
        w.setStyleSheet(f"QPushButton#segment:checked {{ border-color: {HUES['monitor']}; }}")
        seg = QHBoxLayout()
        seg.setSpacing(6)
        seg.addWidget(QLabel("Monitor"))
        self.seg_group = QButtonGroup(w)
        self.seg_buttons: list[QPushButton] = []
        for i in range(4):
            b = QPushButton()
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, ii=i: self.select(ii))
            b.setVisible(False)
            self.seg_group.addButton(b)
            self.seg_buttons.append(b)
            seg.addWidget(b)
        seg.addStretch()
        v.addLayout(seg)

        img = QGroupBox("Bild")
        f = form_layout(img)
        cw, self.sl_contrast = labeled_slider(0, 100, 50)
        f.addRow("Kontrast", cw)
        self.d_rows = {ddc.CONTRAST: (f, cw, self.sl_contrast)}
        self.wire(self.sl_contrast, lambda: self.cur_bus, ddc.CONTRAST)
        v.addWidget(img)

        col = QGroupBox("Farbe")
        fc = form_layout(col)
        self.cb_preset = QComboBox()
        self.cb_preset.activated.connect(lambda i: self.send(self.cur_bus, ddc.COLOR_PRESET,
                                                             self.cb_preset.itemData(i), refresh=True))
        fc.addRow("Farbvoreinstellung", self.cb_preset)
        for code, label in ((ddc.GAIN_RED, "Rot"), (ddc.GAIN_GREEN, "Grün"), (ddc.GAIN_BLUE, "Blau")):
            gw, sl = labeled_slider(0, 100, 50)
            self.wire(sl, lambda: self.cur_bus, code)
            fc.addRow(label, gw)
            self.d_rows[code] = (fc, gw, sl)
        self.lbl_gain_note = hint("Bei vielen Monitoren wirkt der Rot/Grün/Blau-Abgleich nur in der "
                                  "Voreinstellung „Benutzer“.")
        fc.addRow(self.lbl_gain_note)
        self.color_form = fc
        v.addWidget(col)

        self.snd = QGroupBox("Ton")
        fs = form_layout(self.snd)
        vw, self.sl_volume = labeled_slider(0, 100, 30)
        self.wire(self.sl_volume, lambda: self.cur_bus, ddc.VOLUME)
        fs.addRow("Lautstärke der Monitor-Lautsprecher", vw)
        self.d_rows[ddc.VOLUME] = (fs, vw, self.sl_volume)
        v.addWidget(self.snd)

        v.addStretch()
        return w

    # ================================================== Daten
    @property
    def cur_bus(self) -> int | None:
        return self.monitors[self.sel]["bus"] if self.sel < len(self.monitors) else None

    def detect(self) -> None:
        def work():
            sig = ddc.drm_signature()
            mons = ddc.detect()
            return sig, mons, {m["bus"]: ddc.capabilities(m["bus"]) for m in mons}, \
                {m["bus"]: ddc.read(m["bus"], ddc.READ_CODES) for m in mons}

        def done(res):
            sig, mons, caps, vals = res
            self._last_read = time.monotonic()
            self.cfg["drm"] = sig
            self.cfg["caps"] = {m["serial"]: ddc.caps_to_json(caps[m["bus"]]) for m in mons if caps.get(m["bus"])}
            changed = [m["serial"] for m in mons] != [m.get("serial") for m in self.monitors]
            self.monitors, self.caps = mons, caps
            self.values = {b: {c: v[1] for c, v in d.items()} for b, d in vals.items()}
            self._sent = {(b, c): v for b, d in self.values.items() for c, v in d.items()}
            self.cfg.set("known", mons)
            self.store_values()
            if changed:
                self.sel = 0
                self.render_cards()
            self.render_values()
        background(work, done)

    def refresh(self) -> None:
        """Regelmäßig/beim Öffnen: nur prüfen, ob sich Monitore geändert haben (ohne I²C-Verkehr)."""
        if ddc.drm_signature() != self.cfg.get("drm"):
            self.detect()  # Monitor an-/abgesteckt oder getauscht

    def read_values(self) -> None:
        """Aktuelle Werte vom Monitor lesen (Knopf „Werte vom Monitor lesen“)."""
        if not self.monitors:
            return
        self._last_read = time.monotonic()
        buses = [m["bus"] for m in self.monitors]

        def work():
            return {b: ddc.read(b, ddc.READ_CODES) for b in buses}

        def done(vals):
            for b, d in vals.items():
                if d:  # leere Antwort (Monitor aus/beschäftigt) nicht übernehmen
                    self.values[b] = {c: v[1] for c, v in d.items()}
                    self._sent.update({(b, c): v for c, v in self.values[b].items()})
            self.store_values()
            self.render_values()
        background(work, done)

    def wire(self, slider: QSlider, bus_of, code: int) -> None:
        """Regler anbinden: beim Ziehen nur anzeigen, gesendet wird beim Loslassen."""
        slider.valueChanged.connect(lambda val: self.queue(bus_of(), code, val, dragging=slider.isSliderDown()))
        slider.sliderReleased.connect(lambda: self.queue(bus_of(), code, slider.value(), immediate=True))

    def queue(self, bus: int | None, code: int, value: int, dragging: bool = False,
              immediate: bool = False) -> None:
        """Änderung vormerken und gesammelt senden; bei gemeinsamer Helligkeit an alle Monitore."""
        if self._loading or bus is None:
            return
        targets = [bus]
        if code == ddc.BRIGHTNESS and self.sw_sync.isChecked():
            targets = [m["bus"] for m in self.monitors]
            self._loading = True
            for b in targets:  # andere Regler mitziehen
                card = self.cards.get(b)
                if card and b != bus:
                    card["bright"].setValue(value)
            self._loading = False
        for b in targets:
            self.values.setdefault(b, {})[code] = value
            key = (b, code)
            t = self._timers.get(key)
            if t is None:
                t = QTimer(self, singleShot=True, interval=SEND_DELAY_MS)
                t.timeout.connect(lambda kk=key: self.send(kk[0], kk[1], self.values[kk[0]][kk[1]]))
                self._timers[key] = t
            if dragging:
                t.stop()  # erst beim Loslassen senden
            else:
                t.start(0 if immediate else SEND_DELAY_MS)
        self.host.status_changed()

    def send(self, bus: int | None, code: int, value, refresh: bool = False) -> None:
        if bus is None or value is None:
            return
        if not refresh and self._sent.get((bus, code)) == value:
            return  # unverändert (z. B. Regler nur angeklickt) – keinen DDC-Befehl senden
        self._sent[(bus, code)] = value
        self.values.setdefault(bus, {})[code] = value

        def done(res):
            ok, out = res
            if not ok:
                self.host.message(f"✖ Monitor hat die Einstellung abgelehnt: {out.splitlines()[-1] if out else ''}", 6000)
            if refresh or not ok:
                self.read_values()
            elif ok:
                self.store_values()
        background(lambda: ddc.write(bus, code, int(value)), done)

    # ================================================== Voreinstellungen
    def presets(self) -> dict:
        return self.cfg.get("presets") or dict(DEFAULT_PRESETS)

    def render_presets(self) -> None:
        while self.preset_row.count():
            item = self.preset_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for name in self.presets():
            b = QPushButton(name)
            b.setObjectName("segment")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, n=name: self.apply_preset(n))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, n=name, btn=b: self.preset_menu(n, btn, pos))
            self.preset_row.addWidget(b)
        save = QPushButton("Aktuellen Stand speichern …")
        save.clicked.connect(self.save_preset)
        self.preset_row.addWidget(save)
        self.preset_row.addStretch()

    def snapshot(self) -> dict:
        snap = {}
        for m in self.monitors:
            vals = self.values.get(m["bus"], {})
            snap[m["serial"]] = {k: vals[c] for k, c in (("brightness", ddc.BRIGHTNESS), ("contrast", ddc.CONTRAST),
                                                          ("color_preset", ddc.COLOR_PRESET), ("red", ddc.GAIN_RED),
                                                          ("green", ddc.GAIN_GREEN), ("blue", ddc.GAIN_BLUE))
                                 if c in vals}
        return snap

    def save_preset(self, _=False, name: str | None = None) -> None:
        if name is None:
            name, ok = QInputDialog.getText(self.cards_box.parentWidget(), "Voreinstellung speichern",
                                            "Name, z. B. „Film“ oder „Bildbearbeitung“:")
            if not ok or not name.strip():
                return
            name = name.strip()
        p = self.presets()
        p[name] = self.snapshot()
        self.cfg.set("presets", p)
        self.render_presets()
        self.host.message(f"✔ Voreinstellung „{name}“ gespeichert")

    def preset_menu(self, name: str, btn: QPushButton, pos) -> None:
        menu = QMenu(btn)
        menu.addAction("Mit aktuellem Stand überschreiben", lambda: self.save_preset(name=name))
        menu.addAction("Löschen", lambda: self.delete_preset(name))
        menu.exec(btn.mapToGlobal(pos))

    def delete_preset(self, name: str) -> None:
        p = self.presets()
        p.pop(name, None)
        self.cfg.set("presets", p)
        self.render_presets()

    def apply_preset(self, name: str) -> None:
        preset = self.presets().get(name, {})
        codes = {"brightness": ddc.BRIGHTNESS, "contrast": ddc.CONTRAST, "color_preset": ddc.COLOR_PRESET,
                 "red": ddc.GAIN_RED, "green": ddc.GAIN_GREEN, "blue": ddc.GAIN_BLUE}
        jobs = []
        for m in self.monitors:
            settings = preset.get(m["serial"]) or preset.get("*") or {}
            # Farbvoreinstellung zuerst, sonst setzt sie die Farbwerte wieder zurück
            for key in sorted(settings, key=lambda k: k != "color_preset"):
                if key in codes:
                    jobs.append((m["bus"], codes[key], settings[key]))
                    self.values.setdefault(m["bus"], {})[codes[key]] = settings[key]
        self.render_values()

        def work():
            return [ddc.write(b, c, int(v))[0] for b, c, v in jobs]

        def done(results):
            self.host.message(f"✔ „{name}“ angewendet" if all(results)
                              else f"✖ „{name}“: nicht alle Werte übernommen")
            if all(results):
                self._sent.update({(b, c): int(v) for b, c, v in jobs})
                self.store_values()
            else:
                self.read_values()  # tatsächlichen Stand vom Monitor holen
        background(work, done)

    # ================================================== Anzeige
    def render_cards(self) -> None:
        while self.cards_box.count():
            item = self.cards_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards = {}
        n = len(self.monitors)
        self.lbl_found.setText(f"{n} Monitor{'e' if n != 1 else ''} mit DDC/CI erkannt." if n else
                               "Kein Monitor mit DDC/CI gefunden. Ist DDC/CI im Monitormenü eingeschaltet?")
        for m in self.monitors:
            box = QGroupBox(f"{m['name']}  ({m.get('connector', '')})")
            f = form_layout(box)
            bw, bright = labeled_slider(0, 100, 50, " %")
            self.wire(bright, lambda b=m["bus"]: b, ddc.BRIGHTNESS)
            inp = QComboBox()
            inp.activated.connect(lambda i, b=m["bus"], cb=inp: self.confirm_input(b, cb))
            f.addRow("Helligkeit", bw)
            f.addRow("Eingang", inp)
            self.cards_box.addWidget(box)
            self.cards[m["bus"]] = {"bright": bright, "input": inp, "form": f}
        for i, b in enumerate(self.seg_buttons):
            b.setVisible(i < n)
            if i < n:
                b.setText(self.monitors[i]["name"])
        if n:
            self.seg_buttons[min(self.sel, n - 1)].setChecked(True)
        self.render_values()

    def render_values(self) -> None:
        self._loading = True
        for m in self.monitors:
            bus, vals, caps = m["bus"], self.values.get(m["bus"], {}), self.caps.get(m["bus"], {})
            card = self.cards.get(bus)
            if not card:
                continue
            card["bright"].setEnabled(ddc.BRIGHTNESS in vals)  # bis zum ersten Lesen gesperrt
            if ddc.BRIGHTNESS in vals and not card["bright"].isSliderDown():
                card["bright"].setValue(vals[ddc.BRIGHTNESS])
            card["input"].clear()
            for val, label in (caps.get(ddc.INPUT, {}).get("values") or {}).items():
                card["input"].addItem(label, val)
            card["input"].setCurrentIndex(card["input"].findData(vals.get(ddc.INPUT)))
            card["form"].setRowVisible(card["input"], card["input"].count() > 0)
        self.render_detail()
        self._loading = False
        self.host.status_changed()

    def render_detail(self) -> None:
        if not self.monitors:
            return
        m = self.monitors[min(self.sel, len(self.monitors) - 1)]
        vals, caps = self.values.get(m["bus"], {}), self.caps.get(m["bus"], {})
        for code, (form, row, sl) in self.d_rows.items():
            form.setRowVisible(row, code in vals)
            if code in vals and not sl.isSliderDown():
                sl.setValue(vals[code])
        self.snd.setVisible(ddc.VOLUME in vals)
        self.cb_preset.clear()
        for val, label in (caps.get(ddc.COLOR_PRESET, {}).get("values") or {}).items():
            self.cb_preset.addItem(label, val)
        self.cb_preset.setCurrentIndex(self.cb_preset.findData(vals.get(ddc.COLOR_PRESET)))
        self.color_form.setRowVisible(self.cb_preset, self.cb_preset.count() > 0)

    def select(self, i: int) -> None:
        self.sel = i
        self.seg_buttons[i].setChecked(True)
        self._loading = True
        self.render_detail()
        self._loading = False

    def confirm_input(self, bus: int, cb: QComboBox) -> None:
        """Eingangswechsel kann das Bild dieses Monitors wegschalten – daher nachfragen."""
        new, cur = cb.currentData(), self.values.get(bus, {}).get(ddc.INPUT)
        if new == cur:
            return
        from PyQt6.QtWidgets import QMessageBox
        name = next((m["name"] for m in self.monitors if m["bus"] == bus), "Monitor")
        ans = QMessageBox.question(
            cb.window(), "Eingang wechseln",
            f"{name} auf „{cb.currentText()}“ umschalten?\n\nDanach zeigt dieser Monitor nicht mehr den PC "
            "an – zurück geht es über das Monitormenü oder mit dem anderen Monitor über diese App.")
        if ans == QMessageBox.StandardButton.Yes:
            self.send(bus, ddc.INPUT, new, refresh=True)
        else:
            self._loading = True
            cb.setCurrentIndex(cb.findData(cur))
            self._loading = False
