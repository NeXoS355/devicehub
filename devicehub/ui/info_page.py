"""Reiter „Info“ – für jedes Gerätemodul gleich: Geräteangaben, Firmware-Version und wo es
Updates gibt (siehe core/deviceinfo.py). Wird beim Öffnen neu aufgebaut."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QGroupBox, QLabel, QVBoxLayout, QWidget

from .widgets import clear_layout, form_layout, hint, page, repolish


class InfoPage(QObject):
    def __init__(self, module) -> None:
        super().__init__(module)
        self.module = module
        self.widget, v = page()
        self.boxes = QVBoxLayout()
        self.boxes.setSpacing(14)
        v.addLayout(self.boxes)
        v.addStretch()
        self.widget.installEventFilter(self)

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.widget and ev.type() == QEvent.Type.Show:
            self.render()
        return False

    def render(self) -> None:
        clear_layout(self.boxes)
        targets = self.module.device_info()
        if not targets:
            self.boxes.addWidget(hint("Kein Gerät verbunden."))
        for t in targets:
            box = QGroupBox(t.name)
            bl = QVBoxLayout(box)
            form_host = QWidget()
            f = form_layout(form_host)
            f.setContentsMargins(0, 0, 0, 0)
            bl.addWidget(form_host)
            for label, value in [*t.details, ("Firmware", t.version)]:
                val = QLabel(value)
                val.setWordWrap(True)
                val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                f.addRow(label, val)
            # eigene Zeile statt Formularzeile: mehrzeiliger Text in QFormLayout wird sonst je nach
            # Schrift/Skalierung zu niedrig berechnet und oben und unten abgeschnitten
            if t.notes:
                head = QLabel(t.notes[0])
                head.setProperty("state", "empty")
                repolish(head)
                bl.addWidget(head)
                for line in t.notes[1:]:
                    n = QLabel(line)
                    n.setWordWrap(True)
                    n.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                    bl.addWidget(n)
            st = QLabel(f"Firmware-Updates mit {t.updates}.")
            st.setWordWrap(True)
            st.setProperty("state", "empty")
            repolish(st)
            bl.addWidget(st)
            self.boxes.addWidget(box)
