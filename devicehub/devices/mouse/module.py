"""Maus-Modul: Profile, DPI-Stufen, Tasten und Beleuchtung über libratbag (ratbagd).

Alle Einstellungen liegen im Speicher der Maus und gelten danach ohne laufendes
Programm – auch an anderen Rechnern. Änderungen werden gesammelt und mit
„In die Maus schreiben“ übertragen (das dauert einige Sekunden).
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import (
    QButtonGroup, QColorDialog, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from ...core.system import background, err_line
from ...ui.theme import AMBER, EDGE, HUES, INK, MUTED, TEXT, font
from ...ui.widgets import ToggleSwitch, form_layout, hint, labeled_slider, page, repolish
from ..base import DeviceModule
from . import ratbag as rb
from . import layouts
from .diagram import MouseDiagram
from .hidpp import HidppLive, find_hidpp_hidraw

POLL_MS = 10_000
LIVE_MS = 1000   # aktive DPI-Stufe/Profil direkt an der Maus abfragen (nur bei offenem Fenster)
COMMIT_QUIET_MS = 15_000  # so lange nach dem Schreiben keine Live-Abfragen: die Maus
                          # beantwortet HID++ nur nacheinander, ratbagd schreibt im Hintergrund
FAILS_UNTIL_GONE = 3      # erst nach so vielen Fehlschlägen gilt die Maus als getrennt

class DpiBar(QWidget):
    """Balken für eine DPI-Stufe: Höhe = Anteil am Maximum, aktive Stufe in Amber."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.frac, self.active, self.enabled_stage = 0.0, False, True
        self.setFixedHeight(56)

    def set(self, frac: float, active: bool, enabled: bool) -> None:
        self.frac, self.active, self.enabled_stage = frac, active, enabled
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        bw = min(28.0, w * 0.4)
        x = (w - bw) / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(EDGE))
        p.drawRoundedRect(QRectF(x, 0, bw, h), 4, 4)
        if self.enabled_stage:
            bh = max(4.0, h * self.frac)
            p.setBrush(QColor(AMBER if self.active else MUTED))
            p.drawRoundedRect(QRectF(x, h - bh, bw, bh), 4, 4)
        p.end()


class DpiStage(QFrame):
    """Eine DPI-Stufe: Wert, Balken, Standard-Auswahl, an/aus."""

    def __init__(self, index: int, on_change, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dpiStage")
        self.index, self.on_change, self.choices = index, on_change, []
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 10, 6, 10)
        v.setSpacing(6)
        self.lbl_no = QLabel(f"Stufe {index + 1}")
        self.lbl_no.setObjectName("hint")
        self.lbl_no.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bar = DpiBar()
        self.spin = QSpinBox()
        self.spin.setRange(50, 12000)
        self.spin.setSingleStep(50)
        self.spin.setSuffix(" DPI")
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setFont(font(15, QFont.Weight.Medium, numeric=True))
        # schmal ohne Pfeile: Wert direkt eintippen (NoButtons verträgt sich nicht mit dem Stylesheet)
        self.spin.setStyleSheet("QSpinBox { padding: 6px 4px; } "
                                "QSpinBox::up-button, QSpinBox::down-button { width: 0px; border: none; }")
        self.spin.setFixedWidth(104)
        self.spin.editingFinished.connect(self._dpi_done)
        self.rb_default = QRadioButton("Standard")
        self.rb_default.toggled.connect(lambda on: on and not self._loading and self.on_change(self, "default", True))
        self.sw = ToggleSwitch("an")
        self.sw.toggled.connect(lambda on: not self._loading and self.on_change(self, "enabled", on))
        for wdg in (self.lbl_no, self.bar, self.spin, self.rb_default, self.sw):
            v.addWidget(wdg, 0, Qt.AlignmentFlag.AlignHCenter if wdg is not self.bar else Qt.AlignmentFlag.AlignTop)
        self._loading = False

    def load(self, res: dict, max_dpi: int) -> None:
        self._loading = True
        self.res, self.choices = res, res["choices"]
        if self.choices:
            self.spin.setRange(self.choices[0], self.choices[-1])
        self.spin.setValue(res["dpi"])
        self.rb_default.setChecked(res["default"])
        self.sw.setChecked(not res["disabled"])
        self.sw.setEnabled(not res["active"])  # die Maus erlaubt nicht, die aktive Stufe abzuschalten
        self.sw.setToolTip("Die gerade aktive Stufe kann nicht abgeschaltet werden." if res["active"] else "")
        self.spin.setEnabled(not res["disabled"])
        self.rb_default.setEnabled(not res["disabled"])
        self.bar.set(res["dpi"] / max_dpi if max_dpi else 0, res["active"], not res["disabled"])
        self.setProperty("active", "true" if res["active"] and not res["disabled"] else "false")
        repolish(self)
        self._loading = False

    def _dpi_done(self) -> None:
        if self._loading:
            return
        v = self.spin.value()
        if self.choices:  # auf erlaubten Wert der Maus runden
            v = min(self.choices, key=lambda c: abs(c - v))
            self.spin.setValue(v)
        if v != self.res["dpi"]:
            self.on_change(self, "dpi", v)


class ButtonRow(QFrame):
    """Eine Taste in der Liste: Nummer wie in der Grafik, Name, Belegung, „Ändern“."""

    def __init__(self, index: int, on_hover, on_edit, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("btnRow")
        self.index, self.on_hover, self.on_edit = index, on_hover, on_edit
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 7, 8, 7)
        h.setSpacing(12)
        self.badge = QLabel(str(index + 1))
        self.badge.setObjectName("btnBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedSize(24, 24)
        self.badge.setFont(font(10, QFont.Weight.DemiBold, numeric=True))
        text = QVBoxLayout()
        text.setSpacing(1)
        self.name = QLabel()
        self.name.setFont(font(10.5, QFont.Weight.Medium))
        self.value = QLabel()
        self.value.setObjectName("btnValue")
        text.addWidget(self.name)
        text.addWidget(self.value)
        self.edit = QPushButton("Ändern")
        self.edit.clicked.connect(lambda: on_edit(index))
        h.addWidget(self.badge)
        h.addLayout(text, 1)
        h.addWidget(self.edit)

    def load(self, name: str, value: str, assigned: bool, locked: bool) -> None:
        self.name.setText(name)
        self.value.setText(value + ("  ·  fest" if locked else ""))
        self.setProperty("assigned", "true" if assigned else "false")
        self.edit.setVisible(not locked)
        self.setToolTip("Bleibt immer Linksklick, damit die Maus bedienbar bleibt." if locked else "")
        repolish(self)
        for wdg in (self.badge, self.value):
            repolish(wdg)

    def set_highlight(self, on: bool) -> None:
        if self.property("hl") != on:
            self.setProperty("hl", on)
            repolish(self)

    def enterEvent(self, _e) -> None:
        self.on_hover(self.index)

    def leaveEvent(self, _e) -> None:
        self.on_hover(-1)

    def mouseDoubleClickEvent(self, _e) -> None:
        if self.edit.isVisible():
            self.on_edit(self.index)


class MouseModule(DeviceModule):
    key = "mouse"
    title = "Maus"
    kind = "mouse"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        return [] if rb.installed() else ["libratbag (sudo pacman -S libratbag)"]

    def __init__(self, host) -> None:
        super().__init__(host)
        self.rb: rb.Ratbag | None = None
        self.dev: dict | None = None
        self.sel = 0              # bearbeitetes Profil
        self.pending = False      # ungespeicherte Änderungen
        self.busy = False
        self.error = ""
        self.live: HidppLive | None = None
        self.live_state: dict = {}
        self.live_error = ""
        self._live_busy = False
        self._quiet_until = 0.0   # bis dahin keine Live-Abfragen (monotonic)
        self._fails = 0
        self.profile_bars: list[dict] = []
        self.save_bars: list[tuple[QWidget, QLabel, QPushButton]] = []

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        pages = [("Profile und DPI", self.build_dpi()), ("Tasten", self.build_buttons()),
                 ("Beleuchtung", self.build_leds())]
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.refresh)
        self.live_timer = QTimer(self, interval=LIVE_MS, timeout=self.poll_live)
        return pages

    def start(self) -> None:
        self.timer.start()
        self.live_timer.start()
        self.refresh()

    def shutdown(self) -> None:
        if self.live:
            self.live.close()

    # ================================================== Live-Zustand (HID++)
    def poll_live(self) -> None:
        if self._live_busy or not self.dev or self.busy or time.monotonic() < self._quiet_until:
            return
        if not self.lbl_live.window().isVisible():
            return  # Fenster im Tray: keine Abfragen nötig
        try:
            _, vid, pid, *_ = self.dev["model"].split(":")
            ids = (int(vid, 16), int(pid, 16))
        except ValueError:
            return
        self._live_busy = True

        def work():
            try:
                if self.live is None:
                    path = find_hidpp_hidraw(*ids)
                    if not path:
                        return None, "HID++-Schnittstelle nicht gefunden"
                    self.live = HidppLive(path)
                return self.live.state(), ""
            except PermissionError:
                return None, "keine Berechtigung (udev-Regel fehlt)"
            except OSError as e:  # Maus abgezogen o. Ä.
                if self.live:
                    self.live.close()
                self.live = None
                return None, str(e)

        def done(res):
            self._live_busy = False
            st, err = res
            if err != self.live_error:
                self.live_error = err
                self.render()
            if st is not None and st != self.live_state:
                self.live_state = st
                if self.apply_live():
                    self.render()
                    self.host.status_changed()
        background(work, done)

    def apply_live(self) -> bool:
        """Aktives Profil und aktive DPI-Stufe aus der Live-Abfrage übernehmen.
        Liefert True, wenn sich dadurch etwas geändert hat."""
        st, dev = self.live_state, self.dev
        if not st or not dev or st.get("profile") is None:
            return False
        changed = False
        old_active = next((p["index"] for p in dev["profiles"] if p["active"]), None)
        for p in dev["profiles"]:
            on = p["index"] == st["profile"]
            changed |= p["active"] != on
            p["active"] = on
            if on and st.get("dpi_index") is not None:
                for r in p["resolutions"]:
                    act = r["index"] == st["dpi_index"]
                    changed |= r["active"] != act
                    r["active"] = act
        if old_active is not None and self.sel == old_active and old_active != st["profile"] \
                and st["profile"] < len(dev["profiles"]):
            self.sel = st["profile"]  # Ansicht folgt dem Profilwechsel an der Maus
        return changed

    def on_window_shown(self) -> None:
        self.refresh()

    def available(self) -> bool:
        return self.dev is not None

    def device_info(self) -> list:
        from ...core.deviceinfo import usb_target
        try:
            _, vid, pid, *_ = self.dev["model"].split(":")
        except (TypeError, ValueError):
            return []
        return [usb_target(self.device_name(), vid, pid, [
            ("Name laut ratbagd", self.dev.get("name") or "–"),
            ("Profile", str(len(self.dev.get("profiles") or []))),
            ("Live-Abfrage (HID++)", "aktiv" if self.live else (self.live_error or "–")),
        ])]

    def set_background(self, background: bool) -> None:
        for t in (self.timer, self.live_timer):
            t.stop() if background else t.start()

    def status_text(self) -> str:
        if self.error and not self.dev:
            return "Nicht verbunden"
        if not self.dev:
            return "Suche Maus …"
        prof = next((p for p in self.dev["profiles"] if p["active"]), None)
        short = self.layout.short if self.layout is not layouts.GENERIC else self.device_name()
        if not prof:
            return short
        dpi = self.live_state.get("dpi") or next((r["dpi"] for r in prof["resolutions"] if r["active"]), None)
        return f"{short}, Profil {prof['index'] + 1}" + (f", {dpi} DPI" if dpi else "")

    @property
    def layout(self) -> layouts.Layout:
        return layouts.for_model(self.dev["model"]) if self.dev else layouts.GENERIC

    def device_name(self) -> str:
        return (self.dev or {}).get("name") or "Maus"

    # ================================================== Gemeinsame Kopfleiste
    def header(self, v: QVBoxLayout, w: QWidget) -> None:
        """Gerätename, Profil-Auswahl und Speicherleiste – auf jeder Seite gleich."""
        w.setStyleSheet(f"QPushButton#segment:checked {{ border-color: {HUES['mouse']}; }}")
        name = QLabel("Maus wird gesucht …")
        name.setObjectName("deviceName")
        v.addWidget(name)
        seg = QHBoxLayout()
        seg.setSpacing(6)
        seg.addWidget(QLabel("Profil bearbeiten"))
        group = QButtonGroup(w)
        buttons = []
        for i in range(5):
            b = QPushButton()
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, ii=i: self.select_profile(ii))
            b.setVisible(False)
            group.addButton(b)
            buttons.append(b)
            seg.addWidget(b)
        seg.addStretch()
        v.addLayout(seg)
        self.profile_bars.append({"name": name, "buttons": buttons})

        bar = QFrame()
        bar.setObjectName("saveBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 8, 8, 8)
        msg = QLabel()
        btn = QPushButton("In die Maus schreiben")
        btn.setObjectName("primary")
        btn.clicked.connect(self.commit)
        bl.addWidget(msg, 1)
        bl.addWidget(btn)
        bar.setVisible(False)
        v.addWidget(bar)
        self.save_bars.append((bar, msg, btn))

    # ================================================== Seiten
    def build_dpi(self) -> QWidget:
        w, v = page()
        self.header(v, w)
        self.lbl_missing = hint()
        v.addWidget(self.lbl_missing)

        box = QGroupBox("Profil")
        f = form_layout(box)
        self.sw_profile = ToggleSwitch("Profil verwenden (sonst überspringt die Maus es beim Umschalten)")
        self.sw_profile.toggled.connect(lambda on: self.change(lambda: self.rb.set_profile_disabled(self.prof["path"], not on)))
        self.btn_use = QPushButton("Jetzt an der Maus verwenden")
        self.btn_use.clicked.connect(lambda: self.change(lambda: self.rb.set_profile_active(self.prof["path"])))
        self.cb_rate = QComboBox()
        self.cb_rate.activated.connect(lambda i: self.change(
            lambda: self.rb.set_report_rate(self.prof["path"], self.cb_rate.itemData(i))))
        f.addRow(self.sw_profile)
        f.addRow("Abfragerate", self.cb_rate)
        f.addRow("", self.btn_use)
        v.addWidget(box)
        self.profile_box = box

        dpi = QGroupBox("DPI-Stufen")
        dl = QVBoxLayout(dpi)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.stages = [DpiStage(i, self.on_stage) for i in range(5)]
        for s in self.stages:
            row.addWidget(s)
        dl.addLayout(row)
        self.lbl_dpi_hint = hint()
        dl.addWidget(self.lbl_dpi_hint)
        self.lbl_live = hint()
        dl.addWidget(self.lbl_live)
        v.addWidget(dpi)
        self.dpi_box = dpi
        v.addStretch()
        return w

    def build_buttons(self) -> QWidget:
        w, v = page()
        self.header(v, w)
        box = QGroupBox("Belegung")
        hue = HUES["mouse"]
        box.setStyleSheet(
            f"QFrame#btnRow {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 10px; }}"
            f"QFrame#btnRow[hl=\"true\"] {{ border-color: {hue}; }}"
            f"QFrame#btnRow QLabel {{ background: transparent; }}"
            f"QLabel#btnBadge {{ border-radius: 12px; border: 1.5px solid {hue}; color: {TEXT}; }}"
            f"QFrame#btnRow[assigned=\"false\"] QLabel#btnBadge {{ border: 1.5px dashed {EDGE}; color: {MUTED}; }}"
            f"QFrame#btnRow[hl=\"true\"] QLabel#btnBadge {{ background: {hue}; color: {INK}; }}"
            f"QLabel#btnValue {{ color: {AMBER}; }}"
            f"QFrame#btnRow[assigned=\"false\"] QLabel#btnValue {{ color: {MUTED}; }}")
        h = QHBoxLayout(box)
        h.setSpacing(18)
        self.diagram = MouseDiagram(hue)
        self.diagram.hovered.connect(self.highlight_button)
        self.diagram.clicked.connect(self.edit_button)
        h.addWidget(self.diagram, 0, Qt.AlignmentFlag.AlignTop)
        self.btn_list = QVBoxLayout()
        self.btn_list.setSpacing(6)
        lw = QWidget()
        lw.setLayout(self.btn_list)
        h.addWidget(lw, 1, Qt.AlignmentFlag.AlignTop)
        self.btn_rows: list[ButtonRow] = []
        v.addWidget(box)
        self.buttons_box = box
        self.lbl_layout = hint()
        self.lbl_layout.setVisible(False)
        v.addWidget(self.lbl_layout)
        v.addWidget(hint("Taste in der Grafik oder in der Liste anklicken (Doppelklick) zum Ändern. Gestrichelte "
                         "Nummern haben keine Funktion. Die linke Taste bleibt immer Linksklick."))
        v.addStretch()
        return w

    def build_leds(self) -> QWidget:
        w, v = page()
        self.header(v, w)
        self.led_boxes: list[dict] = []
        for i in range(2):
            box = QGroupBox(f"Zone {i + 1}")
            f = form_layout(box)
            mode = QComboBox()
            color = QPushButton()
            color.setObjectName("colorButton")
            color.setCursor(Qt.CursorShape.PointingHandCursor)
            dur = QSpinBox()
            dur.setRange(100, 20000)
            dur.setSingleStep(500)
            dur.setSuffix(" ms")
            bw, bright = labeled_slider(0, 255, 255)
            f.addRow("Effekt", mode)
            f.addRow("Farbe", color)
            f.addRow("Dauer eines Durchlaufs", dur)
            f.addRow("Helligkeit", bw)
            ctl = {"box": box, "form": f, "mode": mode, "color": color, "dur": dur, "bright": bright,
                   "rgb": (255, 255, 255)}
            mode.activated.connect(lambda _i, c=ctl: self.led_changed(c))
            color.clicked.connect(lambda _=False, c=ctl: self.pick_color(c))
            dur.editingFinished.connect(lambda c=ctl: self.led_changed(c))
            bright.sliderReleased.connect(lambda c=ctl: self.led_changed(c))
            v.addWidget(box)
            self.led_boxes.append(ctl)
        v.addWidget(hint("Welche Zone welche ist (Logo oder Leiste), probierst du am besten mit "
                         "unterschiedlichen Farben aus."))
        v.addStretch()
        return w

    # ================================================== Daten
    @property
    def prof(self) -> dict:
        return self.dev["profiles"][self.sel]

    def refresh(self) -> None:
        if self.busy or self.pending:
            return  # ungespeicherte Änderungen nicht mit dem Gerätestand überschreiben

        def work():
            try:
                if self.rb is None:
                    self.rb = rb.Ratbag()
                devs = self.rb.devices()
                return (self.rb.read_device(devs[0]), "") if devs else (None, "Keine Maus gefunden")
            except Exception as e:  # D-Bus-Fehler, ratbagd nicht erreichbar …
                return None, str(e).split(":")[-1].strip() or "ratbagd nicht erreichbar"
        background(work, self.on_data)

    def on_data(self, res) -> None:
        dev, err = res
        if dev is None and self.dev is not None:
            self._fails += 1
            if self._fails < FAILS_UNTIL_GONE:  # kurzer Aussetzer: letzten Stand behalten
                self.error = err
                self.render()
                return
        else:
            self._fails = 0
        first = self.dev is None and dev is not None
        self.dev, self.error = dev, err
        if dev:
            self.apply_live()  # ratbagd kennt Wechsel an der Maus nicht – Live-Werte haben Vorrang
        if dev and first:
            self.sel = next((p["index"] for p in dev["profiles"] if p["active"]), 0)
        self.render()
        self.host.status_changed()

    def reload_after_change(self) -> None:
        """Gerätestand nach einer Änderung neu lesen (ratbagd hält die ungespeicherten Werte)."""
        def work():
            try:
                return self.rb.read_device(self.dev["path"]), ""
            except Exception as e:
                return self.dev, str(e)
        background(work, self.on_data)

    def change(self, fn) -> None:
        """Eine Änderung an ratbagd senden; danach als ungespeichert markieren."""
        if self._loading or not self.dev:
            return

        def work():
            try:
                fn()
                return ""
            except Exception as e:
                return str(e).split(":")[-1].strip()

        def done(err):
            if err:
                self.host.message(f"✖ Änderung abgelehnt: {err}", 6000)
            else:
                self.pending = True
            self.reload_after_change()
        background(work, done)

    _loading = False

    # ================================================== Anzeige
    def render(self) -> None:
        self._loading = True
        dev = self.dev
        for pb in self.profile_bars:
            pb["name"].setText(self.device_name() if dev else "Keine Maus gefunden")
            for i, b in enumerate(pb["buttons"]):
                if dev and i < len(dev["profiles"]):
                    p = dev["profiles"][i]
                    b.setText(f"Profil {i + 1}" + (" (aktiv)" if p["active"] else " (aus)" if p["disabled"] else ""))
                    b.setVisible(True)
                    b.setChecked(i == self.sel)
                else:
                    b.setVisible(False)
        for bar, msg, btn in self.save_bars:
            bar.setVisible(self.pending or self.busy)
            msg.setText("Wird in die Maus geschrieben …" if self.busy
                        else "Ungespeicherte Änderungen – erst nach dem Schreiben gelten sie an der Maus.")
            btn.setEnabled(not self.busy)
        for wdg in (self.profile_box, self.dpi_box, self.buttons_box):
            wdg.setVisible(dev is not None)
        for c in self.led_boxes:
            c["box"].setVisible(False)  # render_leds blendet vorhandene Zonen ein
        self.lbl_missing.setText("" if dev else (
            f"{self.error}. Ist die Maus angeschlossen? ratbagd startet bei Bedarf automatisch."
            if self.error else ""))
        self.lbl_missing.setVisible(bool(self.lbl_missing.text()))
        if self.dev and self.error:
            note = "ratbagd antwortet gerade nicht (Maus beschäftigt?) – angezeigt wird der letzte Stand."
        elif self.live_error:
            note = f"Live-Anzeige nicht verfügbar: {self.live_error}. Angezeigt wird der letzte bekannte Stand."
        else:
            note = ""
        self.lbl_live.setText(note)
        self.lbl_live.setVisible(bool(note))
        self.lbl_dpi_hint.setText(" ".join(x for x in (
            self.layout.dpi_hint, "Die amberfarbene Stufe ist gerade aktiv, „Standard“ gilt nach dem Profilwechsel.") if x))
        if dev:
            self.render_profile()
            self.render_buttons()
            self.render_leds()
        self._loading = False

    def render_profile(self) -> None:
        p = self.prof
        self.sw_profile.setChecked(not p["disabled"])
        self.sw_profile.setEnabled(not p["active"])  # aktives Profil kann nicht abgeschaltet werden
        self.btn_use.setEnabled(not p["active"] and not p["disabled"])
        self.btn_use.setText("Ist an der Maus aktiv" if p["active"] else "Jetzt an der Maus verwenden")
        self.cb_rate.clear()
        for r in p["rates"]:
            self.cb_rate.addItem(f"{r} Hz ({1000 / r:.0f} ms)" if r else "–", r)
        self.cb_rate.setCurrentIndex(max(0, self.cb_rate.findData(p["rate"])))
        max_dpi = max([r["dpi"] for r in p["resolutions"] if not r["disabled"]] or [1])
        for stage, res in zip(self.stages, p["resolutions"]):
            stage.setVisible(True)
            stage.load(res, max_dpi)
        for stage in self.stages[len(p["resolutions"]):]:
            stage.setVisible(False)

    def render_buttons(self) -> None:
        p = self.prof
        while len(self.btn_rows) < len(p["buttons"]):
            row = ButtonRow(len(self.btn_rows), self.highlight_button, self.edit_button)
            self.btn_list.addWidget(row)
            self.btn_rows.append(row)
        assigned = {}
        for i, row in enumerate(self.btn_rows):
            row.setVisible(i < len(p["buttons"]))
            if i >= len(p["buttons"]):
                continue
            b = p["buttons"][i]
            assigned[i] = b["type"] != rb.ACTION_NONE
            row.load(self.layout.name(i), rb.describe_button(b["type"], b["value"]), assigned[i], i == 0)
        self.diagram.set_buttons(self.layout.parts, len(p["buttons"]), assigned, {0})
        lay = self.layout
        if lay is layouts.GENERIC:
            note = ("Für dieses Modell ist keine Tastenlage hinterlegt: eingezeichnet sind nur die Tasten, "
                    "die bei fast allen Mäusen gleich liegen. Welche Taste welche ist, zeigt ein Test – "
                    "Belegung ändern, schreiben, drücken.")
        else:
            note = ""
        self.lbl_layout.setText(note)
        self.lbl_layout.setVisible(bool(note))

    def highlight_button(self, i: int) -> None:
        """Taste in Grafik und Liste gleichzeitig hervorheben (-1 = keine)."""
        self.diagram.set_highlight(i)
        for row in self.btn_rows:
            row.set_highlight(row.index == i)

    def render_leds(self) -> None:
        p = self.prof
        for i, c in enumerate(self.led_boxes):
            if i >= len(p["leds"]):
                c["box"].setVisible(False)
                continue
            led = p["leds"][i]
            c["box"].setVisible(True)
            c["mode"].clear()
            for m in led["modes"]:
                c["mode"].addItem(rb.LED_MODES.get(m, f"Modus {m}"), m)
            c["mode"].setCurrentIndex(max(0, c["mode"].findData(led["mode"])))
            c["rgb"] = led["color"]
            self.paint_swatch(c)
            c["dur"].setValue(led["duration"] or 3000)
            c["bright"].setValue(led["brightness"])
            effect = led["mode"] in (2, 3)
            c["form"].setRowVisible(c["dur"], effect)
            c["form"].setRowVisible(c["color"], led["mode"] in (1, 3))
            c["form"].setRowVisible(c["bright"].parentWidget(), led["mode"] != 0)

    def paint_swatch(self, c: dict) -> None:
        r, g, b = c["rgb"]
        light = (r * 299 + g * 587 + b * 114) / 1000 > 140
        c["color"].setText(f"#{r:02x}{g:02x}{b:02x}")
        c["color"].setStyleSheet(f"background: rgb({r},{g},{b}); color: {'#16222E' if light else TEXT};")

    # ================================================== Aktionen
    def select_profile(self, i: int) -> None:
        self.sel = i
        self.render()

    def on_stage(self, stage: DpiStage, what: str, value) -> None:
        path = stage.res["path"]
        if what == "dpi":
            self.change(lambda: self.rb.set_dpi(path, value, stage.res["xy"]))
        elif what == "default":
            self.change(lambda: self.rb.set_resolution_default(path))
        elif what == "enabled":
            self.change(lambda: self.rb.set_resolution_disabled(path, not value))

    def edit_button(self, i: int) -> None:
        from .editor import ButtonEditor
        b = self.prof["buttons"][i]
        if i == 0 or i >= len(self.prof["buttons"]):
            return
        dlg = ButtonEditor(self.layout.name(i), self.sel + 1, b, self.buttons_box.window())
        if dlg.exec():
            kind, value = dlg.mapping()
            self.change(lambda: self.rb.set_button(b["path"], kind, value))

    def pick_color(self, c: dict) -> None:
        col = QColorDialog.getColor(QColor(*c["rgb"]), self.buttons_box.window(), "Farbe wählen")
        if col.isValid():
            c["rgb"] = (col.red(), col.green(), col.blue())
            self.paint_swatch(c)
            self.led_changed(c)

    def led_changed(self, c: dict) -> None:
        if self._loading:
            return
        i = self.led_boxes.index(c)
        path = self.prof["leds"][i]["path"]
        mode, rgb, dur, bright = c["mode"].currentData(), c["rgb"], c["dur"].value(), c["bright"].value()
        if mode != 0 and bright == 0:  # sonst bleibt die LED trotz Effekt dunkel
            bright = 255
        self.change(lambda: self.rb.set_led(path, mode, rgb, dur, bright))

    def commit(self) -> None:
        if not self.dev or self.busy:
            return
        self.busy = True
        self._quiet_until = time.monotonic() + COMMIT_QUIET_MS / 1000
        self.render()

        def work():
            try:
                return self.rb.commit(self.dev["path"]), ""
            except Exception as e:
                return -1, str(e).split(":")[-1].strip()

        def done(res):
            code, err = res
            self.busy = False
            if code == 0 and not err:
                self.pending = False
                self.host.message("✔ An die Maus übertragen – sie speichert im Hintergrund")
            else:
                self.host.message(f"✖ Schreiben fehlgeschlagen: {err or err_line('', code)}", 8000)
            self.reload_after_change()
            # ratbagd schreibt im Hintergrund; schlägt das fehl, setzt es die Werte zurück
            QTimer.singleShot(COMMIT_QUIET_MS, self.reload_after_change)
        background(work, done)
