"""Licht-Modul (Philips Hue): Lampen, Szenen, Bildschirm- und Musik-Sync, Einrichtung.

Die Logik steckt im Paket `huesync` (auch im Terminal nutzbar: python3 -m huesync tui);
hier nur die Oberfläche. Der Sync läuft weiter, wenn das Fenster im Tray ist.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QFont
from PyQt6.QtWidgets import (
    QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from huesync import audiosync as aus
from huesync import screensync as ss

from ...core.system import background, gui
from ...ui.theme import AMBER, INK
from ...ui.widgets import ToggleSwitch, form_layout, hint, page, repolish
from ..base import DeviceModule
from . import engine as eng
from .room import RoomStrip

RELOAD_MS = 10_000
LIVE_MS = 100


def fslider(lo: float, hi: float, step: float, value: float, fmt) -> tuple[QWidget, QSlider]:
    """Regler für Kommazahlen: Ganzzahlen in Schritten von `step`, Anzeige über `fmt(wert)`."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(round(lo / step), round(hi / step))
    s.setValue(round(value / step))
    s.step = step  # type: ignore[attr-defined]
    lbl = QLabel(fmt(value))
    lbl.setMinimumWidth(96)
    lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    s.valueChanged.connect(lambda v: lbl.setText(fmt(v * step)))
    lay.addWidget(s, 1)
    lay.addWidget(lbl)
    return w, s


def kelvin(mirek: int) -> str:
    return f"{round(1_000_000 / max(1, mirek), -2):.0f} K"


class HueModule(DeviceModule):
    key = "hue"
    title = "Licht"
    kind = "light"

    def __init__(self, host) -> None:
        super().__init__(host)
        self.bridge, self.bcfg = eng.bridge_from_config()
        self.engine = eng.SyncEngine(self.bridge, self.on_engine_status) if self.bridge else None
        self.rooms: list[eng.Room] = []
        self.loose: list = []
        self.areas: list = []
        self.positions: dict = {}
        self.names: dict = {}
        self.info: dict = {}
        self.error = ""
        self.found: list = []        # bei der Einrichtung gefundene Bridges
        self.shape: tuple = ()       # welche Räume/Lampen gerade angezeigt sind
        self.rows: dict[str, dict] = {}
        self._updating = False
        self.sync_status = ""

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.page_lights = self.build_lights()
        self.page_sync = self.build_sync()
        self.page_setup = self.build_setup()
        self.timer = QTimer(self, interval=RELOAD_MS, timeout=self.reload)
        self.live_timer = QTimer(self, interval=LIVE_MS, timeout=self.update_live)
        return [("Lampen", self.page_lights), ("Sync", self.page_sync), ("Einrichtung", self.page_setup)]

    def start(self) -> None:
        self.timer.start()
        self.live_timer.start()
        if self.bridge:
            self.host.set_page_visible(self.page_setup, False)
            self.reload()
        else:
            for p in (self.page_lights, self.page_sync):
                self.host.set_page_visible(p, False)
            self.discover(quick=True)

    def shutdown(self) -> None:
        if self.engine and self.engine.streaming():
            self.engine.stop(rest=True)  # Lampen nicht auf einer Streamfarbe stehen lassen

    def on_window_shown(self) -> None:
        self.reload()

    def set_background(self, background: bool) -> None:
        # Der Sync läuft weiter; nur das Nachladen der Lampen und die Live-Anzeige ruhen
        for t in (self.timer, self.live_timer):
            t.stop() if background else t.start()

    def available(self) -> bool:
        return self.bridge is not None or bool(self.found)

    def status_text(self) -> str:
        if not self.bridge:
            return "Einrichtung nötig" if self.found else "Keine Bridge"
        if self.engine and self.engine.streaming():
            what = "Bildschirm" + (" + Musik" if self.engine.music_on else "") if self.engine.screen_on else "Musik"
            return f"Sync läuft · {what}"
        if self.error:
            return "Bridge nicht erreichbar"
        lights = [l for r in self.rooms if r.kind == "room" for l in r.lights] + self.loose
        if not lights:
            return "Hue Bridge"
        on = sum(l.on for l in lights)
        return f"{on} von {len(lights)} Lampen an"

    def tray_actions(self) -> list[QAction]:
        self.act_screen = QAction("Hue: Bildschirm-Sync", self, checkable=True)
        self.act_screen.triggered.connect(lambda on: self.set_sync(screen=on))
        self.act_music = QAction("Hue: Musik-Sync", self, checkable=True)
        self.act_music.triggered.connect(lambda on: self.set_sync(music=on))
        act_off = QAction("Hue: Alle Lichter aus", self)
        act_off.triggered.connect(self.all_off)
        for a in (self.act_screen, self.act_music, act_off):
            a.setEnabled(self.bridge is not None)
        return [self.act_screen, self.act_music, act_off]

    def device_info(self) -> list:
        from ...core.deviceinfo import Target
        if not self.bridge:
            return []
        i = self.info
        lights = {l.id for r in self.rooms for l in r.lights} | {l.id for l in self.loose}
        return [Target(i.get("name") or "Hue Bridge", i.get("swversion", "–"),
                       "der Hue-App (aktualisiert Bridge und Lampen automatisch)", [
            ("Adresse", self.bridge.ip), ("Modell", i.get("modelid", "–")),
            ("Bridge-ID", i.get("bridgeid", "–")), ("API-Version", i.get("apiversion", "–")),
            ("Lampen", str(len(lights))),
            ("Räume / Zonen", ", ".join(r.group.name for r in self.rooms) or "–"),
            ("Entertainment-Bereiche", ", ".join(a.name for a in self.areas) or "–"),
            ("Bildschirm-Sync möglich", "ja" if self.bcfg.get("clientkey") else
             "nein – Entertainment-Schlüssel fehlt, neu koppeln"),
            ("Einstellungen", "~/.config/huesync/config.json (auch für huesync im Terminal)"),
        ])]

    # ================================================== Laden
    def reload(self) -> None:
        if not self.bridge:
            return
        br, engine = self.bridge, self.engine

        def work():
            try:
                rooms, loose = eng.load_rooms(br)
                areas, positions, names = engine.area_info()
                info = self.info or eng.bridge_info(br.ip)
                return rooms, loose, areas, positions, names, info, ""
            except Exception as exc:
                return None, None, None, None, None, None, str(exc)
        background(work, self.on_loaded)

    def on_loaded(self, res) -> None:
        rooms, loose, areas, positions, names, info, err = res
        self.error = err
        if err:
            self.lbl_lights_status.setText(f"Bridge {self.bridge.ip} antwortet nicht: {err}")
            self.host.status_changed()
            return
        self.rooms, self.loose, self.areas, self.info = rooms, loose, areas, info
        self.positions, self.names = positions, names
        self.render_lights()
        self.render_sync_options()
        self.host.status_changed()

    # ================================================== Seite: Lampen
    def build_lights(self) -> QWidget:
        w, v = page()
        head = QHBoxLayout()
        self.lbl_bridge = QLabel("Philips Hue")
        self.lbl_bridge.setObjectName("deviceName")
        head.addWidget(self.lbl_bridge, 1)
        btn_off = QPushButton("Alle aus")
        btn_off.clicked.connect(self.all_off)
        head.addWidget(btn_off)
        v.addLayout(head)
        self.lbl_lights_status = hint()
        v.addWidget(self.lbl_lights_status)
        self.lights_box = QVBoxLayout()
        self.lights_box.setSpacing(14)
        v.addLayout(self.lights_box)
        v.addStretch()
        return w

    def render_lights(self) -> None:
        self.lbl_bridge.setText(self.info.get("name") or "Philips Hue")
        streaming = self.engine.streaming()
        self.lbl_lights_status.setText(
            f"Sync läuft: Die Lampen im Bereich „{self.engine.area_name}“ folgen gerade dem Stream und "
            "reagieren erst nach dem Sync wieder auf Änderungen hier." if streaming else
            "Räume schalten alle ihre Lampen. Zonen fassen Lampen aus verschiedenen Räumen zusammen.")
        shape = tuple((r.group.id, tuple(l.id for l in r.lights), tuple(s for s, _ in r.scenes)) for r in self.rooms) \
            + tuple(l.id for l in self.loose)
        if shape != self.shape:
            self.shape = shape
            self.build_light_widgets()
        self._updating = True
        for r in self.rooms:
            self.set_row(r.group)
            for l in r.lights:
                self.set_row(l)
        for l in self.loose:
            self.set_row(l)
        self._updating = False

    def build_light_widgets(self) -> None:
        while self.lights_box.count():
            item = self.lights_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = {}
        rooms = [r for r in self.rooms if r.kind == "room"]
        zones = [r for r in self.rooms if r.kind == "zone"]
        for r in rooms:
            box = QGroupBox(r.group.name)
            g = QGridLayout(box)
            g.setHorizontalSpacing(16)
            g.setColumnStretch(2, 1)
            self.add_light_row(g, 0, r.group, "Ganzer Raum", bold=True)
            for i, l in enumerate(r.lights, 1):
                self.add_light_row(g, i, l, l.name)
            self.add_scenes(g, len(r.lights) + 1, r)
            self.lights_box.addWidget(box)
        if zones:
            box = QGroupBox("Zonen")
            g = QGridLayout(box)
            g.setHorizontalSpacing(16)
            g.setColumnStretch(2, 1)
            row = 0
            for z in zones:
                self.add_light_row(g, row, z.group, z.group.name, bold=True)
                members = hint(", ".join(l.name for l in z.lights))
                g.addWidget(members, row + 1, 0, 1, 4)
                self.add_scenes(g, row + 2, z)
                row += 3
            self.lights_box.addWidget(box)
        if self.loose:
            box = QGroupBox("Ohne Raum")
            g = QGridLayout(box)
            g.setColumnStretch(2, 1)
            for i, l in enumerate(self.loose):
                self.add_light_row(g, i, l, l.name)
            self.lights_box.addWidget(box)

    def add_light_row(self, g: QGridLayout, row: int, light, label: str, bold: bool = False) -> None:
        name = QLabel(label)
        if bold:
            f = name.font()
            f.setWeight(QFont.Weight.DemiBold)
            name.setFont(f)
        sw = ToggleSwitch()
        sw.setAccessibleName(f"{label} an/aus")
        sw.toggled.connect(lambda on, lid=light.id: self.write_light(lid, "on", on))
        bw, bs = fslider(1, 100, 1, max(1.0, light.brightness), lambda x: f"{x:.0f} %")
        bs.setAccessibleName(f"{label} Helligkeit")
        deb_b = QTimer(self, singleShot=True, interval=250)
        deb_b.timeout.connect(lambda lid=light.id, s=bs: self.write_light(lid, "bri", s.value()))
        bs.valueChanged.connect(lambda _v, t=deb_b: None if self._updating else t.start())
        g.addWidget(name, row, 0)
        g.addWidget(sw, row, 1)
        g.addWidget(bw, row, 2)
        entry = {"sw": sw, "bs": bs, "light": light}
        if not light.is_group and light.mirek is not None:
            lo, hi = light.mirek_range
            ww, ws = fslider(lo, hi, 1, light.mirek, lambda m: kelvin(int(m)))
            ws.setInvertedAppearance(True)  # rechts kühl, links warm wie bei der Hue-App
            ws.setAccessibleName(f"{label} Farbtemperatur")
            ws.setMaximumWidth(260)
            deb_w = QTimer(self, singleShot=True, interval=250)
            deb_w.timeout.connect(lambda lid=light.id, s=ws: self.write_light(lid, "ct", s.value()))
            ws.valueChanged.connect(lambda _v, t=deb_w: None if self._updating else t.start())
            g.addWidget(ww, row, 3)
            entry["ws"] = ws
        self.rows[light.id] = entry

    def add_scenes(self, g: QGridLayout, row: int, room: eng.Room) -> None:
        if not room.scenes:
            return
        cb = QComboBox()
        cb.addItem("Szene wählen …", None)
        for sid, name in room.scenes:
            cb.addItem(name, sid)
        cb.activated.connect(lambda _i, c=cb: self.recall_scene(c))
        g.addWidget(QLabel("Szene"), row, 0)
        g.addWidget(cb, row, 2)

    def set_row(self, light) -> None:
        e = self.rows.get(light.id)
        if not e:
            return
        e["light"] = light
        e["sw"].setChecked(light.on)
        if not e["bs"].isSliderDown():
            e["bs"].setValue(round(max(1.0, light.brightness)))
        if "ws" in e and light.mirek is not None and not e["ws"].isSliderDown():
            e["ws"].setValue(light.mirek)

    def write_light(self, lid: str, what: str, value) -> None:
        if self._updating or not self.bridge:
            return
        e = self.rows.get(lid)
        if not e:
            return
        light, br = e["light"], self.bridge
        fn = {"on": lambda: br.set_on(light, bool(value)),
              "bri": lambda: br.set_brightness(light, float(value)),
              "ct": lambda: br.set_mirek(light, int(value))}[what]

        def work():
            try:
                fn()
                return ""
            except Exception as exc:
                return str(exc)

        def done(err):
            if err:
                self.host.message(f"✖ {light.name}: {err}", 6000)
            QTimer.singleShot(600, self.reload)
        background(work, done)

    def recall_scene(self, cb: QComboBox) -> None:
        sid, name = cb.currentData(), cb.currentText()
        cb.setCurrentIndex(0)
        if not sid:
            return
        br = self.bridge
        background(lambda: br.recall_scene(sid),
                   lambda _r: (self.host.message(f"✔ Szene „{name}“"), QTimer.singleShot(800, self.reload)))

    def all_off(self) -> None:
        if not self.bridge:
            return
        br, groups = self.bridge, [r.group for r in self.rooms if r.kind == "room"]
        background(lambda: [br.set_on(g, False) for g in groups],
                   lambda _r: (self.host.message("✔ Alle Lichter aus"), QTimer.singleShot(600, self.reload)))

    # ================================================== Seite: Sync
    def build_sync(self) -> QWidget:
        w, v = page()
        e = self.engine
        self.strip = RoomStrip()
        v.addWidget(self.strip)
        self.lbl_sync = hint("Kein Sync aktiv.")
        v.addWidget(self.lbl_sync)

        row = QHBoxLayout()
        self.btn_screen = QPushButton("Bildschirm-Sync")
        self.btn_music = QPushButton("Musik-Sync")
        for b in (self.btn_screen, self.btn_music):
            b.setCheckable(True)
            b.setMinimumHeight(38)
            # aus = normaler Knopf, an = Amber (Amber steht in der App für aktive Werte)
            b.setStyleSheet(f"QPushButton:checked {{ background: {AMBER}; color: {INK}; border-color: {AMBER}; }}")
            row.addWidget(b)
        self.btn_screen.clicked.connect(lambda on: self.set_sync(screen=on))
        self.btn_music.clicked.connect(lambda on: self.set_sync(music=on))
        row.addStretch()
        v.addLayout(row)
        v.addWidget(hint("Beides zusammen: der Bildschirm gibt die Farbe, die Musik die Helligkeit. "
                         "Alle Regler wirken sofort, auch während der Sync läuft."))
        if e is None:
            v.addStretch()
            return w

        gen = QGroupBox("Bereich")
        f = form_layout(gen)
        self.cb_area = QComboBox()
        self.cb_area.activated.connect(self.change_area)
        f.addRow("Entertainment-Bereich", self.cb_area)
        fw, self.sl_fps = fslider(ss.MIN_FPS, ss.MAX_FPS, 1, e.fps, lambda x: f"{x:.0f} Bilder/s")
        self.sl_fps.sliderReleased.connect(self.change_fps)
        f.addRow("Bildrate", fw)
        btn_pick = QPushButton("Anderen Bildschirm wählen")
        btn_pick.clicked.connect(self.repick)
        f.addRow("", btn_pick)
        v.addWidget(gen)

        img = QGroupBox("Bildschirm")
        fi = form_layout(img)
        m, t = e.mapping, e.tuning
        self.sp_cols, self.sp_rows = QSpinBox(), QSpinBox()
        self.sp_cols.setRange(1, 16)
        self.sp_rows.setRange(1, 8)
        self.sp_cols.setValue(m.cols)
        self.sp_rows.setValue(m.rows)
        self.sp_cols.valueChanged.connect(lambda x: self.set_map("cols", x))
        self.sp_rows.valueChanged.connect(lambda x: self.set_map("rows", x))
        zw = QWidget()
        zl = QHBoxLayout(zw)
        zl.setContentsMargins(0, 0, 0, 0)
        zl.addWidget(self.sp_cols)
        zl.addWidget(QLabel("quer ×"))
        zl.addWidget(self.sp_rows)
        zl.addWidget(QLabel("hoch"))
        zl.addStretch()
        fi.addRow("Zonen", zw)
        for label, obj, attr, lo, hi, step, fmt, tip in (
            ("Lesebreite", m, "blend", 0.25, 4.0, 0.05, lambda x: f"{x:.2f} Zonen",
             "Wie breit jede Lampe das Bild liest – 1 = vor allem die eigene Zone."),
            ("Abstand der Lesepunkte", m, "spread", 0.4, 2.0, 0.05, lambda x: f"{x:.2f}×",
             "Größer: nah beieinander stehende Lampen lesen deutlicher verschiedene Bildteile."),
            ("Belichtung", t, "brightness", 0.3, 3.0, 0.05, lambda x: f"{x:.2f}×", "Hellt vor dem Gamma auf."),
            ("Gamma", t, "gamma", 0.5, 3.0, 0.05, lambda x: f"{x:.2f}", "Über 1 mehr Kontrast, dunklere Mitten."),
            ("Sättigung", t, "saturation", 0.0, 2.5, 0.05, lambda x: f"{x:.2f}×", "1 = Farben wie auf dem Bildschirm."),
            ("Glättung", t, "smoothing", 0.0, 0.95, 0.05, lambda x: f"{x:.2f}", "Höher = ruhiger, aber träger."),
        ):
            sw, s = fslider(lo, hi, step, getattr(obj, attr), fmt)
            s.setToolTip(tip)
            s.valueChanged.connect(lambda val, o=obj, a=attr, st=step: self.set_live(o, a, round(val * st, 4)))
            fi.addRow(label, sw)
        v.addWidget(img)

        mus = QGroupBox("Musik")
        fm = form_layout(mus)
        mu = e.music
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("Takt – alle Lampen auf die Bassdrum", "pulse")
        self.cb_mode.addItem("Spektrum – jede Lampe ein Tonbereich", "spectrum")
        self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(mu.mode)))
        self.cb_mode.activated.connect(lambda _i: setattr(mu, "mode", self.cb_mode.currentData()))
        fm.addRow("Reagiert auf", self.cb_mode)
        iw, self.sl_int = fslider(0, 100, 5, mu.intensity, lambda x: f"{x:.0f} %")
        self.sl_int.valueChanged.connect(self.change_intensity)
        fm.addRow("Intensität", iw)
        self.lbl_flash = QLabel()
        self.lbl_flash.setWordWrap(True)
        fm.addRow("", self.lbl_flash)
        for label, attr, lo, hi, step, fmt in (
            ("Grundhelligkeit", "base", 0.0, 1.0, 0.05, lambda x: f"{x * 100:.0f} %"),
            ("Bass-Fokus", "bass_focus", 0.0, 1.0, 0.05, lambda x: f"{x * 100:.0f} %"),
            ("Empfindlichkeit", "sensitivity", 0.1, 3.0, 0.05, lambda x: f"{x:.2f}"),
        ):
            sw, s = fslider(lo, hi, step, getattr(mu, attr), fmt)
            if attr == "bass_focus":  # wie in der TUI: ein Regler für Bass-Fokus und Stimmenfilter
                s.valueChanged.connect(lambda val, st=step: aus.set_focus(mu, round(val * st, 4)))
            else:
                s.valueChanged.connect(lambda val, a=attr, st=step: setattr(mu, a, round(val * st, 4)))
            fm.addRow(label, sw)
        self.change_intensity(self.sl_int.value())
        v.addWidget(mus)

        end = QGroupBox("Wenn der Sync endet")
        fe = form_layout(end)
        self.cb_exit = QComboBox()
        for k, text in eng.EXIT_CHOICES.items():
            self.cb_exit.addItem(text, k)
        self.cb_exit.setCurrentIndex(max(0, self.cb_exit.findData(e.on_exit)))
        self.cb_exit.activated.connect(self.change_exit)
        fe.addRow("Lampen", self.cb_exit)
        xw, self.sl_exit = fslider(1, 100, 1, e.exit_brightness, lambda x: f"{x:.0f} %")
        self.sl_exit.valueChanged.connect(lambda x: setattr(e, "exit_brightness", float(x)))
        fe.addRow("Helligkeit danach", xw)
        self.exit_form, self.exit_row = fe, xw
        fe.setRowVisible(xw, e.on_exit == "warm")
        v.addWidget(end)

        save = QHBoxLayout()
        save.addWidget(hint("Gespeichert wird in ~/.config/huesync – die Werte gelten auch für huesync im Terminal."), 1)
        btn_save = QPushButton("Einstellungen speichern")
        btn_save.clicked.connect(self.save)
        save.addWidget(btn_save)
        v.addLayout(save)
        v.addStretch()
        return w

    def render_sync_options(self) -> None:
        if not self.engine:
            return
        self.cb_area.blockSignals(True)
        self.cb_area.clear()
        for a in self.areas:
            self.cb_area.addItem(f"{a.name} ({len(a.channels)} Lampen)", a.name)
        self.cb_area.setCurrentIndex(max(0, self.cb_area.findData(self.engine.area_name)))
        self.cb_area.blockSignals(False)
        self.strip.set_layout(self.positions, self.names, self.engine.mapping)
        self.render_sync_state()

    def render_sync_state(self) -> None:
        e = self.engine
        running = bool(e and e.streaming())
        for b, on, what in ((self.btn_screen, bool(e and e.screen_on and running), "Bildschirm-Sync"),
                            (self.btn_music, bool(e and e.music_on and running), "Musik-Sync")):
            b.setChecked(on)
            b.setText(f"{what} läuft – stoppen" if on else f"{what} starten")
        if hasattr(self, "act_screen"):
            self.act_screen.setChecked(self.btn_screen.isChecked())
            self.act_music.setChecked(self.btn_music.isChecked())
        self.lbl_sync.setText(self.sync_status if (running or self.sync_status) else "Kein Sync aktiv.")

    def set_sync(self, screen: bool | None = None, music: bool | None = None) -> None:
        e = self.engine
        if not e:
            return
        running = e.streaming()
        if screen is not None:
            e.screen_on = screen
            e.music_on = e.music_on and running
        if music is not None:
            e.music_on = music
            e.screen_on = e.screen_on and running
        self.sync_status = "Startet …" if (e.screen_on or e.music_on) else "Stoppt …"
        e.apply()
        self.render_sync_state()
        self.host.status_changed()

    def on_engine_status(self, text: str) -> None:
        def show():
            self.sync_status = text
            self.render_sync_state()
            self.host.status_changed()
            if not (self.engine and self.engine.streaming()):
                QTimer.singleShot(800, self.reload)
        gui(show)

    def update_live(self) -> None:
        e = self.engine
        if not e or not self.page_sync.isVisible():
            return
        running = e.streaming()
        if running or self.strip.streaming:
            self.strip.set_live(e.snapshot(), running, running and not e.screen_on)
        want = (bool(e.screen_on and running), bool(e.music_on and running))
        if want != (self.btn_screen.isChecked(), self.btn_music.isChecked()):
            self.render_sync_state()  # z. B. Sync von selbst beendet (Fehler, Bridge weg)

    def set_live(self, obj, attr: str, value) -> None:
        setattr(obj, attr, value)  # der Stream liest Tuning/Mapping jedes Bild neu
        if obj is self.engine.mapping:
            self.strip.update()

    def set_map(self, what: str, value: int) -> None:
        setattr(self.engine.mapping, what, value)
        self.strip.update()

    def change_intensity(self, raw: int) -> None:
        pct = raw * 5.0
        self.engine.music.intensity = pct
        safe = aus.flash_safe(pct)
        self.lbl_flash.setText("Ruhig genug für Menschen mit Photosensitivität (höchstens 3 Wechsel pro Sekunde)."
                               if safe else "Achtung: Ab hier können die Lampen schneller als 3× pro Sekunde "
                                            "flackern – für Menschen mit Photosensitivität ungeeignet.")
        self.lbl_flash.setProperty("state", "empty" if safe else "rec")
        repolish(self.lbl_flash)

    def change_area(self, _i: int) -> None:
        self.engine.area_name = self.cb_area.currentData()
        if self.engine.streaming():
            self.engine.restart()
        self.reload()

    def change_fps(self) -> None:
        self.engine.fps = self.sl_fps.value()
        if self.engine.streaming():
            self.engine.restart()

    def change_exit(self, _i: int) -> None:
        self.engine.on_exit = self.cb_exit.currentData()
        self.exit_form.setRowVisible(self.exit_row, self.engine.on_exit == "warm")

    def repick(self) -> None:
        e = self.engine
        e.pick = True
        e.screen_on = True
        self.sync_status = "KDE fragt gleich, welcher Bildschirm gelesen werden soll …"
        e.restart()
        self.render_sync_state()

    def save(self) -> None:
        self.engine.save()
        self.host.message("✔ Sync-Einstellungen gespeichert")

    # ================================================== Seite: Einrichtung
    def build_setup(self) -> QWidget:
        w, v = page()
        name = QLabel("Hue Bridge koppeln")
        name.setObjectName("deviceName")
        v.addWidget(name)
        v.addWidget(hint("Die App spricht direkt mit der Bridge im Heimnetz – ohne Cloud und ohne Konto."))
        box = QGroupBox("Bridge")
        f = form_layout(box)
        self.cb_found = QComboBox()
        self.cb_found.setPlaceholderText("Noch keine gefunden")
        btn_find = QPushButton("Suchen")
        btn_find.clicked.connect(lambda: self.discover(quick=False))
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.cb_found, 1)
        rl.addWidget(btn_find)
        f.addRow("Gefunden", row)
        self.ed_ip = QLineEdit()
        self.ed_ip.setPlaceholderText("oder Adresse eingeben, z. B. 192.168.0.10")
        f.addRow("Adresse", self.ed_ip)
        v.addWidget(box)
        steps = QLabel("1. Auf „Koppeln“ klicken.\n2. Innerhalb von 30 Sekunden den runden Knopf oben auf der "
                       "Bridge drücken. Die Bridge zeigt dabei nichts an – das ist normal.")
        steps.setWordWrap(True)
        v.addWidget(steps)
        self.btn_pair = QPushButton("Koppeln")
        self.btn_pair.setObjectName("primary")
        self.btn_pair.clicked.connect(self.pair)
        self.lbl_setup = hint()
        r2 = QHBoxLayout()
        r2.addWidget(self.btn_pair)
        r2.addWidget(self.lbl_setup, 1)
        v.addLayout(r2)
        v.addStretch()
        return w

    def discover(self, quick: bool) -> None:
        from huesync import discovery
        self.lbl_setup.setText("" if quick else "Suche im Heimnetz …")

        def work():
            try:
                # Beim Start nur mDNS (leise, kurz); auf Knopfdruck auch Internetabfrage und Netzwerkscan
                devs = discovery.mdns_discover(timeout=2.0) if quick else discovery.discover(scan=True)
                return [d for d in devs if d.kind == "bridge"]
            except Exception:
                return []

        def done(found):
            self.found = found
            self.cb_found.clear()
            for d in found:
                self.cb_found.addItem(f"{d.name or 'Hue Bridge'} – {d.ip}", d.ip)
            if found:
                self.cb_found.setCurrentIndex(0)  # mit Platzhaltertext wählt Qt sonst nichts aus
            if not quick:
                self.lbl_setup.setText(f"{len(found)} Bridge(s) gefunden." if found else
                                       "Keine Bridge gefunden – Adresse von Hand eingeben (steht im Router).")
            self.host.status_changed()
        background(work, done)

    def pair(self) -> None:
        from huesync import bridge as bridge_mod
        from huesync import config
        ip = self.ed_ip.text().strip() or self.cb_found.currentData()
        if not ip:
            self.lbl_setup.setText("Erst eine Bridge suchen oder ihre Adresse eingeben.")
            return
        self.btn_pair.setEnabled(False)
        self.lbl_setup.setText("Jetzt den runden Knopf auf der Bridge drücken – noch 30 Sekunden …")

        def work():
            try:
                key, clientkey = bridge_mod.pair(ip, app="peripherie", wait=30.0)
                config.set_device("bridge", ip=ip, key=key, clientkey=clientkey)
                return ""
            except bridge_mod.NotPressed:
                return "Der Knopf wurde nicht rechtzeitig gedrückt. Nochmal auf „Koppeln“ klicken."
            except Exception as exc:
                return f"Koppeln fehlgeschlagen: {exc}"

        def done(err):
            self.btn_pair.setEnabled(True)
            if err:
                self.lbl_setup.setText(err)
                return
            self.lbl_setup.setText("✔ Gekoppelt.")
            self.bridge, self.bcfg = eng.bridge_from_config()
            self.engine = eng.SyncEngine(self.bridge, self.on_engine_status)
            self.host.notify("Hue Bridge gekoppelt – die App einmal neu starten, um den Sync zu nutzen.")
            self.host.set_page_visible(self.page_lights, True)
            self.host.set_page_visible(self.page_setup, False)
            self.reload()
        background(work, done)
