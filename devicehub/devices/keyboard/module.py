"""Tastatur-Modul in der App: G-Tasten pro Profil belegen, Dienst steuern."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QButtonGroup, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout,
    QWidget,
)

from ...core.system import background
from ...ui.theme import HUES
from ...ui.widgets import ToggleSwitch, form_layout, hint, page, repolish
from ..base import DeviceModule
from . import g710, service


class KeyboardModule(DeviceModule):
    key = "keyboard"
    title = "Tastatur"
    kind = "keyboard"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        try:
            import evdev  # noqa: F401
            return []
        except ImportError:
            return ["python-evdev (sudo pacman -S python-evdev)"]

    def __init__(self, host) -> None:
        super().__init__(host)
        self.cfg_keys = g710.load_config()
        self.cfg_mtime = g710.config_mtime()
        self.edit_profile = "M1"
        self.state: dict = {}
        self.present = False
        self.rows: dict[str, tuple[QLabel, QPushButton, QPushButton]] = {}

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        pages = [("G-Tasten", self.build_keys()), ("Dienst", self.build_service())]
        self.timer = QTimer(self, interval=1000, timeout=self.poll)
        return pages

    def start(self) -> None:
        self.timer.start()
        self.poll()
        self.refresh_service()

    def on_window_shown(self) -> None:
        self.poll()
        self.refresh_service()

    def set_background(self, background: bool) -> None:
        self.timer.stop() if background else self.timer.start()

    def status_text(self) -> str:
        st = self.state
        if not st:
            return "Dienst läuft nicht"
        if not st.get("connected"):
            return "Nicht verbunden"
        if st.get("recording"):
            return "Makro-Aufnahme läuft"
        return f"G710+, Profil {st.get('profile')}"

    def available(self) -> bool:
        return self.present

    def device_info(self) -> list:
        from ...core.deviceinfo import usb_target
        if not self.present:
            return []
        hidraw, evdev_path = g710.find_interfaces()
        return [usb_target("Logitech G710+", f"{g710.VENDOR:04x}", f"{g710.PRODUCT:04x}", [
            ("G-/M-Tasten (hidraw)", hidraw or "–"),
            ("Normale Tasten (evdev)", evdev_path or "–"),
        ])]

    # ================================================== Seiten
    def build_keys(self) -> QWidget:
        w, v = page()
        name = QLabel("Logitech G710+")
        name.setObjectName("deviceName")
        v.addWidget(name)
        self.lbl_status = hint()
        v.addWidget(self.lbl_status)
        v.addSpacing(4)

        seg = QHBoxLayout()
        seg.setSpacing(6)
        seg.addWidget(QLabel("Profil bearbeiten"))
        self.seg_group = QButtonGroup(self)
        self.seg_buttons: dict[str, QPushButton] = {}
        for p in g710.PROFILES:
            b = QPushButton(p)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, pp=p: self.select_profile(pp))
            self.seg_group.addButton(b)
            self.seg_buttons[p] = b
            seg.addWidget(b)
        seg.addStretch()
        v.addLayout(seg)
        # Auswahl des Profils in der Kennfarbe der Tastatur (Amber bleibt für Werte)
        w.setStyleSheet(f"QPushButton#segment:checked {{ border-color: {HUES['keyboard']}; }}")

        self.keys_box = QGroupBox()
        grid = QGridLayout(self.keys_box)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        for i, g in enumerate(g710.G_KEYS):
            cap = QLabel(g)
            cap.setObjectName("keycap")
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            text = QLabel()
            text.setWordWrap(True)
            edit = QPushButton("Bearbeiten")
            edit.clicked.connect(lambda _=False, gg=g: self.edit_key(gg))
            clear = QPushButton("Entfernen")
            clear.clicked.connect(lambda _=False, gg=g: self.clear_key(gg))
            grid.addWidget(cap, i, 0)
            grid.addWidget(text, i, 1)
            grid.addWidget(edit, i, 2)
            grid.addWidget(clear, i, 3)
            self.rows[g] = (text, edit, clear)
        v.addWidget(self.keys_box)

        v.addWidget(hint(
            "An der Tastatur: M1–M3 wechseln das Profil (die LED zeigt es an). Makro direkt "
            "aufnehmen: MR drücken, dann die G-Taste, dann die Tasten tippen, zum Speichern "
            "wieder MR. Nochmal MR vor der G-Taste bricht ab."))
        v.addStretch()
        self.select_profile("M1")
        return w

    def build_service(self) -> QWidget:
        w, v = page()
        v.addWidget(hint(
            "Die G- und M-Tasten werden von einem Hintergrunddienst ausgeführt – sie funktionieren "
            "auch, wenn dieses Fenster geschlossen ist."))
        box = QGroupBox("Status")
        f = form_layout(box)
        self.lbl_svc = QLabel("–")
        self.lbl_kbd = QLabel("–")
        f.addRow("Dienst", self.lbl_svc)
        f.addRow("Tastatur", self.lbl_kbd)
        self.chk_autostart = ToggleSwitch("Beim Anmelden automatisch starten")
        self.chk_autostart.toggled.connect(self.toggle_autostart)
        f.addRow(self.chk_autostart)
        v.addWidget(box)

        h = QHBoxLayout()
        self.btn_install = QPushButton("Dienst einrichten")
        self.btn_install.setObjectName("primary")
        self.btn_install.clicked.connect(self.install_service)
        self.btn_start = QPushButton("Starten")
        self.btn_start.clicked.connect(lambda: self.svc_action(service.start, "gestartet"))
        self.btn_stop = QPushButton("Stoppen")
        self.btn_stop.clicked.connect(lambda: self.svc_action(service.stop, "gestoppt"))
        self.btn_restart = QPushButton("Neu starten")
        self.btn_restart.clicked.connect(lambda: self.svc_action(service.restart, "neu gestartet"))
        for b in (self.btn_install, self.btn_start, self.btn_stop, self.btn_restart):
            h.addWidget(b)
        h.addStretch()
        v.addLayout(h)

        logbox = QGroupBox("Letzte Meldungen")
        lv = QVBoxLayout(logbox)
        self.txt_log = QTextEdit(readOnly=True)
        self.txt_log.setMinimumHeight(180)
        lv.addWidget(self.txt_log)
        v.addWidget(logbox)
        v.addWidget(hint("Beim Beenden stellt der Dienst die Tastatur wieder auf Werkszustand "
                         "(G1–G6 senden dann wieder zusätzlich 1–6)."))
        v.addStretch()
        return w

    # ================================================== Belegungen
    def select_profile(self, p: str) -> None:
        self.edit_profile = p
        self.seg_buttons[p].setChecked(True)
        self.render_keys()

    def render_keys(self) -> None:
        active = self.state.get("profile") if self.state.get("connected") else None
        for p, b in self.seg_buttons.items():
            b.setText(f"{p} (aktiv)" if p == active else p)
        self.keys_box.setTitle(f"Belegung in {self.edit_profile}")
        prof = self.cfg_keys["profiles"].get(self.edit_profile, {})
        rec_target = self.state.get("target") if self.state.get("recording") == "keys" else None
        for g, (text, _edit, clear) in self.rows.items():
            action = prof.get(g)
            if rec_target == g and active == self.edit_profile:
                text.setText("Aufnahme läuft – an der Tastatur MR drücken zum Speichern")
                text.setProperty("state", "rec")
            else:
                text.setText(g710.summarize(action))
                text.setProperty("state", "set" if action else "empty")
            repolish(text)
            clear.setEnabled(bool(action))

    def edit_key(self, g: str) -> None:
        from .editor import ActionEditor
        dlg = ActionEditor(self.edit_profile, g, self.cfg_keys["profiles"][self.edit_profile].get(g),
                           self.keys_box.window())
        if dlg.exec():
            cfg = g710.load_config()  # frisch laden: der Dienst könnte inzwischen aufgenommen haben
            cfg["profiles"][self.edit_profile][g] = dlg.result_action()
            self.save(cfg, f"{g} in {self.edit_profile} gespeichert")

    def clear_key(self, g: str) -> None:
        cfg = g710.load_config()
        cfg["profiles"][self.edit_profile].pop(g, None)
        self.save(cfg, f"{g} in {self.edit_profile} entfernt")

    def save(self, cfg: dict, msg: str) -> None:
        g710.save_config(cfg)
        self.cfg_keys, self.cfg_mtime = cfg, g710.config_mtime()
        self.render_keys()
        self.host.message(f"✔ {msg}")

    # ================================================== Zustand
    def poll(self) -> None:
        """Zustand des Dienstes und Änderungen an den Belegungen (z. B. MR-Aufnahme) übernehmen."""
        changed = False
        present = g710.find_interfaces()[0] is not None
        if present != self.present:
            self.present = present
            changed = True
        m = g710.config_mtime()
        if m != self.cfg_mtime:
            self.cfg_keys, self.cfg_mtime = g710.load_config(), m
            changed = True
        st = g710.read_state()
        if st != self.state:
            prev_rec = self.state.get("recording")
            self.state = st
            changed = True
            if prev_rec == "keys" and not st.get("recording"):
                self.host.message("✔ Makro aufgenommen")
        if changed:
            self.render_keys()
            self.update_status_line()
            self.host.status_changed()

    def update_status_line(self) -> None:
        st = self.state
        if not st:
            self.lbl_status.setText("Der Dienst läuft nicht – die G-Tasten sind ohne Funktion. "
                                    "Unter „Dienst“ starten oder einrichten.")
        elif not st.get("connected"):
            self.lbl_status.setText("Dienst läuft, Tastatur nicht verbunden.")
        elif st.get("recording") == "target":
            self.lbl_status.setText("Aufnahme: jetzt die G-Taste drücken, die belegt werden soll.")
        elif st.get("recording") == "keys":
            self.lbl_status.setText(f"Aufnahme für {st.get('target')} läuft – MR speichert.")
        else:
            self.lbl_status.setText(f"Bereit. Aktives Profil an der Tastatur: {st.get('profile')}")

    # ================================================== Dienst
    def refresh_service(self) -> None:
        background(lambda: (service.status(), service.recent_log()), self._show_service)

    def _show_service(self, res) -> None:
        st, log = res
        self.lbl_svc.setText("Läuft" if st["active"] else ("Gestoppt" if st["installed"] else "Nicht eingerichtet"))
        kb = g710.read_state()
        self.lbl_kbd.setText("Verbunden" if kb.get("connected") else "Nicht verbunden")
        self.chk_autostart.blockSignals(True)
        self.chk_autostart.setChecked(st["enabled"])
        self.chk_autostart.blockSignals(False)
        self.chk_autostart.setEnabled(st["installed"])
        self.btn_install.setVisible(not st["installed"] or st["old_active"])
        self.btn_start.setEnabled(st["installed"] and not st["active"])
        self.btn_stop.setEnabled(st["active"])
        self.btn_restart.setEnabled(st["installed"])
        self.txt_log.setPlainText(log or "–")

    def install_service(self) -> None:
        def done(res):
            ok, out = res
            self.host.message("✔ Dienst eingerichtet und gestartet" if ok else f"✖ {out}")
            self.refresh_service()
        background(service.install, done)

    def svc_action(self, fn, verb: str) -> None:
        def done(res):
            code, out = res
            self.host.message(f"✔ Dienst {verb}" if code == 0 else f"✖ {out}")
            QTimer.singleShot(800, self.refresh_service)
        background(fn, done)

    def toggle_autostart(self, on: bool) -> None:
        background(lambda: service.set_autostart(on), lambda _r: self.refresh_service())
