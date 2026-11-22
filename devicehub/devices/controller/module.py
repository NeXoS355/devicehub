"""Controller-Modul: Live-Test, Vibration, Akku und (PlayStation) Lightbar-Farbe."""

from __future__ import annotations

from PyQt6.QtCore import QSocketNotifier, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QColorDialog, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QWidget,
)

from ...ui.theme import font
from ...ui.widgets import BatteryGauge, form_layout, hint, labeled_slider, page
from ..base import BatteryState, DeviceModule
from . import gamepad as gp
from .view import PadView

POLL_MS = 2000
POLL_BG_MS = 30_000   # im Tray: nur An-/Abstecken und Akku
RUMBLE_MS = 600


class ControllerModule(DeviceModule):
    key = "controller"
    title = "Controller"
    kind = "controller"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        try:
            import evdev  # noqa: F401
            return []
        except ImportError:
            return ["python-evdev (sudo pacman -S python-evdev)"]

    def __init__(self, host) -> None:
        super().__init__(host)
        self.pads: list[gp.Pad] = []
        self.pad: gp.Pad | None = None
        self.reader: gp.Reader | None = None
        self.notifier: QSocketNotifier | None = None
        self.nodes: frozenset[str] = frozenset()
        self.batt: tuple[int | None, bool] | None = None
        self.lightbar = None
        self.seen: set[str] = set()  # Controller, deren Lightbar schon gesetzt wurde

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        return [("Test", self.build_test())]

    def start(self) -> None:
        self.timer.start()
        self.poll(force=True)

    def shutdown(self) -> None:
        self.close_reader()

    def on_window_shown(self) -> None:
        self.poll(force=True)

    def set_background(self, background: bool) -> None:
        self.timer.setInterval(POLL_BG_MS if background else POLL_MS)

    def status_text(self) -> str:
        if not self.pad:
            return "Nicht verbunden"
        short = self.pad.name.removesuffix(" Controller")
        if self.batt and self.batt[0] is not None:
            return f"{short}, {self.batt[0]} %"
        return f"{short}, {self.pad.bus}"

    def available(self) -> bool:
        return self.pad is not None

    def device_info(self) -> list:
        from ...core.deviceinfo import Target, tool_for, usb_target
        out = []
        for p in self.pads:
            vid, pid = f"{p.vid:04x}", f"{p.pid:04x}"
            feats = [x for x, ok in (("Vibration", p.has_rumble), ("Lightbar", gp.lightbar_dir(p) is not None),
                                     ("Akkustand", gp.battery(p) is not None)) if ok]
            extra = [("Name laut Treiber", p.raw_name), ("Familie", gp.FAMILY_NAMES[p.family]),
                     ("Verbindung", p.bus), ("Treiber", p.driver), ("Gerätedatei", p.path),
                     ("Funktionen", ", ".join(feats) or "–")]
            if p.uniq:
                extra.insert(3, ("Kennung / MAC", p.uniq))
            if p.bus == "USB":
                out.append(usb_target(p.name, vid, pid, extra))
            else:  # per Bluetooth keine USB-Angaben
                out.append(Target(p.name, "–", tool_for(vid), [("ID", f"{vid}:{pid}"), *extra]))
        return out

    def battery(self) -> BatteryState | None:
        if not self.pad or not self.batt:
            return None
        level, charging = self.batt
        text = "unbekannt" if level is None else f"{level} %" + (" (lädt)" if charging else "")
        return BatteryState(self.pad.name, level, charging, text)

    # ================================================== Seiten
    def build_test(self) -> QWidget:
        w, v = page()
        head = QHBoxLayout()
        names = QHBoxLayout()
        self.lbl_name = QLabel("Suche Controller …")
        self.lbl_name.setObjectName("deviceName")
        names.addWidget(self.lbl_name)
        self.cmb_pad = QComboBox()
        self.cmb_pad.currentIndexChanged.connect(self.select_index)
        self.cmb_pad.setVisible(False)
        names.addWidget(self.cmb_pad)
        names.addStretch()
        head.addLayout(names, 1)
        self.gauge = BatteryGauge()
        self.gauge.setVisible(False)
        head.addWidget(self.gauge)
        v.addLayout(head)
        self.lbl_status = hint()
        v.addWidget(self.lbl_status)

        self.view = PadView()
        self.view.visibilityChanged.connect(self.update_listening)
        v.addWidget(self.view)

        vals = QGroupBox("Messwerte")
        g = QGridLayout(vals)
        g.setHorizontalSpacing(24)
        self.val_labels: dict[str, QLabel] = {}
        for i, (key, text) in enumerate((("ls", "Linker Stick"), ("rs", "Rechter Stick"), ("tr", "Trigger"))):
            g.addWidget(QLabel(text), 0, i)
            lbl = QLabel("–")
            lbl.setFont(font(15, numeric=True))
            g.addWidget(lbl, 1, i)
            self.val_labels[key] = lbl
        v.addWidget(vals)
        v.addWidget(hint("Liegt der Controller unberührt, sollten beide Sticks nahe 0 % stehen. "
                         "Bleibende Werte über etwa 10 % deuten auf Stick-Drift hin."))

        self.box_rumble = QGroupBox("Vibration")
        f = form_layout(self.box_rumble)
        sw, self.sld_rumble = labeled_slider(10, 100, int(self.cfg.get("rumble", 60)), " %")
        self.sld_rumble.valueChanged.connect(lambda x: self.cfg.set("rumble", x))
        f.addRow("Stärke", sw)
        btns = QHBoxLayout()
        for text, strong, weak in (("Linker Motor", 1, 0), ("Rechter Motor", 0, 1), ("Beide", 1, 1)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, s=strong, wk=weak: self.rumble(s, wk))
            btns.addWidget(b)
        btns.addStretch()
        bw = QWidget()
        bw.setLayout(btns)
        btns.setContentsMargins(0, 0, 0, 0)
        f.addRow("Testen", bw)
        v.addWidget(self.box_rumble)

        self.box_light = QGroupBox("Lightbar")
        fl = form_layout(self.box_light)
        self.btn_color = QPushButton("Farbe wählen …")
        self.btn_color.clicked.connect(self.pick_color)
        self.lbl_color = QLabel()
        self.lbl_color.setFixedSize(42, 22)
        fl.addRow("Farbe", self._row(self.lbl_color, self.btn_color))
        self.lbl_light_note = hint()
        fl.addRow(self.lbl_light_note)
        self.box_light.setVisible(False)
        v.addWidget(self.box_light)
        v.addStretch()
        return w

    @staticmethod
    def _row(*widgets) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        for x in widgets:
            h.addWidget(x)
        h.addStretch()
        return w

    # ================================================== Erkennung
    def poll(self, force: bool = False) -> None:
        nodes = gp.event_nodes()
        if force or nodes != self.nodes:
            self.nodes = nodes
            self.rescan()
        self.refresh_battery()

    def rescan(self) -> None:
        self.pads = gp.find_pads()
        keep = self.pad.path if self.pad else None
        self.cmb_pad.blockSignals(True)
        self.cmb_pad.clear()
        for p in self.pads:
            self.cmb_pad.addItem(f"{p.name} ({p.bus})")
        self.cmb_pad.setVisible(len(self.pads) > 1)
        idx = next((i for i, p in enumerate(self.pads) if p.path == keep), 0)
        if self.pads:
            self.cmb_pad.setCurrentIndex(idx)
        self.cmb_pad.blockSignals(False)
        for p in self.pads:  # gemerkte Lightbar-Farbe nach dem Verbinden wieder setzen
            if p.key not in self.seen:
                self.seen.add(p.key)
                self.restore_lightbar(p)
        self.seen &= {p.key for p in self.pads}
        new = self.pads[idx] if self.pads else None
        if (new and new.path) != keep:
            self.select(new)
        elif not new:
            self.select(None)

    def select_index(self, i: int) -> None:
        if 0 <= i < len(self.pads):
            self.select(self.pads[i])

    def select(self, pad: gp.Pad | None) -> None:
        self.close_reader()
        self.pad = pad
        if pad:
            try:
                self.reader = gp.Reader(pad)
            except OSError as ex:
                self.reader = None
                self.lbl_status.setText(f"Controller kann nicht gelesen werden: {ex.strerror}")
        self.view.set_pad(pad.family if pad else None, pad.labels() if pad else None)
        self.lightbar = gp.lightbar_dir(pad) if pad else None
        self.batt = gp.battery(pad) if pad else None
        self.render_device()
        self.update_listening(self.view.isVisible())
        self.host.battery_changed()

    def close_reader(self) -> None:
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        if self.reader:
            self.reader.close()
            self.reader = None

    # ================================================== Live-Eingaben
    def update_listening(self, visible: bool) -> None:
        """Eingaben nur lesen, solange die Ansicht sichtbar ist (spart CPU beim Spielen)."""
        if not self.reader:
            return
        if self.notifier is None:
            self.notifier = QSocketNotifier(self.reader.fd, QSocketNotifier.Type.Read, self)
            self.notifier.setEnabled(False)
            self.notifier.activated.connect(self.on_input)
        if visible and not self.notifier.isEnabled():
            try:
                self.reader.sync()
            except OSError:
                return self.lost()
            self.render_input()
        self.notifier.setEnabled(visible)

    def on_input(self, *_args) -> None:
        if not self.reader:
            return
        try:
            changed = self.reader.drain()
        except OSError:
            return self.lost()
        if changed:
            self.render_input()

    def lost(self) -> None:
        self.close_reader()
        self.pad = None  # beim nächsten Suchen neu öffnen
        QTimer.singleShot(0, lambda: self.poll(force=True))

    def render_input(self) -> None:
        r = self.reader
        (lx, ly), (rx, ry) = r.sticks()
        lt, rt = r.triggers()
        self.view.set_state(r.pressed(), (lx, ly), (rx, ry), lt, rt)
        pct = lambda x: f"{round(x * 100):+d} %"  # noqa: E731
        self.val_labels["ls"].setText(f"X {pct(lx)}   Y {pct(-ly)}")
        self.val_labels["rs"].setText(f"X {pct(rx)}   Y {pct(-ry)}")
        lab = self.pad.labels()
        self.val_labels["tr"].setText(f"{lab['lt']} {round(lt * 100)} %   {lab['rt']} {round(rt * 100)} %")

    # ================================================== Anzeige
    def refresh_battery(self) -> None:
        if not self.pad:
            return
        b = gp.battery(self.pad)
        if b != self.batt:
            self.batt = b
            self.render_device()
            self.host.battery_changed()

    def render_device(self) -> None:
        pad = self.pad
        self.box_rumble.setVisible(bool(pad and pad.has_rumble))
        self.box_light.setVisible(self.lightbar is not None)
        if not pad:
            self.lbl_name.setText("Kein Controller gefunden")
            self.lbl_status.setText("Controller per USB oder Bluetooth verbinden – er wird automatisch erkannt.")
            self.gauge.setVisible(False)
            for lbl in self.val_labels.values():
                lbl.setText("–")
            self.host.status_changed()
            return
        self.lbl_name.setText(pad.name)
        parts = [gp.FAMILY_NAMES[pad.family], pad.bus]
        if self.batt is None:
            parts.append("kein Akkustand (per Kabel)" if pad.bus == "USB" else "kein Akkustand gemeldet")
        self.lbl_status.setText(" · ".join(parts))
        self.gauge.setVisible(self.batt is not None)
        if self.batt:
            self.gauge.setLevel(*self.batt)

        self.render_lightbar()
        self.host.status_changed()

    # ================================================== Vibration
    def rumble(self, strong: float, weak: float) -> None:
        if not self.reader:
            return
        k = self.sld_rumble.value() / 100
        try:
            eid = self.reader.rumble(strong * k, weak * k, RUMBLE_MS)
        except OSError as ex:
            self.host.message(f"✖ Vibration nicht möglich: {ex.strerror or ex}")
            return
        reader = self.reader
        QTimer.singleShot(RUMBLE_MS + 200, lambda: reader.erase(eid) if reader is self.reader else None)

    # ================================================== Lightbar
    def render_lightbar(self) -> None:
        if self.lightbar is None:
            return
        rgb = gp.get_lightbar(self.lightbar) or (0, 0, 0)
        self.lbl_color.setStyleSheet(f"background: rgb{tuple(rgb)}; border-radius: 4px;")
        self.lbl_light_note.setText("Die Farbe wird gemerkt und beim nächsten Verbinden wieder gesetzt.")

    def pick_color(self) -> None:
        if self.lightbar is None or not self.pad:
            return
        cur = gp.get_lightbar(self.lightbar) or (0, 0, 255)
        c = QColorDialog.getColor(QColor(*cur), self.view.window(), "Lightbar-Farbe")
        if not c.isValid():
            return
        rgb = (c.red(), c.green(), c.blue())
        try:
            gp.set_lightbar(self.lightbar, rgb)
        except PermissionError:
            self.lbl_light_note.setText(
                "Keine Schreibrechte. Einmalig einrichten: sudo cp udev/71-peripherie-playstation.rules "
                "/etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger -s leds "
                "– danach Controller neu verbinden.")
            return
        except OSError as ex:
            self.host.message(f"✖ Lightbar: {ex.strerror or ex}")
            return
        colors = dict(self.cfg.get("lightbar", {}))
        colors[self.pad.key] = list(rgb)
        self.cfg.set("lightbar", colors)
        self.render_lightbar()
        self.host.message("✔ Lightbar-Farbe gesetzt")

    def restore_lightbar(self, pad: gp.Pad) -> None:
        rgb = self.cfg.get("lightbar", {}).get(pad.key)
        led = gp.lightbar_dir(pad)
        if rgb and led:
            try:
                gp.set_lightbar(led, tuple(rgb))
            except OSError:
                pass
