"""Dialog zum Belegen einer Maustaste: Maustaste, Sonderfunktion, Tastaturtaste oder Makro."""

from __future__ import annotations

from evdev import ecodes
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QStackedWidget, QVBoxLayout, QWidget,
)

from ...ui.widgets import form_layout, hint
from ..keyboard.editor import KeyRecorder
from . import ratbag as rb

KINDS = [
    (rb.ACTION_BUTTON, "Maustaste"),
    (rb.ACTION_SPECIAL, "Sonderfunktion"),
    (rb.ACTION_KEY, "Tastaturtaste oder Kombination"),
    (rb.ACTION_MACRO, "Makro (Tastenfolge)"),
    (rb.ACTION_NONE, "Keine Funktion"),
]


def events_to_macro(events: list[dict], use_delays: bool = True) -> list[tuple[int, int]]:
    """KeyRecorder-Ereignisse → ratbag-Makro a(uu) mit Pausen."""
    out: list[tuple[int, int]] = []
    for e in events:
        code = ecodes.ecodes.get(e["code"])
        if code is None:
            continue
        if use_delays and e.get("delay", 0) > 0:
            out.append((rb.MACRO_WAIT, min(int(e["delay"]), 5000)))
        out.append((rb.MACRO_PRESS if e["down"] else rb.MACRO_RELEASE, code))
    return out


def macro_to_events(macro) -> list[dict]:
    events, wait = [], 0
    for t, v in macro or []:
        if t == rb.MACRO_WAIT:
            wait += v
            continue
        name = ecodes.KEY.get(v)
        name = name[0] if isinstance(name, list) else name
        if name:
            events.append({"code": name, "down": t == rb.MACRO_PRESS, "delay": wait})
            wait = 0
    return events


class ButtonEditor(QDialog):
    def __init__(self, button_name: str, profile_no: int, button: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{button_name} belegen")
        self.setMinimumWidth(560)
        allowed = set(button.get("types") or [k for k, _ in KINDS])
        v = QVBoxLayout(self)
        v.setSpacing(12)
        title = QLabel(f"{button_name} in Profil {profile_no}")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        top_w = QWidget()
        top = form_layout(top_w)
        self.kind = QComboBox()
        for k, label in KINDS:
            if k in allowed:
                self.kind.addItem(label, k)
        top.addRow("Funktion", self.kind)
        v.addWidget(top_w)

        self.pages = QStackedWidget()
        # Maustaste
        self.cb_button = QComboBox()
        for n, label in rb.MOUSE_BUTTONS.items():
            self.cb_button.addItem(label, n)
        for n in range(6, 11):
            self.cb_button.addItem(f"Maustaste {n}", n)
        # Sonderfunktion
        self.cb_special = QComboBox()
        for off, label in rb.SPECIALS.items():
            if off != 18:  # Akkustand: nur bei Funkmäusen sinnvoll
                self.cb_special.addItem(label, rb.SPECIAL_BASE + off)
        # Tastaturtaste / Makro
        self.rec_key = KeyRecorder([])
        self.rec_macro = KeyRecorder([])
        none = hint("Die Taste löst nichts aus.")
        self.page_for = {}
        for k, w in ((rb.ACTION_BUTTON, self.cb_button), (rb.ACTION_SPECIAL, self.cb_special),
                     (rb.ACTION_KEY, self.rec_key), (rb.ACTION_MACRO, self.rec_macro), (rb.ACTION_NONE, none)):
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.addWidget(w)
            bl.addStretch()
            self.page_for[k] = self.pages.addWidget(box)
        self.rec_key.note.setText("Aufnahme starten und die Taste oder Kombination drücken, z. B. Strg+C. "
                                  "Die Maus speichert genau diese Tastenfolge.")
        self.rec_macro.note.setText("Aufnahme starten und die Tastenfolge tippen. Pausen werden "
                                    "mitgespeichert (je höchstens 5 s).")
        v.addWidget(self.pages)
        v.addWidget(hint("Die Belegung wird erst mit „In die Maus schreiben“ übertragen."))

        # aktuellen Stand vorbelegen
        kind, value = button.get("type", 0), button.get("value", 0)
        i = self.kind.findData(kind)
        self.kind.setCurrentIndex(max(0, i))
        if kind == rb.ACTION_BUTTON:
            self.cb_button.setCurrentIndex(max(0, self.cb_button.findData(value)))
        elif kind == rb.ACTION_SPECIAL:
            self.cb_special.setCurrentIndex(max(0, self.cb_special.findData(value)))
        elif kind == rb.ACTION_KEY:
            name = ecodes.KEY.get(value)
            name = name[0] if isinstance(name, list) else name
            if name:
                self.rec_key.events = [{"code": name, "down": True, "delay": 0},
                                       {"code": name, "down": False, "delay": 0}]
                self.rec_key.render()
        elif kind == rb.ACTION_MACRO:
            self.rec_macro.events = macro_to_events(value)
            self.rec_macro.render()
        self.kind.currentIndexChanged.connect(self._switch)
        self._switch()

        buttons = QDialogButtonBox()
        save = buttons.addButton("Übernehmen", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary")
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.try_accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self.error = hint()
        v.addWidget(self.error)

    def _switch(self) -> None:
        self.pages.setCurrentIndex(self.page_for[self.kind.currentData()])

    def try_accept(self) -> None:
        for r in (self.rec_key, self.rec_macro):
            if r.recording:
                r.toggle()
        k = self.kind.currentData()
        if k == rb.ACTION_KEY and not any(e["down"] for e in self.rec_key.events):
            self.error.setText("Noch keine Taste aufgenommen.")
            return
        if k == rb.ACTION_MACRO and not self.rec_macro.events:
            self.error.setText("Noch keine Tastenfolge aufgenommen.")
            return
        self.accept()

    def mapping(self) -> tuple[int, object]:
        k = self.kind.currentData()
        if k == rb.ACTION_BUTTON:
            return k, self.cb_button.currentData()
        if k == rb.ACTION_SPECIAL:
            return k, self.cb_special.currentData()
        if k == rb.ACTION_KEY:
            downs = [e for e in self.rec_key.events if e["down"]]
            if len(downs) == 1:  # einzelne Taste
                return k, ecodes.ecodes[downs[0]["code"]]
            # Kombination: als Makro ohne Pausen speichern
            return rb.ACTION_MACRO, events_to_macro(self.rec_key.events, use_delays=False)
        if k == rb.ACTION_MACRO:
            return k, events_to_macro(self.rec_macro.events)
        return rb.ACTION_NONE, 0
