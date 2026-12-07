"""Seite „Einstellungen“: Module ein- und ausschalten, Abhängigkeiten zentral anzeigen.

Abgeschaltete Module lädt die App gar nicht (keine Abfragen, kein Hinweis auf fehlende Programme).
Gespeichert wird nur eine ausdrückliche Wahl; ohne sie entscheidet die App: an, sobald alles
installiert ist, was das Modul braucht (devices.enabled). Wirksam wird eine Änderung nach einem
Neustart – ein Modul im laufenden Betrieb zu laden oder zu entfernen lohnt den Aufwand nicht
(Tray-Menü, Hintergrunddienste).

Je Modul ein farbiges Kennzeichen:
  grün   Gerät verbunden
  grau   kein Gerät gefunden / Modul aus
  amber  Programme fehlen, oder Modul aus, obwohl ein passendes Gerät steckt
  rot    Fehler beim Laden

Darunter die Abhängigkeiten, getrennt in notwendig und optional, mit dem Installationsbefehl für das
erkannte System (core.system.os_family) in einem Textfeld zum Kopieren oder sichtbar im Terminal ausführen.
Befehle anderer Systeme stehen bewusst nicht da – sie würden hier nur verwirren.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter
from PyQt6.QtWidgets import (
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ..core import terminal
from ..core.system import os_family
from ..devices import FAMILIES, REGISTRY, ModuleInfo, Need, enabled, install_command
from .theme import AMBER, EDGE, GREEN, HUES, INK, MUTED, PANEL, RED, font
from .widgets import ToggleSwitch, clear_layout, draw_device_icon, hint, page, repolish

TONES = {"ok": GREEN, "off": MUTED, "warn": AMBER, "error": RED}
RECHECK_MS = 4000  # solange die Seite offen ist: neu installierte Programme erkennen


def system_name() -> str:
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "Linux"


class _Icon(QWidget):
    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind = kind
        self.setFixedSize(34, 34)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_device_icon(p, QRectF(2, 2, 30, 30), self.kind, QColor(HUES.get(self.kind, "#8494A5")))
        p.end()


class CommandBox(QLineEdit):
    """Schreibgeschütztes Textfeld für einen Befehl; ein Klick markiert den ganzen Inhalt."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setObjectName("cmd")
        self.setReadOnly(True)
        self.setCursorPosition(0)
        self.setToolTip(text)

    def select_all(self) -> None:
        """Alles markieren, Anfang bleibt sichtbar (rückwärts markieren lässt den Cursor vorn)."""
        self.setSelection(len(self.text()), -len(self.text()))

    def mouseReleaseEvent(self, e) -> None:
        super().mouseReleaseEvent(e)
        if not self.hasSelectedText():
            self.select_all()

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        QTimer.singleShot(0, self.select_all)


class _Row:
    """Widgets einer Modulzeile."""
    frame: QFrame
    switch: ToggleSwitch
    chip: QLabel
    choice: QLabel
    reset: QPushButton
    deps_btn: QPushButton
    details: QWidget
    details_lay: QVBoxLayout


class SettingsPage(QObject):
    def __init__(self, config, running: set[str], errors: dict[str, str], restart: Callable[[], None],
                 live: Callable[[str], bool | None]) -> None:
        """running: beim Start geladene Module; errors: Modul → Fehler beim Laden;
        live(key): Gerät des geladenen Moduls verbunden? (None = Modul nicht geladen)."""
        super().__init__()
        self.cfg = config.section("app")
        self.running, self.errors, self.live = running, errors, live
        self.family = os_family()
        self.expanded: set[str] = set()
        self._installed = self._presence()   # Stand beim Start: was danach dazukommt, braucht einen Neustart
        self._shown_presence: dict | None = None
        self.widget, v = page()
        title = QLabel("Einstellungen")
        title.setObjectName("deviceName")
        v.addWidget(title)

        self.bar = QFrame()
        self.bar.setObjectName("saveBar")
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(14, 8, 8, 8)
        self.bar_msg = QLabel()
        self.bar_msg.setWordWrap(True)
        bl.addWidget(self.bar_msg, 1)
        btn = QPushButton("Jetzt neu starten")
        btn.setObjectName("primary")
        btn.clicked.connect(restart)
        bl.addWidget(btn)
        self.bar.setVisible(False)
        v.addWidget(self.bar)

        fam = FAMILIES.get(self.family)
        v.addWidget(hint(
            f"Dein System: {system_name()} – Pakete mit {fam[1].split()[1]}. Die Befehle unten passen zu diesem "
            "System; einfach kopieren und im Terminal einfügen." if fam else
            f"Dein System: {system_name()} – diese Paketverwaltung kenne ich nicht. Unten stehen deshalb nur die "
            "Paketnamen (wie unter Arch); auf anderen Systemen heißen sie oft ähnlich."))

        box = QGroupBox("Module")
        chips = "".join(f'QLabel#chip[tone="{t}"] {{ color: {c}; border: 1px solid {c}; }}' for t, c in TONES.items())
        box.setStyleSheet(
            f"QFrame#modRow {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 10px; }}"
            "QFrame#modRow QLabel, QFrame#modRow QCheckBox { background: transparent; }"
            "QLabel#chip { border-radius: 10px; padding: 2px 9px; font-size: 12px; font-weight: 600; }" + chips +
            f'QLabel#hint[tone="warn"] {{ color: {AMBER}; }} QLabel#hint[tone="error"] {{ color: {RED}; }}'
            f'QLabel#hint[tone="ok"] {{ color: {GREEN}; }}'
            f"QPushButton#link {{ background: transparent; border: none; color: {MUTED}; padding: 0;"
            " text-decoration: underline; font-size: 12px; }"
            f"QPushButton#link[tone=\"warn\"] {{ color: {AMBER}; }}"
            f"QLineEdit#cmd {{ background: {PANEL}; border: 1px solid {EDGE}; border-radius: 6px;"
            " padding: 4px 8px; font-family: monospace; font-size: 12px; }"
            "QFrame#modRow QLabel#sect { font-size: 12px; font-weight: 600; }"
            "QPushButton#small { padding: 3px 10px; font-size: 12px; }")
        bv = QVBoxLayout(box)
        bv.setSpacing(6)
        self.rows: dict[str, _Row] = {}
        for info in REGISTRY:
            bv.addWidget(self._row(info))
        v.addWidget(box)
        v.addWidget(hint(
            "Ohne eigene Wahl entscheidet die App selbst: Ein Modul ist an, sobald alles Notwendige installiert "
            "ist, sonst aus. Wer einen Schalter umlegt, legt es fest; „Zurück auf automatisch“ hebt das wieder "
            "auf. Abgeschaltete Module lädt die App gar nicht – keine Abfragen im Hintergrund, kein Eintrag in "
            "der Seitenleiste. Optionale Pakete schalten einzelne Funktionen frei; das Modul läuft auch ohne."))
        v.addStretch()

        self.timer = QTimer(self, interval=RECHECK_MS, timeout=self.render)
        self.widget.installEventFilter(self)
        self._loading = False
        self.render()

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.widget and ev.type() == QEvent.Type.Show:
            self.render()  # Gerätezustand und Installationen können sich geändert haben
            self.timer.start()
        elif obj is self.widget and ev.type() == QEvent.Type.Hide:
            self.timer.stop()
        return False

    # ------------------------------------------------------------ Aufbau
    def _row(self, info: ModuleInfo) -> QWidget:
        r = _Row()
        r.frame = QFrame()
        r.frame.setObjectName("modRow")
        h = QHBoxLayout(r.frame)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(14)
        h.addWidget(_Icon(info.kind), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(10)
        name = QLabel(info.title)
        name.setFont(font(15, QFont.Weight.DemiBold))
        r.chip = QLabel()
        r.chip.setObjectName("chip")
        head.addWidget(name)
        head.addWidget(r.chip)
        head.addStretch()
        text.addLayout(head)
        text.addWidget(hint(info.summary))

        line = QHBoxLayout()
        line.setSpacing(8)
        r.choice = hint()
        r.choice.setWordWrap(False)
        r.reset = self._link("Zurück auf automatisch", lambda: self.reset(info))
        line.addWidget(r.choice)
        line.addWidget(r.reset)
        line.addStretch()
        text.addLayout(line)

        r.deps_btn = self._link("", lambda: self.toggle_details(info))
        text.addWidget(r.deps_btn, 0, Qt.AlignmentFlag.AlignLeft)
        r.details = QWidget()
        r.details_lay = QVBoxLayout(r.details)
        r.details_lay.setContentsMargins(0, 6, 0, 2)
        r.details_lay.setSpacing(4)
        text.addWidget(r.details)
        h.addLayout(text, 1)

        r.switch = ToggleSwitch()
        r.switch.setAccessibleName(f"{info.title} verwenden")
        r.switch.toggled.connect(lambda on, i=info: self.choose(i, on))
        h.addWidget(r.switch, 0, Qt.AlignmentFlag.AlignTop)
        self.rows[info.key] = r
        return r.frame

    @staticmethod
    def _link(text: str, fn) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("link")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(fn)
        return b

    def _details(self, info: ModuleInfo, r: _Row) -> None:
        """Abhängigkeiten aufgeklappt: notwendig/optional, Befehl für dieses System, andere Systeme."""
        lay = r.details_lay
        clear_layout(lay)
        for title, needs in (("Notwendig", info.needs), ("Optional", info.optional)):
            if not needs:
                continue
            sect = QLabel(title)
            sect.setObjectName("sect")
            lay.addWidget(sect)
            for n in needs:
                lay.addWidget(self._need_line(n))
            missing = [n for n in needs if not n.present()]
            if not missing:
                continue
            cmd = install_command(missing, self.family)
            if cmd:
                lay.addWidget(self._command(cmd, f"{info.title}: {title.lower()}e Pakete"))
            elif self.family not in FAMILIES:  # unbekanntes System: nur die Namen, ohne Befehl
                names = " ".join(dict.fromkeys(p for n in missing for p in (n.package("arch") or n.name).split()))
                lay.addWidget(self._command(names, "", runnable=False))

    def _need_line(self, n: Need) -> QLabel:
        ok = n.present()
        pkg = n.package(self.family)
        mark = f'<span style="color:{GREEN}">✔</span>' if ok else "✖"
        parts = [f"{mark}&nbsp;&nbsp;{escape(n.title)}"]
        if n.purpose:
            parts.append(escape(n.purpose))
        if not ok:
            if pkg and pkg != n.title:
                parts.append(f"Paket {escape(pkg)}")
            if n.note and (not pkg or self.family not in FAMILIES):
                parts.append(escape(n.note))
            if n.url:
                parts.append(f'<a href="{n.url}" style="color:{MUTED}">{n.url}</a>')
        lbl = hint(" – ".join(parts))
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setOpenExternalLinks(True)
        lbl.setProperty("tone", "" if ok else "warn")  # installiert: nur das Häkchen grün, Fehlendes fällt auf
        repolish(lbl)
        return lbl

    def _command(self, cmd: str, purpose: str, runnable: bool = True) -> QWidget:
        """Befehl in einem schreibgeschützten Textfeld: Klick markiert alles, „Kopieren“ legt ihn in die
        Zwischenablage – zum Einfügen im eigenen Terminal."""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 4)
        v.setSpacing(5)
        box = CommandBox(cmd)
        v.addWidget(box)
        h = QHBoxLayout()
        h.setSpacing(6)
        copy = QPushButton("Kopieren")
        copy.setObjectName("small")

        def do_copy() -> None:
            QGuiApplication.clipboard().setText(cmd)
            box.select_all()
            copy.setText("Kopiert ✔")
            QTimer.singleShot(1500, lambda: copy.setText("Kopieren"))
        copy.clicked.connect(do_copy)
        h.addWidget(copy)
        if runnable:
            run = QPushButton("Im Terminal ausführen")
            run.setObjectName("small")
            run.clicked.connect(lambda: self.install(cmd, purpose))
            h.addWidget(run)
        h.addStretch()
        v.addLayout(h)
        return w

    # ------------------------------------------------------------ Aktionen
    def install(self, cmd: str, purpose: str) -> None:
        """Sichtbar im Terminal installieren – mit Rückfrage, Passwort und Paketauswahl im Terminal."""
        parent = self.widget.window()
        if terminal.find() is None:
            QMessageBox.information(parent, "Pakete installieren",
                                    f"Kein Terminalprogramm gefunden. Bitte selbst ausführen:\n\n{cmd}")
            return
        box = QMessageBox(QMessageBox.Icon.Information, "Pakete installieren",
                          "Gleich öffnet sich ein Terminalfenster und führt diesen Befehl aus:\n\n"
                          f"{cmd}\n\nDort werden das Passwort und die Paketauswahl abgefragt. Diese Seite erkennt "
                          "die neuen Programme danach von selbst.", parent=parent)
        ok = box.addButton("Terminal öffnen", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is ok:
            terminal.run(cmd, f"DeviceHub: {purpose} installieren")

    def toggle_details(self, info: ModuleInfo) -> None:
        self.expanded ^= {info.key}
        self._shown_presence = {}  # Details neu aufbauen (leeres dict ≠ None: nicht wieder automatisch öffnen)
        self.render()

    def choices(self) -> dict:
        c = self.cfg.get("modules")
        return dict(c) if isinstance(c, dict) else {}

    def choose(self, info: ModuleInfo, on: bool) -> None:
        if self._loading:
            return
        c = self.choices()
        c[info.key] = on
        self.cfg.set("modules", c)
        self.render()

    def reset(self, info: ModuleInfo) -> None:
        c = self.choices()
        c.pop(info.key, None)
        self.cfg.set("modules", c)
        self.render()

    # ------------------------------------------------------------ Anzeige
    @staticmethod
    def _presence() -> dict[str, tuple[bool, ...]]:
        return {i.key: tuple(n.present() for n in (*i.needs, *i.optional)) for i in REGISTRY}

    def state(self, info: ModuleInfo, missing: list) -> tuple[str, str]:
        """(Kennzeichen-Text, Ton) für ein Modul."""
        loaded = info.key in self.running
        if loaded and info.key in self.errors:
            return "Fehler beim Laden", "error"
        if missing:
            return "Programme fehlen", "warn"
        present = self.live(info.key) if loaded else None
        if present is None:
            present = info.device_present()
        if present:  # Modul aus, Gerät da: Einschalten lohnt sich → Amber wie ein offener Hinweis
            return ("Gerät verbunden", "ok") if loaded else ("Gerät erkannt – Modul ist aus", "warn")
        if present is False:
            return "Kein Gerät gefunden", "off"
        return ("Aktiv" if loaded else "Aus"), "off"

    def render(self) -> None:
        self._loading = True
        c = self.choices()
        presence = self._presence()
        first = self._shown_presence is None
        rebuild = presence != self._shown_presence
        for info in REGISTRY:
            r = self.rows[info.key]
            on = enabled(info, c)
            r.switch.setChecked(on)
            missing = info.missing()
            label, tone = self.state(info, missing)
            r.chip.setText(label)
            r.chip.setProperty("tone", tone)
            repolish(r.chip)
            # Wer hat entschieden?
            if info.key in self.errors and info.key in self.running:
                r.choice.setText(f"Konnte nicht geladen werden: {self.errors[info.key]}")
            elif info.key in c:
                r.choice.setText(f"Von dir {'eingeschaltet' if on else 'ausgeschaltet'}.")
            elif missing:
                r.choice.setText("Automatisch aus, solange Notwendiges fehlt.")
            else:
                r.choice.setText("Automatisch an.")
            r.reset.setVisible(info.key in c)
            # Abhängigkeiten: Zusammenfassung, aufgeklappt die Einzelheiten
            if first and missing:
                self.expanded.add(info.key)  # beim ersten Anzeigen: fehlendes Notwendiges gleich zeigen
            r.deps_btn.setText(self.deps_summary(info, missing) + ("  ▾" if info.key in self.expanded else "  ▸"))
            r.deps_btn.setProperty("tone", "warn" if missing else "")
            repolish(r.deps_btn)
            r.deps_btn.setVisible(bool(info.needs or info.optional))
            r.details.setVisible(info.key in self.expanded)
            if rebuild and info.key in self.expanded:
                self._details(info, r)
        self._shown_presence = presence
        changed = {i.key for i in REGISTRY if enabled(i, c)} != self.running
        newly = any(presence[k] != self._installed[k] for k in self.running)
        self.bar_msg.setText("Geänderte Module gelten nach einem Neustart der App." if changed else
                             "Neu installierte Programme nutzt die App nach einem Neustart.")
        self.bar.setVisible(changed or newly)
        self._loading = False

    @staticmethod
    def deps_summary(info: ModuleInfo, missing: list) -> str:
        parts = []
        if info.needs:
            parts.append(f"Notwendig: {len(missing)} von {len(info.needs)} fehlen" if missing
                         else "Notwendig: alles installiert")
        if info.optional:
            mo = info.missing_optional()
            parts.append(f"Optional: {len(mo)} von {len(info.optional)} fehlen" if mo
                         else "Optional: alles installiert")
        return "Abhängigkeiten – " + " · ".join(parts)
