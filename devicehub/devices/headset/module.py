"""Headset-Modul: Seiten, Zustand und Logik für Headsets (HeadsetControl + PipeWire)."""

from __future__ import annotations

from PyQt6.QtCore import QProcess, Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSlider,
    QSpinBox, QVBoxLayout, QWidget,
)

from ...core import deviceinfo, pipewire
from ...core.config import CONFIG_DIR
from ...core.system import background, err_line, run
from ...ui.theme import AMBER, MUTED, font
from ...ui.widgets import (
    BalanceMeter, BatteryGauge, ToggleSwitch, form_layout, hbox, hint,
    labeled_slider, page, repolish,
)
from ..base import BatteryState, DeviceModule
from .backend import (
    DEVICE_PAGE_CAPS, EQ_FREQS, EQ_PRESETS, MAX_DISCRETE_STEPS, SIMPLE_OPTIONS, SLIDER_OPTIONS,
    HeadsetControl, level_to_step, step_candidates, step_names,
)
from .soft_eq import SoftEQ

POLL_MS = 30_000
POLL_BG_MS = 120_000  # im Tray nur Akku fürs Tray-Symbol
EQ_WATCH_MS = 10_000  # Ersatz, falls „pactl subscribe“ nicht läuft


def eq_value_label(lbl: QLabel, raw: int) -> None:
    """dB-Wert anzeigen; angehobene/abgesenkte Bänder in Amber, neutrale gedämpft."""
    lbl.setText("0" if raw == 0 else f"{raw / 2:+.1f}".replace(".", ","))
    lbl.setStyleSheet(f"color: {AMBER if raw else MUTED};")


class HeadsetModule(DeviceModule):
    key = "headset"
    title = "Headset"
    kind = "headset"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        return [] if HeadsetControl.installed() else ["headsetcontrol"]

    def __init__(self, host) -> None:
        super().__init__(host)
        self.hc = HeadsetControl(test_mode=host.test_mode)
        self.device: dict = {}
        self.dev_key: str | None = None       # "0xVID:0xPID" des erkannten Headsets
        self.caps: set[str] = set()
        self.sink: str | None = None
        self.source: str | None = None
        self._battery: BatteryState | None = None
        self._updating = False  # verhindert Rückkopplung beim Setzen aus dem Status
        self._eq_bulk = False
        self._reapplied = False
        self._mic_profile: str | None = None
        self.side_steps: int | None = None
        self.side_key: str | None = None
        self._side_busy = False
        self.soft_eq = SoftEQ(CONFIG_DIR)

        # Registrierung: was bei welcher Capability sichtbar ist
        self.gated_rows: list[tuple[str, QFormLayout, QWidget]] = []
        self.gated_widgets: list[tuple[str, QWidget]] = []
        self.gated_groups: list[tuple[QWidget, set[str]]] = []
        self.option_widgets: dict[str, QWidget] = {}

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        pages = [
            ("Übersicht", self.build_overview()),
            ("Audio und Mikrofon", self.build_audio()),
            ("Equalizer", self.build_eq()),
        ]
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.refresh)
        # EQ-Wächter: reagiert auf PipeWire-Ereignisse statt ständig nachzufragen
        self.eq_watch = QTimer(self, interval=EQ_WATCH_MS, timeout=self.watch_soft_eq)
        self.eq_debounce = QTimer(self, singleShot=True, interval=800, timeout=self.watch_soft_eq)
        self.pa_events = QProcess(self)
        self.pa_events.readyReadStandardOutput.connect(self.on_pa_event)
        self.pa_events.errorOccurred.connect(lambda _e: self.eq_watch.start())
        self.pa_events.finished.connect(lambda *_: self.eq_watch.start())
        self.in_background = False
        return pages

    def start(self) -> None:
        self.apply_capabilities(None)  # bis zur Erkennung alles ausgegraut
        self.update_eq_state()
        self.timer.start()
        self.pa_events.start("pactl", ["subscribe"])
        self.refresh()

    def shutdown(self) -> None:
        self.pa_events.finished.disconnect()
        self.pa_events.kill()
        self.pa_events.waitForFinished(500)
        self.soft_eq.stop()

    def set_background(self, background: bool) -> None:
        self.in_background = background
        self.timer.setInterval(POLL_BG_MS if background else POLL_MS)

    def on_pa_event(self) -> None:
        """Zeilen wie „Event 'new' on sink #42“ – nur Geräte, nicht Lautstärkeänderungen."""
        data = bytes(self.pa_events.readAllStandardOutput()).decode(errors="replace")
        if any(("'new'" in ln or "'remove'" in ln) and (" on sink " in ln or " on card " in ln)
               for ln in data.splitlines()):
            self.eq_debounce.start()

    def on_window_shown(self) -> None:
        self.refresh()

    def battery(self) -> BatteryState | None:
        return self._battery

    def available(self) -> bool:
        return self.dev_key is not None

    def device_info(self) -> list:
        if not self.dev_key:
            return []
        d = self.device
        return [deviceinfo.usb_target(self.lbl_name.text(), d.get("id_vendor", ""), d.get("id_product", ""), [
            ("HeadsetControl", getattr(self, "hc_version", "–")),
            ("Funktionen", ", ".join(d.get("capabilities_str") or []) or "–"),
        ])]

    def status_text(self) -> str:
        if not self.dev_key:
            return "Nicht verbunden"
        b = self._battery
        name = self.device.get("product") or "verbunden"
        return f"{name}, {b.level} %" if b and b.level is not None else name

    def tray_actions(self) -> list[QAction]:
        return [QAction("Mikrofon stumm/an", self, triggered=self.toggle_mic_mute)]

    def on_tray_middle_click(self) -> bool:
        self.toggle_mic_mute()
        return True

    # ================================================== Capabilities
    def gate_row(self, cap: str, form: QFormLayout, label: str, widget: QWidget) -> QWidget:
        if label or not isinstance(widget, ToggleSwitch):
            form.addRow(label, widget)
        else:
            form.addRow(widget)  # Schalter tragen ihre Beschriftung selbst
        self.gated_rows.append((cap, form, widget))
        return widget

    def gate_widget(self, cap: str, widget: QWidget) -> QWidget:
        self.gated_widgets.append((cap, widget))
        return widget

    def gate_group(self, group: QWidget, caps: set[str]) -> QWidget:
        self.gated_groups.append((group, caps))
        return group

    def has(self, cap: str) -> bool:
        return cap in self.caps

    def apply_capabilities(self, caps: set[str] | None) -> None:
        """caps = None: kein Headset → alles sichtbar, aber ausgegraut."""
        known = caps is not None
        self.caps = caps or set()
        for cap, form, w in self.gated_rows:
            form.setRowVisible(w, not known or self.has(cap))
            w.setEnabled(known)
        for cap, w in self.gated_widgets:
            w.setVisible(not known or self.has(cap))
            w.setEnabled(known)
        for group, gcaps in self.gated_groups:
            group.setVisible(not known or bool(self.caps & gcaps))
        self.lbl_hw_mute_note.setVisible(known and not self.has("CAP_MICROPHONE_MUTE_STATUS"))
        self.lbl_caps.setText(
            "" if not known else f"{len(self.caps)} Funktionen erkannt – nicht unterstützte sind ausgeblendet.")

    # ================================================== Seiten
    def build_overview(self) -> QWidget:
        w, v = page()
        head = QHBoxLayout()
        head.setSpacing(20)
        names = QVBoxLayout()
        names.setSpacing(4)
        self.lbl_name = QLabel("Suche Headset …")
        self.lbl_name.setObjectName("deviceName")
        self.lbl_caps = hint()
        self.lbl_batt = QLabel()
        self.lbl_batt.setObjectName("batteryNote")
        names.addWidget(self.lbl_name)
        names.addWidget(self.lbl_caps)
        names.addWidget(self.lbl_batt)
        head.addLayout(names, 1)
        head.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.gauge = BatteryGauge()
        self.gate_widget("CAP_BATTERY_STATUS", self.gauge)
        head.addWidget(self.gauge, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)
        v.addSpacing(6)

        box = QGroupBox("Status")
        fl = form_layout(box)
        fl.setHorizontalSpacing(24)
        fl.setVerticalSpacing(8)
        self.lbl_sidetone = QLabel("–")
        self.lbl_hw_mute = QLabel("–")
        self.lbl_mic_arm = QLabel("–")
        self.lbl_vol = QLabel("–")
        self.lbl_mic = QLabel("–")
        self.gate_row("CAP_SIDETONE", fl, "Sidetone", self.lbl_sidetone)
        self.gate_row("CAP_MICROPHONE_MUTE_STATUS", fl, "Mute-Knopf am Headset", self.lbl_hw_mute)
        self.gate_row("CAP_MICROPHONE_ATTACHMENT_STATUS", fl, "Mikrofon angesteckt", self.lbl_mic_arm)
        fl.addRow("Lautstärke", self.lbl_vol)
        fl.addRow("Mikrofon", self.lbl_mic)
        v.addWidget(box)

        h = QHBoxLayout()
        h.setSpacing(10)
        self.btn_mute = QPushButton("Mikrofon stummschalten")
        self.btn_mute.setObjectName("micButton")
        self.btn_mute.setProperty("muted", "false")
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mute.clicked.connect(self.toggle_mic_mute)
        self.btn_enable_mic = QPushButton("Mikrofon aktivieren")
        self.btn_enable_mic.setObjectName("primary")
        self.btn_enable_mic.clicked.connect(self.enable_mic_profile)
        self.btn_enable_mic.setVisible(False)
        btn_ref = QPushButton("Aktualisieren")
        btn_ref.clicked.connect(self.refresh)
        h.addWidget(self.btn_mute)
        h.addWidget(self.btn_enable_mic)
        h.addStretch()
        h.addWidget(btn_ref)
        v.addLayout(h)

        self.chk_reapply = ToggleSwitch("Gespeicherte Einstellungen beim Start erneut anwenden")
        self.chk_reapply.setChecked(self.cfg.get("reapply", False))
        self.chk_reapply.toggled.connect(lambda b: self.cfg.set("reapply", b))
        v.addWidget(self.chk_reapply)

        self.add_device_sections(v)
        v.addStretch()
        return w

    def section(self, v: QVBoxLayout, title: str) -> QLabel:
        lbl = QLabel(title)
        lbl.setObjectName("sectionTitle")
        v.addWidget(lbl)
        return lbl

    def make_option(self, key: str) -> QWidget:
        """Schalter bzw. Auswahlliste für eine einfache Gerätefunktion."""
        cap, flag, label, choices = SIMPLE_OPTIONS[key]
        if choices is None:
            w = ToggleSwitch(label)
            w.setChecked(bool(self.cfg.get(key, False)))
            w.toggled.connect(lambda b, k=key, fl=flag: self.hs(k, [fl, str(int(b))], b))
        else:
            w = QComboBox()
            w.addItems(choices)
            w.setCurrentIndex(int(self.cfg[key]) if self.cfg.get(key) is not None else -1)
            w.setPlaceholderText("Unbekannt")
            w.activated.connect(lambda i, k=key, fl=flag: self.hs(k, [fl, str(i)], i))
        self.option_widgets[key] = w
        return w

    def add_option(self, form: QFormLayout, key: str) -> None:
        cap, _, label, choices = SIMPLE_OPTIONS[key]
        self.gate_row(cap, form, "" if choices is None else label, self.make_option(key))

    def add_slider(self, form: QFormLayout, key: str, label: str) -> QSlider:
        cap, flag, lo, hi, default, suffix = SLIDER_OPTIONS[key]
        w, s = labeled_slider(lo, hi, self.cfg.get(key, default), suffix)
        s.sliderReleased.connect(lambda k=key, fl=flag, sl=s: self.hs(k, [fl, str(sl.value())], sl.value()))
        self.gate_row(cap, form, label, w)
        return s

    def build_audio(self) -> QWidget:
        w, v = page()

        mix = QGroupBox("ChatMix")
        ml = QVBoxLayout(mix)
        self.balance = BalanceMeter("Chat", "Spiel")
        self.lbl_chatmix = hint("–")
        ml.addWidget(self.balance)
        ml.addWidget(self.lbl_chatmix)
        v.addWidget(self.gate_group(mix, {"CAP_CHATMIX_STATUS"}))

        out = QGroupBox("Kopfhörer")
        fo = form_layout(out)
        sw, self.sl_vol = labeled_slider(0, 150, 50, " %")
        self.sl_vol.valueChanged.connect(self.set_sink_volume)
        self.chk_out_mute = ToggleSwitch("Stumm")
        self.chk_out_mute.toggled.connect(lambda b: self.set_pulse_mute("sinks", b))
        fo.addRow("Lautstärke (System)", sw)
        fo.addRow(self.chk_out_mute)
        self.add_option(fo, "volume_limiter")
        self.add_option(fo, "anc")
        v.addWidget(out)

        mic = QGroupBox("Mikrofon")
        fm = form_layout(mic)
        mw, self.sl_mic = labeled_slider(0, 150, 100, " %")
        self.sl_mic.valueChanged.connect(self.set_source_volume)
        self.chk_mic_mute = ToggleSwitch("Stumm (System)")
        self.chk_mic_mute.toggled.connect(lambda b: self.set_pulse_mute("sources", b))
        fm.addRow("Pegel (System)", mw)
        fm.addRow(self.chk_mic_mute)
        self.add_slider(fm, "mic_volume", "Verstärkung (Headset)")

        # Sidetone-Regler passt sich ans Headset an: Rastpunkte bei Stufen-Geräten,
        # stufenlos 0–128 bei Geräten, deren Stufenzahl nicht bekannt ist.
        self.sl_side = QSlider(Qt.Orientation.Horizontal)
        self.lbl_side_step = QLabel()
        self.lbl_side_step.setMinimumWidth(72)
        self.lbl_side_step.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.sl_side.valueChanged.connect(lambda val: self.lbl_side_step.setText(self.side_text(val)))
        self.side_timer = QTimer(self, singleShot=True, interval=250, timeout=self.apply_sidetone)
        self.sl_side.valueChanged.connect(lambda _: None if self._updating else self.side_timer.start())
        self.side_row = self.gate_row("CAP_SIDETONE", fm, "Sidetone (Mithören)",
                                      hbox(self.sl_side, self.lbl_side_step))
        self.lbl_side_info = hint()
        self.gate_row("CAP_SIDETONE", fm, "", self.lbl_side_info)
        self.configure_sidetone(None)

        self.add_option(fm, "mute_led")
        self.add_option(fm, "noise_filter")
        self.add_option(fm, "rotate_to_mute")
        v.addWidget(mic)

        self.lbl_hw_mute_note = hint(
            "Den Mute-Knopf am Headset kann HeadsetControl bei diesem Modell nicht auslesen – "
            "angezeigt wird der Mute-Status im System (PipeWire).")
        v.addWidget(self.lbl_hw_mute_note)
        v.addStretch()
        return w

    def build_eq(self) -> QWidget:
        w, v = page()
        self.chk_eq = ToggleSwitch("Equalizer einschalten")
        self.chk_eq.setChecked(self.cfg.get("soft_eq_enabled", False))
        self.chk_eq.toggled.connect(self.toggle_soft_eq)
        v.addWidget(self.chk_eq)
        self.lbl_eq_state = hint()
        v.addWidget(self.lbl_eq_state)

        h = QHBoxLayout()
        h.addWidget(QLabel("Preset"))
        self.cb_preset = QComboBox()
        self.cb_preset.addItems(list(EQ_PRESETS))
        self.cb_preset.setCurrentIndex(-1)
        self.cb_preset.setPlaceholderText("Eigene Einstellung")
        self.cb_preset.activated.connect(lambda _: self.apply_preset())
        h.addWidget(self.cb_preset, 1)
        v.addLayout(h)

        curve_box = QGroupBox("Klangkurve")
        grid = QGridLayout(curve_box)
        grid.setVerticalSpacing(8)
        self.eq_sliders: list[QSlider] = []
        saved = self.cfg.get("eq", [0.0] * 10)
        for i, freq in enumerate(EQ_FREQS):
            s = QSlider(Qt.Orientation.Vertical)
            s.setRange(-20, 20)  # Schritt 0,5 dB
            s.setValue(int(saved[i] * 2))
            s.setMinimumHeight(220)
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFont(font(14, numeric=True))
            s.valueChanged.connect(lambda val, l=lbl: eq_value_label(l, val))
            eq_value_label(lbl, s.value())
            s.valueChanged.connect(self.on_eq_slider)  # live anwenden
            grid.addWidget(lbl, 0, i)
            grid.addWidget(s, 1, i, alignment=Qt.AlignmentFlag.AlignHCenter)
            fl = hint(freq)
            fl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(fl, 2, i)
            self.eq_sliders.append(s)
        v.addWidget(curve_box)

        h2 = QHBoxLayout()
        btn_reset = QPushButton("Zurücksetzen")
        btn_reset.clicked.connect(lambda: self.set_eq_sliders([0.0] * 10))
        h2.addWidget(btn_reset)
        h2.addStretch()
        v.addLayout(h2)
        v.addWidget(hint(
            "Änderungen wirken sofort. Bereich −10 … +10 dB, Schritt 0,5 dB. Anhebungen werden "
            "automatisch durch eine Vorabsenkung ausgeglichen, damit nichts übersteuert (klingt "
            "dadurch etwas leiser).<br>Wenn aktiv, erscheint ein neues Ausgabegerät "
            "„&lt;Headset&gt; (Equalizer)“ und wird Standard. Der EQ wirkt für jedes Headset, aber "
            "nur für Ton vom PC – nicht über Bluetooth."))
        self.eq_timer = QTimer(self, singleShot=True, interval=60, timeout=self.apply_eq)
        return w

    def add_device_sections(self, v: QVBoxLayout) -> None:
        self.gate_group(self.section(v, "Geräteeinstellungen"), DEVICE_PAGE_CAPS)

        box = QGroupBox("Energie")
        f = form_layout(box)
        self.sp_inactive = QSpinBox()
        self.sp_inactive.setRange(0, 90)
        self.sp_inactive.setSuffix(" min")
        self.sp_inactive.setSpecialValueText("Nie")
        self.sp_inactive.setValue(self.cfg.get("inactive_time", 30))
        btn = QPushButton("Setzen")
        btn.clicked.connect(lambda: self.hs("inactive_time", ["-i", str(self.sp_inactive.value())],
                                            self.sp_inactive.value()))
        self.gate_row("CAP_INACTIVE_TIME", f, "Automatisch ausschalten nach", hbox(self.sp_inactive, btn))
        self.add_option(f, "anc_startup")
        v.addWidget(self.gate_group(box, {"CAP_INACTIVE_TIME", "CAP_ANC_STARTUP_MODE"}))

        sig = QGroupBox("Licht && Signale")
        fs = form_layout(sig)
        self.add_option(fs, "lights")
        self.add_option(fs, "voice_prompts")
        btn_n1 = QPushButton("Ton 1")
        btn_n2 = QPushButton("Ton 2")
        btn_n1.clicked.connect(lambda: self.hs(None, ["-n", "0"]))
        btn_n2.clicked.connect(lambda: self.hs(None, ["-n", "1"]))
        self.gate_row("CAP_NOTIFICATION_SOUND", fs, "Benachrichtigungston testen",
                      hbox(btn_n1, btn_n2, stretch_first=False))
        v.addWidget(self.gate_group(sig, {"CAP_LIGHTS", "CAP_VOICE_PROMPTS", "CAP_NOTIFICATION_SOUND"}))

        bt = QGroupBox("Bluetooth")
        fb = form_layout(bt)
        self.add_option(fb, "bt_on")
        self.add_slider(fb, "bt_call_volume", "Anruflautstärke")
        v.addWidget(self.gate_group(bt, {"CAP_BT_WHEN_POWERED_ON", "CAP_BT_CALL_VOLUME"}))

        note = hint("Diese Werte kann das Headset meist nicht zurückmelden – "
                    "angezeigt wird der zuletzt hier gesetzte Wert.")
        v.addWidget(self.gate_group(note, DEVICE_PAGE_CAPS))

    # ================================================== Headset-Ein/Ausgabe
    def hs(self, key: str | None, args: list[str], value=None) -> None:
        """headsetcontrol im Hintergrund ausführen und Wert speichern."""
        if self._updating:
            return
        if key is not None:
            self.cfg.set(key, value)
        background(lambda: self.hc.call(args),
                   lambda r: self.host.message("✔ Übernommen" if r[0] == 0
                                               else f"✖ Fehler: {err_line(r[1], r[0])}"))

    def refresh(self) -> None:
        background(self.hc.status, self.on_status)
        if not self.in_background:  # Lautstärke-Anzeige braucht im Tray niemand
            self.refresh_pulse()

    def on_status(self, data: dict) -> None:
        devs = [d for d in (data.get("devices") or []) if d.get("status", "success") == "success"]
        if not devs:
            self.lbl_name.setText("Kein Headset gefunden")
            if self.dev_key is not None:
                self.dev_key = None
                self.side_key = None
                self.sink = self.source = None
                self.apply_capabilities(None)
                for lbl in (self.lbl_chatmix, self.lbl_sidetone, self.lbl_hw_mute, self.lbl_mic_arm):
                    lbl.setText("–")
                self.lbl_side_info.setText("")
                self.refresh_pulse()
            self.update_battery(None, False, "Kein Headset verbunden")
            self.host.status_changed()
            return
        d = devs[0]
        self.device = d
        key = f"{d.get('id_vendor', '')}:{d.get('id_product', '')}"
        if key != self.dev_key:  # neues Headset → Oberfläche anpassen
            self.dev_key = key
            self.hc.select(d.get("id_vendor", ""), d.get("id_product", ""))
            self.apply_capabilities(set(d.get("capabilities") or []))
            self.sink = self.source = None
            self.refresh_pulse()
            if self.cfg.get("reapply") and not self._reapplied:
                self._reapplied = True
                self.reapply_saved()
            if self.chk_eq.isChecked() and not self.soft_eq.running:
                self.start_soft_eq()
        self.lbl_name.setText(d.get("product") or d.get("device", "Headset"))
        self.hc_version = f"{data.get('version', '?')} (API {data.get('api_version', '?')})"

        if self.has("CAP_BATTERY_STATUS"):
            b = d.get("battery", {})
            st = b.get("status", "")
            lvl = b.get("level", -1)
            extra = []
            if isinstance(b.get("time_to_empty_min"), int) and b["time_to_empty_min"] >= 0:
                extra.append(f"noch ca. {b['time_to_empty_min'] // 60} h {b['time_to_empty_min'] % 60} min")
            if isinstance(b.get("time_to_full_min"), int) and b["time_to_full_min"] >= 0:
                extra.append(f"voll in ca. {b['time_to_full_min']} min")
            note = ", ".join(extra)
            if st == "BATTERY_AVAILABLE" and lvl >= 0:
                self.update_battery(lvl, False, f"{lvl} %", note)
            elif st == "BATTERY_CHARGING":
                self.update_battery(lvl if lvl >= 0 else None, True,
                                    "Lädt" + (f" ({lvl} %)" if lvl >= 0 else ""), note or "Lädt")
            else:
                self.update_battery(None, False, "Headset ausgeschaltet oder außer Reichweite",
                                    "Headset ausgeschaltet oder außer Reichweite")
        else:
            self.update_battery(None, False, "Akkustand nicht verfügbar")

        cm = d.get("chatmix")
        if isinstance(cm, int):
            if cm == 64:
                txt = "Ausgeglichen"
            elif cm < 64:
                txt = f"Mehr Chat ({round((64 - cm) / 64 * 100)} %)"
            else:
                txt = f"Mehr Spiel ({round((cm - 64) / 63 * 100)} %)"
            self.lbl_chatmix.setText(txt)
            self.balance.setValue(cm)
        if "mic_muted" in d:
            self.lbl_hw_mute.setText("🔇 Stumm" if d["mic_muted"] else "🎤 Aktiv")
        if "mic_attached" in d:
            self.lbl_mic_arm.setText("Ja" if d["mic_attached"] else "Nein")
        self.update_sidetone_from_status(d)

    def update_battery(self, level: int | None, charging: bool, text: str, note: str = "") -> None:
        self.gauge.setLevel(level, charging)
        self.lbl_batt.setText(note[:1].upper() + note[1:])
        self.lbl_batt.setVisible(bool(note))
        name = self.lbl_name.text() if self.dev_key else "Headset"
        self._battery = BatteryState(name, level, charging, text) if self.has("CAP_BATTERY_STATUS") \
            or self.dev_key is None else None
        self.host.battery_changed()  # Warnung bei niedrigem Akku übernimmt die App

    # ================================================== Sidetone
    def side_text(self, v: int) -> str:
        if self.side_steps is None:
            return "Aus" if v == 0 else f"{v}/128"
        return step_names(self.side_steps)[max(0, min(v, self.side_steps - 1))]

    def side_dev_cfg(self) -> dict:
        return self.cfg.setdefault("sidetone_devices", {}).setdefault(self.side_key or "?", {})

    def configure_sidetone(self, steps: int | None, info: str = "") -> None:
        """steps = Anzahl Stufen inkl. „Aus“, None = stufenlos 0–128."""
        self.side_steps = steps
        self._updating = True
        if steps is None:
            self.sl_side.setRange(0, 128)
            self.sl_side.setPageStep(16)
            self.sl_side.setTickPosition(QSlider.TickPosition.NoTicks)
            self.sl_side.setValue(self.cfg.get("sidetone", 0))
        else:
            self.sl_side.setRange(0, steps - 1)
            self.sl_side.setPageStep(1)
            self.sl_side.setTickPosition(QSlider.TickPosition.TicksBelow)
            self.sl_side.setTickInterval(1)
            self.sl_side.setValue(level_to_step(self.cfg.get("sidetone", 0), steps))
        self._updating = False
        self.lbl_side_step.setText(self.side_text(self.sl_side.value()))
        self.lbl_side_info.setText(info)

    def update_sidetone_from_status(self, d: dict) -> None:
        if not self.has("CAP_SIDETONE"):
            return
        side = d.get("sidetone") if isinstance(d.get("sidetone"), dict) else None
        self.side_row.setEnabled(not self._side_busy)

        if self.dev_key != self.side_key:  # neues Headset erkannt → Regler anpassen
            self.side_key = self.dev_key
            known = self.side_dev_cfg().get("steps")
            if known:
                self.configure_sidetone(known, f"{known} Stufen")
            elif self.has("CAP_SIDETONE_STATUS") and side:
                self.calibrate_sidetone(int(side.get("level", 0)))
                return
            else:
                self.configure_sidetone(None, "Stufenzahl unbekannt – HeadsetControl rechnet den "
                                              "Wert auf die Stufen des Headsets um")

        if self._side_busy or self.side_timer.isActive():
            return
        if side:  # Headset meldet aktuellen Wert
            level = int(side.get("level", 0))
            if self.side_steps is None:
                val = level
            elif side.get("device_level") is not None:
                val = int(side["device_level"])
            else:
                val = level_to_step(level, self.side_steps)
        else:  # nur der zuletzt gesetzte Wert ist bekannt
            val = self.sl_side.value()
        self._updating = True
        if not self.sl_side.isSliderDown():
            self.sl_side.setValue(val)
        self._updating = False
        self.lbl_sidetone.setText(self.side_text(self.sl_side.value()) + ("" if side else " (zuletzt gesetzt)"))

    def calibrate_sidetone(self, orig_level: int) -> None:
        """Stufenzahl ermitteln: 128 landet immer auf der höchsten Stufe."""
        self._side_busy = True
        self.side_row.setEnabled(False)
        self.lbl_side_info.setText("Erkenne Sidetone-Stufen …")

        def work():
            steps = None
            if self.hc.call(["-s", "128"])[0] == 0:
                dl = self.hc.read_sidetone().get("device_level")
                if isinstance(dl, int) and 1 <= dl <= MAX_DISCRETE_STEPS - 1:
                    steps = dl + 1
            self.hc.call(["-s", str(orig_level)])  # sofort zurücksetzen
            return steps

        def done(steps):
            self._side_busy = False
            self.side_row.setEnabled(True)
            if steps:
                self.side_dev_cfg()["steps"] = steps
                self.cfg.save()
                self.configure_sidetone(steps, f"{steps} Stufen erkannt")
            else:
                self.configure_sidetone(None, "Stufenlos (keine festen Stufen erkannt)")
            self.refresh()
        background(work, done)

    def apply_sidetone(self) -> None:
        v = self.sl_side.value()
        steps = self.side_steps
        self.lbl_sidetone.setText(self.side_text(v))  # sofort in der Übersicht
        if steps is None:
            candidates = [v]
        else:
            learned = self.side_dev_cfg().get("levels", {}).get(str(v))
            candidates = [learned] if learned is not None else step_candidates(v, steps)
        self._side_busy = True

        def work():
            for cand in candidates:
                code, out = self.hc.call(["-s", str(cand)])
                if code != 0:
                    return None, err_line(out, code)
                if steps is None:
                    return cand, ""
                dl = self.hc.read_sidetone().get("device_level")
                if dl is None or dl == v:  # bestätigt (oder nicht prüfbar)
                    return cand, ""
            return None, "Stufe nicht erreicht"

        def done(result):
            ok_level, err = result
            self._side_busy = False
            if ok_level is not None:
                self.cfg["sidetone"] = ok_level
                if steps is not None:
                    self.side_dev_cfg().setdefault("levels", {})[str(v)] = ok_level
                self.cfg.save()
                self.host.message(f"✔ Sidetone: {self.side_text(v)}", 4000)
            else:
                self.host.message(f"✖ Sidetone: {err}", 6000)
            self.refresh()  # vom Headset bestätigen lassen
        background(work, done)

    # ================================================== PipeWire
    def find_node(self, kind: str) -> str | None:
        d = self.device if self.dev_key else {}
        if not d:
            return None
        return pipewire.find_node(kind, d.get("id_vendor", ""), d.get("id_product", ""), d.get("product", ""))

    def refresh_pulse(self) -> None:
        self.sink = self.sink or self.find_node("sinks")
        self.source = self.source or self.find_node("sources")
        self._updating = True
        if self.sink:
            vol, mute = pipewire.get_volume("sinks", self.sink)
            if not self.sl_vol.isSliderDown():
                self.sl_vol.setValue(vol)
            self.chk_out_mute.setChecked(mute)
            self.lbl_vol.setText(f"{vol} %" + ("  (stumm)" if mute else ""))
        else:
            self.lbl_vol.setText("Audiogerät nicht gefunden" if self.dev_key else "–")
        for w in (self.sl_vol, self.chk_out_mute):
            w.setEnabled(self.sink is not None)

        mic_profile = None
        if self.source:
            vol, mute = pipewire.get_volume("sources", self.source)
            if not self.sl_mic.isSliderDown():
                self.sl_mic.setValue(vol)
            self.chk_mic_mute.setChecked(mute)
            self.lbl_mic.setText(("🔇 Stumm" if mute else "🎤 Aktiv") + f"  –  Pegel {vol} %")
            self.btn_mute.setText("Mikrofon einschalten" if mute else "Mikrofon stummschalten")
            state = "true" if mute else "false"
            if self.btn_mute.property("muted") != state:
                self.btn_mute.setProperty("muted", state)
                repolish(self.btn_mute)
        elif self.dev_key:
            card = pipewire.find_card(self.device.get("id_vendor", ""), self.device.get("id_product", ""))
            mic_profile = pipewire.input_profile_for(card) if card else None
            self.lbl_mic.setText("Mikrofon im Audioprofil deaktiviert" if mic_profile
                                 else "Mikrofon nicht gefunden")
        else:
            self.lbl_mic.setText("–")
        self._mic_profile = mic_profile
        self.btn_enable_mic.setVisible(mic_profile is not None)
        for w in (self.sl_mic, self.chk_mic_mute, self.btn_mute):
            w.setEnabled(self.source is not None)
        self._updating = False

    def enable_mic_profile(self) -> None:
        card = pipewire.find_card(self.device.get("id_vendor", ""), self.device.get("id_product", ""))
        if card and self._mic_profile:
            code, out = pipewire.set_card_profile(card["name"], self._mic_profile)
            self.host.message("✔ Mikrofon aktiviert" if code == 0 else f"✖ Fehler: {err_line(out, code)}")
            self.sink = self.source = None
            QTimer.singleShot(500, self.refresh_pulse)
            if self.soft_eq.running:  # Ausgabegerät wurde neu angelegt → EQ neu verbinden
                QTimer.singleShot(800, self.start_soft_eq)

    def set_sink_volume(self, v: int) -> None:
        if not self._updating and self.sink:
            pipewire.set_volume("sinks", self.sink, v)
            self.lbl_vol.setText(f"{v} %")

    def set_source_volume(self, v: int) -> None:
        if not self._updating and self.source:
            pipewire.set_volume("sources", self.source, v)

    def set_pulse_mute(self, kind: str, mute: bool) -> None:
        node = self.sink if kind == "sinks" else self.source
        if self._updating or not node:
            return
        pipewire.set_mute(kind, node, mute)
        self.refresh_pulse()

    def toggle_mic_mute(self) -> None:
        if self.source:
            pipewire.set_mute("sources", self.source, None)
            self.refresh_pulse()
            _, muted = pipewire.get_volume("sources", self.source)
            self.host.notify("Mikrofon stumm" if muted else "Mikrofon aktiv")

    # ================================================== Equalizer
    def eq_values(self) -> list[float]:
        return [s.value() / 2 for s in self.eq_sliders]

    def on_eq_slider(self, _v: int) -> None:
        if not self._eq_bulk:
            self.cb_preset.setCurrentIndex(-1)
        self.eq_timer.start()  # kurz entprellen, dann live setzen

    def set_eq_sliders(self, vals: list[float]) -> None:
        self._eq_bulk = True
        for s, val in zip(self.eq_sliders, vals):
            s.setValue(int(round(val * 2)))
        self._eq_bulk = False
        self.eq_timer.start()

    def apply_eq(self) -> None:
        vals = self.eq_values()
        self.cfg.set("eq", vals)
        if self.soft_eq.running:
            self.soft_eq.set_gains(vals)

    def apply_preset(self) -> None:
        name = self.cb_preset.currentText()
        if name in EQ_PRESETS:
            self.set_eq_sliders(EQ_PRESETS[name])
            self.cb_preset.setCurrentText(name)

    def toggle_soft_eq(self, on: bool) -> None:
        self.cfg.set("soft_eq_enabled", on)
        if on:
            self.start_soft_eq()
        else:
            self.soft_eq.stop()
            self.update_eq_state()

    def start_soft_eq(self) -> None:
        sink = self.find_node("sinks")
        if not sink:
            self.update_eq_state("Headset nicht verbunden – der EQ startet, sobald es da ist")
            return
        self.sink = sink
        name = self.device.get("product") or "Headset"
        err = self.soft_eq.start(sink, self.eq_values(), f"{name} (Equalizer)")
        self.update_eq_state(f"✖ Fehler: {err}" if err else None)

    def update_eq_state(self, text: str | None = None) -> None:
        if text is None:
            text = "✔ Aktiv – Ton läuft über den Equalizer" if self.soft_eq.running else "Aus"
        self.lbl_eq_state.setText(text)

    def watch_soft_eq(self) -> None:
        """EQ neu starten/stoppen, wenn Headset oder PipeWire sich ändern."""
        if not self.chk_eq.isChecked():
            return
        sink = self.find_node("sinks")
        if self.soft_eq.running and not sink:
            self.soft_eq.stop()
            self.update_eq_state("Headset getrennt – EQ pausiert")
        elif not self.soft_eq.running and sink:
            self.start_soft_eq()

    # ================================================== Start
    def reapply_saved(self) -> None:
        """Gespeicherte Werte erneut setzen – nur für Funktionen, die das Headset kann."""
        c = self.cfg
        cmds = []
        if self.has("CAP_SIDETONE") and "sidetone" in c:
            cmds.append(["-s", str(c["sidetone"])])
        if self.has("CAP_INACTIVE_TIME") and "inactive_time" in c:
            cmds.append(["-i", str(c["inactive_time"])])
        for key, (cap, flag, _, _) in SIMPLE_OPTIONS.items():
            if self.has(cap) and c.get(key) is not None:
                cmds.append([flag, str(int(c[key]))])
        for key, (cap, flag, *_rest) in SLIDER_OPTIONS.items():
            if self.has(cap) and key in c:
                cmds.append([flag, str(c[key])])

        def work():
            for a in cmds:
                self.hc.call(a)
            return len(cmds)
        background(work, lambda n: self.host.message(f"Gespeicherte Einstellungen angewendet ({n})"))
