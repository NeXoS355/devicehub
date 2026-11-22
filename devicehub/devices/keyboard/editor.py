"""Dialog zum Belegen einer G-Taste: Taste, Kombination, Makro (Aufnahme) oder Programm."""

from __future__ import annotations

import time

from evdev import ecodes
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QRadioButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from ...ui.widgets import form_layout, hint
from . import g710


class KeyRecorder(QWidget):
    """Nimmt Tastendrücke im Fenster auf (inkl. Pausen) und zeigt sie als Folge an."""

    def __init__(self, events: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.events = [dict(e) for e in events]
        self.recording = False
        self._last = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.btn = QPushButton("Aufnahme starten")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self.toggle)
        clear = QPushButton("Leeren")
        clear.clicked.connect(self.clear)
        row.addWidget(self.btn)
        row.addWidget(clear)
        row.addStretch()
        lay.addLayout(row)
        self.view = QLabel()
        self.view.setObjectName("macroView")
        self.view.setWordWrap(True)
        self.view.setMinimumHeight(64)
        self.view.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        lay.addWidget(self.view)
        self.note = hint("Aufnahme starten, dann die Tasten drücken – eine einzelne Taste, eine "
                         "Kombination wie Strg+C oder eine ganze Folge. Danach „Aufnahme beenden“.")
        lay.addWidget(self.note)
        self.render()

    def toggle(self) -> None:
        self.recording = not self.recording
        self.btn.setText("Aufnahme beenden" if self.recording else "Aufnahme starten")
        if self.recording:
            self.events, self._last = [], 0.0
            self.setFocus()
            self.grabKeyboard()  # auch Tab/Esc landen in der Aufnahme
        else:
            self.releaseKeyboard()
            self._balance()
        self.render()

    def clear(self) -> None:
        self.events = []
        self.render()

    def _balance(self) -> None:
        held = [e["code"] for e in self.events if e["down"]]
        for e in self.events:
            if not e["down"] and e["code"] in held:
                held.remove(e["code"])
        self.events += [{"code": c, "down": False, "delay": 10} for c in held]

    def event(self, ev) -> bool:
        if self.recording and ev.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if ev.isAutoRepeat():
                return True
            code = ev.nativeScanCode() - 8  # XKB-Keycode → evdev
            name = ecodes.KEY.get(code)
            if isinstance(name, list):
                name = name[0]
            if not name:
                return True
            now = time.monotonic()
            delay = 0 if not self.events else int((now - self._last) * 1000)
            self._last = now
            e = {"code": name, "down": ev.type() == QEvent.Type.KeyPress, "delay": min(delay, 10_000)}
            txt = ev.text()
            if txt and txt.isprintable() and not txt.isspace() and name not in g710.MODIFIERS:
                e["label"] = txt.upper()
            elif not e["down"]:  # Beschriftung vom Drücken übernehmen
                prev = next((x for x in reversed(self.events) if x["code"] == name and x.get("label")), None)
                if prev:
                    e["label"] = prev["label"]
            self.events.append(e)
            self.render()
            return True
        return super().event(ev)

    def render(self) -> None:
        if not self.events:
            self.view.setText("Noch keine Tasten" if not self.recording else "Drück jetzt die Tasten …")
            return
        parts = []
        for e in self.events:
            arrow = "↓" if e["down"] else "↑"
            parts.append(f"{g710.key_label(e['code'], e.get('label'))} {arrow}")
        summary = g710.summarize({"type": "keys", "events": self.events})
        self.view.setText(f"<b>{summary}</b><br>{'   '.join(parts)}")


class ActionEditor(QDialog):
    def __init__(self, profile: str, gkey: str, action: dict | None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{gkey} in {profile} belegen")
        self.setMinimumWidth(560)
        action = dict(action or {"type": "keys", "events": [], "mode": "once", "use_delays": True})
        v = QVBoxLayout(self)
        v.setSpacing(12)
        title = QLabel(f"{gkey} in Profil {profile}")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        top_w = QWidget()
        top = form_layout(top_w)
        self.name = QLineEdit(action.get("name", ""))
        self.name.setPlaceholderText("optional, z. B. „Waffe wechseln“")
        self.kind = QComboBox()
        self.kind.addItems(["Tasten oder Makro", "Programm starten"])
        self.kind.setCurrentIndex(1 if action.get("type") == "command" else 0)
        top.addRow("Name", self.name)
        top.addRow("Aktion", self.kind)
        v.addWidget(top_w)

        self.pages = QStackedWidget()
        # --- Tasten / Makro
        keys = QWidget()
        kv = QVBoxLayout(keys)
        kv.setContentsMargins(0, 0, 0, 0)
        self.recorder = KeyRecorder(action.get("events", []) if action.get("type") != "command" else [])
        kv.addWidget(self.recorder)
        opts_w = QWidget()
        opts = form_layout(opts_w)
        self.mode = QComboBox()
        for k, label in g710.MODES.items():
            self.mode.addItem(label, k)
        self.mode.setCurrentIndex(max(0, list(g710.MODES).index(action.get("mode", "once"))))
        self.rb_rec = QRadioButton("wie aufgenommen")
        self.rb_fix = QRadioButton("fest")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_rec)
        grp.addButton(self.rb_fix)
        (self.rb_rec if action.get("use_delays", True) else self.rb_fix).setChecked(True)
        self.fixed = QSpinBox()
        self.fixed.setRange(0, 2000)
        self.fixed.setSuffix(" ms")
        self.fixed.setValue(action.get("fixed_delay", 30))
        delays = QWidget()
        dl = QHBoxLayout(delays)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.addWidget(self.rb_rec)
        dl.addWidget(self.rb_fix)
        dl.addWidget(self.fixed)
        dl.addStretch()
        opts.addRow("Wiedergabe", self.mode)
        opts.addRow("Pausen", delays)
        kv.addWidget(opts_w)
        self.pages.addWidget(keys)
        # --- Programm
        cmd = QWidget()
        cv = QVBoxLayout(cmd)
        cv.setContentsMargins(0, 0, 0, 0)
        self.command = QLineEdit(action.get("command", "") if action.get("type") == "command" else "")
        self.command.setPlaceholderText("z. B. spectacle -r   oder   firefox https://example.org")
        cv.addWidget(self.command)
        cv.addWidget(hint("Wird wie in einem Terminal gestartet (ohne Shell-Funktionen wie | oder &&)."))
        cv.addStretch()
        self.pages.addWidget(cmd)
        self.pages.setCurrentIndex(self.kind.currentIndex())
        self.kind.currentIndexChanged.connect(self.pages.setCurrentIndex)
        v.addWidget(self.pages)

        buttons = QDialogButtonBox()
        self.btn_save = buttons.addButton("Speichern", QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_save.setObjectName("primary")
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.try_accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self.error = hint()
        v.addWidget(self.error)

    def try_accept(self) -> None:
        if self.recorder.recording:
            self.recorder.toggle()
        if self.kind.currentIndex() == 0 and not self.recorder.events:
            self.error.setText("Noch keine Tasten aufgenommen.")
            return
        if self.kind.currentIndex() == 1 and not self.command.text().strip():
            self.error.setText("Bitte einen Befehl eintragen.")
            return
        self.accept()

    def result_action(self) -> dict:
        name = self.name.text().strip()
        if self.kind.currentIndex() == 1:
            return {"type": "command", "command": self.command.text().strip(), "name": name}
        return {"type": "keys", "name": name, "events": self.recorder.events,
                "mode": self.mode.currentData(), "use_delays": self.rb_rec.isChecked(),
                "fixed_delay": self.fixed.value()}
